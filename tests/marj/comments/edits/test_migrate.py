import pytest

from marj.comments import edits, parse

_ROOT = '{"id": "SleepRib", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a > b"}'
_REPLY = '{"id": "GroupHad", "re": "SleepRib", "author": "d", "at": "2026-12-11T16:12:36Z", "body": "y", "by": "lemon"}'
_RESOLUTION = '{"resolves": "SleepRib", "author": "c", "at": "2026-12-11T16:13:36Z"}'
_OWN_LINE = '{"id": "FoxBat", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "z"}'
_LIST = '{"id": "MossCap", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "w"}'


def test_a_markdown_file_is_rewritten_in_todays_markers_ids_and_header() -> None:
    text = (
        "We drop <!-- [lma:SleepRib] -->the row<!-- [/lma:SleepRib] --> here.\n"
        "\n<!-- [lma:FoxBat]: -->\n```\ncode\n```\n<!-- [/lma:FoxBat]: -->\n"
        "\n- <wbr><!-- [lma:MossCap] wbr -->item<!-- [/lma:MossCap] -->\n"
        "\nAn example: `<!-- [lma:Code] -->`\n"
        f"\n<!-- [lma:threads]\n{_ROOT}\n{_REPLY}\n{_OWN_LINE}\n{_LIST}\n{_RESOLUTION}\n-->\n"
    )

    migrated = edits.migrate(text, "markdown")

    new = migrated.new_by_old
    assert set(new) == {"SleepRib", "GroupHad", "FoxBat", "MossCap"}
    assert len(set(new.values())) == 4
    root, reply, own, item = new["SleepRib"], new["GroupHad"], new["FoxBat"], new["MossCap"]
    assert migrated.text == (
        f"We drop <!--[marj:{root}]-->the row<!--[/marj:{root}]--> here.\n"
        f"\n<!--[marj:{own}]:-->\n```\ncode\n```\n<!--[/marj:{own}]:-->\n"
        f"\n- <wbr><!--[marj:{item}] wbr-->item<!--[/marj:{item}]-->\n"
        "\nAn example: `<!-- [lma:Code] -->`\n"
        "\n<!-- [marj:threads]\n"
        f'{{"kind": "comment", "id": "{root}", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a \\u003e b"}}\n'
        f'{{"kind": "comment", "id": "{reply}", "re": "{root}", "author": "d", "at": "2026-12-11T16:12:36Z",'
        ' "body": "y", "by": "lemon"}\n'
        f'{{"kind": "comment", "id": "{own}", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "z"}}\n'
        f'{{"kind": "comment", "id": "{item}", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "w"}}\n'
        f'{{"kind": "resolution", "resolves": "{root}", "author": "c", "at": "2026-12-11T16:13:36Z"}}\n'
        "-->\n"
    )


def test_a_python_file_keeps_its_indentation_and_line_endings() -> None:
    text = (
        "def f():\r\n    # [lma:SleepRib]\r\n    x = 1\r\n    # [/lma:SleepRib]\r\n"
        f"\r\n# [lma:threads]\r\n# {_ROOT}\r\n"
    )

    migrated = edits.migrate(text, "python")

    new_id = migrated.new_by_old["SleepRib"]
    current_root = _ROOT.replace("{", '{"kind": "comment", ', 1)
    assert migrated.text == (
        f"def f():\r\n    # [marj:{new_id}]\r\n    x = 1\r\n    # [/marj:{new_id}]\r\n"
        f"\r\n# [marj:threads]\r\n# {current_root.replace('SleepRib', new_id)}\r\n"
    )


def test_ids_marj_writes_keep_and_a_migrated_file_comes_back_unchanged() -> None:
    text = (
        "<!-- [marj:k7q] -->One<!-- [/marj:k7q] --> <!--[lma:SleepRib]-->two<!--[/lma:SleepRib]-->\n"
        f"\n<!-- [lma:threads]\n{_ROOT}\n{_ROOT.replace('SleepRib', 'k7q')}\n-->\n"
    )

    once = edits.migrate(text, "markdown")
    twice = edits.migrate(once.text, "markdown")

    assert set(once.new_by_old) == {"SleepRib"}
    assert once.text.startswith("<!--[marj:k7q]-->One<!--[/marj:k7q]-->")
    assert twice == edits.Migrated(once.text, {})
    assert parse.parse(once.text, "markdown").errors == ()


