import typing as ty

import peop
from peop.sources import config, given


def _everyone(directory, source: str, *people: dict[str, str]) -> peop.Source[ty.Any]:
    given.remember_everyone(directory, source, list(people))
    return peop.Source(given, given.Given(directory, source))


_CALEB = {"id": "u123", "name": "Caleb Gregory", "handle": "caleb.gregory"}
_SAM = {"id": "u9", "name": "Sam Lee", "handle": "sam"}


def test_a_handle_finds_whoever_it_names_however_it_is_capitalized(tmp_path) -> None:
    relay = _everyone(tmp_path, "relay", _CALEB, _SAM)

    result = peop.find("Caleb.Gregory", [relay])

    assert result == [
        peop.Identity("Caleb Gregory", peop.IdentityKey("relay", "u123"), handle="caleb.gregory")
    ]


def test_a_curly_apostrophe_and_a_straight_one_are_the_same(tmp_path) -> None:
    relay = _everyone(tmp_path, "relay", {"id": "u7", "name": "Pat", "handle": "o'brien"})

    assert [each.name for each in peop.find("O\u2019Brien", [relay])] == ["Pat"]


def test_a_handle_nobody_has_finds_nobody_and_part_of_one_does_neither(tmp_path) -> None:
    relay = _everyone(tmp_path, "relay", _CALEB)

    assert peop.find("pat", [relay]) == []
    assert peop.find("caleb", [relay]) == []


def test_a_handle_two_people_have_finds_both_across_sources(tmp_path) -> None:
    relay = _everyone(tmp_path, "relay", _SAM)
    slack = _everyone(tmp_path, "slack", {"id": "s1", "name": "Sam Roe", "handle": "SAM"})

    result = peop.find("sam", [relay, slack])

    assert [identity.name for identity in result] == ["Sam Lee", "Sam Roe"]


def test_someone_with_no_key_or_no_handle_can_t_be_found(tmp_path) -> None:
    no_handle = _everyone(tmp_path, "relay", {"id": "u7", "name": "pat"}, _SAM)

    assert peop.find("pat", [no_handle, peop.Source(config, "pat")]) == []


def test_everyone_two_sources_know_is_listed_once_by_key(tmp_path) -> None:
    relay = _everyone(tmp_path, "relay", _CALEB, _SAM)

    result = peop.list_identities([relay, peop.Source(config, "Caleb G"), relay])

    assert [identity.name for identity in result] == ["Caleb Gregory", "Sam Lee", "Caleb G"]
