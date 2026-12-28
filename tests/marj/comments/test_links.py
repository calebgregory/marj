import pathlib

import pytest

from marj.comments import links


def test_a_link_names_the_file_the_line_and_the_comment() -> None:
    assert links.link(pathlib.Path("/n/plan.md"), 31, "p1a") == "/n/plan.md:31#marj:p1a"


def test_a_link_to_an_orphan_has_no_line() -> None:
    assert links.link(pathlib.Path("/n/plan.md"), None, "p1a") == "/n/plan.md#marj:p1a"


@pytest.mark.parametrize(
    ("target", "parsed"),
    [
        ("/n/plan.md:31#marj:p1a", links.Link(pathlib.Path("/n/plan.md"), 31, "p1a")),
        ("/n/plan.md#marj:p1a", links.Link(pathlib.Path("/n/plan.md"), None, "p1a")),
        ("/my notes/a:b.md:2#marj:x", links.Link(pathlib.Path("/my notes/a:b.md"), 2, "x")),
        ("/n/plan.md:31", None),
        ("https://example.com/#marj", None),
    ],
)
def test_parse_reads_back_what_link_writes_and_nothing_else(target, parsed) -> None:
    assert links.parse(target) == parsed


def test_the_link_under_the_cursor_is_found_in_its_text_or_its_target() -> None:
    line = "- [Peter](</my notes/plan.md:31#marj:p1a>): is [this](https://x) true?"
    peter = links.Link(pathlib.Path("/my notes/plan.md"), 31, "p1a")

    on_text, on_target, elsewhere = (
        links.link_at(line, line.index("Peter")),
        links.link_at(line, line.index("#marj")),
        links.link_at(line, line.index("this")),
    )

    assert (on_text, on_target, elsewhere) == (peter, peter, None)


def test_an_escaped_angle_bracket_in_the_target_is_read_unescaped() -> None:
    line = "- [Peter](</n/a\\>b.md:2#marj:p1a>): hi"

    assert links.link_at(line, 3) == links.Link(pathlib.Path("/n/a>b.md"), 2, "p1a")


def test_a_label_with_escaped_brackets_still_holds_the_cursor() -> None:
    line = "- [Peter \\[guest\\]](</n/plan.md:3#marj:p1a>): hi"

    assert links.link_at(line, line.index("Peter")) == links.Link(
        pathlib.Path("/n/plan.md"), 3, "p1a"
    )


@pytest.mark.parametrize(
    "line",
    [
        "plain text](</n/plan.md:3#marj:p1a>)",  # no label opens it
        "- [a page](<https://example.com/a.md#marj:abc>)",  # a URL, not a file
    ],
)
def test_text_that_isn_t_a_link_to_a_comment_holds_none(line) -> None:
    assert [links.link_at(line, column) for column in range(len(line))] == [None] * len(line)


def test_the_cursor_outside_the_link_finds_none() -> None:
    line = "before [Peter](</n/plan.md:3#marj:p1a>) after"

    assert (links.link_at(line, 0), links.link_at(line, len(line) - 1)) == (None, None)


@pytest.mark.parametrize("name", ["a b.md", "a  b.md"])
def test_a_link_kint_writes_reads_back_to_the_same_file(name) -> None:
    from kint.delivery import unread_file

    path = pathlib.Path("/n") / name
    written = unread_file.render(
        [unread_file.Listed(path, [unread_file.Line(links.link(path, 2, "x"), "P", False, "hi")])]
    ).splitlines()[-1]

    assert links.link_at(written, 3) == links.Link(path, 2, "x")
