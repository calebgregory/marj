"""What another program gave for a source it names, such as `relay`: who the current user is
to it, as marj's Obsidian plugin gives your Relay login, and whom it knows. We keep the
latest given, in a directory the caller chooses, so it is known while that program is closed:

    <source>.json           who the current user is to that source: one identity
    <source>.everyone.json  everyone the source knows, replaced whole each time

Both hold names and emails, so only the user can read them. They are the word of whoever gave
them, not proof of an account.
"""

import json
import os
import pathlib
import re
import tempfile
import typing as ty

from ..handle import is_handle
from ..identity import Identity
from ..key import LEMONS, SOURCE_NAME, IdentityKey

# `config` and `system` are sources of their own, and a lemon is never the current user.
_NEVER_GIVEN: ty.Final = frozenset({"config", "system", LEMONS})
_EVERYONE: ty.Final = ".everyone.json"
# What JSON's `\ud800` escape decodes to, alone: not a character, and not writable as UTF-8.
_SURROGATE: ty.Final = re.compile("[\ud800-\udfff]")


class Given(ty.NamedTuple):
    directory: pathlib.Path
    source: str


def from_json(raw: object) -> Identity:
    """An identity as a program gives one (`{source, id, name, handle?, email?}`); ValueError
    when *raw* isn't one. A handle that isn't one (`peop.handle`) is left out."""
    if not isinstance(raw, dict):
        raise ValueError("an identity is an object")
    source, name, id_ = raw.get("source"), raw.get("name"), raw.get("id")
    email, handle = raw.get("email"), raw.get("handle")
    source = _checked_source(source)
    if not isinstance(name, str) or not name.strip():
        raise ValueError("an identity needs a name")
    if not isinstance(id_, str) or not id_:
        raise ValueError("an identity needs an id")
    if email is not None and not isinstance(email, str):
        raise ValueError("an identity's email is a string")
    if any(_SURROGATE.search(each) for each in (name, id_, email or "")):
        raise ValueError("an identity holds half a character, which can't be written as text")
    # Somebody whose handle nobody could type is still somebody: they only can't be mentioned.
    usable_handle = handle if isinstance(handle, str) and is_handle(handle) else None
    return Identity(name.strip(), IdentityKey(source, id_), email or None, usable_handle)


def _checked_source(source: object) -> str:
    # The source names a file here: anything but a plain word could name one elsewhere.
    if not isinstance(source, str) or not SOURCE_NAME.fullmatch(source):
        raise ValueError(f"an identity's source must be a plain lowercase word, not {source!r}")
    if source in _NEVER_GIVEN:
        raise ValueError(f"a client can't give an identity from {source!r}")
    return source


def _as_json(identity: Identity) -> dict[str, str | None]:
    source, id_ = identity.key or (None, None)
    record = {"source": source, "name": identity.name, "id": id_, "email": identity.email}
    return record if identity.handle is None else record | {"handle": identity.handle}


def remember(directory: pathlib.Path, identity: Identity) -> None:
    """Keep *identity* as the current user's from its source, replacing the one before; written
    whole or not at all. ValueError for one `from_json` wouldn't answer, which
    `who_am_i` would never find."""
    record = _as_json(identity)
    from_json(record)  # validate
    _replace(directory, f"{record['source']}.json", record)


class Kept(ty.NamedTuple):
    kept: int
    skipped: int


def remember_everyone(directory: pathlib.Path, source: object, raw: object) -> Kept:
    """Keep *raw*, a list of identities as a program gives them (`{id, name, handle?,
    email?}`), as everyone *source* knows, replacing the list before. One that isn't an
    identity is left out and counted.

    ValueError, with the list before kept, for what a program sends when it misread its own
    source: not a list, one id with two different details, or nobody a handle can name, as in
    an empty list. The one kept may then be old, but a key in it still names the same
    person."""
    source = _checked_source(source)
    if not isinstance(raw, list):
        raise ValueError("the identities a source knows are a list")
    by_key: dict[IdentityKey | None, Identity] = {}
    skipped = 0
    for each in raw:
        try:
            identity = from_json({**each, "source": source} if isinstance(each, dict) else each)
        except ValueError:
            skipped += 1
            continue
        if by_key.setdefault(identity.key, identity) != identity:
            raise ValueError(f"the list for {source} gives one id to two different identities")
    if not any(identity.handle for identity in by_key.values()):
        raise ValueError(f"nobody in the list for {source} has a usable handle")
    _replace(directory, f"{source}{_EVERYONE}", [_as_json(each) for each in by_key.values()])
    return Kept(len(by_key), skipped)


def _replace(directory: pathlib.Path, name: str, content: object) -> None:
    """Written whole or not at all, and readable by the user alone, as `mkstemp` makes it."""
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps(content))
        os.replace(temp, directory / name)
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise


def list_given(directory: pathlib.Path) -> list[Given]:
    """Every source something was given for in *directory*, by name: for a caller that must
    recognize the current user by any of them."""
    names = sorted({path.name.partition(".")[0] for path in directory.glob("*.json")})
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


def list_identities(state: Given, /) -> list[Identity]:
    """Everyone last given for the source; nobody when no list was, or it can't be read."""
    if not _may_be_given(state.source):
        return []
    path = state.directory / f"{state.source}{_EVERYONE}"
    try:
        everyone = [from_json(raw) for raw in json.loads(path.read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        return []
    return [each for each in everyone if each.key is not None and each.key.source == state.source]
