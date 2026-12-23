"""Append a resolution, which closes a comment and every reply below it."""

import typing as ty

from .. import model, parse
from . import _write
from ._edit import apply


def resolve(
    text: str,
    kind: model.FileKind,
    comment_id: str,
    *,
    author: str,
    at: str | None = None,
    signer: model.Signer | None = None,
    by_lemon: bool = False,
) -> model.Edit:
    """Append a resolution of `comment_id`, naming its signer's identity as a comment does."""
    doc = _write.writable(text, kind)
    if doc.comment(comment_id) is None:
        raise ValueError(f"no comment {comment_id} in this file")
    at = at or _write.now()
    signed = _write.signed(doc, signer, at)
    record: dict[str, ty.Any] = {
        "kind": "resolution",
        "resolves": comment_id,
        "author": author,
        **signed.who,
        "at": at,
    }
    if by_lemon:
        record["by"] = "lemon"
    edit = _write.append_records(text, doc, [*signed.identity_records, record])
    after = parse.parse(apply(text, [edit]), kind)
    if len(after.resolutions) != len(doc.resolutions) + 1 or len(after.errors) != len(doc.errors):
        raise ValueError(
            "the file wouldn't read back as intended after this edit; nothing was written"
        )
    return edit
