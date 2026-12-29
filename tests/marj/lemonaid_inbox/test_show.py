"""`marj lemonaid-inbox show` and `clear`, as kint runs them, against the fake lemonaid."""

import io
import json
import os
import pathlib
import typing as ty

import pytest

from marj import cli, host, lemonaid_inbox

from ..conftest import inbox_rows
from .shared import entry

_HILLY: ty.Final = "claude:hilly"


def _run(monkeypatch, *argv: str, stdin: str = "") -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    return cli.main(["lemonaid-inbox", *argv])


def _show(monkeypatch, path: pathlib.Path, *unread) -> int:
    return _run(monkeypatch, "show", str(path), stdin=json.dumps(list(unread)))


def _dismiss(channel: str) -> None:
    rows = inbox_rows()
    rows[channel]["status"] = "read"
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))


def _note(tmp_path, name: str) -> pathlib.Path:
    note = tmp_path / name
    note.write_text("# Plan\n")
    return note.resolve()


@pytest.fixture
def path(tmp_path, monkeypatch) -> pathlib.Path:
    """A note, and a lemon, Hilly.work, that runs on claude:hilly."""
    monkeypatch.setenv("FAKE_LEMON_CHANNELS", json.dumps({"Hilly.work": _HILLY}))
    return _note(tmp_path, "plan.md")


_PETERS: ty.Final = entry("p1@1", at="2026-12-01T00:01:00Z")
_HILLYS: ty.Final = entry(
    "h1@2", name="HillyHad (Author)", identity="lemonaid:Hilly.work", at="2026-12-01T00:02:00Z"
)


def test_a_row_under_each_lemon_and_one_under_no_lemon(monkeypatch, path) -> None:
    status = _show(monkeypatch, path, _PETERS, _HILLYS)

    rows = inbox_rows()
    assert status == 0
    assert {
        channel: (row["under"], row["message"], row["name"], row["status"])
        for channel, row in rows.items()
    } == {
        f"marj:|{path}": ("", "Peter: yes", "↳ 💬 plan.md · 1 unread", "unread"),
        f"marj:{_HILLY}|{path}": (
            _HILLY,
            "HillyHad (Author): yes",
            "↳ 💬 plan.md · 1 unread",
            "unread",
        ),
    }
    assert rows[f"marj:{_HILLY}|{path}"]["metadata"] == {
        "opener": "editor",
        "path": str(path),
        "open_uri": path.as_uri(),
    }
    assert rows[f"marj:{_HILLY}|{path}"]["hide_when_read"] is True


def test_a_dismissed_lemon_s_row_stays_dismissed_while_another_row_changes(
    monkeypatch, path
) -> None:
    _show(monkeypatch, path, _PETERS, _HILLYS)
    _dismiss(f"marj:{_HILLY}|{path}")
    peters_second = entry("p2@3", at="2026-12-01T00:03:00Z")

    _show(monkeypatch, path, _PETERS, _HILLYS, peters_second)

    rows = inbox_rows()
    assert rows[f"marj:{_HILLY}|{path}"]["status"] == "read"
    assert (rows[f"marj:|{path}"]["name"], rows[f"marj:|{path}"]["status"]) == (
        "↳ 💬 plan.md · 2 unread",
        "unread",
    )


def test_a_lemon_that_ends_keeps_its_row(monkeypatch, path) -> None:
    _show(monkeypatch, path, _HILLYS)
    monkeypatch.setenv("FAKE_LEMON_CHANNELS", "{}")  # Hilly.work has ended
    peters = entry("p2@3", at="2026-12-01T00:03:00Z")

    _show(monkeypatch, path, _HILLYS, peters)

    rows = inbox_rows()
    assert rows[f"marj:{_HILLY}|{path}"]["status"] == "unread"
    assert (rows[f"marj:|{path}"]["name"], rows[f"marj:|{path}"]["message"]) == (
        "↳ 💬 plan.md · 1 unread",
        "Peter: yes",
    )


def test_a_lemon_that_ended_before_its_row_was_shown_goes_under_no_lemon(monkeypatch, path) -> None:
    monkeypatch.setenv("FAKE_LEMON_CHANNELS", "{}")

    _show(monkeypatch, path, _HILLYS)

    assert list(inbox_rows()) == [f"marj:|{path}"]


def test_with_a_lemonaid_too_old_to_list_lemons_every_row_is_under_no_lemon(
    monkeypatch, path, capsys
) -> None:
    monkeypatch.setenv("FAKE_LEMONAID_TOO_OLD", "1")

    status = _show(monkeypatch, path, _PETERS, _HILLYS)

    assert (status, list(inbox_rows())) == (0, [f"marj:|{path}"])
    assert "older than 0.174.0" in capsys.readouterr().err


