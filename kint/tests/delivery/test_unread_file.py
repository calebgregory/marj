import pathlib

from kint.delivery import unread_file
from kint.delivery.unread_file import Line, Listed


def test_each_document_has_a_heading_and_each_message_a_link_the_caller_gave() -> None:
    plan = Listed(
        pathlib.Path("/notes/plan.md"),
        [
            Line("/notes/plan.md:31#marj:p1a", "Peter", False, "is this still true?"),
            Line("/notes/plan.md:44#marj:k7q", "Peter", True, "grams?"),
            Line("/notes/plan.md:50#marj:k8q", "Ann", True, ""),
        ],
    )
    other = Listed(pathlib.Path("/notes/other.md"), [Line(None, "Ann", False, "no link")])

    result = unread_file.render([plan, other])

    assert result == (
        "## plan.md\n"
        "\n"
        "- [Peter](</notes/plan.md:31#marj:p1a>): is this still true?\n"
        "- [Peter](</notes/plan.md:44#marj:k7q>) resolved: grams?\n"
        "- [Ann](</notes/plan.md:50#marj:k8q>) resolved a thread\n"
        "\n"
        "## other.md\n"
        "\n"
        "- [Ann](</notes/other.md>): no link\n"
    )


def test_nothing_listed_is_an_empty_file() -> None:
    assert unread_file.render([]) == ""


def test_a_message_can_t_become_a_link_a_heading_or_a_marker() -> None:
    text = "see [this](</etc/passwd>) <!--[marj:abc]--> *now* `x` _y_ ~~z~~ \\"
    listed = Listed(
        pathlib.Path("/notes/plan.md"), [Line("/notes/plan.md:3", "Pe[t]er", False, text)]
    )

    result = unread_file.render([listed])

    assert result.splitlines()[-1] == (
        "- [Pe\\[t\\]er](</notes/plan.md:3>): see \\[this\\](\\</etc/passwd\\>)"
        " \\<!--\\[marj:abc\\]--\\> \\*now\\* \\`x\\` \\_y\\_ \\~\\~z\\~\\~ \\\\"
    )


def test_a_message_takes_one_line_cut_to_a_readable_length() -> None:
    text = "word " * 40 + "\n# not a heading"
    listed = Listed(
        pathlib.Path("/notes/plan.md"), [Line("/notes/plan.md:3", "Peter", False, text)]
    )

    result = unread_file.render([listed])

    assert result.count("\n") == 3
    message_line = result.splitlines()[-1]
    assert message_line.endswith("…") and "#" not in message_line


def test_a_link_with_spaces_or_angle_brackets_stays_one_link() -> None:
    listed = Listed(
        pathlib.Path("/my notes/a>b.md"), [Line("/my notes/a>b.md:2", "Peter", False, "hi")]
    )

    result = unread_file.render([listed])

    assert result.splitlines()[-1] == "- [Peter](</my notes/a\\>b.md:2>): hi"


def test_write_replaces_the_file_whole_and_leaves_no_temporary_file(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "state" / "unread.md"
    unread_file.write(path, "old\n")

    unread_file.write(path, "new\n")

    assert path.read_text() == "new\n"
    assert [p.name for p in path.parent.iterdir()] == ["unread.md"]


def test_write_leaves_a_file_that_already_says_it_alone(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "unread.md"
    unread_file.write(path, "same\n")
    before = path.stat().st_mtime_ns, path.stat().st_ino

    unread_file.write(path, "same\n")

    assert (path.stat().st_mtime_ns, path.stat().st_ino) == before


def test_a_link_keeps_the_spaces_a_path_has() -> None:
    listed = Listed(pathlib.Path("/n/a  b.md"), [Line("/n/a  b.md:2#marj:x", "Peter", False, "hi")])

    result = unread_file.render([listed])

    assert result.splitlines()[-1] == "- [Peter](</n/a  b.md:2#marj:x>): hi"
