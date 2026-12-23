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
