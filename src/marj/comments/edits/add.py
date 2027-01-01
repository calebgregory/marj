"""Anchor a new thread and append its first comment."""

import typing as ty
from collections import abc

import peop

from .. import kinds, model
from . import _write
from ._edit import Added


def add_comment(
    text: str,
    kind: model.FileKind,
    start: int,
    end: int,
    *,
    author: str,
    body: str,
    at: str | None = None,
    comment_id: str | None = None,
    by_lemon: bool = False,
    signer: model.Signer | None = None,
    mentions: abc.Mapping[str, peop.Identity] | None = None,
) -> Added:
    """Anchor a new thread on `text[start:end]` and append its first comment.

    The file's kind places the markers (see `kinds`): a range that starts or ends inside
    code grows to cover it, since a marker there would be text. In Python an anchor
    covers whole lines, and an empty range anchors the line it is on; in Markdown an
    empty range is a point anchor. `mentions` is whom each handle in `body` names.
    """
    doc = _write.writable(text, kind)
    body_end = doc.section.start if doc.section else len(text)
    if not 0 <= start <= end <= body_end:
        raise ValueError(f"range {start}-{end} is not in the file's body (0-{body_end})")
    start, end = _before_crlf(text, start), _before_crlf(text, end)

    if comment_id is not None:
        _write.check_id_free(doc, comment_id)
    comment_id = comment_id or _write.new_id(doc)
    anchor_edits = kinds.get(kind).place_anchor(text, start, end, doc, comment_id)
    at = at or _write.now()
    signed = _write.signed(doc, signer, at)
    mentioned = _write.mentioned(doc, mentions or {}, signer, at)
    record: dict[str, ty.Any] = {
        "kind": "comment",
        "id": comment_id,
        "author": author,
        **signed.who,
        "at": at,
        "body": body,
        **mentioned.mentions,
    }
    if by_lemon:
        record["by"] = "lemon"
    appended = _write.append_records(
        text, doc, [*signed.identity_records, *mentioned.identity_records, record]
    )
    added = Added(comment_id, [*anchor_edits, appended])
    _write.check_readable(
        doc, text, added.edits, comment_id=comment_id, new_markers=len(anchor_edits)
    )
    return added


def _before_crlf(text: str, position: int) -> int:
    """`position`, moved off the middle of a CRLF, where a marker would leave a bare CR."""
    between_cr_and_lf = 0 < position < len(text) and text[position - 1 : position + 1] == "\r\n"
    return position - 1 if between_cr_and_lf else position
