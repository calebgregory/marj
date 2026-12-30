"""The local store: whether the reader has been told of each message, and whether they have
read it, in a SQLite database on this machine. The module implements `interface.Store` for
its `LocalStore`.

The store records a message once, by its document and key, whichever caller gives it
first: marj's editors through `list_unread`, or a host that observed the change. Recording
never changes a record, so a message marked read stays read. "Unread" and "told" are kept
apart: an editor may record a message before any host has told the reader of it, and the
host still finds it untold.

A message written before the store was turned on never notifies: it is recorded as read.
When the store meets a document it has no records for, a message that matches one recorded
under another document (same key and author) takes that record's state, so a moved or
copied file keeps its read state without the store having to see the move.
"""

import contextlib
import datetime as dt
import os
import pathlib
import sqlite3
import time
import typing as ty
from collections import abc

from .. import filters, state
from ..message import Message, Reader, Reason, written_at
from .interface import Changes, Untold

_SCHEMA: ty.Final = (
    "CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS messages (document_key TEXT NOT NULL, kind TEXT NOT NULL,"
    " key TEXT NOT NULL, author_identity TEXT, author_name TEXT NOT NULL,"
    " unread INTEGER NOT NULL, told INTEGER NOT NULL, reasons TEXT NOT NULL,"
    " PRIMARY KEY (document_key, key))",
    # finds a message's copies under other documents, for a document the store doesn't know
    "CREATE INDEX IF NOT EXISTS messages_by_key ON messages (key)",
)
_TURNED_ON: ty.Final = "turned_on"
_LOCK_TIMEOUT_SECONDS: ty.Final = 30.0
_WAL_RETRY_SECONDS: ty.Final = 0.01
_REASON_SEPARATOR: ty.Final = ","


def default_db_path() -> pathlib.Path:
    return state.default_state_dir() / "kint.db"


class _Record(ty.NamedTuple):
    unread: bool
    told: bool
    reasons: tuple[Reason, ...]


_READ: ty.Final = _Record(unread=False, told=True, reasons=())


class LocalStore(ty.NamedTuple):
    """A SQLite database on this machine, which holds one reader's state, so its records
    aren't kept by reader. Safe for several processes at once. Open one with
    `open_local_store`.

    *turned_on* is when the reader turned kint on, which decides which messages are too old
    to notify. *is_my_lemon* says whether an author is one of the reader's own lemons."""

    db_path: pathlib.Path
    turned_on: dt.datetime
    is_my_lemon: filters.IsMyLemon


def open_local_store(
    db_path: pathlib.Path | None = None,
    *,
    turned_on: dt.datetime | None = None,
    is_my_lemon: filters.IsMyLemon = filters.no_lemon_is_mine,
) -> LocalStore:
    """Create the store's database unless it exists. *turned_on*, which defaults to now, is
    kept from the store's first opening, and later ones don't change it."""
    db_path = db_path or default_db_path()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    stored_turned_on = _open(db_path, turned_on or dt.datetime.now(dt.UTC))
    return LocalStore(db_path=db_path, turned_on=stored_turned_on, is_my_lemon=is_my_lemon)


def _connect(db_path: pathlib.Path) -> sqlite3.Connection:
    """A connection in WAL mode, so readers don't wait on a writer. Turning WAL on in a new
    database takes a lock that SQLite's busy timeout doesn't wait for, so when several
    processes open a new store at once, all but one are refused: they retry, up to the
    same timeout as any other lock."""
    deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
    while True:
        conn = sqlite3.connect(db_path, timeout=_LOCK_TIMEOUT_SECONDS, isolation_level=None)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as error:
            conn.close()
            if "locked" not in str(error) or time.monotonic() >= deadline:
                raise
            time.sleep(_WAL_RETRY_SECONDS)
            continue
        return conn


@contextlib.contextmanager
def _writing(db_path: pathlib.Path) -> abc.Iterator[sqlite3.Connection]:
    """A change, committed whole or not at all. It takes the write lock before it reads, so
    no other writer can change what it read before it commits."""
    conn = _connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
    finally:
        conn.close()


