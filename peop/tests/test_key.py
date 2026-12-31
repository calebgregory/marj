import pytest

import peop


def test_a_key_s_text_reads_back_as_the_key() -> None:
    key = peop.IdentityKey("relay", "u:123")

    assert key.text() == "relay:u:123"
    assert peop.identity_key(key.text()) == key


@pytest.mark.parametrize("text", ["", "u123", ":u123", "relay:", "Relay:u123", "../evil:u123"])
def test_text_that_isn_t_a_key_reads_as_none(text) -> None:
    assert peop.identity_key(text) is None
