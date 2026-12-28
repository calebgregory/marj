import kint
from kint.delivery import core

from .shared import keys, listed


def _untold(document: core._Listed) -> list[kint.Untold]:
    return [
        kint.Untold(document.document_key, "comment", key, ("takes_part",))
        for key in sorted(keys(document))
    ]


def test_each_listed_document_every_delivery_showed_is_told() -> None:
    plan, other = listed("plan.md", "p1"), listed("other.md", "p2")

    result = core._told([plan, other], [*_untold(plan), *_untold(other)], set())

    assert result == {"plan.md": set(keys(plan)), "other.md": set(keys(other))}


def test_a_document_a_delivery_failed_isn_t_told() -> None:
    plan, other = listed("plan.md", "p1"), listed("other.md", "p2")

    result = core._told([plan, other], [*_untold(plan), *_untold(other)], {"plan.md"})

    assert result == {"other.md": set(keys(other))}


def test_a_document_that_isn_t_listed_isn_t_told() -> None:
    """Its file is gone, so no delivery showed it."""
    gone = listed("gone.md", "p1")

    result = core._told([], _untold(gone), set())

    assert result == {}


def test_only_untold_keys_still_unread_are_told() -> None:
    plan = listed("plan.md", "p1")
    read_since = kint.Untold("plan.md", "comment", "p9@x", ("takes_part",))

    result = core._told([plan], [*_untold(plan), read_since], set())

    assert result == {"plan.md": set(keys(plan))}
