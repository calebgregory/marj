import functools
import json
import os
import pathlib
import threading
import time
import types
import typing as ty

import pytest

import kint
from kint import delivery
from kint.delivery import unread_file
from kint.store import local

from ...shared import BEFORE_TURNED_ON, CALEB, TURNED_ON, calebs_comment, message


def _store(tmp_path: pathlib.Path) -> kint.LocalStore:
    return kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)


def _unread_file(tmp_path: pathlib.Path) -> delivery.Deliveries:
    return delivery.open_deliveries(
        tmp_path / "state", [delivery.UnreadFile(tmp_path / "unread.md")]
    )


def _document(tmp_path: pathlib.Path, name: str = "plan.md") -> pathlib.Path:
    path = tmp_path / name
    path.write_text("the text\n")
    return path


def _places(*messages: kint.Message, line: int = 3) -> dict[str, delivery.Place]:
    return {m["key"]: delivery.Place(link=f"L{line}") for m in messages}


def _runs(recorder: pathlib.Path) -> list[dict[str, ty.Any]]:
    log = recorder.with_name("recorder.log")
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def _fake_rows() -> dict[str, ty.Any]:
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"])
    return json.loads(path.read_text()) if path.exists() else {}


def test_the_unread_file_lists_what_the_store_has_unread_as_comments_come_and_go(
    tmp_path: pathlib.Path,
) -> None:
    store, deliveries = _store(tmp_path), _unread_file(tmp_path)
    path = _document(tmp_path)
    first = message(comment_id="p01")
    second = message(comment_id="p02", at="2026-12-23T02:00:00Z")
    resolution = message(comment_id="c01", kind="resolution", at="2026-12-23T03:00:00Z")
    places = {
        **_places(first, line=3),
        **_places(second, line=7),
        resolution["key"]: delivery.Place(link="L3", resolves=calebs_comment()["key"]),
    }
    unread_md = tmp_path / "unread.md"

    def observe(*messages: kint.Message) -> str:
        delivery.observe(
            local, store, deliveries, document_key=str(path), path=path,
            messages=[calebs_comment(), *messages], places=places, reader=CALEB,
        )  # fmt: skip
        return unread_md.read_text()

    arrived = observe(first, second)
    kint.mark_as_read(store, str(path), [first["key"]], CALEB)
    after_reading = observe(first, second)
    resolved = observe(first, second, resolution)
    after_deleting = observe(first, resolution)

    assert arrived == "## plan.md\n\n- [Peter](<L3>): a reply\n- [Peter](<L7>): a reply\n"
    assert after_reading == "## plan.md\n\n- [Peter](<L7>): a reply\n"
    assert resolved == (
        "## plan.md\n\n- [Peter](<L7>): a reply\n- [Peter](<L3>) resolved: a reply\n"
    )
    assert after_deleting == "## plan.md\n\n- [Peter](<L3>) resolved: a reply\n"


def test_the_unread_file_is_empty_once_everything_is_read(tmp_path: pathlib.Path) -> None:
    store, deliveries = _store(tmp_path), _unread_file(tmp_path)
    path = _document(tmp_path)
    reply = message()
    messages = [calebs_comment(), reply]
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip
    kint.mark_as_read(store, str(path), [reply["key"]], CALEB)

    result = delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert result == []
    assert (tmp_path / "unread.md").read_text() == ""


def test_documents_are_listed_newest_message_first(tmp_path: pathlib.Path) -> None:
    store, deliveries = _store(tmp_path), _unread_file(tmp_path)
    older_path, newer_path = _document(tmp_path, "older.md"), _document(tmp_path, "newer.md")
    newer = message(at="2026-12-23T05:00:00Z")
    older = message(at="2026-12-23T01:00:00Z")
    for path, reply in [(newer_path, newer), (older_path, older)]:
        delivery.observe(
            local, store, deliveries, document_key=str(path), path=path,
            messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
        )  # fmt: skip

    result = (tmp_path / "unread.md").read_text()

    assert [line for line in result.splitlines() if line.startswith("##")] == [
        "## newer.md",
        "## older.md",
    ]


