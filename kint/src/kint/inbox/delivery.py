"""One inbox row per document, kept in line with what the reader hasn't read in its current
text. `observe` records a document's messages through a store and then updates the row:
shown with a count while any message is unread, read once none is. Messages are counted
from the text the caller gives, so one that was stripped or deleted leaves the count, and
comes back with it if it comes back.

A row the reader dismissed in the inbox counts as read: the keys it showed, kept in its
metadata, are marked read the next time the document is observed. When lemonaid can't say
whether the row was dismissed, the row is left as it is until it can. Rows are changed one
caller at a time, under a lock that each lemonaid command inherits, so a stale count never
lands after a newer one.

Until lemons sign with identities, every row is under no lemon. A row that can't be shown,
because lemonaid is down, is shown the next time the document is observed.
"""

import contextlib
import datetime as dt
import fcntl
import json
import logging
import pathlib
import sqlite3
import typing as ty
from collections import abc

from .. import state
from ..message import Message, Reader, written_at
from ..store.interface import Store
from . import lemonaid

_LOG: ty.Final = logging.getLogger(__name__)

# marj's own rows used this prefix, so a row it showed is updated rather than doubled.
_CHANNEL_PREFIX: ty.Final = "marj:"
_NO_LEMON: ty.Final = ""
_PREVIEW_LENGTH: ty.Final = 200
_SCHEMA: ty.Final = (
    "CREATE TABLE IF NOT EXISTS shown (channel TEXT PRIMARY KEY, row_id INTEGER,"
    " keys TEXT NOT NULL)"
)

StoreState = ty.TypeVar("StoreState")


class Inbox(ty.NamedTuple):
    """What kint keeps about the rows it has shown, and the lemonaid command it shows them
    with."""

    db_path: pathlib.Path
    lock_path: pathlib.Path
    lemonaid_command: str


class _Shown(ty.NamedTuple):
    row_id: int | None
    keys: frozenset[str]


def open_inbox(
    state_dir: pathlib.Path | None = None, *, lemonaid_command: str = "lemonaid"
) -> Inbox:
    state_dir = state_dir or state.default_state_dir()
    state_dir.mkdir(parents=True, exist_ok=True)
    inbox = Inbox(state_dir / "inbox.db", state_dir / "inbox.lock", lemonaid_command)
    with _locked(inbox), contextlib.closing(sqlite3.connect(inbox.db_path)) as conn:
        conn.execute(_SCHEMA)
        conn.commit()
    return inbox


def channel(path: pathlib.Path, under: str = _NO_LEMON) -> str:
    """The row for *path*'s messages under the lemon *under*: a lemon's channel has no `|`, and
    a path starts with `/`, so no two rows share one."""
    return f"{_CHANNEL_PREFIX}{under}|{path}"


def observe(
    store: Store[StoreState],
    state: StoreState,
    inbox: Inbox,
    *,
    document: str,
    path: pathlib.Path,
    messages: abc.Sequence[Message],
    reader: Reader,
) -> list[str]:
    """Record *messages*, all that *document* holds, and bring its row in line with them; the
    keys of those the reader hasn't read. *path* is the file the row opens, which the caller
    gives, since a document key needn't be a path. A row lemonaid can't show is logged, and
    the keys are still answered."""
    row_channel = channel(path)
    with _locked(inbox) as held, contextlib.closing(sqlite3.connect(inbox.db_path)) as conn:
        shown = _shown(conn, row_channel)
        dismissed = _dismissed_keys(inbox, shown)
        if dismissed is None:  # leave the row as it is, and try again next time
            return store.list_unread(state, document, messages, reader)
        if dismissed:
            store.mark_as_read(state, document, dismissed, reader)
        unread = store.list_unread(state, document, messages, reader)
        untold = {untold.key for untold in store.list_untold(state) if untold.document == document}
        try:
            if not unread:
                if shown is not None:
                    lemonaid.read_row(inbox.lemonaid_command, row_channel, held)
                    conn.execute("DELETE FROM shown WHERE channel = ?", (row_channel,))
            elif shown is None or shown.keys != frozenset(unread) or untold & set(unread):
                row_id = lemonaid.show_row(
                    inbox.lemonaid_command,
                    row_channel,
                    message=_preview_of_newest(messages, unread),
                    name=f"↳ 💬 {_preview(path.name)} · {len(unread)} unread",
                    under=_NO_LEMON,
                    path=path,
                    keys=unread,
                    holding=held,
                )
                conn.execute(
                    "INSERT OR REPLACE INTO shown VALUES (?, ?, ?)",
                    (row_channel, row_id, json.dumps(unread)),
                )
                # the row is up, so what it shows is recorded first: a failure to mark them
                # told then leaves them to be shown again, not a row we can't read back
                conn.commit()
                store.mark_as_told(state, document, untold & set(unread))
            conn.commit()
        except lemonaid.Unavailable as error:
            _LOG.warning("couldn't update the inbox row for %s: %s", path, error)
    return unread


@contextlib.contextmanager
def _locked(inbox: Inbox) -> abc.Iterator[int]:
    with inbox.lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield lock.fileno()


def _shown(conn: sqlite3.Connection, row_channel: str) -> _Shown | None:
    found = conn.execute(
        "SELECT row_id, keys FROM shown WHERE channel = ?", (row_channel,)
    ).fetchone()
    return None if found is None else _Shown(found[0], frozenset(json.loads(found[1])))


def _dismissed_keys(inbox: Inbox, shown: _Shown | None) -> list[str] | None:
    """The keys a row showed, when the reader has marked it read in the inbox; None when
    lemonaid can't say, since updating the row then could undo a dismissal. A snoozed row
    isn't read."""
    if shown is None or shown.row_id is None:
        return []
    try:
        there = lemonaid.row(inbox.lemonaid_command, shown.row_id)
    except (lemonaid.Unavailable, ValueError):
        return None
    if there is None or there.get("status") != "read":
        return []
    metadata = there.get("metadata")
    keys = metadata.get("keys") if isinstance(metadata, dict) else None
    return [key for key in keys if isinstance(key, str)] if isinstance(keys, list) else []


def _preview_of_newest(messages: abc.Sequence[Message], unread: abc.Sequence[str]) -> str:
    unread_keys = set(unread)
    newest = max(
        (m for m in messages if m["key"] in unread_keys),
        key=lambda m: written_at(m) or dt.datetime.min.replace(tzinfo=dt.UTC),
    )
    name = _preview(newest["author"]["name"])
    if newest["kind"] == "resolution":
        return f"{name} resolved a thread"
    first_line = newest["body"].strip().splitlines()[0] if newest["body"].strip() else ""
    return f"{name}: {_preview(first_line)}"


def _preview(text: str) -> str:
    """One line of *text*, without control characters, short enough for a command argument."""
    flat = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(flat.split())[:_PREVIEW_LENGTH]
