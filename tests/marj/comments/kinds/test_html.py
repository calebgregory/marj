"""The `html` kind, through what every kind serves: `edits.add_comment` places markers,
`parse.parse` reads them, and `edits.strip` takes them out."""

import html.parser
import textwrap

import pytest

from marj.comments import edits, model, parse

_AT = "2026-12-18T10:00:00Z"
_PAGE = textwrap.dedent(
    """\
    <!DOCTYPE html>
    <html lang="en">
    <head>
      <meta charset="utf-8">
      <title>Release notes</title>
      <style>p > em { color: red }</style>
    </head>
    <body>
      <h1 class="big" data-x='a > b'>Release notes</h1>
      <p>We drop the <em>whole <b>row</b></em> when its key is missing.</p>
      <ul>
        <li>first item</li>
        <li>second item</li>
      </ul>
      <!-- a note for the authors -->
      <pre>
    x = 1
    </pre>
      <p>Call <code>yield_results</code> here.</p>
      <textarea>typed text</textarea>
      <script>if (a < b) { s = "<!--[marj:abc]-->"; }</script>
    </body>
    </html>
    """
)


def _commented(text: str, selected: str, *, comment_id: str = "k7q", after: str = "") -> str:
    start = text.index(selected, text.index(after) if after else 0)
    added = edits.add_comment(
        text,
        "html",
        start,
        start + len(selected),
        author="a",
        body="b",
        at=_AT,
        comment_id=comment_id,
    )
    return edits.apply(text, added.edits)


def _anchored(text: str, comment_id: str = "k7q") -> str:
    doc = parse.parse(text, "html")
    anchor = doc.anchor(comment_id)
    assert anchor is not None and doc.errors == ()
    return text[anchor.start : anchor.end]


@pytest.mark.parametrize(
    ("selected", "after", "anchored"),
    [
        ("drop the", "", "drop the"),
        ("whole <b>row</b>", "", "whole <b>row</b>"),
        ("row", "<b>", "row"),
        ("the <em>whole", "", "the <em>whole"),
        ("row</b></em> when", "", "row</b></em> when"),
        ("second item", "", "second item"),
        ("x = 1", "<pre>", "x = 1"),
        ("yield_results", "<code>", "yield_results"),
        (" drop the ", "We", "drop the"),
    ],
    ids=[
        "text",
        "a nested element",
        "inside a nested element",
        "into an element",
        "out of two elements",
        "a list item",
        "code in pre",
        "code",
        "trimmed of whitespace",
    ],
)
def test_a_selection_in_text_is_anchored_as_selected(
    selected: str, after: str, anchored: str
) -> None:
    commented = _commented(_PAGE, selected, after=after)

    assert _anchored(commented) == anchored


@pytest.mark.parametrize(
    ("selected", "after", "anchored"),
    [
        ('class="big"', "", "<h1 class=\"big\" data-x='a > b'>"),
        ("a > b", "", "<h1 class=\"big\" data-x='a > b'>"),
        ("charset", "", '<meta charset="utf-8">'),
        ("Release notes</h1", "", "Release notes</h1>"),
        ("note for", "", "<!-- a note for the authors -->"),
        ("Release", "<title>", "<title>Release notes</title>"),
        ("color", "", "<style>p > em { color: red }</style>"),
        ("typed", "", "<textarea>typed text</textarea>"),
        ("a < b", "", '<script>if (a < b) { s = "<!--[marj:abc]-->"; }</script>'),
    ],
    ids=[
        "an attribute",
        "a quoted > in an attribute",
        "a void tag",
        "an end tag",
        "a comment",
        "title",
        "style",
        "textarea",
        "script",
    ],
)
def test_a_selection_in_markup_grows_to_cover_it(selected: str, after: str, anchored: str) -> None:
    commented = _commented(_PAGE, selected, after=after)

    assert _anchored(commented) == anchored


@pytest.mark.parametrize(
    ("inside", "markup"),
    [
        ('class="big"', "<h1"),
        ("a note", "<!-- a note"),
        ("color", "<style>"),
        ("typed", "<textarea>"),
        ("notes</title", "<title>"),
    ],
)
def test_a_point_in_markup_goes_before_it(inside: str, markup: str) -> None:
    position = _PAGE.index(inside) + 2
    added = edits.add_comment(_PAGE, "html", position, position, author="a", body="b", at=_AT)

    commented = edits.apply(_PAGE, added.edits)

    marker = f"<!--[marj:{added.comment_id}]-->"
    assert commented[commented.index(marker) + len(marker) :].startswith(markup)
    assert parse.parse(commented, "html").errors == ()


