"""Keep every delivery in line with what the reader hasn't read in each document's current
text. `observe` records a document's messages through a store, keeps the document's unread
messages, and then brings each delivery in line with every document's:

- the unread file lists them all, newest document first, and is empty when nothing is unread;
- configured commands run `show` for a document whose unread messages differ from what they
  last showed, and `clear` for one with none left.

A document's messages are marked told once every delivery has shown them.

A document whose file is gone leaves the file and has its commands cleared, but its messages
stay unread in the store, so they come back with the file. kint never asks a delivery what
the reader dismissed: reading a message in an editor is what reads it.

Deliveries change one caller at a time, under a lock that each command inherits, so an older
count never lands after a newer one. A command that fails, or runs past its time, is logged
and run again at the next observe.
"""

import contextlib
import datetime as dt
import fcntl
import json
import logging
import pathlib
import sqlite3
import typing as ty
from collections import abc, defaultdict

from ..message import Message, Reader, written_at
from ..store.interface import Store, Untold
from . import commands, unread_file
from .commands import Commands

_LOG: ty.Final = logging.getLogger(__name__)

# marj's own rows used this prefix, so a row it showed is updated rather than doubled.
_CHANNEL_PREFIX: ty.Final = "marj:"
_COMMAND_TIMEOUT_SECONDS: ty.Final = 30.0
_SCHEMA: ty.Final = (
    "CREATE TABLE IF NOT EXISTS documents (document_key TEXT PRIMARY KEY, path TEXT NOT NULL,"
    " unread TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS shown (delivery TEXT NOT NULL, document_key TEXT NOT NULL,"
    " path TEXT NOT NULL, keys TEXT NOT NULL, PRIMARY KEY (delivery, document_key))",
)
_EARLIEST: ty.Final = dt.datetime.min.replace(tzinfo=dt.UTC)

StoreState = ty.TypeVar("StoreState")


class UnreadFile(ty.NamedTuple):
    path: pathlib.Path


Delivery = UnreadFile | Commands


class Place(ty.TypedDict, total=False):
    """Where a message is, which the caller knows and a message doesn't say: a link to it,
    which kint writes without reading, and for a resolution, the key of the message it
    resolves."""

    link: ty.Required[str | None]
    resolves: str


class Deliveries(ty.NamedTuple):
    db_path: pathlib.Path
    lock_path: pathlib.Path
    configs: tuple[Delivery, ...]
    command_timeout: float = _COMMAND_TIMEOUT_SECONDS


class _Unread(ty.TypedDict):
    """An unread message as a delivery shows it."""

    message: Message
    link: str | None
    about: str | None  # for a resolution, the first line of what it resolves


class Entry(ty.TypedDict):
    """What a command gets on stdin for each unread message, as JSON: the message, the line the
    unread file shows for it (`Peter: is this still true?`, `Peter resolved: grams?`), and
    the link to it, which kint passes on as it was given."""

    message: Message
    said: str
    link: str | None


class _Listed(ty.NamedTuple):
    document_key: str
    path: pathlib.Path
    unread: list[_Unread]


def open_deliveries(
    state_dir: pathlib.Path,
    configs: abc.Sequence[Delivery],
    *,
    command_timeout: float = _COMMAND_TIMEOUT_SECONDS,
) -> Deliveries:
    """*state_dir* holds what kint has shown; ValueError when two command deliveries share a
    name, since each keeps its own record of what it has shown."""
    names = [config.name for config in configs if isinstance(config, Commands)]
    if len(set(names)) != len(names):
        raise ValueError(f"deliveries need names of their own: {', '.join(names)}")
    state_dir.mkdir(parents=True, exist_ok=True)
    deliveries = Deliveries(
        state_dir / "deliveries.db", state_dir / "deliveries.lock", tuple(configs), command_timeout
    )
    with _locked(deliveries), _connected(deliveries) as conn:
        for statement in _SCHEMA:
            conn.execute(statement)
        conn.commit()
    return deliveries


def channel(path: pathlib.Path) -> str:
    """The `{channel}` a command gets for *path*'s messages. A path starts with `/`, so no
    channel of a lemon's, which has no `|`, is one of these."""
    return f"{_CHANNEL_PREFIX}|{path}"


