import pathlib
import typing as ty

import kint
from kint import delivery

PATH: ty.Final = pathlib.Path("/notes/plan.md")


def entry(
    key: str,
    *,
    name: str = "Peter",
    identity: str | None = None,
    at: str = "2026-12-01T00:01:00Z",
    said: str | None = None,
    kind: kint.MessageKind = "comment",
) -> delivery.Entry:
    """What kint gives a command for one unread message; it says `<name>: yes` by default."""
    author = kint.Author(name=name)
    if identity is not None:
        author["identity"] = identity
    message = kint.Message(
        key=key,
        kind=kind,
        thread="k7q",
        author=author,
        by_lemon=identity is not None,
        at=at,
        body="yes",
        resolved=kind == "resolution",
    )
    return delivery.Entry(message=message, said=said or f"{name}: yes", link=f"{PATH}:3#marj:x")
