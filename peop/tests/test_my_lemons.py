import concurrent.futures
import os
import typing as ty

import pytest

import peop
from peop import my_lemons

_HILLY: ty.Final = peop.IdentityKey("lemonaid", "HillyHad.review-comments")
_SHADY: ty.Final = peop.IdentityKey("lemonaid", "ShadyLamp.other-work")


def test_with_no_lemon_remembered_none_is_mine(tmp_path) -> None:
    assert my_lemons.remembered(tmp_path / "my-lemons") == frozenset()


def test_every_lemon_that_signs_is_remembered_once(tmp_path) -> None:
    path = tmp_path / "state" / "my-lemons"

    my_lemons.remember(path, _HILLY)
    my_lemons.remember(path, _SHADY)
    my_lemons.remember(path, _HILLY)

    assert my_lemons.remembered(path) == {_HILLY, _SHADY}
    assert [line for line in path.read_text().splitlines() if line] == [
        f'{{"lemon_id": "{_HILLY.id}"}}',
        f'{{"lemon_id": "{_SHADY.id}"}}',
    ]


def test_a_line_that_isn_t_utf_8_costs_the_other_lemons_nothing(tmp_path) -> None:
    path = tmp_path / "my-lemons"
    path.write_bytes(b'\xff\n{"lemon_id": "' + _HILLY.id.encode() + b'"}\n')

    my_lemons.remember(path, _SHADY)

    assert my_lemons.remembered(path) == {_HILLY, _SHADY}


@pytest.mark.parametrize(
    "cut_after", [4, len('\n{"lemon_id": "Alpha.work')], ids=["mid-record", "at another lemon's id"]
)
def test_a_write_cut_short_fails_and_names_no_lemon_even_after_the_next(
    tmp_path, monkeypatch, cut_after
) -> None:
    path = tmp_path / "my-lemons"
    longer, its_prefix = (
        peop.IdentityKey("lemonaid", n) for n in ("Alpha.work-more", "Alpha.work")
    )
    write = os.write
    with monkeypatch.context() as cut_short:
        cut_short.setattr(my_lemons.os, "write", lambda fd, data: write(fd, data[:cut_after]))
        with pytest.raises(OSError, match=f"wrote {cut_after} of"):
            my_lemons.remember(path, longer)
    right_after = my_lemons.remembered(path)

    my_lemons.remember(path, _SHADY)
    after_the_next = my_lemons.remembered(path)
    my_lemons.remember(path, longer)

    assert (right_after, after_the_next) == (frozenset(), {_SHADY})
    assert my_lemons.remembered(path) == {_SHADY, longer}
    assert its_prefix not in my_lemons.remembered(path)


def test_lemons_remembered_at_once_keep_each_other_s(tmp_path) -> None:
    path = tmp_path / "my-lemons"
    lemons = [peop.IdentityKey("lemonaid", f"Lemon{n}.work") for n in range(40)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda lemon: my_lemons.remember(path, lemon), lemons))

    assert my_lemons.remembered(path) == set(lemons)
