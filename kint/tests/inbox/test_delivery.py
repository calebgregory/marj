import json
import os
import pathlib
import types
import typing as ty

import pytest

import kint
from kint.inbox import delivery
from kint.store import local

from ..shared import BEFORE_TURNED_ON, CALEB, TURNED_ON, calebs_comment, message


def _rows() -> dict:
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"])
    return json.loads(path.read_text()) if path.exists() else {}


def _set_up(tmp_path: pathlib.Path, fake_lemonaid: str) -> tuple[kint.LocalStore, delivery.Inbox]:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    inbox = delivery.open_inbox(tmp_path / "state", lemonaid_command=fake_lemonaid)
    return store, inbox


def test_a_reply_in_a_thread_the_reader_takes_part_in_shows_a_row(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    reply = message(thread="c01")

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), reply], reader=CALEB,
    )  # fmt: skip

    assert result == [reply["key"]]
    row = _rows()[delivery.channel(path)]
    assert (row["status"], row["name"], row["message"]) == (
        "unread",
        "↳ 💬 plan.md · 1 unread",
        "Peter: a reply",
    )
    assert row["metadata"] == {
        "opener": "editor",
        "path": str(path),
        "open_uri": path.as_uri(),
        "keys": [reply["key"]],
        "under": "",
    }
    assert kint.list_untold(store) == []


def test_reading_every_message_marks_the_row_read(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    messages = [calebs_comment(), message(thread="c01")]
    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=messages, reader=CALEB
    )
    kint.mark_as_read(store, str(path), [messages[1]["key"]], CALEB)

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=messages, reader=CALEB
    )

    assert result == []
    assert _rows()[delivery.channel(path)]["status"] == "read"


def test_a_dismissed_row_marks_the_messages_it_showed_read(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    first = message(comment_id="p01", thread="c01")
    second = message(comment_id="p02", thread="c01", at="2026-12-23T02:00:00Z")
    delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), first], reader=CALEB,
    )  # fmt: skip
    rows = _rows()
    rows[delivery.channel(path)]["status"] = "read"
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), first, second], reader=CALEB,
    )  # fmt: skip

    assert result == [second["key"]]
    row = _rows()[delivery.channel(path)]
    assert (row["status"], row["name"], row["metadata"]["keys"]) == (
        "unread",
        "↳ 💬 plan.md · 1 unread",
        [second["key"]],
    )


def test_a_deleted_reply_clears_the_row_and_brings_it_back_if_it_returns(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    reply = message(thread="c01")
    with_reply = [calebs_comment(), reply]
    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=with_reply, reader=CALEB
    )

    delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment()], reader=CALEB,
    )  # fmt: skip
    after_delete = _rows()[delivery.channel(path)]["status"]
    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=with_reply, reader=CALEB
    )
    after_return = _rows()[delivery.channel(path)]["status"]

    assert (after_delete, after_return) == ("read", "unread")


def test_an_untold_message_no_longer_in_the_text_is_not_delivered(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    kint.list_unread(store, str(path), [calebs_comment(), message(thread="c01")], CALEB)

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment()], reader=CALEB,
    )  # fmt: skip

    assert result == []
    assert _rows() == {}


def test_a_message_an_editor_recorded_first_is_still_delivered(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    messages = [calebs_comment(), message(thread="c01")]
    kint.list_unread(store, str(path), messages, CALEB)

    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=messages, reader=CALEB
    )

    assert _rows()[delivery.channel(path)]["status"] == "unread"


def test_a_row_lemonaid_could_not_show_is_shown_next_time(
    tmp_path: pathlib.Path, fake_lemonaid: str, monkeypatch
) -> None:
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    reply = message(thread="c01")
    messages = [calebs_comment(), reply]
    monkeypatch.setenv("FAKE_INBOX_DOWN", "1")
    while_down = delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=messages, reader=CALEB
    )
    monkeypatch.delenv("FAKE_INBOX_DOWN")

    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=messages, reader=CALEB
    )

    assert while_down == [reply["key"]]
    assert _rows()[delivery.channel(path)]["status"] == "unread"


def test_imported_unread_messages_are_shown_once_observed(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    """marj's old rows had the same channels, so this updates a row the reader already has."""
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    old_reply = message(thread="c01", at=BEFORE_TURNED_ON)
    kint.import_unread(store, str(path), [old_reply])

    delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), old_reply], reader=CALEB,
    )  # fmt: skip

    assert _rows()[delivery.channel(path)]["name"] == "↳ 💬 plan.md · 1 unread"


def test_a_row_lemonaid_can_t_read_back_is_left_until_it_can(
    tmp_path: pathlib.Path, fake_lemonaid: str, monkeypatch
) -> None:
    """Updating it while lemonaid can't say whether it was dismissed could undo a dismissal."""
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    first = message(comment_id="p01", thread="c01")
    second = message(comment_id="p02", thread="c01", at="2026-12-23T02:00:00Z")
    both = [calebs_comment(), first, second]
    delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), first], reader=CALEB,
    )  # fmt: skip
    rows = _rows()
    rows[delivery.channel(path)]["status"] = "read"
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))
    monkeypatch.setenv("FAKE_INBOX_GET_DOWN", "1")
    delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=both, reader=CALEB
    )
    while_unknown = _rows()[delivery.channel(path)]
    monkeypatch.delenv("FAKE_INBOX_GET_DOWN")

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path, messages=both, reader=CALEB
    )

    assert (while_unknown["status"], while_unknown["metadata"]["keys"]) == ("read", [first["key"]])
    assert result == [second["key"]]
    assert _rows()[delivery.channel(path)]["metadata"]["keys"] == [second["key"]]


def test_a_row_shown_is_recorded_even_if_marking_it_told_fails(
    tmp_path: pathlib.Path, fake_lemonaid: str
) -> None:
    """Else a dismissal of it couldn't be read back, and its messages would come back."""
    store, inbox = _set_up(tmp_path, fake_lemonaid)
    path = tmp_path / "plan.md"
    first = message(comment_id="p01", thread="c01")
    second = message(comment_id="p02", thread="c01", at="2026-12-23T02:00:00Z")

    def full_disk(*args: object) -> None:
        raise OSError("disk full")

    failing_store: ty.Any = types.SimpleNamespace(**{**vars(local), "mark_as_told": full_disk})
    with pytest.raises(OSError):
        delivery.observe(
            failing_store, store, inbox, document=str(path), path=path,
            messages=[calebs_comment(), first], reader=CALEB,
        )  # fmt: skip
    rows = _rows()
    rows[delivery.channel(path)]["status"] = "read"
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))

    result = delivery.observe(
        local, store, inbox, document=str(path), path=path,
        messages=[calebs_comment(), first, second], reader=CALEB,
    )  # fmt: skip

    assert result == [second["key"]]
