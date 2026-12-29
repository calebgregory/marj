"""Who writes a comment in an editor: identities from providers, in the order the person's
config gives for the file's folder (`[[identity.roots]]`), else everywhere (`[identity]
prefer`, default `["config", "system"]`).

- `config`: the `author` setting.
- `system`: the login name; always known, so it ends the order whether listed or not.
- any other source, such as `relay`: an identity a client gave marj (the Obsidian plugin gives
  the Relay login each time it starts), remembered in marj's state directory for the whole
  machine, so every editor on it signs the same way. (The command line signs as a lemon,
  `--as` or `--self`.) It is attribution an editor supplied, not proof of an account: any
  editor that starts marj may give one, and the latest kept for a source applies.

A comment signed with an identity that has an id names it (`who`) beside its plain `author`,
and the file holds an identity record for it, so a changed display name breaks nothing;
`config` and `system` have none.

lemonaid is the provider for lemons (`calling_lemon`). A lemon's identity says who wrote a
comment and is never one of the person's own, so no client may give one from `lemonaid`, and
we never remember one as the person's. We do remember, apart, each lemon that signs on this
machine (`remember_my_lemon`): those are the person's own lemons (`my_lemons`).
"""

import dataclasses
import getpass
import json
import os
import pathlib
import tempfile
import typing as ty

from . import config, host
from .comments import model

# A source names a file in the state directory, and comes from a client: keep it to a plain
# word, so no client can name a path outside the directory.
_SOURCE: ty.Final = model.SOURCE
_BUILT_IN: ty.Final = frozenset({"config", "system"})
LEMONS: ty.Final = model.LEMONS
_NOT_A_CLIENT_S: ty.Final = _BUILT_IN | {LEMONS}


@dataclasses.dataclass(frozen=True)
class Identity:
    source: str
    name: str
    id: str | None = None
    email: str | None = None

    def signer(self) -> model.Signer | None:
        """Who a comment signed with this identity names, or None for one without an id."""
        if self.id is None:
            return None
        return model.Signer(model.IdentityKey(self.source, self.id), self.name, self.email)

    def key(self) -> model.IdentityKey | None:
        return model.IdentityKey(self.source, self.id) if self.id is not None else None


def from_client(raw: object) -> Identity:
    """An identity a client sent (`{source, id, name, email?}`); ValueError when it isn't one."""
    if not isinstance(raw, dict):
        raise ValueError("an identity is an object")
    source, name, id_ = raw.get("source"), raw.get("name"), raw.get("id")
    email = raw.get("email")
    if not isinstance(source, str) or not _SOURCE.fullmatch(source):
        raise ValueError(f"an identity's source must be a plain lowercase word, not {source!r}")
    if source in _NOT_A_CLIENT_S:
        raise ValueError(f"a client can't give an identity from {source!r}")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("an identity needs a name")
    if not isinstance(id_, str) or not id_:
        raise ValueError("an identity needs an id")
    if email is not None and not isinstance(email, str):
        raise ValueError("an identity's email is a string")
    return Identity(source=source, name=name.strip(), id=id_, email=email or None)


def _directory() -> pathlib.Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return pathlib.Path(state).expanduser() / "identities"


def remember(identity: Identity) -> None:
    """Keep *identity* as its source's, for every editor on this machine, replacing the one
    before it; written whole or not at all."""
    directory = _directory()
    directory.mkdir(parents=True, exist_ok=True)
    data = json.dumps(dataclasses.asdict(identity))
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{identity.source}.", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(data)
        os.replace(temp, directory / f"{identity.source}.json")
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise


def remembered(source: str) -> Identity | None:
    """The identity last given for *source*, or None when none was, or it can't be read."""
    if not _SOURCE.fullmatch(source) or source in _NOT_A_CLIENT_S:
        return None
    try:
        raw = json.loads((_directory() / f"{source}.json").read_text(encoding="utf-8"))
        return from_client(raw) if raw.get("source") == source else None
    except (OSError, ValueError, AttributeError):
        return None


def _of(source: str, settings: config.Config) -> Identity | None:
    if source == "config":
        return Identity("config", settings.author) if settings.author else None
    if source == "system":
        return Identity("system", getpass.getuser())
    return remembered(source)


def signing(settings: config.Config, path: pathlib.Path | None = None) -> Identity:
    """The identity a comment written in an editor in *path* is signed with: the first in the
    order for that file that marj knows, else the login name."""
    for source in config.identity_prefer_for(settings, path):
        if (found := _of(source, settings)) is not None:
            return found
    return Identity("system", getpass.getuser())


def calling_lemon() -> model.IdentityKey | None:
    """The key of the lemon that runs this command, asked of lemonaid on each call, or None
    when it has no Lemon-ID or lemonaid can't say."""
    lemon_id = host.own_lemon_id()
    return model.IdentityKey(LEMONS, lemon_id) if lemon_id else None


def remember_my_lemon(lemon: model.IdentityKey) -> None:
    """Keep *lemon*, which signs a comment on this machine, among the person's own lemons. A
    line, a JSON record, is appended in one write, so lemons signing at the same time keep
    each other's. It starts with a line break too, so it never joins a line a failed write
    left unfinished, and a record cut short doesn't parse, so it never names another lemon.
    OSError when it isn't all written, so the next comment the lemon writes tries again."""
    if lemon in my_lemons():
        return
    path = _my_lemons_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = f"\n{json.dumps({'lemon_id': lemon.id})}\n".encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        written = os.write(fd, line)
    finally:
        os.close(fd)
    if written < len(line):
        raise OSError(f"wrote {written} of {len(line)} bytes to {path}")


def my_lemons() -> frozenset[model.IdentityKey]:
    """The lemons that have signed a comment on this machine. Kept from their first comment
    on, so a lemon that has since ended is still the person's. A line that isn't a whole
    record names no lemon, and costs the others nothing."""
    try:
        text = _my_lemons_path().read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return frozenset()
    lemon_ids = (_lemon_id(line) for line in text.splitlines())
    return frozenset(model.IdentityKey(LEMONS, each) for each in lemon_ids if each)


def _lemon_id(line: str) -> str | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    lemon_id = record.get("lemon_id") if isinstance(record, dict) else None
    return lemon_id if isinstance(lemon_id, str) and lemon_id else None


def _my_lemons_path() -> pathlib.Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return pathlib.Path(state).expanduser() / "my-lemons"


Mine = frozenset[str | model.IdentityKey]


def mine(settings: config.Config) -> Mine:
    """Every name, and every identity key, the person's own comments may carry, whichever
    identity signed them: a thread started under one is still theirs under another. Names are
    strings and keys `IdentityKey`s, so a name never passes for a key."""
    # Every source any order names: recognizing one's own comments isn't scoped, signing is.
    sources = {*settings.identity_prefer, "config", "system"}
    sources |= {source for root in settings.identity_roots for source in root.prefer}
    known = [_of(source, settings) for source in sorted(sources)]
    names = {each.name for each in known if each is not None}
    keys = {key for each in known if each is not None and (key := each.key()) is not None}
    return frozenset(names | keys)
