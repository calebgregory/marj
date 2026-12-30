"""marj's link to kint, which keeps what the reader has read and tells them of new comments.
Each document marj reports is recorded through kint, and kint keeps its deliveries (the
unread file, and any commands in `[[notifications.deliveries]]`) in line with what is
unread in the text marj gives, with the line each comment's thread starts on. marj asks
kint which comments are unread and tells it which ones the reader has read; kint never
reads the files.

The reader has read a comment when they see it in an editor's comments panel, reply below
it, or resolve it. A reply reads the comments above it in its branch, whenever marj next
reads the file. A resolution reads the comments in its branch that the text held when the
reader resolved it (`read_branch`), at that moment, since a reply that arrives later was
never seen.

A comment by one of the reader's own lemons concerns them in any thread. Those are the lemons
that have signed on this machine (`identity.my_lemons`), read each time the store is opened.

A resolution is a message of its own in kint. Editors report only comment ids as seen, so
an unread resolution shows as its comment's id, and seeing that id reads both.

kint keeps its state under marj's (`MARJ_STATE_DIR`, else `~/.local/state/marj`), in `kint/`,
and the default unread file is there too, `kint/unread.md`. With `[notifications] enabled =
false` in marj's config, nothing is unread and no one is told.
"""

import datetime as dt
import os
import pathlib
import typing as ty
from collections import abc, defaultdict

import kint
from kint import delivery
from kint.store import local

from .. import config, identity, upgrades
from . import links, listing, messages, model, threads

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


def observe(
    path: pathlib.Path, text: str, doc: model.Document, mine: identity.Mine
) -> Unread | None:
    """Record the comments *doc*, parsed from *text* of *path*, holds, and bring kint's
    deliveries in line with them; what to show unread. A document whose comments can't be
    told apart, or whose threads can't be read whole, is left alone, since a comment it
    leaves out would count as gone: None, since it says nothing of what was read."""
    settings = config.load()
    if not settings.notifications:
        return NOTHING_UNREAD
    if not _readable_whole(doc):
        return None
    store = _open_store()
    resolved = path.resolve()
    document_key = local.get_document_key(store, resolved)
    found, the_reader = messages.messages(doc), reader(mine)
    _read_what_was_answered(store, document_key, doc, found, the_reader)
    unread = delivery.observe(
        local,
        store,
        _open_deliveries(settings),
        document_key=document_key,
        path=resolved,
        messages=found,
        places=_places(resolved, text, doc),
        reader=the_reader,
    )
    return _unread(doc, unread)


def unread(path: pathlib.Path, doc: model.Document, mine: identity.Mine) -> Unread | None:
    """Record the comments *doc*, a text of *path*, holds, and answer what to show unread,
    without telling anyone: what an editor asks before it shows the threads. It never waits
    on a delivery, so it can run while the editor waits. None when *doc* can't be read whole,
    since that says nothing of what was read."""
    if not config.load().notifications:
        return NOTHING_UNREAD
    if not _readable_whole(doc):
        return None
    store = _open_store()
    document_key = local.get_document_key(store, path.resolve())
    unread_keys = _read_what_was_answered(
        store, document_key, doc, messages.messages(doc), reader(mine)
    )
    return _unread(doc, unread_keys)


def read_branch(
    path: pathlib.Path, doc: model.Document, comment_id: str, mine: identity.Mine
) -> None:
    """The reader resolves *comment_id* in *doc*, the text of *path* they resolved it in: it
    and the replies below it there are read. Call it when they resolve, not after: a reply
    that arrives later wasn't in the text they saw."""
    if not config.load().notifications or not _readable_whole(doc):
        return
    store = _open_store()
    document_key = local.get_document_key(store, path.resolve())
    local.list_unread(store, document_key, messages.messages(doc), reader(mine))
    branch_ids = _branch_ids(doc, comment_id)
    read_keys = [messages.key(c.id, c.at) for c in doc.comments if c.id in branch_ids]
    local.mark_as_read(store, document_key, read_keys, reader(mine))