def observe(
    store: Store[StoreState],
    state: StoreState,
    deliveries: Deliveries,
    *,
    document_key: str,
    path: pathlib.Path,
    messages: abc.Sequence[Message],
    places: abc.Mapping[str, Place],
    reader: Reader,
) -> list[str]:
    """Record *messages*, all that *document_key* holds, and bring every delivery in line; the
    keys of those the reader hasn't read. *path* is the file a delivery links to, which the
    caller gives, since a document key needn't be a path, and *places* says where each
    message is."""
    with _locked(deliveries) as held, _connected(deliveries) as conn:
        unread = store.list_unread(state, document_key, messages, reader)
        _keep(conn, document_key, path, _unread_of(messages, places, unread))
        listed = _listed_whose_file_is_there(conn)
        not_shown: set[str] = set()  # documents some delivery couldn't bring in line
        for config in deliveries.configs:
            if isinstance(config, Commands):
                not_shown |= _bring_in_line(conn, deliveries, config, listed, holding=held)
        # what each command showed is recorded first: a failure to mark it told then leaves
        # it to be shown again, not a row we have no record of
        conn.commit()
        text = unread_file.render(_as_lines(each) for each in listed)
        for config in deliveries.configs:
            if isinstance(config, UnreadFile):
                try:
                    unread_file.write(config.path, text)
                except OSError as error:
                    not_shown |= {each.document_key for each in listed}
                    _LOG.warning("couldn't write the unread file %s: %s", config.path, error)
        for told_document_key, told_keys in _told(
            listed, store.list_untold(state), not_shown
        ).items():
            store.mark_as_told(state, told_document_key, told_keys)
    return unread


@contextlib.contextmanager
def _locked(deliveries: Deliveries) -> abc.Iterator[int]:
    with deliveries.lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock.fileno()


@contextlib.contextmanager
def _connected(deliveries: Deliveries) -> abc.Iterator[sqlite3.Connection]:
    with contextlib.closing(sqlite3.connect(deliveries.db_path)) as conn:
        yield conn


def _unread_of(
    messages: abc.Sequence[Message], places: abc.Mapping[str, Place], unread: abc.Sequence[str]
) -> list[_Unread]:
    """The unread ones of *messages*, in the order the caller gave them."""
    by_key = {m["key"]: m for m in messages}
    unread_keys = set(unread)
    found: list[_Unread] = []
    for message in messages:
        if message["key"] not in unread_keys:
            continue
        place = places.get(message["key"], Place(link=None))
        resolved = by_key.get(place.get("resolves", ""))
        about = _first_line(resolved["body"]) if resolved is not None else None
        found.append(_Unread(message=message, link=place["link"], about=about))
    return found


def _keep(
    conn: sqlite3.Connection, document_key: str, path: pathlib.Path, unread: list[_Unread]
) -> None:
    if unread:
        conn.execute(
            "INSERT OR REPLACE INTO documents VALUES (?, ?, ?)",
            (document_key, str(path), json.dumps(unread)),
        )
    else:
        conn.execute("DELETE FROM documents WHERE document_key = ?", (document_key,))


def _listed_whose_file_is_there(conn: sqlite3.Connection) -> list[_Listed]:
    """Every document with unread messages whose file is there, newest message first. A
    document whose file is gone is left in the table, since a branch switch can bring it
    back before it is next observed."""
    listed = [
        _Listed(document_key, pathlib.Path(path), json.loads(unread))
        for document_key, path, unread in conn.execute(
            "SELECT document_key, path, unread FROM documents"
        )
    ]
    there = [each for each in listed if each.path.exists()]
    return sorted(there, key=_newest, reverse=True)


def _newest(listed: _Listed) -> dt.datetime:
    return max((written_at(u["message"]) or _EARLIEST for u in listed.unread), default=_EARLIEST)


def _keys(listed: _Listed) -> frozenset[str]:
    return frozenset(u["message"]["key"] for u in listed.unread)


class _Shown(ty.NamedTuple):
    """What a command delivery last showed for a document."""

    path: pathlib.Path
    keys: frozenset[str] | None  # None after a show or clear that failed: what it shows is unknown


class _Plan(ty.NamedTuple):
    to_clear: list[tuple[str, pathlib.Path]]  # (document key, path) of each
    to_show: list[_Listed]


def _plan(shown: abc.Mapping[str, _Shown], listed: abc.Sequence[_Listed]) -> _Plan:
    """What a command delivery has to do, from what it last showed (*shown*, by document
    key) and what is *listed* now: clear each document it showed, or tried to, that is no
    longer listed, and show each listed one whose unread messages differ from what it last
    showed, or whose last show or clear failed, since a command may have done part of it. One it
    already showed isn't shown again because another delivery failed, so a row the reader
    dismissed stays dismissed."""
    listed_keys = {each.document_key for each in listed}
    return _Plan(
        to_clear=[
            (document_key, last.path)
            for document_key, last in shown.items()
            if document_key not in listed_keys
        ],
        to_show=[
            each
            for each in listed
            if (last := shown.get(each.document_key)) is None or last.keys != _keys(each)
        ],
    )


