"""A file's comments as messages, the general form of a comment that a host such as `kint`
or Vantage reads without knowing marj's records, and where each thread sits in the file's
text once the comments are taken out of it.

A message is `{key, kind, thread, author: {identity?, name, email?}, by_lemon, at, body,
resolved, mentions?}`. `kint` defines that shape, and nothing about places in a file belongs in it, so
`read` gives places beside the messages, by key:

    {"text": <the text without markers or the threads section>,
     "messages": [<message>, ...],
     "threads": [{"id", "anchor": {"start", "end"} | null, "resolved",
                  "comments": [{"key", "re", "span", "depth"}, ...]}, ...],
     "errors": [<message>, ...]}

An anchor's `start` and `end` count UTF-8 bytes into `text`, the unit a host that slices
bytes needs. A thread whose anchor is gone has `"anchor": null`.

`text` is what a host shows, so it fails closed: when, once every marker and the threads
section are out, it still holds what looks like marj's markup (an HTML comment with a
marker's key outside code, or a line that reads as one of marj's records, as a second
copy of the section or one marj couldn't find would leave), we take those out too, and
give no messages and no threads, since we can't tell which records are the file's.
"""

import re
import typing as ty

from kint import Author, Message

from . import kinds, model, parse, threads


class Anchor(ty.TypedDict):
    start: int
    end: int


class Place(ty.TypedDict):
    key: str
    re: str | None
    span: list[int] | None
    depth: int


class ThreadPlace(ty.TypedDict):
    id: str
    anchor: Anchor | None
    resolved: bool
    comments: list[Place]


class Read(ty.TypedDict):
    text: str
    messages: list[Message]
    threads: list[ThreadPlace]
    errors: list[str]


def key(comment_id: str, at: str) -> str:
    """A message's key: marj reuses an id once its comment is stripped, so the id alone could
    name an older comment."""
    return f"{comment_id}@{at}"


def resolution_key(resolution: model.Resolution) -> str:
    """`resolution:<id>@<at>:<who>`: the id it resolves, its time, and the identity key of
    whoever resolved it, else their name, so neither the comment it resolves nor someone
    else's resolution in the same second shares its key."""
    who = resolution.who.text() if resolution.who is not None else resolution.author
    return f"resolution:{key(resolution.resolves, resolution.at)}:{who}"


def messages(doc: model.Document) -> list[Message]:
    """Each thread's comments in tree order, then the resolutions of its comments in the order
    they were written. A resolution is a message of its own, with an empty body, keyed by
    `resolution_key`."""
    found: list[Message] = []
    for thread in threads.threads(doc):
        nodes = _in_tree_order(thread.root)
        thread_id = thread.root.comment.id
        found += [_comment_message(doc, node, thread_id) for node, _ in nodes]
        in_thread = {node.comment.id for node, _ in nodes}
        resolutions = [
            _resolution_message(doc, resolution, thread_id)
            for resolution in doc.resolutions
            if resolution.resolves in in_thread
        ]
        # two copies of one resolution, as a sync can leave, are one message
        keys_found = {message["key"] for message in found}
        for message in resolutions:
            if message["key"] not in keys_found:
                keys_found.add(message["key"])
                found.append(message)
    return found


def read(text: str, kind: model.FileKind) -> Read:
    doc = parse.parse(text, kind)
    removals = _comment_removals(doc)
    shown = _without(text, removals)
    leftovers = _markup_left(shown, kind)
    if leftovers:
        return Read(
            text=_without(shown, leftovers),
            messages=[],
            threads=[],
            errors=[
                *(error.message for error in doc.errors),
                "the text holds comment markup marj couldn't place, so it shows no comments",
            ],
        )
    places = []
    for thread in threads.threads(doc):
        anchor = None
        if thread.anchor is not None:
            start = _moved(thread.anchor.start, removals)
            end = _moved(thread.anchor.end, removals)
            anchor = Anchor(start=_bytes(shown, start), end=_bytes(shown, end))
        places.append(
            ThreadPlace(
                id=thread.root.comment.id,
                anchor=anchor,
                resolved=thread.root.resolved,
                comments=[
                    Place(
                        key=key(node.comment.id, node.comment.at),
                        re=node.comment.re,
                        span=list(node.comment.span) if node.comment.span else None,
                        depth=depth,
                    )
                    for node, depth in _in_tree_order(thread.root)
                ],
            )
        )
    return Read(
        text=shown,
        messages=messages(doc),
        threads=places,
        errors=[error.message for error in doc.errors],
    )


def comment_message(doc: model.Document, comment: model.Comment) -> Message:
    """*comment* as a message, as `messages` gives it, also when no thread holds it, such as a
    reply whose parent is gone: its thread is then the oldest comment above it the file holds,
    and it isn't resolved."""
    for thread in threads.threads(doc):
        for node, _ in _in_tree_order(thread.root):
            if node.comment is comment:
                return _comment_message(doc, node, thread.root.comment.id)
    by_id = {c.id: c for c in doc.comments}
    top, above = comment, {comment.id}
    while top.re is not None and top.re in by_id and top.re not in above:
        top = by_id[top.re]
        above.add(top.id)
    return _comment_message(doc, model.Node(comment=comment, replies=(), resolved=False), top.id)


