"""The `comment` operation of `marj doc-plugin`: a document's text with a person's new comment
or reply in it, or with a thread resolved, which lemonaid writes, only while the file still holds
the text it sent.
`write-comment` (doc_plugin_write) writes the same comment through marj's own write path."""

import pathlib
from collections import abc

import peop

from . import config, doc_plugin_keys, identity, mentions
from .comments import edits, model, parse

_COMMENT_FIELDS = frozenset(("start", "end", "re", "body"))


def _offset(asked: abc.Mapping[str, str], name: str) -> int:
    value = asked.get(name, "")
    if not value.isdigit():
        raise ValueError(f"a new comment needs {name} <character offset>")
    return int(value)


def _below_threads(text: str, kind: model.FileKind, end: int) -> bool:
    section = parse.parse(text, kind).section
    return section is not None and end > section.start


def resolver(path: pathlib.Path) -> peop.Identity:
    """Who resolves a thread in *path* from lemonaid's page: whoever signs in an editor there.
    lemonaid lets only the person whose machine this is write, and knows them by name alone."""
    return identity.signing(config.load(), path)


def added(
    path: str,
    text: str,
    fields: abc.Sequence[tuple[str, str]],
    comment_id: str | None = None,
    *,
    resolved_by: peop.Identity | None = None,
) -> edits.Added:
    """The edits to *text* that add the comment *fields* ask for, as `commented` describes, with
    the id *comment_id* when given, so the same comment planned again keeps its id; or that resolve
    a thread, with the id of its first comment, signed *resolved_by*, by default the `resolver`."""
    kind = model.file_kind(str(pathlib.Path(path).resolve()))
    if kind is None:
        raise ValueError("marj doesn't comment in this kind of file")

    asked = dict(fields)
    author = asked.get("author", "").strip()
    at = asked.get("at") or None
    if "resolves" in asked:
        names = [name for name, _ in fields]
        if names.count("resolves") > 1 or not _COMMENT_FIELDS.isdisjoint(names):
            raise ValueError("a request resolves one thread or adds a comment, not both")

        root = doc_plugin_keys.root_id_to_resolve(text, kind, asked["resolves"])
        who = resolved_by or resolver(pathlib.Path(path))
        resolution = edits.resolve(
            text, kind, root, author=who.name, at=at, signer=model.signer(who)
        )
        return edits.Added(root, [resolution])

    body = "\n".join(value for name, value in fields if name == "body")
    if not author or not body.strip():
        raise ValueError("a comment needs an author and a body")

    mentioned = mentions.mentions_in(
        body, config.load(), pathlib.Path(path).resolve(), by_lemon=False
    )
    if "re" not in asked and _below_threads(text, kind, _offset(asked, "end")):
        raise ValueError(
            "this passage is below the file's marj threads section, where marj can't anchor"
            " a comment: move that section to the end of the file to comment here"
        )

    return (
        edits.reply(
            text,
            kind,
            doc_plugin_keys.root_id(text, kind, asked["re"]),
            author=author,
            body=body,
            at=at,
            comment_id=comment_id,
            mentions=mentioned.by_handle,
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
            comment_id=comment_id,
            mentions=mentioned.by_handle,
        )
    )


def commented(path: str, text: str, fields: abc.Sequence[tuple[str, str]]) -> str:
    """*fields* are the request's: `author`, then `start` and `end` (character offsets into
    *text*) for a new thread or `re <key>` for a reply to the thread with that key in the
    `threads` answer, an optional `at`, and the comment as
    one `body` line per line; or `resolves <key>` and an optional `at` to resolve that thread,
    signed by the `resolver` whatever `author` says."""
    return edits.apply(text, added(path, text, fields).edits)
