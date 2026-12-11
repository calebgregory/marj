"""marj's settings: the `[plugin.marj]` table in lemonaid's config file, which marj reads
itself (lemonaid's own parser doesn't know it). The file is `LEMONAID_CONFIG`, else
`~/.config/lemonaid/config.toml`, where lemonaid keeps it.

    [plugin.marj]
    # marj: review comments kept in your files (docs/marj.md)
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
    if override := os.environ.get("LEMONAID_CONFIG"):
        return pathlib.Path(override).expanduser()
    return pathlib.Path.home() / ".config" / "lemonaid" / "config.toml"


def load() -> Config:
    try:
        data = tomllib.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (OSError, tomllib.TOMLDecodeError) as error:
        print(f"Warning: marj couldn't read {_path()}: {error}", file=sys.stderr)
        return Config()

    plugins = data.get("plugin", {})
    table = plugins.get("marj", {}) if isinstance(plugins, dict) else None
    if not isinstance(table, dict):
        print("Warning: [plugin.marj] must be a table", file=sys.stderr)
        return Config()
    author = table.get("author")
    if author is not None and (not isinstance(author, str) or not author.strip()):
        print("Warning: [plugin.marj] author must be a non-empty string", file=sys.stderr)
        author = None
    return Config(author=author)
