from marj import lemonaid_inbox


def _row(channel: str, *keys: str) -> lemonaid_inbox.Row:
    return lemonaid_inbox.Row(channel, "", frozenset(keys), "summary", "title")


def test_only_a_row_whose_keys_changed_is_shown_and_one_with_none_left_is_cleared() -> None:
    unchanged, changed, new = _row("a", "1"), _row("b", "2", "3"), _row("c", "4")

    result = lemonaid_inbox.plan({"a": ["1"], "b": ["2"], "gone": ["5"]}, [unchanged, changed, new])

    assert result == lemonaid_inbox.Plan(to_show=[changed, new], to_clear=["gone"])
