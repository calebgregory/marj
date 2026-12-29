import pathlib

import kint

from ...shared import BEFORE_TURNED_ON, CALEB, TURNED_ON, calebs_comment, message


def test_records_messages_as_unread_and_already_told(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01", at=BEFORE_TURNED_ON)

    kint.import_unread(store, "plan.md", [reply])

    assert kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB) == [reply["key"]]
    assert kint.list_untold(store) == []


def test_keeps_a_record_the_store_has_already(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)
    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    kint.import_unread(store, "plan.md", [reply])

    assert kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB) == []


def test_records_the_messages_it_is_told_were_read_as_read(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    unread, read = message(thread="c01"), message(comment_id="p02", thread="c01")

    kint.import_unread(store, "plan.md", [unread, read], read_keys={read["key"]})

    messages = [calebs_comment(), unread, read]
    assert kint.list_unread(store, "plan.md", messages, CALEB) == [unread["key"]]


def test_importing_again_as_read_keeps_the_unread_record(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.import_unread(store, "plan.md", [reply])

    kint.import_unread(store, "plan.md", [reply], read_keys={reply["key"]})

    assert kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB) == [reply["key"]]
