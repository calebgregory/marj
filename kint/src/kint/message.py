"""The shape of what kint is given: messages, the reader they may concern, and why one does.

A message is the general form of a comment, and serializes as JSON:

    {key, kind, thread, author: {identity?, name, email?}, by_lemon, at, body, resolved,
     mentions?}

`key` is opaque to kint, and names one message in its document, whatever its kind. `at` is
ISO 8601 in UTC.
"""

import datetime as dt
import logging
import typing as ty

_LOG: ty.Final = logging.getLogger(__name__)

MessageKind = ty.Literal["comment", "resolution"]
Reason = ty.Literal["takes_part", "my_lemon", "mentioned"]


class Author(ty.TypedDict, total=False):
    identity: str  # `<source>:<id>`, such as `relay:u123` or `lemonaid:<Lemon-ID>`
    name: ty.Required[str]
    email: str  # an address to deliver to; it never decides whose message it is


class Message(ty.TypedDict):
    key: str
    kind: MessageKind
    thread: str  # the id of the thread's first comment
    author: Author
    by_lemon: bool
    at: str
    body: str
    resolved: bool
    mentions: ty.NotRequired[list[str]]  # the identity key of each person the message names


class Reader(ty.NamedTuple):
    """The person kint answers for: their identity keys, and their names, which decide only
    for messages that name no identity the reader has a key from."""

    identities: frozenset[str]
    names: frozenset[str]


def source(identity: str) -> str:
    """The provider an identity key comes from: `relay` in `relay:u123`."""
    return identity.partition(":")[0]


def written_at(message: Message) -> dt.datetime | None:
    """When *message* was written, or None when its time isn't ISO 8601 in UTC."""
    try:
        instant = dt.datetime.fromisoformat(message["at"])
    except ValueError:
        instant = None
    if instant is None or instant.tzinfo is None or instant.utcoffset() != dt.timedelta(0):
        _LOG.warning(
            "message %s has a time kint can't read (%r), so it never notifies",
            message["key"],
            message["at"],
        )
        return None
    return instant
