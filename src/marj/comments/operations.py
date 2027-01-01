"""The changes a lemon asks for, as data, so `marj comments` can apply one to the file or
send it to the editor server that has the file open, and both compute the same edits. A
comment an operation writes is marked as a lemon's (`"by": "lemon"`); a person's comments
come from the editor's own commands.
"""

import typing as ty
from collections import abc

import peop

from . import edits, kinds, listing, model, parse


class Add(ty.NamedTuple):
    lines: str  # `<a>-<b>` or `<a>`, 1-based and inclusive
    author: str
    body: str
    quote: str = ""  # anchor on this text within the lines, not the whole lines


class Reply(ty.NamedTuple):
    re: str
    author: str
    body: str
    after: str = ""  # the newest reply to `re` the lemon has read; needed once `re` has one


class Unseen(ValueError):
    """A reply refused because the comment it answers has replies its writer hasn't read."""


class Resolve(ty.NamedTuple):
    id: str
    author: str


class Strip(ty.NamedTuple):
    pass


Operation = Add | Reply | Resolve | Strip


def edits_for(
    operation: Operation,
    text: str,
    kind: model.FileKind,
    *,
    at: str | None = None,
    comment_id: str | None = None,
    who: model.IdentityKey | None = None,
    mentions: abc.Mapping[str, peop.Identity] | None = None,
) -> tuple[list[model.Edit], str | None]:
    """The edits against `text` that carry out `operation`, and the new comment's id when it
    writes one. `who` is the identity of the lemon that signs it, when it has one, and
    `mentions` whom each handle in its body names. `at` and
    `comment_id` fix the record's time and id, so the same operation tried again writes the
    same record. Raises ValueError for what the model refuses."""
    match operation:
        case Add(lines, author, body, quote):
            start, end = _body_line_range(text, kind, lines)
            if quote:
                start, end = quoted_range(text, kind, start, end, quote)
            added = edits.add_comment(
                text,
                kind,
                start,
                end,
                author=author,
                body=body,
                at=at,
                comment_id=comment_id,
                by_lemon=True,
                signer=_signer(who, author),
                mentions=mentions,
            )
            return added.edits, added.comment_id
        case Reply(re_, author, body, after):
            check_seen(parse.parse(text, kind), re_, after)
            added = edits.reply(
                text,
                kind,
                re_,
                author=author,
                body=body,
                at=at,
                comment_id=comment_id,
                by_lemon=True,
                signer=_signer(who, author),
                mentions=mentions,
            )
            return added.edits, added.comment_id
        case Resolve(resolved_id, author):
            edit = edits.resolve(
                text,
                kind,
                resolved_id,
                author=author,
                at=at,
                by_lemon=True,
                signer=_signer(who, author),
            )
            return [edit], None
        case Strip():
            stripped = edits.strip(text, kind)
            return ([model.Edit(0, len(text), stripped)] if stripped != text else []), None


def _signer(who: model.IdentityKey | None, author: str) -> model.Signer | None:
    return model.Signer(who, author) if who is not None else None


def landed(
    operation: Operation,
    text: str,
    kind: model.FileKind,
    *,
    at: str,
    comment_id: str | None,
    who: model.IdentityKey | None = None,
) -> bool:
    """Whether `text` already holds what `edits_for(operation, ..., at=at, who=who)` wrote, the
    comment `comment_id` for one that writes a comment."""
    match operation:
        case Add() | Reply():
            return (
                comment_id is not None and parse.parse(text, kind).comment(comment_id) is not None
            )
        case Resolve(resolved_id, author):
            return resolution_landed(
                text, kind, resolves=resolved_id, author=author, at=at, who=who, by_lemon=True
            )
        case Strip():
            return edits.strip(text, kind) == text


def resolution_landed(
    text: str,
    kind: model.FileKind,
    *,
    resolves: str,
    author: str,
    at: str,
    who: model.IdentityKey | None,
    by_lemon: bool,
) -> bool:
    """Whether `text` holds this resolution. Two people with one name can resolve one comment
    in one second, so `who` and `by_lemon` count too."""
    expected = (resolves, author, at, who, by_lemon)
    return any(
        (r.resolves, r.author, r.at, r.who, r.by_lemon) == expected
        for r in parse.parse(text, kind).resolutions
    )


