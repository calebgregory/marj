from marj.comments import model, parse, threads


def _text(*records: str) -> str:
    return "# [marj:Root]\nx = 1\n\n# [marj:threads]\n" + "".join(f"# {r}\n" for r in records)


def _comment(
    comment_id: str, author: str, *, re: str | None = None, minute: int = 0, lemon: bool = False
) -> str:
    re_field = f', "re": "{re}"' if re else ""
    by_field = ', "by": "lemon"' if lemon else ""
    return (
        f'{{"id": "{comment_id}"{re_field}, "author": "{author}", '
        f'"at": "2026-12-16T19:{minute:02}:00Z", "body": "b"{by_field}}}'
    )


def _resolution(comment_id: str) -> str:
    return f'{{"resolves": "{comment_id}", "author": "caleb", "at": "2026-12-16T20:00:00Z"}}'


def test_a_person_s_reply_in_a_thread_i_started_is_worth_telling() -> None:
    doc = parse.parse(
        _text(_comment("Root", "caleb"), _comment("Ans", "peter", re="Root", minute=1)), "python"
    )

    result = threads.worth_telling(doc, {"Ans"}, {"caleb"})

    assert [c.id for c in result] == ["Ans"]


def test_a_reply_in_a_thread_i_only_replied_in_is_worth_telling() -> None:
    doc = parse.parse(
        _text(
            _comment("Root", "peter"),
            _comment("Mine", "caleb", re="Root", minute=1),
            _comment("Back", "stephen", re="Root", minute=2),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Back"}, {"caleb"})

    assert [c.id for c in result] == ["Back"]


def test_a_thread_i_never_wrote_in_tells_me_nothing() -> None:
    doc = parse.parse(
        _text(_comment("Root", "peter"), _comment("Ans", "stephen", re="Root", minute=1)), "python"
    )

    result = threads.worth_telling(doc, {"Root", "Ans"}, {"caleb"})

    assert result == []


def test_my_own_comments_and_lemons_replies_tell_me_nothing() -> None:
    doc = parse.parse(
        _text(
            _comment("Root", "caleb"),
            _comment("Mine", "caleb", re="Root", minute=1),
            _comment("Lemon", "SleepRib (Author)", re="Root", minute=2, lemon=True),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Mine", "Lemon"}, {"caleb"})

    assert result == []


def test_a_reply_in_a_resolved_thread_tells_me_nothing() -> None:
    doc = parse.parse(
        _text(
            _comment("Root", "caleb"),
            _comment("Ans", "peter", re="Root", minute=1),
            _resolution("Root"),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Ans"}, {"caleb"})

    assert result == []


def test_only_comments_named_new_are_told() -> None:
    doc = parse.parse(
        _text(
            _comment("Root", "caleb"),
            _comment("Old", "peter", re="Root", minute=1),
            _comment("New", "peter", re="Root", minute=2),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"New"}, {"caleb"})

    assert [c.id for c in result] == ["New"]


def test_a_thread_i_started_under_another_name_is_still_mine_by_my_identity() -> None:
    # Started in Obsidian, signed with the Relay identity; read in nvim, signed `caleb`.
    doc = parse.parse(
        _text(
            _identity_record("u1", "Caleb Gregory"),
            _with_identity("Root", "Caleb Gregory", "u1"),
            _comment("Ans", "peter", re="Root", minute=1),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Ans"}, {"caleb", _relay("u1")})

    assert [c.id for c in result] == ["Ans"]


def _relay(relay_id: str) -> model.IdentityKey:
    return model.IdentityKey("relay", relay_id)


def _identity_record(relay_id: str, name: str) -> str:
    return (
        f'{{"kind": "identity", "key": "relay:{relay_id}", "name": "{name}", '
        '"at": "2026-12-16T18:00:00Z"}'
    )


def _with_identity(
    comment_id: str, author: str, relay_id: str, *, re: str | None = None, minute: int = 0
) -> str:
    re_field = f', "re": "{re}"' if re else ""
    return (
        f'{{"kind": "comment", "id": "{comment_id}"{re_field}, "author": "{author}", '
        f'"who": "relay:{relay_id}", '
        f'"at": "2026-12-16T19:{minute:02}:00Z", "body": "b"}}'
    )


def test_another_person_with_my_name_is_told_of_by_their_id() -> None:
    doc = parse.parse(
        _text(
            _identity_record("u1", "Alex"),
            _identity_record("u2", "Alex"),
            _with_identity("Root", "Alex", "u1"),
            _with_identity("Ans", "Alex", "u2", re="Root", minute=1),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Ans"}, {"Alex", _relay("u1")})

    assert [c.id for c in result] == ["Ans"]


def test_a_thread_i_started_before_a_rename_is_still_mine_by_my_id() -> None:
    doc = parse.parse(
        _text(
            _identity_record("u1", "Alex Old"),
            _with_identity("Root", "Alex Old", "u1"),
            _comment("Ans", "peter", re="Root", minute=1),
        ),
        "python",
    )

    result = threads.worth_telling(doc, {"Ans"}, {"Alex New", _relay("u1")})

    assert [c.id for c in result] == ["Ans"]
