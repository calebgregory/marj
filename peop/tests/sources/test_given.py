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


_EVERYONE = [
    {"id": "u123", "name": "Caleb Gregory", "handle": "caleb.gregory", "email": "c@example.com"},
    {"id": "u9", "name": "Sam Lee"},
]


def test_a_list_given_replaces_the_one_before_whole(tmp_path) -> None:
    relay = given.Given(tmp_path, "relay")
    given.remember_everyone(tmp_path, "relay", _EVERYONE)
    first = given.list_identities(relay)

    result = given.remember_everyone(
        tmp_path, "relay", [{"id": "u7", "name": "Pat", "handle": "pat"}]
    )

    assert first == [
        peop.Identity(
            "Caleb Gregory", peop.IdentityKey("relay", "u123"), "c@example.com", "caleb.gregory"
        ),
        peop.Identity("Sam Lee", peop.IdentityKey("relay", "u9")),
    ]
    assert result == given.Kept(1, 0)
    assert given.list_identities(relay) == [
        peop.Identity("Pat", peop.IdentityKey("relay", "u7"), handle="pat")
    ]
    assert [path.name for path in tmp_path.iterdir()] == ["relay.everyone.json"]


def test_only_the_user_can_read_what_was_given(tmp_path) -> None:
    given.remember(tmp_path, _CALEB)
    given.remember_everyone(tmp_path, "relay", _EVERYONE)

    modes = {path.name: path.stat().st_mode & 0o777 for path in tmp_path.iterdir()}

    assert modes == {"relay.json": 0o600, "relay.everyone.json": 0o600}


def test_a_list_and_who_the_user_is_are_kept_apart(tmp_path) -> None:
    relay = given.Given(tmp_path, "relay")

    given.remember_everyone(tmp_path, "relay", _EVERYONE)

    assert given.who_am_i(relay) is None
    assert given.list_given(tmp_path) == [relay]


@pytest.mark.parametrize(
    "bad",
    [
        {"name": "No id"},
        {"id": "u8"},
        {"id": "u8", "name": "Pat \ud800"},
        {"id": "u8\udfff", "name": "Pat"},
        "u8",
    ],
)
def test_an_entry_that_isn_t_an_identity_is_left_out_and_counted(tmp_path, bad) -> None:
    result = given.remember_everyone(tmp_path, "relay", [bad, *_EVERYONE])

    assert result == given.Kept(2, 1)
    assert len(given.list_identities(given.Given(tmp_path, "relay"))) == 2


@pytest.mark.parametrize(
    ("source", "raw"),
    [
        ("relay", {"id": "u9", "name": "Sam"}),
        ("relay", None),
        ("relay", []),
        ("relay", [{"uid": "u9"}, {"uid": "u7"}]),
        ("relay", [{"id": "u9", "name": "Sam"}, {"id": "u7", "name": "Pat", "handle": "+"}]),
        ("relay", [{"id": "u9", "name": "Pat"}, {"id": "u9", "name": "Sam"}]),
        ("../relay", _EVERYONE),
        ("lemonaid", _EVERYONE),
    ],
    ids=[
        "not a list",
        "nothing",
        "nobody",
        "no identity in it",
        "no usable handle",
        "one id for two",
        "a path",
        "lemons",
    ],
)
def test_what_isn_t_a_list_of_a_source_s_people_is_refused_and_the_last_one_kept(
    tmp_path, source, raw
) -> None:
    given.remember_everyone(tmp_path, "relay", _EVERYONE)

    with pytest.raises(ValueError):
        given.remember_everyone(tmp_path, source, raw)

    assert len(given.list_identities(given.Given(tmp_path, "relay"))) == 2


@pytest.mark.parametrize("handle", ["pat lee", "@pat", "pat.", "", "pat/lee", "+", "_", 7])
def test_someone_whose_handle_isn_t_one_is_kept_without_it(tmp_path, handle) -> None:
    result = given.remember_everyone(
        tmp_path, "relay", [{"id": "u8", "name": "Pat", "handle": handle}, *_EVERYONE]
    )

    assert result == given.Kept(3, 0)
    assert given.list_identities(given.Given(tmp_path, "relay"))[0] == peop.Identity(
        "Pat", peop.IdentityKey("relay", "u8")
    )


@pytest.mark.parametrize("text", ["not json", "{}", "7", '[{"id": "u9"}]'])
def test_a_list_that_can_t_be_read_knows_nobody(tmp_path, text) -> None:
    (tmp_path / "relay.everyone.json").write_text(text)

    assert given.list_identities(given.Given(tmp_path, "relay")) == []


def test_one_row_given_twice_counts_once(tmp_path) -> None:
    result = given.remember_everyone(tmp_path, "relay", [*_EVERYONE, *_EVERYONE])

    assert result == given.Kept(2, 0)


def test_two_people_who_share_the_only_handle_still_replace_the_list(tmp_path) -> None:
    given.remember_everyone(tmp_path, "relay", _EVERYONE)

    given.remember_everyone(
        tmp_path,
        "relay",
        [{"id": "u7", "name": "Pat", "handle": "p"}, {"id": "u8", "name": "Pam", "handle": "p"}],
    )

    relay = peop.Source(given, given.Given(tmp_path, "relay"))
    assert [each.name for each in peop.find("p", [relay])] == ["Pat", "Pam"]
