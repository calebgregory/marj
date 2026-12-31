"""The current user's identity, as another program gave it, such as the Relay login that marj's
Obsidian plugin gives each time it starts. A source such as `relay` knows many people, but we
keep only who the current user is to it: one identity for each source, the latest given, in
`<source>.json` in a directory the caller chooses, so it is known while that program is closed.

It is the word of whoever gave it, not proof of an account.
"""

import json
import os
import pathlib
import tempfile
import typing as ty

from ..identity import Identity
from ..key import LEMONS, SOURCE_NAME, IdentityKey

# `config` and `system` are sources of their own, and a lemon is never the current user.
_NEVER_GIVEN: ty.Final = frozenset({"config", "system", LEMONS})


class Given(ty.NamedTuple):
    directory: pathlib.Path
    source: str


def from_json(raw: object) -> Identity:
    """An identity as a program gives one (`{source, id, name, email?}`); ValueError when *raw*
    isn't one."""
    if not isinstance(raw, dict):
        raise ValueError("an identity is an object")
    source, name, id_ = raw.get("source"), raw.get("name"), raw.get("id")
    email = raw.get("email")
    # The source names a file here: anything but a plain word could name one elsewhere.
    if not isinstance(source, str) or not SOURCE_NAME.fullmatch(source):
        raise ValueError(f"an identity's source must be a plain lowercase word, not {source!r}")
    if source in _NEVER_GIVEN:
        raise ValueError(f"a client can't give an identity from {source!r}")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("an identity needs a name")
    if not isinstance(id_, str) or not id_:
        raise ValueError("an identity needs an id")
    if email is not None and not isinstance(email, str):
        raise ValueError("an identity's email is a string")
    return Identity(name.strip(), IdentityKey(source, id_), email or None)


def remember(directory: pathlib.Path, identity: Identity) -> None:
    """Keep *identity* as the current user's from its source, replacing the one before; written
    whole or not at all. ValueError for one `from_json` wouldn't answer, which
    `who_am_i` would never find."""
    source, id_ = identity.key or (None, None)
    record = {"source": source, "name": identity.name, "id": id_, "email": identity.email}
    from_json(record)  # validate
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{source}.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(record))
        os.replace(temp, directory / f"{source}.json")
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise


def list_given(directory: pathlib.Path) -> list[Given]:
    """Every source with an identity in *directory*, by name: for a caller that must
    recognize the current user by any of them."""
    names = sorted(path.stem for path in directory.glob("*.json"))
    return [Given(directory, name) for name in names if _may_be_given(name)]


def _may_be_given(source: str) -> bool:
    return SOURCE_NAME.fullmatch(source) is not None and source not in _NEVER_GIVEN


def who_am_i(state: Given, /) -> Identity | None:
    """The current user's identity last given for the source, or None when none was, or it
    can't be read."""
    if not _may_be_given(state.source):
        return None
    try:
        raw = json.loads((state.directory / f"{state.source}.json").read_text(encoding="utf-8"))
        identity = from_json(raw)
    except (OSError, ValueError):
        return None
    return identity if identity.key is not None and identity.key.source == state.source else None
