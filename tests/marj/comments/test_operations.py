import pytest

from marj.comments import edits, model, operations, parse


@pytest.mark.parametrize(
    ("text", "lines", "selected"),
    [
        ("a\n\nb\n", "2", ""),
        ("a\nbc\n", "2", "bc"),
        ("a\r\nbc\r\n", "1-2", "a\r\nbc"),
        ("a\nbc", "2", "bc"),
        ("a\r\n", "1", "a"),
    ],
)
def test_lines_select_whole_lines_without_their_last_line_ending(text, lines, selected) -> None:
    start, end = operations.line_range(text, lines)

    assert text[start:end] == selected


@pytest.mark.parametrize(
    ("text", "lines"), [("a\n", "2"), ("a\r\n", "2"), ("", "1"), ("a\nb", "2-1")]
)
def test_lines_past_the_last_line_are_refused(text, lines) -> None:
    with pytest.raises(ValueError):
        operations.line_range(text, lines)


_FILE = (
    "x = 1\n"
    "\n"
    "# [marj:threads]\n"
    '# {"id": "SleepRib", "author": "Caleb Gregory", "at": "2026-11-19T19:40:00Z", "body": "why?"}\n'
)


@pytest.mark.parametrize(
    "operation",
    [
        operations.Add("1", "BraveFig (Author)", "a note"),
        operations.Reply("SleepRib", "BraveFig (Author)", "because"),
        operations.Resolve("SleepRib", "BraveFig (Author)"),
        operations.Strip(),
    ],
)
def test_an_operation_survives_its_json(operation) -> None:
    assert operations.from_json(operations.to_json(operation)) == operation


@pytest.mark.parametrize(
    "data",
    [
        {"op": "reply", "re": "SleepRib"},
        {"op": "drop"},
        {"op": "resolve", "id": 1, "author": "x"},
        {"op": "delete", "id": "SleepRib"},  # deleting is the editor's alone, never a lemon's
    ],
)
def test_anything_else_is_not_an_operation(data) -> None:
    with pytest.raises(ValueError):
        operations.from_json(data)


@pytest.mark.parametrize(
    "operation",
    [
        operations.Add("1", "BraveFig (Author)", "a note"),
        operations.Reply("SleepRib", "BraveFig (Author)", "because"),
        operations.Resolve("SleepRib", "BraveFig (Author)"),
        operations.Strip(),
    ],
)
def test_an_operation_has_landed_once_its_edits_are_applied(operation) -> None:
    at = "2026-11-19T20:00:00Z"
    planned, comment_id = operations.edits_for(operation, _FILE, "python", at=at)
    applied = edits.apply(_FILE, planned)

    assert not operations.landed(operation, _FILE, "python", at=at, comment_id=comment_id)
    assert operations.landed(operation, applied, "python", at=at, comment_id=comment_id)


def test_the_same_reply_tried_again_with_its_id_is_refused_rather_than_written_twice() -> None:
    reply = operations.Reply("SleepRib", "BraveFig (Author)", "because")
    planned, comment_id = operations.edits_for(reply, _FILE, "python")

    with pytest.raises(ValueError):
        operations.edits_for(reply, edits.apply(_FILE, planned), "python", comment_id=comment_id)


@pytest.mark.parametrize(
    "operation",
    [
        operations.Add("1", "MotorHoe (Author)", "why?"),
        operations.Reply("Root", "MotorHoe (Author)", "because"),
    ],
)
def test_a_comment_an_operation_writes_is_marked_as_a_lemon_s(operation) -> None:
    text = edits.apply(
        "x = 1\n",
        edits.add_comment(
            "x = 1\n", "python", 0, 0, author="Sam", body="hi", comment_id="Root"
        ).edits,
    )

    planned, comment_id = operations.edits_for(operation, text, "python")

    written = parse.parse(edits.apply(text, planned), "python").comment(comment_id)
    assert written.by_lemon is True
    assert parse.parse(text, "python").comment("Root").by_lemon is False


def test_a_lemon_s_resolution_says_a_lemon_wrote_it() -> None:
    planned, _ = operations.edits_for(
        operations.Resolve("SleepRib", "BraveFig (Author)"), _FILE, "python"
    )

    [resolution] = parse.parse(edits.apply(_FILE, planned), "python").resolutions

    assert resolution.by_lemon is True


@pytest.mark.parametrize(
    "operation",
    [
        operations.Add("1", "BraveFig (Author)", "a note"),
        operations.Reply("SleepRib", "BraveFig (Author)", "because"),
        operations.Resolve("SleepRib", "BraveFig (Author)"),
    ],
)
def test_an_operation_signed_with_a_lemon_s_identity_names_it_and_lands(operation) -> None:
    at = "2026-11-19T20:00:00Z"
    who = model.IdentityKey("lemonaid", "BraveFig.some-work")

    planned, comment_id = operations.edits_for(operation, _FILE, "python", at=at, who=who)

    applied = edits.apply(_FILE, planned)
    doc = parse.parse(applied, "python")
    assert doc.identities == ()  # a lemon's name is its `author`; no record that 0.5.0 can't read
    assert who in [r.who for r in (*doc.comments, *doc.resolutions)]
    assert operations.landed(operation, applied, "python", at=at, comment_id=comment_id, who=who)


def test_a_lemon_s_resolution_hasn_t_landed_on_a_person_s_by_the_same_name_and_second() -> None:
    at = "2026-11-19T20:00:00Z"
    person_s = edits.resolve(
        _FILE,
        "python",
        "SleepRib",
        author="BraveFig (Author)",
        at=at,
        signer=model.Signer(model.IdentityKey("relay", "u1"), "BraveFig (Author)"),
    )
    text = edits.apply(_FILE, [person_s])

    landed = operations.landed(
        operations.Resolve("SleepRib", "BraveFig (Author)"), text, "python", at=at, comment_id=None
    )

    assert landed is False


def test_a_resolution_lands_only_with_the_identity_it_was_written_with() -> None:
    at = "2026-11-19T20:00:00Z"
    alex_1 = model.Signer(model.IdentityKey("relay", "u1"), "Alex")
    text = edits.apply(
        _FILE, [edits.resolve(_FILE, "python", "SleepRib", author="Alex", at=at, signer=alex_1)]
    )

    def landed(who: model.IdentityKey) -> bool:
        return operations.resolution_landed(
            text, "python", resolves="SleepRib", author="Alex", at=at, who=who, by_lemon=False
        )

    assert landed(alex_1.key) is True
    assert landed(model.IdentityKey("relay", "u2")) is False
