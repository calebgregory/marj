import re
import textwrap

import peop
import pytest

from marj.comments import edits, model, parse

_AT = "2026-11-19T19:40:00Z"
_RECORD = f'{{"kind": "comment", "id": "SleepRib", "author": "caleb.gregory", "at": "{_AT}", "body": "why?"}}'
_BACKTICK = chr(0x60)


def test_a_python_selection_grows_to_whole_lines_with_the_code_s_indent() -> None:
    text = textwrap.dedent(
        """\
        def f():
            if x:
                return 1
            return 2
        """
    )
    start, end = text.index("x:"), text.index("1") + 1

    result = edits.add_comment(
        text,
        "python",
        start,
        end,
        author="caleb.gregory",
        body="why?",
        at=_AT,
        comment_id="SleepRib",
    )

    assert edits.apply(text, result.edits) == textwrap.dedent(
        f"""\
        def f():
            # [marj:SleepRib]
            if x:
                return 1
            # [/marj:SleepRib]
            return 2

        # [marj:threads]
        # {_RECORD}
        """
    )


def test_a_linewise_python_selection_does_not_take_the_next_line() -> None:
    text = "a = 1\nb = 2\nc = 3\n"
    start, end = text.index("a"), text.index("c")

    result = edits.add_comment(
        text,
        "python",
        start,
        end,
        author="caleb.gregory",
        body="why?",
        at=_AT,
        comment_id="SleepRib",
    )

    assert edits.apply(text, result.edits).startswith(
        "# [marj:SleepRib]\na = 1\nb = 2\n# [/marj:SleepRib]\nc = 3\n"
    )


def test_an_empty_python_selection_anchors_its_line() -> None:
    text = "a = 1\nb = 2\n"
    position = text.index("b") + 2

    result = edits.add_comment(text, "python", position, position, author="a", body="b", at=_AT)

    commented = edits.apply(text, result.edits)
    doc = parse.parse(commented, "python")
    anchor = doc.anchor(result.comment_id)
    assert anchor is not None
    assert (commented[anchor.start : anchor.end], doc.errors) == ("b = 2", ())


def test_a_python_selection_inside_a_docstring_grows_to_the_whole_string() -> None:
    text = 'def f():\n    """One.\n\n    Two.\n    """\n    return 1\n'
    position = text.index("Two")

    result = edits.add_comment(
        text, "python", position, position + 3, author="a", body="b", at=_AT, comment_id="K7"
    )

    assert edits.apply(text, result.edits).startswith(
        'def f():\n    # [marj:K7]\n    """One.\n\n    Two.\n    """\n    # [/marj:K7]\n    return 1\n'
    )


@pytest.mark.parametrize(
    "text",
    [
        "#!/usr/bin/env python3\nprint(1)\n",
        "# -*- coding: latin-1 -*-\nprint(1)\n",
        "#!/usr/bin/env python3\n# coding: latin-1\nprint(1)\n",
    ],
)
def test_a_marker_can_t_go_above_a_shebang_or_encoding_line(text: str) -> None:
    with pytest.raises(ValueError, match="shebang or encoding"):
        edits.add_comment(text, "python", 0, 0, author="a", body="b", at=_AT)


def test_the_line_after_a_shebang_can_be_anchored() -> None:
    text = "#!/usr/bin/env python3\nprint(1)\n"
    position = text.index("print")

    result = edits.add_comment(
        text, "python", position, position, author="a", body="b", at=_AT, comment_id="K7"
    )

    assert edits.apply(text, result.edits).startswith(
        "#!/usr/bin/env python3\n# [marj:K7]\nprint(1)\n"
    )


def test_inserted_lines_use_the_file_s_line_ending() -> None:
    text = "a = 1\r\nb = 2\r\n"

    result = edits.add_comment(
        text, "python", 0, text.index("b"), author="a", body="b", at=_AT, comment_id="K7"
    )

    commented = edits.apply(text, result.edits)
    assert "\n" not in commented.replace("\r\n", "")
    assert parse.parse(commented, "python").errors == ()


def test_a_markdown_selection_is_wrapped_inline() -> None:
    text = "We drop the row here.\n"
    start = text.index("drop")

    result = edits.add_comment(
        text,
        "markdown",
        start,
        start + len("drop the row"),
        author="caleb.gregory",
        body="why?",
        at=_AT,
        comment_id="SleepRib",
    )

    assert edits.apply(text, result.edits) == (
        "We <!--[marj:SleepRib]-->drop the row<!--[/marj:SleepRib]--> here.\n"
        f"\n<!-- [marj:threads]\n{_RECORD}\n-->\n"
    )


