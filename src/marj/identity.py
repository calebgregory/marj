"""Who writes a comment in an editor. peop knows who the person is; here we say which of its
sources count, in the order the person's config gives for the file's folder
(`[[identity.roots]]`), else everywhere (`[identity] prefer`, default `["config",
"system"]`), and where in marj's state directory it keeps what it was given.

- `config`: the `author` setting.
- `system`: the login name; always known, so it ends the order whether listed or not.
- any other source, such as `relay`: an identity a client gave marj (the Obsidian plugin gives
  the Relay login each time it starts), remembered for the whole machine, so every editor on
  it signs the same way. (The command line signs as a lemon, `--as` or `--self`.) Any editor
  that starts marj may give one, and the latest kept for a source applies.

A comment signed with an identity that has a key names it (`who`) beside its plain `author`,
and the file holds an identity record for it, so a changed display name breaks nothing;
`config` and `system` have none.

lemonaid's page names the person who writes there (its `reader_name`), by a name alone. That
name signs only what they write there, and only when no source in the order but `system` knows
them; we remember the latest that signed (`remember_web_name`), since comments that carry it
are theirs.

lemonaid is the provider for lemons (`calling_lemon`). A lemon's identity says who wrote a
comment and is never one of the person's own, so no client may give one from `lemonaid`, and
we never remember one as the person's. We do remember, apart, each lemon that signs on this
machine (`remember_my_lemon`): those are the person's own lemons (`my_lemons`).
"""

import contextlib
import itertools
import os
import pathlib
import tempfile
import typing as ty

import peop
from peop import my_lemons as lemons_store
from peop.sources import config as config_source
from peop.sources import given, system

from . import config, file, host


def _directory() -> pathlib.Path:
    return config.state_dir() / "identities"


def _my_lemons_path() -> pathlib.Path:
    return config.state_dir() / "my-lemons"


def _web_name_path() -> pathlib.Path:
    return config.state_dir() / "web-name"


def _source(name: str, settings: config.Config) -> peop.Source[ty.Any]:
    if name == "config":
        return peop.Source(config_source, settings.author)
    if name == "system":
        return peop.Source(system, None)
    return peop.Source(given, given.Given(_directory(), name))


def remember(identity: peop.Identity) -> None:
    """Keep *identity*, which a client gave, for every editor on this machine."""
    given.remember(_directory(), identity)


def remember_everyone(source: object, raw: object) -> given.Kept:
    """Keep *raw*, everyone a client says *source* knows, for every editor on this machine;
    ValueError when it isn't a list of identities."""
    return given.remember_everyone(_directory(), source, raw)


def sources_for(
    settings: config.Config, path: pathlib.Path | None = None
) -> list[peop.Source[ty.Any]]:
    """The sources that count for the file at *path*, in its order: they say who signs a
    comment in it, and whom one may mention."""
    return [_source(name, settings) for name in config.identity_prefer_for(settings, path)]


def every_source_given() -> list[peop.Source[ty.Any]]:
    """Every source a client gave marj something for, listed in the config or not."""
    return [peop.Source(given, each) for each in given.list_given(_directory())]


def signing(settings: config.Config, path: pathlib.Path | None = None) -> peop.Identity:
    """Who signs a comment written in an editor in *path*: the first in the order for that
    file that marj knows, else the login name."""
    return peop.who_am_i(sources_for(settings, path)) or system.who_am_i()


class WebSigner(ty.NamedTuple):
    identity: peop.Identity
    by_web_name: bool  # no source knew the person, so the name lemonaid's page has signs


def signing_from_web(settings: config.Config, path: pathlib.Path, name: str) -> WebSigner:
    """Who signs what the person writes in *path* on lemonaid's page, which names them
    *name*: as `signing`, but that name, when there is one, rather than the login name."""
    before_system = itertools.takewhile(
        lambda source: source != "system", config.identity_prefer_for(settings, path)
    )
    known = peop.who_am_i(_source(source, settings) for source in before_system)
    if known is None and name:
        return WebSigner(peop.Identity(name), by_web_name=True)
    return WebSigner(known or system.who_am_i(), by_web_name=False)


def web_name_locked() -> contextlib.AbstractContextManager[None]:
    """Held from reading `web_name` until what it signs is written, since one name serves every
    file: a write refused in one puts back the name it read, and mustn't undo another's."""
    return file.locked(_web_name_path())


def remember_web_name(name: str | None) -> None:
    """Keep *name*, which signs what the person writes on lemonaid's page, in place of the one
    before, or none; OSError when that can't be done."""
    path = _web_name_path()
    if name == web_name():
        return
    if name is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(name)
        os.replace(temp, path)
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise


def web_name() -> str | None:
    """The name last kept by `remember_web_name`."""
    try:
        return _web_name_path().read_text(encoding="utf-8").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def calling_lemon() -> peop.IdentityKey | None:
    """The key of the lemon that runs this command, asked of lemonaid on each call, or None
    when it has no Lemon-ID or lemonaid can't say."""
    lemon_id = host.own_lemon_id()
    return peop.IdentityKey(peop.LEMONS, lemon_id) if lemon_id else None


def remember_my_lemon(lemon: peop.IdentityKey) -> None:
    """Keep *lemon*, which signs a comment on this machine, among the person's own lemons;
    OSError when it can't be kept."""
    lemons_store.remember(_my_lemons_path(), lemon)


def my_lemons() -> frozenset[peop.IdentityKey]:
    """The lemons that have signed a comment on this machine."""
    return lemons_store.remembered(_my_lemons_path())


Mine = frozenset[str | peop.IdentityKey]


def mine(settings: config.Config) -> Mine:
    """Every name, and every identity key, the person's own comments may carry, whichever
    identity signed them: a thread started under one is still theirs under another. They are
    also the keys a mention of the person may name. Names are strings and keys
    `IdentityKey`s, so a name never passes for a key."""
    # Every identity marj was given, listed in the config or not: the config decides who
    # signs, not who the person is, and kint decides only once whether a message is theirs.
    sources = [
        _source("config", settings),
        _source("system", settings),
        *every_source_given(),
    ]
    answers = [source.who_am_i() for source in sources]
    known = [each for each in answers if each is not None]
    keys = {each.key for each in known if each.key is not None}
    kept = web_name()
    names = {each.name for each in known} | ({kept} if kept else set())
    return frozenset(names | keys)