@pytest.mark.parametrize(
    "text",
    [
        '<p title="<!--[marj:k7q]-->">x</p>',
        "<!-- old: <!--[marj:k7q]-->",
        "<script>s = '<!--[marj:k7q]-->'</script>",
        "<style>/* <!--[marj:k7q]--> */</style>",
        "<textarea><!--[marj:k7q]--></textarea>",
        "<title><!--[marj:k7q]--></title>",
        "<TITLE><!--[marj:k7q]--></Title >",
    ],
    ids=["attribute", "comment", "script", "style", "textarea", "title", "any case"],
)
def test_a_marker_in_markup_or_a_text_element_is_text(text: str) -> None:
    doc = parse.parse(text, "html")

    assert (doc.markers, doc.anchors) == ((), ())


def test_a_hand_written_marker_with_spaces_is_read() -> None:
    text = "<p><!-- [marj:k7q] -->x<!-- [/marj:k7q] --></p>"

    doc = parse.parse(text, "html")

    assert [text[a.start : a.end] for a in doc.anchors] == ["x"]


def test_a_point_just_after_a_pre_tag_keeps_the_line_ending_the_browser_drops() -> None:
    text = "<pre>\nx = 1\n</pre>\n"
    position = text.index("\n")
    added = edits.add_comment(text, "html", position, position, author="a", body="b", at=_AT)

    commented = edits.apply(text, added.edits)

    assert commented.startswith(f"<pre>\n<!--[marj:{added.comment_id}]-->x = 1")


def test_a_page_with_a_tag_left_open_is_refused() -> None:
    text = "<p>x</p>\n<p class='y>z</p>\n"

    with pytest.raises(ValueError, match="never closed"):
        edits.add_comment(text, "html", 3, 4, author="a", body="b", at=_AT)


def test_the_threads_section_goes_after_the_closing_html_tag() -> None:
    commented = _commented(_PAGE, "drop the")

    doc = parse.parse(commented, "html")

    assert doc.section is not None
    assert commented[: doc.section.start] == _PAGE.replace(
        "We drop the", "We <!--[marj:k7q]-->drop the<!--[/marj:k7q]-->"
    )
    assert commented[doc.section.start :] == (
        '<!--[marj:threads]\n{"kind": "comment", "id": "k7q", "author": "a",'
        ' "at": "2026-12-18T10:00:00Z",'
        ' "body": "b"}\n-->'
    )
    assert [c.id for c in doc.comments] == ["k7q"]


@pytest.mark.parametrize(
    "before",
    [
        "<script>\n",
        "<textarea>\n",
        "<!-- open\n",
        "<p title='\n",
        "<plaintext>\n",
    ],
    ids=["script", "textarea", "comment", "attribute", "plaintext"],
)
def test_a_header_inside_markup_is_not_the_section(before: str) -> None:
    text = f'{before}<!-- [marj:threads]\n{{"id": "k7q", "author": "a", "at": "{_AT}", "body": "b"}}\n-->\n'

    doc = parse.parse(text, "html")

    assert (doc.section, doc.comments) == (None, ())


def test_a_body_can_t_close_the_section() -> None:
    commented = _commented("<p>x</p>\n", "x")
    reply = edits.reply(commented, "html", "k7q", author="c", body="a --> b --!> c", at=_AT)

    doc = parse.parse(edits.apply(commented, reply.edits), "html")

    assert ([c.body for c in doc.comments], doc.errors) == (["b", "a --> b --!> c"], ())


