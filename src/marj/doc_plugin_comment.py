"""The `comment` operation of `marj doc-plugin`: a document's text with a person's new comment
or reply in it. The plugin never writes the file: lemonaid writes the answer, and only while
the file still holds the text it sent."""

import pathlib
from collections import abc

from . import doc_plugin_keys
from .comments import edits, model, parse


def _offset(asked: abc.Mapping[str, str], name: str) -> int:
    value = asked.get(name, "")
    if not value.isdigit():
        raise ValueError(f"a new comment needs {name} <character offset>")
    return int(value)


def _below_threads(text: str, kind: model.FileKind, end: int) -> bool:
    section = parse.parse(text, kind).section
    return section is not None and end > section.start


def commented(path: str, text: str, fields: abc.Sequence[tuple[str, str]]) -> str:
    """*fields* are the request's: `author`, then `start` and `end` (character offsets into
    *text*) for a new thread or `re <key>` for a reply to the thread with that key in the
    `threads` answer, an optional `at`, and the comment as
    one `body` line per line."""
    kind = model.file_kind(str(pathlib.Path(path).resolve()))
    if kind is None:
        raise ValueError("marj doesn't comment in this kind of file")

    asked = dict(fields)
    author = asked.get("author", "").strip()
    body = "\n".join(value for name, value in fields if name == "body")
    if not author or not body.strip():
        raise ValueError("a comment needs an author and a body")

    at = asked.get("at") or None
    if "re" not in asked and _below_threads(text, kind, _offset(asked, "end")):
        raise ValueError(
            "this passage is below the file's marj threads section, where marj can't anchor"
            " a comment: move that section to the end of the file to comment here"
        )

    added = (
        edits.reply(
            text,
            kind,
            doc_plugin_keys.root_id(text, kind, asked["re"]),
            author=author,
            body=body,
            at=at,
        )
        if "re" in asked
        else edits.add_comment(
            text,
            kind,
            _offset(asked, "start"),
            _offset(asked, "end"),
            author=author,
            body=body,
            at=at,
        )
    )
    return edits.apply(text, added.edits)
