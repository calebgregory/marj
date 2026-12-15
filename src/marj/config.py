"""marj's settings, from `MARJ_CONFIG`, else `~/.config/marj/config.toml`:

author = "Caleb Gregory"   # what your own comments are signed with; else your login name
"""

import dataclasses
import getpass
import os
import pathlib
import sys
import tomllib


@dataclasses.dataclass(frozen=True)
class Config:
    author: str | None = None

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
    return Config(author=author)
