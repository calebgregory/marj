"""marj keeps its own copy of lemonaid's signature rules, since it imports nothing from
lemonaid; this test, which may read both, holds the copies together."""

import pytest
from lemonaid.watch import signature as lemonaids

from marj import signature as marjs


def test_the_roles_are_the_same() -> None:
    assert marjs.ROLE_NAMES == lemonaids.ROLE_NAMES


@pytest.mark.parametrize(
    "names",
    [
        ["SleepRib (Author)"],
        ["Sleep Rib (Reviewer)"],
        ["Author (SleepRib)"],
        ["caleb.gregory", "Caleb Gregory"],
        ["Hilly Had (Lead)", "FilmyBoy (Parent)"],
    ],
)
def test_the_spellings_are_the_same(names: list[str]) -> None:
    assert marjs.forms(names) == lemonaids.forms(names)
    assert [marjs.parse(n) for n in names] == [lemonaids.parse(n) for n in names]
