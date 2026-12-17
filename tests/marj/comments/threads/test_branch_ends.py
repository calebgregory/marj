import json

import pytest

from marj.comments import parse, threads


def _branch_ends(
    *replies: tuple[str, str, str], resolves: str | None = None
) -> dict[str, list[str]]:
    """By id, for a thread started by Root at second 0; each reply is (id, re, seconds)."""
    records: list[dict[str, str]] = [
        {"id": "Root", "author": "A", "at": "2026-11-19T19:40:00Z", "body": "b"},
        *(
            {"id": id_, "re": re, "author": "A", "at": f"2026-11-19T19:40:{at}Z", "body": "b"}
            for id_, re, at in replies
        ),
    ]
    if resolves:
        records.append({"resolves": resolves, "author": "A", "at": "2026-11-19T19:50:00Z"})
    lines = ["# [marj:Root]", "x = 1", "", "# [marj:threads]"]
    lines += [f"# {json.dumps(record)}" for record in records]
    [thread] = threads.threads(parse.parse("\n".join(lines) + "\n", "python"))
    return threads.branch_ends(thread.root)


def test_a_chain_has_one_end_its_last_comment() -> None:
    ends = _branch_ends(("One", "Root", "01"), ("Two", "One", "02"))

    assert ends == {"Root": ["Two"], "One": ["Two"], "Two": ["Two"]}


def test_each_branch_has_its_own_end_and_above_them_are_all_of_them() -> None:
    ends = _branch_ends(
        ("One", "Root", "01"), ("Two", "Root", "02"), ("OneB", "One", "03"), ("TwoB", "Two", "04")
    )

    assert ends == {
        "Root": ["TwoB", "OneB"],
        "One": ["OneB"],
        "OneB": ["OneB"],
        "Two": ["TwoB"],
        "TwoB": ["TwoB"],
    }


@pytest.mark.parametrize(
    ("one_at", "two_at", "expected"),
    [
        pytest.param("01", "01.500000", ["Two", "One"], id="a fraction of a second later"),
        pytest.param("01.500000", "01", ["One", "Two"], id="a fraction of a second earlier"),
        pytest.param("01", "01", ["Two", "One"], id="the same time, later in the file"),
    ],
)
def test_newest_first_is_by_time_not_spelling(
    one_at: str, two_at: str, expected: list[str]
) -> None:
    ends = _branch_ends(("One", "Root", one_at), ("Two", "Root", two_at))

    assert ends["Root"] == expected


def test_a_resolved_exchange_is_passed_over_from_above_and_continued_from_inside() -> None:
    ends = _branch_ends(
        ("Open", "Root", "01"), ("Over", "Root", "02"), ("OverB", "Over", "03"), resolves="Over"
    )

    assert ends == {"Root": ["Open"], "Open": ["Open"], "Over": ["OverB"], "OverB": ["OverB"]}


def test_an_open_comment_with_only_resolved_replies_is_its_own_end() -> None:
    ends = _branch_ends(("Over", "Root", "01"), resolves="Over")

    assert ends["Root"] == ["Root"]