def test_a_deleted_file_leaves_the_list_and_its_messages_come_back_with_it(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """A branch switch can take a file away for a moment, so its messages stay unread."""
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state",
        [
            delivery.UnreadFile(tmp_path / "unread.md"),
            delivery.from_templates(
                "rec", f"{recorder} show {{path}}", f"{recorder} clear {{path}}"
            ),
        ],
    )
    path, other = _document(tmp_path), _document(tmp_path, "other.md")
    reply = message()
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip
    path.unlink()

    def observe_the_other() -> str:
        delivery.observe(
            local, store, deliveries, document_key=str(other), path=other,
            messages=[], places={}, reader=CALEB,
        )  # fmt: skip
        return (tmp_path / "unread.md").read_text()

    while_gone = observe_the_other()
    still_unread = kint.list_unread(store, str(path), [calebs_comment(), reply], CALEB)
    path.write_text("back\n")
    once_back = observe_the_other()

    assert while_gone == ""
    assert still_unread == [reply["key"]]
    assert once_back.startswith("## plan.md\n")
    assert [run["argv"] for run in _runs(recorder)] == [
        ["show", str(path)],
        ["clear", str(path)],
        ["show", str(path)],
    ]


def test_two_processes_writing_at_once_leave_a_whole_file(tmp_path: pathlib.Path) -> None:
    """One process holds the lock, paused as it writes the file, while the other observes:
    without the lock, the paused one's older text, which lacks the other's document, would
    be written last."""
    import fcntl
    import multiprocessing

    slow_path, quick_path = _document(tmp_path, "slow.md"), _document(tmp_path, "quick.md")
    store, deliveries = _store(tmp_path), _unread_file(tmp_path)
    writing, go = tmp_path / "writing", tmp_path / "go"
    slow = multiprocessing.get_context("spawn").Process(
        target=_observe_slowly, args=(tmp_path, slow_path, writing, go)
    )
    reply = message()

    def observe_quickly() -> None:
        delivery.observe(
            local, store, deliveries, document_key=str(quick_path), path=quick_path,
            messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
        )  # fmt: skip

    quick = threading.Thread(target=observe_quickly)
    slow.start()
    try:
        _wait_for(writing.exists)
        with deliveries.lock_path.open("a") as lock, pytest.raises(BlockingIOError):
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)  # the paused writer holds it
        quick.start()
        quick.join(timeout=0.5)
        waited_for_the_lock = quick.is_alive()
        go.touch()
        quick.join(timeout=30)
        slow.join(timeout=30)
    finally:
        go.touch()
        if slow.is_alive():
            slow.kill()
        slow.join(timeout=5)

    result = (tmp_path / "unread.md").read_text()

    assert waited_for_the_lock and slow.exitcode == 0 and not quick.is_alive()
    assert sorted(line for line in result.splitlines() if line.startswith("##")) == [
        "## quick.md",
        "## slow.md",
    ]
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".unread.md")] == []


def _wait_for(condition: ty.Callable[[], bool], seconds: float = 30) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "waited too long"
        time.sleep(0.01)


