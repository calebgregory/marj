import pathlib

from kint.delivery import core

from .shared import keys, listed


def test_a_document_never_shown_is_shown() -> None:
    plan = listed("plan.md", "p1")

    result = core._plan({}, [plan])

    assert result == core._Plan(to_clear=[], to_show=[plan])


def test_a_document_showing_what_it_did_is_left_alone() -> None:
    plan = listed("plan.md", "p1")
    shown = {"plan.md": core._Shown(plan.path, keys(plan))}

    result = core._plan(shown, [plan])

    assert result == core._Plan(to_clear=[], to_show=[])


def test_a_document_whose_unread_messages_changed_is_shown_again() -> None:
    before, now = listed("plan.md", "p1"), listed("plan.md", "p1", "p2")
    shown = {"plan.md": core._Shown(before.path, keys(before))}

    result = core._plan(shown, [now])

    assert result == core._Plan(to_clear=[], to_show=[now])


def test_a_document_shown_that_is_no_longer_listed_is_cleared() -> None:
    gone = pathlib.Path("/notes/gone.md")
    shown = {"gone.md": core._Shown(gone, frozenset({"p1@x"}))}

    result = core._plan(shown, [])

    assert result == core._Plan(to_clear=[("gone.md", gone)], to_show=[])
