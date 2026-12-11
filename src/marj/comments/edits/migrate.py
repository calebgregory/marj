"""Rewrite a file an earlier marj (or pith) wrote in today's spelling: `[marj:k7q]` markers
with no spaces inside an HTML comment, three-character ids, and a `[marj:threads]` header."""

import re
import typing as ty

from .. import model, parse, records
from . import _rename, _write
from ._edit import apply

# An id as `new_id` writes it, which keeps its id when we migrate.
_CURRENT_ID: ty.Final = re.compile(r"[a-z0-9]{3,}")
_OLD_SECTION_HEADER: ty.Final = f"[lma:{model.SECTION_NAME}]"


class Migrated(ty.NamedTuple):
    text: str
    new_by_old: dict[str, str]


def migrate(text: str, kind: model.FileKind) -> Migrated:
    """`text` with every marker spelled as we write it now, every id that isn't one we
    would write replaced by a new one (in its record, in the replies and resolutions that
    name it, and in its markers), and the threads section's header renamed. Markers inside
    code are text, and stay. A file already in today's spelling comes back unchanged.
    Raises ValueError when the result wouldn't read back as the same comments."""
    doc = parse.parse(text, kind)
    new_by_old: dict[str, str] = {}
    for old_id in _ids_in_file_order(doc):
        if not _CURRENT_ID.fullmatch(old_id):
            new_by_old[old_id] = _write.new_id(doc, also_taken=new_by_old.values())

    edits = []
    for match, _ in parse.marker_matches(text, kind):
        respelled = _rename.marker_edit(kind, match, new_by_old.get(match["id"], match["id"]))
        if respelled.text != text[respelled.start : respelled.end]:
            edits.append(respelled)
    for line in parse.record_lines(text, kind):
        fields = _renamed_fields(line, doc, new_by_old)
        if fields:
            edits.append(_rename.record_edit(text, kind, line, fields))
    if doc.section is not None:
        header = text.find(_OLD_SECTION_HEADER, doc.section.start, doc.section.insert_at)
        if header != -1:
            edits.append(
                model.Edit(header, header + len(_OLD_SECTION_HEADER), model.SECTION_HEADER)
            )

    migrated = apply(text, edits)
    _check_same_comments(doc, parse.parse(migrated, kind), new_by_old)
    return Migrated(migrated, new_by_old)


def _ids_in_file_order(doc: model.Document) -> list[str]:
    named_at = sorted(
        [(c.offset, c.id) for c in doc.comments] + [(m.carrier[0], m.id) for m in doc.markers]
    )
    return list(dict.fromkeys(comment_id for _, comment_id in named_at))


def _renamed_fields(
    line: records.RecordLine, doc: model.Document, new_by_old: dict[str, str]
) -> dict[str, str]:
    comment = next((c for c in doc.comments if c.offset == line.offset), None)
    if comment is not None:
        fields = {"id": new_by_old[comment.id]} if comment.id in new_by_old else {}
        if comment.re is not None and comment.re in new_by_old:
            fields["re"] = new_by_old[comment.re]
        return fields
    resolution = next((r for r in doc.resolutions if r.offset == line.offset), None)
    if resolution is not None and resolution.resolves in new_by_old:
        return {"resolves": new_by_old[resolution.resolves]}
    return {}


def _check_same_comments(
    before: model.Document, after: model.Document, new_by_old: dict[str, str]
) -> None:
    def renamed(comment_id: str | None) -> str | None:
        return new_by_old.get(comment_id, comment_id) if comment_id is not None else None

    # in record order, which a migration keeps
    expected = [(renamed(c.id), renamed(c.re), c.author, c.at, c.body) for c in before.comments]
    found = [(c.id, c.re, c.author, c.at, c.body) for c in after.comments]
    anchors_kept = [renamed(a.id) for a in before.anchors] == [a.id for a in after.anchors]
    if expected != found or not anchors_kept or len(after.errors) > len(before.errors):
        raise ValueError("the file wouldn't read back as the same comments; nothing was written")
