import datetime as dt
import multiprocessing
import pathlib
import sqlite3

import kint
from kint.store import local

from ...shared import AFTER_TURNED_ON, BEFORE_TURNED_ON, CALEB, TURNED_ON, calebs_comment, message

_PROCESS_TIMEOUT_SECONDS = 30


def test_records_and_answers_in_one_call(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")

    result = kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)

    assert result == [reply["key"]]


def test_whichever_caller_comes_second_finds_the_record(tmp_path: pathlib.Path) -> None:
    host = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    editor = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(host, "plan.md", [calebs_comment(), reply], CALEB)

    result = kint.list_unread(editor, "plan.md", [calebs_comment(), reply], CALEB)

    assert result == [reply["key"]]
    assert kint.list_untold(host) == [
        kint.Untold("plan.md", "comment", reply["key"], ("takes_part",))
    ]


def _list_unread_in_another_process(
    db_path: pathlib.Path,
    messages: list[kint.Message],
    about_to_write: "multiprocessing.Queue[None]",
    answers: "multiprocessing.Queue[list[str] | str]",
) -> None:
    """Report, from inside list_unread, the first statement that needs the write lock, just
    before SQLite tries to take it."""
    store = kint.open_local_store(db_path)
    connect = local._connect

    def connect_reporting_the_first_write(db_path: pathlib.Path) -> sqlite3.Connection:
        conn = connect(db_path)
        reported = False

        def report(statement: str) -> None:
            nonlocal reported
            if not reported and statement.startswith(("BEGIN IMMEDIATE", "INSERT")):
                reported = True
                about_to_write.put(None)

        conn.set_trace_callback(report)
        return conn

    local._connect = connect_reporting_the_first_write  # this process only
    try:
        answers.put(kint.list_unread(store, "plan.md", messages, CALEB))
    except Exception as error:
        answers.put(repr(error))


