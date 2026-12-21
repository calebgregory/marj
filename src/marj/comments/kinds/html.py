"""HTML files: markers are Markdown's inline HTML comments, `<!--[marj:k7q]-->`, and the
threads section is one HTML comment at the end, after `</html>` if the file has one. A
browser hides comments, so a commented page renders as it did.

Markers are text, not markers, where a browser doesn't read `<!--` as a comment, and a
selection there grows to cover it: a tag (its attributes too), another comment, an
element whose content is text (`_TEXT_ELEMENTS`: `<script>`, `<style>`, `<textarea>`,
`<title>`, `<noscript>` and the rest), and inline SVG and MathML, which a browser parses by
other rules, so we keep out of them whole. A small tokenizer, after the HTML standard's,
finds those (`_layout`). `<pre>` and `<code>` are not among them: a comment there is a
comment and shows nothing, so a marker in code is a marker, where in Markdown it would be
text.

HTML needs no `<wbr>` workaround, and no marker spelled for its own line: a comment between
blocks, or at the start of a line, changes nothing in HTML, which is not read line by line.
"""

import re
import string
import typing as ty

from .. import model, records
from . import html_comments

_MARKER: ty.Final = re.compile(
    rf"<!--[ \t]*\[(?P<close>/)?{model.KEYS}:(?P<id>{model.ID_PATTERN})\][ \t]*-->"
)
_WHITESPACE: ty.Final = "\t\n\f\r "
_BOM: ty.Final = "\ufeff"
# The threads section's header as we write it in HTML: right after the page's last
# character, with no line ending outside the comment, since a browser reads text after
# `</html>` into the body. We still read Markdown's spelling, `<!-- [marj:threads]` at the
# start of a line (`html_comments.SECTION`), which earlier HTML files have.
_SECTION: ty.Final = re.compile(rf"<!--\[{model.KEYS}:{model.SECTION_NAME}\]\r?$", re.M)
_ASCII_LOWER: ty.Final = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)
# Elements whose content is text up to their own end tag. `<noscript>`'s is, in a browser
# that runs scripts, as every browser does unless told not to; we also read it as one that
# doesn't would (`_noscript_end`).
_TEXT_ELEMENTS: ty.Final = html_comments.RAW_TEXT_ELEMENTS | {"noscript"}
# elements whose content a browser parses as SVG or MathML, not HTML
_FOREIGN_ELEMENTS: ty.Final = frozenset({"svg", "math"})
# their elements whose content a browser parses as HTML again: SVG's HTML integration points
# and MathML's text integration points, with `annotation-xml`, which is one when its
# encoding says HTML (we take it as one either way), lowercased as `_tag_name` gives them
_INTEGRATION_POINTS: ty.Final = frozenset(
    {"foreignobject", "desc", "title", "mi", "mo", "mn", "ms", "mtext", "annotation-xml"}
)
# start tags after which a browser drops one line feed, so a marker there would let it show
_NEWLINE_EATERS: ty.Final = frozenset({"pre", "listing"})
# what a browser reads as that line feed: a CR becomes one before parsing, and a character
# reference can write one
_DROPPED_LINE_FEED: ty.Final = re.compile(
    r"\r\n|\r|\n|&#0*10(?![0-9]);?|&#[xX]0*[aA](?![0-9a-fA-F]);?|&NewLine;"
)


def code_regions(text: str) -> list[model.CodeRegion]:
    return _layout(text).regions


def unclosed_string(text: str) -> int | None:
    return None


def marker_pattern() -> re.Pattern[str]:
    return _MARKER


def marker_carrier(text: str, match: re.Match[str], body_end: int) -> tuple[int, int] | None:
    """A marker carries only itself."""
    return match.start(), match.end()


def point_end(text: str, start: int, body_end: int) -> int:
    """A point anchor is a position."""
    return start


def find_section(
    text: str,
) -> tuple[model.Section | None, list[records.RecordLine], list[model.ParseError]]:
    """The section is the last header, in either spelling, that starts outside any markup:
    the text before it leaves none open. We read only that text, so a record can't be
    taken for markup in the body. A section in our spelling starts at its `<!--`, with no
    line ending before it that is ours."""
    candidates = sorted(
        [*_SECTION.finditer(text), *html_comments.SECTION.finditer(text)], key=lambda h: h.start()
    )
    header = next(
        (h for h in reversed(candidates) if _layout(text[: h.start()]).unclosed is None), None
    )
    if header is None:
        return None, [], []
    section, record_lines, errors = html_comments.section_from(text, header)
    if header.re is _SECTION:
        section = section._replace(start=header.start(), blank_lines_above_are_ours=False)
    return section, record_lines, errors


