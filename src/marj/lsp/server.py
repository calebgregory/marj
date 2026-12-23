"""`marj lsp`: the language server an editor starts over stdio for review comments.

It parses each open Python, Markdown and HTML document on every change, publishes a diagnostic
at each anchor and format error, and sends `marj/threads` when a document's comments
change. Editor commands (`marj.comment`, `marj.reply`, `marj.resolve`,
`marj.delete`, `marj.reanchor`) come back as `workspace/applyEdit`, so only the server edits the
threads; `marj.refresh` sends the threads again, and `marj.seen` marks a file's
inbox row read. Comments that arrive by sync, in an open document or (`marj.scan`) in a file
the editor saw change on disk, become unread when the reader should hear of them
(`comments.notice.arrived`).

    documents   the server and its open documents
    sync        whether a buffer and its file still agree
    editing     sending an edit to the editor and waiting for it to show
    bridge      the socket lemons reach the server through
"""

import asyncio
import concurrent.futures
import functools
import logging
import pathlib
import typing as ty
from collections import abc

from lsprotocol import types
from pygls import uris
from pygls.exceptions import JsonRpcException

from .. import config, identity
from ..comments import edits, model, notice, operations, parse
from . import bridge, documents, editing, positions, publish, sync
from .documents import CommentsServer, Refused

_LOG: ty.Final = logging.getLogger(__name__)
# Changes to the inbox rows wait on lemonaid (`comments.notice`), which can be slow or down,
# so they run here, in order, and never hold up the editor or the socket lemons write
# through.
_INBOX: ty.Final = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="inbox")
THREADS: ty.Final = "marj/threads"
COMMENT: ty.Final = "marj.comment"
REPLY: ty.Final = "marj.reply"
RESOLVE: ty.Final = "marj.resolve"
DELETE: ty.Final = "marj.delete"  # the editor's alone: the CLI and its socket can't delete
REANCHOR: ty.Final = "marj.reanchor"  # the editor's alone, like delete
REFRESH: ty.Final = "marj.refresh"
SEEN: ty.Final = "marj.seen"
SCAN: ty.Final = "marj.scan"
# LSP's RequestFailed: the request was well formed, and the server declined it.
_REQUEST_FAILED: ty.Final = -32803


