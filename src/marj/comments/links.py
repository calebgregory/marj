"""Links to a comment: a file's path, the line of the comment's thread, and the comment's id,

    /Users/you/notes/plan.md:31#marj:p1a

The line lets an editor without marj open the file near the comment; marj's server follows
the id. A thread whose anchor is gone has no line: `/Users/you/notes/plan.md#marj:p1a`.
"""

import pathlib
import re
import typing as ty

# A whole Markdown link: its label, then its target in angle brackets or bare, escapes kept.
_MARKDOWN_LINK: ty.Final = re.compile(
    r"\[(?:\\.|[^\]\\])*\]\((?:<(?P<bracketed>(?:\\.|[^>\\\n])*)>|(?P<bare>[^)\s]+))\)"
)
_LINK: ty.Final = re.compile(r"^(?P<path>/.+?)(?::(?P<line>\d+))?#marj:(?P<comment_id>[^\s#]+)$")
_ESCAPED: ty.Final = re.compile(r"\\(.)")


class Link(ty.NamedTuple):
    path: pathlib.Path
    line: int | None
    comment_id: str


def link(path: pathlib.Path, line: int | None, comment_id: str) -> str:
    where = str(path) if line is None else f"{path}:{line}"
    return f"{where}#marj:{comment_id}"


def parse(target: str) -> Link | None:
    """The link *target* names, or None for any other target, such as a URL: a link to a
    comment names a file by its absolute path."""
    found = _LINK.match(target)
    if found is None:
        return None
    line = found["line"]
    return Link(pathlib.Path(found["path"]), int(line) if line else None, found["comment_id"])


def link_at(line_text: str, column: int) -> Link | None:
    """The comment link in a Markdown link whose label or target holds *column* (0-based) of
    *line_text*, or None."""
    for found in _MARKDOWN_LINK.finditer(line_text):
        if not (found.start() <= column < found.end()):
            continue
        target = found["bracketed"] if found["bracketed"] is not None else found["bare"]
        return parse(_ESCAPED.sub(r"\1", target))
    return None