def encode_record(json_line: str, newline: str) -> str:
    return html_comments.encode_record(json_line, newline)


def new_section(record_line: str, newline: str) -> str:
    """Appended to the page as it is, with every line ending inside the comment."""
    return f"<!--{model.SECTION_HEADER}{newline}{record_line}-->"


def spell_marker(match: re.Match[str], comment_id: str) -> str:
    """The marker `match` found, spelled as we write it today, for `comment_id`."""
    return html_comments.marker(comment_id, closing=bool(match.group("close")))


def place_anchor(
    text: str, start: int, end: int, doc: model.Document, comment_id: str
) -> list[model.Edit]:
    """Markers sit inline around the selected text, trimmed of whitespace at its ends. A
    selection that starts or ends inside markup (see the module's docstring) grows to
    cover it, and a point there goes before it. A marker never goes before a byte order
    mark, which must start the file. Whatever the rules place, the page must show what it
    did, or the comment is refused (`_check_rendering`)."""
    body_end = doc.section.start if doc.section else len(text)
    body = text[:body_end]
    layout = _layout(body)
    if layout.unclosed is not None:
        raise ValueError(
            "a tag, comment or text element here is never closed; close it before commenting"
        )
    after_bom = len(_BOM) if text.startswith(_BOM) else 0
    start, end = max(start, after_bom), max(end, after_bom)
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1

    def outside(position: int, *, after: bool) -> int:
        region = next((r for r in layout.regions if r.start < position < r.end), None)
        if region is not None:
            position = region.end if after else region.start
        marker = next((m for m in doc.markers if m.carrier[0] < position < m.carrier[1]), None)
        if marker is not None:
            position = marker.carrier[1]
        return _past_dropped_line_feed(text, position, layout.newline_eaters)

    opening_at = outside(start, after=False)
    placed = [model.Edit(opening_at, opening_at, html_comments.marker(comment_id))]
    if start != end:
        closing_at = max(opening_at, outside(end, after=True))
        placed.append(
            model.Edit(closing_at, closing_at, html_comments.marker(comment_id, closing=True))
        )
    _check_rendering(body, placed)
    return placed


def _past_dropped_line_feed(text: str, position: int, newline_eaters: frozenset[int]) -> int:
    """`position`, moved past the line feed a browser drops right after a `<pre>` start
    tag: a marker before it would keep it from being the first thing in the element."""
    if position not in newline_eaters:
        return position
    found = _DROPPED_LINE_FEED.match(text, position)
    return found.end() if found else position


def _check_rendering(body: str, placed: list[model.Edit]) -> None:
    """Refuse markers that change what a reader sees of the page, compared as Markdown's
    check compares its rendering (`html_comments.shown`). The tokenizer should keep this
    from ever tripping; it catches what it doesn't foresee."""
    after = body
    for edit in sorted(placed, key=lambda e: e.start, reverse=True):
        after = after[: edit.start] + edit.text + after[edit.end :]
    if html_comments.shown(after) != html_comments.shown(body):
        raise ValueError("a comment here would change how the page renders")


class _Layout(ty.NamedTuple):
    # tags, comments other than markers, and text and foreign elements from start tag to
    # end tag
    regions: list[model.CodeRegion]
    # where a tag, comment or element whose end we need that the text never closes starts
    unclosed: int | None
    newline_eaters: frozenset[int]  # just after a `<pre>` or `<listing>` start tag
    # with `until`: the end of the end tag it named, or None when the text has none
    stopped_at: int | None = None


class _Markup(ty.NamedTuple):
    """One piece of markup starting at a `<`: `end` is None when the text never closes it."""

    end: int | None
    kind: ty.Literal["text", "comment", "start", "end", "other"]
    name: str = ""
    self_closing: bool = False


def _layout(text: str, start: int = 0, *, until: str | None = None) -> _Layout:
    """Where `text`'s markup is, after the HTML standard's tokenizer, from `start`; with
    `until`, only up to the end tag of that name. It knows tags with quoted attributes,
    comments, doctypes and other `<!…>` and `<?…>`, text elements, which run to their own
    end tag (a script's by its escape states), and SVG and MathML, which run to theirs."""
    regions: list[model.CodeRegion] = []
    eaters: set[int] = set()
    position = start

    def unclosed(at: int) -> _Layout:
        return _Layout([*regions, model.CodeRegion(at, len(text), False)], at, frozenset(eaters))

    while (lt := text.find("<", position)) != -1:
        markup = _markup_at(text, lt, foreign=False)
        end = markup.end
        if end is None:
            return unclosed(lt)
        if markup.kind == "end" and markup.name == until:
            return _Layout(regions, None, frozenset(eaters), end)
        # HTML ignores `/>` on its own elements; an `<svg/>` or `<math/>` is closed
        self_closed_foreign = markup.self_closing and markup.name in _FOREIGN_ELEMENTS
        if markup.kind == "start" and not self_closed_foreign:
            end = _element_end(text, end, markup.name)
            if end is None:
                return unclosed(lt)
            if markup.name in _NEWLINE_EATERS:
                eaters.add(end)
        is_marker = markup.kind == "comment" and _MARKER.fullmatch(text, lt, end) is not None
        if markup.kind != "text" and not is_marker:
            regions.append(model.CodeRegion(lt, end, False))
        position = end
    return _Layout(regions, None, frozenset(eaters))


def _element_end(text: str, content_start: int, name: str) -> int | None:
    """The end of the element `name` whose start tag ends at `content_start` when its
    content is markup we keep out of; otherwise `content_start`."""
    if name == "script":
        return _script_end(text, content_start)
    if name == "noscript":
        return _noscript_end(text, content_start)
    if name == "plaintext":
        return None  # its text runs to the end of the page, which nothing closes
    if name in _TEXT_ELEMENTS:
        return _end_tag_end(text, content_start, name)
    if name in _FOREIGN_ELEMENTS:
        return _foreign_end(text, content_start, name)
    return content_start


def _markup_at(text: str, lt: int, *, foreign: bool) -> _Markup:
    """The markup starting at `text[lt]`, a `<`. CDATA is markup only in SVG and MathML;
    in HTML it is a bogus comment, to the next `>`."""
    rest = text[lt + 1 : lt + 3]
    if text.startswith("<!--", lt):
        return _Markup(_comment_end(text, lt), "comment")
    if foreign and text.startswith("<![CDATA[", lt):
        found = text.find("]]>", lt)
        return _Markup(None if found == -1 else found + 3, "other")
    if rest[:1] in ("!", "?") or (rest[:1] == "/" and not _starts_a_name(rest[1:2])):
        # a doctype, or a bogus comment, which runs to the next `>`; `</>` is one too
        found = text.find(">", lt)
        return _Markup(None if found == -1 else found + 1, "other")
    if rest[:1] == "/":
        end, _ = _tag_end(text, lt + 2)
        return _Markup(end, "end", _tag_name(text, lt + 2))
    if _starts_a_name(rest[:1]):
        end, self_closing = _tag_end(text, lt + 1)
        return _Markup(end, "start", _tag_name(text, lt + 1), self_closing)
    return _Markup(lt + 1, "text")


def _starts_a_name(char: str) -> bool:
    return char.isascii() and char.isalpha()


def _tag_name(text: str, name_start: int) -> str:
    name_end = name_start
    while name_end < len(text) and text[name_end] not in _WHITESPACE + "/>":
        name_end += 1
    return text[name_start:name_end].translate(_ASCII_LOWER)


def _comment_end(text: str, lt: int) -> int | None:
    """A comment ends at `-->` or `--!>`, or at once, as `<!-->` and `<!--->` do."""
    for abrupt in ("<!-->", "<!--->"):
        if text.startswith(abrupt, lt):
            return lt + len(abrupt)
    ends = [found for close in ("-->", "--!>") if (found := text.find(close, lt + 4)) != -1]
    if not ends:
        return None
    first = min(ends)
    return first + (3 if text.startswith("-->", first) else 4)


def _tag_end(text: str, name_start: int) -> tuple[int | None, bool]:
    """The end of a tag whose name starts at `name_start`, just past its `>`, and whether
    it closes itself (`/>`): a quoted attribute value may hold a `>`, an unquoted one or a
    name may not."""
    length = len(text)
    position = name_start
    while position < length and text[position] not in _WHITESPACE + "/>":
        position += 1
    after_slash = False
    while position < length:
        char = text[position]
        if char == ">":
            return position + 1, after_slash
        after_slash = char == "/"
        if char in _WHITESPACE or char == "/":
            position += 1
            continue
        position += 1  # an attribute's name, which may start with `=`
        while position < length and text[position] not in _WHITESPACE + "/>=":
            position += 1
        while position < length and text[position] in _WHITESPACE:
            position += 1
        if position < length and text[position] == "=":
            position += 1
            while position < length and text[position] in _WHITESPACE:
                position += 1
            if position < length and text[position] in "\"'":
                closing_quote = text.find(text[position], position + 1)
                if closing_quote == -1:
                    return None, False
                position = closing_quote + 1
            else:
                while position < length and text[position] not in _WHITESPACE + ">":
                    position += 1
    return None, False