def set_turned_on(state: LocalStore, turned_on: dt.datetime) -> LocalStore:
    """*state* turned on at *turned_on*, kept for every later opening: for a caller that moves
    the reader from a store kint replaces, and knows when kint took over from it. Only
    messages recorded afterwards are judged by it; a record already made keeps its state."""
    with _writing(state.db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO settings VALUES (?, ?)",
            (_TURNED_ON, turned_on.astimezone(dt.UTC).isoformat()),
        )
    return state._replace(turned_on=turned_on.astimezone(dt.UTC))


def _open(db_path: pathlib.Path, turned_on: dt.datetime) -> dt.datetime:
    """Create the schema and keep *turned_on* unless the store has a time already. A store
    that has both writes nothing, so opening one never waits on a writer."""
    conn = _connect(db_path)
    try:
        stored = _stored_turned_on(conn)
    finally:
        conn.close()
    if stored is not None:
        return stored
    with _writing(db_path) as conn:
        for statement in _SCHEMA:
            conn.execute(statement)
        conn.execute(
            "INSERT OR IGNORE INTO settings VALUES (?, ?)",
            (_TURNED_ON, turned_on.astimezone(dt.UTC).isoformat()),
        )
        stored = _stored_turned_on(conn)
    assert stored is not None
    return stored


def _stored_turned_on(conn: sqlite3.Connection) -> dt.datetime | None:
    try:
        row = conn.execute("SELECT value FROM settings WHERE name = ?", (_TURNED_ON,)).fetchone()
    except sqlite3.OperationalError:  # no schema yet
        return None
    return None if row is None else dt.datetime.fromisoformat(row[0])


def get_document_key(state: LocalStore, path: str | os.PathLike[str]) -> str:
    """The local store names a document by its resolved path."""
    return str(pathlib.Path(path).resolve())


def list_unread(
    state: LocalStore, document_key: str, messages: abc.Sequence[Message], reader: Reader
) -> list[str]:
    """Record each of *messages*, all that *document_key* holds, that the store hasn't seen, and
    answer the keys of those the reader hasn't read, in their order. Whether a message
    concerns the reader is decided once, from the messages given when it is first recorded,
    so a caller that leaves out the rest of its thread decides it wrongly for good. One
    transaction, so whichever of an editor and a host comes first records a message, and the
    other finds the record."""
    threads_reader_takes_part_in = filters.threads_taken_part_in(messages, reader)

    def first_record(
        conn: sqlite3.Connection, message: Message, document_is_known: bool
    ) -> _Record:
        if (
            not document_is_known
            and (copied := _copied_record(conn, document_key, message)) is not None
        ):
            return copied
        at = written_at(message)
        if at is None or at < state.turned_on:
            return _READ
        reasons = filters.reasons(
            message,
            reader,
            threads_reader_takes_part_in=threads_reader_takes_part_in,
            is_my_lemon=state.is_my_lemon,
        )
        return _Record(unread=bool(reasons), told=not reasons, reasons=tuple(reasons))

    with _writing(state.db_path) as conn:
        recorded = _recorded(conn, document_key)
        document_is_known = bool(recorded)
        for message in messages:
            if message["key"] not in recorded:
                _insert(conn, document_key, message, first_record(conn, message, document_is_known))
                recorded.add(message["key"])
        unread = {
            key
            for (key,) in conn.execute(
                "SELECT key FROM messages WHERE document_key = ? AND unread = 1", (document_key,)
            )
        }
    return [m["key"] for m in messages if m["key"] in unread]


def mark_as_read(
    state: LocalStore, document_key: str, keys: abc.Iterable[str], reader: Reader
) -> None:
    """Mark *keys* read. A key the store hasn't recorded is skipped."""
    with _writing(state.db_path) as conn:
        conn.executemany(
            "UPDATE messages SET unread = 0 WHERE document_key = ? AND key = ?",
            [(document_key, key) for key in set(keys)],
        )


