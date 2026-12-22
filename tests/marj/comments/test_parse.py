import json
import textwrap

import pytest

from marj.comments import model, parse, records

_AT = "2026-11-19T19:40:00Z"
_LINE_SEPARATOR = chr(0x2028)
_BACKTICK = chr(0x60)


def _record(comment_id: str, body: str = "why?", **fields: str) -> str:
    extra = "".join(f', "{k}": "{v}"' for k, v in fields.items())
    return f'{{"id": "{comment_id}"{extra}, "author": "caleb.gregory", "at": "{_AT}", "body": "{body}"}}'


def test_a_python_range_anchor_covers_the_lines_between_its_markers() -> None:
    text = textwrap.dedent(
        f"""\
        def f():
            # [marj:SleepRib]
            x = 1
            return x
            # [/marj:SleepRib]

        # [marj:threads]
        # {_record("SleepRib")}
        """
    )
    opening = (text.index("    # [marj:SleepRib]"), text.index("    x = 1"))
    closing = (text.index("    # [/marj:SleepRib]"), text.index("\n# [marj:threads]"))

    result = parse.parse(text, "python")

    assert result == model.Document(
        kind="python",
        markers=(
            model.Marker("SleepRib", closing=False, carrier=opening),
            model.Marker("SleepRib", closing=True, carrier=closing),
        ),
        anchors=(
            model.Anchor(
                "SleepRib", start=opening[1], end=closing[0], opening=opening, closing=closing
            ),
        ),
        comments=(
            model.Comment(
                id="SleepRib",
                author="caleb.gregory",
                at=_AT,
                body="why?",
                offset=text.index('# {"id"'),
            ),
        ),
        resolutions=(),
        errors=(),
        section=model.Section(
            start=text.index("\n# [marj:threads]"), insert_at=len(text), end=len(text), closed=True
        ),
        newline="\n",
        unclosed_string=None,
    )
    assert text[opening[1] : closing[0]] == "    x = 1\n    return x\n"


def test_a_python_point_anchor_covers_the_next_line() -> None:
    text = f"# [marj:TinOwl]\nx = 1\ny = 2\n\n# [marj:threads]\n# {_record('TinOwl')}\n"

    result = parse.parse(text, "python")

    anchor = result.anchors[0]
    assert (text[anchor.start : anchor.end], anchor.closing, result.errors) == ("x = 1", None, ())


def test_markdown_anchors_sit_inline_in_html_comments() -> None:
    text = textwrap.dedent(
        f"""\
        We <!--[marj:SleepRib]-->drop the row<!--[/marj:SleepRib]--> here.<!--[marj:TinOwl]-->

        <!-- [marj:threads]
        {_record("SleepRib")}
        {_record("TinOwl")}
        -->
        """
    )

    result = parse.parse(text, "markdown")

    spans = [(a.id, text[a.start : a.end]) for a in result.anchors]
    assert (spans, result.errors) == ([("SleepRib", "drop the row"), ("TinOwl", "")], ())
    assert [c.id for c in result.comments] == ["SleepRib", "TinOwl"]


def test_markdown_markers_spelled_for_their_own_lines_wrap_paragraphs() -> None:
    text = f"<!--[marj:K7]:-->\nOne.\n\nTwo.\n<!--[/marj:K7]:-->\nAfter.\n\n<!-- [marj:threads]\n{_record('K7')}\n-->\n"

    result = parse.parse(text, "markdown")

    anchor = result.anchors[0]
    assert (text[anchor.start : anchor.end], result.errors) == ("One.\n\nTwo.\n", ())


def test_markdown_markers_inside_code_are_examples_not_markers() -> None:
    text = textwrap.dedent(
        """\
        Write `<!--[marj:k7]-->` around a phrase.

        ```markdown
        <!-- [marj:threads]
        {"id": "k7"}
        -->
        ```
        """
    )

    result = parse.parse(text, "markdown")

    assert (result.markers, result.comments, result.errors, result.section) == ((), (), (), None)


def test_python_markers_inside_a_string_are_text() -> None:
    text = 'DOC = """\n# [marj:K7]\n# [marj:threads]\n"""\nprint(DOC)\n'

    result = parse.parse(text, "python")

    assert (result.markers, result.section, result.errors) == ((), None, ())


def test_a_markdown_backtick_in_a_record_can_t_hide_the_section() -> None:
    body = f"Try {_BACKTICK}len{_BACKTICK}."
    text = (
        f"Use {_BACKTICK} <!--[marj:K7]-->here.\n\n<!-- [marj:threads]\n"
        f'{{"id": "K7", "author": "a", "at": "{_AT}", "body": "{body}"}}\n-->\n'
    )

    result = parse.parse(text, "markdown")

    assert ([c.body for c in result.comments], result.errors) == ([body], ())


