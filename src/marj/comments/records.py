"""The records in a threads section: reading and validating them, and writing one."""

import json
import re
import typing as ty
from collections import abc, defaultdict

import peop

from . import model, record_versions

_LINE_SEPARATORS: ty.Final = {"\u2028": "\\u2028", "\u2029": "\\u2029"}


class RecordLine(ty.NamedTuple):
    offset: int
    json_text: str


def _record_error(offset: int, message: str) -> model.ParseError:
    return model.ParseError(offset, message, "record")


def json_line(record: abc.Mapping[str, ty.Any]) -> str:
    """One record as JSON on one line. We escape U+2028 and U+2029, which some readers
    take for line breaks; each kind wraps the line for its file."""
    line = json.dumps(record, ensure_ascii=False)
    for separator, escaped in _LINE_SEPARATORS.items():
        line = line.replace(separator, escaped)
    return line


class Read(ty.NamedTuple):
    comments: tuple[model.Comment, ...]
    resolutions: tuple[model.Resolution, ...]
    identities: tuple[model.IdentityRecord, ...]
    skipped: tuple[model.SkippedRecord, ...]
    errors: list[model.ParseError]


def read(lines: abc.Iterable[RecordLine]) -> Read:
    """Each record, brought up to the current version (`record_versions`) and read by its
    kind. A record of a kind or a version we don't know is skipped, not an error: a later
    marj wrote it, and one that knows it will read it."""
    comments: list[model.Comment] = []
    resolutions: list[model.Resolution] = []
    identities: list[model.IdentityRecord] = []
    skipped: list[model.SkippedRecord] = []
    errors: list[model.ParseError] = []

    for line in lines:
        try:
            obj = json.loads(line.json_text)
        except json.JSONDecodeError as e:
            errors.append(_record_error(line.offset, f"a record is not JSON: {e.msg}"))
            continue
        except (ValueError, RecursionError):
            # The decoder's own limits: an integer too long to convert, nesting too deep.
            errors.append(_record_error(line.offset, "a record is too large to read"))
            continue

        record = _record(obj, line.offset)
        if isinstance(record, model.ParseError):
            errors.append(record)
        elif isinstance(record, model.Comment):
            comments.append(record)
        elif isinstance(record, model.Resolution):
            resolutions.append(record)
        elif isinstance(record, model.IdentityRecord):
            identities.append(record)
        else:
            skipped.append(record)

    return Read(tuple(comments), tuple(resolutions), tuple(identities), tuple(skipped), errors)


_COMMENT_FIELDS: ty.Final = frozenset(
    {"kind", "id", "author", "at", "body", "re", "span", "by", "who", "mentions"}
)
_RESOLUTION_FIELDS: ty.Final = frozenset({"kind", "resolves", "author", "at", "by", "who"})
_IDENTITY_FIELDS: ty.Final = frozenset({"kind", "key", "name", "email", "at"})


_SURROGATE: ty.Final = re.compile("[\ud800-\udfff]")


def _is_unicode(obj: dict[str, ty.Any]) -> bool:
    """Whether every string in the record, keys included, can be written as UTF-8: JSON's
    `\\ud800` escape decodes to a lone surrogate, which can't. Walked with a stack, since a
    record may nest deeper than the recursion limit allows."""
    stack: list[object] = [obj]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            if _SURROGATE.search(value):
                return False
        elif isinstance(value, dict):
            stack += value.keys()
            stack += value.values()
        elif isinstance(value, list):
            stack += value
    return True


_Record = model.Comment | model.Resolution | model.IdentityRecord | model.SkippedRecord


def _record(obj: object, offset: int) -> _Record | model.ParseError:
    if not isinstance(obj, dict):
        return _record_error(offset, "a record is not a JSON object")
    if not _is_unicode(obj):
        return _record_error(offset, "a record holds an escaped surrogate, which isn't text")

    current = record_versions.upgrade(obj)
    if current is None:
        return _record_error(offset, "a record's `v` is not a version")
    if isinstance(current, record_versions.TooNew):
        kind = obj.get("kind")
        return model.SkippedRecord(
            offset, kind if isinstance(kind, str) else None, current.version, _id_words(obj)
        )

    kind = current.get("kind")
    read_kind = _READERS.get(kind) if isinstance(kind, str) else None
    if read_kind is None:
        if not isinstance(kind, str):
            return _record_error(offset, "a record's `kind` is missing or not a word")
        return model.SkippedRecord(offset, kind, record_versions.CURRENT, _id_words(current))
    return read_kind(current, offset)


def _id_words(record: record_versions.Raw) -> frozenset[str]:
    """Every string in `record` but its `kind`, keys aside and however deep, that reads as a
    comment id."""
    found: set[str] = set()
    stack: list[object] = [value for key, value in record.items() if key != "kind"]
    while stack:
        value = stack.pop()
        if isinstance(value, str):
            if model.ID.fullmatch(value):
                found.add(value)
        elif isinstance(value, dict):
            stack += value.values()
        elif isinstance(value, list):
            stack += value
    return frozenset(found)


