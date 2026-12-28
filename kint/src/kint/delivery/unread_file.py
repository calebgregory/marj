"""The unread file: a Markdown list of what the reader hasn't read, a heading for each
document and a link to the line of each message:

    ## plan.md

    - [plan.md:31](</Users/you/notes/plan.md:31>) Peter: is this still true?
    - [plan.md:44](</Users/you/notes/plan.md:44>) Peter resolved: grams?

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
    line: int | None  # in the document's text, 1-based; None when its place is gone
    said: str  # `Peter: is this still true?`, unescaped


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
            *(
                f"- {_link(document.path, name, each.line)} {escape(cut(each.said))}\n"
                for each in document.lines
            ),
        ]
    )


def _link(path: pathlib.Path, name: str, line: int | None) -> str:
    """A link to *line* of *path*, the path in angle brackets so a space doesn't end it."""
    target = str(path) if line is None else f"{path}:{line}"
    shown = name if line is None else f"{name}:{line}"
    escaped_target = _IN_ANGLE_BRACKETS.sub(r"\\\1", one_line(target))
    return f"[{shown}](<{escaped_target}>)"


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