def list_untold(state: LocalStore) -> list[Untold]:
    """The unread messages no host has told the reader of. A host tells the reader first, and
    calls `mark_as_told` after, so a host that stops between the two tells them twice rather
    than never."""
    conn = _connect(state.db_path)
    try:
        rows = conn.execute(
            "SELECT document_key, kind, key, reasons FROM messages WHERE unread = 1 AND told = 0"
        ).fetchall()
    finally:
        conn.close()
    return [
        Untold(document_key, kind, key, _reasons(reasons))
        for document_key, kind, key, reasons in rows
    ]


def mark_as_told(state: LocalStore, document_key: str, keys: abc.Iterable[str]) -> None:
    with _writing(state.db_path) as conn:
        conn.executemany(
            "UPDATE messages SET told = 1 WHERE document_key = ? AND key = ?",
            [(document_key, key) for key in set(keys)],
        )


def import_unread(
    state: LocalStore,
    document_key: str,
    messages: abc.Iterable[Message],
    read_keys: abc.Collection[str] = (),
) -> None:
    """Record *messages* as they were in a store kint replaces: unread, but those in
    *read_keys* read, and all already told. A message the store has recorded already keeps its
    record, so importing again changes nothing."""
    with _writing(state.db_path) as conn:
        for message in messages:
            unread = message["key"] not in read_keys
            _insert(conn, document_key, message, _Record(unread=unread, told=True, reasons=()))


class _DataVersionWatch:
    """SQLite's `data_version`, on a connection kept open for it, changes only when another
    connection commits, and a transaction that writes nothing commits no change. Asking it
    reads shared memory, not the database, so a caller can ask often."""

    def __init__(self, db_path: pathlib.Path) -> None:
        self._conn = _connect(db_path)
        self._seen = self._data_version()

    def _data_version(self) -> int:
        return int(self._conn.execute("PRAGMA data_version").fetchone()[0])

    def changed(self) -> bool:
        now = self._data_version()
        changed, self._seen = now != self._seen, now
        return changed

    def close(self) -> None:
        self._conn.close()


def watch_changes(state: LocalStore) -> Changes:
    """A watch on the database's changes; close it when done. Each call opens a connection,
    so keep one watch rather than opening one each time you ask, and use it on the thread
    that opened it, as SQLite requires of a connection."""
    return _DataVersionWatch(state.db_path)


def _recorded(conn: sqlite3.Connection, document_key: str) -> set[str]:
    return {
        key
        for (key,) in conn.execute(
            "SELECT key FROM messages WHERE document_key = ?", (document_key,)
        )
    }


def _copied_record(conn: sqlite3.Connection, document_key: str, message: Message) -> _Record | None:
    """The state of the same message recorded under other documents: the same key, and the
    same author, by identity when both name one, since a renamed person is still themselves,
    and by name otherwise. Read if any copy was read, and told if any copy was told."""
    identity = message["author"].get("identity")
    rows = conn.execute(
        "SELECT unread, told, reasons FROM messages WHERE key = ? AND document_key != ?"
        " AND CASE WHEN author_identity IS NOT NULL AND ? IS NOT NULL"
        " THEN author_identity = ? ELSE author_name = ? END",
        (message["key"], document_key, identity, identity, message["author"]["name"]),
    ).fetchall()
    if not rows:
        return None
    return _Record(
        unread=all(unread for unread, _, _ in rows),
        told=any(told for _, told, _ in rows),
        reasons=_reasons(rows[0][2]),
    )


def _insert(conn: sqlite3.Connection, document_key: str, message: Message, record: _Record) -> None:
    conn.execute(
        "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (
            document_key,
            message["kind"],
            message["key"],
            message["author"].get("identity"),
            message["author"]["name"],
            record.unread,
            record.told,
            _REASON_SEPARATOR.join(record.reasons),
        ),
    )


def _reasons(stored: str) -> tuple[Reason, ...]:
    return tuple(ty.cast(Reason, reason) for reason in stored.split(_REASON_SEPARATOR) if reason)
