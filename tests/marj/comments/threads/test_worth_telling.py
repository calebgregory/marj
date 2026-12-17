from marj.comments import parse, threads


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
