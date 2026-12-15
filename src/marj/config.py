"""marj's settings, from `MARJ_CONFIG`, else `~/.config/marj/config.toml`:

author = "Caleb Gregory"   # what your own comments are signed with; else your login name
recent_focus_minutes = 10  # how recently you were in an editor for `marj editor open` to use it
"""

import dataclasses
import getpass
import os
import pathlib
import sys
import tomllib
import typing as ty

_RECENT_FOCUS_MINUTES: ty.Final = 10.0


@dataclasses.dataclass(frozen=True)
class Config:
    author: str | None = None
    # `marj editor open` shows a file in an editor that doesn't have it open only if you were
    # in that editor within this many minutes; else it opens a new one beside the lemon.
    recent_focus_minutes: float = _RECENT_FOCUS_MINUTES

    def signature(self) -> str:
        """The author a comment you write in your editor gets. Set it to the name your Relay
        comments carry, so a thread names you the same way in code and in a vault."""
        return self.author or getpass.getuser()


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
    minutes = data.get("recent_focus_minutes", _RECENT_FOCUS_MINUTES)
    minutes_valid = (
        isinstance(minutes, int | float) and not isinstance(minutes, bool) and minutes >= 0
    )
    if not minutes_valid:
        print(
            f"Warning: recent_focus_minutes in {_path()} must be a number, 0 or more",
            file=sys.stderr,
        )
        minutes = _RECENT_FOCUS_MINUTES
    return Config(author=author, recent_focus_minutes=float(minutes))
