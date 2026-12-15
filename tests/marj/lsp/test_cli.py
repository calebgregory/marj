import argparse
import json
import os
import pathlib
import subprocess
import threading
import time
import typing as ty

import pytest

from marj import location
from marj.comments import edits, notice
from marj.lsp import cli, registry

from ..conftest import terminal_commands


def test_editor_commands_without_a_server_exit_1(capsys, tmp_path) -> None:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", str(tmp_path)])

    with pytest.raises(SystemExit) as exited:
        args.func(args)

    assert exited.value.code == 1
    assert "no editor server" in capsys.readouterr().err


def _open_in(monkeypatch, tmp_path, *, server_at: str, caller_at: str) -> list[dict]:
    """`lemonaid editor open` on a file outside the one server's root, with the server's
    terminal workspace and the caller's as given."""
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    registry.write(
        registry.Record(
            pid=os.getpid(),
            socket="/nowhere.sock",
            roots=(str(tmp_path / "repo"),),
            location=location.Location("tmux", "/tmp/tmux-1/default", server_at),
            started=1.0,
        )
    )
    monkeypatch.setattr(
        cli.location, "here", lambda: location.Location("tmux", "/tmp/tmux-1/default", caller_at)
    )
    asked: list[dict] = []
    monkeypatch.setattr(
        cli.registry,
        "request",
        lambda record, message, timeout=None: (
            {"holds": False}
            if message["op"] == "holds"
            else asked.append(message) or {"shown": True}
        ),
    )
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", str(tmp_path / "notes" / "guide.md")])
    with pytest.raises(SystemExit):
        args.func(args)
    return asked


def test_editor_open_outside_every_root_goes_to_the_editor_in_your_workspace(
    monkeypatch, tmp_path
) -> None:
    asked = _open_in(monkeypatch, tmp_path, server_at="tools", caller_at="tools")

    assert [message["path"] for message in asked] == [
        str((tmp_path / "notes" / "guide.md").resolve())
    ]


def test_editor_open_outside_every_root_refuses_an_editor_elsewhere(
    monkeypatch, capsys, tmp_path
) -> None:
    asked = _open_in(monkeypatch, tmp_path, server_at="notes", caller_at="tools")

    assert asked == []
    assert "none runs in your terminal workspace" in capsys.readouterr().err


def test_emacs_path_prints_the_client_directory(capsys) -> None:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "emacs-path"])

    with pytest.raises(SystemExit) as exited:
        args.func(args)

    client = cli.pathlib.Path(capsys.readouterr().out.strip())
    assert exited.value.code == 0
    assert (client / "marj.el").is_file()


def test_nvim_path_prints_the_client_plugin_directory(capsys) -> None:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "nvim-path"])

    with pytest.raises(SystemExit) as exited:
        args.func(args)

    plugin = cli.pathlib.Path(capsys.readouterr().out.strip())
    assert exited.value.code == 0
    assert (plugin / "lsp" / "marj.lua").is_file()
    assert (plugin / "lua" / "marj" / "init.lua").is_file()


_SERVER: ty.Final = "/tmp/tmux-1/default"


_NOW: ty.Final = time.time()


def _editors(tmp_path, *workspaces: str) -> None:
    """A live editor server in each tmux session given, its root a repo the file isn't in,
    each last in focus a moment ago."""
    for pid, workspace in zip((os.getpid(), os.getppid()), workspaces, strict=False):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(str(tmp_path / "repo"),),
                location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
                started=1.0,
                focused=_NOW,
            )
        )


@pytest.fixture(autouse=True)
def _nvim_installed(monkeypatch) -> None:
    """Every program is found, in /opt/bin unless named by its full path; no $EDITOR."""
    monkeypatch.setattr(
        cli.shutil, "which", lambda name: name if name.startswith("/") else f"/opt/bin/{name}"
    )
    monkeypatch.delenv("EDITOR", raising=False)


@pytest.fixture
def shown(monkeypatch) -> list[str]:
    """The tmux session of each editor asked to show a file, none of which has it open; the
    caller runs in session lma."""
    asked: list[str] = []
    monkeypatch.setattr(
        cli.registry,
        "request",
        lambda record, message, timeout=None: (
            {"holds": False}
            if message["op"] == "holds"
            else asked.append(record.location.workspace) or {"shown": True}
        ),
    )
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))
    return asked


def _lemon_wrote_in(monkeypatch, note: pathlib.Path, *, session: str) -> None:
    """An unread reply in *note* from claude:abc, which runs in tmux session *session*."""
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": session}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    notice.replied(note, "HillyHad", "c1", "done", lemon="claude:abc")


