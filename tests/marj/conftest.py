import datetime as dt
import json
import os
import pathlib
import re
import stat
import sys
import tempfile
import textwrap
import typing as ty

# Set before any test imports lemonaid, whose log handler opens its file at import. The tests that
# run the real lemonaid (`real_lemonaid`, and the ones importing it) then never reach the
# developer's inbox, config, state or tmux, nor does marj read the developer's config.
_LAST_RESORT = pathlib.Path(tempfile.mkdtemp(prefix="marj-tests-"))
for _name, _path in (
    ("LEMONAID_LOG", "lemonaid.log"),
    ("LEMONAID_DB", "lemonaid.db"),
    ("LEMONAID_CONFIG", "lemonaid.toml"),
    ("LEMONAID_STATE_DIR", "lemonaid-state"),
    ("LEMONAID_BRIEFS_DIR", "briefs"),
    ("LEMONAID_LEMONS_DIR", "lemons"),
    ("MARJ_CONFIG", "marj.toml"),
):
    os.environ[_name] = str(_LAST_RESORT / _path)
os.environ["TMUX"] = "/nonexistent/marj-tests,0,0"
# The rest of what `location.here()` reads: an inherited pane would reach the developer's terminal.
for _name in ("TMUX_PANE", "WEZTERM_PANE", "WEZTERM_UNIX_SOCKET", "CMUX_SURFACE_ID"):
    os.environ.pop(_name, None)

import kint  # noqa: E402
import pytest  # noqa: E402

_FAKE: pathlib.Path = pathlib.Path(__file__).parent / "fake_lemonaid.py"
_KINT_TURNED_ON: ty.Final = dt.datetime(2000, 1, 1, tzinfo=dt.UTC)


@pytest.fixture(autouse=True)
def _marj_state_and_a_fake_lemonaid(tmp_path, monkeypatch) -> None:
    """marj's state in the test's directory, and a fake `lemonaid` for the commands it calls,
    so no test reads or writes a real inbox."""
    command = tmp_path / "fake-lemonaid"
    command.write_text(
        f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(_FAKE)!r}, run_name='__main__')\n"
    )
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "marj-state"))
    turn_kint_on_early(tmp_path / "marj-state")
    monkeypatch.setenv("MARJ_LEMONAID", str(command))
    monkeypatch.setenv("FAKE_LEMONAID_STATE", str(tmp_path / "fake-inbox.json"))
    monkeypatch.delenv("FAKE_SIGNATURE", raising=False)
    monkeypatch.delenv("FAKE_CHANNEL", raising=False)
    monkeypatch.delenv("FAKE_LEMON_ID", raising=False)
    monkeypatch.delenv("FAKE_BRIEF_DOWN", raising=False)
    monkeypatch.delenv("FAKE_LEMONS", raising=False)
    monkeypatch.delenv("FAKE_LEMON_CHANNELS", raising=False)
    monkeypatch.delenv("FAKE_LEMON_LS_DOWN", raising=False)
    monkeypatch.delenv("FAKE_LEMONAID_TOO_OLD", raising=False)
    monkeypatch.delenv("FAKE_TERMINAL_REFUSES", raising=False)


def turn_kint_on_early(state_dir: pathlib.Path) -> None:
    """kint, in marj's state directory *state_dir*, was turned on before any test's comments
    were written, so they count as new."""
    kint.open_local_store(state_dir / "kint" / "kint.db", turned_on=_KINT_TURNED_ON)


def break_kint() -> None:
    """Make kint's store in marj's state directory something SQLite can't read."""
    store = pathlib.Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "kint.db"
    for leftover in (store.with_name("kint.db-wal"), store.with_name("kint.db-shm")):
        leftover.unlink(missing_ok=True)
    store.write_bytes(b"not a database " * 100)


@pytest.fixture
def real_lemonaid(tmp_path, monkeypatch):
    """marj's `lemonaid` is the real one, with an inbox of the test's own."""
    database = tmp_path / "inbox.db"
    command = tmp_path / "real-lemonaid"
    command.write_text(
        f'#!/bin/sh\nLEMONAID_DB={database} exec {sys.executable} -m lemonaid "$@"\n'
    )
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("MARJ_LEMONAID", str(command))
    return command


def inbox_rows() -> dict:
    """The fake inbox's rows by channel."""
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"])
    return json.loads(path.read_text()) if path.exists() else {}


def inbox_adds() -> list[list[str]]:
    """The channel and message of each `inbox add` the fake ran, in order."""
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"] + ".adds")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def terminal_commands() -> list[list[str]]:
    """The fake's `lemon open-beside` and `go` commands, in the order they ran."""
    path = pathlib.Path(os.environ["FAKE_LEMONAID_STATE"] + ".terminal")
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


_DOCS: ty.Final = pathlib.Path(__file__).parents[2] / "docs" / "marj.md"


def lemonaid_deliveries_from_the_docs(state_dir: str | None = None) -> str:
    """The `[[notifications.deliveries]]` docs/marj.md gives for lemonaid's rows, as TOML, with
    this checkout's marj for the `marj` command, which asks the `lemonaid` that
    `MARJ_LEMONAID` names, and the unread file in *state_dir*, else in `MARJ_STATE_DIR`."""
    blocks = [
        textwrap.dedent(found)
        for found in re.findall(r"```toml\n(.*?)```", _DOCS.read_text(), re.DOTALL)
        if "lemonaid-inbox" in found
    ]
    # under Notifications, and again in the upgrade steps, where people look: the same lines
    assert len(blocks) == 2 and len(set(blocks)) == 1, "docs/marj.md's two copies differ"
    block = blocks[0]
    in_test_state = block.replace("~/.local/state/marj", state_dir or os.environ["MARJ_STATE_DIR"])
    this_marj = f"{sys.executable} -m marj"
    with_command = in_test_state.replace('= "marj ', f'= "{this_marj} ')
    assert "~" not in with_command and with_command.count(this_marj) == 2
    return with_command


def add_lemonaid_deliveries(environ: ty.Mapping[str, str] = os.environ) -> None:
    """Have marj's config in *environ*, a test's own, deliver to lemonaid's inbox as the docs
    say, through its `MARJ_LEMONAID`."""
    settings = pathlib.Path(environ["MARJ_CONFIG"])
    assert _LAST_RESORT not in settings.parents, "give the test a config of its own first"
    deliveries = lemonaid_deliveries_from_the_docs(environ["MARJ_STATE_DIR"])
    with settings.open("a") as appending:
        appending.write("\n" + deliveries)
