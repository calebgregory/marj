"""The `write-comment` operation of `marj doc-plugin`: a person's new comment or reply, written
by marj itself, so marj's other writers and an editor holding the file are taken into account.

When an editor's marj server has the file open, saved or not, the comment goes into that buffer
as a versioned edit (the `comment` request in lsp/bridge.py), and the editor saves it with the
rest of the buffer: a write to disk could be lost when the buffer is saved over it. Only when no
editor has the file does marj write the file itself. Once a request has gone to an editor, marj
never writes the file, whatever the editor answers.
"""

import errno
import os
import pathlib
import sqlite3
import sys
import typing as ty
from collections import abc

import peop

from . import config, doc_plugin_comment, file, identity, location
from .comments import edits, model, notifications, parse
from .lsp import registry

WRITTEN = "written"  # the answer once the comment is in the file, or in the editor's buffer of it

_CHANGED = "the file changed since you read it: open it again and comment there"
_OTHER_TEXT = (
    "an editor holds this file with text other than what you read: save or reload it there,"
    " then comment again"
)
_UNANSWERED = (
    "an editor's marj server didn't answer, so marj can't tell whether it holds this file:"
    " try again in a moment"
)
_UNCONFIRMED = (
    "the editor didn't say whether it took the comment: look in the file before you comment again"
)
_TWO_EDITORS = (
    "more than one editor has this file open, and a comment in one would be saved over by the"
    " other: close it in all but one, then comment again"
)
_CLOSED = "the editor closed the file while marj added the comment: comment again"
_ELSEWHERE = "marj writes a comment only to a file it was asked about, never through a link to it"


class _Held(ty.NamedTuple):
    server: registry.Record
    text: str
    state: str  # `clean`, `unsaved` or `diverged`, see the server's `sync.state`


def _target(path: str, asked: abc.Mapping[str, str]) -> pathlib.Path:
    """*path*, if it is absolute and, followed through any links, inside the folder `within`
    when the caller gave one."""
    target = pathlib.Path(path)
    if not target.is_absolute():
        raise ValueError(_ELSEWHERE)
    if asked.get("within") and not target.resolve().is_relative_to(
        pathlib.Path(asked["within"]).resolve()
    ):
        raise ValueError(_ELSEWHERE)

    return target


def _check_file(target: pathlib.Path, text: str, asked: abc.Mapping[str, str]) -> None:
    """That *target* is still the file the caller read: inside `within`, with its `device` and
    `inode` when the caller gave them, and its text."""
    _target(str(target), asked)
    try:
        descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError(_ELSEWHERE if error.errno == errno.ELOOP else _CHANGED) from None
    with open(descriptor, encoding="utf-8", newline="") as held:
        seen = os.fstat(held.fileno())
        if "inode" in asked and (str(seen.st_dev), str(seen.st_ino)) != (
            asked.get("device"),
            asked["inode"],
        ):
            raise ValueError(_CHANGED)
        if held.read() != text:
            raise ValueError(_CHANGED)


def _held(target: pathlib.Path) -> list[_Held]:
    """Each editor buffer of *target*. Unlike `marj comments`, which passes over a server that
    doesn't answer, this refuses then: the caller can't be asked to check."""
    buffers = []
    for server in registry.by_preference(registry.live(), location.here()):
        try:
            answer = registry.request(server, {"op": "buffer", "path": str(target)})
        except registry.Unreachable:
            raise ValueError(_UNANSWERED) from None
        if answer.get("open"):
            buffers.append(_Held(server, str(answer.get("text", "")), str(answer.get("state"))))
    return buffers


def _through_editor(
    held: abc.Sequence[_Held],
    target: pathlib.Path,
    text: str,
    fields: abc.Sequence[tuple[str, str]],
) -> None:
    if any(h.state == "diverged" or h.text != text for h in held):
        raise ValueError(_OTHER_TEXT)
    if len(held) > 1:
        raise ValueError(_TWO_EDITORS)

    request = {
        "op": "comment",
        "path": str(target),
        "fields": [list(field) for field in fields],
        "observed": registry.text_digest(text),
    }
    try:
        answer = registry.request(held[0].server, request)
    except registry.Unreachable:
        raise doc_plugin_comment.Unconfirmed(_UNCONFIRMED) from None
    if "error" in answer:
        raise ValueError(f"the editor refused the comment: {answer['error']}")
    if not answer.get("open"):
        raise ValueError(_CLOSED)


def _read_what_was_resolved(
    target: pathlib.Path, before: str, after: str, resolved_id: str, who: peop.Identity
) -> None:
    """Tell kint the reader read the thread they resolved, as `marj comments resolve` does."""
    try:
        mine = identity.mine(config.load())
        kind = ty.cast(model.FileKind, model.file_kind(str(target.resolve())))
        if notifications.is_the_readers(who.name, who.key, mine):
            notifications.read_branch(target, parse.parse(before, kind), resolved_id, mine)
        notifications.observe(target, after, parse.parse(after, kind), mine)
    except (OSError, ValueError, sqlite3.Error) as error:
        # the thread is resolved, so the request succeeds
        print(f"{target} is written, but kint wasn't told: {error}", file=sys.stderr)


def written(path: str, text: str, fields: abc.Sequence[tuple[str, str]]) -> str:
    """Writes the comment *fields* ask for (see `doc_plugin_comment.commented`) into the file
    at *path*, only while it holds exactly *text*. *fields* may also name the file's `device`
    and `inode`, and a folder it must be `within`, as the caller checked them."""
    asked = dict(fields)
    target = _target(path, asked)
    signed = doc_plugin_comment.signer(target, asked)
    added = doc_plugin_comment.added(str(target), text, fields, signed_by=signed.identity)
    after = edits.apply(text, added.edits)
    with file.locked(target), doc_plugin_comment.counted_as_the_readers(signed):
        _check_file(target, text, asked)
        held = _held(target)
        _check_file(
            target, text, asked
        )  # again: asking editors takes time, and a save may replace it
        if held:
            _through_editor(held, target, text, fields)
        elif not file.replace(
            target,
            after,
            unless_changed_from=text,
            encoding="utf-8",
            newline="",
            still=(int(asked["device"]), int(asked["inode"])) if "inode" in asked else None,
            within=pathlib.Path(asked["within"]) if asked.get("within") else None,
        ):
            raise ValueError(_CHANGED)
        elif "resolves" in asked:
            _read_what_was_resolved(target, text, after, added.comment_id, signed.identity)
    return WRITTEN
