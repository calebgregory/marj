"""Moving marj 0.5.0 and earlier to 0.6.0's kint: the unread replies marj kept itself
(`unread.db` in its state directory) move to kint once, the first time marj opens kint's
store, before kint records anything (the design's 'Moving marj's unread state'). Delete this
module, its tests and its step in `upgrades.run` once everyone runs 0.6.0 or later.

A reply was unread there until the reader read it, or dismissed the inbox row that showed it:
dismissing meant reading then. marj recorded each row it showed by lemonaid's id for it, and
the row's metadata named the replies it showed (`replies`, as `<id>@<when marj recorded it>`).

`upgrades` records when the move is done, so a store an earlier development run made can't
stand in for it, and the move logs what it moved. Run again after a failure, it leaves the
same state: kint stays closed until it succeeds, it keeps every record kint has, and it takes
which replies were dismissed from its work directory, where it writes them before it changes
any inbox row, so a row it marked read itself isn't taken for a dismissal. Only a record deleted
by hand after marj has run a while makes a second move mark read inbox rows a delivery showed
since.
"""

import collections
import datetime as dt
import json
import logging
import os
import pathlib
import sqlite3
import tempfile
import typing as ty
from collections import abc

import kint
from kint import delivery
from kint.store import local

from .. import host, lemonaid_inbox
from ..comments import messages, model, parse
from . import core

_LOG: ty.Final = logging.getLogger(__name__)
_VERSION: ty.Final = "0.6.0"  # `upgrades` records it once the move is done


_DISMISSED: ty.Final = "dismissed.json"


class Kint(ty.NamedTuple):
    """What the move needs of marj's link to kint, which `upgrades.run` gives it."""

    store: kint.LocalStore
    reader: kint.Reader
    configs: tuple[delivery.Delivery, ...]


class _Moved(ty.NamedTuple):
    counts: dict[str, ty.Any]
    to_report: list[pathlib.Path]


class Reply(ty.NamedTuple):
    lemon: str  # the channel of the lemon that wrote it, "" for none
    path: str
    comment_id: str
    recorded_at: float  # when marj recorded it, which the row's metadata names it by


class Old(ty.NamedTuple):
    replies: list[Reply]
    row_ids: dict[tuple[str, str], int]  # lemonaid's id for each row shown, by (lemon, path)
    newest_seen: dt.datetime | None  # the time of the newest comment marj saw
    last_written: dt.datetime  # the latest change to the database or its write-ahead log


class Moving(ty.NamedTuple):
    """The replies to move, by path: those still unread, and those the reader dismissed, which
    were read when they did it; and how many are gone from their files."""

    unread_by_path: dict[str, list[str]]
    read_by_path: dict[str, list[str]]
    gone: int


def read(db_path: pathlib.Path) -> Old:
    """The database at *db_path*, opened read-only."""
    conn = sqlite3.connect(f"{db_path.absolute().as_uri()}?mode=ro", uri=True, timeout=30)
    try:
        replies = [
            Reply(*row)
            for row in conn.execute("SELECT lemon, path, comment, at FROM unread ORDER BY at")
        ]
        row_ids = {
            (lemon, path): row_id
            for lemon, path, row_id in conn.execute("SELECT lemon, path, row_id FROM shown")
        }
        seen = [key for (key,) in conn.execute("SELECT comment FROM seen")]
    finally:
        conn.close()
    files = [db_path, db_path.with_name(db_path.name + "-wal")]
    written = max(each.stat().st_mtime for each in files if each.exists())
    return Old(replies, row_ids, newest_seen(seen), dt.datetime.fromtimestamp(written, dt.UTC))


def newest_seen(seen_keys: abc.Iterable[str]) -> dt.datetime | None:
    """The time of the newest of *seen_keys*, each `<id>@<the comment's time>`."""
    times = [at for key in seen_keys if (at := model.instant(key.partition("@")[2])) is not None]
    return max(times, default=None)


def turned_on(old: Old, now: dt.datetime) -> dt.datetime:
    """When kint takes over: a second after the newest comment marj saw, since a comment it
    hadn't seen by then is new, but never after *now*, in case a comment carries a wrong
    clock; with none seen, the database's last write. Not the file's time alone, since that
    moves without marj seeing anything, and a copy changes it."""
    if old.newest_seen is None:
        return min(old.last_written, now)
    return min(old.newest_seen + dt.timedelta(seconds=1), now)


