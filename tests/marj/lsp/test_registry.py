import dataclasses
import os
import subprocess
import sys

import pytest

from marj import location
from marj.lsp import registry


def _in_session(session: str) -> location.Location:
    return location.Location("tmux", "/tmp/tmux-1/default", session)


def _record(pid: int, *, session: str = "", started: float = 0.0) -> registry.Record:
    return registry.Record(
        pid=pid,
        socket=f"/s/{pid}.sock",
        roots=("/work",),
        location=_in_session(session),
        started=started,
    )


def test_servers_in_the_caller_s_session_come_first_then_the_newest() -> None:
    old_here = _record(1, session="tools", started=1)
    new_elsewhere = _record(2, session="notes", started=2)
    newest_here = _record(3, session="tools", started=3)

    ordered = registry.by_preference([old_here, new_elsewhere, newest_here], _in_session("tools"))

    assert [r.pid for r in ordered] == [3, 1, 2]


def test_a_record_whose_process_is_gone_is_removed() -> None:
    finished = subprocess.run(
        [sys.executable, "-c", "import os; print(os.getpid())"], capture_output=True, text=True
    )
    gone = _record(int(finished.stdout))
    registry.write(gone)
    registry.write(_record(os.getpid(), session="tools"))

    assert registry.live() == [_record(os.getpid(), session="tools")]
    assert not (registry.directory() / f"{gone.pid}.json").exists()


def test_a_record_covers_paths_under_its_roots() -> None:
    record = _record(1)

    assert record.covers(registry.Path("/work/a/b.py"))
    assert not record.covers(registry.Path("/workshop/b.py"))


def test_a_state_directory_too_long_for_a_socket_gives_none(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / ("x" * 120)))

    assert registry.socket_path(1) is None


def test_a_record_with_a_field_this_version_doesn_t_know_is_still_read() -> None:
    record = _record(os.getpid(), session="tools")
    data = {**registry.dataclasses.asdict(record), "focused": None, "in_focus": False}
    registry.directory().mkdir(parents=True, exist_ok=True)
    (registry.directory() / f"{record.pid}.json").write_text(registry.json.dumps(data))

    assert registry.live() == [record]


@pytest.mark.parametrize("text", ["[]", "null", "3", "{"])
def test_a_record_that_isn_t_a_json_object_is_passed_over(text) -> None:
    registry.write(_record(os.getpid(), session="tools"))
    (registry.directory() / "1.json").write_text(text)

    assert registry.live() == [_record(os.getpid(), session="tools")]


def test_servers_of_one_editor_count_once_the_one_with_the_file_open_for_it() -> None:
    """nvim runs a server per workspace root, and each holds what nvim holds."""
    for_its_cwd = dataclasses.replace(_record(1), editor=7)
    for_the_note_s_root = dataclasses.replace(_record(2), editor=7)
    another_editor = dataclasses.replace(_record(3), editor=9)

    chosen = registry.one_per_editor(
        [
            registry.Holder(for_its_cwd, has_it_open=False),
            registry.Holder(another_editor, has_it_open=False),
            registry.Holder(for_the_note_s_root, has_it_open=True),
        ]
    )

    assert chosen == [for_the_note_s_root, another_editor]


def test_a_server_whose_editor_gave_no_process_is_an_editor_of_its_own() -> None:
    """As a record an older marj wrote is."""
    one, other = _record(1), _record(2)

    chosen = registry.one_per_editor(
        [registry.Holder(one, has_it_open=False), registry.Holder(other, has_it_open=False)]
    )

    assert chosen == [one, other]
