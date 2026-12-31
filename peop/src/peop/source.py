"""What a source of identities offers. A source is a module of functions that take its own state
first, such as `peop.sources.given` with its `Given`, and several can be in use together."""

import dataclasses
import typing as ty
from collections import abc

from .identity import Identity

_State = ty.TypeVar("_State")
_StateIn = ty.TypeVar("_StateIn", contravariant=True)


class SourceFunctions(ty.Protocol[_StateIn]):
    def who_am_i(self, state: _StateIn, /) -> Identity | None:
        """The current user's identity, or None when this source doesn't know them."""
        ...


@dataclasses.dataclass(frozen=True)
class Source(ty.Generic[_State]):
    """A source ready to ask: its functions, and the state they take."""

    functions: SourceFunctions[_State]
    state: _State

    def who_am_i(self) -> Identity | None:
        return self.functions.who_am_i(self.state)


def who_am_i(sources: abc.Iterable[Source[ty.Any]]) -> Identity | None:
    """The current user's identity, from the first of *sources*, in the order given, that
    knows them. The sources after it aren't asked."""
    return next((found for each in sources if (found := each.who_am_i()) is not None), None)
