"""The nvim client (`src/marj/lsp/nvim`), driven in headless nvim by `nvim/client.lua`
against a real `marj lsp`. Skipped without nvim 0.12."""

import contextlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from marj.lsp import cli, reveal_later

from ..conftest import turn_kint_on_early

_SCRIPT = Path(__file__).parent / "nvim" / "client.lua"
_PEOPLE_SCRIPT = Path(__file__).parent / "nvim" / "people.lua"
_DOCS_SETUP = Path(__file__).parent / "nvim" / "docs_setup.lua"


def _nvim_0_12() -> bool:
    nvim = shutil.which("nvim")
    if nvim is None:
        return False
    version = subprocess.run([nvim, "--version"], capture_output=True, text=True).stdout
    found = re.match(r"NVIM v(\d+)\.(\d+)", version)
    return found is not None and (int(found[1]), int(found[2])) >= (0, 12)


@pytest.mark.skipif(not _nvim_0_12(), reason="needs nvim 0.12")
def test_the_nvim_client(tmp_path) -> None:
    (tmp_path / ".git").mkdir()
    config = tmp_path / "config.toml"
    config.write_text('author = "Caleb Gregory"\n')
    with tempfile.TemporaryDirectory(prefix="lma-nv-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        environ = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "PLUGIN": str(cli._NVIM_CLIENT),
            "WORK": str(tmp_path),
            "BRANCHING": str(Path(__file__).parent / "branching"),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
            "XDG_STATE_HOME": str(tmp_path / "nvim-state"),
            "FAKE_SIGNATURE": "BraveFig (Author)",  # a lemon's --self, through the fake lemonaid
            "FAKE_CHANNEL": "claude:brave",
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID"):
            environ.pop(name, None)
        nvim = subprocess.run(
            ["nvim", "--headless", "--clean", "-u", str(_SCRIPT)],
            cwd=tmp_path,
            env=environ,
            capture_output=True,
            text=True,
            timeout=180,
        )

    results = tmp_path / "results.txt"
    assert results.exists(), nvim.stdout[-2000:] + nvim.stderr[-2000:]
    failures = [line for line in results.read_text().splitlines() if line.startswith("FAIL")]
    assert failures == []


@pytest.mark.skipif(not _nvim_0_12(), reason="needs nvim 0.12")
def test_the_comment_window_offers_people_as_you_type(tmp_path) -> None:
    (tmp_path / ".git").mkdir()
    config = tmp_path / "config.toml"
    config.write_text('[identity]\nprefer = ["relay", "config", "system"]\n')
    with tempfile.TemporaryDirectory(prefix="lma-nv-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        environ = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "PLUGIN": str(cli._NVIM_CLIENT),
            "WORK": str(tmp_path),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
            "XDG_STATE_HOME": str(tmp_path / "nvim-state"),
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID"):
            environ.pop(name, None)
        nvim = subprocess.Popen(
            ["nvim", "--headless", "--clean", "-u", str(_PEOPLE_SCRIPT)],
            cwd=tmp_path, env=environ, start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            nvim.wait(timeout=60)
        finally:
            # the whole group, for the nvim the script types into and its server
            with contextlib.suppress(ProcessLookupError):
                os.killpg(nvim.pid, signal.SIGKILL)
            nvim.wait()

    lines = (tmp_path / "results.txt").read_text().splitlines()
    assert [line for line in lines if line.startswith("FAIL")] == []


@pytest.mark.skipif(not _nvim_0_12(), reason="needs nvim 0.12")
@pytest.mark.parametrize("variant", [{}, {"LATE": "1"}], ids=["at-startup", "after-startup"])
def test_an_nvim_set_up_as_the_docs_say_gets_the_reveal_for_its_launch(
    tmp_path, monkeypatch, variant
) -> None:
    """Set up as the docs say, at startup or after it, an nvim started outside the note's
    root runs two marj servers, one for its cwd and one for the note's root, and both say they
    hold the note: they are one editor, which gets the reveal."""
    notes, elsewhere = tmp_path / "notes", tmp_path / "elsewhere"
    notes.mkdir(), elsewhere.mkdir()
    (notes / ".git").mkdir()  # the note's root, which isn't nvim's cwd
    note = notes / "plan.md"
    note.write_text(
        "Scale <!--[marj:k7q]-->the flour<!--[/marj:k7q]-->.\n\n<!-- [marj:threads]\n"
        '{"id": "k7q", "author": "Peter", "at": "2026-12-16T10:00:00Z", "body": "grams?"}\n'
        '{"id": "p1a", "re": "k7q", "author": "Peter", "at": "2026-12-16T10:01:00Z", "body": "yes"}\n'
        '{"id": "p1b", "re": "p1a", "author": "Peter", "at": "2026-12-16T10:02:00Z", "body": "more"}\n'
        "-->\n"
    )
    config = tmp_path / "config.toml"
    config.write_text('author = "Caleb Gregory"\n')
    results = tmp_path / "results.txt"
    with tempfile.TemporaryDirectory(prefix="lma-nv-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        monkeypatch.setenv("MARJ_STATE_DIR", state)
        environ = {
            **os.environ,
            **variant,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "PLUGIN": str(cli._NVIM_CLIENT),
            "RESULTS": str(results),
            "ANSWERED": str(tmp_path / "answered"),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
            "XDG_STATE_HOME": str(tmp_path / "nvim-state"),
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID"):
            environ.pop(name, None)
        launched_at = time.time()
        nvim = subprocess.Popen(
            ["nvim", "--headless", "--clean", "-u", str(_DOCS_SETUP), str(note)],
            cwd=elsewhere, env=environ, start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            # A launch reveals through whichever of the editor's servers has registered, so on
            # a slow runner it can go through the first before the second registers. Waiting
            # for both makes every run send the reveal to two servers of one editor.
            records = Path(state) / "lsp"
            registering_until = time.monotonic() + 15.0
            while len(list(records.glob("*.json"))) < 2 and time.monotonic() < registering_until:
                time.sleep(0.05)
            assert len(list(records.glob("*.json"))) == 2, (
                "the editor's two servers didn't register"
            )
            shown = reveal_later.when_shown(
                note, "p1b", focus=True, started_after=launched_at, wait_seconds=15.0
            )
            (tmp_path / "answered").touch()
            nvim.wait(timeout=40)
        finally:
            if nvim.poll() is None:
                os.killpg(nvim.pid, signal.SIGKILL)
                nvim.wait()

    assert (shown, results.read_text().splitlines()) == (
        True,
        ["revealed", "servers 2", "the cursor in the panel on p1a"],
    )