def test_a_markdown_selection_inside_a_code_span_wraps_the_whole_span() -> None:
    text = f"Call {_BACKTICK}code{_BACKTICK} now.\n"
    start = text.index("code")

    result = edits.add_comment(
        text, "markdown", start, start + 4, author="a", body="b", at=_AT, comment_id="K7"
    )

    commented = edits.apply(text, result.edits)
    doc = parse.parse(commented, "markdown")
    anchor = doc.anchor("K7")
    assert anchor is not None
    assert (commented[anchor.start : anchor.end], doc.errors) == (
        f"{_BACKTICK}code{_BACKTICK}",
        (),
    )


def test_markers_around_a_fenced_block_take_their_own_lines() -> None:
    text = "Before.\n\n```py\nx = 1\n```\nAfter.\n"
    start = text.index("x = 1")

    result = edits.add_comment(
        text, "markdown", start, start + 5, author="a", body="b", at=_AT, comment_id="K7"
    )

    commented = edits.apply(text, result.edits)
    assert commented.startswith(
        "Before.\n\n<!--[marj:K7]:-->\n```py\nx = 1\n```\n<!--[/marj:K7]:-->\nAfter.\n"
    )
    assert parse.parse(commented, "markdown").errors == ()


def test_a_second_thread_joins_the_existing_section() -> None:
    text = "a = 1\nb = 2\n"
    first = edits.add_comment(text, "python", 0, 0, author="a", body="one", at=_AT)
    text = edits.apply(text, first.edits)
    position = text.index("b")

    result = edits.add_comment(text, "python", position, position, author="a", body="two", at=_AT)

    doc = parse.parse(edits.apply(text, result.edits), "python")
    assert ([c.body for c in doc.comments], doc.errors) == (["one", "two"], ())


def test_a_new_id_is_three_lowercase_letters_and_digits() -> None:
    result = edits.add_comment("a = 1\n", "python", 0, 0, author="a", body="b", at=_AT)

    assert re.fullmatch(r"[a-z0-9]{3}", result.comment_id)


@pytest.mark.parametrize(
    ("text", "selected", "expected"),
    [
        (
            "We drop the row here.\n",
            "the row",
            "We drop <!--[marj:k7q]-->the row<!--[/marj:k7q]--> here.\n",
        ),
        (
            "- drop the row\n",
            "drop the row",
            "- <wbr><!--[marj:k7q] wbr-->drop the row<!--[/marj:k7q]-->\n",
        ),
        (
            "```py\nx = 1\n```\n",
            "x = 1",
            "<!--[marj:k7q]:-->\n```py\nx = 1\n```\n<!--[/marj:k7q]:-->\n",
        ),
    ],
)
def test_markdown_markers_are_written_with_the_marj_key_and_no_spaces(
    text: str, selected: str, expected: str
) -> None:
    start = text.index(selected)

    result = edits.add_comment(
        text,
        "markdown",
        start,
        start + len(selected),
        author="a",
        body="b",
        at=_AT,
        comment_id="k7q",
    )

    record = (
        '{"kind": "comment", "id": "k7q", "author": "a", "at": "2026-11-19T19:40:00Z", "body": "b"}'
    )
    assert edits.apply(text, result.edits) == f"{expected}\n<!-- [marj:threads]\n{record}\n-->\n"


def test_python_markers_and_the_threads_header_are_written_with_the_marj_key() -> None:
    text = "x = 1\n"

    result = edits.add_comment(text, "python", 0, 5, author="a", body="b", at=_AT, comment_id="k7q")

    record = (
        '{"kind": "comment", "id": "k7q", "author": "a", "at": "2026-11-19T19:40:00Z", "body": "b"}'
    )
    assert edits.apply(text, result.edits) == (
        f"# [marj:k7q]\nx = 1\n# [/marj:k7q]\n\n# [marj:threads]\n# {record}\n"
    )


