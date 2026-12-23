import pathlib

import kint

from ...shared import CALEB, TURNED_ON, calebs_comment, message


def test_marks_only_the_message_its_key_names(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(comment_id="p01", thread="c01")
    resolution = message(comment_id="p01", thread="c01", kind="resolution", resolved=True)
    messages = [calebs_comment(), reply, resolution]
    kint.list_unread(store, "plan.md", messages, CALEB)

    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    assert kint.list_unread(store, "plan.md", messages, CALEB) == [resolution["key"]]


def test_a_key_the_store_has_not_recorded_records_nothing(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")

    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    assert kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB) == [reply["key"]]


def test_two_people_of_one_name_resolving_at_once_are_two_messages(
    tmp_path: pathlib.Path,
) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    by_one_peter = message(thread="c01", kind="resolution", resolved=True, identity="relay:peter")
    by_another_peter = message(
        thread="c01", kind="resolution", resolved=True, identity="relay:peter-2"
    )
    messages = [calebs_comment(), by_one_peter, by_another_peter]
    kint.list_unread(store, "plan.md", messages, CALEB)

    kint.mark_as_read(store, "plan.md", [by_one_peter["key"]], CALEB)

    assert kint.list_unread(store, "plan.md", messages, CALEB) == [by_another_peter["key"]]