def _observe_slowly(
    tmp_path: pathlib.Path, path: pathlib.Path, writing: pathlib.Path, go: pathlib.Path
) -> None:
    write = unread_file.write

    def paused_write(target: pathlib.Path, text: str) -> None:
        writing.touch()
        _wait_for(go.exists)
        write(target, text)

    unread_file.write = paused_write
    reply = message()
    delivery.observe(
        local, _store(tmp_path), _unread_file(tmp_path), document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip


def test_a_comment_that_looks_like_a_command_runs_nothing(
    tmp_path: pathlib.Path, recorder: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # where a command the comment ran would leave `pwned`
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", f"{recorder} {{summary}} {{title}}")]
    )
    path = _document(tmp_path)
    reply = message()
    reply["body"] = "$(touch pwned); touch pwned `touch pwned` {title}"

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert not (tmp_path / "pwned").exists()
    assert _runs(recorder)[0]["argv"] == [
        "Peter: $(touch pwned); touch pwned `touch pwned` {title}",
        "↳ 💬 plan.md · 1 unread",
    ]


def test_a_command_gets_each_unread_message_with_what_it_says_and_its_link_on_stdin(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", str(recorder))]
    )
    path = _document(tmp_path)
    reply = message()
    resolution = message(comment_id="c01", kind="resolution", at="2026-12-23T03:00:00Z")
    places = {
        **_places(reply, line=5),
        resolution["key"]: delivery.Place(link="L3", resolves=calebs_comment()["key"]),
    }

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply, resolution], places=places, reader=CALEB,
    )  # fmt: skip

    assert json.loads(_runs(recorder)[0]["stdin"]) == [
        {"message": reply, "said": "Peter: a reply", "link": "L5"},
        {"message": resolution, "said": "Peter resolved: a reply", "link": "L3"},
    ]


def test_a_failing_command_is_run_again_when_any_document_is_next_observed(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", f"{recorder} {{path}}")]
    )
    path, other = _document(tmp_path), _document(tmp_path, "other.md")
    reply = message()
    failing = recorder.with_name("recorder.log.fail")
    failing.touch()
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip
    failing.unlink()

    for _ in range(2):
        delivery.observe(
            local, store, deliveries, document_key=str(other), path=other,
            messages=[], places={}, reader=CALEB,
        )  # fmt: skip

    untold_after_the_retry = kint.list_untold(store)
    revisited = _observe_unchanged(store, deliveries, path, reply)

    assert [run["argv"] for run in _runs(recorder)] == [[str(path)], [str(path)]]
    assert untold_after_the_retry == [] and revisited == []


def test_a_document_whose_show_failed_is_cleared_once_nothing_is_unread(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """The command may have shown part of the document before it failed."""
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state",
        [delivery.from_templates("rec", f"{recorder} show {{path}}", f"{recorder} clear {{path}}")],
    )
    path, reply = _document(tmp_path), message()
    failing = recorder.with_name("recorder.log.fail")
    failing.touch()
    observe = functools.partial(
        delivery.observe, local, store, deliveries, document_key=str(path), path=path,
        places=_places(reply), reader=CALEB,
    )  # fmt: skip
    observe(messages=[calebs_comment(), reply])
    failing.unlink()
    kint.mark_as_read(store, str(path), [reply["key"]], CALEB)

    observe(messages=[calebs_comment(), reply])

    assert [run["argv"] for run in _runs(recorder)] == [["show", str(path)], ["clear", str(path)]]


def test_a_document_whose_show_failed_is_shown_again_when_it_goes_back_to_what_was_shown(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", f"{recorder} {{count}}")]
    )
    path = _document(tmp_path)
    first, second = message(), message(comment_id="p02", at="2026-12-23T02:00:00Z")
    observe = functools.partial(
        delivery.observe, local, store, deliveries, document_key=str(path), path=path,
        places=_places(first, second), reader=CALEB,
    )  # fmt: skip
    observe(messages=[calebs_comment(), first])
    failing = recorder.with_name("recorder.log.fail")
    failing.touch()
    observe(messages=[calebs_comment(), first, second])
    failing.unlink()

    observe(messages=[calebs_comment(), first])

    assert [run["argv"] for run in _runs(recorder)] == [["1"], ["2"], ["1"]]


