"""`marj lsp`: the language server an editor starts over stdio for review comments.

It parses each open Python, Markdown and HTML document on every change, publishes a diagnostic
at each anchor and format error, and sends `marj/threads` when a document's comments
change. Editor commands (`marj.comment`, `marj.reply`, `marj.resolve`,
`marj.delete`, `marj.reanchor`) come back as `workspace/applyEdit`, so only the server edits the
threads; `marj.refresh` sends the threads again, and `marj.seen` marks comments read.
Each open document, as its comments change, and (`marj.scan`) each file the editor saw
change on disk, is reported to kint, which says which comments are unread and keeps its
deliveries, such as the unread file, in line (`comments.notifications`).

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
from ..comments import edits, links, messages, model, notifications, operations, parse
from . import bridge, documents, editing, following, positions, publish, sync
from .documents import CommentsServer, Refused

_LOG: ty.Final = logging.getLogger(__name__)
# Reports to kint wait on its deliveries (`comments.notifications`), whose commands can be slow
# or fail, so they run here, in order, and never hold up the editor or the socket lemons
# write through.
_REPORTS: ty.Final = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="reports"
)
THREADS: ty.Final = "marj/threads"
COMMENT: ty.Final = "marj.comment"
REPLY: ty.Final = "marj.reply"
RESOLVE: ty.Final = "marj.resolve"
DELETE: ty.Final = "marj.delete"  # the editor's alone: the CLI and its socket can't delete
REANCHOR: ty.Final = "marj.reanchor"  # the editor's alone, like delete
REFRESH: ty.Final = "marj.refresh"
SEEN: ty.Final = "marj.seen"
SCAN: ty.Final = "marj.scan"
UNREAD_FILE: ty.Final = "marj.unread_file"
# LSP's RequestFailed: the request was well formed, and the server declined it.
_REQUEST_FAILED: ty.Final = -32803


def build() -> CommentsServer:
    server = CommentsServer()
    server.reconcile = functools.partial(_reconcile, server)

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

    @server.feature(types.TEXT_DOCUMENT_DEFINITION)
    def definition(
        ls: CommentsServer, params: types.DefinitionParams
    ) -> list[types.Location] | None:
        """On a link to a comment (`comments.links`) in a Markdown document, where its thread
        is now (`following`), and a `marj/reveal` for the panel; on anything else nothing, so
        an editor's other servers answer."""
        try:
            return _definition(ls, params)
        except Exception as error:  # a failure here must not break the editor's other answers
            _LOG.warning("couldn't follow the link: %s", error, exc_info=error)
            return None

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
        """Arguments: `{uri, id}`. Once it goes out, the person has read the branch they
        resolved (`editing.read_resolved`)."""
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

        snapshot = editing.resolving_snapshot(document, who.name, who.key())
        await editing.apply(ls, document, change)
        editing.read_resolved(ls, document, snapshot, comment_id)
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
        """Arguments: `{uri, ids}`. The person has seen these comments, and the resolutions of
        them (`comments.notifications.mark_seen`)."""
        uri, ids = _argument(arguments, "uri", str), _argument(arguments, "ids", list)
        document = documents.managed(ls, uri)
        if document is not None and document.path and (kind := documents.kind(document)):
            read = [i for i in ids if isinstance(i, str)]
            text = document.source
            doc = parse.parse(text, kind)
            try:
                notifications.mark_seen(pathlib.Path(document.path), doc, read, _mine())
            except Exception as error:  # kint we can't write must not fail the command
                _LOG.warning("couldn't tell kint what was read: %s", error)
            # at once, not after the report: an editor keeps a comment it reported read unmarked
            # until threads no longer list it, so a resolution of it arriving meanwhile shows
            _send_again_if_unread_changed(ls, document)
            _report_to_kint(ls, document, text, doc)
        return {}

    @server.command(UNREAD_FILE)
    async def unread_file(ls: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """No arguments. `{path}`, the unread file an editor opens for the reader
        (`comments.notifications.unread_file`), or `{path: null, why}`, which says the setting
        to change, when there is none."""
        settings = config.load()
        found = notifications.unread_file(settings)
        if found is not None:
            return {"path": str(found)}
        why = (
            "notifications are off: [notifications] enabled = false in marj's config"
            if not settings.notifications
            else "[[notifications.deliveries]] in marj's config lists no unread_file"
        )
        return {"path": None, "why": why}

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
    text = document.source
    doc = parse.parse(text, kind)
    _repair_shared_ids(ls, document, kind, doc)
    _check_arrivals(ls, document, text, doc)
    codec = documents.codec(ls, document.source)
    ls.text_document_publish_diagnostics(
        types.PublishDiagnosticsParams(
            uri=document.uri, version=document.version, diagnostics=publish.diagnostics(doc, codec)
        )
    )
    threads_key = publish.threads_key(doc, document.source)
    if ls.sent_keys.get(key) != threads_key:
        ls.sent_keys[key] = threads_key
        unread = _unread(ls, document, doc)
        ls.sent_unread[key] = unread
        ls.protocol.notify(
            THREADS,
            publish.threads_params(
                document.uri,
                document.version,
                document.source,
                doc,
                codec,
                unread.comment_ids,
                config.load(),
                unread.resolutions,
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


_Result = ty.TypeVar("_Result")


def _in_background(
    change: abc.Callable[..., _Result], *args: ty.Any
) -> concurrent.futures.Future[_Result]:
    """Run a report to kint on `_REPORTS`; a failure is logged, and kint brings its deliveries
    in line at the next report."""

    def logged(done: concurrent.futures.Future[_Result]) -> None:
        if (error := done.exception()) is not None:
            _LOG.warning("couldn't report to kint: %s", error, exc_info=error)

    running = _REPORTS.submit(change, *args)
    running.add_done_callback(logged)
    return running


def _path_of(document: documents.TextDocument) -> pathlib.Path | None:
    return pathlib.Path(document.path) if document.path else None


def _mine() -> identity.Mine:
    """The names and identity keys the reader's comments may carry (`identity.mine`)."""
    return identity.mine(config.load())


def _check_disk(path: pathlib.Path, kind: model.FileKind, mine: identity.Mine) -> None:
    """Report the file on disk to kint (`notifications.observe`), reading it when the check
    runs, not when it was asked for, so a check queued behind others never takes an older
    text for the file as it is."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        _LOG.warning("couldn't check %s for new comments: %s", path, error)
        return
    notifications.observe(path, text, parse.parse(text, kind), mine)


def _check_arrivals(
    ls: CommentsServer, document: documents.TextDocument, text: str, doc: model.Document
) -> None:
    """Report an open document to kint when the comments or resolutions it holds change. A document whose
    threads can't be read whole isn't reported, nor taken as reported, so the same comments
    are reported once it reads whole again."""
    key = documents.key(document.uri)
    keys = frozenset(
        [
            *(messages.key(c.id, c.at) for c in doc.comments),
            *(messages.resolution_key(r) for r in doc.resolutions),
        ]
    )
    unreadable = any(e.kind in ("section", "record") for e in doc.errors)
    if unreadable:  # what kint last heard may not hold any more: report the next whole text
        ls.observed_keys.pop(key, None)
        return
    if not document.path or ls.observed_keys.get(key) == keys:
        return
    ls.observed_keys[key] = keys
    _report_to_kint(ls, document, text, doc)


def _report_to_kint(
    ls: CommentsServer, document: documents.TextDocument, text: str, doc: model.Document
) -> None:
    """Report *doc*, parsed from *text*, the document's, to kint (`notifications.observe`) in
    the background, and send its threads again if the unread comments kint answers differ
    from what they last carried, as after a reply the reader wrote reads the comment above
    it. Reports wait their turn behind deliveries, which can be slow, and a later report
    replaces one of the same document still waiting: each counts from the whole text, so
    only the newest matters."""
    if not document.path:
        return
    loop = asyncio.get_running_loop()
    uri, key = document.uri, documents.key(document.uri)
    with ls.reports_lock:
        already_waiting = key in ls.waiting_reports
        ls.waiting_reports[key] = (pathlib.Path(document.path), text, doc)
    if already_waiting:
        return

    def report_the_newest() -> notifications.Unread | None:
        with ls.reports_lock:
            path, newest_text, newest = ls.waiting_reports.pop(key)
        return notifications.observe(path, newest_text, newest, _mine())

    def resend(unread: notifications.Unread | None) -> None:  # on the server's loop
        if unread is None:  # a text that couldn't be read whole says nothing new
            return
        if documents.managed(ls, uri) is not None and unread != ls.sent_unread.get(key):
            ls.sent_keys.pop(key, None)
            _refresh(ls, uri)

    def answered(done: concurrent.futures.Future[notifications.Unread | None]) -> None:
        if done.exception() is None:
            loop.call_soon_threadsafe(resend, done.result())

    _in_background(report_the_newest).add_done_callback(answered)


def _reconcile(ls: CommentsServer, document: documents.TextDocument) -> None:
    """Send *document*'s threads again if what is unread changed, and report it to kint, as
    after something read its comments outside an edit to them."""
    if (kind := documents.kind(document)) is None:
        return
    _send_again_if_unread_changed(ls, document)
    text = document.source
    _report_to_kint(ls, document, text, parse.parse(text, kind))


def _definition(ls: CommentsServer, params: types.DefinitionParams) -> list[types.Location] | None:
    document = documents.managed(ls, params.text_document.uri)
    if document is None or documents.kind(document) != "markdown":
        return None
    source = document.source
    offset = documents.codec(ls, source).offset(
        positions.Position(params.position.line, params.position.character)
    )
    line_start = source.rfind("\n", 0, offset) + 1
    line_end = len(source) if (end := source.find("\n", offset)) == -1 else end
    link = links.link_at(source[line_start:line_end].rstrip("\r"), offset - line_start)
    if link is None or (kind := model.file_kind(str(link.path))) is None:
        return None
    holding = documents.open_by_path(ls, link.path)
    try:
        text = holding.source if holding is not None else link.path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        _show(ls, f"marj: couldn't read {link.path}: {error}")
        return None
    uri = holding.uri if holding is not None else uris.from_fs_path(str(link.path)) or ""
    landed = following.landing(parse.parse(text, kind), link.comment_id)
    if landed is not None and landed.anchor_offset is not None:
        at = documents.codec(ls, text).position(landed.anchor_offset)
    else:
        at = positions.Position(max((link.line or 1) - 1, 0), 0)
    if landed is None:
        _show(ls, f"marj: the comment {link.comment_id} is gone from {link.path.name}")
    else:
        ls.protocol.notify(
            following.REVEAL,
            {"uri": uri, "thread": landed.thread_id, "comment": landed.parent_id, "focus": True},
        )
    point = types.Position(line=at.line, character=at.character)
    return [types.Location(uri=uri, range=types.Range(start=point, end=point))]


def _show(ls: CommentsServer, message: str) -> None:
    ls.window_show_message(types.ShowMessageParams(type=types.MessageType.Info, message=message))


def _send_again_if_unread_changed(ls: CommentsServer, document: documents.TextDocument) -> None:
    """Send the threads again if what kint has unread differs from what they last carried."""
    if (kind := documents.kind(document)) is None:
        return
    key = documents.key(document.uri)
    if _unread(ls, document, parse.parse(document.source, kind)) != ls.sent_unread.get(key):
        ls.sent_keys.pop(key, None)
        _refresh(ls, document.uri)


def _unread(
    ls: CommentsServer, document: documents.TextDocument, doc: model.Document
) -> notifications.Unread:
    """What to show unread (`notifications.unread`), which an editor takes as the whole
    truth. When the text can't be read whole, or kint can't be asked, it is what the last
    threads carried: neither says anything of what was read."""
    last = ls.sent_unread.get(documents.key(document.uri), notifications.NOTHING_UNREAD)
    if not document.path:
        return notifications.NOTHING_UNREAD
    try:
        found = notifications.unread(pathlib.Path(document.path), doc, _mine())
    except Exception as error:  # kint we can't read must not stop the threads
        _LOG.warning("couldn't ask kint which comments are unread: %s", error)
        return last
    return last if found is None else found