def test_crlf_files_parse_like_lf_files() -> None:
    python = f"# [marj:K7]\nx = 1\n# [/marj:K7]\n\n# [marj:threads]\n# {_record('K7')}\n"
    markdown = f"<!--[marj:K7]-->x<!--[/marj:K7]-->\n\n<!-- [marj:threads]\n{_record('K7')}\n-->\n"

    results = [
        parse.parse(python.replace("\n", "\r\n"), "python"),
        parse.parse(markdown.replace("\n", "\r\n"), "markdown"),
    ]

    assert [(len(r.anchors), len(r.comments), r.errors, r.newline) for r in results] == [
        (1, 1, (), "\r\n"),
        (1, 1, (), "\r\n"),
    ]
    python_anchor = results[0].anchors[0]
    assert python.replace("\n", "\r\n")[python_anchor.start : python_anchor.end] == "x = 1\r\n"


def test_a_line_separator_inside_a_record_does_not_split_it() -> None:
    text = (
        "# [marj:K7]\nx = 1\n\n# [marj:threads]\n"
        f'# {{"id": "K7", "author": "a", "at": "{_AT}", "body": "a{_LINE_SEPARATOR}b"}}\n'
    )

    result = parse.parse(text, "python")

    assert ([c.body for c in result.comments], result.errors) == ([f"a{_LINE_SEPARATOR}b"], ())


def test_markdown_bodies_may_escape_angle_brackets() -> None:
    escaped = "\\" + "u003e"
    text = (
        "<!--[marj:K7]-->\n\n<!-- [marj:threads]\n"
        f'{{"id": "K7", "author": "a", "at": "{_AT}", "body": "a --{escaped} b"}}\n-->\n'
    )

    result = parse.parse(text, "markdown")

    assert result.comments[0].body == "a --> b"


def test_unknown_fields_are_kept_apart() -> None:
    text = f'# [marj:threads]\n# {{"id": "K7", "author": "a", "at": "{_AT}", "body": "b", "mood": "curious"}}\n'

    result = parse.parse(text, "python")

    assert result.comments[0].extra == {"mood": "curious"}


def test_a_reply_and_a_resolution_are_read_from_their_fields() -> None:
    text = (
        "# [marj:K7]\nx = 1\n\n# [marj:threads]\n"
        f"# {_record('K7')}\n"
        f'# {{"id": "M2", "re": "K7", "span": [0, 3], "author": "BraveFig", "at": "{_AT}", "body": "b"}}\n'
        f'# {{"resolves": "M2", "author": "caleb.gregory", "at": "{_AT}"}}\n'
    )

    result = parse.parse(text, "python")

    assert (result.comments[1].re, result.comments[1].span, result.errors) == ("K7", (0, 3), ())
    assert result.resolutions == (
        model.Resolution(
            resolves="M2", author="caleb.gregory", at=_AT, offset=text.index('# {"resolves"')
        ),
    )


@pytest.mark.parametrize(
    "records, message",
    [
        (["not json"], "a record is not JSON: Expecting value"),
        (['["a list"]'], "a record is not a JSON object"),
        ([f'{{"id": "K7", "at": "{_AT}", "body": "b"}}'], "a record has no author"),
        (
            ['{"id": "K7", "author": "a", "at": "yesterday", "body": "b"}'],
            "a record's `at` is not an ISO 8601 time in UTC",
        ),
        (
            ['{"id": "K7", "author": "a", "at": "2026-11-19", "body": "b"}'],
            "a record's `at` is not an ISO 8601 time in UTC",
        ),
        (
            ['{"id": "K7", "author": "a", "at": "2026-11-19T14:40:00-05:00", "body": "b"}'],
            "a record's `at` is not an ISO 8601 time in UTC",
        ),
        ([f'{{"id": "K7", "author": "a", "at": "{_AT}"}}'], "comment K7 has no body"),
        ([_record("K7"), _record("K7")], "comment id K7 is used twice"),
        ([_record("K7"), _record("M2", re="Gone")], "comment M2 answers Gone, which doesn't exist"),
        (
            [
                _record("K7"),
                f'{{"id": "M2", "re": "K7", "span": [0, 99], "author": "a", "at": "{_AT}", "body": "b"}}',
            ],
            "comment M2's span runs past the end of K7",
        ),
        (
            [
                _record("K7"),
                f'{{"id": "M2", "span": [0, 1], "author": "a", "at": "{_AT}", "body": "b"}}',
            ],
            "comment M2 has a `span` but answers no comment",
        ),
        (
            [_record("K7"), f'{{"resolves": "Gone", "author": "a", "at": "{_AT}"}}'],
            "a resolution names Gone, which doesn't exist",
        ),
        (
            [_record("K7"), _record("A1", re="B2"), _record("B2", re="A1")],
            "comment A1 is not part of any thread",
        ),
    ],
)
def test_a_bad_record_is_reported_and_the_rest_still_read(records: list[str], message: str) -> None:
    text = "# [marj:K7]\nx = 1\n\n# [marj:threads]\n" + "".join(f"# {r}\n" for r in records)

    result = parse.parse(text, "python")

    assert message in [e.message for e in result.errors]
    assert result.anchors[0].id == "K7"


