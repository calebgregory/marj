"""model.Thread trees built from a parsed `model.Document`."""

import datetime as dt
from collections import abc

from . import model


def threads(doc: model.Document) -> list[model.Thread]:
    """Roots in the order their anchors appear, orphans last; replies in `at` order.

    A comment whose id an earlier record already used is left out. A comment in a cycle
    of replies has no path from a root, so no tree reaches it. `parse` reports both.
    """
    first_by_id: dict[str, model.Comment] = {}
    for comment in doc.comments:
        first_by_id.setdefault(comment.id, comment)
    usable = [c for c in doc.comments if first_by_id[c.id] is c]

    replies_by_parent: dict[str, list[model.Comment]] = {}
    for comment in sorted(usable, key=_written_order):
        if comment.re is not None:
            replies_by_parent.setdefault(comment.re, []).append(comment)
    resolved_ids = {r.resolves for r in doc.resolutions}

    def tree(root: model.Comment) -> model.Node:
        """Built bottom-up from a depth-first order, so a long chain of replies can't
        exceed the recursion limit."""
        order: list[tuple[model.Comment, bool]] = []
        stack = [(root, False)]
        while stack:
            comment, parent_resolved = stack.pop()
            resolved = parent_resolved or comment.id in resolved_ids
            order.append((comment, resolved))
            stack += [(r, resolved) for r in reversed(replies_by_parent.get(comment.id, []))]

        nodes: dict[str, model.Node] = {}
        for comment, resolved in reversed(order):
            replies = tuple(nodes[r.id] for r in replies_by_parent.get(comment.id, []))
            nodes[comment.id] = model.Node(comment=comment, replies=replies, resolved=resolved)
        return nodes[root.id]

    anchors_by_id = {a.id: a for a in doc.anchors}
    roots = [c for c in usable if c.re is None]
    anchored = sorted(
        (c for c in roots if c.id in anchors_by_id), key=lambda c: anchors_by_id[c.id].start
    )
    orphans = sorted((c for c in roots if c.id not in anchors_by_id), key=_written_order)

    return [model.Thread(anchors_by_id.get(c.id), tree(c)) for c in [*anchored, *orphans]]


def branch_ends(root: model.Node) -> dict[str, list[str]]:
    """For each comment of a thread, by id, where a reply to the conversation there could go
    without starting a branch: the comments at or below it that have no reply, newest first.
    A resolved exchange below an open comment is over and doesn't count, so an open comment
    whose replies are all resolved is its own end."""
    in_tree_order: list[model.Node] = []
    stack = [root]
    while stack:
        node = stack.pop()
        in_tree_order.append(node)
        stack += node.replies

    ends: dict[str, list[model.Comment]] = {}
    for node in reversed(in_tree_order):  # replies before the comment they answer
        continuing = [r for r in node.replies if node.resolved or not r.resolved]
        below = [end for reply in continuing for end in ends[reply.comment.id]]
        ends[node.comment.id] = sorted(below, key=_written_order, reverse=True) or [node.comment]
    return {
        comment_id: [end.id for end in newest_first] for comment_id, newest_first in ends.items()
    }


def unanswered(doc: model.Document, mine: abc.Set[str]) -> list[model.Comment]:
    """Comments that wait on the reader signed `mine`: unanswered, outside resolved
    branches, by someone else, and meant for this reader. A person's comment is meant for
    every reader, and so is one that starts a thread; a lemon's reply is meant only for
    the author of the comment it answers, so two lemons answering one person don't wake
    each other.

    A comment with replies is answered even when every reply was resolved, because
    resolving a reply closes that exchange, not the question it answered.
    """
    leaves: list[tuple[model.Comment, model.Comment | None]] = []
    for thread in threads(doc):
        stack: list[tuple[model.Node, model.Comment | None]] = [(thread.root, None)]
        while stack:
            node, parent = stack.pop()
            if node.resolved:
                continue
            if not node.replies:
                leaves.append((node.comment, parent))
            stack += [(reply, node.comment) for reply in reversed(node.replies)]
    return [
        leaf
        for leaf, parent in leaves
        if leaf.author not in mine
        and (not leaf.by_lemon or parent is None or parent.author in mine)
    ]


def signed_by(comment: model.Comment, mine: abc.Set[str | model.IdentityKey]) -> bool:
    """Whether *comment* is the reader's, from *mine* (`identity.mine`: names, and identity
    keys). When the comment names an identity (`who`) from a source the reader has one from,
    the keys decide, so two people with one display name stay apart and a renamed person is
    still themselves. Otherwise, as for comments written before identities, the name decides."""
    if comment.who is not None:
        reader_has_source = any(
            isinstance(key, model.IdentityKey) and key.source == comment.who.source for key in mine
        )
        if reader_has_source:
            return comment.who in mine
    return comment.author in mine


def worth_telling(
    doc: model.Document, new_ids: abc.Set[str], mine: abc.Set[str | model.IdentityKey]
) -> list[model.Comment]:
    """Of the comments *new_ids* names, those the reader signed *mine* should hear of although
    no lemon of theirs wrote them: a person's comment, outside resolved branches, in a
    thread the reader started or wrote in (GitHub's "participating"). A lemon's reply is
    left out: the reader's own lemons show theirs under the lemon already."""
    told: list[model.Comment] = []
    for thread in threads(doc):
        nodes: list[model.Node] = []
        stack = [thread.root]
        while stack:
            node = stack.pop()
            nodes.append(node)
            stack += node.replies
        participating = any(signed_by(node.comment, mine) for node in nodes)
        if not participating:
            continue
        told += [
            node.comment
            for node in nodes
            if node.comment.id in new_ids
            and not node.resolved
            and not node.comment.by_lemon
            and not signed_by(node.comment, mine)
        ]
    return sorted(told, key=_written_order)


def _written_order(comment: model.Comment) -> tuple[dt.datetime, int]:
    return model.instant(comment.at) or dt.datetime.min.replace(tzinfo=dt.UTC), comment.offset