def _told(
    listed: abc.Sequence[_Listed], untold: abc.Iterable[Untold], not_shown: abc.Set[str]
) -> dict[str, set[str]]:
    """The untold keys to mark told, by document key: those of each listed document that
    every delivery brought in line (none in *not_shown*). A document whose file is gone
    isn't listed, so it isn't told."""
    untold_by_document_key: dict[str, set[str]] = defaultdict(set)
    for each in untold:
        untold_by_document_key[each.document_key].add(each.key)
    return {
        each.document_key: told_keys
        for each in listed
        if each.document_key not in not_shown
        and (told_keys := untold_by_document_key[each.document_key] & _keys(each))
    }


def _bring_in_line(
    conn: sqlite3.Connection,
    deliveries: Deliveries,
    config: Commands,
    listed: list[_Listed],
    *,
    holding: int,
) -> set[str]:
    """Carry out *config*'s `_plan`, recording what it showed; the documents whose command
    failed."""
    shown = {
        document_key: _Shown(pathlib.Path(path), _shown_keys(json.loads(keys)))
        for document_key, path, keys in conn.execute(
            "SELECT document_key, path, keys FROM shown WHERE delivery = ?", (config.name,)
        )
    }
    plan = _plan(shown, listed)
    failed: set[str] = set()
    for document_key, path in plan.to_clear:
        try:
            if config.clear is not None:
                _run(deliveries, config.clear, _values(path, document_key, []), [], holding)
        except commands.Failed as error:
            failed.add(document_key)
            _LOG.warning("%s couldn't clear %s: %s", config.name, path, error)
            conn.execute(
                "UPDATE shown SET keys = 'null' WHERE delivery = ? AND document_key = ?",
                (config.name, document_key),
            )
            continue
        conn.execute(
            "DELETE FROM shown WHERE delivery = ? AND document_key = ?", (config.name, document_key)
        )
    for each in plan.to_show:
        entries = [_entry(u) for u in each.unread]
        values = _values(each.path, each.document_key, each.unread)
        try:
            _run(deliveries, config.show, values, entries, holding)
        except commands.Failed as error:
            failed.add(each.document_key)
            _LOG.warning("%s couldn't show %s: %s", config.name, each.path, error)
            conn.execute(
                "INSERT OR REPLACE INTO shown VALUES (?, ?, ?, 'null')",
                (config.name, each.document_key, str(each.path)),
            )
            continue
        conn.execute(
            "INSERT OR REPLACE INTO shown VALUES (?, ?, ?, ?)",
            (config.name, each.document_key, str(each.path), json.dumps(sorted(_keys(each)))),
        )
    return failed


def _shown_keys(loaded: list[str] | None) -> frozenset[str] | None:
    return None if loaded is None else frozenset(loaded)


def _run(
    deliveries: Deliveries,
    words: tuple[str, ...],
    values: dict[str, str],
    entries: list[Entry],
    holding: int,
) -> None:
    commands.run(
        commands.fill(words, values),
        json.dumps(entries),
        timeout=deliveries.command_timeout,
        holding=holding,
    )


def _values(path: pathlib.Path, document_key: str, unread: list[_Unread]) -> dict[str, str]:
    name = unread_file.one_line(path.name)
    return {
        "channel": channel(path),
        "summary": _said(max(unread, key=_written)) if unread else "",
        "title": f"↳ 💬 {name} · {len(unread)} unread",
        "metadata": json.dumps({"opener": "editor", "path": str(path), "open_uri": path.as_uri()}),
        "path": str(path),
        "document_key": document_key,
        "count": str(len(unread)),
    }


def _entry(unread: _Unread) -> Entry:
    # an entry 2b's kint stored has no link
    return Entry(message=unread["message"], said=_said(unread), link=unread.get("link"))


def _written(unread: _Unread) -> dt.datetime:
    return written_at(unread["message"]) or _EARLIEST


def _as_lines(listed: _Listed) -> unread_file.Listed:
    return unread_file.Listed(listed.path, [_as_line(u) for u in listed.unread])


def _as_line(unread: _Unread) -> unread_file.Line:
    message = unread["message"]
    resolution = message["kind"] == "resolution"
    text = (unread["about"] or "") if resolution else _first_line(message["body"])
    # an entry 2b's kint stored has no link
    return unread_file.Line(unread.get("link"), message["author"]["name"], resolution, text)


def _said(unread: _Unread) -> str:
    """`Peter: is this still true?`, or for a resolution `Peter resolved: <what it resolved>`."""
    message = unread["message"]
    name = unread_file.one_line(message["author"]["name"])
    if message["kind"] == "resolution":
        about = unread["about"]
        return f"{name} resolved: {about}" if about else f"{name} resolved a thread"
    return f"{name}: {_first_line(message['body'])}"


def _first_line(body: str) -> str:
    stripped = body.strip()
    return unread_file.cut(stripped.splitlines()[0]) if stripped else ""