def _editor_open(*words: str) -> int:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", *words])
    with pytest.raises(SystemExit) as exited:
        args.func(args)
    return exited.value.code


def test_open_outside_every_root_prefers_the_editor_beside_the_lemon_that_wrote_in_it(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "work", "lma")
    _lemon_wrote_in(monkeypatch, note, session="work")

    _editor_open(str(note))

    assert shown == ["work"]


def test_open_with_no_editor_near_the_lemon_or_you_starts_one_beside_the_lemon(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "elsewhere")
    _lemon_wrote_in(monkeypatch, note, session="work")

    exit_code = _editor_open(str(note), "--line", "3", "--focus")

    assert (exit_code, shown) == (0, [])
    assert terminal_commands() == [
        [
            "lemon",
            "open-beside",
            "claude:abc",
            "--focus",
            "--",
            "/opt/bin/nvim",
            "+3",
            str(note.resolve()),
        ]
    ]


def test_a_lemon_opening_a_file_no_one_replied_in_gets_an_editor_beside_itself(
    monkeypatch, shown, tmp_path
) -> None:
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    monkeypatch.setenv("FAKE_LEMONS", json.dumps({"codex:self": {"front_end": "plain"}}))
    note = tmp_path / "notes" / "guide.md"

    _editor_open(str(note))

    assert terminal_commands() == [
        ["lemon", "open-beside", "codex:self", "--", "/opt/bin/nvim", str(note.resolve())]
    ]


def test_an_editor_lemonaid_cant_open_fails_the_command(monkeypatch, capsys, shown, tmp_path):
    monkeypatch.setenv("FAKE_TERMINAL_REFUSES", "1")
    note = tmp_path / "notes" / "guide.md"
    _lemon_wrote_in(monkeypatch, note, session="work")

    exit_code = _editor_open(str(note))

    assert exit_code == 1
    assert "couldn't open an editor beside claude:abc" in capsys.readouterr().err


@pytest.mark.parametrize("focus", [True, False])
def test_focus_asks_lemonaid_to_bring_the_editor_s_pane_forward(
    monkeypatch, shown, tmp_path, focus
) -> None:
    _editors(tmp_path, "work")

    _editor_open(str(tmp_path / "repo" / "guide.md"), *(["--focus"] if focus else []))

    assert terminal_commands() == (
        [["go", "--pane", f"%{os.getpid()}", "--instance", _SERVER]] if focus else []
    )


def test_a_refused_focus_still_shows_the_file(monkeypatch, capsys, shown, tmp_path) -> None:
    monkeypatch.setenv("FAKE_TERMINAL_REFUSES", "1")
    _editors(tmp_path, "work")

    exit_code = _editor_open(str(tmp_path / "repo" / "guide.md"), "--focus")

    assert (exit_code, shown) == (0, ["work"])
    assert "not brought forward" in capsys.readouterr().err


def test_of_editors_last_in_focus_together_the_one_whose_workspace_holds_the_file_comes_first(
    monkeypatch, shown, tmp_path
) -> None:
    guide = tmp_path / "repo" / "guide.md"
    for pid, workspace, root in (
        (os.getpid(), "repo-editor", "repo"),
        (os.getppid(), "lma", "other"),
    ):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(str(tmp_path / root),),
                location=location.Location("tmux", _SERVER, workspace, pane="%1"),
                started=1.0,
                focused=_NOW,
            )
        )
    _lemon_wrote_in(monkeypatch, guide, session="lma")

    _editor_open(str(guide))

    assert shown == ["repo-editor"]