def build() -> CommentsServer:
    server = CommentsServer()

    @server.feature(types.INITIALIZE)
    def initialize(ls: CommentsServer, params: types.InitializeParams) -> None:
        """A client may give the person's identity from a provider it knows
        (`initializationOptions.identity`, `{source, id, name, email?}`), as the Obsidian
        plugin gives the Relay login: marj remembers it for the whole machine
        (`marj.identity`). One it can't use is logged and skipped."""
        options = params.initialization_options
        given = options.get("identity") if isinstance(options, dict) else None
        if given is None:
            return
        try:
            identity.remember(identity.from_client(given))
        except (ValueError, OSError) as error:
            _LOG.warning("couldn't keep the identity the editor gave: %s", error)

    @server.feature(types.INITIALIZED)
    async def initialized(ls: CommentsServer, _: types.InitializedParams) -> None:
        await bridge.start(ls)

    @server.feature(types.SHUTDOWN)
    def shutdown(ls: CommentsServer, _: None) -> None:
        bridge.stop(ls)

    @server.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def did_open(ls: CommentsServer, params: types.DidOpenTextDocumentParams) -> None:
        ls.forget(params.text_document.uri)
        _refresh(ls, params.text_document.uri)

    @server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def did_change(ls: CommentsServer, params: types.DidChangeTextDocumentParams) -> None:
        _refresh(ls, params.text_document.uri)

    @server.feature(types.TEXT_DOCUMENT_DID_SAVE)
    def did_save(ls: CommentsServer, params: types.DidSaveTextDocumentParams) -> None:
        if (document := documents.managed(ls, params.text_document.uri)) is not None:
            _note_removed(ls, document)
            sync.note(ls, document)

    @server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def did_close(ls: CommentsServer, params: types.DidCloseTextDocumentParams) -> None:
        ls.forget(params.text_document.uri)
        ls.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(uri=params.text_document.uri, diagnostics=[])
        )

    @server.command(COMMENT)
    @_refusals_as_errors
    async def comment(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, range, body}`. Anchors a thread on the range."""
        uri, body = _argument(arguments, "uri", str), _argument(arguments, "body", str)
        lsp_range = _argument(arguments, "range", dict)
        document = documents.open_by_uri(ls, uri)
        who = identity.signing(config.load(), _path_of(document))

        def change(text: str, kind: model.FileKind, comment_id: str | None) -> editing.Change:
            codec = documents.codec(ls, text)
            start, end = (codec.offset(_position(lsp_range, end)) for end in ("start", "end"))
            added = edits.add_comment(
                text,
                kind,
                start,
                end,
                author=who.name,
                signer=who.signer(),
                body=body,
                comment_id=comment_id,
            )
            return editing.Change(
                added.edits, added.comment_id, editing.has_comment(kind, added.comment_id)
            )

        return {"id": await editing.apply(ls, document, change, retry=False)}

    @server.command(REPLY)
    @_refusals_as_errors
    async def reply(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, re, body, span?, quote?}`, `span` a `[start, end]` range of
        characters in the body of the comment `re` names, and `quote` the text the client saw
        there. We refuse when the parent no longer says that in the document we edit, since a
        client's view of it can lag behind its buffer."""
        uri, body = _argument(arguments, "uri", str), _argument(arguments, "body", str)
        re_ = _argument(arguments, "re", str)
        span = _span(arguments[0].get("span") if arguments else None)
        quote = arguments[0].get("quote") if arguments else None
        if quote is not None and (span is None or not isinstance(quote, str)):
            raise Refused("`quote` is a string, and comes with `span`")
        document = documents.open_by_uri(ls, uri)
        who = identity.signing(config.load(), _path_of(document))

        def change(text: str, kind: model.FileKind, comment_id: str | None) -> editing.Change:
            parent = parse.parse(text, kind).comment(re_)
            quoted_text_changed = (
                span is not None
                and quote is not None
                and parent is not None
                and parent.body[span[0] : span[1]] != quote
            )
            if quoted_text_changed:
                raise Refused(
                    "the comment you replied about no longer says what you selected;"
                    " select it again",
                    "moved",
                )
            added = edits.reply(
                text,
                kind,
                re_,
                author=who.name,
                signer=who.signer(),
                body=body,
                span=span,
                comment_id=comment_id,
            )
            return editing.Change(
                added.edits, added.comment_id, editing.has_comment(kind, added.comment_id)
            )

        return {"id": await editing.apply(ls, document, change)}

    @server.command(RESOLVE)
    @_refusals_as_errors
    async def resolve(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, id}`."""
        uri, comment_id = _argument(arguments, "uri", str), _argument(arguments, "id", str)
        document = documents.open_by_uri(ls, uri)
        who = identity.signing(config.load(), _path_of(document))
        at = edits.now()

        def change(text: str, kind: model.FileKind, _: str | None) -> editing.Change:
            # a person's resolution, signed as their comments are; a lemon's comes through
            # the bridge as an `operations.Resolve`
            resolved = edits.resolve(
                text, kind, comment_id, author=who.name, at=at, signer=who.signer()
            )
            return editing.Change(
                [resolved],
                None,
                lambda now: operations.resolution_landed(
                    now,
                    kind,
                    resolves=comment_id,
                    author=who.name,
                    at=at,
                    who=who.key(),
                    by_lemon=False,
                ),
            )

        await editing.apply(ls, document, change)
        return {}

    @server.command(DELETE)
    @_refusals_as_errors
    async def delete(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, id}`. Deletes the comment, every reply below it and their
        resolutions, and a first comment's markers. A person's command only: the bridge
        that carries a lemon's operations has no delete."""
        uri, comment_id = _argument(arguments, "uri", str), _argument(arguments, "id", str)

        def change(text: str, kind: model.FileKind, _: str | None) -> editing.Change:
            gone = lambda now: parse.parse(now, kind).comment(comment_id) is None  # noqa: E731
            return editing.Change(edits.delete(text, kind, comment_id), None, gone)

        await editing.apply(ls, documents.open_by_uri(ls, uri), change, retry=False)
        return {}

    @server.command(REANCHOR)
    @_refusals_as_errors
    async def reanchor(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, id, range}`. Moves thread `id`'s anchor to the range."""
        uri, comment_id = _argument(arguments, "uri", str), _argument(arguments, "id", str)
        lsp_range = _argument(arguments, "range", dict)

        def change(text: str, kind: model.FileKind, _: str | None) -> editing.Change:
            codec = documents.codec(ls, text)
            start, end = (codec.offset(_position(lsp_range, end)) for end in ("start", "end"))
            moved = edits.reanchor(text, kind, comment_id, start, end)
            after = edits.apply(text, moved)
            where = lambda now: now == after  # noqa: E731
            return editing.Change(moved, None, where)

        document = documents.open_by_uri(ls, uri)
        await editing.apply(ls, document, change, retry=False)
        # the comments and anchor ids are the same, so nothing would send the new places
        ls.sent_keys.pop(documents.key(document.uri), None)
        _refresh(ls, document.uri)
        return {}

    @server.command(REFRESH)
    @_refusals_as_errors
    async def refresh(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri}`. Sends the threads again even when nothing that decides
        whether to send them changed: the client asks when its buffer no longer holds a
        marker where the last notification put it, as after moving markers by hand."""
        uri = _argument(arguments, "uri", str)
        if (document := documents.managed(ls, uri)) is not None:
            ls.sent_keys.pop(documents.key(document.uri), None)
            _refresh(ls, uri)
        return {}

    @server.command(SEEN)
    @_refusals_as_errors
    async def seen(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, ids}`. The person has seen these comments; the file's inbox row
        (see `comments.notice`) is marked read once it lists none they haven't."""
        uri, ids = _argument(arguments, "uri", str), _argument(arguments, "ids", list)
        if (document := documents.managed(ls, uri)) is not None and document.path:
            read = [i for i in ids if isinstance(i, str)]
            _in_background(notice.seen, pathlib.Path(document.path), read)
        return {}

    @server.command(SCAN)
    @_refusals_as_errors
    async def scan(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri}`. The file changed on disk, as when a sync wrote someone's
        comment into a note no editor has open: check it for comments that arrived. An open
        document is checked as it changes, so it is left alone here."""
        uri = _argument(arguments, "uri", str)
        if documents.managed(ls, uri) is not None:
            return {}
        path = pathlib.Path(uris.to_fs_path(uri) or "")
        kind = model.file_kind(str(path.resolve()))
        if kind is None:
            return {}
        _in_background(_check_disk, path, kind, _mine())
        return {}

    return server


def _refresh(ls: CommentsServer, uri: str) -> None:
    document = documents.managed(ls, uri)
    if document is None or (kind := documents.kind(document)) is None:
        return
    sync.note(ls, document)
    key = documents.key(document.uri)
    doc = parse.parse(document.source, kind)
    _repair_shared_ids(ls, document, kind, doc)
    _check_arrivals(ls, document, doc)
    codec = documents.codec(ls, document.source)
    ls.text_document_publish_diagnostics(
        types.PublishDiagnosticsParams(
            uri=document.uri, version=document.version, diagnostics=publish.diagnostics(doc, codec)
        )
    )
    threads_key = publish.threads_key(doc, document.source)
    if ls.sent_keys.get(key) != threads_key:
        ls.sent_keys[key] = threads_key
        unread = _unread(document)
        ls.sent_unread[key] = unread
        ls.protocol.notify(
            THREADS,
            publish.threads_params(
                document.uri,
                document.version,
                document.source,
                doc,
                codec,
                unread,
                config.load(),
            ),
        )
    ls.changed.setdefault(key, asyncio.Event()).set()


def _repair_shared_ids(
    ls: CommentsServer, document: documents.TextDocument, kind: model.FileKind, doc: model.Document
) -> None:
    """When a change leaves two different comments with one id, as when a sync brings in
    comments someone made apart, give one of them a new id (`edits.repair_duplicate_ids`),
    as an edit to the buffer, which the editor saves when it saves the buffer. Nothing is
    asked of the person. The repair goes by the document's text as it last was with every
    id its own, so a document that opened with an id shared already keeps its error."""
    key = documents.key(document.uri)
    ids_shared = len({c.id for c in doc.comments}) < len(doc.comments)
    if not ids_shared:
        ls.unshared_text[key] = document.source
        return
    before = ls.unshared_text.get(key)
    pending = ls.repairing.get(key)
    if before is None or (pending is not None and pending[0] is document):
        return
    if not edits.repair_duplicate_ids(document.source, kind, before):
        return

    def change(text: str, kind: model.FileKind, _: str | None) -> editing.Change:
        repaired = lambda now: not edits.repair_duplicate_ids(now, kind, before)  # noqa: E731
        return editing.Change(edits.repair_duplicate_ids(text, kind, before), None, repaired)

    async def repair() -> None:
        try:
            await editing.apply(ls, document, change)
        except Refused as refusal:
            _LOG.warning("couldn't give a comment in %s a new id: %s", document.uri, refusal)
        finally:
            if ls.repairing.get(key, (None,))[0] is document:
                del ls.repairing[key]

    ls.repairing[key] = (document, asyncio.get_running_loop().create_task(repair()))


class _CommandRefused(JsonRpcException):
    CODE = _REQUEST_FAILED


_Command = abc.Callable[..., abc.Awaitable[dict[str, ty.Any]]]


def _refusals_as_errors(command: _Command) -> _Command:
    """Answer a refusal with its reason as the error's message, and `data.reason` for a
    client that acts on it (`documents.Refused`), rather than pygls's internal error with
    the exception's type and traceback."""

    @functools.wraps(command)
    async def refusing(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        try:
            return await command(ls, *arguments)
        except Refused as refusal:
            raise _CommandRefused(str(refusal), data={"reason": refusal.reason}) from None

    return refusing


_Field = ty.TypeVar("_Field")


def _argument(arguments: tuple[ty.Any, ...], name: str, of_type: type[_Field]) -> _Field:
    value = arguments[0].get(name) if arguments and isinstance(arguments[0], dict) else None
    if not isinstance(value, of_type):
        raise Refused(f"the command needs `{name}`")
    return value


def _position(lsp_range: dict[str, ty.Any], end: str) -> positions.Position:
    point = lsp_range.get(end)
    if not isinstance(point, dict):
        raise Refused(f"the range needs `{end}`")
    return positions.Position(int(point["line"]), int(point["character"]))


def _span(raw: object) -> tuple[int, int] | None:
    if raw is None:
        return None
    if not (isinstance(raw, list) and len(raw) == 2 and all(isinstance(n, int) for n in raw)):
        raise Refused("`span` is `[start, end]`")
    return raw[0], raw[1]


def main() -> None:
    build().start_io()


def _note_removed(ls: CommentsServer, document: documents.TextDocument) -> None:
    """The comments the file held since its last save that this save left out can't be
    read any more: drop them from its inbox rows. What it holds now is what the next save
    compares with. An inbox we can't read keeps them."""
    kind = documents.kind(document)
    uri = documents.key(document.uri)
    held = ls.held_since_save.get(uri)
    ls.held_since_save[uri] = notice.comment_ids(document.source, kind) if kind else None
    if held is None or kind is None or not document.path:
        return
    _in_background(notice.removed, pathlib.Path(document.path), held, document.source, kind)


_Result = ty.TypeVar("_Result")


def _in_background(
    change: abc.Callable[..., _Result], *args: ty.Any
) -> concurrent.futures.Future[_Result]:
    """Run an inbox change on `_INBOX`; a failure is logged, and the row stays pending for the
    next change to show."""

    def logged(done: concurrent.futures.Future[_Result]) -> None:
        if (error := done.exception()) is not None:
            _LOG.warning("couldn't update the inbox rows: %s", error, exc_info=error)

    running = _INBOX.submit(change, *args)
    running.add_done_callback(logged)
    return running


def _path_of(document: documents.TextDocument) -> pathlib.Path | None:
    return pathlib.Path(document.path) if document.path else None


def _mine() -> identity.Mine:
    """The names and identity keys the reader's comments may carry (`identity.mine`)."""
    return identity.mine(config.load())


def _check_disk(path: pathlib.Path, kind: model.FileKind, mine: identity.Mine) -> None:
    """Check the file on disk for comments that arrived (`notice.arrived`), reading it when
    the check runs, not when it was asked for, so a check queued behind others never takes
    an older text for the file as it is."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        _LOG.warning("couldn't check %s for new comments: %s", path, error)
        return
    notice.arrived(path, parse.parse(text, kind), mine)


def _check_arrivals(
    ls: CommentsServer, document: documents.TextDocument, doc: model.Document
) -> None:
    """Check an open document for comments that arrived (`notice.arrived`) when the comments
    it holds change, then send its threads again if what is unread differs from what they
    last carried, so its unread marks show; another editor's server may have recorded the
    arrival first. A document whose threads can't be read whole isn't checked, nor taken as
    checked, so the same comments are checked once it reads whole again."""
    key = documents.key(document.uri)
    ids = frozenset(notice.identity(c) for c in doc.comments)
    unreadable = any(e.kind in ("section", "record") for e in doc.errors)
    if not document.path or unreadable or ls.arrival_ids.get(key) == ids:
        return
    ls.arrival_ids[key] = ids
    loop = asyncio.get_running_loop()
    uri, path, mine = document.uri, pathlib.Path(document.path), _mine()

    def check() -> list[str]:
        notice.arrived(path, doc, mine)
        return notice.unread_ids(path)

    def resend(unread: list[str]) -> None:  # on the server's loop, as `_refresh` runs
        if documents.managed(ls, uri) is not None and unread != ls.sent_unread.get(key):
            ls.sent_keys.pop(key, None)
            _refresh(ls, uri)

    def told(done: concurrent.futures.Future[list[str]]) -> None:
        if done.exception() is None:
            loop.call_soon_threadsafe(resend, done.result())

    _in_background(check).add_done_callback(told)


def _unread(document: documents.TextDocument) -> list[str]:
    """The comments its inbox row says the person hasn't seen; none when the inbox can't be
    read, which only costs the unread marks."""
    try:
        return notice.unread_ids(pathlib.Path(document.path)) if document.path else []
    except Exception:  # an inbox we can't read must not stop the threads
        return []
