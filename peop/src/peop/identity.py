import dataclasses

from .key import IdentityKey


@dataclasses.dataclass(frozen=True)
class Identity:
    """Who somebody is, a person or a lemon, as one source knows them. `key` is None when the
    source has no id for them, so nothing but their name says who they are. `email` is how to
    reach them, and never decides who they are. `handle` is what somebody types to name them
    (`caleb.gregory`, see `peop.handle`)."""

    name: str
    key: IdentityKey | None = None
    email: str | None = None
    handle: str | None = None