def mark_seen(
    path: pathlib.Path, doc: model.Document, comment_ids: abc.Iterable[str], mine: identity.Mine
) -> None:
    """The reader has seen *comment_ids* in *doc*, a text of *path*: they, and the resolutions
    of them, are read. It doesn't touch the deliveries; reporting the text after does. A text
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


def unread_by_lemons(
    path: pathlib.Path, doc: model.Document, mine: identity.Mine
) -> list[model.Comment]:
    """The comments lemons wrote in *doc*, a text of *path*, that the reader hasn't read, the
    newest first."""
    if not config.load().notifications or not _readable_whole(doc):
        return []
    store = _open_store()
    document_key = local.get_document_key(store, path.resolve())
    unread = set(
        _read_what_was_answered(store, document_key, doc, messages.messages(doc), reader(mine))
    )
    by_a_lemon = [c for c in doc.comments if c.by_lemon and messages.key(c.id, c.at) in unread]
    return sorted(by_a_lemon, key=lambda c: model.instant(c.at) or _EARLIEST, reverse=True)


def watch_changes() -> kint.Changes | None:
    """A watch on kint for changes anyone commits, this process included, as when another
    editor or the CLI marks a comment read; None when notifications are off."""
    if not config.load().notifications:
        return None
    return local.watch_changes(_open_store())


def _state_dir() -> pathlib.Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return pathlib.Path(state).expanduser() / "kint"


def is_the_readers(author: str, who: model.IdentityKey | None, mine: identity.Mine) -> bool:
    """Whether a comment or resolution signed *author*, by *who* when it has an identity, is
    the reader's, by kint's rule."""
    signer = kint.Author(name=author)
    if who is not None:
        signer["identity"] = who.text()
    return kint.is_readers(signer, reader(mine))


def _open_store() -> kint.LocalStore:
    upgrades.run.before_kint_opens(
        upgrades.run.KintLink(
            kint_dir=_state_dir(),
            open_store=_store,
            reader=lambda: reader(identity.mine(config.load())),
            configs=lambda: _configs(config.load()),
            report=lambda path, text, doc: observe(path, text, doc, identity.mine(config.load())),
        )
    )
    return _store()


def _store() -> kint.LocalStore:
    return local.open_local_store(
        _state_dir() / "kint.db", is_my_lemon=_is_one_of(identity.my_lemons())
    )


def _is_one_of(lemons: abc.Set[model.IdentityKey]) -> kint.IsMyLemon:
    keys = frozenset(lemon.text() for lemon in lemons)

    def is_my_lemon(author: kint.Author) -> bool:
        return author.get("identity") in keys

    return is_my_lemon


def unread_file(settings: config.Config) -> pathlib.Path | None:
    """The unread file an editor opens for the reader: the first configured, else the default,
    or None when deliveries are configured without one, or notifications are off."""
    if not settings.notifications:
        return None
    return next(
        (each.path for each in _configs(settings) if isinstance(each, delivery.UnreadFile)), None
    )


def _configs(settings: config.Config) -> tuple[delivery.Delivery, ...]:
    default = (delivery.UnreadFile(_state_dir() / "unread.md"),)
    return default if settings.deliveries is None else settings.deliveries


def _open_deliveries(settings: config.Config) -> delivery.Deliveries:
    """Opening them waits on their lock, which a slow command can hold for a while, so only
    the calls that tell the reader open them."""
    return delivery.open_deliveries(_state_dir(), _configs(settings))


def _read_what_was_answered(
    store: kint.LocalStore,
    document_key: str,
    doc: model.Document,
    found: list[kint.Message],
    the_reader: kint.Reader,
) -> list[str]:
    """Record *found*, mark read what the reader answered (`_answered_keys`), and answer the
    keys still unread."""
    unread_keys = local.list_unread(store, document_key, found, the_reader)
    answered_unread = _answered_keys(doc, found, the_reader) & set(unread_keys)
    if answered_unread:
        local.mark_as_read(store, document_key, answered_unread, the_reader)
    return [key for key in unread_keys if key not in answered_unread]


def _answered_keys(
    doc: model.Document, found: abc.Sequence[kint.Message], the_reader: kint.Reader
) -> set[str]:
    """The keys of the comments above each of the reader's replies in its branch."""
    by_id = {c.id: c for c in doc.comments}
    author_by_key = {m["key"]: m["author"] for m in found}
    answered: set[str] = set()
    for comment in doc.comments:
        author = author_by_key.get(messages.key(comment.id, comment.at))
        if author is None or comment.re is None or not kint.is_readers(author, the_reader):
            continue
        above = by_id.get(comment.re)
        while above is not None and (key := messages.key(above.id, above.at)) not in answered:
            answered.add(key)
            above = by_id.get(above.re) if above.re is not None else None
    return answered


def _branch_ids(doc: model.Document, comment_id: str) -> set[str]:
    """*comment_id* and every reply below it."""
    replies_by_parent: dict[str, list[str]] = defaultdict(list)
    for comment in doc.comments:
        if comment.re is not None:
            replies_by_parent[comment.re].append(comment.id)
    found, waiting = set[str](), [comment_id]
    while waiting:
        each = waiting.pop()
        if each not in found:
            found.add(each)
            waiting += replies_by_parent[each]
    return found


def _places(path: pathlib.Path, text: str, doc: model.Document) -> dict[str, delivery.Place]:
    """For each message, a link to it (`links`): to its thread's first line, and to its own
    id, or for a resolution, to the comment it resolves, whose key it also gives."""
    starts = listing.line_starts(text)
    found: dict[str, delivery.Place] = {}
    comment_by_id: dict[str, tuple[str, int | None]] = {}  # its key, and its thread's line
    for thread in threads.threads(doc):
        line = None if thread.anchor is None else listing.anchor_lines(starts, thread.anchor)[0]
        waiting = [thread.root]
        while waiting:
            node = waiting.pop()
            key = messages.key(node.comment.id, node.comment.at)
            found[key] = delivery.Place(link=links.link(path, line, node.comment.id))
            comment_by_id[node.comment.id] = (key, line)
            waiting += node.replies
    for resolution in doc.resolutions:
        if (resolved := comment_by_id.get(resolution.resolves)) is not None:
            resolved_key, line = resolved
            found[messages.resolution_key(resolution)] = delivery.Place(
                link=links.link(path, line, resolution.resolves), resolves=resolved_key
            )
    return found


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
