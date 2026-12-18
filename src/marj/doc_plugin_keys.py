"""The key `marj doc-plugin` gives each thread: its first comment's id and a digest of the
whole thread, so any change to the thread changes the key."""

import hashlib
import json

from .comments import model, parse, threads


def nodes(root: model.Node) -> list[model.Node]:
    """The thread's nodes in tree order, walked with a stack: a chain of replies can be
    deeper than Python's recursion limit."""
    found, stack = [], [root]
    while stack:
        node = stack.pop()
        found.append(node)
        stack.extend(reversed(node.replies))
    return found


def _digest(nodes: list[model.Node]) -> str:
    said = [
        [n.comment.id, n.comment.re, n.comment.author, n.comment.at, n.comment.body,
         list(n.comment.span or ()), n.comment.by_lemon, n.resolved]
        for n in nodes
    ]  # fmt: skip
    return hashlib.sha1(json.dumps(said).encode()).hexdigest()[:12]


def key(thread: model.Thread) -> str:
    return f"{thread.root.comment.id}:{_digest(nodes(thread.root))}"


def root_id(text: str, kind: model.FileKind, asked: str) -> str:
    """The first comment of the thread *asked* names in *text*; refused when no thread in
    *text* has that key, as when the thread has changed since the key was given."""
    for thread in threads.threads(parse.parse(text, kind)):
        if key(thread) == asked:
            if thread.root.resolved:
                raise ValueError(
                    "this thread is resolved: start a new thread on the passage to go on"
                )

            return thread.root.comment.id

    raise ValueError(f"no thread {asked} in this text: it may have changed since it was read")
