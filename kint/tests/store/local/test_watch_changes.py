import pathlib

import kint

from ...shared import CALEB, TURNED_ON, calebs_comment, message


def test_a_change_another_caller_commits_is_seen_once(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    kint.list_unread(store, "plan.md", [calebs_comment(), reply], CALEB)
    changes = kint.watch_changes(store)

    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)

    assert (changes.changed(), changes.changed()) == (True, False)
    changes.close()


def test_nothing_changed_when_no_one_committed(tmp_path: pathlib.Path) -> None:
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    changes = kint.watch_changes(store)

    assert changes.changed() is False
    changes.close()


def test_asking_again_with_nothing_new_commits_no_change(tmp_path: pathlib.Path) -> None:
    """Callers that ask again on a change must not wake each other: recording messages the
    store has, marking read what is read and told what is told commit nothing."""
    store = kint.open_local_store(tmp_path / "kint.db", turned_on=TURNED_ON)
    reply = message(thread="c01")
    messages = [calebs_comment(), reply]
    kint.list_unread(store, "plan.md", messages, CALEB)
    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)
    kint.mark_as_told(store, "plan.md", [reply["key"]])
    changes = kint.watch_changes(store)

    kint.list_unread(store, "plan.md", messages, CALEB)
    kint.mark_as_read(store, "plan.md", [reply["key"]], CALEB)
    kint.mark_as_told(store, "plan.md", [reply["key"]])
    kint.import_unread(store, "plan.md", messages)
    kint.open_local_store(tmp_path / "kint.db")

    assert changes.changed() is False
    changes.close()
