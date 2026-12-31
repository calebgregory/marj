"""Delete a comment, every reply below it and their resolutions; for a thread's first comment,
its markers too. The one edit besides `strip` that removes records, and only the editor
offers it: a person tidies a thread with it, and a lemon has no way to delete a comment.

It also removes the identity records no remaining comment or resolution names, as its signer
or in a mention, so the file keeps none it doesn't need. Another copy of the file may hold a
new comment that names one; after a sync that comment still says who signed it by its key, and
its signer's next comment there writes the record again (`_write.signed`). In a file holding
records a later marj wrote, which may name an identity, identity records stay, and so does
the section; and we refuse to delete a comment such a record may name
(`SkippedRecord.words`), which would leave it naming nothing.
"""

from .. import model, parse, records
from . import _write
from ._edit import apply
from .strip import check_markers, strip_edits


def delete(text: str, kind: model.FileKind, comment_id: str) -> list[model.Edit]:
    doc = _write.writable(text, kind)
    target = doc.comment(comment_id)
    if target is None:
        raise ValueError(f"no comment {comment_id} in this file")

    doomed = _with_replies(doc, comment_id)
    if any(record.words & doomed for record in doc.skipped):
        raise ValueError(
            "a record a later marj wrote may name this comment or a reply below it;"
            " update marj to delete it"
        )
    if len(doomed) == len(doc.comments) and not doc.skipped:
        # the last comment: everything goes as `strip` removes it, with its checks, so a
        # section with a line we can't read is refused rather than removed
        return strip_edits(text, kind)

    offsets = {c.offset for c in doc.comments if c.id in doomed}
    offsets |= {r.offset for r in doc.resolutions if r.resolves in doomed}
    if not doc.skipped:
        still_named = {c.who for c in doc.comments if c.id not in doomed}
        still_named |= {r.who for r in doc.resolutions if r.resolves not in doomed}
        still_named |= {
            key for c in doc.comments if c.id not in doomed for key in c.mentions.values()
        }
        offsets |= {i.offset for i in doc.identities if i.key not in still_named}
    edits = [
        _record_removal(text, line)
        for line in parse.record_lines(text, kind)
        if line.offset in offsets
    ]
    if target.re is None:
        edits += [model.Edit(*m.carrier, "") for m in check_markers(doc, {comment_id})]
    after = parse.parse(apply(text, edits), kind)
    if len(after.comments) != len(doc.comments) - len(doomed) or len(after.errors) > len(
        doc.errors
    ):
        raise ValueError(
            "the file wouldn't read back as intended after this edit; nothing was written"
        )
    return edits


def _with_replies(doc: model.Document, comment_id: str) -> set[str]:
    doomed, frontier = {comment_id}, [comment_id]
    while frontier:
        parent = frontier.pop()
        for comment in doc.comments:
            if comment.re == parent and comment.id not in doomed:
                doomed.add(comment.id)
                frontier.append(comment.id)
    return doomed


def _record_removal(text: str, line: records.RecordLine) -> model.Edit:
    """Removes the record's whole line, or only its JSON when the line goes on after it, as
    a Markdown section's last line may with its `-->`."""
    json_start = text.index(line.json_text, line.offset)
    json_end = json_start + len(line.json_text)
    line_end = _line_end(text, line.offset)
    if text[json_end:line_end].strip("\r\n"):
        return model.Edit(json_start, json_end, "")
    return model.Edit(line.offset, line_end, "")


def _line_end(text: str, offset: int) -> int:
    end = text.find("\n", offset)
    return len(text) if end < 0 else end + 1