def test_lemon_names_whose_editor_to_use_over_the_latest_replier(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "a-session", "b-session")
    lemons = {
        "claude:a": {"front_end": "tmux", "instance": _SERVER, "workspace": "a-session"},
        "claude:b": {"front_end": "tmux", "instance": _SERVER, "workspace": "b-session"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    notice.replied(note, "HillyHad", "c1", "first", lemon="claude:a")
    notice.replied(note, "HillyHad", "c2", "later", lemon="claude:b")

    _editor_open(str(note), "--lemon", "claude:a")

    assert shown == ["a-session"]


def test_an_editor_that_doesnt_answer_passes_to_the_next(monkeypatch, shown, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "work", "lma")
    _lemon_wrote_in(monkeypatch, note, session="work")

    def request(record, message, timeout=None):
        if record.location.workspace == "work":
            raise registry.Unreachable("the socket is gone")
        if message["op"] == "holds":
            return {"holds": False}
        shown.append(record.location.workspace)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    exit_code = _editor_open(str(note))

    assert (exit_code, shown) == (0, ["lma"])


@pytest.mark.parametrize(
    "lemonaid", ["knows no such lemon", "isn't installed"], ids=["where fails", "no lemonaid"]
)
def test_without_the_lemons_location_your_own_editor_shows_it(
    monkeypatch, shown, tmp_path, lemonaid
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "lma")
    notice.replied(note, "HillyHad", "c1", "done", lemon="claude:abc")
    if lemonaid == "isn't installed":
        monkeypatch.setenv("MARJ_LEMONAID", str(tmp_path / "no-such-lemonaid"))

    _editor_open(str(note))

    assert shown == ["lma"]


def test_with_no_nvim_to_start_the_command_fails_so_the_inbox_can_fall_back(
    monkeypatch, capsys, shown, tmp_path
) -> None:
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    monkeypatch.setenv("EDITOR", "no-such-editor")  # not nvim, and yet no warning about that
    note = tmp_path / "notes" / "guide.md"
    _lemon_wrote_in(monkeypatch, note, session="work")

    exit_code = _editor_open(str(note))

    assert (exit_code, terminal_commands()) == (1, [])
    assert capsys.readouterr().err == (
        "marj editor: no-such-editor isn't on PATH, so no editor can open beside claude:abc\n"
    )


def test_an_nvim_found_by_a_relative_path_is_passed_absolute(monkeypatch, shown, tmp_path) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "bin/nvim")
    note = tmp_path / "notes" / "guide.md"
    _lemon_wrote_in(monkeypatch, note, session="work")

    _editor_open(str(note))

    assert terminal_commands()[0][4] == str(tmp_path / "bin" / "nvim")


def test_the_editor_started_beside_the_lemon_is_editor_and_one_without_a_client_is_warned_of(
    monkeypatch, capsys, shown, tmp_path
) -> None:
    monkeypatch.setenv("EDITOR", "hx --vsplit")
    note = tmp_path / "notes" / "guide.md"
    _lemon_wrote_in(monkeypatch, note, session="work")

    _editor_open(str(note), "--line", "3")

    assert terminal_commands() == [
        [
            "lemon",
            "open-beside",
            "claude:abc",
            "--",
            "/opt/bin/hx",
            "--vsplit",
            "+3",
            str(note.resolve()),
        ]
    ]
    assert "only nvim and emacs have a marj client" in capsys.readouterr().err


@pytest.mark.parametrize(
    "editor",
    ["/usr/local/bin/nvim", "", "/opt/bin/emacsclient", "/opt/bin/emacs"],
    ids=["nvim by path", "unset", "emacsclient", "emacs"],
)
def test_an_editor_with_a_client_or_the_default_opens_without_a_warning(
    monkeypatch, capsys, shown, tmp_path, editor
) -> None:
    monkeypatch.setenv("EDITOR", editor)
    note = tmp_path / "notes" / "guide.md"
    _lemon_wrote_in(monkeypatch, note, session="work")

    _editor_open(str(note))

    assert terminal_commands()[0][4] == (editor or "/opt/bin/nvim")
    assert "marj client" not in capsys.readouterr().err


def _replied_in(code: pathlib.Path) -> None:
    """*code* holds a thread anchored on its line 5, with an unread reply from claude:abc."""
    text = "import os\n\n\ndef f(x):\n    return x + 1\n"
    added = edits.add_comment(
        text,
        "python",
        12,
        len(text),
        author="caleb.gregory",
        body="why?",
        at="2026-12-01T00:00:00Z",
        comment_id="Root",
    )
    text = edits.apply(text, added.edits)
    replied = edits.reply(
        text,
        "python",
        "Root",
        author="HillyHad (Author)",
        body="because",
        at="2026-12-01T00:01:00Z",
        comment_id="Reply",
    )
    code.parent.mkdir(parents=True, exist_ok=True)
    code.write_text(edits.apply(text, replied.edits))
    notice.replied(code, "HillyHad (Author)", "Reply", "because", lemon="claude:abc")


@pytest.mark.parametrize(
    ("line", "expected"), [((), "+5"), (("--line", "2"), "+2")], ids=["the reply's", "--line"]
)
def test_without_a_line_the_editor_opens_at_the_lemons_latest_unread_reply(
    monkeypatch, shown, tmp_path, line, expected
) -> None:
    code = tmp_path / "scratch" / "code.py"
    _replied_in(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))

    _editor_open(str(code), "--lemon", "claude:abc", *line)

    assert terminal_commands()[0][5] == expected


