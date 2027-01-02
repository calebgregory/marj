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
        [n.comment.id, n.comment.re, n.comment.author, n.comment.who and n.comment.who.text(),
         n.comment.at, n.comment.body, list(n.comment.span or ()), n.comment.by_lemon,
         sorted((handle, who.text()) for handle, who in n.comment.mentions.items()), n.resolved]
        for n in nodes
    ]  # fmt: skip
    return hashlib.sha1(json.dumps(said).encode()).hexdigest()[:12]


def key(thread: model.Thread) -> str:
    return f"{thread.root.comment.id}:{_digest(nodes(thread.root))}"


def read_whole(doc: model.Document, thread: model.Thread) -> bool:
    """Whether *thread* holds every comment *doc* may have in it. A record we can't read, or one
    whose id another has, could belong to any thread; one a later marj wrote belongs to the
    threads whose comments it names."""
    ids = {n.comment.id for n in nodes(thread.root)}
    named_by_a_later_marj = any(record.words & ids for record in doc.skipped)
    return threads.readable_whole(doc) and not named_by_a_later_marj


def _open_thread(doc: model.Document, asked: str) -> model.Thread:
    """The thread of *doc* whose key is *asked*; refused when no thread has that key, as when the
    thread has changed since the key was given, and when it is resolved."""
    for thread in threads.threads(doc):
        if key(thread) == asked:
            if thread.root.resolved:
                raise ValueError(
                    "this thread is resolved: start a new thread on the passage to go on"
                )

            return thread

    raise ValueError(f"no thread {asked} in this text: it may have changed since it was read")


def root_id(text: str, kind: model.FileKind, asked: str) -> str:
    """The first comment of the open thread *asked* names in *text* (see `_open_thread`)."""
    return _open_thread(parse.parse(text, kind), asked).root.comment.id


def root_id_to_resolve(text: str, kind: model.FileKind, asked: str) -> str:
    """`root_id`, refused too when the thread may hold a comment its key doesn't cover, which the
    person resolving it hasn't seen."""
    doc = parse.parse(text, kind)
    thread = _open_thread(doc, asked)
    if not read_whole(doc, thread):
        raise ValueError(
            "marj can't read every comment in this file, so this thread may hold one you"
            " haven't seen: open the file and fix its threads section, then resolve it"
        )

    return thread.root.comment.id
