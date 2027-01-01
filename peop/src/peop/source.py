"""What a source of identities offers. A source is a module of functions that take its own state
first, such as `peop.sources.given` with its `Given`, and several can be in use together."""

import dataclasses
import typing as ty
from collections import abc, defaultdict

from . import handle as handles
from .identity import Identity

_State = ty.TypeVar("_State")
_StateIn = ty.TypeVar("_StateIn", contravariant=True)


class SourceFunctions(ty.Protocol[_StateIn]):
    def who_am_i(self, state: _StateIn, /) -> Identity | None:
        """The current user's identity, or None when this source doesn't know them."""
        ...

    def list_identities(self, state: _StateIn, /) -> list[Identity]:
        """Everyone this source knows, the current user included."""
        ...


@dataclasses.dataclass(frozen=True)
class Source(ty.Generic[_State]):
    """A source ready to ask: its functions, and the state they take."""

    functions: SourceFunctions[_State]
    state: _State

    def who_am_i(self) -> Identity | None:
        return self.functions.who_am_i(self.state)

    def list_identities(self) -> list[Identity]:
        return self.functions.list_identities(self.state)


def who_am_i(sources: abc.Iterable[Source[ty.Any]]) -> Identity | None:
    """The current user's identity, from the first of *sources*, in the order given, that
    knows them. The sources after it aren't asked."""
    return next((found for each in sources if (found := each.who_am_i()) is not None), None)


def list_identities(sources: abc.Iterable[Source[ty.Any]]) -> list[Identity]:
    """Everyone *sources* know, in their order; somebody two of them give by one key, once, as
    the first gives them."""
    found: list[Identity] = []
    keys = set()
    for identity in (identity for source in sources for identity in source.list_identities()):
        if identity.key is None or identity.key not in keys:
            found.append(identity)
            keys.add(identity.key)
    return found


def by_handle(sources: abc.Iterable[Source[ty.Any]]) -> dict[str, list[Identity]]:
    """Whoever each handle in *sources* names, by the handle as `peop.handle.folded` spells it:
    for a caller that looks up several, since each source is asked once. Only somebody with a
    key can be named, since a key is what says who they are."""
    found: dict[str, list[Identity]] = defaultdict(list)
    for identity in list_identities(sources):
        if identity.key is not None and identity.handle is not None:
            found[handles.folded(identity.handle)].append(identity)
    return dict(found)


def find(handle: str, sources: abc.Iterable[Source[ty.Any]]) -> list[Identity]:
    """Whoever *handle* names in *sources*: one identity, nobody, or several, when it is
    ambiguous."""
    return by_handle(sources).get(handles.folded(handle), [])
