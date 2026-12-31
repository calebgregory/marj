"""Rewrite a file an earlier marj (or pith) wrote in today's spelling: `[marj:k7q]` markers
with no spaces inside an HTML comment, three-character ids, a `[marj:threads]` header, and
every record in the current version (`record_versions`)."""

import dataclasses
import json
import re
import typing as ty

from .. import model, parse, record_versions, records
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
    name it, and in its markers), the threads section's header renamed, and each record
    brought up to the current version. Markers inside code are text, and stay. A file
    already in today's spelling comes back unchanged. Raises ValueError when the result
    wouldn't read back as the same records, and when ids would change in a file holding
    records a later marj wrote, which may name them."""
    doc = parse.parse(text, kind)
    new_by_old: dict[str, str] = {}
    for old_id in _ids_in_file_order(doc):
        if not _CURRENT_ID.fullmatch(old_id):
            new_by_old[old_id] = _write.new_id(doc, also_taken=new_by_old.values())
    if new_by_old and doc.skipped:
        raise ValueError(
            "this file holds records a later marj wrote, which may name the ids we would"
            " change; update marj to migrate it"
        )

    edits = []
    for match, _ in parse.marker_matches(text, kind):
        respelled = _rename.marker_edit(kind, match, new_by_old.get(match["id"], match["id"]))
        if respelled.text != text[respelled.start : respelled.end]:
            edits.append(respelled)
    lines = parse.record_lines(text, kind)
    for line in lines:
        fields = _renamed_fields(line, doc, new_by_old)
        written = _json_object(line)
        current = record_versions.upgrade(written) if written is not None else None
        if isinstance(current, dict) and (current | fields) != written:
            edits.append(_rename.rewritten_record(text, kind, line, current | fields))
        elif fields:
            edits.append(_rename.record_edit(text, kind, line, fields))
    if doc.section is not None:
        # the header comes before the first record; a record may quote it
        header_end = min((line.offset for line in lines), default=doc.section.insert_at)
        header = text.find(_OLD_SECTION_HEADER, doc.section.start, header_end)
        if header != -1:
            edits.append(
                model.Edit(header, header + len(_OLD_SECTION_HEADER), model.SECTION_HEADER)
            )

    migrated = apply(text, edits)
    _check_same_records(text, doc, migrated, parse.parse(migrated, kind), new_by_old)
    return Migrated(migrated, new_by_old)


def _json_object(line: records.RecordLine) -> record_versions.Raw | None:
    """The record on `line`, or None when it isn't a JSON object, which `parse` reports."""
    try:
        written = json.loads(line.json_text)
    except (ValueError, RecursionError):
        return None
    return written if isinstance(written, dict) else None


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


def _check_same_records(
    text: str,
    before: model.Document,
    migrated: str,
    after: model.Document,
    new_by_old: dict[str, str],
) -> None:
    def renamed(comment_id: str | None) -> str | None:
        return new_by_old.get(comment_id, comment_id) if comment_id is not None else None

    def skipped_lines(source: str, doc: model.Document) -> list[str]:
        offsets = {s.offset for s in doc.skipped}
        lines = parse.record_lines(source, doc.kind)
        return [line.json_text for line in lines if line.offset in offsets]

    # in record order, which a migration keeps
    expected = [
        (renamed(c.id), renamed(c.re), c.author, c.who, c.at, c.body, c.mentions)
        for c in before.comments
    ]
    found = [(c.id, c.re, c.author, c.who, c.at, c.body, c.mentions) for c in after.comments]
    resolutions_kept = [
        (renamed(r.resolves), r.author, r.by_lemon, r.who, r.at) for r in before.resolutions
    ] == [(r.resolves, r.author, r.by_lemon, r.who, r.at) for r in after.resolutions]
    identities_kept = [dataclasses.replace(i, offset=0) for i in before.identities] == [
        dataclasses.replace(i, offset=0) for i in after.identities
    ]
    skipped_kept = skipped_lines(text, before) == skipped_lines(migrated, after)
    anchors_kept = [renamed(a.id) for a in before.anchors] == [a.id for a in after.anchors]
    if (
        expected != found
        or not (resolutions_kept and identities_kept and skipped_kept and anchors_kept)
        or len(after.errors) > len(before.errors)
    ):
        raise ValueError("the file wouldn't read back as the same records; nothing was written")
