"""Where following a link to a comment (`comments.links`) lands. Following reads nothing, so
it stops one step before the comment, with the panel open at its thread: on the comment it
replies to, in the panel, or for a thread's first comment, in the file at the thread's
anchor. A link to a resolution names the comment it resolves, so it lands where that one
does."""

import typing as ty

from ..comments import model, threads

# What the server sends an editor with a landing: open the panel at `thread` in the document
# at `uri`, its cursor on `comment` when there is one, taking the cursor there with `focus`,
# as "go to definition" does, and leaving it where it is without, as `marj editor open`
# without `--focus` does. One that comes with a "go to definition" answer carries `at`, the
# position answered: the editor can read it while it still waits for the answer, so it
# reveals once it has jumped.
REVEAL: ty.Final = "marj/reveal"


class Landing(ty.NamedTuple):
    anchor_offset: int | None  # where the thread's anchor starts; None for an orphan
    thread_id: str  # the thread to open the panel at, by its first comment's id
    parent_id: str | None  # the comment to put the panel's cursor on; None to stay in the file


def landing(doc: model.Document, comment_id: str) -> Landing | None:
    """Where a link to *comment_id* in *doc* lands, or None when no thread holds it."""
    comment = doc.comment(comment_id)
    if comment is None:
        return None
    holding = next(
        (t for t in threads.threads(doc) if comment_id in _ids(t.root)),
        None,
    )
    if holding is None:
        return None
    return Landing(
        anchor_offset=holding.anchor.start if holding.anchor is not None else None,
        thread_id=holding.root.comment.id,
        parent_id=comment.re,
    )


def _ids(root: model.Node) -> set[str]:
    found, waiting = set[str](), [root]
    while waiting:
        node = waiting.pop()
        found.add(node.comment.id)
        waiting += node.replies
    return found
