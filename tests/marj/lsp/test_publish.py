import json

import pytest
from lsprotocol import types

from marj import config
from marj.comments import parse
from marj.lsp import positions, publish

_FILE = (
    "# [marj:SleepRib]\n"
    "x = 1\n"
    "# [/marj:SleepRib]\n"
    "\n"
    "# [marj:threads]\n"
    '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?\\nmore"}\n'
    '# {"id": "TinOwl", "re": "SleepRib", "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because"}\n'
    '# {"id": "MossCap", "re": "TinOwl", "author": "Caleb Gregory", "at": "2026-11-19T19:42:00Z", "body": "ok"}\n'
    '# {"resolves": "MossCap", "author": "Caleb Gregory", "at": "2026-11-19T19:43:00Z"}\n'
)


def test_a_thread_comes_in_tree_order_with_each_comment_s_depth() -> None:
    doc = parse.parse(_FILE, "python")

    params = publish.threads_params("file:///x.py", 3, _FILE, doc, positions.Codec(_FILE))

    [thread] = params["threads"]
    assert thread["anchor"] == {
        "start": {"line": 1, "character": 0},
        "end": {"line": 2, "character": 0},
    }
    assert [(c["id"], c["depth"], c["resolved"]) for c in thread["comments"]] == [
        ("SleepRib", 0, False),
        ("TinOwl", 1, False),
        ("MossCap", 2, True),
    ]


@pytest.mark.parametrize(
    ("parent_by_id", "level_by_id"),
    [
        pytest.param(
            {"Root": None, "One": "Root", "Two": "One", "Three": "Two"},
            {"Root": 0, "One": 0, "Two": 0, "Three": 0},
            id="a chain",
        ),
        pytest.param(
            {"Root": None, "One": "Root", "Two": "Root", "OneB": "One", "TwoB": "Two"},
            {"Root": 0, "One": 1, "OneB": 1, "Two": 1, "TwoB": 1},
            id="a branch at the root",
        ),
        pytest.param(
            {"Root": None, "Cups": "Root", "Third": "Cups", "Added": "Third", "Which": "Cups"},
            {"Root": 0, "Cups": 0, "Third": 1, "Added": 1, "Which": 1},
            id="a branch mid-thread",
        ),
        pytest.param(
            {
                "Root": None,
                "One": "Root",
                "Two": "Root",
                "OneA": "One",
                "OneB": "One",
                "End": "OneB",
            },
            {"Root": 0, "One": 1, "OneA": 2, "OneB": 2, "End": 2, "Two": 1},
            id="a branch inside a branch",
        ),
    ],
)
def test_a_comment_s_level_grows_only_where_its_thread_branches(
    parent_by_id: dict[str, str | None], level_by_id: dict[str, int]
) -> None:
    records = [
        {"id": id_, "re": re, "author": "A", "at": f"2026-11-19T19:4{i}:00Z", "body": "b"}
        for i, (id_, re) in enumerate(parent_by_id.items())
    ]
    lines = ["# [marj:Root]", "x = 1", "", "# [marj:threads]"]
    lines += [f"# {json.dumps({k: v for k, v in r.items() if v is not None})}" for r in records]
    text = "\n".join(lines) + "\n"

    params = publish.threads_params(
        "file:///x.py", 1, text, parse.parse(text, "python"), positions.Codec(text)
    )

    [thread] = params["threads"]
    # in tree order
    assert [(c["id"], c["level"]) for c in thread["comments"]] == list(level_by_id.items())


def test_the_threads_carry_the_config_that_clients_follow() -> None:
    doc = parse.parse(_FILE, "python")

    params = publish.threads_params(
        "file:///x.py",
        3,
        _FILE,
        doc,
        positions.Codec(_FILE),
        settings=config.Config(author="Caleb Gregory", reply_to="cursor", autosave_on_comment=True),
    )

    assert params["config"] == {"reply_to": "cursor", "autosave_on_comment": True}


def test_a_hint_at_the_anchor_gives_the_first_line_and_the_reply_count() -> None:
    doc = parse.parse(_FILE, "python")

    [hint] = publish.diagnostics(doc, positions.Codec(_FILE))

    assert hint.message == "Caleb Gregory: why? (2 replies)"
    assert hint.severity == types.DiagnosticSeverity.Hint
    assert hint.range.start == types.Position(line=1, character=0)


def test_a_format_error_is_an_error_diagnostic() -> None:
    text = "x = 1\n\n# [marj:threads]\n# not json\n"
    doc = parse.parse(text, "python")

    [error] = publish.diagnostics(doc, positions.Codec(text))

    assert error.severity == types.DiagnosticSeverity.Error
    assert error.range.start.line == 3


def test_typing_above_the_section_or_moving_an_anchor_keeps_the_threads_key() -> None:
    moved = "# a new first line\n\n" + _FILE.replace("x = 1\n", "x = 1\ny = 2\n")

    assert publish.threads_key(parse.parse(moved, "python"), moved) == publish.threads_key(
        parse.parse(_FILE, "python"), _FILE
    )


def test_a_new_resolution_or_a_lost_anchor_changes_the_threads_key() -> None:
    resolved = (
        _FILE
        + '# {"resolves": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T20:00:00Z"}\n'
    )
    unanchored = _FILE.replace("# [marj:SleepRib]\n", "").replace("# [/marj:SleepRib]\n", "")
    key = publish.threads_key(parse.parse(_FILE, "python"), _FILE)

    assert publish.threads_key(parse.parse(resolved, "python"), resolved) != key
    assert publish.threads_key(parse.parse(unanchored, "python"), unanchored) != key


@pytest.mark.parametrize(
    ("before", "after"),
    [
        # a closing marker added to a point makes it a range
        ("<!--[marj:Point]-->words\n", "<!--[marj:Point]-->words<!--[/marj:Point]-->\n"),
        # respelled for its own line, a marker carries its line
        (
            "<!--[marj:Own]-->\n```\nx\n```\n",
            "<!--[marj:Own]:-->\n```\nx\n```\n",
        ),
    ],
)
def test_a_change_to_an_anchor_s_markers_changes_the_threads_key(before: str, after: str) -> None:
    comment_id = "Point" if "Point" in before else "Own"
    section = f'\n<!-- [marj:threads]\n{{"id": "{comment_id}", "author": "A", "at": "2026-11-19T19:40:00Z", "body": "b"}}\n-->\n'
    before, after = before + section, after + section

    assert publish.threads_key(parse.parse(after, "markdown"), after) != publish.threads_key(
        parse.parse(before, "markdown"), before
    )


def test_a_thread_names_only_its_own_markers() -> None:
    text = (
        'EXAMPLE = """\n'
        "# [marj:SleepRib]\n"
        '"""\n'
        "# [marj:SleepRib]\n"
        "x = 1\n"
        "# [/marj:SleepRib]\n"
        "# [marj:TinOwl]\n"
        "\n"
        "# [marj:threads]\n"
        '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
        '# {"id": "TinOwl", "re": "SleepRib", "author": "BraveFig (Author)", "at": "2026-11-19T19:41:00Z", "body": "because"}\n'
    )

    params = publish.threads_params(
        "file:///x.py", 1, text, parse.parse(text, "python"), positions.Codec(text)
    )

    [thread] = params["threads"]
    assert thread["markers"] == [
        {
            "range": {"start": {"line": 3, "character": 0}, "end": {"line": 4, "character": 0}},
            "text": "# [marj:SleepRib]\n",
        },
        {
            "range": {"start": {"line": 5, "character": 0}, "end": {"line": 6, "character": 0}},
            "text": "# [/marj:SleepRib]\n",
        },
    ]
