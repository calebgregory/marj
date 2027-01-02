"""The `comment` operation of `marj doc-plugin`: a document's text with a person's new comment
or reply in it, or with a thread resolved, which lemonaid writes, only while the file still holds
the text it sent.
`write-comment` (doc_plugin_write) writes the same comment through marj's own write path."""

import contextlib
import pathlib
import sys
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


def signer(path: pathlib.Path, asked: abc.Mapping[str, str]) -> identity.WebSigner:
    """Who signs what *asked*, a request's fields, writes in *path*: whoever signs in an editor
    there, but the request's `author` rather than the login name. lemonaid lets only the person
    whose machine this is write, and knows them by name alone."""
    return identity.signing_from_web(config.load(), path, asked.get("author", "").strip())


class Unconfirmed(ValueError):
    """What was written may or may not be in the file."""


@contextlib.contextmanager
def counted_as_the_readers(signed: identity.WebSigner) -> abc.Iterator[None]:
    """Around writing what *signed* signs. When that is the name lemonaid's page has, it is kept
    as the reader's (`identity.remember_web_name`) from before the write, since kint may hear of
    the comment at once, and given up again if the write is refused."""
    if not signed.by_web_name:
        yield
        return
    with identity.web_name_locked():
        before = identity.web_name()
        _keep_web_name(signed.identity.name)
        try:
            yield
        except Unconfirmed:
            raise
        except BaseException:
            _keep_web_name(before)
            raise


def _keep_web_name(name: str | None) -> None:
    try:
        identity.remember_web_name(name)
    except OSError as error:  # the comment can still be written
        print(f"marj couldn't keep {name} as your name: {error}", file=sys.stderr)


def added(
    path: str,
    text: str,
    fields: abc.Sequence[tuple[str, str]],
    comment_id: str | None = None,
    *,
    signed_by: peop.Identity | None = None,
) -> edits.Added:
    """The edits to *text* that add the comment *fields* ask for, as `commented` describes, with
    the id *comment_id* when given, so the same comment planned again keeps its id; or that resolve
    a thread, with the id of its first comment. Signed *signed_by*, by default the `signer`."""
    kind = model.file_kind(str(pathlib.Path(path).resolve()))
    if kind is None:
        raise ValueError("marj doesn't comment in this kind of file")

    asked = dict(fields)
    who = signed_by or signer(pathlib.Path(path), asked).identity
    at = asked.get("at") or None
    if "resolves" in asked:
        names = [name for name, _ in fields]
        if names.count("resolves") > 1 or not _COMMENT_FIELDS.isdisjoint(names):
            raise ValueError("a request resolves one thread or adds a comment, not both")

        root = doc_plugin_keys.root_id_to_resolve(text, kind, asked["resolves"])
        resolution = edits.resolve(
            text, kind, root, author=who.name, at=at, signer=model.signer(who)
        )
        return edits.Added(root, [resolution])

    body = "\n".join(value for name, value in fields if name == "body")
    if not asked.get("author", "").strip() or not body.strip():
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
            author=who.name,
            signer=model.signer(who),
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
            author=who.name,
            signer=model.signer(who),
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
    one `body` line per line; or `author`, `resolves <key>` and an optional `at` to resolve that
    thread. The `signer` signs it."""
    signed = signer(pathlib.Path(path), dict(fields))
    after = edits.apply(text, added(path, text, fields, signed_by=signed.identity).edits)
    with counted_as_the_readers(signed):
        return after
