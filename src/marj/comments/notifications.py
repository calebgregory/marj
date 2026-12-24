"""marj's link to kint, which keeps what the reader has read and tells them of new comments.
Each document marj reports is recorded through kint, and kint keeps its inbox row in line
with what is unread in the text marj gives. marj asks kint which comments are unread and
tells it which ones the reader has seen; kint never reads the files.

A resolution is a message of its own in kint. Editors report only comment ids as seen, so
an unread resolution shows as its comment's id, and seeing that id reads both.

kint keeps its state under marj's (`MARJ_STATE_DIR`, else `~/.local/state/marj`), in `kint/`.
With `notifications = false` in marj's config, nothing is unread and no one is told.
"""

import datetime as dt
import os
import pathlib
import typing as ty
from collections import abc

import kint
from kint.inbox import delivery
from kint.store import local

from .. import config, host, identity
from . import messages, model

_EARLIEST: ty.Final = dt.datetime.min.replace(tzinfo=dt.UTC)


class UnreadResolution(ty.TypedDict):
    resolves: str
    author: str
    by: ty.Literal["lemon", "person"]


class Unread(ty.NamedTuple):
    """What to show unread: the ids of comments, each its own or one an unread resolution
    resolves, and those resolutions, so an editor can say who resolved what."""

    comment_ids: list[str]
    resolutions: list[UnreadResolution]


NOTHING_UNREAD: ty.Final = Unread([], [])


def reader(mine: identity.Mine) -> kint.Reader:
    return kint.Reader(
        identities=frozenset(each.text() for each in mine if isinstance(each, model.IdentityKey)),
        names=frozenset(each for each in mine if isinstance(each, str)),
    )


def observe(path: pathlib.Path, doc: model.Document, mine: identity.Mine) -> Unread | None:
    """Record the comments *doc*, a text of *path*, holds, and bring its inbox row in line
    with them; what to show unread. A document whose comments can't be told apart, or whose
    threads can't be read whole, is left alone, since a comment it leaves out would count as
    gone: None, since it says nothing of what was read."""
    if not config.load().notifications:
        return NOTHING_UNREAD
    if not _readable_whole(doc):
        return None
    store = _open_store()
    resolved = path.resolve()
    unread = delivery.observe(
        local,
        store,
        _open_inbox(),
        document=local.get_document_key(store, resolved),
        path=resolved,
        messages=messages.messages(doc),
        reader=reader(mine),
    )
    return _unread(doc, unread)


def unread(path: pathlib.Path, doc: model.Document, mine: identity.Mine) -> Unread | None:
    """Record the comments *doc*, a text of *path*, holds, and answer what to show unread,
    without telling anyone: what an editor asks before it shows the threads. It never waits
    on lemonaid, so it can run while the editor waits. None when *doc* can't be read whole,
    since that says nothing of what was read."""
    if not config.load().notifications:
        return NOTHING_UNREAD
    if not _readable_whole(doc):
        return None
    store = _open_store()
    resolved = path.resolve()
    unread_keys = local.list_unread(
        store, local.get_document_key(store, resolved), messages.messages(doc), reader(mine)
    )
    return _unread(doc, unread_keys)


def mark_seen(
    path: pathlib.Path, doc: model.Document, comment_ids: abc.Iterable[str], mine: identity.Mine
) -> None:
    """The reader has seen *comment_ids* in *doc*, a text of *path*: they, and the resolutions
    of them, are read. It doesn't touch the inbox row; reporting the text after does. A text
    whose threads can't be read whole still names these comments; one where two share an id
    doesn't say which was read."""
    if not config.load().notifications or not _ids_are_unique(doc):
        return
    store = _open_store()
    seen_ids = set(comment_ids)
    read_keys = [
        *(messages.key(c.id, c.at) for c in doc.comments if c.id in seen_ids),
        *(messages.resolution_key(r) for r in doc.resolutions if r.resolves in seen_ids),
    ]
    resolved = path.resolve()
    local.mark_as_read(store, local.get_document_key(store, resolved), read_keys, reader(mine))


def newest_unread_by_a_lemon(
    path: pathlib.Path, doc: model.Document, mine: identity.Mine
) -> str | None:
    """The id of the newest comment a lemon wrote in *doc*, a text of *path*, that the reader
    hasn't read. Which lemon wrote it is unknown until lemons sign with identities."""
    if not config.load().notifications or not _readable_whole(doc):
        return None
    store = _open_store()
    resolved = path.resolve()
    unread = set(
        local.list_unread(
            store,
            local.get_document_key(store, resolved),
            messages.messages(doc),
            reader(mine),
        )
    )
    by_a_lemon = [c for c in doc.comments if c.by_lemon and messages.key(c.id, c.at) in unread]
    newest = max(by_a_lemon, key=lambda c: model.instant(c.at) or _EARLIEST, default=None)
    return newest.id if newest is not None else None


def _state_dir() -> pathlib.Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return pathlib.Path(state).expanduser() / "kint"


def _open_store() -> kint.LocalStore:
    return local.open_local_store(_state_dir() / "kint.db")


def _open_inbox() -> delivery.Inbox:
    """Opening it waits on the inbox's lock, which a slow lemonaid can hold for a while, so
    only the calls that tell the reader open it."""
    return delivery.open_inbox(_state_dir(), lemonaid_command=host.lemonaid_command())


def _ids_are_unique(doc: model.Document) -> bool:
    return len({c.id for c in doc.comments}) == len(doc.comments)


def _readable_whole(doc: model.Document) -> bool:
    threads_read_whole = not any(e.kind in ("section", "record") for e in doc.errors)
    return threads_read_whole and _ids_are_unique(doc)


def _unread(doc: model.Document, unread_keys: abc.Sequence[str]) -> Unread:
    """The comment each unread message shows as, its own or for a resolution the comment it
    resolves, in the order of *unread_keys*, each once; and the unread resolutions."""
    resolution_by_key = {messages.resolution_key(r): r for r in doc.resolutions}
    id_by_key = {
        **{messages.key(c.id, c.at): c.id for c in doc.comments},
        **{key: r.resolves for key, r in resolution_by_key.items()},
    }
    return Unread(
        list(dict.fromkeys(id_by_key[key] for key in unread_keys if key in id_by_key)),
        [
            UnreadResolution(
                resolves=r.resolves, author=r.author, by="lemon" if r.by_lemon else "person"
            )
            for key in unread_keys
            if (r := resolution_by_key.get(key)) is not None
        ],
    )
