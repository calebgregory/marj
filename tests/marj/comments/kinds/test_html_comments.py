import pytest

from marj.comments.kinds import html_comments


@pytest.mark.parametrize("element", ["textarea", "title"])
def test_a_comment_inside_raw_text_counts_as_text_whatever_the_python(element: str) -> None:
    """Some Python versions' HTML parsers report `<!-- -->` in a textarea as a comment; a
    browser shows it as text, and so does the check."""
    parts = html_comments.shown(f"<{element}><!-- x --></{element}>")

    assert ("text", "<!-- x -->") in parts
