import json
import pathlib

import pytest

import peop
from peop.sources import given

_RELAY = {"source": "relay", "id": "u123", "name": "Caleb Gregory", "email": "caleb@example.com"}
_CALEB = peop.Identity("Caleb Gregory", peop.IdentityKey("relay", "u123"), "caleb@example.com")


def test_an_identity_is_read_from_what_a_program_gives() -> None:
    without_email = {"source": "relay", "id": "u123", "name": " Caleb Gregory "}

    assert given.from_json(_RELAY) == _CALEB
    assert given.from_json(without_email) == peop.Identity("Caleb Gregory", _CALEB.key)


@pytest.mark.parametrize(
    "raw",
    [
        {**_RELAY, "source": "../../evil"},
        {**_RELAY, "source": "config"},
        {**_RELAY, "source": "system"},
        {**_RELAY, "source": "lemonaid"},  # lemons' identities, never a person's
        {**_RELAY, "id": ""},
        {**_RELAY, "name": "  "},
        {**_RELAY, "email": 7},
        "Caleb",
    ],
)
def test_what_isn_t_an_identity_is_refused(raw) -> None:
    with pytest.raises(ValueError):
        given.from_json(raw)


def test_the_latest_given_for_a_source_replaces_the_one_before(tmp_path) -> None:
    renamed = peop.Identity("Caleb G", _CALEB.key)
    given.remember(tmp_path, _CALEB)

    given.remember(tmp_path, renamed)

    assert given.who_am_i(given.Given(tmp_path, "relay")) == renamed
    assert [path.name for path in tmp_path.iterdir()] == ["relay.json"]


def test_the_file_is_the_one_marj_0_6_0_wrote_and_read(tmp_path) -> None:
    given.remember(tmp_path, _CALEB)

    assert (tmp_path / "relay.json").read_text() == (
        '{"source": "relay", "name": "Caleb Gregory", "id": "u123", "email": "caleb@example.com"}'
    )


@pytest.mark.parametrize(
    "identity",
    [peop.Identity("Caleb G"), peop.Identity("Hilly", peop.IdentityKey("lemonaid", "HillyHad.x"))],
    ids=["no key", "a lemon"],
)
def test_an_identity_no_program_may_give_isn_t_kept(tmp_path, identity) -> None:
    with pytest.raises(ValueError):
        given.remember(tmp_path, identity)

    assert list(tmp_path.iterdir()) == []


def _write(directory: pathlib.Path, name: str, text: str) -> None:
    (directory / f"{name}.json").write_text(text)


@pytest.mark.parametrize(
    ("source", "text"),
    [
        ("relay", "not json"),
        ("relay", "[]"),
        ("relay", json.dumps({**_RELAY, "source": "entra"})),
        ("lemonaid", json.dumps({**_RELAY, "source": "lemonaid"})),
    ],
    ids=["not JSON", "not an object", "another source's", "a lemon"],
)
def test_a_file_that_doesn_t_hold_the_source_s_identity_knows_nobody(
    tmp_path, source, text
) -> None:
    _write(tmp_path, source, text)

    assert given.who_am_i(given.Given(tmp_path, source)) is None


def test_a_source_s_name_can_t_reach_outside_the_directory(tmp_path) -> None:
    inside = tmp_path / "identities"
    inside.mkdir()
    _write(tmp_path, "relay", json.dumps(_RELAY))

    assert given.who_am_i(given.Given(inside, "../relay")) is None


def test_every_source_given_is_listed_and_no_other_file(tmp_path) -> None:
    given.remember(tmp_path, _CALEB)
    given.remember(tmp_path, peop.Identity("Caleb G", peop.IdentityKey("entra", "c1")))
    _write(tmp_path, "lemonaid", json.dumps({**_RELAY, "source": "lemonaid"}))
    _write(tmp_path, ".relay.k2x", json.dumps(_RELAY))  # a write that didn't finish
    (tmp_path / "notes.txt").touch()

    result = given.list_given(tmp_path)

    assert result == [given.Given(tmp_path, "entra"), given.Given(tmp_path, "relay")]


def test_with_no_directory_no_source_is_listed(tmp_path) -> None:
    assert given.list_given(tmp_path / "missing") == []
