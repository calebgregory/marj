"""The server, its open documents, and what it remembers about each.

pygls keys an open document by its uri percent-decoded (`key`), and we key our own state the
same way. Outgoing messages use the uri the editor sent, `document.uri`.
"""

import asyncio
import concurrent.futures
import logging
import threading
import typing as ty
from pathlib import Path
from urllib.parse import unquote

from lsprotocol import types
from pygls.exceptions import JsonRpcException, PyglsError
from pygls.lsp.server import LanguageServer
from pygls.protocol import LanguageServerProtocol
from pygls.workspace import TextDocument

from ..comments import model, notifications
from . import positions, publish

_LOG: ty.Final = logging.getLogger(__name__)

RefusalReason = ty.Literal["diverged", "moved"]


class Refused(Exception):
    """What the server says no to, with the reason for the person or lemon who asked.
    `reason` names the refusals an editor client acts on: `diverged`, the file changed on
    disk since the buffer last matched it, before any edit went out (reload, then send
    again), and `moved`, the buffer changed while the server wrote a comment (choose the
    text again)."""

    def __init__(self, message: str, reason: RefusalReason | None = None) -> None:
        super().__init__(message)
        self.reason = reason


class _Protocol(LanguageServerProtocol):
    """Once the editor asks us to shut down, we send it nothing of our own: no notification,
    and no request, which fails with `Refused`. `exit` closes stdout soon after, and work
    still under way (a report to kint, a lemon's request on the socket) could otherwise send
    after it, which fails. Answers to the editor's requests, the shutdown's among them, still
    go."""

    def notify(self, method: str, params: ty.Any | None = None) -> None:
        if ty.cast(CommentsServer, self._server).shut_down:
            _LOG.info("shutting down, so not sending %s", method)
            return
        super().notify(method, params)

    def send_request(
        self,
        method: str,
        params: ty.Any | None = None,
        callback: ty.Callable[[ty.Any], None] | None = None,
        msg_id: ty.Any = None,
    ) -> concurrent.futures.Future[ty.Any]:
        if ty.cast(CommentsServer, self._server).shut_down:
            refused: concurrent.futures.Future[ty.Any] = concurrent.futures.Future()
            refused.set_exception(
                Refused(f"the editor server is shutting down, so not asking {method}")
            )
            return refused
        return super().send_request(method, params, callback, msg_id)


class CommentsServer(LanguageServer):
    def __init__(self) -> None:
        super().__init__(
            "marj",
            "v1",
            text_document_sync_kind=types.TextDocumentSyncKind.Full,
            protocol_cls=_Protocol,
        )
        self.sent_keys: dict[str, publish.ThreadsKey] = {}
        # Set on each change, for an edit waiting to show in its document (`editing`).
        self.changed: dict[str, asyncio.Event] = {}
        # The buffer's text when it last matched the file, and the file's text then, or
        # when the editor opened the buffer if they never matched (None for a file that
        # didn't exist). See `sync`.
        self.in_sync: dict[str, str] = {}
        self.disk_baseline: dict[str, str | None] = {}
        self.bridge: asyncio.Server | None = None
        # The editor's process, from `initialize` (`registry.Record.editor`).
        self.editor_process: int | None = None
        # The repair under way of each document with shared comment ids, with the open
        # document it is for, and its text when it last had no shared ids
        # (`server._repair_shared_ids`). The task is kept so it lives until it ends.
        self.repairing: dict[str, tuple[TextDocument, asyncio.Task[None]]] = {}
        self.unshared_text: dict[str, str] = {}
        # The messages (by key) each document held when we last reported it to kint
        # (`comments.notifications.observe`), so a keystroke doesn't report it again.
        self.observed_keys: dict[str, frozenset[str]] = {}
        # The text of each document waiting to be reported to kint, the newest only, parsed,
        # and the lock around them, since the reports run on the deliveries' thread
        # (`server._report_to_kint`).
        self.waiting_reports: dict[str, tuple[Path, str, model.Document]] = {}
        self.reports_lock = threading.Lock()
        # What each document's last `marj/threads` carried as unread, so an answer from kint
        # that differs sends them again.
        self.sent_unread: dict[str, notifications.Unread] = {}
        # How many times each document's threads have carried unread comments, kept across a
        # reopening, so an answer from kint asked before the latest can tell it is out of date
        # (`server._follow_kint`).
        self.unread_publications: dict[str, int] = {}
        # Asks kint, while documents are open, whether anyone changed it
        # (`server._follow_kint`).
        self.following_kint: asyncio.Task[None] | None = None
        # Send a document's threads again if what is unread changed, and report it to kint
        # (`server._reconcile`, which sets it).
        self.reconcile: ty.Callable[[TextDocument], None] = lambda _document: None
        # Set by `shutdown`; see `_Protocol`.
        self.shut_down = False
        self._reporting_error = False

    def report_server_error(
        self, error: Exception, source: type[PyglsError | JsonRpcException]
    ) -> None:
        """pygls shows the editor an error it couldn't send otherwise, as a message, which is
        itself a send: when sending is what failed, as after `exit` closes stdout, that send
        fails too and reports itself again, without end. So we show the editor one error at a
        time, and log any that comes while we show one."""
        if self._reporting_error:
            _LOG.warning("couldn't show the editor an error: %s", error)
            return
        self._reporting_error = True
        try:
            super().report_server_error(error, source)
        finally:
            self._reporting_error = False

    def forget(self, uri: str) -> None:
        """Drop what we remember about a document the editor opened afresh or closed."""
        for remembered in (
            self.sent_keys,
            self.in_sync,
            self.disk_baseline,
            self.unshared_text,
            self.observed_keys,
            self.sent_unread,
        ):
            remembered.pop(key(uri), None)


def key(uri: str) -> str:
    return unquote(uri)


def managed(ls: CommentsServer, uri: str) -> TextDocument | None:
    """The open document `uri` names, or None. (`workspace.get_text_document` would make
    one from the file instead.)"""
    return ls.workspace.text_documents.get(key(uri))


def open_by_uri(ls: CommentsServer, uri: str) -> TextDocument:
    document = managed(ls, uri)
    if document is None:
        raise Refused(f"{uri} is not an open document")
    return document


def open_by_path(ls: CommentsServer, path: Path) -> TextDocument | None:
    """The open document at `path`, comparing resolved paths. Each document's path comes
    from the uri the editor sent, decoded once."""
    target = path.resolve()
    for document in ls.workspace.text_documents.values():
        if document.path and Path(document.path).resolve() == target:
            return document
    return None


def kind(document: TextDocument) -> model.FileKind | None:
    return model.file_kind(str(Path(document.path).resolve())) if document.path else None


def codec(ls: CommentsServer, text: str) -> positions.Codec:
    agreed = ls.workspace.position_encoding
    encoding = getattr(agreed, "value", agreed) or "utf-16"
    return positions.Codec(text, ty.cast(positions.Encoding, encoding))