def _comment_message(doc: model.Document, node: model.Node, thread_id: str) -> Message:
    comment = node.comment
    message = Message(
        key=key(comment.id, comment.at),
        kind="comment",
        thread=thread_id,
        author=_author(doc, comment.author, comment.who),
        by_lemon=comment.by_lemon,
        at=comment.at,
        body=comment.body,
        resolved=node.resolved,
    )
    if comment.mentions:
        message["mentions"] = sorted({key.text() for key in comment.mentions.values()})
    return message


def _resolution_message(
    doc: model.Document, resolution: model.Resolution, thread_id: str
) -> Message:
    return Message(
        key=resolution_key(resolution),
        kind="resolution",
        thread=thread_id,
        author=_author(doc, resolution.author, resolution.who),
        by_lemon=resolution.by_lemon,
        at=resolution.at,
        body="",
        resolved=True,
    )


def _author(doc: model.Document, name: str, who: model.IdentityKey | None) -> Author:
    """The record's own name is the one shown, as it was when it was written; the identity
    record gives the email."""
    author = Author(name=name)
    if who is not None:
        author["identity"] = who.text()
        known = doc.identity(who)
        if known is not None and known.email:
            author["email"] = known.email
    return author


def _in_tree_order(root: model.Node) -> list[tuple[model.Node, int]]:
    ordered, stack = [], [(root, 0)]
    while stack:
        node, depth = stack.pop()
        ordered.append((node, depth))
        stack += [(reply, depth + 1) for reply in reversed(node.replies)]
    return ordered


def _comment_removals(doc: model.Document) -> list[tuple[int, int]]:
    """The spans that hold comments: every marker, and the threads section. Unlike `strip`,
    which writes the file and so refuses whatever it can't be sure of, this only decides
    what a reader sees, and takes every marker, whatever its thread. Sorted, and never
    overlapping."""
    spans = [m.carrier for m in doc.markers]
    if doc.section is not None:
        spans.append((doc.section.start, doc.section.end))
    return sorted(spans)


_COMMENT: ty.Final = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_KEY: ty.Final = re.compile(r"\[/?(?:marj|lma):")
# An HTML comment that opens as a threads section, to its close or the text's end. A
# mention of the header in prose is no section.
_SECTION_TAIL: ty.Final = re.compile(r"<!--[ \t]*\[(?:marj|lma):threads\].*?(?:-->|\Z)", re.DOTALL)
# The shapes of marj's records, matched in the text rather than decoded, so a record cut
# short, or one with a character some readers take for a line break, still counts.
_RECORD_SHAPES: ty.Final = (
    re.compile(r'"kind"\s*:\s*"(?:comment|resolution|identity)"'),
    re.compile(r'"resolves"\s*:\s*"[^"]*".*"author"\s*:|"author"\s*:.*"resolves"\s*:'),
    re.compile(r'"id"\s*:\s*"[^"]*".*"author"\s*:.*"body"\s*:'),
)


def _markup_left(shown: str, kind: model.FileKind) -> list[tuple[int, int]]:
    """What in `shown` still looks like marj's markup: an HTML comment that opens as a
    threads section, to its close (or the text's end), wherever it is, code included; an HTML comment holding a marker's key outside code (inside it, a marker is
    an example); and a physical line with the shape of one of marj's records."""
    code = kinds.get(kind).code_regions(shown)

    def in_code(offset: int) -> bool:
        return any(region.start <= offset < region.end for region in code)

    spans = [match.span() for match in _SECTION_TAIL.finditer(shown)]
    spans += [
        match.span()
        for match in _COMMENT.finditer(shown)
        if _KEY.search(match.group()) and not in_code(match.start())
    ]
    at = 0
    for line in shown.split("\n"):
        if _has_a_record(line):
            spans.append((at, at + len(line)))
        at += len(line) + 1
    return _merged(spans)


_OBJECT_OPENS: ty.Final = re.compile(r'\{\s*"')


def _has_a_record(line: str) -> bool:
    """Whether a JSON object opens on `line` with a record's fields after it: prose that
    quotes a field (`"kind": "resolution"`) opens none."""
    opens = _OBJECT_OPENS.search(line)
    return opens is not None and any(shape.search(line, opens.start()) for shape in _RECORD_SHAPES)


def _merged(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _without(text: str, removals: list[tuple[int, int]]) -> str:
    kept, at = [], 0
    for start, end in removals:
        kept.append(text[at:start])
        at = max(at, end)
    kept.append(text[at:])
    return "".join(kept)


def _moved(offset: int, removals: list[tuple[int, int]]) -> int:
    """Where `offset` lands once `removals` are taken out."""
    removed_before = sum(min(end, offset) - start for start, end in removals if start < offset)
    return offset - removed_before


def _bytes(text: str, offset: int) -> int:
    return len(text[:offset].encode("utf-8"))