@pytest.mark.parametrize(
    ("text", "kind"), [("No comments here.\n", "markdown"), ("x = 1\n", "python")]
)
def test_a_file_without_comments_is_unchanged(text: str, kind: str) -> None:
    assert edits.migrate(text, kind) == edits.Migrated(text, {})  # type: ignore[arg-type]


def test_a_root_and_a_reply_with_one_id_migrate_without_a_crash() -> None:
    root = '{"id": "SleepRib", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a"}'
    reply = '{"id": "SleepRib", "re": "SleepRib", "author": "d", "at": "2026-12-11T16:12:36Z", "body": "b"}'
    text = f"Text.\n\n<!-- [lma:threads]\n{root}\n{reply}\n-->\n"

    migrated = edits.migrate(text, "markdown")

    new_id = migrated.new_by_old["SleepRib"]
    assert [(c.id, c.re) for c in parse.parse(migrated.text, "markdown").comments] == [
        (new_id, None),
        (new_id, new_id),
    ]


def test_an_id_shorter_than_three_characters_gets_a_new_one() -> None:
    record = '{"id": "ab", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a"}'
    text = f"<!--[marj:ab]-->Word<!--[/marj:ab]-->\n\n<!-- [marj:threads]\n{record}\n-->\n"

    migrated = edits.migrate(text, "markdown")

    assert set(migrated.new_by_old) == {"ab"} and len(migrated.new_by_old["ab"]) == 3


def test_a_record_a_later_marj_wrote_is_left_as_written() -> None:
    later = '{"kind": "comment", "v": 3, "id": "k7q", "author": "c", "at": "2026-12-11T16:11:36Z"}'
    text = f"<!--[marj:k7q]-->One<!--[/marj:k7q]-->\n\n<!-- [marj:threads]\n{_ROOT.replace('SleepRib', 'k7q')}\n{later}\n-->\n"

    migrated = edits.migrate(text, "markdown")

    assert f"\n{later}\n" in migrated.text
    assert '{"kind": "comment", "id": "k7q"' in migrated.text


def test_ids_dont_change_in_a_file_holding_records_a_later_marj_wrote() -> None:
    later = '{"kind": "comment", "v": 3, "id": "SleepRib", "author": "c"}'
    text = (
        f"<!--[marj:SleepRib]-->One<!--[/marj:SleepRib]-->\n\n<!-- [marj:threads]\n{later}\n-->\n"
    )

    with pytest.raises(ValueError, match="later marj"):
        edits.migrate(text, "markdown")


def test_only_the_header_is_renamed_not_a_record_that_quotes_it() -> None:
    later = '{"kind": "poll", "title": "[lma:threads]"}'
    current = _ROOT.replace("SleepRib", "k7q").replace("{", '{"kind": "comment", ', 1)
    text = (
        f"<!--[marj:k7q]-->One<!--[/marj:k7q]-->\n\n<!-- [marj:threads]\n{current}\n{later}\n-->\n"
    )

    migrated = edits.migrate(text, "markdown")

    assert migrated.text == text


def test_a_record_that_names_version_1_is_written_in_version_2_without_it() -> None:
    old = '{"v": 1, "id": "k7q", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a"}'
    text = f"<!--[marj:k7q]-->One<!--[/marj:k7q]-->\n\n<!-- [marj:threads]\n{old}\n-->\n"

    migrated = edits.migrate(text, "markdown")

    assert (
        '{"kind": "comment", "id": "k7q", "author": "c", "at": "2026-12-11T16:11:36Z", "body": "a"}'
        in migrated.text
    )


def test_a_migrated_comment_keeps_its_mentions_as_written_the_ignored_ones_too() -> None:
    mentions = '{"sam": "relay:u1", "pat lee": "relay:u2", "x": 1}'
    mentioning = _ROOT.replace("}", f', "mentions": {mentions}}}')
    text = f"x = 1\n\n# [lma:threads]\n# {mentioning}\n"

    migrated = edits.migrate(text, "python")

    assert f'"mentions": {mentions}' in migrated.text
    assert migrated.new_by_old.keys() == {"SleepRib"}
