from marj.comments import parse
from marj.lsp import following

_NOTE = (
    "# Plan\n\nScale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n"
    '{"id": "k7q", "author": "Caleb", "at": "2026-12-16T10:00:00Z", "body": "grams?"}\n'
    '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}\n'
    '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "and"}\n'
    "-->\n"
)


def test_a_reply_lands_on_the_comment_it_replies_to() -> None:
    doc = parse.parse(_NOTE, "markdown")

    result = following.landing(doc, "p1b")

    assert result == following.Landing(_NOTE.index("the flour"), "k7q", "p1a")


def test_a_thread_s_first_comment_lands_in_the_file_at_the_anchor() -> None:
    doc = parse.parse(_NOTE, "markdown")

    result = following.landing(doc, "k7q")

    assert result == following.Landing(_NOTE.index("the flour"), "k7q", None)


def test_an_orphan_has_no_anchor_to_land_on() -> None:
    orphaned = _NOTE.replace("<!--[marj:k7q]-->", "").replace("<!--[/marj:k7q]-->", "")
    doc = parse.parse(orphaned, "markdown")

    result = following.landing(doc, "p1a")

    assert result == following.Landing(None, "k7q", "k7q")


def test_a_comment_that_is_gone_lands_nowhere() -> None:
    assert following.landing(parse.parse(_NOTE, "markdown"), "zzz") is None
