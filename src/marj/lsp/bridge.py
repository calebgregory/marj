"""The unix socket through which a lemon's `marj comments` reads and edits a buffer, and
`marj editor` opens files and shows messages. `registry` describes the protocol."""

import asyncio
import atexit
import functools
import json
import logging
import os
import time
import typing as ty
from pathlib import Path

import peop
from lsprotocol import types
from pygls import uris
from pygls.exceptions import JsonRpcException

from .. import doc_plugin_comment, location
from ..comments import edits, listing, model, operations, parse
from . import documents, editing, following, registry, sync
from .documents import CommentsServer, Refused

_LOG: ty.Final = logging.getLogger(__name__)
# The longest request line the socket accepts. A comment's body is in it, so it is well
# past any comment a person or a lemon writes, and it bounds what a stray client can make
# the server hold.
_REQUEST_LIMIT: ty.Final = 64 * 1024 * 1024
# A request to the editor, `{uri}`, answered `{holds}`: whether it has a buffer of the file,
# which the server knows of only for the files it was given (Python, Markdown and HTML).
HOLDS: ty.Final = "marj/holds"
# How long `holds` waits for the editor: well within the probe `marj editor open` makes.
_HOLDS_SECONDS: ty.Final = 0.3


async def start(ls: CommentsServer) -> None:
    pid = os.getpid()
    path = registry.socket_path(pid)
    if path is None:
        _LOG.warning(
            "marj's state directory path is too long for a socket; set a shorter MARJ_STATE_DIR"
        )
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    ls.bridge = await asyncio.start_unix_server(
        lambda reader, writer: _serve(ls, reader, writer), path=str(path), limit=_REQUEST_LIMIT
    )
    roots = [Path(uris.to_fs_path(folder.uri) or "") for folder in ls.workspace.folders.values()]
    if not roots and ls.workspace.root_path:
        roots = [Path(ls.workspace.root_path)]
    registry.write(
        registry.Record(
            pid=pid,
            socket=str(path),
            roots=tuple(str(root.resolve()) for root in roots if str(root)),
            location=location.here(),
            started=time.time(),
            editor=ls.editor_process,
        )
    )
    atexit.register(registry.remove, pid)


def stop(ls: CommentsServer) -> None:
    if ls.bridge is not None:
        ls.bridge.close()
        ls.bridge = None
    registry.remove(os.getpid())


