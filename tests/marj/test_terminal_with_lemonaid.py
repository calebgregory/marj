"""What marj reads from the real `lemonaid lemon where`, the contract `marj.host.lemon_location`
and `marj.host.has_ended` rely on, and from `lemonaid lemon open-beside`."""

import json
import stat
import subprocess

import pytest

from marj import host, location


def test_where_a_lemon_runs_comes_back_as_its_location(real_lemonaid) -> None:
    recorded = {
        "tty": "/dev/ttys5",
        "tmux_socket": "/tmp/tmux-1/default",
        "tmux_session": "work",
        "tmux_window": 4,
        "tmux_pane_identity": ["%12", 1700000000],
    }
    subprocess.run(
        [real_lemonaid, "inbox", "add", "claude:a", "idle", "--metadata", json.dumps(recorded)],
        check=True,
        capture_output=True,
    )

    found = host.lemon_location("claude:a")

    assert found == location.Location(
        "tmux", "/tmp/tmux-1/default", "work", "4", "%12", "/dev/ttys5"
    )


def test_a_lemon_lemonaid_doesnt_know_has_no_location(real_lemonaid) -> None:
    assert host.lemon_location("claude:nobody") is None


def test_a_lemon_lemonaid_doesnt_know_has_ended(real_lemonaid) -> None:
    assert host.has_ended("claude:nobody") is True


def test_a_lemon_whose_row_is_archived_has_ended_and_one_with_a_live_row_hasnt(
    real_lemonaid,
) -> None:
    for channel in ("claude:a", "claude:b"):
        subprocess.run(
            [real_lemonaid, "inbox", "add", channel, "idle"], check=True, capture_output=True
        )
    subprocess.run(
        [real_lemonaid, "inbox", "archive", "--channel", "claude:b"],
        check=True,
        capture_output=True,
    )

    assert (host.has_ended("claude:a"), host.has_ended("claude:b")) == (False, True)
    with pytest.raises(host.NoLemon):
        host.open_beside("claude:b", ["true"], focus=False)


def test_opening_beside_a_lemon_lemonaid_doesnt_know_says_there_is_no_lemon(real_lemonaid) -> None:
    with pytest.raises(host.NoLemon):
        host.open_beside("claude:nobody", ["true"], focus=False)


def test_an_ambiguous_lemon_hasnt_ended(monkeypatch, tmp_path) -> None:
    command = tmp_path / "ambiguous-lemonaid"
    command.write_text(
        "#!/bin/sh\n"
        "echo \"lemonaid lemon where: Expected one attached lemon for 'review'; found 2"
        ' (ambiguous: a, b); use a full Lemon-ID" >&2\nexit 1\n'
    )
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MARJ_LEMONAID", str(command))

    assert host.has_ended("review") is False


def test_a_lemonaid_that_cant_run_doesnt_say_a_lemon_has_ended(monkeypatch) -> None:
    monkeypatch.setenv("MARJ_LEMONAID", "/nowhere/lemonaid")

    assert host.has_ended("claude:a") is False
