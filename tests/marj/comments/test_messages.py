import kint
import pytest

from marj.comments import messages

_NOTE = (
    "We drop <!--[marj:k7q]-->the café row<!--[/marj:k7q]--> here.\n"
    "\n<!-- [marj:threads]\n"
    '{"kind": "identity", "key": "relay:u1", "name": "Sam", "email": "sam@example.com", "at": "2026-12-22T10:00:00Z"}\n'
    '{"kind": "comment", "id": "k7q", "author": "Sam", "who": "relay:u1", "at": "2026-12-22T10:00:00Z", "body": "why?"}\n'
    '{"kind": "comment", "id": "a1b", "re": "k7q", "span": [0, 3], "author": "Pip (Author)", "at": "2026-12-22T10:01:00Z", "body": "because", "by": "lemon"}\n'
    '{"kind": "resolution", "resolves": "k7q", "author": "Sam", "who": "relay:u1", "at": "2026-12-22T10:02:00Z"}\n'
    "-->\n"
)


def test_comments_and_resolutions_become_messages_with_their_authors_identity_and_email() -> None:
    result = messages.read(_NOTE, "markdown")

    sam = kint.Author(name="Sam", identity="relay:u1", email="sam@example.com")
    assert result["messages"] == [
        kint.Message(
            key="k7q@2026-12-22T10:00:00Z",
            kind="comment",
            thread="k7q",
            author=sam,
            by_lemon=False,
            at="2026-12-22T10:00:00Z",
            body="why?",
            resolved=True,
        ),
        kint.Message(
            key="a1b@2026-12-22T10:01:00Z",
            kind="comment",
            thread="k7q",
            author=kint.Author(name="Pip (Author)"),
            by_lemon=True,
            at="2026-12-22T10:01:00Z",
            body="because",
            resolved=True,
        ),
        kint.Message(
            key="resolution:k7q@2026-12-22T10:02:00Z:relay:u1",
            kind="resolution",
            thread="k7q",
            author=sam,
            by_lemon=False,
            at="2026-12-22T10:02:00Z",
            body="",
            resolved=True,
        ),
    ]


def test_the_text_comes_without_comments_and_the_anchor_counts_its_bytes() -> None:
    result = messages.read(_NOTE, "markdown")

    text = result["text"].encode("utf-8")
    [thread] = result["threads"]
    assert result["text"] == "We drop the café row here.\n"
    assert text[thread["anchor"]["start"] : thread["anchor"]["end"]].decode() == "the café row"
    assert thread["comments"] == [
        messages.Place(key="k7q@2026-12-22T10:00:00Z", re=None, span=None, depth=0),
        messages.Place(key="a1b@2026-12-22T10:01:00Z", re="k7q", span=[0, 3], depth=1),
    ]


def test_a_thread_whose_anchor_is_gone_has_no_anchor() -> None:
    orphaned = _NOTE.replace("<!--[marj:k7q]-->", "").replace("<!--[/marj:k7q]-->", "")

    result = messages.read(orphaned, "markdown")

    assert result["threads"][0]["anchor"] is None
    assert result["text"] == "We drop the café row here.\n"


@pytest.mark.parametrize(
    "spoiled",
    [
        # two opening markers, which `strip` refuses: a reader still sees neither
        "<!--[marj:k7q]-->We drop <!--[marj:k7q]-->the café row<!--[/marj:k7q]--> here.\n",
        # a section with no closing `-->`, which runs to the end of the file
        "We drop <!--[marj:k7q]-->the café row<!--[/marj:k7q]--> here.\n",
    ],
)
def test_the_text_never_shows_a_marker_or_the_section_even_where_strip_would_refuse(
    spoiled: str,
) -> None:
    rest = _NOTE[_NOTE.index("\n<!-- [marj:threads]") :]
    text = spoiled + rest if spoiled.startswith("<!--") else spoiled + rest.removesuffix("-->\n")

    result = messages.read(text, "markdown")

    assert "marj:" not in result["text"]
    assert "sam@example.com" not in result["text"]


def test_a_record_a_later_marj_wrote_is_left_out() -> None:
    later = '{"kind": "poll", "title": "Lunch?", "at": "2026-12-22T10:03:00Z"}\n'
    text = _NOTE.replace("-->\n", later + "-->\n")

    result = messages.read(text, "markdown")

    assert [m["key"] for m in result["messages"]] == [
        m["key"] for m in messages.read(_NOTE, "markdown")["messages"]
    ]
    assert "Lunch" not in result["text"]


def _section() -> str:
    return _NOTE[_NOTE.index("<!-- [marj:threads]") :]


