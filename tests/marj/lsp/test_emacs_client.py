"""The emacs client (`src/marj/lsp/emacs`), driven by ERT in `emacs --batch` against a real
`marj lsp` (`emacs/marj-test.el`). Skipped without emacs 30. The evil tests run when evil is
found: in `EMACS_EVIL_DIR`, else in `~/.emacs.d/elpa`; they are skipped otherwise.
`MARJ_EMACS_NO_SKIPS=1` (CI sets it) fails the run when any ERT test skipped."""

import contextlib
import fcntl
import glob
import os
import pty
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
import typing as ty
from pathlib import Path

import pytest

from marj.lsp import cli, reveal_later

from ..conftest import turn_kint_on_early

_TESTS = Path(__file__).parent / "emacs" / "marj-test.el"
_DOCS_SETUP = Path(__file__).parent / "emacs" / "docs-setup.el"
_ECHO_AREA = Path(__file__).parent / "emacs" / "echo-area.el"
# The whole run, from starting emacs to the last test. Each test also has a limit of its own
# (`marj-test--with-work`), which ends a Lisp loop that lets emacs run timers (one that waits
# for output, as the tests' waits do), but not a loop that never yields or one in emacs's C code.
_RUN_SECONDS: ty.Final = float(os.environ.get("MARJ_EMACS_RUN_SECONDS", "300"))


def _emacs_30() -> bool:
    emacs = shutil.which("emacs")
    if emacs is None:
        return False
    version = subprocess.run([emacs, "--version"], capture_output=True, text=True).stdout
    found = re.match(r"GNU Emacs (\d+)", version)
    return found is not None and int(found[1]) >= 30


def _evil_load_path() -> list[str]:
    """evil's directory and goto-chg's beside it, when evil is installed."""
    if found := os.environ.get("EMACS_EVIL_DIR"):
        return [found]
    elpa = Path("~/.emacs.d/elpa").expanduser()
    return [
        sorted(glob.glob(str(elpa / pattern)))[-1]
        for pattern in ("evil-[0-9]*", "goto-chg-[0-9]*")
        if glob.glob(str(elpa / pattern))
    ]