def dismissed(reply: Reply, row: abc.Mapping[str, ty.Any] | None) -> bool:
    """Whether the reader dismissed *row*, the inbox row that showed *reply*, as lemonaid has it
    now: read, and naming the reply among those it showed. A row lemonaid no longer has, or
    one that showed an earlier reply with the same id, says nothing of it."""
    if row is None or row.get("status") != "read":
        return False
    metadata = row.get("metadata")
    showed = metadata.get("replies") if isinstance(metadata, dict) else None
    return isinstance(showed, list) and f"{reply.comment_id}@{reply.recorded_at!r}" in showed


def moving(
    replies: abc.Iterable[Reply],
    doc_by_path: abc.Mapping[str, model.Document | None],
    dismissed_replies: abc.Collection[Reply],
) -> Moving:
    """Which of *replies* move, and as what. One whose file can't be read (None in
    *doc_by_path*), or whose comment the file doesn't hold, is gone. A file with errors still
    gives the comments it does hold, since the import runs once."""
    unread_by_path: dict[str, list[str]] = collections.defaultdict(list)
    read_by_path: dict[str, list[str]] = collections.defaultdict(list)
    gone = 0
    for reply in replies:
        doc = doc_by_path.get(reply.path)
        if doc is None or reply.comment_id not in {c.id for c in doc.comments}:
            gone += 1
            continue
        moved_as = read_by_path if reply in dismissed_replies else unread_by_path
        if reply.comment_id not in moved_as[reply.path]:
            moved_as[reply.path].append(reply.comment_id)
    return Moving(dict(unread_by_path), dict(read_by_path), gone)


def step(
    kint_dir: pathlib.Path,
    kint_for_the_move: abc.Callable[[], Kint],
    report: abc.Callable[[pathlib.Path, str, model.Document], object],
) -> core.Step:
    """The move of `unread.db`, beside *kint_dir* (kint's state, in marj's), to kint, when there
    is one. Once kint holds the replies, it *report*s each file it moved unread replies in, as
    it is now, so the deliveries show them. That happens under `upgrades`' lock, which every
    other open of kint waits on, so no other report can come between, and a report that fails
    fails the move. kint stays closed until the move succeeds (`core.NotYetUpgraded`):
    anything kint recorded first would keep its record over the move's."""
    old_db = kint_dir.parent / "unread.db"

    def run(work_dir: pathlib.Path) -> None:
        kint_dir.mkdir(parents=True, exist_ok=True)
        moved = _move(old_db, work_dir / _DISMISSED, kint_for_the_move())
        _report_as_they_are_now(moved.to_report, report)
        _LOG.warning(
            "moved marj's unread replies to kint: %s", moved.counts, extra={"counts": moved.counts}
        )

    return core.Step(_VERSION, old_db.exists, run)


def _report_as_they_are_now(
    paths: abc.Iterable[pathlib.Path],
    report: abc.Callable[[pathlib.Path, str, model.Document], object],
) -> None:
    """Each of *paths*, read again now. One gone since is skipped."""
    for path in paths:
        text = _text_of(path)
        doc = _parsed(path, text)
        if text is not None and doc is not None:
            report(path, text, doc)


