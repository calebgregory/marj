"""`marj doc-plugin`: marj's comments, as a lemonaid document plugin (docs/doc-plugins.md
in lemonaid). lemonaid starts it once and sends it one request at a time on stdin:
`threads` lists the comments in a Python, Markdown or HTML file's threads section that wait
on the reader, `body` gives the text without marj's markers and section, so adding or
stripping comments never reads as an edit, and `comment` gives the text with a person's
comment added. Listed before `relay-comments`, so Relay reads what it leaves.
"""

import datetime as dt
import pathlib
import re
import shlex
import sys
import typing as ty
from collections import abc

from . import doc_plugin_comment, doc_plugin_keys, doc_plugin_write, signature
from .comments import edits, model, parse, threads

_HELLO: ty.Final = b"lemonaid-doc-plugin 1\n"
_COMMENT_LIMIT: ty.Final = 4000
_GIST_LENGTH: ty.Final = 100


def answer(operation: str, path: str, text: str, names: abc.Set[str]) -> str:
    # the target's kind, as `marj comments` decides it: a link `notes.md` to `code.py` is Python
    kind = model.file_kind(str(pathlib.Path(path).resolve()))
    if operation == "body":
        return body(text, kind)
    return "".join(f"{line}\n" for line in _yield_thread_lines(path, text, kind, names))


def body(text: str, kind: model.FileKind | None) -> str:
    """The text without marj's comments. Unlike `strip`, this removes every marker a root
    comment owns even when there are two or they are reversed: the body is only compared,
    never written back."""
    parsed = parse.parse(text, kind) if kind is not None else None
    if parsed is None or (parsed.section is None and not parsed.markers):
        return text
    root_ids = {c.id for c in parsed.comments if c.re is None}
    removed = [model.Edit(*m.carrier, "") for m in parsed.markers if m.id in root_ids]
    if parsed.section is not None:
        removed.append(model.Edit(parsed.section.start, parsed.section.end, ""))
    return edits.apply(text, removed)


def _yield_thread_lines(
    path: str, text: str, kind: model.FileKind | None, names: abc.Set[str]
) -> abc.Iterator[str]:
    """One record per thread: keyed by its first comment and a digest of all of it, so any
    change to the thread changes the key; the author who wrote last; and, when comments in
    it wait on the reader, those comments, each with its id."""
    parsed = parse.parse(text, kind) if kind is not None else None
    if parsed is None or parsed.section is None:
        return
    if any(e.kind in ("section", "record") for e in parsed.errors):
        yield "incomplete"  # a comment missing from this reading may only be unreadable
    waiting_ids = {c.id for c in threads.unanswered(parsed, signature.forms(names))}
    if waiting_ids:
        in_order = [c.id for c in parsed.comments if c.id in waiting_ids]
        yield f"note {_how_to_answer(path, in_order)}"
    for thread in threads.threads(parsed):
        nodes = doc_plugin_keys.nodes(thread.root)
        latest = max((n.comment for n in nodes), key=_written_order)
        waiting = [n.comment for n in nodes if n.comment.id in waiting_ids]
        yield f"thread {doc_plugin_keys.key(thread)}"
        yield f"last {_one_line(latest.author)}"
        if waiting:
            yield "waiting"
        yield f"gist {_gist(waiting[-1] if waiting else latest)}"
        shown = "\n\n".join(_text(c) for c in (waiting or [latest]))
        yield from (f"text {line}" for line in shown.split("\n"))
        yield from _yield_whole_thread(
            thread, nodes, resolvable=doc_plugin_keys.read_whole(parsed, thread)
        )


def _yield_whole_thread(
    thread: model.Thread, nodes: list[model.Node], *, resolvable: bool
) -> abc.Iterator[str]:
    """What a reader that shows the whole thread needs: the passage it is on, whether it is
    resolved or can be, and every comment, in the order the thread reads."""
    if thread.anchor is not None:
        yield f"span {thread.anchor.start} {thread.anchor.end}"
    if thread.root.resolved:
        yield "resolved"
    elif resolvable:
        yield "resolvable"
    for node in nodes:
        yield f"comment {_one_line(node.comment.author)}"
        if node.comment.at:
            yield f"at {_extended(node.comment.at)}"
        if node.comment.by_lemon:
            yield "lemon"
        yield from (f"body {line}" for line in re.split(r"\r\n?|\n", node.comment.body))


def _extended(at: str) -> str:
    """*at* in the extended ISO 8601 form a browser reads, when marj reads it as a time."""
    instant = model.instant(at)
    if instant is None:
        return "T".join(at.split())

    return (
        instant.strftime("%Y-%m-%dT%H:%M:%S")
        + (f".{instant.microsecond:06d}" if instant.microsecond else "")
        + "Z"
    )


def _written_order(comment: model.Comment) -> tuple[dt.datetime, int]:
    return model.instant(comment.at) or dt.datetime.min.replace(tzinfo=dt.UTC), comment.offset


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _shortened(said: str) -> str:
    if len(said) <= _COMMENT_LIMIT:
        return said
    omitted = len(said) - _COMMENT_LIMIT
    return f"{said[:_COMMENT_LIMIT]}... ({omitted} characters omitted; read the file for the rest)"


def _text(comment: model.Comment) -> str:
    about = f"re {comment.re}" if comment.re else "new thread"
    return (
        f"{_one_line(comment.author)} [{comment.id}, {about}]:\n{_shortened(comment.body.strip())}"
    )


def _gist(comment: model.Comment) -> str:
    return f"{_one_line(comment.author)} [{comment.id}]: {_one_line(comment.body)}"[:_GIST_LENGTH]


def _how_to_answer(path: str, ids: list[str]) -> str:
    quoted = shlex.quote(path)
    return (
        f"Ids: {', '.join(ids)}. Read them with their code: marj comments list {quoted}"
        f" --unanswered --self. Answer each with marj comments reply {quoted} --re <id>"
        " --self <body>. If someone replied first, the reply is refused and shows what they"
        " wrote: add only what they didn't say, with the --after it names, or nothing."
    )


class _Request(ty.NamedTuple):
    operation: str
    path: str
    text: str
    fields: list[tuple[str, str]]  # `<name> <value>` lines, in order

    @property
    def names(self) -> set[str]:
        return {value for name, value in self.fields if name == "name"}


def _request(stdin: ty.BinaryIO) -> _Request | None:
    """The next request, or None once stdin closes, even partway through a request."""
    first = stdin.readline()
    if not first.endswith(b"\n"):
        return None
    operation, _, path = first.decode().rstrip("\n").partition(" ")
    fields: list[tuple[str, str]] = []
    while (line := stdin.readline().decode()).endswith("\n") and not line.startswith("text "):
        name, _, value = line.rstrip("\n").partition(" ")
        fields.append((name, value))
    size = line.removeprefix("text ").strip()
    if not line.startswith("text ") or not size.isdigit():
        return None
    text = stdin.read(int(size))
    return _Request(operation, path, text.decode(), fields) if len(text) == int(size) else None


def _result(request: _Request) -> str:
    if request.operation == "comment":
        return doc_plugin_comment.commented(request.path, request.text, request.fields)
    if request.operation == "write-comment":
        return doc_plugin_write.written(request.path, request.text, request.fields)
    return answer(request.operation, request.path, request.text, request.names)


def serve(stdin: ty.BinaryIO, stdout: ty.BinaryIO) -> None:
    stdout.write(_HELLO)
    stdout.flush()
    while (request := _request(stdin)) is not None:
        if request.operation not in ("body", "threads", "comment", "write-comment"):
            stdout.write(f"error unknown operation {request.operation}\n".encode())
        else:
            try:
                result = _result(request).encode()
            except Exception as error:  # one bad document must not end the plugin
                stdout.write(f"error {_one_line(str(error)) or type(error).__name__}\n".encode())
            else:
                stdout.write(f"ok {len(result)}\n".encode() + result)
        stdout.flush()


def main() -> int:
    serve(sys.stdin.buffer, sys.stdout.buffer)
    return 0