def test_a_named_lemon_s_file_opens_only_beside_that_lemon(monkeypatch, shown, tmp_path) -> None:
    guide = tmp_path / "repo" / "guide.md"
    _editors(tmp_path, "elsewhere", "lma")  # both hold the file; lma is your own
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))

    _editor_open(str(guide), "--lemon", "claude:abc")

    assert shown == []
    assert terminal_commands()[0][:3] == ["lemon", "open-beside", "claude:abc"]


def _editor(
    pid: int,
    *,
    workspace: str = "work",
    roots: tuple[str, ...] = (),
    started: float = 1.0,
    focused: float | None = None,
    in_focus: bool = False,
) -> None:
    """A live editor server in tmux session *workspace*."""
    registry.write(
        registry.Record(
            pid=pid,
            socket="/nowhere.sock",
            roots=roots,
            location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
            started=started,
            focused=focused,
            in_focus=in_focus,
        )
    )


def _lemon_in_work(monkeypatch) -> None:
    """claude:abc runs in tmux session work; the caller runs in session lma."""
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))


def _shown_by(monkeypatch, *, holding: int | None = None) -> list[int]:
    """The pid of each editor asked to show a file; only *holding* has it open."""
    shown_by: list[int] = []

    def request(record, message, timeout=None):
        if message["op"] == "holds":
            return {"holds": record.pid == holding}
        shown_by.append(record.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    return shown_by


def test_a_stalled_editor_doesn_t_hold_up_one_that_has_the_file_open(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    healthy, stalled = os.getppid(), os.getpid()
    _editor(stalled, focused=_NOW, in_focus=True)
    _editor(healthy)
    _lemon_in_work(monkeypatch)
    asked: list[tuple[int, str, float | None]] = []

    def request(record, message, timeout=None):
        asked.append((record.pid, message["op"], timeout))
        if record.pid == stalled:
            raise registry.Unreachable("the editor server didn't answer: timed out")
        return {"holds": True} if message["op"] == "holds" else {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(note), "--lemon", "claude:abc")

    probes, shows = asked[:2], asked[2:]
    assert sorted(probes) == sorted(
        [(healthy, "holds", cli._PROBE_SECONDS), (stalled, "holds", cli._PROBE_SECONDS)]
    )
    assert shows == [(healthy, "show", None)]


def test_every_editor_is_asked_at_once_whether_it_has_the_file_open(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editor(os.getpid())
    _editor(os.getppid())
    _lemon_in_work(monkeypatch)
    both_asking = threading.Barrier(2, timeout=5)  # broken if one probe waits for the other
    shown_by: list[int] = []

    def request(record, message, timeout=None):
        if message["op"] == "holds":
            try:
                both_asking.wait()
            except threading.BrokenBarrierError:
                raise registry.Unreachable("timed out") from None
            return {"holds": record.pid == os.getpid()}
        shown_by.append(record.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert shown_by == [os.getpid()]


@pytest.mark.parametrize(
    "silence",
    ["its server doesn't answer", "its server answers, its editor doesn't"],
)
def test_an_editor_that_didn_t_answer_is_asked_to_show_last(monkeypatch, tmp_path, silence) -> None:
    note = tmp_path / "repo" / "guide.md"
    healthy, stalled = os.getppid(), os.getpid()
    _editor(stalled, focused=_NOW, in_focus=True)  # in focus, and yet asked last
    _editor(healthy, focused=_NOW - 60)
    _lemon_in_work(monkeypatch)
    shows: list[int] = []

    def request(record, message, timeout=None):
        if message["op"] == "holds":
            if record.pid != stalled:
                return {"holds": False}
            if silence == "its server doesn't answer":
                raise registry.Unreachable("the editor server didn't answer: timed out")
            return {"holds": None}
        shows.append(record.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert shows == [healthy]


def test_the_editor_you_were_in_last_comes_before_one_started_later(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    older, newer = os.getpid(), os.getppid()
    _editor(older, started=_NOW - 3600, focused=_NOW - 60)
    _editor(newer, started=_NOW - 600, focused=_NOW - 300)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert shown_by == [older]


def test_the_editor_in_focus_comes_before_one_you_left_later(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    in_focus, left = os.getpid(), os.getppid()
    _editor(in_focus, focused=_NOW - 3600, in_focus=True)  # you went in an hour ago, and stayed
    _editor(left, focused=_NOW - 60)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert shown_by == [in_focus]


@pytest.mark.parametrize(
    ("minutes_ago", "config", "reused"),
    [(9, "", True), (11, "", False), (11, "recent_focus_minutes = 30\n", True)],
    ids=["within the default", "past the default", "within the config's"],
)
def test_an_editor_you_weren_t_in_recently_gives_way_to_a_new_one_beside_the_lemon(
    monkeypatch, tmp_path, minutes_ago, config, reused
) -> None:
    (tmp_path / "marj.toml").write_text(config)
    monkeypatch.setenv("MARJ_CONFIG", str(tmp_path / "marj.toml"))
    note = tmp_path / "notes" / "guide.md"
    _editor(os.getpid(), focused=time.time() - minutes_ago * 60)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert (shown_by, terminal_commands()) == (
        ([os.getpid()], [])
        if reused
        else (
            [],
            [["lemon", "open-beside", "claude:abc", "--", "/opt/bin/nvim", str(note.resolve())]],
        )
    )


def test_an_editor_from_before_the_focus_report_counts_from_its_start(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editor(os.getpid(), started=time.time() - 60)  # no focus reported
    _editor(os.getppid(), started=time.time() - 3600)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert shown_by == [os.getpid()]


def test_an_editor_with_the_file_open_is_used_wherever_and_whenever_you_were_in_it(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    elsewhere, beside = os.getpid(), os.getppid()
    _editor(elsewhere, workspace="other", focused=_NOW - 86400)
    _editor(beside, focused=_NOW, in_focus=True)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch, holding=elsewhere)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert (shown_by, terminal_commands()) == ([elsewhere], [])


def test_without_a_lemon_named_the_editor_you_were_in_last_comes_before_one_holding_the_root(
    monkeypatch, tmp_path
) -> None:
    guide = tmp_path / "repo" / "guide.md"
    holds_root, yours = os.getpid(), os.getppid()
    _editor(
        holds_root, workspace="repo-editor", roots=(str(tmp_path / "repo"),), focused=_NOW - 300
    )
    _editor(yours, workspace="lma", focused=_NOW - 60)
    monkeypatch.setenv("FAKE_CHANNEL", "claude:self")
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))
    shown_by = _shown_by(monkeypatch)

    _editor_open(str(guide))

    assert shown_by == [yours]


def test_a_dismissed_newer_reply_leaves_the_open_to_the_older_replier_s(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    for pid, workspace in ((os.getpid(), "a-session"), (os.getppid(), "b-session")):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(),
                location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
                started=1.0,
                focused=_NOW,
            )
        )
    lemons = {
        "claude:a": {"front_end": "tmux", "instance": _SERVER, "workspace": "a-session"},
        "claude:b": {"front_end": "tmux", "instance": _SERVER, "workspace": "b-session"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    notice.replied(note, "A (Author)", "First", "one", lemon="claude:a")
    notice.replied(note, "B (Author)", "Second", "two", lemon="claude:b")
    row = notice.channel(note, "claude:b")
    subprocess.run([os.environ["MARJ_LEMONAID"], "inbox", "read", "--channel", row], check=True)
    shown: list[tuple[str, str | None]] = []

    def request(record, message, timeout=None):
        if message["op"] == "show":
            shown.append((record.location.workspace, message["reply"]))
        return {"holds": False} if message["op"] == "holds" else {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))

    _editor_open(str(note))

    assert shown == [("a-session", "First")]


def test_with_every_reply_read_an_open_goes_beside_the_caller(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    for pid, workspace in ((os.getpid(), "alpha"), (os.getppid(), "beta")):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(),
                location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
                started=1.0,
                focused=_NOW,
            )
        )
    lemons = {
        "claude:alpha": {"front_end": "tmux", "instance": _SERVER, "workspace": "alpha"},
        "claude:beta": {"front_end": "tmux", "instance": _SERVER, "workspace": "beta"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    monkeypatch.setenv("FAKE_CHANNEL", "claude:beta")  # the calling lemon
    notice.replied(note, "Alpha (Author)", "First", "one", lemon="claude:alpha")
    notice.seen(note, ["First"])  # the person read it
    shown: list[str] = []

    def request(record, message, timeout=None):
        if message["op"] == "show":
            shown.append(record.location.workspace)
        return {"holds": False} if message["op"] == "holds" else {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))

    _editor_open(str(note))

    assert shown == ["beta"]


def test_a_server_older_than_holds_is_asked_whether_it_has_the_buffer(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    older = os.getpid()
    _editor(older, workspace="other")  # outside the lemon's workspace, and long out of focus
    _lemon_in_work(monkeypatch)
    asked: list[str] = []

    def request(record, message, timeout=None):
        asked.append(message["op"])
        match message["op"]:
            case "holds":
                return {"error": "unknown request 'holds'"}
            case "buffer":
                return {"open": True, "text": "", "state": "clean"}
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert (asked, terminal_commands()) == (["holds", "buffer", "show"], [])
