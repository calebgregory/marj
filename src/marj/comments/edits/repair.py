"""Give a new id to a comment that shares its id with a different one, as when two people
comment in one file while apart and a sync brings both comments together."""

import datetime as dt
import re
import typing as ty
from collections import Counter, defaultdict

from .. import kinds, model, parse
from . import _rename, _write
from ._edit import apply

_Matches = list[tuple[re.Match[str], tuple[int, int]]]


class _Plan(ty.NamedTuple):
    fields_by_offset: dict[int, dict[str, str]]
    marker_edits: list[model.Edit]
    new_id: str


def repair_duplicate_ids(text: str, kind: model.FileKind, before: str) -> list[model.Edit]:
    """The edits that give a new id to each comment that shares its id with a different
    one in `text`, where `before` is the text as it last was with every id its own: the
    buffer before a sync brought the other side's comments in.

    `before` says which side is which. The comment it holds with the shared id is ours,
    and so are the replies and resolutions it holds that name it, and its anchor, found
    by the text it covers; whatever else names the id came with the other comment. Of the
    two, the one with the earlier `at` (the first in the file, when they tie) keeps the id,
    and the other gets a new one in its records, every copy of them included, the records
    that name it, and its markers. The new id comes from the renamed comment's record
    (`new_id`'s `seed`), so two machines that repair the same text write the same id.

    We leave an id alone, and its error stands, wherever that isn't enough to tell whose
    is whose: `before` has no comment with the id, more than two different comments share
    it, the markers with the id could pair more than one way, or not exactly one anchor
    covers what ours covered. We return no edits unless the result reads with fewer
    errors than `text`, and none for a file holding records a later marj wrote, which may
    name the id we would change."""
    doc = parse.parse(text, kind)
    if doc.skipped:
        return []
    known = parse.parse(before, kind)
    matches = parse.marker_matches(text, kind)
    lines_by_offset = {line.offset: line for line in parse.record_lines(text, kind)}

    fields_by_offset: dict[int, dict[str, str]] = defaultdict(dict)
    marker_edits: list[model.Edit] = []
    new_ids: list[str] = []
    shared = [i for i, n in Counter(c.id for c in doc.comments).items() if n > 1]
    for shared_id in shared:
        plan = _plan(text, kind, doc, known, before, matches, shared_id, new_ids)
        if plan is None:
            continue
        new_ids.append(plan.new_id)
        marker_edits += plan.marker_edits
        for offset, fields in plan.fields_by_offset.items():
            fields_by_offset[offset] |= fields

    edits = [
        *marker_edits,
        *(
            _rename.record_edit(text, kind, lines_by_offset[offset], fields)
            for offset, fields in fields_by_offset.items()
        ),
    ]
    if not edits or len(parse.parse(apply(text, edits), kind).errors) >= len(doc.errors):
        return []
    return edits


def _plan(
    text: str,
    kind: model.FileKind,
    doc: model.Document,
    known: model.Document,
    before: str,
    matches: _Matches,
    shared_id: str,
    new_ids: list[str],
) -> _Plan | None:
    ours_before = known.comment(shared_id)
    if ours_before is None:
        return None
    sharing = [c for c in doc.comments if c.id == shared_id]
    ours = [c for c in sharing if _stable(c) == _stable(ours_before)]
    theirs = [c for c in sharing if _stable(c) != _stable(ours_before)]
    if not ours or not theirs or len({_identity(c) for c in theirs}) > 1:
        return None
    anchors = _anchors_by_side(text, kind, before, matches, shared_id)
    if anchors is None:
        return None
    our_anchors, their_anchors = anchors

    ours_first = (_instant(ours[0]), ours[0].offset) <= (_instant(theirs[0]), theirs[0].offset)
    renamed, renamed_anchors = (theirs, their_anchors) if ours_first else (ours, our_anchors)
    new_id = _write.new_id(doc, also_taken=new_ids, seed=_seed(renamed[0]))

    fields_by_offset: dict[int, dict[str, str]] = {c.offset: {"id": new_id} for c in renamed}
    for record in _records_naming(doc, shared_id):
        record_is_ours = _was_known(record, known)
        if record_is_ours is None:
            return None
        if record_is_ours != ours_first:  # it names the renamed comment
            field = "re" if isinstance(record, model.Comment) else "resolves"
            fields_by_offset.setdefault(record.offset, {})[field] = new_id
    marker_edits = [
        _rename.marker_edit(kind, match, new_id) for anchor in renamed_anchors for match in anchor
    ]
    return _Plan(fields_by_offset, marker_edits, new_id)


