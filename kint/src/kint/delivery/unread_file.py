"""The unread file: a Markdown list of what the reader hasn't read, a heading for each
document and a link to each message, which the caller gives:

    ## plan.md

    - [Peter](</Users/you/notes/plan.md:31#marj:p1a>): is this still true?
    - [Peter](</Users/you/notes/plan.md:44#marj:k7q>) resolved: grams?

A message takes one line, cut to a readable length, and everything taken from a message or a
path is escaped, so nothing in a comment can become a link, a heading or a marker.
"""

import contextlib
import os
import pathlib
import re
import tempfile
import typing as ty
from collections import abc

_TEXT_LENGTH: ty.Final = 120
# what can start emphasis, code, a link or HTML (marj's markers) in the middle of a line
_MARKDOWN: ty.Final = re.compile(r"([\\`*_\[\]<>~])")
_IN_ANGLE_BRACKETS: ty.Final = re.compile(r"([\\<>])")


class Line(ty.NamedTuple):
    link: str | None  # where the message is; None for the document itself
    author: str
    resolution: bool
    text: str  # the message's first line, or for a resolution, that of what it resolves


class Listed(ty.NamedTuple):
    path: pathlib.Path
    lines: list[Line]


def render(documents: abc.Iterable[Listed]) -> str:
    """The file's text: empty when nothing is listed."""
    return "\n".join(_section(document) for document in documents)


def _section(document: Listed) -> str:
    name = escape(one_line(document.path.name))
    return "".join(
        [
            f"## {name}\n\n",
            *(f"- {_line(document.path, each)}\n" for each in document.lines),
        ]
    )


def _line(path: pathlib.Path, each: Line) -> str:
    """`[Peter](<link>): text`, the link in angle brackets so a space doesn't end it."""
    target = _IN_ANGLE_BRACKETS.sub(r"\\\1", _printable(each.link or str(path)))
    linked = f"[{escape(one_line(each.author))}](<{target}>)"
    text = escape(cut(each.text))
    if not each.resolution:
        return f"{linked}: {text}"
    return f"{linked} resolved: {text}" if text else f"{linked} resolved a thread"


def _printable(text: str) -> str:
    """*text* with each control character a space, and its other spaces kept, so a link
    stays one line and still names the file it did."""
    return "".join(c if c.isprintable() else " " for c in text)


def one_line(text: str) -> str:
    """*text* without control characters or runs of white space."""
    flat = "".join(c if c.isprintable() else " " for c in text)
    return " ".join(flat.split())


def cut(text: str, length: int = _TEXT_LENGTH) -> str:
    flat = one_line(text)
    return flat if len(flat) <= length else flat[: length - 1].rstrip() + "…"


def escape(text: str) -> str:
    return _MARKDOWN.sub(r"\\\1", text)


def write(path: pathlib.Path, text: str) -> None:
    """Replace *path* with *text* in one step, so a reader never sees half of it; a file that
    already says *text* is left alone."""
    with contextlib.suppress(OSError):
        if path.read_text(encoding="utf-8") == text:
            return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    ) as temporary:
        temporary.write(text)
    try:
        os.replace(temporary.name, path)
    except OSError:
        pathlib.Path(temporary.name).unlink(missing_ok=True)
        raise