def test_a_comment_added_to_a_file_with_lma_markers_reads_beside_them() -> None:
    text = (
        "We <!-- [lma:SleepRib] -->drop<!-- [/lma:SleepRib] --> the row.\n"
        f"\n<!-- [lma:threads]\n{_RECORD}\n-->\n"
    )
    start = text.index("the row")

    result = edits.add_comment(
        text, "markdown", start, start + len("the row"), author="a", body="b", at=_AT
    )

    doc = parse.parse(edits.apply(text, result.edits), "markdown")
    assert ({a.id for a in doc.anchors}, doc.errors) == ({"SleepRib", result.comment_id}, ())


def test_a_range_in_the_threads_section_is_refused() -> None:
    text = f"a = 1\n\n# [marj:threads]\n# {_RECORD}\n"

    with pytest.raises(ValueError, match="not in the file's body"):
        edits.add_comment(text, "python", len(text) - 2, len(text) - 1, author="a", body="b")


@pytest.mark.parametrize(
    "text",
    [
        'x = ("""a\nb""", 1)\nafter = 2\n',
        "x = 1 + \\\n    2\nafter = 2\n",
    ],
)
def test_python_markers_never_land_inside_a_string_or_a_continued_line(text: str) -> None:
    result = edits.add_comment(text, "python", 0, 1, author="a", body="b", at=_AT)

    commented = edits.apply(text, result.edits)
    compile(commented, "<commented>", "exec")
    assert edits.strip(commented, "python") == text
    assert commented.index("# [/marj:") < commented.index("after")


def test_an_encoding_line_after_a_unicode_separator_is_still_protected() -> None:
    text = f'# first{chr(0x85)}line\n# coding: latin-1\nprint("x")\n'

    with pytest.raises(ValueError, match="shebang or encoding"):
        edits.add_comment(text, "python", 0, 0, author="a", body="b", at=_AT)


def test_a_python_file_with_an_unclosed_string_can_t_be_commented() -> None:
    with pytest.raises(ValueError, match="never closed"):
        edits.add_comment('x = 1\ny = """\nopen\n', "python", 0, 0, author="a", body="b", at=_AT)


def test_a_bare_cr_file_is_refused() -> None:
    with pytest.raises(ValueError, match="bare CR"):
        edits.add_comment("x\r", "python", 0, 0, author="a", body="b", at=_AT)


def test_a_comment_the_file_s_layout_would_hide_is_refused() -> None:
    text = "```md\nexample\n"

    with pytest.raises(ValueError, match="wouldn't read back as intended"):
        edits.add_comment(text, "markdown", 0, 0, author="a", body="b", at=_AT)


def test_a_reused_id_is_refused() -> None:
    added = edits.add_comment(
        "x = 1\n", "python", 0, 0, author="a", body="b", at=_AT, comment_id="Root"
    )
    text = edits.apply("x = 1\n", added.edits)

    with pytest.raises(ValueError, match="already used"):
        edits.add_comment(text, "python", 0, 0, author="a", body="b", at=_AT, comment_id="Root")


def test_a_point_inside_an_existing_marker_goes_after_it() -> None:
    text = "a x\ny\n"
    ranged = edits.add_comment(
        text, "markdown", 2, 3, author="a", body="b", at=_AT, comment_id="Old"
    )
    commented = edits.apply(text, ranged.edits)
    inside = commented.index("<!--[marj:Old]-->") + 5

    result = edits.add_comment(commented, "markdown", inside, inside, author="a", body="b", at=_AT)

    doc = parse.parse(edits.apply(commented, result.edits), "markdown")
    assert (sorted(a.id for a in doc.anchors), doc.errors) == (
        sorted(["Old", result.comment_id]),
        (),
    )


def test_a_markdown_offset_between_cr_and_lf_moves_before_the_cr() -> None:
    text = "x\r\n"

    result = edits.add_comment(text, "markdown", 2, 2, author="a", body="b", at=_AT)

    commented = edits.apply(text, result.edits)
    reply = edits.reply(commented, "markdown", result.comment_id, author="Claude", body="c", at=_AT)
    assert edits.strip(edits.apply(commented, reply.edits), "markdown") == text


@pytest.mark.parametrize(
    "text",
    [
        "> ~~~md\n> sample\n>~~~\n\nAfter.\n",
        "> ~~~md\n> sample\n\nAfter.\n",
    ],
)
def test_a_quoted_fence_ends_with_its_closer_or_its_quote(text: str) -> None:
    position = text.index("After")

    result = edits.add_comment(
        text, "markdown", position, position + 5, author="a", body="b", at=_AT
    )

    assert edits.strip(edits.apply(text, result.edits), "markdown") == text


