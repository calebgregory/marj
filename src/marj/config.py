"""marj's settings, from `MARJ_CONFIG`, else `~/.config/marj/config.toml`:

author = "Caleb Gregory"   # what your own comments are signed with; else your login name
reply_to = "branch"        # which comment a reply in an editor's thread panel answers: "branch",
                           # the latest in the cursor's branch, or "cursor", the one under it
autosave_on_comment = false  # whether an editor saves the file after each comment, reply,
                             # resolve, delete or move
notifications = true  # whether marj shows unread comments and tells you of new ones (kint)

[identity]
prefer = ["config", "system"]  # the order marj picks who signs your comments from (see
                               # `marj.identity`), wherever no root below holds the file

[[identity.roots]]             # an order for the files under one folder; the most
path = "~/work/notes"          # specific root that holds a file wins
prefer = ["relay", "config", "system"]
"""

import dataclasses
import os
import pathlib
import sys
import tomllib
import typing as ty

ReplyTo = ty.Literal["branch", "cursor"]


@dataclasses.dataclass(frozen=True)
class IdentityRoot:
    """An identity order for the files under *path* (resolved)."""

    path: pathlib.Path
    prefer: tuple[str, ...]


@dataclasses.dataclass(frozen=True)
class Config:
    author: str | None = None
    reply_to: ReplyTo = "branch"  # the default for every client; an editor's own setting wins
    autosave_on_comment: bool = False  # likewise
    notifications: bool = True
    identity_prefer: tuple[str, ...] = ("config", "system")
    identity_roots: tuple[IdentityRoot, ...] = ()


def identity_prefer_for(settings: Config, path: pathlib.Path | None) -> tuple[str, ...]:
    """The identity order for a comment in *path*: the most specific of *settings*' roots
    that holds it, else their `identity_prefer`. So an identity that carries an email
    (Relay's) signs only where its root lists it, and never in, say, a repository that is
    public."""
    if path is None:
        return settings.identity_prefer
    resolved = path.expanduser().resolve()
    holding = [
        r for r in settings.identity_roots if r.path == resolved or r.path in resolved.parents
    ]
    if not holding:
        return settings.identity_prefer
    return max(holding, key=lambda root: len(root.path.parts)).prefer


def _path() -> pathlib.Path:
    if override := os.environ.get("MARJ_CONFIG"):
        return pathlib.Path(override).expanduser()
    return pathlib.Path.home() / ".config" / "marj" / "config.toml"


def load() -> Config:
    try:
        data = tomllib.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        print(f"Warning: marj couldn't read {_path()}: {error}", file=sys.stderr)
        return Config()

    author = data.get("author")
    if author is not None and (not isinstance(author, str) or not author.strip()):
        print(f"Warning: author in {_path()} must be a non-empty string", file=sys.stderr)
        author = None
    reply_to = data.get("reply_to", "branch")
    if reply_to not in ("branch", "cursor"):
        print(f'Warning: reply_to in {_path()} must be "branch" or "cursor"', file=sys.stderr)
        reply_to = "branch"
    autosave_on_comment = data.get("autosave_on_comment", False)
    if not isinstance(autosave_on_comment, bool):
        print(f"Warning: autosave_on_comment in {_path()} must be true or false", file=sys.stderr)
        autosave_on_comment = False
    notifications = data.get("notifications", True)
    if not isinstance(notifications, bool):
        print(f"Warning: notifications in {_path()} must be true or false", file=sys.stderr)
        notifications = True
    identity_prefer = _identity_prefer(data.get("identity"))
    identity_roots = _identity_roots(data.get("identity"))
    return Config(
        author=author,
        reply_to=reply_to,
        autosave_on_comment=autosave_on_comment,
        notifications=notifications,
        identity_prefer=identity_prefer,
        identity_roots=identity_roots,
    )


def _identity_prefer(table: object) -> tuple[str, ...]:
    default = Config().identity_prefer
    if table is None:
        return default
    prefer = table.get("prefer", list(default)) if isinstance(table, dict) else None
    names = _names(prefer)
    if names is None:
        print(f"Warning: [identity] prefer in {_path()} must be a list of names", file=sys.stderr)
        return default
    return names


def _names(prefer: object) -> tuple[str, ...] | None:
    if not isinstance(prefer, list) or not all(isinstance(p, str) and p for p in prefer):
        return None
    return tuple(prefer)


def _identity_roots(table: object) -> tuple[IdentityRoot, ...]:
    """`[[identity.roots]]`, each `{path, prefer}`, with `path` absolute once `~` is expanded:
    a relative one would mean whatever folder the editor started in. An entry that isn't
    one is reported and left out on its own, so the files under it take the order of the
    next root that holds them, else the top-level one."""
    roots = table.get("roots", []) if isinstance(table, dict) else []
    if not isinstance(roots, list):
        print(f"Warning: [[identity.roots]] in {_path()} must be a list of tables", file=sys.stderr)
        return ()
    found: list[IdentityRoot] = []
    for entry in roots:
        path = entry.get("path") if isinstance(entry, dict) else None
        prefer = _names(entry.get("prefer")) if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path or prefer is None:
            print(
                f"Warning: an [[identity.roots]] entry in {_path()} needs a path and a prefer list",
                file=sys.stderr,
            )
            continue
        try:
            expanded = pathlib.Path(path).expanduser()
        except RuntimeError:  # `~someone` for a user this machine doesn't have
            expanded = None
        if expanded is None or not expanded.is_absolute():
            print(
                f"Warning: [[identity.roots]] path {path!r} in {_path()} must be absolute"
                " (or start with ~)",
                file=sys.stderr,
            )
            continue
        found.append(IdentityRoot(expanded.resolve(), prefer))
    return tuple(found)
