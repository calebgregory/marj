import pathlib

import kint

from ...shared import CALEB, TURNED_ON, calebs_comment, message


def test_a_message_an_editor_recorded_first_is_still_untold(tmp_path: pathlib.Path) -> None:
    editor = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    host = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(editor, "plan.md", [calebs_comment(), reply], CALEB)

    result = kint.list_untold(host)

    assert result == [kint.Untold("plan.md", "comment", reply["key"], ("takes_part",))]


def test_told_is_kept_apart_from_unread(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)
    kint.mark_as_told(store, "plan.md", [reply["key"]])

    untold = kint.list_untold(store)
    unread = kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)

    assert untold == []
    assert unread == [reply["key"]]


def test_a_read_message_is_not_untold(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)
    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    result = kint.list_untold(store)

    assert result == []
