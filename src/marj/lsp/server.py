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

import kint
from lsprotocol import types
from peop.sources import given
from pygls import uris
from pygls.exceptions import JsonRpcException

from .. import config, identity, mentions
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
IDENTITIES: ty.Final = "marj.identities"
PEOPLE: ty.Final = "marj.people"
SCAN: ty.Final = "marj.scan"
UNREAD_FILE: ty.Final = "marj.unread_file"
# Where an open document's server asks kint whether anyone changed it (`_follow_kint`): a
# thread of its own, since kint may wait on a lock, and since the watch's connection is used
# only on the thread that opened it.
_FOLLOWING: ty.Final = concurrent.futures.ThreadPoolExecutor(
    max_workers=1, thread_name_prefix="following-kint"
)
# How often an open document's server asks kint whether anyone changed it (`_follow_kint`).
_KINT_POLL_SECONDS: ty.Final = 1.0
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
        ls.editor_process = params.process_id
        options = params.initialization_options
        raw = options.get("identity") if isinstance(options, dict) else None
        if raw is None:
            return
        try:
            identity.remember(given.from_json(raw))
        except (ValueError, OSError) as error:
            _LOG.warning("couldn't keep the identity the editor gave: %s", error)

    @server.feature(types.INITIALIZED)
    async def initialized(ls: CommentsServer, _: types.InitializedParams) -> None:
        await bridge.start(ls)

    @server.feature(types.SHUTDOWN)
    def shutdown(ls: CommentsServer, _: None) -> None:
        ls.shut_down = True
        bridge.stop(ls)
        if ls.following_kint is not None:
            ls.following_kint.cancel()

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
        if ls.following_kint is None or ls.following_kint.done():
            ls.following_kint = asyncio.get_running_loop().create_task(_follow_kint(ls))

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
        settings, path = config.load(), _path_of(document)
        who = identity.signing(settings, path)
        mentioned = mentions.mentions_in(body, settings, path, by_lemon=False)

        def change(text: str, kind: model.FileKind, comment_id: str | None) -> editing.Change:
            codec = documents.codec(ls, text)
            start, end = (codec.offset(_position(lsp_range, end)) for end in ("start", "end"))
            added = edits.add_comment(
                text,
                kind,
                start,
                end,
                author=who.name,
                signer=model.signer(who),
                body=body,
                comment_id=comment_id,
                mentions=mentioned.by_handle,
            )
            return editing.Change(
                added.edits, added.comment_id, editing.has_comment(kind, added.comment_id)
            )

        comment_id = await editing.apply(ls, document, change, retry=False)
        _warn_unmatched(ls, mentioned)
        return {"id": comment_id}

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
        settings, path = config.load(), _path_of(document)
        who = identity.signing(settings, path)
        mentioned = mentions.mentions_in(body, settings, path, by_lemon=False)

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
                signer=model.signer(who),
                body=body,
                span=span,
                comment_id=comment_id,
                mentions=mentioned.by_handle,
            )
            return editing.Change(
                added.edits, added.comment_id, editing.has_comment(kind, added.comment_id)
            )

        comment_id = await editing.apply(ls, document, change)
        _warn_unmatched(ls, mentioned)
        return {"id": comment_id}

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
                text, kind, comment_id, author=who.name, at=at, signer=model.signer(who)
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
                    who=who.key,
                    by_lemon=False,
                ),
            )

        snapshot = editing.resolving_snapshot(document, who.name, who.key)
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

    @server.command(IDENTITIES)
    @_refusals_as_errors
    async def identities(_: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{source, identities}`, everyone a provider the client knows has,
        `[{id, name, handle?, email?}, ...]`, given when it starts and when that changes. marj
        remembers them for the whole machine, in place of the list before. `{kept, skipped}`: an entry that isn't an
        identity is skipped."""
        source = _argument(arguments, "source", str)
        everyone = _argument(arguments, "identities", list)
        try:
            return identity.remember_everyone(source, everyone)._asdict()
        except (ValueError, OSError) as error:
            raise Refused(f"couldn't keep the identities: {error}") from None

    @server.command(PEOPLE)
    @_refusals_as_errors
    async def people(_: CommentsServer, *arguments: ty.Any) -> dict[str, ty.Any]:
        """Arguments: `{uri, before, after?}`, the text on either side of the cursor in a
        comment being written for the file `uri`. `{typed, people: [{handle, name, shared},
        ...]}`: whom to offer, and what the handle picked replaces, the end of `before`
        (`mentions.offer`)."""
        uri, before = _argument(arguments, "uri", str), _argument(arguments, "before", str)
        after = arguments[0].get("after", "")
        if not isinstance(after, str):
            raise Refused("`after` is a string")
        path = uris.to_fs_path(uri)
        offered = mentions.offer(before, after, config.load(), pathlib.Path(path) if path else None)
        return {"typed": offered.typed, "people": [each._asdict() for each in offered.people]}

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


def _refresh(ls: CommentsServer, uri: str, unread: notifications.Unread | None = None) -> None:
    """Publish the document's diagnostics, and its threads if they changed, showing *unread*
    when the caller already asked kint for this text, else asking it."""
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
        if unread is None:
            unread = _unread(ls, document, doc)
        ls.sent_unread[key] = unread
        ls.unread_publications[key] = ls.unread_publications.get(key, 0) + 1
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
        # after the answer, and saying it goes with one (`at`), so the client reveals only once
        # it has jumped: a reveal before the jump, in a file already showing, would open the
        # panel only for the jump to take the cursor back. An editor may read this while it
        # still waits for the answer, so the order alone doesn't do.
        asyncio.get_running_loop().call_soon(
            ls.protocol.notify,
            following.REVEAL,
            {
                "uri": uri,
                "thread": landed.thread_id,
                "comment": landed.parent_id,
                "focus": True,
                "at": {"line": at.line, "character": at.character},
            },
        )
    point = types.Position(line=at.line, character=at.character)
    return [types.Location(uri=uri, range=types.Range(start=point, end=point))]


def _warn_unmatched(ls: CommentsServer, mentioned: mentions.Mentions) -> None:
    """Once the comment is written, so its writer knows whom it didn't reach."""
    if mentioned.unmatched:
        ls.window_show_message(
            types.ShowMessageParams(
                type=types.MessageType.Warning, message="\n".join(mentioned.unmatched)
            )
        )


def _show(ls: CommentsServer, message: str) -> None:
    ls.window_show_message(types.ShowMessageParams(type=types.MessageType.Info, message=message))


class _Open(ty.NamedTuple):
    """An open document as it was when a turn of `_follow_kint` began: the document itself,
    since a uri closed and opened again can repeat a version, and how many times its threads
    had carried unread comments, since a publication meanwhile, as after `marj.seen`, may
    know more than the turn."""

    document: documents.TextDocument
    version: int | None
    unread_publications: int
    path: pathlib.Path
    kind: model.FileKind
    text: str


class _Asked(ty.NamedTuple):
    """What a turn of `_follow_kint` found: the watch to keep for the next turn, whether
    notifications are on, and what to show unread in each document it asked about, by uri."""

    changes: kint.Changes | None
    notifications_on: bool
    unread: dict[str, notifications.Unread]


async def _follow_kint(ls: CommentsServer) -> None:
    """Others change kint too: another editor's server, Obsidian's, the CLI. While documents
    are open, ask kint each `_KINT_POLL_SECONDS` whether anyone did, and on a change send the
    threads again where what is unread changed. Asking again writes nothing new, so servers
    asking after each other's changes don't wake each other. kint can wait on another
    writer's lock, so the asking runs on `_FOLLOWING`, never on the server's loop, and a
    document that changed while it ran is asked about again at the next turn, change or
    not, since the watch has reported the change already. Ends once no document is open."""
    asked = _Asked(changes=None, notifications_on=True, unread={})
    ask_again: frozenset[str] = frozenset()
    try:
        while ls.workspace.text_documents:
            await asyncio.sleep(_KINT_POLL_SECONDS)
            open_now = _open_documents(ls)
            asked = await asyncio.wrap_future(
                _FOLLOWING.submit(
                    _ask_kint, asked.changes, asked.notifications_on, open_now, ask_again
                )
            )
            ask_again = frozenset(
                document.document.uri
                for document in open_now
                if (unread := asked.unread.get(document.document.uri)) is not None
                and not _send_again_with(ls, document, unread)
            )
    finally:
        if asked.changes is not None:
            _FOLLOWING.submit(asked.changes.close)  # the watch's connection is that thread's


def _open_documents(ls: CommentsServer) -> list[_Open]:
    return [
        _Open(
            document,
            document.version,
            ls.unread_publications.get(documents.key(document.uri), 0),
            pathlib.Path(document.path),
            kind,
            document.source,
        )
        for document in list(ls.workspace.text_documents.values())
        if document.path and (kind := documents.kind(document)) is not None
    ]


def _ask_kint(
    changes: kint.Changes | None,
    notifications_were_on: bool,
    open_now: list[_Open],
    ask_again: abc.Set[str],
) -> _Asked:
    """One turn of `_follow_kint`, on `_FOLLOWING`, asking about every open document after a
    change, and about those in *ask_again*, by uri, in any case. A watch just opened counts
    as a change, since nothing was watched before it, so a turn that fails drops its watch,
    and the next asks about every document again. Turning notifications off clears what each
    document shows unread, once."""
    if not config.load().notifications:
        if changes is not None:
            changes.close()
        return _Asked(
            None,
            notifications_on=False,
            unread={
                d.document.uri: notifications.NOTHING_UNREAD
                for d in open_now
                if notifications_were_on or d.document.uri in ask_again
            },
        )
    try:
        if changes is None:
            changes = notifications.watch_changes()
            to_ask = open_now
        elif changes.changed():
            to_ask = open_now
        else:
            to_ask = [d for d in open_now if d.document.uri in ask_again]
        mine = _mine()
        unread = {
            d.document.uri: found
            for d in to_ask
            if (found := notifications.unread(d.path, parse.parse(d.text, d.kind), mine))
            is not None
        }
    except Exception as error:  # kint we can't ask must not stop the server; ask again next turn
        _LOG.warning("couldn't ask kint what is unread: %s", error, exc_info=error)
        if changes is not None:
            changes.close()
        return _Asked(None, notifications_on=True, unread={})
    return _Asked(changes, notifications_on=True, unread=unread)


def _send_again_with(ls: CommentsServer, asked_about: _Open, unread: notifications.Unread) -> bool:
    """Send the threads again with *unread*, kint's answer for the text *asked_about* held,
    if it differs from what they last carried. False, sending nothing, when the answer may
    be out of date: the document was opened again, or changed, or its threads carried unread
    comments since the turn began."""
    uri = asked_about.document.uri
    document = documents.managed(ls, uri)
    if document is None:
        return True
    key = documents.key(uri)
    answer_is_current = (
        document is asked_about.document
        and document.version == asked_about.version
        and ls.unread_publications.get(key, 0) == asked_about.unread_publications
    )
    if not answer_is_current:
        return False
    if unread != ls.sent_unread.get(key):
        ls.sent_keys.pop(key, None)
        _refresh(ls, uri, unread)
    return True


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