class _Rendered(html.parser.HTMLParser):
    """What a browser shows of a page, for these tests: each tag and its attributes, and
    the text between, with comments left out. Written apart from the kind's own check."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.seen: list[tuple[str, ...]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.seen.append(("tag", tag, repr(attrs)))

    def handle_endtag(self, tag: str) -> None:
        self.seen.append(("end", tag))

    def handle_data(self, data: str) -> None:
        if self.seen and self.seen[-1][0] == "text":
            self.seen[-1] = ("text", self.seen[-1][1] + data)
        else:
            self.seen.append(("text", data))


def _rendered(text: str) -> list[tuple[str, ...]]:
    parser = _Rendered()
    parser.feed(text)
    parser.close()
    return parser.seen


def test_a_commented_page_renders_as_it_did() -> None:
    commented = _PAGE
    for comment_id, selected, after in [
        ("aaa", "drop the", ""),
        ("bbb", "Release notes", "<h1"),
        ("ccc", "first item</li>\n    <li>second", ""),
        ("ddd", "x = 1", "<pre>"),
        ("eee", "yield_results", ""),
        ("fff", "<head>", ""),
    ]:
        commented = _commented(commented, selected, comment_id=comment_id, after=after)

    doc = parse.parse(commented, "html")

    assert len(doc.anchors) == 6 and doc.errors == ()
    assert "</html>\n<!--[marj:threads]" in commented
    assert _rendered(commented) == _rendered(_PAGE)
    assert edits.strip(commented, "html") == _PAGE


@pytest.mark.parametrize("suffix", [".html", ".htm", ".HTML"])
def test_html_files_are_the_html_kind(suffix: str) -> None:
    assert model.file_kind(f"/notes/page{suffix}") == "html"


def _point_before(text: str, before: str) -> str:
    position = text.index(before)
    added = edits.add_comment(text, "html", position, position, author="a", body="b", at=_AT)
    return edits.apply(text, added.edits).split("\n\n<!-- [marj:threads]")[0]


@pytest.mark.parametrize(
    ("text", "commented"),
    [
        (
            '<script>s="<!--<script></script>XYZ";</script><p>a</p>',
            '<!--[marj:{id}]--><script>s="<!--<script></script>XYZ";</script><p>a</p>',
        ),
        (
            "<script><!--<script>x</script>XYZ--></script><p>a</p>",
            "<!--[marj:{id}]--><script><!--<script>x</script>XYZ--></script><p>a</p>",
        ),
        (
            "<noscript><p>x</p></noscript><textarea>XYZ</textarea>",
            "<noscript><p>x</p></noscript><!--[marj:{id}]--><textarea>XYZ</textarea>",
        ),
        (
            "<svg><title><b>XYZ</b></title></svg><p>a</p>",
            "<!--[marj:{id}]--><svg><title><b>XYZ</b></title></svg><p>a</p>",
        ),
    ],
    ids=["double-escaped script", "escaped script", "after a noscript", "svg"],
)
def test_a_point_in_markup_a_browser_reads_its_own_way_goes_before_it(
    text: str, commented: str
) -> None:
    position = text.index("XYZ")
    added = edits.add_comment(text, "html", position, position, author="a", body="b", at=_AT)

    result = edits.apply(text, added.edits)

    assert result.startswith(commented.format(id=added.comment_id))


@pytest.mark.parametrize(
    "text",
    [
        '<script>s="<!--<script></script><!--[marj:k7q]-->";</script>',
        "<noscript><!--[marj:k7q]--></noscript>",
        "<svg><title><!--[marj:k7q]--></title></svg>",
        "<math><mi><!--[marj:k7q]--></mi></math>",
    ],
    ids=["double-escaped script", "noscript", "svg", "math"],
)
def test_a_marker_in_a_script_s_escape_noscript_svg_or_math_is_text(text: str) -> None:
    doc = parse.parse(text, "html")

    assert doc.markers == ()


def test_a_self_closing_svg_tag_leaves_the_page_after_it_open_to_comments() -> None:
    text = "<svg><title/></svg><p>XYZ</p>"

    commented = _point_before(text, "XYZ")

    assert commented.startswith("<svg><title/></svg><p><!--[marj:")


def test_cdata_outside_svg_ends_at_the_first_angle_bracket() -> None:
    text = "<![CDATA[a>b]]><p>XYZ</p>"

    commented = _point_before(text, "b]]")

    assert commented.startswith("<![CDATA[a><!--[marj:")


@pytest.mark.parametrize("selected", [(0, 0), (0, 5)], ids=["point", "range"])
def test_a_byte_order_mark_stays_first(selected: tuple[int, int]) -> None:
    text = "\ufeff<!doctype html><p>XYZ</p>"
    added = edits.add_comment(text, "html", *selected, author="a", body="b", at=_AT)

    commented = edits.apply(text, added.edits)

    assert commented.startswith("\ufeff<!--[marj:")


@pytest.mark.parametrize("line_feed", ["&#10;", "&#x0A", "&#0010;", "&NewLine;", "\r\n"])
def test_a_point_after_a_pre_tag_goes_past_the_line_feed_written_any_way(line_feed: str) -> None:
    text = f"<pre>{line_feed}XYZ</pre>"

    commented = _point_before(text, line_feed)

    assert commented.startswith(f"<pre>{line_feed}<!--[marj:")


def test_a_noscript_a_browser_without_scripts_never_closes_is_refused() -> None:
    """With scripts, the noscript ends at its first end tag; without, its `<script>` runs
    past it, and nothing closes the noscript."""
    text = "<body><noscript><script></noscript><textarea></script>XYZ</textarea>"

    with pytest.raises(ValueError, match="never closed"):
        _point_before(text, "XYZ")


@pytest.mark.parametrize("element", ["textarea", "script", "title", "TEXTAREA"])
def test_a_slash_doesn_t_close_an_html_text_element(element: str) -> None:
    text = f"<{element}/>XYZ</{element}><p>a</p>"

    commented = _point_before(text, "XYZ")

    assert commented.startswith("<!--[marj:")


@pytest.mark.parametrize(
    "text",
    [
        "<textarea/><!--[marj:k7q]--></textarea>",
        "<script/><!--[marj:k7q]--></script>",
        '<script>s="</\u017fcript><!--[marj:k7q]-->";</script>',
        "<noscript><script></noscript><textarea></script></noscript><!--[marj:k7q]--></textarea>",
    ],
    ids=["textarea/", "script/", "long s", "noscript read two ways"],
)
def test_a_marker_a_browser_reads_as_text_is_text(text: str) -> None:
    doc = parse.parse(text, "html")

    assert doc.markers == ()


def test_a_header_after_a_self_closed_textarea_is_not_the_section() -> None:
    text = f'<textarea/>\n<!-- [marj:threads]\n{{"id": "k7q", "author": "a", "at": "{_AT}", "body": "b"}}\n-->\n'

    doc = parse.parse(text, "html")

    assert doc.section is None


def test_a_noscript_two_browsers_close_at_different_ends_is_refused() -> None:
    """With scripts, the textarea opens after the first `</noscript>` and runs past the
    second, where a browser without scripts ends the noscript."""
    text = "<body><noscript><script></noscript><textarea></script></noscript>XYZ</textarea>"

    with pytest.raises(ValueError, match="never closed"):
        _point_before(text, "XYZ")


def test_a_noscript_both_browsers_close_in_the_same_place_takes_a_comment_after_it() -> None:
    text = "<noscript><p>x</p></noscript><p>XYZ</p>"

    commented = _point_before(text, "XYZ")

    assert commented.startswith("<noscript><p>x</p></noscript><p><!--[marj:")


@pytest.mark.parametrize("element", ["svg", "math", "SVG"])
def test_a_self_closed_svg_or_math_leaves_the_page_after_it_open_to_comments(element: str) -> None:
    text = f"<{element}/><p>XYZ</p>"

    commented = _point_before(text, "XYZ")

    assert commented.startswith(f"<{element}/><p><!--[marj:")


@pytest.mark.parametrize(
    "text",
    [
        "<svg><foreignObject><textarea/></svg>XYZ</textarea></foreignObject></svg><p>a</p>",
        "<svg><desc><script></svg>XYZ</script></desc></svg><p>a</p>",
        "<math><mtext><textarea></math>XYZ</textarea></mtext></math><p>a</p>",
    ],
    ids=["foreignObject", "desc", "mtext"],
)
def test_html_inside_svg_or_math_is_read_as_html(text: str) -> None:
    commented = _point_before(text, "XYZ")

    assert commented.startswith("<!--[marj:")


def test_a_page_ending_at_its_closing_tag_gains_no_text_after_it() -> None:
    """A browser reads text after `</html>` into the body, where a line ending would make
    `body:empty` false."""
    page = '<style>body:empty::before{content:"Empty"}</style><body></body></html>'
    added = edits.add_comment(page, "html", 0, 0, author="a", body="b", at=_AT, comment_id="k7q")

    commented = edits.apply(page, added.edits)

    assert commented == (
        f"<!--[marj:k7q]-->{page}<!--[marj:threads]\n"
        f'{{"kind": "comment", "id": "k7q", "author": "a", "at": "{_AT}", "body": "b"}}\n-->'
    )
    assert _rendered(commented) == _rendered(page)
    assert edits.strip(commented, "html") == page


@pytest.mark.parametrize(
    "page",
    ["<p>x</p>", "<p>x</p>\n", "<p>x</p>\n\n", "<p>x</p>\r\n\r\n"],
    ids=["no line ending", "one", "an empty line", "CRLF"],
)
def test_a_page_strips_back_exactly_whatever_it_ends_with(page: str) -> None:
    commented = _commented(page, "x")

    result = edits.strip(commented, "html")

    assert result == page


def test_a_line_ending_an_editor_adds_after_the_section_goes_with_it() -> None:
    commented = _commented("<p>x</p>", "x") + "\n"

    result = edits.strip(commented, "html")

    assert result == "<p>x</p>"


def test_a_section_in_markdown_s_spelling_is_still_read_and_stripped() -> None:
    page = "<p><!--[marj:k7q]-->x<!--[/marj:k7q]--></p>\n"
    commented = f'{page}\n<!-- [marj:threads]\n{{"id": "k7q", "author": "a", "at": "{_AT}", "body": "b"}}\n-->\n'
    reply = edits.reply(commented, "html", "k7q", author="c", body="d", at=_AT)
    replied = edits.apply(commented, reply.edits)

    doc = parse.parse(replied, "html")

    assert ([c.body for c in doc.comments], doc.errors) == (["b", "d"], ())
    assert edits.strip(replied, "html") == "<p>x</p>\n"
