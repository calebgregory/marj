"""`marj doc-plugin`'s `comment` operation, through the protocol lemonaid speaks."""

import io

from marj import doc_plugin
from marj.comments import edits, parse

_AT = "2026-12-17T20:00:00Z"


def _ask(path: str, text: str, *fields: str) -> list[bytes]:
    data = text.encode()
    request = "\n".join(["comment " + path, *fields, f"text {len(data)}", ""]).encode() + data
    out = io.BytesIO()
    doc_plugin.serve(io.BytesIO(request), out)
    return out.getvalue().split(b"\n", 2)[1:]


def _answered(path: str, text: str, *fields: str) -> str:
    status, rest = _ask(path, text, *fields)
    assert status == f"ok {len(rest)}".encode(), status
    return rest.decode()


def test_a_new_comment_anchors_the_range_and_records_who_wrote_it() -> None:
    text = "# Plan\n\nShip it on Friday.\n"

    said = _answered(
        "/notes/plan.md", text, "author Ada", "start 8", "end 15", f"at {_AT}",
        "body Which Friday?", "body This one?",
    )  # fmt: skip

    parsed = parse.parse(said, "markdown")
    [comment] = parsed.comments
    assert (comment.author, comment.at, comment.body) == ("Ada", _AT, "Which Friday?\nThis one?")
    assert not comment.by_lemon
    assert said[parsed.markers[0].carrier[1] :].startswith("Ship it")


def _thread_key(path: str, text: str) -> str:
    [line] = [t for t in _answered_threads(path, text).splitlines() if t.startswith("thread ")]
    return line.removeprefix("thread ")


def _answered_threads(path: str, text: str) -> str:
    data = text.encode()
    out = io.BytesIO()
    doc_plugin.serve(io.BytesIO(f"threads {path}\ntext {len(data)}\n".encode() + data), out)
    return out.getvalue().split(b"\n", 2)[2].decode()


def test_a_reply_answers_the_thread_its_key_names() -> None:
    first = _answered(
        "/notes/plan.md", "Ship it.\n", "author Ada", "start 0", "end 4", "body when?"
    )
    root = parse.parse(first, "markdown").comments[0].id

    said = _answered(
        "/notes/plan.md", first, "author Bo", f"re {_thread_key('/notes/plan.md', first)}",
        "body Friday.",
    )  # fmt: skip

    reply = parse.parse(said, "markdown").comments[-1]
    assert (reply.re, reply.author, reply.body) == (root, "Bo", "Friday.")


def test_a_reply_to_a_thread_that_has_changed_since_is_refused() -> None:
    first = _answered(
        "/notes/plan.md", "Ship it.\n", "author Ada", "start 0", "end 4", "body when?"
    )
    key = _thread_key("/notes/plan.md", first)
    root = parse.parse(first, "markdown").comments[0].id
    second = _answered("/notes/plan.md", first, "author Bo", f"re {key}", "body Friday.")

    for stale in (key, root):
        status, _ = _ask("/notes/plan.md", second, "author Cy", f"re {stale}", "body Which?")
        assert status.startswith(f"error no thread {stale} in this text".encode())


def test_a_comment_without_an_author_is_refused() -> None:
    status, _ = _ask("/notes/plan.md", "Ship it.\n", "start 0", "end 4", "body when?")

    assert status == b"error a comment needs an author and a body"


def test_a_range_outside_the_text_is_refused() -> None:
    status, _ = _ask("/notes/plan.md", "Ship it.\n", "author Ada", "start 0", "end 99", "body x")

    assert status.startswith(b"error range 0-99")


def test_a_file_marj_doesn_t_read_is_refused() -> None:
    status, _ = _ask("/notes/plan.txt", "Ship it.\n", "author Ada", "start 0", "end 4", "body x")

    assert status == b"error marj doesn't comment in this kind of file"


def _first(text: str = "Ship it.\n") -> str:
    return _answered("/notes/plan.md", text, "author Ada", "start 0", "end 4", "body when?")


def test_a_reply_to_a_resolved_thread_is_refused_with_what_to_do_instead() -> None:
    first = _first()
    root = parse.parse(first, "markdown").comments[0].id
    resolved = edits.apply(first, [edits.resolve(first, "markdown", root, author="Ada", at=_AT)])

    status, _ = _ask(
        "/notes/plan.md", resolved, "author Bo",
        f"re {_thread_key('/notes/plan.md', resolved)}", "body and?",
    )  # fmt: skip

    assert status == b"error this thread is resolved: start a new thread on the passage to go on"


def test_a_passage_below_the_threads_section_is_refused_with_how_to_comment_there() -> None:
    text = _first() + "\nA later paragraph.\n"
    start = text.index("later")

    status, _ = _ask(
        "/notes/plan.md", text, "author Bo", f"start {start}", f"end {start + 5}", "body why?"
    )

    assert status.startswith(b"error this passage is below the file's marj threads section")
