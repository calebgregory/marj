import pathlib
import stat
import sys

import pytest

_FAKE: pathlib.Path = pathlib.Path(__file__).parent / "fake_lemonaid.py"


@pytest.fixture
def fake_lemonaid(tmp_path, monkeypatch) -> str:
    """A fake `lemonaid` command whose inbox is a JSON file in the test's directory."""
    command = tmp_path / "fake-lemonaid"
    command.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(_FAKE)!r})\n")
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("FAKE_LEMONAID_STATE", str(tmp_path / "fake-inbox.json"))
    monkeypatch.delenv("FAKE_INBOX_DOWN", raising=False)
    return str(command)


_RECORDER: pathlib.Path = pathlib.Path(__file__).parent / "recorder.py"


@pytest.fixture
def recorder(tmp_path, monkeypatch) -> pathlib.Path:
    """A command that records its runs in `recorder.log` beside it (`recorder.py`)."""
    command = tmp_path / "recorder"
    command.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(_RECORDER)!r})\n")
    command.chmod(command.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "recorder.log"
    monkeypatch.setenv("RECORDER_LOG", str(log))
    return command