async def _serve(
    ls: CommentsServer, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    try:
        try:
            line = await reader.readline()
            answer = await _answer(ls, json.loads(line))
        except (Refused, ValueError, KeyError, TypeError) as refusal:
            answer = {"error": str(refusal)}
        except Exception as error:
            _LOG.exception("marj lsp: a request on the socket failed")
            answer = {"error": f"the editor server failed: {error!r}"}
        writer.write(json.dumps(answer).encode() + b"\n")
        await writer.drain()
    finally:
        writer.close()


def _reply_line(ls: CommentsServer, path: Path, reply: str) -> int | None:
    """The line of the anchor whose thread holds *reply*, in the buffer when one is open
    (an unsaved reply, or an edit that moved the anchor, is only there), else on disk."""
    kind, text = model.file_kind(str(path)), _text(ls, path)
    return None if kind is None or text is None else listing.reply_line(text, kind, reply)


def _landing(ls: CommentsServer, path: Path, comment_id: str) -> following.Landing | None:
    """Where following a link to *comment_id* in *path* lands (`following`), from the buffer
    when one is open, else from disk."""
    kind, text = model.file_kind(str(path)), _text(ls, path)
    if kind is None or text is None:
        return None
    return following.landing(parse.parse(text, kind), comment_id)


def _text(ls: CommentsServer, path: Path) -> str | None:
    document = documents.open_by_path(ls, path)
    if document is not None:
        return document.source
    try:
        with open(path, encoding="utf-8", newline="") as file:
            return file.read()
    except (OSError, UnicodeDecodeError):
        return None


async def _editor_holds(ls: CommentsServer, path: Path) -> bool | None:
    """Whether the editor has a buffer of *path*, as it says; None when it doesn't answer in
    time, so `marj editor open` asks it last, as it does a server that doesn't answer. An
    editor that can't say, as an older client can't, has none."""
    try:
        answer = await asyncio.wait_for(
            ls.protocol.send_request_async(HOLDS, {"uri": uris.from_fs_path(str(path))}),
            _HOLDS_SECONDS,
        )
    except TimeoutError:
        return None
    except JsonRpcException:  # an error answer, as "method not found" from an older client
        return False
    # a custom request's result arrives as a namespace object
    holds = answer.get("holds") if isinstance(answer, dict) else getattr(answer, "holds", None)
    return holds is True


async def _comment(ls: CommentsServer, message: dict[str, ty.Any]) -> dict[str, ty.Any]:
    """A person's comment, or their resolving a thread, from `marj doc-plugin`'s `write-comment`,
    added to the open buffer of the file only while it holds the text the comment was placed in
    (`observed`), as one versioned edit, never tried again on other text."""
    path, observed = Path(message["path"]), message["observed"]
    fields = [(str(name), str(value)) for name, value in message["fields"]]
    document = documents.open_by_path(ls, path)
    if document is None:
        return {"open": False}
    if sync.state(ls, document) == "diverged":
        raise Refused(sync.DIVERGED, "diverged")

    asked = dict(fields)
    resolved_by = doc_plugin_comment.resolver(path) if "resolves" in asked else None
    at = asked.get("at") or edits.now()  # chosen once, to know our own resolution by
    fields.append(("at", at))

    def change(text: str, kind: model.FileKind, comment_id: str | None) -> editing.Change:
        added = doc_plugin_comment.added(
            str(path), text, fields, comment_id, resolved_by=resolved_by
        )
        if resolved_by is None:
            landed = editing.has_comment(kind, added.comment_id)
        else:  # someone else may resolve the thread while our edit is on its way
            landed = functools.partial(
                operations.resolution_landed,
                kind=kind,
                resolves=added.comment_id,
                author=resolved_by.name,
                at=at,
                who=resolved_by.key,
                by_lemon=False,
            )
        return editing.Change(added.edits, added.comment_id, landed)

    snapshot = (
        editing.resolving_snapshot(document, resolved_by.name, resolved_by.key)
        if resolved_by is not None
        else None
    )
    result = await editing.apply(ls, document, change, retry=False, observed=str(observed))
    if result is not None:
        editing.read_resolved(ls, document, snapshot, result)
    return {"open": True, "result": result}


async def _answer(ls: CommentsServer, message: dict[str, ty.Any]) -> dict[str, ty.Any]:
    if ls.shut_down:  # a request begun on a connection made before; the editor hears no more
        raise Refused("the editor is shutting down its marj server")
    match message["op"]:
        case "buffer":
            document = documents.open_by_path(ls, Path(message["path"]))
            if document is None:
                return {"open": False}
            return {"open": True, "text": document.source, "state": sync.state(ls, document)}
        case "holds":
            path = Path(message["path"])
            if documents.open_by_path(ls, path) is not None:
                return {"holds": True, "open": True}
            return {"holds": await _editor_holds(ls, path)}
        case "apply":
            document = documents.open_by_path(ls, Path(message["path"]))
            if document is None:
                return {"open": False}
            state = sync.state(ls, document)
            if state == "diverged":
                raise Refused(sync.DIVERGED, "diverged")
            if state == "clean":
                return {"open": True, "state": state}
            operation = operations.from_json(message["operation"])
            observed, who = message.get("observed"), message.get("who")
            snapshot = (
                editing.resolving_snapshot(
                    document,
                    operation.author,
                    peop.identity_key(who) if isinstance(who, str) else None,
                )
                if isinstance(operation, operations.Resolve)
                else None
            )
            result = await editing.apply(
                ls,
                document,
                editing.operation_change(
                    operation,
                    edits.now(),
                    peop.identity_key(who) if isinstance(who, str) else None,
                    operations.mentions_from_json(message.get("mentions")),
                ),
                retry=not isinstance(operation, operations.Add),
                observed=observed if isinstance(observed, str) else None,
            )
            if isinstance(operation, operations.Resolve):
                editing.read_resolved(ls, document, snapshot, operation.id)
            # `mentions` tells the sender we wrote the ones it sent: an older server doesn't
            return {"open": True, "state": state, "result": result, "mentions": True}
        case "comment":
            return await _comment(ls, message)
        case "show":
            line = message.get("line")
            reply = message.get("reply")
            reveal = message.get("reveal")
            if not isinstance(line, int) and isinstance(reply, str):
                line = _reply_line(ls, Path(message["path"]), reply)
            selection = (
                types.Range(
                    start=types.Position(line=line - 1, character=0),
                    end=types.Position(line=line - 1, character=0),
                )
                if isinstance(line, int) and line >= 1
                else None
            )
            uri = uris.from_fs_path(str(Path(message["path"]))) or ""
            landed = (
                _landing(ls, Path(message["path"]), reveal) if isinstance(reveal, str) else None
            )
            shown = await ls.window_show_document_async(
                types.ShowDocumentParams(
                    uri=uri, take_focus=bool(message.get("focus")), selection=selection
                )
            )
            # after the document shows, which moves the cursor to the file: a reveal before it
            # would open the panel only for the show to take the cursor back
            if landed is not None and shown.success:
                ls.protocol.notify(
                    following.REVEAL,
                    {
                        "uri": uri,
                        "thread": landed.thread_id,
                        "comment": landed.parent_id,
                        "focus": bool(message.get("focus")),
                    },
                )
            return {"shown": shown.success}
        case "message":
            ls.window_show_message(
                types.ShowMessageParams(type=types.MessageType.Info, message=message["text"])
            )
            return {}
    raise ValueError(f"unknown request {message['op']!r}")