@pytest.mark.skipif(not _emacs_30(), reason="needs emacs 30")
def test_the_emacs_client(tmp_path) -> None:
    (tmp_path / ".git").mkdir()
    config = tmp_path / "config.toml"
    config.write_text('author = "Caleb Gregory"\n')
    # a short state directory: the server's socket path must fit in 104 bytes
    with tempfile.TemporaryDirectory(prefix="lma-em-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        environ = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "WORK": str(tmp_path),
            "BRANCHING": str(Path(__file__).parent / "branching"),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
            "FAKE_SIGNATURE": "BraveFig (Author)",  # a lemon's --self, through the fake lemonaid
            "FAKE_CHANNEL": "claude:brave",
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID", "EMACSLOADPATH"):
            environ.pop(name, None)
        load_path = [cli._EMACS_CLIENT, *_evil_load_path()]
        emacs = _run_to_the_end(
            [
                "emacs",
                "--batch",
                "-Q",
                *(argument for directory in load_path for argument in ("-L", str(directory))),
                "-l",
                str(_TESTS),
                "--eval",
                '(ert-run-tests-batch-and-exit (or (getenv "MARJ_TESTS") t))',
            ],
            cwd=tmp_path,
            env=environ,
        )

    output = emacs.stdout[-4000:] + emacs.stderr[-60000:]
    assert emacs.returncode == 0, output
    # ERT exits 0 when a test quits or is aborted, counting it neither way
    ran = re.search(
        r"^Ran (\d+) tests?, (\d+) results? as expected(?:.*?, (\d+) skipped)?", output, re.M
    )
    assert ran is not None, output
    assert int(ran[1]) == int(ran[2]) + int(ran[3] or 0), output
    if os.environ.get("MARJ_EMACS_NO_SKIPS") == "1":
        assert ran[3] is None, output


@pytest.mark.skipif(not _emacs_30(), reason="needs emacs 30")
def test_the_emacs_client_compiles_without_warnings(tmp_path) -> None:
    sources = [shutil.copy(source, tmp_path) for source in sorted(cli._EMACS_CLIENT.glob("*.el"))]

    emacs = _run_to_the_end(
        [
            "emacs",
            "--batch",
            "-Q",
            "-L",
            str(tmp_path),
            "--eval",
            "(setq byte-compile-error-on-warn t)",
            "-f",
            "batch-byte-compile",
            *sources,
        ],
        cwd=tmp_path,
        env={name: value for name, value in os.environ.items() if name != "EMACSLOADPATH"},
    )

    assert emacs.returncode == 0, emacs.stderr
    assert len(list(tmp_path.glob("*.elc"))) == len(sources)


def _run_to_the_end(
    command: list[str], *, cwd: Path, env: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    """Run emacs in a process group of its own, and kill the whole group when the run takes
    longer than `_RUN_SECONDS` or the test stops early. The `emacs` on PATH can be a shell
    script that starts emacs as its child, so killing the process we started would leave emacs
    running, and a hang would spin on with no parent."""
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=_RUN_SECONDS)
    except subprocess.TimeoutExpired:
        _kill_group(process)
        stdout, stderr = process.communicate()
        pytest.fail(f"emacs ran past {_RUN_SECONDS:.0f} s and was killed\n{stderr[-6000:]}")
    finally:
        # on every way out: the launcher may have exited while emacs, its child, runs on
        _kill_group(process)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _kill_group(process: subprocess.Popen[str]) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def _gone(pid: int) -> bool:
    """Whether process *pid* has ended, waiting a little for it to."""
    for _ in range(100):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


def test_a_run_leaves_no_child_behind_when_its_launcher_exits_first(tmp_path) -> None:
    child_pid = tmp_path / "child.pid"
    launcher = "sleep 60 >/dev/null 2>&1 & echo $! > child.pid"  # cwd is tmp_path

    _run_to_the_end(["sh", "-c", launcher], cwd=tmp_path, env=dict(os.environ))

    assert _gone(int(child_pid.read_text()))


def test_a_run_that_stops_early_leaves_no_child_behind(tmp_path, monkeypatch) -> None:
    child_pid = tmp_path / "child.pid"
    launcher = "sleep 60 >/dev/null 2>&1 & echo $! > child.pid"  # cwd is tmp_path

    def interrupted(self, *_, **__):
        self.wait(timeout=10)  # the launcher has exited, leaving its child running
        raise KeyboardInterrupt

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _run_to_the_end(["sh", "-c", launcher], cwd=tmp_path, env=dict(os.environ))

    assert _gone(int(child_pid.read_text()))


@pytest.mark.skipif(not _emacs_30(), reason="needs emacs 30")
def test_an_emacs_set_up_as_the_readme_says_gets_the_reveal_for_its_launch(
    tmp_path, monkeypatch
) -> None:
    """Set up as the README says, an emacs started outside the note's root runs two marj
    servers, one for its directory and one for the note's root, and both say they hold the
    note: they are one editor, which gets the reveal."""
    notes, elsewhere = tmp_path / "notes", tmp_path / "elsewhere"
    notes.mkdir(), elsewhere.mkdir()
    (notes / ".git").mkdir()  # the note's root, which isn't emacs's directory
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
    with tempfile.TemporaryDirectory(prefix="lma-em-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        monkeypatch.setenv("MARJ_STATE_DIR", state)
        environ = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "NOTE": str(note),
            "RESULTS": str(results),
            "ANSWERED": str(tmp_path / "answered"),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID", "EMACSLOADPATH"):
            environ.pop(name, None)
        launched_at = time.time()
        emacs = subprocess.Popen(
            ["emacs", "--batch", "-Q", "-L", str(cli._EMACS_CLIENT), "-l", str(_DOCS_SETUP)],
            cwd=elsewhere, env=environ, start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        try:
            shown = reveal_later.when_shown(
                note, "p1b", focus=True, started_after=launched_at, wait_seconds=15.0
            )
            (tmp_path / "answered").touch()
            emacs.wait(timeout=40)
        finally:
            if emacs.poll() is None:
                os.killpg(emacs.pid, signal.SIGKILL)
                emacs.wait()

    assert (shown, results.read_text().splitlines()) == (
        True,
        ["revealed", "servers 2", "the cursor in the panel on p1a"],
    )


def _run_in_a_terminal(
    command: list[str], *, cwd: Path, env: dict[str, str], seconds: float
) -> None:
    """Run *command* on a terminal of its own, and kill its process group if it takes longer
    than *seconds* or the test stops early."""
    ours, its = pty.openpty()
    termios.tcsetwinsize(its, (40, 200))
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env={**env, "TERM": "xterm"},
        stdin=its,
        stdout=its,
        stderr=its,
        start_new_session=True,
        # emacs opens /dev/tty, so the terminal must be its session's controlling one
        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
    )
    os.close(its)

    def drain() -> None:  # emacs blocks once the terminal's buffer is full
        with contextlib.suppress(OSError):  # how Linux reports that the other end closed
            while os.read(ours, 65536):
                pass

    drainer = threading.Thread(target=drain, daemon=True)
    drainer.start()
    try:
        process.wait(timeout=seconds)
    finally:
        _kill_group(process)
        drainer.join(timeout=5)
        os.close(ours)


@pytest.mark.skipif(not _emacs_30(), reason="needs emacs 30")
def test_a_warning_about_a_comment_still_shows_once_the_comment_is_saved(tmp_path) -> None:
    (tmp_path / ".git").mkdir()
    note = tmp_path / "plan.md"
    note.write_text("Scale the flour.\n")
    config = tmp_path / "config.toml"
    # marj warns of a handle nobody has only where the identity order lists people to look in
    config.write_text(
        'author = "Caleb Gregory"\nautosave_on_comment = true\n[identity]\nprefer = ["relay"]\n'
    )
    results = tmp_path / "results.txt"
    with tempfile.TemporaryDirectory(prefix="lma-em-", dir="/tmp") as state:
        turn_kint_on_early(Path(state))
        environ = {
            **os.environ,
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "NOTE": str(note),
            "COMMENTS": "ask @nobody.here\nno mention in this one",
            "RESULTS": str(results),
            "MARJ_STATE_DIR": state,
            "MARJ_CONFIG": str(config),
        }
        for name in ("TMUX", "TMUX_PANE", "WEZTERM_PANE", "CMUX_SURFACE_ID", "EMACSLOADPATH"):
            environ.pop(name, None)

        _run_in_a_terminal(
            ["emacs", "-nw", "-Q", "-L", str(cli._EMACS_CLIENT), "-l", str(_ECHO_AREA)],
            cwd=tmp_path,
            env=environ,
            seconds=60,
        )

    assert results.read_text().splitlines() == [
        "marj: @nobody.here mentions nobody: marj knows no one by that handle",
        f"Wrote {note.resolve()}",
    ]
