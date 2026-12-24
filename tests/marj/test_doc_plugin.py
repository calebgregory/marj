"""`marj doc-plugin`: marj's comments as lemonaid's document plugin protocol sees them."""

import io
import json

from marj import doc_plugin
from marj.comments import edits

_AT = "2026-11-30T10:00:00Z"


def _commented(text: str, *, author: str, body: str = "why?", comment_id: str = "Root") -> str:
    added = edits.add_comment(
        text, "markdown", 0, 6, author=author, body=body, at=_AT, comment_id=comment_id
    )
    return edits.apply(text, added.edits)


def test_a_comment_waiting_on_the_reader_is_a_waiting_thread_with_how_to_answer() -> None:
    text = _commented("Review this.\n", author="Caleb Gregory")

    said = doc_plugin.answer("threads", "/notes/guide.md", text, {"HillyHad (Author)"})

    lines = said.splitlines()
    assert lines[0].startswith("note Ids: Root. Read them with their code: marj comments list")
    assert lines[1].startswith("thread Root:")
    assert lines[2:] == [
        "last Caleb Gregory",
        "waiting",
        "gist Caleb Gregory [Root]: why?",
        "text Caleb Gregory [Root, new thread]:",
        "text why?",
        "span 27 33",
        "resolvable",
        "comment Caleb Gregory",
        f"at {_AT}",
        "body why?",
    ]
    assert text[27:33] == "Review"


def test_the_reader_s_own_comment_is_a_thread_that_doesn_t_wait() -> None:
    text = _commented("Review this.\n", author="HillyHad (Author)")

    said = doc_plugin.answer("threads", "/notes/guide.md", text, {"Hilly Had (Author)"})

    assert "waiting" not in said.splitlines()
    assert "last HillyHad (Author)" in said.splitlines()


def test_threads_it_cant_read_whole_are_reported_incomplete() -> None:
    text = _commented("Review this.\n", author="Caleb Gregory").replace(
        '"body": "why?"', '"body": why'
    )

    said = doc_plugin.answer("threads", "/notes/guide.md", text, {"Me (Author)"})

    assert said.splitlines()[0] == "incomplete"


def test_the_body_is_the_text_without_marj_s_markers_and_section() -> None:
    text = _commented("Review this.\n", author="Caleb Gregory")

    assert doc_plugin.answer("body", "/notes/guide.md", text, set()) == "Review this.\n"


def test_an_html_page_s_waiting_comment_and_body() -> None:
    page = "<p>Review this.</p>\n"
    added = edits.add_comment(
        page, "html", 3, 9, author="Caleb Gregory", body="why?", at=_AT, comment_id="Root"
    )
    text = edits.apply(page, added.edits)

    threads = doc_plugin.answer("threads", "/notes/page.html", text, {"HillyHad (Author)"})
    body = doc_plugin.answer("body", "/notes/page.html", text, set())

    assert "waiting" in threads.splitlines()
    assert "gist Caleb Gregory [Root]: why?" in threads.splitlines()
    assert body == page


def test_a_file_marj_doesn_t_read_has_no_threads_and_its_body_as_it_is() -> None:
    text = "<!--[marj:X]-->not ours\n"

    assert doc_plugin.answer("threads", "/notes/data.txt", text, set()) == ""
    assert doc_plugin.answer("body", "/notes/data.txt", text, set()) == text


def test_it_says_hello_then_answers_each_request_in_turn() -> None:
    text = _commented("Review this.\n", author="Caleb Gregory").encode()
    stdin = io.BytesIO(
        b"body /notes/guide.md\ntext %d\n%s" % (len(text), text)
        + b"bogus /notes/guide.md\ntext 0\n"
    )
    stdout = io.BytesIO()

    doc_plugin.serve(stdin, stdout)

    assert stdout.getvalue() == (
        b"lemonaid-doc-plugin 1\nok 13\nReview this.\nerror unknown operation bogus\n"
    )


def _section(*records: str) -> str:
    return (
        "<!--[marj:Root]-->Review this.\n\n<!-- [marj:threads]\n" + "\n".join(records) + "\n-->\n"
    )


def _record(comment_id: str, author: str, body: str, *, re: str = "", minute: int = 0) -> str:
    import json

    fields = {"id": comment_id, **({"re": re} if re else {}), "author": author}
    return json.dumps({**fields, "at": f"2026-11-30T10:{minute:02d}:00Z", "body": body})


def _records(said: str) -> list[list[str]]:
    found: list[list[str]] = []
    for line in said.splitlines():
        if line.startswith("thread "):
            found.append([])
        if found:
            found[-1].append(line)
    return found


def test_a_thread_is_one_record_whose_last_author_is_who_wrote_last() -> None:
    text = _section(
        _record("Root", "Caleb Gregory", "why?"),
        _record("One", "Ana (Reviewer)", "a note", re="Root", minute=1),
        _record("Two", "Caleb Gregory", "and?", re="Root", minute=2),
    )

    [record] = _records(doc_plugin.answer("threads", "/n.md", text, set()))

    assert "last Caleb Gregory" in record and sum(r.startswith("last ") for r in record) == 1


