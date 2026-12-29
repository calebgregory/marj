from marj import lemonaid_inbox

from .shared import PATH, entry


def test_a_known_lemon_s_messages_get_a_row_under_it_and_the_rest_one_under_no_lemon() -> None:
    peters = entry("p1@1", at="2026-12-01T00:01:00Z")
    hillys = entry(
        "h1@2", name="HillyHad (Author)", identity="lemonaid:Hilly.work", at="2026-12-01T00:02:00Z"
    )
    unknown = entry(
        "e1@3", name="Gone (Author)", identity="lemonaid:Gone.work", at="2026-12-01T00:01:30Z"
    )

    result = lemonaid_inbox.rows(PATH, [peters, hillys, unknown], {"Hilly.work": "claude:hilly"})

    assert result == [
        lemonaid_inbox.Row(
            channel="marj:|/notes/plan.md",
            under="",
            keys=frozenset({"p1@1", "e1@3"}),
            summary="Gone (Author): yes",
            title="↳ 💬 plan.md · 2 unread",
        ),
        lemonaid_inbox.Row(
            channel="marj:claude:hilly|/notes/plan.md",
            under="claude:hilly",
            keys=frozenset({"h1@2"}),
            summary="HillyHad (Author): yes",
            title="↳ 💬 plan.md · 1 unread",
        ),
    ]


def test_a_row_says_what_kint_says_of_its_newest_message() -> None:
    resolution = entry(
        "resolution:k7q@2:Peter",
        at="2026-12-01T00:02:00Z",
        kind="resolution",
        said="Peter resolved: grams?",
    )

    result = lemonaid_inbox.rows(PATH, [entry("p1@1"), resolution], {})

    assert [row.summary for row in result] == ["Peter resolved: grams?"]


def test_a_message_signed_by_another_source_goes_under_no_lemon() -> None:
    relay = entry("r1@1", identity="relay:u9")

    result = lemonaid_inbox.rows(PATH, [relay], {"u9": "claude:u9"})

    assert [row.under for row in result] == [""]