def check_seen(doc: model.Document, re_: str, after: str) -> None:
    """Refuse a reply to `re_` from a lemon that hasn't read its newest reply. A first reply
    needs nothing; a later one names, in `after`, the newest reply it read, and is refused
    while a newer one exists. Two replies to one comment are fine once the second writer
    has seen the first. Raises `Unseen` with the comment and its replies, so the writer can
    decide at once whether it still has something to add."""
    # record order, not time: a record's `at` can be earlier than one written before it
    replies = sorted((c for c in doc.comments if c.re == re_), key=lambda c: c.offset)
    if not replies or (after and after == replies[-1].id):
        return

    parent = doc.comment(re_)
    unread = replies
    if after in [r.id for r in replies]:
        unread = replies[[r.id for r in replies].index(after) + 1 :]
    why = (
        f"comment {re_} has replies you haven't read; read them, then reply only with what"
        f" they don't already say, passing --after {replies[-1].id}"
    )
    shown = [f"{c.author} [{c.id}]: {c.body}" for c in ([parent] if parent else []) + unread]
    raise Unseen("\n".join([why, "", *shown]))


def quoted_range(
    text: str, kind: model.FileKind, start: int, end: int, quote: str
) -> tuple[int, int]:
    """Where `quote` appears in `text[start:end]`, which must be exactly once. Markdown and
    HTML can anchor part of a line; in Python an anchor covers whole lines."""
    if kind == "python":
        raise ValueError("--quote anchors part of a line, which Python can't do")
    found = text.find(quote, start, end)
    if found < 0:
        raise ValueError(f"--quote {quote!r} is not in those lines")
    if text.find(quote, found + 1, end) >= 0:
        raise ValueError(f"--quote {quote!r} appears more than once in those lines")
    return found, found + len(quote)


def _body_line_range(text: str, kind: model.FileKind, lines: str) -> tuple[int, int]:
    """`line_range`, counted in an HTML file's body alone, since its threads section can
    start partway through the body's last line and no line may take in any of it; a line
    that reaches into the section is refused. Other kinds count the whole file, and
    `edits.add_comment` refuses a range past the body unless `--quote` narrows it."""
    section = kinds.get(kind).find_section(text)[0] if kind == "html" else None
    if section is None:
        return line_range(text, lines)
    try:
        return line_range(text[: section.start], lines)
    except ValueError:
        line_range(text, lines)  # refuses lines past the file's end with the file's count
        raise ValueError(f"--lines {lines}: that reaches into the threads section") from None


def line_range(text: str, lines: str) -> tuple[int, int]:
    """`a-b` or `a` (1-based, inclusive) as offsets from the start of line a to the end of
    line b's text, before its own line ending. The empty "line" after a file's last line
    ending is not a line."""
    first_text, _, last_text = lines.partition("-")
    try:
        first, last = int(first_text), int(last_text or first_text)
    except ValueError:
        raise ValueError(f"--lines {lines}: expected <a>-<b> or <a>") from None
    starts = listing.line_starts(text)
    line_count = len(starts) - (starts[-1] == len(text))
    if not 1 <= first <= last <= line_count:
        raise ValueError(f"--lines {lines}: the file has {line_count} line(s)")
    last_line_end = starts[last] if last < len(starts) else len(text)
    last_line_text = text[starts[last - 1] : last_line_end].rstrip("\r\n")
    return starts[first - 1], starts[last - 1] + len(last_line_text)


def to_json(operation: Operation) -> dict[str, ty.Any]:
    return {"op": type(operation).__name__.lower(), **operation._asdict()}


def from_json(data: dict[str, ty.Any]) -> Operation:
    """Raises ValueError for anything but what `to_json` writes."""
    fields = {k: v for k, v in data.items() if k != "op"}
    if not all(isinstance(v, str) for v in fields.values()):
        raise ValueError("every field of an operation is a string")
    try:
        match data.get("op"):
            case "add":
                return Add(**fields)
            case "reply":
                return Reply(**fields)
            case "resolve":
                return Resolve(**fields)
            case "strip":
                return Strip(**fields)
    except TypeError:
        pass
    raise ValueError(f"not an operation: {data!r}")


def mentions_to_json(mentions: abc.Mapping[str, peop.Identity]) -> dict[str, dict[str, str]]:
    """Whom each handle names, to send beside an operation: the key, and the name for a file
    with no identity record for them."""
    return {
        handle: {"key": identity.key.text(), "name": identity.name}
        for handle, identity in mentions.items()
        if identity.key is not None
    }


def mentions_from_json(data: object) -> dict[str, peop.Identity]:
    """What `mentions_to_json` wrote; anything else in *data* is left out."""
    found: dict[str, peop.Identity] = {}
    for handle, given in data.items() if isinstance(data, dict) else ():
        key_text, name = (
            (given.get("key"), given.get("name")) if isinstance(given, dict) else ("", "")
        )
        key = peop.identity_key(key_text) if isinstance(key_text, str) else None
        if key is not None and isinstance(name, str) and name:
            found[handle] = peop.Identity(name, key)
    return found