def test_a_row_left_with_nothing_unread_is_read_and_clear_reads_every_row(
    monkeypatch, path
) -> None:
    _show(monkeypatch, path, _PETERS, _HILLYS)

    _show(monkeypatch, path, _HILLYS)
    after_peter_s_was_read = {c: r["status"] for c, r in inbox_rows().items()}
    status = _run(monkeypatch, "clear", str(path))

    assert after_peter_s_was_read == {f"marj:|{path}": "read", f"marj:{_HILLY}|{path}": "unread"}
    assert status == 0
    assert {r["status"] for r in inbox_rows().values()} == {"read"}
    assert lemonaid_inbox._load().shown == {}


def test_a_row_the_reader_deleted_counts_as_cleared(monkeypatch, path) -> None:
    _show(monkeypatch, path, _PETERS)
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text("{}")

    status = _run(monkeypatch, "clear", str(path))

    assert (status, lemonaid_inbox._load().shown) == (0, {})


@pytest.mark.parametrize("then", ["nothing", "another file's show"])
def test_a_clear_after_the_state_is_lost_reads_the_file_s_rows_and_no_others(
    monkeypatch, path, tmp_path, then
) -> None:
    other = _note(tmp_path, "other.md")
    _show(monkeypatch, path, _PETERS, _HILLYS)
    _show(monkeypatch, other, _PETERS)
    lemonaid_inbox._state_path().unlink()
    if then == "another file's show":
        _show(monkeypatch, other, _PETERS, entry("p2@3", at="2026-12-01T00:03:00Z"))

    status = _run(monkeypatch, "clear", str(path))

    assert status == 0
    assert {c: r["status"] for c, r in inbox_rows().items()} == {
        f"marj:|{path}": "read",
        f"marj:{_HILLY}|{path}": "read",
        f"marj:|{other}": "unread",
    }


def test_a_run_stopped_partway_keeps_what_it_showed(monkeypatch, path) -> None:
    shown_before = host.show_row
    calls: list[str] = []

    def stopped_at_the_second(channel: str, *rest: str) -> None:
        calls.append(channel)
        if len(calls) == 2:
            raise KeyboardInterrupt  # as when kint stops a command that runs too long
        shown_before(channel, *rest)

    with monkeypatch.context() as stopping:
        stopping.setattr(host, "show_row", stopped_at_the_second)
        with pytest.raises(KeyboardInterrupt):
            _show(monkeypatch, path, _PETERS, _HILLYS)
    first = calls[0]
    _dismiss(first)

    _show(monkeypatch, path, _PETERS, _HILLYS)

    rows = inbox_rows()
    assert rows[first]["status"] == "read"
    assert {c: r["status"] for c, r in rows.items() if c != first} == {
        next(c for c in (f"marj:|{path}", f"marj:{_HILLY}|{path}") if c != first): "unread"
    }


def test_without_the_lemons_channels_nothing_is_shown_and_kint_runs_it_again(
    monkeypatch, path, capsys
) -> None:
    monkeypatch.setenv("FAKE_LEMON_LS_DOWN", "1")

    status = _show(monkeypatch, path, _PETERS, _HILLYS)

    assert (status, inbox_rows()) == (1, {})
    assert "couldn't find the lemons' channels" in capsys.readouterr().err


def test_a_row_that_couldn_t_be_shown_is_shown_the_next_time(monkeypatch, path) -> None:
    monkeypatch.setenv("FAKE_INBOX_DOWN", "1")
    failed = _show(monkeypatch, path, _PETERS)
    monkeypatch.delenv("FAKE_INBOX_DOWN")

    status = _show(monkeypatch, path, _PETERS)

    assert (failed, status) == (1, 0)
    assert inbox_rows()[f"marj:|{path}"]["status"] == "unread"


def test_a_state_file_marj_didn_t_write_starts_over(monkeypatch, path, capsys) -> None:
    lemonaid_inbox._state_path().parent.mkdir(parents=True, exist_ok=True)
    lemonaid_inbox._state_path().write_bytes(b"\xff not json")

    status = _show(monkeypatch, path, _PETERS)

    assert (status, inbox_rows()[f"marj:|{path}"]["status"]) == (0, "unread")
    assert lemonaid_inbox._load().shown == {str(path): {f"marj:|{path}": ["p1@1"]}}
    assert "starting over" in capsys.readouterr().err
