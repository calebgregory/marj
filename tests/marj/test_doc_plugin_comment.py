"""`marj doc-plugin`'s `comment` operation, through the protocol lemonaid speaks."""

import contextlib
import io
import json
import os
import threading

import peop
import pytest

from marj import config, doc_plugin, file, identity
from marj.comments import edits, model, notifications, parse
from marj.lsp import registry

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


def _configure(tmp_path, monkeypatch, settings: str) -> None:
    path = tmp_path / "marj.toml"
    path.write_text(settings)
    monkeypatch.setenv("MARJ_CONFIG", str(path))


def test_a_thread_is_resolved_by_its_key(tmp_path, monkeypatch) -> None:
    _configure(tmp_path, monkeypatch, 'author = "Bo"\n')
    first = _first()
    key = _thread_key("/notes/plan.md", first)
    assert "resolvable" in _answered_threads("/notes/plan.md", first).splitlines()

    after = _answered("/notes/plan.md", first, "author Bo", f"resolves {key}", f"at {_AT}")

    [resolution] = parse.parse(after, "markdown").resolutions
    assert (resolution.author, resolution.at) == ("Bo", _AT)
    said = _answered_threads("/notes/plan.md", after).splitlines()
    assert "resolved" in said and "resolvable" not in said


def test_a_thread_with_a_reply_since_it_was_read_is_not_resolved() -> None:
    first = _first()
    key = _thread_key("/notes/plan.md", first)
    replied = _answered("/notes/plan.md", first, "author Bo", f"re {key}", "body and?")

    status, _ = _ask("/notes/plan.md", replied, "author Ada", f"resolves {key}")

    assert status.startswith(b"error no thread")


def _added(text: str, comment_id: str, author: str) -> list[model.Edit]:
    return edits.add_comment(
        text, "markdown", 0, 4, author=author, body="when?", at=_AT, comment_id=comment_id
    ).edits


def _replied(text: str, comment_id: str, author: str) -> list[model.Edit]:
    return edits.reply(
        text, "markdown", "k7q", author=author, body="Friday", at=_AT, comment_id=comment_id
    ).edits


