"""What every command that writes a record shares: ids, times, encoding, appending to
the threads section, and the checks before and after a write."""

import datetime as dt
import functools
import importlib.resources
import itertools
import random
import re
import string
import typing as ty
from collections import abc

import peop

from .. import kinds, model, parse, records
from ._edit import apply

_ID_ALPHABET: ty.Final = string.ascii_lowercase + string.digits
_ID_LENGTH: ty.Final = 3
# Random tries at one length before we list every id of that length to find a free one.
_RANDOM_TRIES: ty.Final = 50


def now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def new_id(
    doc: model.Document, *, also_taken: abc.Iterable[str] = (), seed: str | None = None
) -> str:
    """Three lowercase letters and digits that no comment or anchor in `doc` uses, nor any
    of `also_taken`, nor any a record a later marj wrote may use, and that aren't forbidden (`forbidden_ids`). A file that holds every
    such id gets four characters. With `seed`, the same seed and the same taken ids give
    the same id, so two machines that rename one comment give it one new id."""
    taken = taken_ids(doc) | {i.lower() for i in also_taken}
    choose = random.Random(seed).choice if seed is not None else random.SystemRandom().choice

    def free(candidate: str) -> bool:
        return candidate not in taken and candidate not in forbidden_ids()

    for length in itertools.count(_ID_LENGTH):
        for _ in range(_RANDOM_TRIES):
            candidate = "".join(choose(_ID_ALPHABET) for _ in range(length))
            if free(candidate):
                return candidate
        every_id = ("".join(chars) for chars in itertools.product(_ID_ALPHABET, repeat=length))
        if (found := next(filter(free, every_id), None)) is not None:
            return found
    raise AssertionError("unreachable")


@functools.cache
def forbidden_ids() -> frozenset[str]:
    """Ids `new_id` never picks: words, and spellings of them with digits, that we don't
    want in a file. One per line in `forbidden_ids.txt`; `#` starts a comment."""
    listed = importlib.resources.files("marj.comments").joinpath("forbidden_ids.txt").read_text()
    return frozenset(
        word.lower() for line in listed.splitlines() if (word := line.split("#", 1)[0].strip())
    )


def encode(record: abc.Mapping[str, ty.Any], kind: model.FileKind, newline: str = "\n") -> str:
    """One record as its line in the threads section, line ending included."""
    return kinds.get(kind).encode_record(records.json_line(record), newline)


def append_record(text: str, doc: model.Document, record: abc.Mapping[str, ty.Any]) -> model.Edit:
    """Append `record` to the threads section, starting the section if there is none.

    A new section starts as its kind spells it (`new_section`), and `strip` removes all of it.
    """
    return append_records(text, doc, [record])


def append_records(
    text: str, doc: model.Document, records_to_append: abc.Sequence[abc.Mapping[str, ty.Any]]
) -> model.Edit:
    """Append `records_to_append`, in order, as one edit; see `append_record`."""
    newline = doc.newline
    lines = "".join(encode(record, doc.kind, newline) for record in records_to_append)
    if doc.section is not None:
        at = doc.section.insert_at
        needs_newline = at > 0 and text[at - 1] != "\n"
        return model.Edit(at, at, (newline if needs_newline else "") + lines)
    return model.Edit(len(text), len(text), kinds.get(doc.kind).new_section(lines, newline))


class Signed(ty.NamedTuple):
    """What signing a comment adds: its `who`, and the identity record to append before it."""

    who: dict[str, str]
    identity_records: list[dict[str, ty.Any]]


def signed(doc: model.Document, signer: model.Signer | None, at: str) -> Signed:
    """The comment names `signer` by key; the file gets an identity record for them unless the
    one that counts (`Document.identity`) already gives the same name and email. A lemon
    gets none: its name is the comment's `author` and it has no email, so the record would
    tell nothing, and marj 0.5.0 and earlier take an identity record for an error, while they
    read `who` on a comment."""
    if signer is None:
        return Signed({}, [])
    if signer.key.source == peop.LEMONS and signer.email is None:
        return Signed({"who": signer.key.text()}, [])
    known = doc.identity(signer.key)
    if known is not None and (known.name, known.email) == (signer.name, signer.email):
        return Signed({"who": signer.key.text()}, [])
    record: dict[str, ty.Any] = {"kind": "identity", "key": signer.key.text(), "name": signer.name}
    if signer.email:
        record["email"] = signer.email
    record["at"] = at
    return Signed({"who": signer.key.text()}, [record])


class Mentioned(ty.NamedTuple):
    """What mentioning people adds: the comment's `mentions`, and the identity records to
    append before it."""

    mentions: dict[str, dict[str, str]]
    identity_records: list[dict[str, ty.Any]]


def mentioned(
    doc: model.Document,
    by_handle: abc.Mapping[str, peop.Identity],
    signer: model.Signer | None,
    at: str,
) -> Mentioned:
    """The comment names each person by key; the file gets an identity record for one it has
    none for, so a reader can show their name. The record leaves out their email: only their
    own signature puts that in a file (`signed`)."""
    key_by_handle = {
        handle: identity.key for handle, identity in by_handle.items() if identity.key is not None
    }
    if not key_by_handle:
        return Mentioned({}, [])
    name_by_key = {
        identity.key: identity.name
        for identity in by_handle.values()
        if identity.key is not None
        and doc.identity(identity.key) is None
        and (signer is None or signer.key != identity.key)
    }
    return Mentioned(
        {"mentions": {handle: key.text() for handle, key in key_by_handle.items()}},
        [
            {"kind": "identity", "key": key.text(), "name": name, "at": at}
            for key, name in name_by_key.items()
        ],
    )


def writable(text: str, kind: model.FileKind) -> model.Document:
    if re.search(r"\r(?!\n)", text):
        raise ValueError("this file ends lines with a bare CR, which we don't write to")
    return parse.parse(text, kind)


def taken_ids(doc: model.Document) -> set[str]:
    """The ids `doc` uses, lowercased: its comments' and anchors', and any a record a later
    marj wrote may use (`SkippedRecord.words`)."""
    return (
        {c.id.lower() for c in doc.comments}
        | {m.id.lower() for m in doc.markers}
        | {word.lower() for record in doc.skipped for word in record.words}
    )


def check_id_free(doc: model.Document, comment_id: str) -> None:
    if comment_id.lower() in taken_ids(doc):
        raise ValueError(f"id {comment_id} is already used in this file")


def check_readable(
    before: model.Document,
    text: str,
    edits: list[model.Edit],
    *,
    comment_id: str,
    new_markers: int,
) -> None:
    """Refuse edits whose result we can't read back as exactly what we meant to add: the
    new comment once, its anchor if it has one, and everything that was there before,
    with no new errors. The file's layout can defeat a write, as when an unclosed fence
    would swallow the threads section, and so can an insertion inside existing markup."""
    after = parse.parse(apply(text, edits), before.kind)
    new_comment_once = [c.id for c in after.comments].count(comment_id) == 1
    anchored_if_expected = new_markers == 0 or after.anchor(comment_id) is not None
    markers_kept = len(after.markers) == len(before.markers) + new_markers
    anchors_kept = {a.id for a in before.anchors} <= {a.id for a in after.anchors}
    no_new_errors = len(after.errors) == len(before.errors)
    if not (
        new_comment_once
        and anchored_if_expected
        and markers_kept
        and anchors_kept
        and no_new_errors
    ):
        raise ValueError(
            "the file wouldn't read back as intended after this edit; nothing was written"
        )
