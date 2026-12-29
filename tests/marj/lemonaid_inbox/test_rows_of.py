import pathlib

from marj import lemonaid_inbox


def test_a_file_s_rows_are_those_under_a_lemon_or_none_and_no_other_file_s() -> None:
    path = pathlib.Path("/notes/plan.md")
    channels = [
        "marj:|/notes/plan.md",
        "marj:claude:hilly|/notes/plan.md",
        "marj:|/notes/other.md",
        "marj:|/notes/x|/notes/plan.md",  # the file `/notes/x|/notes/plan.md`'s row
        "claude:hilly",
    ]

    result = lemonaid_inbox.rows_of(path, channels)

    assert result == ["marj:|/notes/plan.md", "marj:claude:hilly|/notes/plan.md"]