def _signed(record: record_versions.Raw, offset: int) -> tuple[str, str] | model.ParseError:
    """The `author` and `at` that comments and resolutions carry."""
    author, at = record.get("author"), record.get("at")
    if not isinstance(author, str) or not author:
        return _record_error(offset, "a record has no author")
    if not isinstance(at, str) or model.instant(at) is None:
        return _record_error(offset, "a record's `at` is not an ISO 8601 time in UTC")
    return author, at


def _resolution(record: record_versions.Raw, offset: int) -> model.Resolution | model.ParseError:
    signed = _signed(record, offset)
    if isinstance(signed, model.ParseError):
        return signed
    if "id" in record:
        return _record_error(offset, "a record has both `id` and `resolves`")
    if not isinstance(record.get("resolves"), str):
        return _record_error(offset, "a resolution's `resolves` is not an id")
    who = record.get("who")
    who_key = peop.identity_key(who) if isinstance(who, str) else None
    if who is not None and who_key is None:
        return _record_error(
            offset, f"a resolution of {record['resolves']} has a `who` that isn't `<source>:<id>`"
        )
    return model.Resolution(
        resolves=record["resolves"],
        author=signed[0],
        at=signed[1],
        by_lemon=record.get("by") == "lemon",
        who=who_key,
        offset=offset,
        extra={k: v for k, v in record.items() if k not in _RESOLUTION_FIELDS},
    )


def _comment(record: record_versions.Raw, offset: int) -> model.Comment | model.ParseError:
    signed = _signed(record, offset)
    if isinstance(signed, model.ParseError):
        return signed
    if "resolves" in record:
        return _record_error(offset, "a record has both `id` and `resolves`")
    comment_id, body = record.get("id"), record.get("body")
    re_, span, who = record.get("re"), record.get("span"), record.get("who")
    if not isinstance(comment_id, str) or not model.ID.fullmatch(comment_id):
        return _record_error(offset, "a comment's `id` is missing or not an id")
    if comment_id == model.SECTION_NAME:
        return _record_error(offset, f"`{model.SECTION_NAME}` can't be a comment id")
    if not isinstance(body, str):
        return _record_error(offset, f"comment {comment_id} has no body")
    if re_ is not None and not isinstance(re_, str):
        return _record_error(offset, f"comment {comment_id}'s `re` is not an id")
    if span is not None and not _is_span(span):
        return _record_error(offset, f"comment {comment_id}'s `span` is not [start, end]")
    if span is not None and re_ is None:
        return _record_error(offset, f"comment {comment_id} has a `span` but answers no comment")
    who_key = peop.identity_key(who) if isinstance(who, str) else None
    if who is not None and who_key is None:
        return _record_error(offset, f"comment {comment_id}'s `who` is not `<source>:<id>`")

    return model.Comment(
        id=comment_id,
        author=signed[0],
        at=signed[1],
        body=body,
        re=re_,
        span=(span[0], span[1]) if span is not None else None,
        by_lemon=record.get("by") == "lemon",  # any other value, or none, is a person's
        who=who_key,
        mentions=_mentions(record.get("mentions")),
        offset=offset,
        extra={k: v for k, v in record.items() if k not in _COMMENT_FIELDS},
    )


_HANDLE: ty.Final = re.compile(r"\S+")


def _mentions(value: object) -> dict[str, model.IdentityKey]:
    """The identity each handle names. We ignore an entry that isn't a handle and a
    `<source>:<id>`, and a handle that names two identities, capitalized one way and
    another. None of them is an error, which would hide the comment and stop notifications
    for the whole file."""
    if not isinstance(value, dict):
        return {}
    named: dict[str, model.IdentityKey] = {}
    keys_by_folded_handle: dict[str, set[model.IdentityKey]] = defaultdict(set)
    for handle, key_text in value.items():
        key = peop.identity_key(key_text) if isinstance(key_text, str) else None
        if key is not None and _HANDLE.fullmatch(handle):
            named[handle] = key
            keys_by_folded_handle[handle.casefold()].add(key)
    return {
        handle: key
        for handle, key in named.items()
        if len(keys_by_folded_handle[handle.casefold()]) == 1
    }


def _identity(record: record_versions.Raw, offset: int) -> model.IdentityRecord | model.ParseError:
    key_text, name, email, at = (
        record.get("key"),
        record.get("name"),
        record.get("email"),
        record.get("at"),
    )
    key = peop.identity_key(key_text) if isinstance(key_text, str) else None
    if key is None:
        return _record_error(offset, "an identity's `key` is missing or not `<source>:<id>`")
    if not isinstance(name, str) or not name:
        return _record_error(offset, f"identity {key_text} has no name")
    if email is not None and not isinstance(email, str):
        return _record_error(offset, f"identity {key_text}'s `email` is not text")
    if not isinstance(at, str) or model.instant(at) is None:
        return _record_error(offset, "a record's `at` is not an ISO 8601 time in UTC")
    return model.IdentityRecord(
        key=key,
        name=name,
        at=at,
        email=email,
        offset=offset,
        extra={k: v for k, v in record.items() if k not in _IDENTITY_FIELDS},
    )


_READERS: ty.Final[
    dict[str, ty.Callable[[record_versions.Raw, int], _Record | model.ParseError]]
] = {"comment": _comment, "resolution": _resolution, "identity": _identity}


def _is_span(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(v, int) and not isinstance(v, bool) for v in value)
        and 0 <= value[0] <= value[1]
    )
