"""What giving comments new ids shares: rewriting a record's line and a marker in place."""

import json
import re
import typing as ty

from .. import kinds, model, records


def record_edit(
    text: str, kind: model.FileKind, line: records.RecordLine, fields: dict[str, ty.Any]
) -> model.Edit:
    """The record on `line` with `fields` set; see `rewritten_record`."""
    return rewritten_record(text, kind, line, json.loads(line.json_text) | fields)


def rewritten_record(
    text: str, kind: model.FileKind, line: records.RecordLine, record: dict[str, ty.Any]
) -> model.Edit:
    """`record` written over `line` from its start to the end of its JSON; the line's ending,
    and a Markdown section's `-->` after it, stay."""
    end = text.index(line.json_text, line.offset) + len(line.json_text)
    return model.Edit(
        line.offset, end, kinds.get(kind).encode_record(records.json_line(record), "")
    )


def marker_edit(kind: model.FileKind, match: re.Match[str], comment_id: str) -> model.Edit:
    return model.Edit(match.start(), match.end(), kinds.get(kind).spell_marker(match, comment_id))