@pytest.mark.parametrize(
    "body, message",
    [
        ("# [marj:K7]\n# [marj:K7]\nx\n# [/marj:K7]\n", "anchor K7 opens twice"),
        ("# [/marj:K7]\nx\n# [marj:K7]\n", "anchor K7 closes before it opens"),
        ("# [marj:K7]\nx\n# [/marj:K7]\n# [/marj:K7]\n", "anchor K7 is closed twice"),
        ("# [marj:K7]\nx\n# [marj:Lost]\ny\n", "anchor Lost has no comment"),
    ],
)
def test_a_bad_anchor_is_reported(body: str, message: str) -> None:
    text = f"{body}\n# [marj:threads]\n# {_record('K7')}\n"

    result = parse.parse(text, "python")

    assert message in [e.message for e in result.errors]


def test_a_threads_marker_in_the_body_is_not_a_marker() -> None:
    text = f"    # [marj:threads]\n# [marj:K7]\nx\n\n# [marj:threads]\n# {_record('K7')}\n"

    result = parse.parse(text, "python")

    assert ([m.id for m in result.markers], result.errors) == (["K7"], ())


def test_text_after_a_markdown_threads_section_is_reported() -> None:
    text = f"<!--[marj:K7]-->\n\n<!-- [marj:threads]\n{_record('K7')}\n-->\nmore prose\n"

    result = parse.parse(text, "markdown")

    assert [e.message for e in result.errors] == ["text follows the threads section"]
    assert result.section is not None
    assert text[result.section.end :] == "more prose\n"


def test_a_markdown_threads_section_without_its_closing_runs_to_the_end() -> None:
    text = f"<!--[marj:K7]-->\n\n<!-- [marj:threads]\n{_record('K7')}\n"

    result = parse.parse(text, "markdown")

    assert [e.message for e in result.errors] == ["the threads section has no closing -->"]
    assert [c.id for c in result.comments] == ["K7"]


def test_a_closing_fence_longer_than_the_opening_one_closes_it() -> None:
    text = f"```py\nx\n````\n<!--[marj:K7]-->after\n\n<!-- [marj:threads]\n{_record('K7')}\n-->\n"

    result = parse.parse(text, "markdown")

    assert ([a.id for a in result.anchors], [c.id for c in result.comments], result.errors) == (
        ["K7"],
        ["K7"],
        (),
    )


def test_an_unclosed_python_string_is_reported() -> None:
    text = 'x = 1\ny = """\nstill typing\n'

    result = parse.parse(text, "python")

    assert [e.message for e in result.errors] == ["a string starts here and is never closed"]
    assert result.unclosed_string is not None
    assert text[result.unclosed_string :].lstrip().startswith('"""')


def test_markers_alone_and_adjacent_never_make_a_backwards_anchor() -> None:
    text = "# [marj:A]\n# [/marj:A]"

    result = parse.parse(text, "python")

    assert [(a.start, a.end) for a in result.anchors] == [(11, 11)]


def test_a_record_past_the_decoder_s_limits_is_an_error() -> None:
    extra = "9" * 4301  # past the default limit on digits in an integer
    text = (
        "# [marj:K7]\nx = 1\n\n# [marj:threads]\n"
        f"# {_record('K7')}\n"
        f'# {{"id": "M2", "re": "K7", "author": "a", "at": "{_AT}", "body": "b", "big": {extra}}}\n'
    )

    result = parse.parse(text, "python")

    assert [e.message for e in result.errors] == ["a record is too large to read"]
    assert [c.id for c in result.comments] == ["K7"]


def test_a_record_nested_past_the_decoder_s_depth_is_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """How deep the decoder can nest depends on the Python and its stack, so the test makes
    it fail where a real one would, on the deep record."""
    decode = json.loads

    def decode_until_too_deep(text: str) -> object:
        if '"deep"' in text:
            raise RecursionError("maximum recursion depth exceeded")
        return decode(text)

    monkeypatch.setattr(records.json, "loads", decode_until_too_deep)
    text = (
        "# [marj:K7]\nx = 1\n\n# [marj:threads]\n"
        f"# {_record('K7')}\n"
        f'# {{"id": "M2", "re": "K7", "author": "a", "at": "{_AT}", "body": "b", "deep": [[]]}}\n'
    )

    result = parse.parse(text, "python")

    assert [e.message for e in result.errors] == ["a record is too large to read"]
    assert [c.id for c in result.comments] == ["K7"]


