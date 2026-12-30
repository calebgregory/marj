"""What a store offers its callers. A store is a module of functions that take its own
state first, such as `kint.store.local` with its `LocalStore`, so another store can take its
place without changing its callers."""

import os
import typing as ty
from collections import abc

from ..message import Message, Reader, Reason

StoreState = ty.TypeVar("StoreState", contravariant=True)


class Untold(ty.NamedTuple):
    document_key: str
    kind: str
    key: str
    reasons: tuple[Reason, ...]


class Changes(ty.Protocol):
    """A watch on a store for changes another caller commits, in this process or another, so
    one that shows what is unread can ask again. A caller that wrote nothing new commits
    nothing, so asking again after a change makes none."""

    def changed(self) -> bool:
        """Whether anyone committed a change since the watch opened, or since it last said so."""
        ...

    def close(self) -> None: ...


class Store(ty.Protocol[StoreState]):
    """What marj and a host call. A store answers only for the current reader."""

    def get_document_key(self, state: StoreState, path: str | os.PathLike[str]) -> str: ...

    def list_unread(
        self, state: StoreState, document_key: str, messages: abc.Sequence[Message], reader: Reader
    ) -> list[str]: ...

    def mark_as_read(
        self, state: StoreState, document_key: str, keys: abc.Iterable[str], reader: Reader
    ) -> None: ...

    def list_untold(self, state: StoreState) -> list[Untold]: ...

    def mark_as_told(
        self, state: StoreState, document_key: str, keys: abc.Iterable[str]
    ) -> None: ...

    def watch_changes(self, state: StoreState) -> Changes: ...