def test_write_comment_resolves_a_thread_in_the_file(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note, text = tmp_path / "plan.md", _first()
    note.write_text(text)

    answer = _write(str(note), text, "author Bo", f"resolves {_thread_key(str(note), text)}")

    assert answer == [b"ok 7", b"written"]
    assert len(parse.parse(note.read_text(), "markdown").resolutions) == 1


@pytest.mark.parametrize("prefer", ["config", "relay"])
def test_resolving_a_thread_in_the_file_reads_its_replies(tmp_path, monkeypatch, prefer) -> None:
    _configure(tmp_path, monkeypatch, f'author = "Ada"\n[identity]\nprefer = ["{prefer}"]\n')
    identity.remember(peop.Identity("Ada L", peop.IdentityKey("relay", "u1")))
    note = tmp_path / "plan.md"
    text = edits.apply("Ship it.\n", _added("Ship it.\n", "k7q", "Ada"))
    text = edits.apply(text, _replied(text, "p1a", "Bo"))
    note.write_text(text)

    answer = _write(
        str(note), text, "author Ada at home", f"resolves {_thread_key(str(note), text)}"
    )

    assert answer == [b"ok 7", b"written"]
    doc = parse.parse(note.read_text(), "markdown")
    seen = notifications.unread(note, doc, identity.mine(config.load()))
    assert seen is not None and seen.comment_ids == []


_ON_A_PASSAGE = ("start 0", "end 4", "body why?")


@pytest.mark.parametrize("asks", ["a new thread", "a reply", "to resolve"])
def test_a_request_is_signed_as_an_editor_signs_in_that_file(tmp_path, monkeypatch, asks) -> None:
    (tmp_path / "vault").mkdir()
    _configure(
        tmp_path,
        monkeypatch,
        'author = "ada"\n[identity]\nprefer = ["config"]\n'
        f'[[identity.roots]]\npath = "{tmp_path / "vault"}"\nprefer = ["relay", "config"]\n',
    )
    relay = peop.Identity("Ada L", peop.IdentityKey("relay", "u1"), "ada@example.com")
    identity.remember(relay)
    text = "Ship it.\n" if asks == "a new thread" else _first()
    in_vault, elsewhere = tmp_path / "vault" / "plan.md", tmp_path / "plan.md"

    for note, name, key in ((in_vault, "Ada L", relay.key), (elsewhere, "ada", None)):
        note.write_text(text)
        key_now = "" if asks == "a new thread" else _thread_key(str(note), text)
        fields = {
            "a new thread": _ON_A_PASSAGE,
            "a reply": (f"re {key_now}", "body Friday."),
            "to resolve": (f"resolves {key_now}",),
        }[asks]

        planned = parse.parse(_answered(str(note), text, "author Web Ada", *fields), "markdown")
        answer = _write(str(note), text, "author Web Ada", *fields)

        assert answer == [b"ok 7", b"written"]
        for doc in (planned, parse.parse(note.read_text(), "markdown")):
            signed = doc.resolutions[-1] if asks == "to resolve" else doc.comments[-1]
            assert (signed.author, signed.who, signed.by_lemon) == (name, key, False)
            assert [i.email for i in doc.identities] == (["ada@example.com"] if key else [])


def test_a_reply_in_a_thread_started_with_the_name_lemonaid_gave_is_unread(tmp_path) -> None:
    note = tmp_path / "plan.md"
    note.write_text("Ship it.\n")

    _write(str(note), "Ship it.\n", "author Web Ada", *_ON_A_PASSAGE)

    text = note.read_text()
    [root] = parse.parse(text, "markdown").comments
    reply = edits.reply(text, "markdown", root.id, author="Bo", body="why not?", comment_id="p1a")
    doc = parse.parse(edits.apply(text, reply.edits), "markdown")
    seen = notifications.unread(note, doc, identity.mine(config.load()))
    assert root.author == "Web Ada"
    assert seen is not None and seen.comment_ids == ["p1a"]


def test_a_name_that_signs_nothing_isn_t_the_reader_s(tmp_path, monkeypatch) -> None:
    identity.remember_web_name("Web Ada")
    note = tmp_path / "plan.md"
    note.write_text("Saved since.\n")

    empty = _write(str(note), "Saved since.\n", "author Sam", "start 0", "end 4", "body ")
    asked_empty, _ = _ask(str(note), "Saved since.\n", "author Sam", "start 0", "end 4", "body ")
    stale = _write(str(note), "Ship it.\n", "author Sam", *_ON_A_PASSAGE)
    after_refusals = identity.web_name()
    _configure(tmp_path, monkeypatch, 'author = "Ada"\n')
    signed_by_config = _write(str(note), "Saved since.\n", "author Sam", *_ON_A_PASSAGE)

    assert all(a.startswith(b"error") for a in (empty[0], asked_empty, stale[0]))
    assert after_refusals == "Web Ada"
    assert signed_by_config == [b"ok 7", b"written"]
    assert identity.web_name() == "Web Ada"


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ({"open": True, "result": "x"}, "Sam"),
        ({"error": "your buffer changed"}, None),
        (registry.Unreachable("stuck"), "Sam"),  # the comment may be in the buffer
    ],
)
def test_an_editor_s_write_has_the_name_from_the_start_and_a_refused_one_gives_it_up(
    tmp_path, monkeypatch, answer, kept
) -> None:
    note = tmp_path / "plan.md"
    note.write_text("Ship it.\n")
    _editor_answers(monkeypatch, "Ship it.\n", answer)
    editor, while_writing = registry.request, []

    def request(server, message):
        if message["op"] == "comment":
            while_writing.append(identity.web_name())
        return editor(server, message)

    monkeypatch.setattr(registry, "request", request)

    _write(str(note), "Ship it.\n", "author Sam", *_ON_A_PASSAGE)

    assert while_writing == ["Sam"]
    assert identity.web_name() == kept