@pytest.mark.parametrize(
    "text",
    [
        "> ~~~md\n> sample\n~~~py\nx\n~~~\n\nAfter.\n",
        "    ~~~\n    verbatim\n\nAfter.\n",
    ],
)
def test_text_after_these_code_blocks_can_be_commented(text: str) -> None:
    position = text.index("After")

    result = edits.add_comment(
        text, "markdown", position, position + 5, author="a", body="b", at=_AT
    )

    assert edits.strip(edits.apply(text, result.edits), "markdown") == text


def test_a_one_line_code_span_with_three_backticks_is_not_a_fence() -> None:
    text = "```sample```\n\nAfter.\n"
    position = text.index("After")

    result = edits.add_comment(
        text, "markdown", position, position + 5, author="a", body="b", at=_AT
    )

    assert edits.strip(edits.apply(text, result.edits), "markdown") == text


_ALEX = model.Signer(model.IdentityKey("relay", "u1"), "Alex", "alex@example.com")


def _signed_comment(text: str, signer: model.Signer, at: str) -> str:
    return edits.apply(
        text,
        edits.add_comment(
            text, "markdown", 0, 3, author=signer.name, body="q", at=at, signer=signer
        ).edits,
    )


def test_a_signed_comment_names_its_identity_and_the_file_gets_its_record_once() -> None:
    once = _signed_comment("One two.\n", _ALEX, "2026-12-22T10:00:00Z")
    twice = _signed_comment(once, _ALEX, "2026-12-22T10:01:00Z")

    doc = parse.parse(twice, "markdown")
    assert [c.who for c in doc.comments] == [_ALEX.key, _ALEX.key]
    assert [(i.key, i.name, i.email) for i in doc.identities] == [
        (_ALEX.key, "Alex", "alex@example.com")
    ]
    assert doc.errors == ()
    assert twice.count('"kind": "identity"') == 1


def test_an_identity_whose_name_changed_gets_a_new_record_that_counts() -> None:
    before = _signed_comment("One two.\n", _ALEX, "2026-12-22T10:00:00Z")
    renamed = _ALEX._replace(name="Alex B")

    after = _signed_comment(before, renamed, "2026-12-22T10:01:00Z")

    doc = parse.parse(after, "markdown")
    assert len(doc.identities) == 2
    assert doc.identity(_ALEX.key) == doc.identities[1]
    assert doc.identities[1].name == "Alex B"


_SAM = peop.Identity("Sam Lee", peop.IdentityKey("relay", "u9"), "sam@example.com", "sam")


def _mentioning_sam(text: str, signer: model.Signer | None = None) -> str:
    added = edits.add_comment(
        text, "python", 0, 5, author="Alex", body="@sam why?", signer=signer, mentions={"sam": _SAM}
    )
    return edits.apply(text, added.edits)


def test_a_mention_is_written_by_key_with_a_record_of_the_person_that_leaves_out_their_email() -> (
    None
):
    text = _mentioning_sam("x = 1\n", _ALEX)

    doc = parse.parse(text, "python")
    assert doc.errors == ()
    assert doc.comments[0].mentions == {"sam": _SAM.key}
    assert {(i.key, i.name, i.email) for i in doc.identities} == {
        (_ALEX.key, "Alex", "alex@example.com"),
        (_SAM.key, "Sam Lee", None),
    }
    assert "sam@example.com" not in text


def test_a_mention_of_someone_the_file_has_a_record_of_leaves_it_as_it_was() -> None:
    signed_by_sam = model.Signer(_SAM.key, "Sam Lee", "sam@example.com")
    code = "x = 1\ny = 2\n"
    text = edits.apply(
        code,
        edits.add_comment(
            code, "python", 6, 11, author="Sam Lee", body="q", signer=signed_by_sam
        ).edits,
    )

    result = parse.parse(_mentioning_sam(text), "python")

    assert [(i.key, i.email) for i in result.identities] == [(_SAM.key, "sam@example.com")]


def test_a_comment_that_mentions_its_own_signer_records_them_once() -> None:
    signer = model.Signer(_SAM.key, "Sam Lee", "sam@example.com")

    result = parse.parse(_mentioning_sam("x = 1\n", signer), "python")

    assert [(i.key, i.email) for i in result.identities] == [(_SAM.key, "sam@example.com")]