def _move(old_db: pathlib.Path, decided: pathlib.Path, linked: Kint) -> _Moved:
    """The design's 'Moving marj's unread state'. A file that can't be read for a reason that
    may pass (not one that is missing, or isn't text) fails the move, so it is tried again."""
    old = read(old_db)
    text_by_path = {reply.path: _text_of(pathlib.Path(reply.path)) for reply in old.replies}
    doc_by_path = {path: _parsed(pathlib.Path(path), text) for path, text in text_by_path.items()}
    moved = moving(old.replies, doc_by_path, _dismissed_once(old, decided))
    store = kint.set_turned_on(linked.store, turned_on(old, dt.datetime.now(dt.UTC)))
    for path in {*moved.unread_by_path, *moved.read_by_path}:
        doc = doc_by_path[path]
        assert doc is not None
        moving_ids = {*moved.unread_by_path.get(path, []), *moved.read_by_path.get(path, [])}
        read_ids = set(moved.read_by_path.get(path, []))
        # every comment with a moving id, each by its own key: ids can repeat until repaired
        moving_comments = [c for c in doc.comments if c.id in moving_ids]
        document_key = local.get_document_key(store, pathlib.Path(path))
        read_keys = {messages.key(c.id, c.at) for c in moving_comments if c.id in read_ids}
        # a message kint holds already keeps its record, so moving again changes nothing
        kint.import_unread(
            store,
            document_key,
            [messages.comment_message(doc, c) for c in moving_comments],
            read_keys=read_keys,
        )
    shown_by_a_delivery = (
        set(moved.unread_by_path) if _delivers_to_lemonaid(linked.configs) else set()
    )
    cleared = _clear_old_rows(shown_by_a_delivery)
    return _Moved(
        counts={
            "unread_before": len(old.replies),
            "imported_unread": sum(len(ids) for ids in moved.unread_by_path.values()),
            "imported_read": sum(len(ids) for ids in moved.read_by_path.values()),
            "gone": moved.gone,
            "rows_cleared": cleared,
            "turned_on": store.turned_on.isoformat(),
        },
        to_report=[pathlib.Path(path) for path in moved.unread_by_path],
    )


def _text_of(path: pathlib.Path) -> str | None:
    """*path*'s text, or None when it is gone or isn't text. Any other error is raised: it may
    pass, and a reply taken as gone would never be moved."""
    try:
        return path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError, UnicodeDecodeError):
        return None


def _parsed(path: pathlib.Path, text: str | None) -> model.Document | None:
    kind = model.file_kind(str(path))
    return None if kind is None or text is None else parse.parse(text, kind)


def _dismissed_once(old: Old, decided: pathlib.Path) -> set[Reply]:
    """The replies whose inbox row the reader dismissed, as decided the first time, which
    *decided* keeps before any row changes: once the move has marked a row read itself, the
    row says nothing of the reader."""
    try:
        return {Reply(*each) for each in json.loads(decided.read_text(encoding="utf-8"))}
    except FileNotFoundError:
        pass
    found = _dismissed(old)
    _write_whole(decided, json.dumps([list(each) for each in sorted(found)]))
    return found


def _dismissed(old: Old) -> set[Reply]:
    """The replies whose inbox row the reader dismissed. A row lemonaid can't give says
    nothing, so its replies stay unread."""
    row_by_id: dict[int, dict[str, ty.Any] | None] = {}
    for row_id in set(old.row_ids.values()):
        try:
            row_by_id[row_id] = host.row(row_id)
        except host.Unavailable as error:
            _LOG.warning("couldn't ask lemonaid for row %s: %s", row_id, error)
            row_by_id[row_id] = None
    return {
        reply
        for reply in old.replies
        if (row_id := old.row_ids.get((reply.lemon, reply.path))) is not None
        and dismissed(reply, row_by_id[row_id])
    }


def _delivers_to_lemonaid(configs: abc.Iterable[delivery.Delivery]) -> bool:
    return any(
        isinstance(each, delivery.Commands) and "lemonaid-inbox" in each.show for each in configs
    )


def _clear_old_rows(kept_for: abc.Set[str]) -> int:
    """Mark read every unread inbox row marj showed, except those of the files in *kept_for*,
    which a delivery updates in place; how many. Rows lemonaid can't list or read stay, and
    don't hold up the import: without lemonaid there are none, and a row left is one the
    reader can dismiss."""
    try:
        unread_rows = host.unread_rows()
    except host.Unavailable as error:
        _LOG.warning("couldn't list the inbox rows marj showed, so they stay: %s", error)
        return 0
    to_clear = [
        channel
        for channel in unread_rows
        if channel.startswith("marj:")
        and not any(lemonaid_inbox.rows_of(pathlib.Path(path), [channel]) for path in kept_for)
    ]
    cleared = 0
    for channel in to_clear:
        try:
            host.read_row(channel)
        except host.Unavailable as error:
            _LOG.warning("couldn't read the inbox row %s marj showed: %s", channel, error)
            continue
        cleared += 1
    return cleared


def _write_whole(path: pathlib.Path, text: str) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temp, path)
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise
