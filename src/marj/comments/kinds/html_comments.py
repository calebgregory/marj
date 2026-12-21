"""What the kinds that keep marj's comments in HTML comments share, Markdown and HTML: the
threads section, one HTML comment at the end of the file, the spelling of a marker, and
what a reader sees of some HTML, to check that markers change nothing."""

import html.parser
import re
import typing as ty

from .. import lines, model, records

SECTION: ty.Final = re.compile(rf"^<!-- \[{model.KEYS}:{model.SECTION_NAME}\]\r?$", re.M)
_SECTION_END: ty.Final = "-->"

# elements whose content a browser reads as text, where `<!--` is not a comment
RAW_TEXT_ELEMENTS: ty.Final = frozenset(
    {"textarea", "title", "script", "style", "xmp", "iframe", "noembed", "noframes", "plaintext"}
)


def marker(comment_id: str, *, closing: bool = False, own_line: bool = False) -> str:
    return f"<!--[{'/' if closing else ''}{model.KEY}:{comment_id}]{':' if own_line else ''}-->"


def section_from(
    text: str, header: re.Match[str]
) -> tuple[model.Section, list[records.RecordLine], list[model.ParseError]]:
    """The section whose header `header` matched: its records run to the first `-->`, and
    only whitespace may follow that."""
    errors: list[model.ParseError] = []
    closing = text.find(_SECTION_END, header.end())
    if closing == -1:
        errors.append(_section_error(header.start(), "the threads section has no closing -->"))
        records_end = end = len(text)
    else:
        records_end = closing
        end = closing + len(_SECTION_END)
        for line_ending in ("\r\n", "\n"):
            if text.startswith(line_ending, end):
                end += len(line_ending)
                break
        if text[end:].strip():
            errors.append(_section_error(end, "text follows the threads section"))

    record_lines = [
        records.RecordLine(offset, line.strip())
        for offset, line in lines.yield_physical_lines(text, header.end() + 1, records_end)
        if line.strip()
    ]
    section = model.Section(
        start=lines.section_start(text, header.start()),
        insert_at=records_end,
        end=end,
        closed=closing != -1,
    )
    return section, record_lines, errors


def encode_record(json_line: str, newline: str) -> str:
    """We escape `>`, so a body can't close the section's HTML comment."""
    return json_line.replace(">", "\\u003e") + newline


def new_section(record_line: str, newline: str) -> str:
    return f"{newline}<!-- {model.SECTION_HEADER}{newline}{record_line}-->{newline}"


def _section_error(offset: int, message: str) -> model.ParseError:
    return model.ParseError(offset, message, "section")


class _Shown(html.parser.HTMLParser):
    """What a reader sees of some HTML: its tags with their attributes, and its text, with
    comment nodes and empty `<wbr>`s left out. Parsing, not pattern matching, so a marker
    that landed inside a tag's attribute shows up as a changed attribute."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[tuple[str, ...]] = []
        # the open element whose content a browser reads as text, to its own end tag
        self.raw_text: str | None = None

    # Some Python versions' parsers report tags and comments inside a textarea or title as
    # tags and comments; a browser reads everything up to that element's own end tag as
    # text (all of the rest, for plaintext), so we decide it ourselves.

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.raw_text:
            self.handle_data(self.get_starttag_text() or f"<{tag}>")
            return
        if tag in RAW_TEXT_ELEMENTS:
            self.raw_text = tag
        if tag != "wbr" or attrs:  # only the bare `<wbr>` Markdown's workaround writes
            self.parts.append(("start", tag, repr(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if self.raw_text and (tag != self.raw_text or tag == "plaintext"):
            self.handle_data(f"</{tag}>")
            return
        self.raw_text = None
        self.parts.append(("end", tag))

    def handle_comment(self, data: str) -> None:
        if self.raw_text:
            self.handle_data(f"<!--{data}-->")

    def handle_data(self, data: str) -> None:
        if self.parts and self.parts[-1][0] == "text":
            self.parts[-1] = ("text", self.parts[-1][1] + data)
        else:
            self.parts.append(("text", data))


def shown(html_text: str) -> list[tuple[str, ...]]:
    """What a reader sees of `html_text`, as a list to compare (see `_Shown`)."""
    parser = _Shown()
    parser.feed(html_text)
    parser.close()
    # a comment on a line of its own leaves its line break behind as text; whitespace
    # between blocks never shows, so it doesn't count
    return [p for p in parser.parts if p[0] != "text" or p[1].strip()]