def _ascii_case_insensitive(name: str) -> str:
    """A pattern for `name` in any ASCII case: HTML folds only ASCII letters, where
    `re.I` would also take the long s (U+017F) for `s`."""
    return "".join(
        f"[{c.lower()}{c.upper()}]" if c.isascii() and c.isalpha() else re.escape(c) for c in name
    )


def _end_tag_pattern(name: str) -> re.Pattern[str]:
    return re.compile(rf"</{_ascii_case_insensitive(name)}(?=[{_WHITESPACE}/>])")


def _end_tag_end(text: str, content_start: int, name: str) -> int | None:
    """The end of the first end tag `name` from `content_start`."""
    found = _end_tag_pattern(name).search(text, content_start)
    return None if found is None else _tag_end(text, found.start() + 2)[0]


_SCRIPT_START_TAG: ty.Final = re.compile(
    rf"<{_ascii_case_insensitive('script')}(?=[{_WHITESPACE}/>])"
)
_SCRIPT_END_TAG: ty.Final = _end_tag_pattern("script")
_ESCAPE_START: ty.Final = re.compile("<!--")
_ESCAPE_END: ty.Final = re.compile("-->")


def _script_end(text: str, content_start: int) -> int | None:
    """The end of the end tag that closes a script, through its escape states: after a
    `<!--`, a `<script` starts a double-escaped stretch in which `</script` doesn't close
    the script, until `-->` ends the escape or that `</script` ends the stretch."""
    end_tag = _SCRIPT_END_TAG
    state: ty.Literal["data", "escaped", "double"] = "data"
    position = content_start
    while True:
        wanted = {
            "data": (_ESCAPE_START, end_tag),
            "escaped": (_ESCAPE_END, end_tag, _SCRIPT_START_TAG),
            "double": (_ESCAPE_END, end_tag),
        }[state]
        found = [m for pattern in wanted if (m := pattern.search(text, position))]
        if not found:
            return None
        first = min(found, key=lambda m: m.start())
        if first.re is end_tag and state != "double":
            return _tag_end(text, first.start() + 2)[0]
        if first.re is end_tag:  # ends the double-escaped stretch
            state, position = "escaped", first.end()
        elif first.re is _SCRIPT_START_TAG:
            state, position = "double", first.end()
        elif state == "data":  # `<!--`, whose dashes may also start its `-->`, as in `<!-->`
            state, position = "escaped", first.start() + 2
        else:  # `-->`
            state, position = "data", first.end()


def _noscript_end(text: str, content_start: int) -> int | None:
    """Where both a browser that runs scripts, which ends a noscript at the first
    `</noscript`, and one that doesn't, which parses its content as HTML up to its end
    tag, are back in the page's text: the later of their ends, when the one that ended
    first reads no markup across it. Otherwise the two read the page differently from
    here on, and we take it as never closed, so no marker or section goes after it."""
    with_scripts = _end_tag_end(text, content_start, "noscript")
    without_scripts = _layout(text, content_start, until="noscript").stopped_at
    if with_scripts is None or without_scripts is None:
        return None
    later = max(with_scripts, without_scripts)
    earlier = min(with_scripts, without_scripts)
    read_on = _layout(text[:later], earlier) if earlier < later else None
    if read_on is not None and read_on.unclosed is not None:
        return None
    return later


def _foreign_end(text: str, content_start: int, name: str) -> int | None:
    """The end of the end tag that closes an `<svg>` or `<math>`, counting ones nested in
    it. In them a tag can close itself, and CDATA is markup. An integration point's content
    (`<foreignObject>`'s, say) is HTML to its end tag, read as `_layout` reads a page; any
    other element HTML reads as text is skipped to its end tag, to be safe."""
    depth = 1
    position = content_start
    while (lt := text.find("<", position)) != -1:
        markup = _markup_at(text, lt, foreign=True)
        end = markup.end
        if end is None:
            return None
        if markup.name == name and markup.kind == "end":
            depth -= 1
            if depth == 0:
                return end
        elif markup.kind == "start" and not markup.self_closing:
            if markup.name == name:
                depth += 1
            elif markup.name in _INTEGRATION_POINTS:
                end = _layout(text, end, until=markup.name).stopped_at
                if end is None:
                    return None
            elif markup.name in _TEXT_ELEMENTS:
                end = _element_end(text, end, markup.name)
                if end is None:
                    return None
        position = end
    return None
