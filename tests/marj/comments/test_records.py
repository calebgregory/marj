import pytest

from marj.comments import model, records


def _nested(depth: int, innermost: object) -> dict[str, object]:
    value = innermost
    for _ in range(depth):
        value = [value]
    return {"id": "Deep", "extra": value}


def test_the_unicode_check_walks_any_depth_without_recursion() -> None:
    assert records._is_unicode(_nested(10_000, "fine")) is True
    assert records._is_unicode(_nested(10_000, "\ud800")) is False


def _read(*records_: str) -> records.Read:
    return records.read([records.RecordLine(i * 1000, r) for i, r in enumerate(records_)])


def test_records_of_kinds_and_versions_we_dont_know_are_skipped_not_errors() -> None:
    result = _read(
        '{"kind": "reaction", "on": "k7q", "emoji": "+1"}',
        '{"kind": "comment", "v": 3, "id": "k7q"}',
    )

    assert result.errors == []
    assert result.skipped == (
        model.SkippedRecord(0, "reaction", 2, frozenset({"k7q"})),
        model.SkippedRecord(1000, "comment", 3, frozenset({"k7q"})),
    )


def test_an_identity_record_is_read_with_its_key() -> None:
    result = _read(
        '{"kind": "identity", "key": "relay:u1", "name": "Alex", "email": "a@example.com",'
        ' "at": "2026-12-22T10:00:00Z"}'
    )

    assert result.identities == (
        model.IdentityRecord(
            key=model.IdentityKey("relay", "u1"),
            name="Alex",
            at="2026-12-22T10:00:00Z",
            email="a@example.com",
        ),
    )


@pytest.mark.parametrize(
    ("line", "message"),
    [
        ('{"kind": "identity", "key": "u1", "name": "A", "at": "2026-12-22T10:00:00Z"}', "key"),
        ('{"kind": "identity", "key": "relay:u1", "at": "2026-12-22T10:00:00Z"}', "no name"),
        (
            '{"kind": "comment", "id": "k7q", "author": "a", "who": "u1",'
            ' "at": "2026-12-22T10:00:00Z", "body": "b"}',
            "`who`",
        ),
        ('{"v": 2, "id": "k7q", "author": "a", "at": "2026-12-22T10:00:00Z", "body": "b"}', "kind"),
        ('{"kind": "comment", "v": "two"}', "`v`"),
    ],
)
def test_a_malformed_record_of_a_kind_we_know_is_an_error(line: str, message: str) -> None:
    result = _read(line)

    assert len(result.errors) == 1 and message in result.errors[0].message