def test_two_processes_record_one_message_at_once(tmp_path: pathlib.Path) -> None:
    """Both processes reach the write lock the test holds, then go at once: each must see
    the replies unread, and the store must hold each once."""
    db_path = tmp_path / "kint.db"
    store = kint.open_local_store(db_path, turned_on=TURNED_ON)
    replies = [message(comment_id=f"p{n:02}", thread="c01") for n in range(20)]
    messages = [calebs_comment(), *replies]
    context = multiprocessing.get_context("spawn")
    about_to_write: multiprocessing.Queue[None] = context.Queue()
    answers: multiprocessing.Queue[list[str] | str] = context.Queue()
    processes = [
        context.Process(
            target=_list_unread_in_another_process,
            args=(db_path, messages, about_to_write, answers),
        )
        for _ in range(2)
    ]
    holder = sqlite3.connect(db_path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    try:
        for process in processes:
            process.start()
        for _ in processes:
            about_to_write.get(timeout=_PROCESS_TIMEOUT_SECONDS)
        holder.execute("COMMIT")

        results = [answers.get(timeout=_PROCESS_TIMEOUT_SECONDS) for _ in processes]
    finally:
        holder.close()
        for process in processes:
            process.join(timeout=_PROCESS_TIMEOUT_SECONDS)
            if process.is_alive():
                process.kill()
                process.join()

    reply_keys = [reply["key"] for reply in replies]
    assert results == [reply_keys, reply_keys]
    assert sorted(untold.key for untold in kint.list_untold(store)) == sorted(reply_keys)


def test_a_read_message_stays_read_when_it_is_recorded_again(tmp_path: pathlib.Path) -> None:
    this_machine = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    another_machine = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(this_machine, "plan.md", [calebs_comment(), reply], CALEB)
    kint.mark_as_read(this_machine, "plan.md", [reply["key"]], CALEB)

    result = kint.list_unread(another_machine, "plan.md", [calebs_comment(), reply], CALEB)

    assert result == []


def test_a_message_written_before_turning_on_never_notifies(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    kint.list_unread(store, "plan.md", [calebs_comment()], CALEB)
    old_replies = [
        message(comment_id="p01", thread="c01", at=BEFORE_TURNED_ON),
        message(comment_id="p02", thread="c01", at="yesterday"),
    ]

    in_known_file = kint.list_unread(store, "plan.md", [calebs_comment(), *old_replies], CALEB)
    in_new_file = kint.list_unread(store, "other.md", [calebs_comment(), *old_replies], CALEB)

    assert in_known_file == []
    assert in_new_file == []
    assert kint.list_untold(store) == []


def test_a_new_message_in_a_new_file_notifies(tmp_path: pathlib.Path) -> None:
    """A lemon's first comment in a file the store has never seen."""
    store = kint.open_local_store(
        tmp_path / "kint.db",
        turned_on=TURNED_ON,
        is_my_lemon=lambda author: author.get("identity") == "lemonaid:AlertInk.x",
    )
    lemons_comment = message(
        comment_id="l01",
        thread="l01",
        name="AlertInk (Author)",
        identity="lemonaid:AlertInk.x",
        by_lemon=True,
    )

    result = kint.list_unread(store, "new.md", [lemons_comment], CALEB)

    assert result == [lemons_comment["key"]]


def test_the_turned_on_time_is_kept_from_the_first_opening(tmp_path: pathlib.Path) -> None:
    kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reopened = kint.open_local_store(
        tmp_path / "kint.db", turned_on=dt.datetime(2027, 1, 1, tzinfo=dt.UTC)
    )
    reply = message(thread="c01", at=AFTER_TURNED_ON)

    result = kint.list_unread(reopened, "plan.md", [calebs_comment(), reply], CALEB)

    assert result == [reply["key"]]


def test_a_moved_file_keeps_its_read_state(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    read_reply = message(comment_id="p01", thread="c01")
    unread_reply = message(comment_id="p02", thread="c01")
    messages = [calebs_comment(), read_reply, unread_reply]
    kint.list_unread(store, "old/plan.md", messages, CALEB)
    kint.mark_as_read(store, "old/plan.md", [read_reply["key"]], CALEB)
    kint.mark_as_told(store, "old/plan.md", [unread_reply["key"]])

    result = kint.list_unread(store, "new/plan.md", messages, CALEB)

    assert result == [unread_reply["key"]]
    assert kint.list_untold(store) == []


def test_a_moved_file_matches_messages_by_author_too(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    peters = message(thread="c01", name="Peter", identity="relay:peter")
    stephens = message(thread="c01", name="Stephen", identity="relay:stephen")
    kint.list_unread(store, "old/plan.md", [calebs_comment(), peters], CALEB)
    kint.mark_as_read(store, "old/plan.md", [peters["key"]], CALEB)

    result = kint.list_unread(store, "new/plan.md", [calebs_comment(), stephens], CALEB)

    assert result == [stephens["key"]]


def test_a_moved_file_matches_a_renamed_author_by_identity(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    as_written = message(thread="c01", name="Peter", identity="relay:peter")
    renamed = message(thread="c01", name="Peter G.", identity="relay:peter")
    kint.list_unread(store, "old/plan.md", [calebs_comment(), as_written], CALEB)
    kint.mark_as_read(store, "old/plan.md", [as_written["key"]], CALEB)

    result = kint.list_unread(store, "new/plan.md", [calebs_comment(), renamed], CALEB)

    assert result == []


def test_a_moved_file_matches_by_name_when_an_identity_is_missing(
    tmp_path: pathlib.Path,
) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    unsigned = message(thread="c01", name="Peter", identity=None)
    signed = message(thread="c01", name="Peter", identity="relay:peter")
    kint.list_unread(store, "old/plan.md", [calebs_comment(), unsigned], CALEB)
    kint.mark_as_read(store, "old/plan.md", [unsigned["key"]], CALEB)

    result = kint.list_unread(store, "new/plan.md", [calebs_comment(), signed], CALEB)

    assert result == []


def test_a_known_file_takes_no_state_from_another(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(store, "copy.md", [calebs_comment()], CALEB)
    kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)
    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    result = kint.list_unread(store, "copy.md", [calebs_comment(), reply], CALEB)

    assert result == [reply["key"]]


def test_answers_only_for_the_messages_given(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    deleted_reply = message(comment_id="p01", thread="c01")
    kint.list_unread(store, "plan.md", [calebs_comment(), deleted_reply], CALEB)

    result = kint.list_unread(store, "plan.md", [calebs_comment()], CALEB)

    assert result == []


def test_a_reply_after_the_thread_was_resolved_notifies(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    resolution = message(
        comment_id="c01", thread="c01", kind="resolution", name="Caleb", identity="relay:caleb",
        resolved=True,
    )  # fmt: skip
    kint.list_unread(store, "plan.md", [calebs_comment(), resolution], CALEB)
    late_reply = message(comment_id="p02", thread="c01", resolved=True, at="2026-12-23T02:00:00Z")

    result = kint.list_unread(store, "plan.md", [calebs_comment(), resolution, late_reply], CALEB)

    assert result == [late_reply["key"]]


def test_a_comment_resolved_before_the_store_saw_it_notifies(tmp_path: pathlib.Path) -> None:
    """Written and resolved at once, or synced in after the reader resolved the thread."""
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01", resolved=True)
    resolution = message(
        comment_id="p01", thread="c01", kind="resolution", resolved=True, at="2026-12-23T01:01:00Z"
    )

    result = kint.list_unread(store, "plan.md", [calebs_comment(), reply, resolution], CALEB)

    assert result == [reply["key"], resolution["key"]]