def test_a_document_whose_clear_failed_is_shown_again_when_its_file_comes_back_unchanged(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """The command may have cleared part of the document before it failed."""
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state",
        [delivery.from_templates("rec", f"{recorder} show {{path}}", f"{recorder} clear {{path}}")],
    )
    path, reply = _document(tmp_path), message()
    observe = functools.partial(
        delivery.observe, local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip
    observe()
    text = path.read_text()
    path.unlink()
    failing = recorder.with_name("recorder.log.fail")
    failing.touch()
    observe()
    failing.unlink()
    path.write_text(text)

    observe()

    assert [run["argv"][0] for run in _runs(recorder)] == ["show", "clear", "show"]


def _observe_unchanged(
    store: kint.LocalStore,
    deliveries: delivery.Deliveries,
    path: pathlib.Path,
    reply: kint.Message,
) -> list[str]:
    """Observe *path* as it was, and answer the runs that caused, none if nothing changed."""
    before = len(_runs_of(deliveries))
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip
    return _runs_of(deliveries)[before:]


def _runs_of(deliveries: delivery.Deliveries) -> list[dict[str, ty.Any]]:
    log = pathlib.Path(os.environ["RECORDER_LOG"])
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def test_a_document_another_delivery_fails_still_shows_and_is_told_where_it_can(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """A command that fails for one document, printing bytes that aren't text, holds up
    neither the others' deliveries nor marking their messages told."""
    store = _store(tmp_path)
    broken = 'sh -c \'case "$0" in *broken.md) printf "\\377" >&2; exit 1;; esac\' {path}'
    deliveries = delivery.open_deliveries(
        tmp_path / "state",
        [
            delivery.from_templates("broken", broken),
            delivery.from_templates("rec", f"{recorder} {{path}}"),
        ],
    )
    broken_path, fine_path = _document(tmp_path, "broken.md"), _document(tmp_path, "fine.md")
    for path in (broken_path, fine_path):
        reply = message()
        delivery.observe(
            local, store, deliveries, document_key=str(path), path=path,
            messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
        )  # fmt: skip

    assert [run["argv"] for run in _runs(recorder)] == [[str(broken_path)], [str(fine_path)]]
    assert [u.document_key for u in kint.list_untold(store)] == [str(broken_path)]


def test_a_hanging_command_is_stopped_never_blocks_a_reader_and_runs_again(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state",
        [delivery.from_templates("rec", str(recorder))],
        command_timeout=1.0,
    )
    path = _document(tmp_path)
    reply = message()
    messages = [calebs_comment(), reply]
    hang = recorder.with_name("recorder.log.hang")
    hang.touch()

    def observe() -> None:
        delivery.observe(
            local, store, deliveries, document_key=str(path), path=path,
            messages=messages, places=_places(reply), reader=CALEB,
        )  # fmt: skip

    hanging = threading.Thread(target=observe)
    started = time.monotonic()
    hanging.start()
    while hang.read_text() == "":
        time.sleep(0.01)
    asked_while_hanging = kint.list_unread(store, str(path), messages, CALEB)
    answered_in = time.monotonic() - started
    hanging.join(timeout=10)
    hung_pid = int(hang.read_text())
    hang.unlink()
    observe()

    assert asked_while_hanging == [reply["key"]] and answered_in < 1.0
    assert not hanging.is_alive()
    with pytest.raises(ProcessLookupError):
        os.kill(hung_pid, 0)
    assert len(_runs(recorder)) == 1


def test_lemonaid_s_rows_look_as_they_did(tmp_path: pathlib.Path, fake_lemonaid: str) -> None:
    """The config in marj's docs, with the fake lemonaid's path."""
    store = _store(tmp_path)
    lemonaid = delivery.from_templates(
        "lemonaid",
        f"{fake_lemonaid} inbox add {{channel}} {{summary}} -n {{title}} --under ''"
        " --hide-when-read --metadata {metadata}",
        f"{fake_lemonaid} inbox read --channel {{channel}}",
    )
    deliveries = delivery.open_deliveries(tmp_path / "state", [lemonaid])
    path = _document(tmp_path)
    reply = message()
    messages = [calebs_comment(), reply]
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip
    shown = _fake_rows()[delivery.channel(path)]
    kint.mark_as_read(store, str(path), [reply["key"]], CALEB)

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert delivery.channel(path) == f"marj:|{path}"
    assert shown == {
        "id": 1,
        "status": "unread",
        "name": "↳ 💬 plan.md · 1 unread",
        "message": "Peter: a reply",
        "metadata": {"opener": "editor", "path": str(path), "open_uri": path.as_uri(), "under": ""},
    }
    assert _fake_rows()[delivery.channel(path)]["status"] == "read"


def test_a_dismissed_row_comes_back_with_every_unread_message_when_they_change(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """Dismissing isn't reading: kint never asks a delivery what was dismissed."""
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", f"{recorder} {{count}}")]
    )
    path = _document(tmp_path)
    first = message(comment_id="p01")
    second = message(comment_id="p02", at="2026-12-23T02:00:00Z")
    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), first], places=_places(first), reader=CALEB,
    )  # fmt: skip

    result = delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), first, second], places=_places(first, second), reader=CALEB,
    )  # fmt: skip

    assert result == [first["key"], second["key"]]
    assert [run["argv"] for run in _runs(recorder)] == [["1"], ["2"]]