def _identity(comment: model.Comment) -> tuple[object, ...]:
    return (
        comment.author,
        comment.who,
        comment.by_lemon,
        comment.at,
        comment.body,
        frozenset(comment.mentions.items()),
        comment.re,
        comment.span,
    )


def _stable(comment: model.Comment) -> tuple[object, ...]:
    """What names a comment even after someone edits its body by hand."""
    return (comment.id, comment.author, comment.who, comment.by_lemon, comment.at, comment.re)


def _instant(comment: model.Comment) -> dt.datetime:
    return model.instant(comment.at) or dt.datetime.max.replace(tzinfo=dt.UTC)


def _seed(comment: model.Comment) -> str:
    return "\n".join([comment.author, comment.at, comment.re or "", comment.body])


def _records_naming(doc: model.Document, comment_id: str) -> list[model.Comment | model.Resolution]:
    replies: list[model.Comment | model.Resolution] = [
        c for c in doc.comments if c.re == comment_id
    ]
    return replies + [r for r in doc.resolutions if r.resolves == comment_id]


def _was_known(record: model.Comment | model.Resolution, known: model.Document) -> bool | None:
    """Whether `known` held `record`, matched by what doesn't change when someone edits a
    body; None when `known` held a comment with its id that differs in those, so we can't
    tell whose it is."""
    if isinstance(record, model.Comment):
        held = [c for c in known.comments if c.id == record.id]
        if not held:
            return False
        return True if any(_stable(c) == _stable(record) for c in held) else None
    return any(_resolution_key(r) == _resolution_key(record) for r in known.resolutions)


def _resolution_key(resolution: model.Resolution) -> tuple[object, ...]:
    """What tells two resolutions apart: two people with one name can resolve in one second."""
    return (
        resolution.resolves,
        resolution.author,
        resolution.who,
        resolution.by_lemon,
        resolution.at,
    )


def _anchors_by_side(
    text: str, kind: model.FileKind, before: str, matches: _Matches, shared_id: str
) -> tuple[list[list[re.Match[str]]], list[list[re.Match[str]]]] | None:
    """Our anchor's markers and the other side's, or None when we can't tell them apart.

    Two anchors with one id have the same markers, so only where ours stood can tell
    them apart, and only while the text around it hasn't moved: we go by the body with
    every marker taken out, which the change must have left as it was, and take as ours
    the one anchor whose markers stand where ours stood in it. With no anchor in
    `before`, every anchor is theirs, and they may have only one."""
    anchors = _anchors_in_file_order(matches, shared_id)
    before_matches = parse.marker_matches(before, kind)
    ours_before = _anchors_in_file_order(before_matches, shared_id)
    if anchors is None or ours_before is None or len(ours_before) > 1:
        return None
    if not ours_before:
        return ([], anchors) if len(anchors) <= 1 else None
    unmarked_before, where_before = _without_markers(before, kind, before_matches)
    unmarked, where = _without_markers(text, kind, matches)
    if unmarked != unmarked_before:
        return None
    ours_stood = [where_before[m.start()] for m in ours_before[0]]
    ours = [a for a in anchors if [where[m.start()] for m in a] == ours_stood]
    theirs = [a for a in anchors if a not in ours]
    if len(ours) != 1 or len(theirs) > 1:
        return None
    return ours, theirs


def _without_markers(
    text: str, kind: model.FileKind, matches: _Matches
) -> tuple[str, dict[int, int]]:
    """The body with every marker's carrier taken out, and where each marker (by the
    start of its match) stands in it."""
    section = kinds.get(kind).find_section(text)[0]
    body_end = section.start if section else len(text)
    kept: list[str] = []
    where: dict[int, int] = {}
    position = removed = 0
    for match, (start, end) in sorted(matches, key=lambda m: m[1]):
        kept.append(text[position:start])
        removed += start - position
        where[match.start()] = removed
        position = max(position, end)
    kept.append(text[position:body_end])
    return "".join(kept), where


def _anchors_in_file_order(matches: _Matches, comment_id: str) -> list[list[re.Match[str]]] | None:
    """The markers of each anchor with this id, opening first, by where it opens; or None
    when they could pair more than one way: a closing marker with two or more openings
    still open before it (a point inside a range, or two ranges nested or overlapping),
    or with none."""
    anchors: list[list[re.Match[str]]] = []
    open_anchors: list[list[re.Match[str]]] = []
    for match, _ in matches:
        if match["id"] != comment_id:
            continue
        if not match["close"]:
            anchors.append([match])
            open_anchors.append(anchors[-1])
        elif len(open_anchors) == 1:
            open_anchors.pop().append(match)
        else:
            return None
    return anchors
