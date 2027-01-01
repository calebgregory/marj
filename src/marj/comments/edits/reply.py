"""Append a reply to a comment."""

import typing as ty
from collections import abc

import peop

from .. import model
from . import _write
from ._edit import Added


def reply(
    text: str,
    kind: model.FileKind,
    re_: str,
    *,
    author: str,
    body: str,
    span: tuple[int, int] | None = None,
    at: str | None = None,
    comment_id: str | None = None,
    by_lemon: bool = False,
    signer: model.Signer | None = None,
    mentions: abc.Mapping[str, peop.Identity] | None = None,
) -> Added:
    """Append a reply to comment `re_`, about `span` of its body when given. `mentions` is
    whom each handle in `body` names."""
    doc = _write.writable(text, kind)
    parent = doc.comment(re_)
    if parent is None:
        raise ValueError(f"no comment {re_} in this file")
    if span is not None and not 0 <= span[0] <= span[1] <= len(parent.body):
        raise ValueError(f"span {list(span)} is not in comment {re_}'s body")

    if comment_id is not None:
        _write.check_id_free(doc, comment_id)
    comment_id = comment_id or _write.new_id(doc)
    at = at or _write.now()
    signed = _write.signed(doc, signer, at)
    mentioned = _write.mentioned(doc, mentions or {}, signer, at)
    record: dict[str, ty.Any] = {"kind": "comment", "id": comment_id, "re": re_}
    if span is not None:
        record["span"] = list(span)
    record |= {"author": author, **signed.who, "at": at, "body": body, **mentioned.mentions}
    if by_lemon:
        record["by"] = "lemon"
    appended = _write.append_records(
        text, doc, [*signed.identity_records, *mentioned.identity_records, record]
    )
    added = Added(comment_id, [appended])
    _write.check_readable(doc, text, added.edits, comment_id=comment_id, new_markers=0)
    return added
