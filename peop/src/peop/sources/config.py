"""The name the person set in the caller's own config, if they set one. It has no key."""

from ..identity import Identity


def who_am_i(name: str | None, /) -> Identity | None:
    return Identity(name) if name else None