def test_a_file_with_bare_cr_line_endings_parses_without_error() -> None:
    record = '# {"id": "Ghost", "author": "Sam", "at": "2026-11-19T19:40:00Z", "body": "boo"}'

    doc = parse.parse(f"x = (1,\r2)\r# [marj:threads]\r{record}\r", "python")

    assert doc.section is None


def test_a_record_with_an_escaped_surrogate_is_a_record_error() -> None:
    record = '# {"id": "Odd", "author": "Sam", "at": "2026-11-19T19:40:00Z", "body": "\\ud800"}'

    doc = parse.parse(f"x = 1\n\n# [marj:threads]\n{record}\n", "python")

    assert doc.comments == ()
    assert [e.kind for e in doc.errors] == ["record"]


def test_a_record_nested_near_the_recursion_limit_leaves_the_others_readable() -> None:
    """Whether the decoder itself manages this depth depends on the Python and the stack
    already in use; either way the parse returns, and the healthy record comes through."""
    deep = "[" * 991 + "0" + "]" * 991
    records = [
        '# {"id": "Deep", "author": "Sam", "at": "2026-11-19T19:40:00Z", "body": "hi",'
        f' "extra": {deep}}}',
        '# {"id": "Fine", "author": "Sam", "at": "2026-11-19T19:40:00Z", "body": "hi"}',
    ]

    doc = parse.parse("x = 1\n\n# [marj:threads]\n" + "\n".join(records) + "\n", "python")

    assert "Fine" in [c.id for c in doc.comments]


@pytest.mark.parametrize(
    "marked",
    [
        "We <!--[marj:k7q]-->drop<!--[/marj:k7q]--> it.",
        "We <!-- [marj:k7q] -->drop<!-- [/marj:k7q] --> it.",
        "We <!--\t[marj:k7q]\t-->drop<!--[/marj:k7q]   --> it.",
        "We <!-- [lma:k7q] -->drop<!-- [/lma:k7q] --> it.",
        "We <!--[lma:k7q]-->drop<!--[/lma:k7q]--> it.",
    ],
)
def test_a_markdown_marker_reads_with_either_key_and_with_or_without_spaces(marked: str) -> None:
    text = f"{marked}\n\n<!-- [marj:threads]\n{_record('k7q')}\n-->\n"

    result = parse.parse(text, "markdown")

    anchor = result.anchor("k7q")
    assert anchor is not None and text[anchor.start : anchor.end] == "drop"
    assert result.errors == ()


@pytest.mark.parametrize("key", ["marj", "lma"])
def test_a_python_marker_and_threads_header_read_with_either_key(key: str) -> None:
    text = f"# [{key}:k7q]\nx = 1\n#[/{key}:k7q]\n\n# [{key}:threads]\n# {_record('k7q')}\n"

    result = parse.parse(text, "python")

    assert [a.id for a in result.anchors] == ["k7q"] and result.errors == ()
    assert [c.id for c in result.comments] == ["k7q"]


def test_a_markdown_threads_header_reads_with_the_lma_key() -> None:
    text = f"Text.\n\n<!-- [lma:threads]\n{_record('k7q')}\n-->\n"

    result = parse.parse(text, "markdown")

    assert [c.id for c in result.comments] == ["k7q"] and result.errors == ()


@pytest.mark.parametrize("comment_id", ["7kq", "007", "k7q", "SleepRib"])
def test_an_id_may_start_with_a_digit(comment_id: str) -> None:
    text = (
        f"<!--[marj:{comment_id}]-->Word<!--[/marj:{comment_id}]-->\n"
        f"\n<!-- [marj:threads]\n{_record(comment_id)}\n-->\n"
    )

    result = parse.parse(text, "markdown")

    assert ([a.id for a in result.anchors], result.errors) == ([comment_id], ())


def test_a_comment_naming_an_identity_the_file_has_no_record_of_still_reads() -> None:
    # A sync can bring a comment without the identity record a deletion elsewhere removed;
    # the comment's `who` still says who signed it.
    text = (
        "# [marj:k7q]\nx = 1\n\n# [marj:threads]\n"
        f'# {{"kind": "comment", "id": "k7q", "author": "a", "who": "relay:u1", "at": "{_AT}", "body": "b"}}\n'
    )

    doc = parse.parse(text, "python")

    assert doc.errors == ()
    assert doc.comment("k7q") == model.Comment(
        id="k7q",
        author="a",
        at=_AT,
        body="b",
        who=model.IdentityKey("relay", "u1"),
        offset=doc.comments[0].offset,
    )
