"""Whether a message concerns the reader, and why. One reason is enough to tell them."""

from collections import abc

from .message import Author, Message, Reader, Reason, source

IsMyLemon = abc.Callable[[Author], bool]


def is_readers(author: Author, reader: Reader) -> bool:
    """Whether *author* is the reader. When the author names an identity from a source the
    reader has a key from, the keys decide, so two people with one display name stay apart
    and a renamed person is still themselves. Otherwise, as for messages written before
    identities, the name decides. marj decides whose comment it is by the same rule."""
    identity = author.get("identity")
    if identity is not None:
        reader_has_source = any(source(mine) == source(identity) for mine in reader.identities)
        if reader_has_source:
            return identity in reader.identities
    return author["name"] in reader.names


def no_lemon_is_mine(author: Author) -> bool:
    return False


def threads_taken_part_in(in_document: abc.Iterable[Message], reader: Reader) -> set[str]:
    """The threads the reader wrote a comment in (GitHub's "participating")."""
    return {
        message["thread"]
        for message in in_document
        if message["kind"] == "comment" and is_readers(message["author"], reader)
    }


def is_mentioned(message: Message, reader: Reader) -> bool:
    """Whether *message* mentions the reader. Only a key says so, never a name, which two
    people can share."""
    return not reader.identities.isdisjoint(message.get("mentions", ()))


def reasons(
    message: Message,
    reader: Reader,
    *,
    threads_reader_takes_part_in: abc.Set[str],
    is_my_lemon: IsMyLemon = no_lemon_is_mine,
) -> list[Reason]:
    """Why *message* concerns *reader*; none when it doesn't. The reader's own message never
    does. In a thread the reader takes part in, any other message does, whoever wrote it, a
    lemon included, and resolved or not: a reply after a resolution reopens the talk. The
    reader's own lemon's message does in any thread, and so does one that mentions them."""
    if is_readers(message["author"], reader):
        return []
    takes_part = message["thread"] in threads_reader_takes_part_in
    by_my_lemon = message["by_lemon"] and is_my_lemon(message["author"])
    return [
        *(["takes_part"] if takes_part else []),
        *(["my_lemon"] if by_my_lemon else []),
        *(["mentioned"] if is_mentioned(message, reader) else []),
    ]
