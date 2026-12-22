"""marj's settings, from `MARJ_CONFIG`, else `~/.config/marj/config.toml`:

author = "Caleb Gregory"   # what your own comments are signed with; else your login name
reply_to = "branch"        # which comment a reply in an editor's thread panel answers: "branch",
                           # the latest in the cursor's branch, or "cursor", the one under it
autosave_on_comment = false  # whether an editor saves the file after each comment, reply,
                             # resolve, delete or move
"""

import dataclasses
import getpass
import os
import pathlib
import sys
import tomllib
import typing as ty

ReplyTo = ty.Literal["branch", "cursor"]


@dataclasses.dataclass(frozen=True)
class Config:
    author: str | None = None
    reply_to: ReplyTo = "branch"  # the default for every client; an editor's own setting wins
    autosave_on_comment: bool = False  # likewise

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
    reply_to = data.get("reply_to", "branch")
    if reply_to not in ("branch", "cursor"):
        print(f'Warning: reply_to in {_path()} must be "branch" or "cursor"', file=sys.stderr)
        reply_to = "branch"
    autosave_on_comment = data.get("autosave_on_comment", False)
    if not isinstance(autosave_on_comment, bool):
        print(f"Warning: autosave_on_comment in {_path()} must be true or false", file=sys.stderr)
        autosave_on_comment = False
    return Config(author=author, reply_to=reply_to, autosave_on_comment=autosave_on_comment)