def test_the_config_s_name_signing_leaves_the_kept_name_though_lemonaid_gives_the_same(
    tmp_path, monkeypatch
) -> None:
    identity.remember_web_name("Web Ada")
    _configure(tmp_path, monkeypatch, 'author = "Ada"\n')

    _answered("/notes/plan.md", "Ship it.\n", "author Ada", *_ON_A_PASSAGE)

    assert identity.web_name() == "Web Ada"


def test_a_refused_write_doesn_t_undo_the_name_another_file_s_write_kept(
    tmp_path, monkeypatch
) -> None:
    identity.remember_web_name("Old")
    refused, taken = tmp_path / "a.md", tmp_path / "b.md"
    for note in (refused, taken):
        note.write_text("Ship it.\n")
    started, answers = [], []
    other = threading.Thread(
        target=lambda: answers.append(
            _write(str(taken), "Ship it.\n", "author Ada", *_ON_A_PASSAGE)
        )
    )

    def live():
        if not started:  # the first write is looking for editors: the second starts, and has time
            started.append(True)
            other.start()
            other.join(0.5)
            refused.write_text("Saved since.\n")
        return []

    monkeypatch.setattr(registry, "live", live)

    answer = _write(str(refused), "Ship it.\n", "author Ada", *_ON_A_PASSAGE)
    other.join(10)

    assert answer[0].startswith(b"error the file changed")
    assert answers == [[b"ok 7", b"written"]]
    assert identity.web_name() == "Ada"


def test_a_name_marj_can_t_keep_doesn_t_stop_the_comment(monkeypatch, capsys) -> None:
    def full(_: str | None) -> None:
        raise OSError("no space left")

    monkeypatch.setattr(identity, "remember_web_name", full)

    said = _answered("/notes/plan.md", "Ship it.\n", "author Ada", *_ON_A_PASSAGE)

    assert [c.author for c in parse.parse(said, "markdown").comments] == ["Ada"]
    assert "no space left" in capsys.readouterr().err


_ROOT = {"id": "k7q", "author": "Ada", "at": _AT, "body": "when?"}
_REPLY = {"id": "p1a", "re": "k7q", "author": "Sam", "at": _AT, "body": "yes"}


def _note(*records: dict[str, object]) -> str:
    lines = "\n".join(json.dumps(record) for record in records)
    return f"<!--[marj:k7q]-->Ship it<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n{lines}\n-->\n"


