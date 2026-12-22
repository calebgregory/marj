"""The versions of a threads record, and the steps that take a record from each version to the
next. A reader brings every record it reads up to `CURRENT` with `upgrade` and then reads only
that version; a writer writes only `CURRENT`. A record of a version later than ours was
written by a later marj, and we skip it rather than misread it.

    version 1   {"id": ...}  {"resolves": ...}          kind told by which fields it has
       │ _v1_to_v2
    version 2   {"kind": "comment", ...}  {"kind": "resolution", ...}  {"kind": "identity", ...}

A record names its version in `v`. Version 2 records leave it out: a record with no `v` is
version 2 when it has a `kind`, and version 1 otherwise, and the step to version 2 drops a
`v` of 1. A record version 3 or later writes `v`, which a version 2 reader takes as too new.

To add a version: write the step from the one before as a function of one record, add it to
`_STEPS`, and raise `CURRENT`. A step takes and returns a plain record, so each one reads
like the change to the format that it is, and the steps compose.
"""

import typing as ty

Raw = dict[str, ty.Any]

CURRENT: ty.Final = 2


def _v1_to_v2(record: Raw) -> Raw:
    """Version 1 had two kinds, told apart by their fields: a resolution names the comment it
    `resolves`, and any other record is a comment."""
    kind = "resolution" if "resolves" in record else "comment"
    return {"kind": kind, **{k: v for k, v in record.items() if k != "v"}}


_STEPS: ty.Final[dict[int, ty.Callable[[Raw], Raw]]] = {1: _v1_to_v2}


class TooNew(ty.NamedTuple):
    """A record of a version later than `CURRENT`."""

    version: int


def version_of(record: Raw) -> int | None:
    """The version `record` is written in, or None when its `v` isn't a version."""
    if "v" not in record:
        return 2 if "kind" in record else 1
    version = record["v"]
    if type(version) is not int or version < 1:
        return None
    return version


def upgrade(record: Raw) -> Raw | TooNew | None:
    """`record` in version `CURRENT`, through each step from its own; `TooNew` when it is
    later than ours, and None when its `v` isn't a version."""
    version = version_of(record)
    if version is None:
        return None
    if version > CURRENT:
        return TooNew(version)
    while version < CURRENT:
        record = _STEPS[version](record)
        version += 1
    return record