@pytest.mark.parametrize(
    "spoiled",
    [
        # a second copy of the section, of which marj reads only the last
        _NOTE.replace("\n<!-- [marj:threads]", "\n" + _section() + "\n<!-- [marj:threads]", 1),
        # an unclosed fence above the section, which hides it in code
        _NOTE.replace("\n<!-- [marj:threads]", "\n~~~\n<!-- [marj:threads]", 1),
        # a header marj doesn't read as one
        _NOTE.replace("[marj:threads]", "[marj:threads] ", 1),
        # a section closed before its identity record
        _NOTE.replace("[marj:threads]\n", "[marj:threads]\n-->\n", 1),
        # records with no header at all
        _NOTE.replace("<!-- [marj:threads]\n", "", 1).replace("-->\n", ""),
        # an unclosed fence, then a section holding only its identity record, closed on
        # the record's own line
        _NOTE[: _NOTE.index("\n<!-- [marj:threads]")]
        + "\n~~~\n"
        + _section()[: _section().index("\n", _section().index("sam@"))]
        + "-->\n",
        # the same, cut short just after the address
        _NOTE[: _NOTE.index("\n<!-- [marj:threads]")]
        + "\n~~~\n"
        + _section()[: _section().index("sam@example.com") + len("sam@example.com")],
        # an identity record whose name holds a character some readers break lines at
        _NOTE.replace("\n<!-- [marj:threads]", "\n~~~\n<!-- [marj:threads]", 1).replace(
            '"name": "Sam"', '"name": "Sam\u0085B"'
        ),
    ],
)
def test_markup_marj_can_t_place_never_reaches_the_text_and_no_comments_are_shown(
    spoiled: str,
) -> None:
    result = messages.read(spoiled, "markdown")

    assert "sam@example.com" not in result["text"]
    assert '"kind": "' not in result["text"]
    assert result["messages"] == [] and result["threads"] == []
    assert "couldn't place" in result["errors"][-1]


def test_every_marker_goes_even_one_whose_thread_a_later_marj_wrote() -> None:
    text = "One <!--[marj:x1y]-->two<!--[/marj:x1y]-->.\n\n<!-- [marj:threads]\n" + (
        '{"kind": "comment", "v": 3, "id": "x1y", "author": "A"}\n-->\n'
    )

    result = messages.read(text, "markdown")

    assert result["text"] == "One two.\n"


def test_a_marker_shown_as_an_example_in_code_stays() -> None:
    text = "Write `<!--[marj:k7q]-->` around it.\n\n" + _section()

    result = messages.read(text, "markdown")

    assert result["text"] == "Write `<!--[marj:k7q]-->` around it.\n"


def test_a_resolution_s_key_is_its_own_beside_the_comment_and_another_s_in_one_second() -> None:
    same_second = _NOTE.replace("10:02:00Z", "10:00:00Z")
    peter = '{"kind": "resolution", "resolves": "k7q", "author": "Peter", "at": "2026-12-22T10:00:00Z"}\n'
    text = same_second.replace("-->\n", peter + peter + "-->\n")

    keys = [m["key"] for m in messages.read(text, "markdown")["messages"]]

    assert keys == [
        "k7q@2026-12-22T10:00:00Z",
        "a1b@2026-12-22T10:01:00Z",
        "resolution:k7q@2026-12-22T10:00:00Z:relay:u1",
        "resolution:k7q@2026-12-22T10:00:00Z:Peter",
    ]


def test_ordinary_json_in_a_note_is_left_alone() -> None:
    text = '```json\n{"kind": "fruit", "key": "apple"}\n```\n\n' + _NOTE

    result = messages.read(text, "markdown")

    assert result["text"].startswith('```json\n{"kind": "fruit", "key": "apple"}\n```\n')
    assert len(result["messages"]) == 3


def test_prose_that_quotes_a_record_s_fields_is_left_alone() -> None:
    prose = 'A resolution uses `"kind": "resolution"` in the file.\n\n'
    table = '| Resolution | `"kind": "resolution"`, `resolves`, `author`, `at` |\n\n'

    result = messages.read(prose + table + _NOTE, "markdown")

    assert result["text"].startswith(prose + table)
    assert len(result["messages"]) == 3


def test_a_message_lists_each_identity_its_comment_mentions_once() -> None:
    mentioning = _NOTE.replace(
        '"body": "why?"}',
        '"body": "@pat @sam @Sam", "mentions":'
        ' {"sam": "relay:u9", "Sam": "relay:u9", "pat": "relay:u7"}}',
    )

    first, reply, resolution = messages.read(mentioning, "markdown")["messages"]

    assert first["mentions"] == ["relay:u7", "relay:u9"]
    assert "mentions" not in reply and "mentions" not in resolution
