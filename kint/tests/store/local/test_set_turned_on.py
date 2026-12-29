import datetime as dt

import kint

from ...shared import CALEB, calebs_comment, message

_EARLIER = dt.datetime(2026, 12, 1, tzinfo=dt.UTC)


def test_a_store_turned_on_earlier_takes_messages_since_then_as_new_and_keeps_the_time(
    tmp_path,
) -> None:
    store = kint.open_local_store(
        tmp_path / "kint.db", turned_on=dt.datetime(2026, 12, 30, tzinfo=dt.UTC)
    )
    written_between = message(at="2026-12-23T01:00:00Z")

    moved = kint.set_turned_on(store, _EARLIER)
    unread = kint.list_unread(moved, "plan.md", [calebs_comment(), written_between], CALEB)

    assert moved.turned_on == _EARLIER
    assert kint.open_local_store(tmp_path / "kint.db").turned_on == _EARLIER
    assert unread == [written_between["key"]]