def test_an_unchanged_document_runs_no_command(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", str(recorder))]
    )
    path = _document(tmp_path)
    reply = message()
    for _ in range(3):
        delivery.observe(
            local, store, deliveries, document_key=str(path), path=path,
            messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
        )  # fmt: skip

    assert len(_runs(recorder)) == 1


def test_a_message_an_editor_recorded_first_is_still_delivered(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", str(recorder))]
    )
    path = _document(tmp_path)
    reply = message()
    messages = [calebs_comment(), reply]
    kint.list_unread(store, str(path), messages, CALEB)

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert len(_runs(recorder)) == 1
    assert kint.list_untold(store) == []


def test_imported_unread_messages_are_shown_once_observed(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", f"{recorder} {{count}}")]
    )
    path = _document(tmp_path)
    old_reply = message(at=BEFORE_TURNED_ON)
    kint.import_unread(store, str(path), [old_reply])

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), old_reply], places=_places(old_reply), reader=CALEB,
    )  # fmt: skip

    assert [run["argv"] for run in _runs(recorder)] == [["1"]]


def test_messages_are_told_only_once_every_delivery_showed_them(
    tmp_path: pathlib.Path,
) -> None:
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("broken", "/no-such-command")]
    )
    path = _document(tmp_path)
    reply = message()

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=[calebs_comment(), reply], places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert [u.key for u in kint.list_untold(store)] == [reply["key"]]


def test_what_a_command_showed_is_recorded_even_if_marking_it_told_fails(
    tmp_path: pathlib.Path, recorder: pathlib.Path
) -> None:
    """So the next observe doesn't show it again."""
    store = _store(tmp_path)
    deliveries = delivery.open_deliveries(
        tmp_path / "state", [delivery.from_templates("rec", str(recorder))]
    )
    path = _document(tmp_path)
    reply = message()
    messages = [calebs_comment(), reply]

    def full_disk(*args: object) -> None:
        raise OSError("disk full")

    failing_store: ty.Any = types.SimpleNamespace(**{**vars(local), "mark_as_told": full_disk})
    with pytest.raises(OSError):
        delivery.observe(
            failing_store, store, deliveries, document_key=str(path), path=path,
            messages=messages, places=_places(reply), reader=CALEB,
        )  # fmt: skip

    delivery.observe(
        local, store, deliveries, document_key=str(path), path=path,
        messages=messages, places=_places(reply), reader=CALEB,
    )  # fmt: skip

    assert len(_runs(recorder)) == 1


def test_two_command_deliveries_need_names_of_their_own(tmp_path: pathlib.Path) -> None:
    same = delivery.from_templates("x", "true")

    with pytest.raises(ValueError, match="names of their own"):
        delivery.open_deliveries(tmp_path, [same, same])
