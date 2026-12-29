import json

from marj import lemonaid_inbox
from marj.comments import parse

from .shared import PATH


def _record(**fields: str) -> str:
    return json.dumps(fields)


_NOTE = "# Plan\n\nScale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n" + "\n".join([
    _record(id="k7q", author="Caleb", at="2026-12-16T10:00:00Z", body="grams?"),
    _record(id="h1", re="k7q", author="Hilly", at="2026-12-16T10:01:00Z", body="yes", by="lemon"),
    _record(kind="resolution", resolves="k7q", author="Hilly", at="2026-12-16T10:02:00Z", by="lemon"),
]) + "\n-->\n"  # fmt: skip
_ROW = lemonaid_inbox.row_channel(PATH, "claude:hilly")


def test_a_resolution_the_row_showed_last_opens_at_the_comment_it_resolves() -> None:
    lemonaid_inbox._save(
        lemonaid_inbox.State(
            {
                str(PATH): {
                    _ROW: ["h1@2026-12-16T10:01:00Z", "resolution:k7q@2026-12-16T10:02:00Z:Hilly"]
                }
            },
            {},
        )
    )

    result = lemonaid_inbox.newest_shown(PATH, "claude:hilly", parse.parse(_NOTE, "markdown"))

    assert result == "k7q"


def test_a_row_whose_comments_are_gone_or_never_shown_has_none() -> None:
    lemonaid_inbox._save(
        lemonaid_inbox.State({str(PATH): {_ROW: ["gone@2026-12-16T09:00:00Z"]}}, {})
    )
    doc = parse.parse(_NOTE, "markdown")

    assert lemonaid_inbox.newest_shown(PATH, "claude:hilly", doc) is None
    assert lemonaid_inbox.newest_shown(PATH, "claude:other", doc) is None