def test_any_change_to_a_thread_changes_its_key() -> None:
    before = _section(
        _record("Root", "Caleb Gregory", "why?"), _record("Re", "A (Author)", "x", re="Root")
    )
    edited = before.replace('"why?"', '"why not?"')

    keys = [
        _records(doc_plugin.answer("threads", "/n.md", text, set()))[0][0]
        for text in (before, edited)
    ]

    assert keys[0] != keys[1]


def test_a_chain_deeper_than_the_recursion_limit_is_read() -> None:
    chain = [_record("C0", "Me (Author)", "start")]
    chain += [
        _record(f"C{i}", "Me (Author)", "more", re=f"C{i - 1}", minute=1) for i in range(1, 1500)
    ]
    text = "<!--[marj:C0]-->Review this.\n\n<!-- [marj:threads]\n" + "\n".join(chain) + "\n-->\n"

    said = doc_plugin.answer("threads", "/n.md", text, {"Me (Author)"})

    assert said.splitlines()[0].startswith("thread C0:")


def test_a_link_is_read_as_the_kind_of_file_it_names(tmp_path) -> None:
    code = tmp_path / "code.py"
    added = edits.add_comment(
        "x = 1\n", "python", 0, 5, author="Caleb Gregory", body="why?", at=_AT
    )
    code.write_text(edits.apply("x = 1\n", added.edits))
    alias = tmp_path / "alias.md"
    alias.symlink_to(code)

    said = doc_plugin.answer("threads", str(alias), code.read_text(), {"Me (Author)"})

    assert "waiting" in said.splitlines()
    assert doc_plugin.answer("body", str(alias), code.read_text(), set()) == "x = 1\n"


def test_an_author_on_several_lines_stays_on_one_line_and_a_path_is_quoted() -> None:
    text = _section(_record("Root", "Writer\nincomplete", "why?"))

    said = doc_plugin.answer("threads", "/notes/My Guide.md", text, {"Me (Author)"})

    fields = {"thread", "last", "waiting", "gist", "text", "note", "span", "resolvable"}
    fields |= {"comment", "at", "body"}
    assert all(line.split(" ", 1)[0] in fields for line in said.splitlines()), said
    assert "marj comments reply '/notes/My Guide.md'" in said


def test_a_reply_that_starts_waiting_on_the_reader_changes_the_key() -> None:
    """Whether a reply is a lemon's decides whom it waits on, so it is part of the thread."""
    import json

    lemons = json.dumps(
        {"id": "Re", "re": "Root", "author": "B (Author)", "at": "2026-11-30T10:01:00Z",
         "body": "for Ana", "by": "lemon"}
    )  # fmt: skip
    before = _section(_record("Root", "Caleb Gregory", "why?"), lemons)
    after = before.replace(', "by": "lemon"', "")

    keys = [
        _records(doc_plugin.answer("threads", "/n.md", text, {"Me (Author)"}))[0][0]
        for text in (before, after)
    ]

    assert keys[0] != keys[1]


def test_a_thread_gives_its_passage_every_comment_in_order_and_whether_it_is_resolved() -> None:
    text = _section(
        _record("Root", "Caleb Gregory", "why?\nreally?"),
        '{"id": "One", "re": "Root", "author": "Ana (Author)", "by": "lemon",'
        ' "at": "2026-11-30T10:01:00Z", "body": "because"}',
        '{"resolves": "Root", "author": "Caleb Gregory", "at": "2026-11-30T10:02:00Z"}',
    ).replace("Review", "Review<!--[/marj:Root]-->", 1)

    [record] = _records(doc_plugin.answer("threads", "/n.md", text, set()))

    whole = record[record.index(next(r for r in record if r.startswith("span "))) :]
    assert whole == [
        "span 18 24",
        "resolved",
        "comment Caleb Gregory",
        "at 2026-11-30T10:00:00Z",
        "body why?",
        "body really?",
        "comment Ana (Author)",
        "at 2026-11-30T10:01:00Z",
        "lemon",
        "body because",
    ]
    assert text[18:24] == "Review"


def test_a_comment_body_is_given_whole_and_a_time_stays_on_one_line() -> None:
    said = "    indented code\n" + "x" * 4000 + "\nfinal\n\n"
    record = (
        '{"id": "Root", "author": "Bo", "at": "2026-12-17\\n20:00:00Z", "body": '
        + json.dumps(said)
        + "}"
    )

    [found] = _records(doc_plugin.answer("threads", "/n.md", _section(record), set()))

    assert "\n".join(r[len("body ") :] for r in found if r.startswith("body ")) == said
    assert "at 2026-12-17T20:00:00Z" in found


def test_a_time_is_given_in_the_extended_form_a_browser_reads() -> None:
    record = '{"id": "Root", "author": "Bo", "at": "20261217T200000+00:00:00", "body": "why?"}'

    [found] = _records(doc_plugin.answer("threads", "/n.md", _section(record), set()))

    assert "at 2026-12-17T20:00:00Z" in found