@pytest.mark.parametrize(
    "unseen",
    [
        pytest.param({**_REPLY, "body": "WAIT"}, id="an id used twice"),
        pytest.param({"id": "q2b", "re": "k7q", "at": _AT, "body": "WAIT"}, id="no author"),
        pytest.param({**_REPLY, "id": "q2b", "v": 99, "kind": "comment"}, id="a later marj's"),
    ],
)
def test_a_thread_that_may_hold_a_comment_marj_can_t_read_is_not_resolved(
    tmp_path, monkeypatch, unseen
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    key = _thread_key(str(note), _note(_ROOT, _REPLY))
    text = _note(_ROOT, _REPLY, unseen)
    note.write_text(text)

    said = _answered_threads(str(note), text).splitlines()
    status, _ = _ask(str(note), text, "author Ada", f"resolves {key}")
    answer = _write(str(note), text, "author Ada", f"resolves {key}")

    assert f"thread {key}" in said  # the key can't tell: marj sees the thread as it was
    assert "resolvable" not in said and "resolved" not in said
    assert status.startswith(b"error marj can't read every comment in this file")
    assert answer[0] == status
    assert note.read_text() == text


def test_a_later_marj_s_record_about_another_thread_leaves_a_thread_resolvable() -> None:
    elsewhere = {"v": 99, "kind": "comment", "id": "q2b", "re": "zzz", "body": "hm"}
    text = _note(_ROOT, _REPLY, elsewhere)
    key = _thread_key("/notes/plan.md", text)

    after = _answered("/notes/plan.md", text, "author Ada", f"resolves {key}")

    assert len(parse.parse(after, "markdown").resolutions) == 1


@pytest.mark.parametrize(
    ("was", "now"),
    [
        ({"who": "relay:u123"}, {"who": "relay:u456"}),
        ({"who": "relay:u123"}, {}),
        ({"mentions": {"bo": "relay:u1"}}, {"mentions": {"bo": "relay:u2"}}),
    ],
)
def test_a_thread_whose_signer_or_mentions_changed_since_it_was_read_is_not_resolved(
    was, now
) -> None:
    key = _thread_key("/notes/plan.md", _note(_ROOT, _REPLY | was))
    text = _note(_ROOT, _REPLY | now)
    assert parse.parse(text, "markdown").errors == ()

    status, _ = _ask("/notes/plan.md", text, "author Ada", f"resolves {key}")

    assert status.startswith(b"error no thread")


def test_the_order_mentions_are_written_in_doesn_t_change_a_thread_s_key() -> None:
    bo_first = _REPLY | {"mentions": {"bo": "relay:u1", "cy": "relay:u2"}}
    cy_first = _REPLY | {"mentions": {"cy": "relay:u2", "bo": "relay:u1"}}

    keys = {_thread_key("/notes/plan.md", _note(_ROOT, r)) for r in (bo_first, cy_first)}

    assert len(keys) == 1


@pytest.mark.parametrize("extra", ["body and?", "re {key}", "start 0", "end 4", "resolves {key}"])
def test_a_request_that_resolves_and_does_anything_else_is_refused(
    extra: str, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note, text = tmp_path / "plan.md", _first()
    note.write_text(text)
    key = _thread_key(str(note), text)
    fields = ("author Bo", f"resolves {key}", extra.format(key=key))

    status, _ = _ask(str(note), text, *fields)
    answer = _write(str(note), text, *fields)

    refused = b"error a request resolves one thread or adds a comment, not both"
    assert (status, answer[0]) == (refused, refused)
    assert note.read_text() == text


def test_a_passage_below_the_threads_section_is_refused_with_how_to_comment_there() -> None:
    text = _first() + "\nA later paragraph.\n"
    start = text.index("later")

    status, _ = _ask(
        "/notes/plan.md", text, "author Bo", f"start {start}", f"end {start + 5}", "body why?"
    )

    assert status.startswith(b"error this passage is below the file's marj threads section")


def _write(path: str, text: str, *fields: str) -> list[bytes]:
    data = text.encode()
    request = "\n".join(["write-comment " + path, *fields, f"text {len(data)}", ""]).encode() + data
    out = io.BytesIO()
    doc_plugin.serve(io.BytesIO(request), out)
    return out.getvalue().split(b"\n", 2)[1:]


def test_write_comment_writes_the_comment_into_the_file(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)

    answer = _write(str(note), text, "author Ada", "start 8", "end 15", f"at {_AT}", "body Which?")

    assert answer == [b"ok 7", b"written"]
    written = note.read_text()
    [comment] = parse.parse(written, "markdown").comments
    assert (comment.author, comment.at, comment.body) == ("Ada", _AT, "Which?")
    assert parse.parse(written, "markdown").markers[0].carrier[1] == written.index("Ship it")


def test_write_comment_leaves_a_file_that_changed_since_it_was_read(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    note.write_text("# Plan\n\nShip it on Friday.\nSaved since.\n")

    answer = _write(
        str(note),
        "# Plan\n\nShip it on Friday.\n",
        "author Ada",
        "start 8",
        "end 15",
        "body Which?",
    )

    assert answer[0].startswith(b"error the file changed since you read it")
    assert note.read_text() == "# Plan\n\nShip it on Friday.\nSaved since.\n"


def test_write_comment_refuses_while_an_editor_holds_other_text(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    monkeypatch.setattr(registry, "live", lambda: ["editor"])
    monkeypatch.setattr(registry, "by_preference", lambda records, _: records)
    monkeypatch.setattr(
        registry, "request", lambda *_: {"open": True, "state": "unsaved", "text": "typed"}
    )

    answer = _write(str(note), text, "author Ada", "start 8", "end 15", "body Which?")

    assert answer[0].startswith(b"error an editor holds this file with text other than")
    assert note.read_text() == text


def test_write_comment_refuses_when_an_editor_s_server_doesn_t_answer(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)

    def unanswered(*_):
        raise registry.Unreachable("stuck")

    monkeypatch.setattr(registry, "live", lambda: ["editor"])
    monkeypatch.setattr(registry, "by_preference", lambda records, _: records)
    monkeypatch.setattr(registry, "request", unanswered)

    answer = _write(str(note), text, "author Ada", "start 8", "end 15", "body Which?")

    assert answer[0].startswith(b"error an editor's marj server didn't answer")
    assert note.read_text() == text


def test_write_comment_checks_editors_again_once_it_holds_the_lock(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    state = {"now": "clean"}
    lock = file.locked

    @contextlib.contextmanager
    def typed_while_waiting(path):
        with lock(path):
            state["now"] = "unsaved"
            yield

    monkeypatch.setattr(file, "locked", typed_while_waiting)
    monkeypatch.setattr(registry, "live", lambda: ["editor"])
    monkeypatch.setattr(registry, "by_preference", lambda records, _: records)
    monkeypatch.setattr(
        registry,
        "request",
        lambda _, asked: (
            {
                "open": True,
                "state": state["now"],
                "text": text if state["now"] == "clean" else "typed",
            }
            if asked["op"] == "buffer"
            else {"open": True, "result": "x"}
        ),
    )

    answer = _write(str(note), text, "author Ada", "start 8", "end 15", "body Which?")

    assert answer[0].startswith(b"error an editor holds this file with text other than")
    assert note.read_text() == text


def _editor_answers(monkeypatch, text: str, answer) -> list[dict]:
    """An editor holding the file, saved, that answers a comment request with *answer*."""
    asked: list[dict] = []

    def request(_, message):
        asked.append(message)
        if message["op"] == "buffer":
            return {"open": True, "state": "clean", "text": text}
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(registry, "live", lambda: ["editor"])
    monkeypatch.setattr(registry, "by_preference", lambda records, _: records)
    monkeypatch.setattr(registry, "request", request)
    return asked


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ({"open": True, "result": "TinOwl"}, b"written"),
        ({"error": "your buffer changed"}, b"error the editor refused the comment"),
        (registry.Unreachable("stuck"), b"error the editor didn't say whether it took"),
        ({"open": False}, b"error the editor closed the file"),
    ],
)
def test_write_comment_goes_to_an_editor_holding_the_file_and_never_to_disk(
    tmp_path, monkeypatch, answer, said
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    asked = _editor_answers(monkeypatch, text, answer)

    reply = _write(str(note), text, "author Ada", "start 8", "end 15", "body Which?")

    assert reply[-1 if said == b"written" else 0].startswith(said)
    assert asked[-1]["op"] == "comment"
    assert asked[-1]["observed"] == registry.text_digest(text)
    assert note.read_text() == text


def test_write_comment_refuses_a_file_other_than_the_one_the_caller_checked(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    seen = note.stat()
    (tmp_path / "copy.md").write_text(text)
    (tmp_path / "copy.md").replace(note)  # the same bytes, another file
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault" / "plan.md").symlink_to(note)
    asked = ("author Ada", "start 8", "end 15", "body Which?")

    replaced = _write(str(note), text, f"device {seen.st_dev}", f"inode {seen.st_ino}", *asked)
    linked = _write(str(tmp_path / "vault" / "plan.md"), text, *asked)
    outside = _write(str(note), text, f"within {tmp_path / 'vault'}", *asked)
    led_out = _write(
        str(tmp_path / "vault" / "plan.md"), text, f"within {tmp_path / 'vault'}", *asked
    )

    assert replaced[0].startswith(b"error the file changed since you read it")
    assert linked[0].startswith(b"error marj writes a comment only to a file")
    assert outside[0].startswith(b"error marj writes a comment only to a file")
    assert led_out[0].startswith(b"error marj writes a comment only to a file")
    assert note.read_text() == text


def test_write_comment_refuses_a_file_replaced_while_it_asks_editors(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    seen = note.stat()

    def saved_while_asked():
        (tmp_path / "copy.md").write_text(text)
        (tmp_path / "copy.md").replace(note)  # an editor's save: the same text, a new file
        return []

    monkeypatch.setattr(registry, "live", saved_while_asked)

    answer = _write(
        str(note), text, f"device {seen.st_dev}", f"inode {seen.st_ino}", "author Ada",
        "start 8", "end 15", "body Which?",
    )  # fmt: skip

    assert answer[0].startswith(b"error the file changed since you read it")
    assert note.read_text() == text


def test_write_comment_refuses_while_two_editors_hold_the_file(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    asked = _editor_answers(monkeypatch, text, {"open": True, "result": "x"})
    monkeypatch.setattr(registry, "live", lambda: ["one", "two"])

    answer = _write(str(note), text, "author Ada", "start 8", "end 15", "body Which?")

    assert answer[0].startswith(b"error more than one editor has this file open")
    assert [a["op"] for a in asked] == ["buffer", "buffer"]
    assert note.read_text() == text


def test_write_comment_refuses_a_file_replaced_while_it_writes(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    seen = note.stat()
    chmod = os.chmod

    def saved_while_staged(path, mode):
        chmod(path, mode)
        (tmp_path / "copy.md").write_text(text)
        (tmp_path / "copy.md").replace(note)  # an editor's save: the same text, a new file

    monkeypatch.setattr(file.os, "chmod", saved_while_staged)

    answer = _write(
        str(note), text, f"device {seen.st_dev}", f"inode {seen.st_ino}", "author Ada",
        "start 8", "end 15", "body Which?",
    )  # fmt: skip

    assert answer[0].startswith(b"error the file changed since you read it")
    assert note.read_text() == text
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []


def test_write_comment_refuses_a_file_saved_after_its_last_read(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    note = tmp_path / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    seen = note.stat()
    fstat = os.fstat
    saved = []

    def saved_after_read(fd):
        found = fstat(fd)
        if found.st_ino == seen.st_ino and len(saved) == 2:  # file.replace's read
            (tmp_path / "copy.md").write_text(text + "saved\n")
            (tmp_path / "copy.md").replace(note)  # an editor's save after marj's last read
        saved.append(fd)
        return found

    monkeypatch.setattr(file.os, "fstat", saved_after_read)

    answer = _write(
        str(note), text, f"device {seen.st_dev}", f"inode {seen.st_ino}", "author Ada",
        "start 8", "end 15", "body Which?",
    )  # fmt: skip

    assert answer[0].startswith(b"error the file changed since you read it")
    assert note.read_text() == text + "saved\n"


def test_write_comment_refuses_a_folder_moved_out_while_it_asks_editors(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    (tmp_path / "vault" / "plans").mkdir(parents=True)
    note = tmp_path / "vault" / "plans" / "plan.md"
    text = "# Plan\n\nShip it on Friday.\n"
    note.write_text(text)
    seen = note.stat()

    def moved_while_asked():
        (tmp_path / "vault" / "plans").rename(tmp_path / "elsewhere")
        (tmp_path / "vault" / "plans").symlink_to(tmp_path / "elsewhere")
        return []

    monkeypatch.setattr(registry, "live", moved_while_asked)

    answer = _write(
        str(note), text, f"device {seen.st_dev}", f"inode {seen.st_ino}",
        f"within {tmp_path / 'vault'}", "author Ada", "start 8", "end 15", "body Which?",
    )  # fmt: skip

    assert answer[0].startswith(b"error marj writes a comment only to a file")
    assert (tmp_path / "elsewhere" / "plan.md").read_text() == text


def test_a_comment_written_in_a_browser_mentions_whom_its_handles_name(
    tmp_path, monkeypatch
) -> None:
    settings = tmp_path / "relay.toml"
    settings.write_text('[identity]\nprefer = ["relay"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))
    identity.remember_everyone("relay", [{"id": "u9", "name": "Sam Lee", "handle": "sam"}])

    said = _answered(
        "/notes/plan.md", "# Plan\n\nShip it.\n", "author Ada", "start 8", "end 12", "body @sam?"
    )

    [comment] = parse.parse(said, "markdown").comments
    assert {handle: key.text() for handle, key in comment.mentions.items()} == {"sam": "relay:u9"}
