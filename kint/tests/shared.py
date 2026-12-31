import datetime as dt
import typing as ty

import kint

TURNED_ON: ty.Final = dt.datetime(2026, 12, 22, tzinfo=dt.UTC)
AFTER_TURNED_ON: ty.Final = "2026-12-23T01:00:00Z"
BEFORE_TURNED_ON: ty.Final = "2026-12-21T01:00:00Z"

CALEB: ty.Final = kint.Reader(identities=frozenset({"relay:caleb"}), names=frozenset({"Caleb"}))


def message(
    *,
    comment_id: str = "p01",
    thread: str = "c01",
    name: str = "Peter",
    identity: str | None = "relay:peter",
    by_lemon: bool = False,
    at: str = AFTER_TURNED_ON,
    kind: kint.MessageKind = "comment",
    resolved: bool = False,
    mentions: list[str] | None = None,
) -> kint.Message:
    author = kint.Author(name=name)
    if identity is not None:
        author["identity"] = identity
    resolver = identity if identity is not None else name
    key = f"{comment_id}@{at}" if kind == "comment" else f"resolution:{comment_id}@{at}:{resolver}"
    found = kint.Message(
        key=key,
        kind=kind,
        thread=thread,
        author=author,
        by_lemon=by_lemon,
        at=at,
        body="a reply",
        resolved=resolved,
    )
    if mentions is not None:
        found["mentions"] = mentions
    return found


def calebs_comment(*, thread: str = "c01") -> kint.Message:
    """Caleb's comment that starts *thread*, written before kint was turned on."""
    return message(
        comment_id=thread, thread=thread, name="Caleb", identity="relay:caleb", at=BEFORE_TURNED_ON
    )
