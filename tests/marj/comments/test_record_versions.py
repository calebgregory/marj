import pytest

from marj.comments import record_versions


@pytest.mark.parametrize(
    ("record", "version"),
    [
        ({"id": "k7q", "author": "a"}, 1),
        ({"resolves": "k7q", "author": "a"}, 1),
        ({"kind": "comment", "id": "k7q"}, 2),
        ({"kind": "comment", "v": 3}, 3),
        ({"kind": "comment", "v": 0}, None),
        ({"kind": "comment", "v": "3"}, None),
        ({"kind": "comment", "v": True}, None),
    ],
)
def test_a_record_s_version_is_its_v_else_told_by_whether_it_names_its_kind(
    record: dict[str, object], version: int | None
) -> None:
    assert record_versions.version_of(record) == version


@pytest.mark.parametrize(
    ("version_1", "version_2"),
    [
        (
            {"id": "k7q", "author": "a", "at": "t", "body": "b"},
            {"kind": "comment", "id": "k7q", "author": "a", "at": "t", "body": "b"},
        ),
        (
            {"resolves": "k7q", "author": "a", "at": "t"},
            {"kind": "resolution", "resolves": "k7q", "author": "a", "at": "t"},
        ),
    ],
)
def test_version_1_records_are_given_the_kind_their_fields_imply(
    version_1: dict[str, object], version_2: dict[str, object]
) -> None:
    result = record_versions.upgrade(version_1)

    assert result == version_2
    assert list(result) == list(version_2)  # `kind` first, as we write it


def test_a_current_record_comes_back_as_it_is() -> None:
    record = {"kind": "identity", "key": "relay:u1", "name": "A", "at": "t"}

    assert record_versions.upgrade(record) == record


def test_a_record_later_than_ours_is_too_new_to_read() -> None:
    result = record_versions.upgrade({"kind": "comment", "v": record_versions.CURRENT + 1})

    assert result == record_versions.TooNew(record_versions.CURRENT + 1)


def test_every_version_before_ours_has_a_step_to_the_next() -> None:
    assert set(record_versions._STEPS) == set(range(1, record_versions.CURRENT))
