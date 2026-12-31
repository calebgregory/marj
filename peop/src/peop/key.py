"""An identity's key, which alone decides who somebody is. Written out, it is `<source>:<id>`."""

import re
import typing as ty

# A source's name: a plain word, so it has no `:`, and is safe as a file's name.
SOURCE_NAME: ty.Final = re.compile(r"[a-z][a-z0-9-]{0,31}")
# The source for lemons: a lemon's key is `lemonaid:<Lemon-ID>`.
LEMONS: ty.Final = "lemonaid"


class IdentityKey(ty.NamedTuple):
    """The source that knows somebody (`relay`), and its id for them."""

    source: str
    id: str

    def text(self) -> str:
        return f"{self.source}:{self.id}"


def identity_key(text: str) -> IdentityKey | None:
    """The key `text` spells, or None when it isn't one."""
    source, colon, id_ = text.partition(":")
    if not colon or not SOURCE_NAME.fullmatch(source) or not id_:
        return None
    return IdentityKey(source, id_)
