import argparse
import json
import os
import pathlib
import threading
import time
import typing as ty

import pytest

from marj import config, identity, lemonaid_inbox, location
from marj.comments import edits, listing, messages, model, notifications, parse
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
            {"open": False}
            if message["op"] == "buffer"
            else {"holds": False}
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


_JUST_NOW: ty.Final = time.time()


def _editors(tmp_path, *workspaces: str) -> None:
    """A live editor server in each tmux session given, started just now, its root a repo the
    file isn't in."""
    for pid, workspace in zip((os.getpid(), os.getppid()), workspaces, strict=False):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(str(tmp_path / "repo"),),
                location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
                started=_JUST_NOW,
            )
        )


@pytest.fixture(autouse=True)
def revealed_later(monkeypatch) -> list[tuple[pathlib.Path, str, bool]]:
    """The reveals handed to a new editor's own process (`reveal_later`), which no test starts."""
    started: list[tuple[pathlib.Path, str, bool]] = []
    monkeypatch.setattr(
        cli.reveal_later,
        "start",
        lambda path, comment, focus, launched_at: started.append((path, comment, focus)),
    )
    return started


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
            {"open": False}
            if message["op"] == "buffer"
            else {"holds": False}
            if message["op"] == "holds"
            else asked.append(record.location.workspace) or {"shown": True}
        ),
    )
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))
    return asked


@pytest.fixture(autouse=True)
def _reader_is_caleb(tmp_path, monkeypatch) -> None:
    """The reader is caleb.gregory, who starts the threads these tests' lemons reply in."""
    settings = tmp_path / "marj.toml"
    settings.write_text('author = "caleb.gregory"\n[identity]\nprefer = ["config"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))


def _report(path: pathlib.Path, text: str) -> None:
    """Write *text* to *path* and report it to kint, as marj's CLI does after a write."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    kind = "python" if path.suffix == ".py" else "markdown"
    notifications.observe(path, text, parse.parse(text, kind), identity.mine(config.load()))


def _with_a_lemon_s_reply(text: str, kind: str, *, anchor: tuple[int, int]) -> str:
    """*text* with a thread caleb.gregory started on *anchor*, and a reply to it from a lemon
    that he hasn't read."""
    added = edits.add_comment(
        text, kind, *anchor, author="caleb.gregory", body="why?",
        at="2026-12-01T00:00:00Z", comment_id="Root",
    )  # fmt: skip
    text = edits.apply(text, added.edits)
    replied = edits.reply(
        text, kind, "Root", author="HillyHad (Author)", body="because",
        at="2026-12-01T00:01:00Z", comment_id="Reply", by_lemon=True,
    )  # fmt: skip
    return edits.apply(text, replied.edits)


def _lemon_wrote_in(monkeypatch, note: pathlib.Path, *, session: str) -> None:
    """An unread reply in *note* from a lemon, and claude:abc, which runs in tmux session
    *session*, runs the command. The reply names no Lemon-ID, so the open goes beside the
    caller."""
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": session}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    monkeypatch.setenv("FAKE_CHANNEL", "claude:abc")
    _report(note, _with_a_lemon_s_reply("# Guide\n\nSome text.\n", "markdown", anchor=(9, 19)))


def _editor_open(*words: str) -> int:
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", *words])
    with pytest.raises(SystemExit) as exited:
        args.func(args)
    return exited.value.code


def test_an_editor_beside_the_lemon_without_the_file_open_gives_way_to_a_new_one(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "work", "lma")
    _lemon_wrote_in(monkeypatch, note, session="work")

    _editor_open(str(note))

    assert (shown, terminal_commands()) == (
        [],
        [["lemon", "open-beside", "claude:abc", "--", "/opt/bin/nvim", "+3", str(note.resolve())]],
    )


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


def test_with_no_lemon_the_editor_whose_workspace_holds_the_file_comes_before_your_own(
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
            )
        )

    _editor_open(str(guide))

    assert shown == ["repo-editor"]


def test_an_editor_that_doesnt_answer_passes_to_the_next(monkeypatch, shown, tmp_path) -> None:
    guide = tmp_path / "repo" / "guide.md"  # no lemon wrote in it, so no lemon to open beside
    _editors(tmp_path, "work", "lma")

    def request(record, message, timeout=None):
        if message["op"] == "buffer":
            return {"open": False}  # no unsaved text to look in
        if record.location.workspace == "work":
            raise registry.Unreachable("the socket is gone")
        if message["op"] == "holds":
            return {"holds": False}
        shown.append(record.location.workspace)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    exit_code = _editor_open(str(guide))

    assert (exit_code, shown) == (0, ["lma"])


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
    """*code* holds a thread anchored on its line 5, with an unread reply from a lemon."""
    text = "import os\n\n\ndef f(x):\n    return x + 1\n"
    _report(code, _with_a_lemon_s_reply(text, "python", anchor=(12, len(text))))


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


def _two_threads_with_lemon_replies(code: pathlib.Path) -> None:
    """*code* holds a thread on line 1 with a lemon's reply ("Older"), and one on line 5 with a
    later one ("Newer"), both unread."""
    text = "import os\n\n\ndef f(x):\n    return x + 1\n"
    for root, anchor, reply, at in (
        ("One", (0, 10), "Older", "2026-12-01T00:01:00Z"),
        ("Two", (12, len(text)), "Newer", "2026-12-01T00:02:00Z"),
    ):
        added = edits.add_comment(
            text, "python", *anchor, author="caleb.gregory", body="why?",
            at="2026-12-01T00:00:00Z", comment_id=root,
        )  # fmt: skip
        text = edits.apply(text, added.edits)
        replied = edits.reply(
            text, "python", root, author="HillyHad (Author)", body="because",
            at=at, comment_id=reply, by_lemon=True,
        )  # fmt: skip
        text = edits.apply(text, replied.edits)
    _report(code, text)


def _read(code: pathlib.Path, *comment_ids: str) -> None:
    doc, mine = parse.parse(code.read_text(), "python"), identity.mine(config.load())
    notifications.mark_seen(code, doc, comment_ids, mine)


@pytest.mark.parametrize(
    ("read", "opens_at"),
    [(("Newer",), "Older"), (("Newer", "Older"), None)],
    ids=["the newer one read", "both read"],
)
def test_the_editor_opens_at_the_newest_reply_you_haven_t_read(
    monkeypatch, shown, tmp_path, read, opens_at
) -> None:
    code = tmp_path / "scratch" / "code.py"
    _two_threads_with_lemon_replies(code)
    line = opens_at and listing.reply_line(code.read_text(), "python", opens_at)
    expected = [f"+{line}"] if line else []
    _read(code, *read)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))

    _editor_open(str(code), "--lemon", "claude:abc")

    assert terminal_commands()[0][5:] == [*expected, str(code.resolve())]


@pytest.mark.parametrize(
    ("row_showed", "opens_at"),
    [(["Older"], "Older"), ([], "Newer")],
    ids=["what the lemon's row showed", "no row: the newest unread"],
)
def test_lemon_opens_at_the_newest_comment_its_inbox_row_showed_reading_nothing(
    monkeypatch, shown, tmp_path, row_showed, opens_at
) -> None:
    code = (tmp_path / "scratch" / "code.py").resolve()
    _two_threads_with_lemon_replies(code)
    at = {"Older": "2026-12-01T00:01:00Z", "Newer": "2026-12-01T00:02:00Z"}
    row = lemonaid_inbox.row_channel(code, "claude:abc")
    if row_showed:
        shown = {str(code): {row: [messages.key(i, at[i]) for i in row_showed]}}
        lemonaid_inbox._save(lemonaid_inbox.State(shown, {}))
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    line = listing.reply_line(code.read_text(), "python", opens_at)

    _editor_open(str(code), "--lemon", "claude:abc")

    doc, mine = parse.parse(code.read_text(), "python"), identity.mine(config.load())
    assert terminal_commands()[0][5] == f"+{line}"
    assert [c.id for c in notifications.unread_by_lemons(code, doc, mine)] == ["Newer", "Older"]


def _row_showed_older(code: pathlib.Path) -> None:
    """claude:abc's inbox row last showed the older of two unread lemon replies in *code*."""
    _two_threads_with_lemon_replies(code)
    row = lemonaid_inbox.row_channel(code, "claude:abc")
    shown = {str(code): {row: [messages.key("Older", "2026-12-01T00:01:00Z")]}}
    lemonaid_inbox._save(lemonaid_inbox.State(shown, {}))


def test_the_inbox_row_s_command_reveals_its_comment_in_the_editor_holding_the_file(
    monkeypatch, tmp_path
) -> None:
    """As following a link does: the panel at the comment, reading nothing."""
    code = (tmp_path / "scratch" / "code.py").resolve()
    _row_showed_older(code)
    _editor(os.getpid(), workspace="other")
    asked: list[dict] = []

    def request(record, message, timeout=None):
        if message["op"] in ("buffer", "holds"):
            return {"open": False} if message["op"] == "buffer" else {"holds": True}
        asked.append(message)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))

    _editor_open(str(code), "--lemon", "claude:abc", "--focus")

    assert [(m["reply"], m.get("reveal"), m["focus"]) for m in asked] == [("Older", "Older", True)]


def test_the_inbox_row_s_command_hands_its_comment_to_the_new_editor_to_reveal(
    monkeypatch, shown, tmp_path, revealed_later
) -> None:
    code = (tmp_path / "scratch" / "code.py").resolve()
    _row_showed_older(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))

    _editor_open(str(code), "--lemon", "claude:abc", "--focus")

    assert terminal_commands()[0][:3] == ["lemon", "open-beside", "claude:abc"]
    assert revealed_later == [(code, "Older", True)]


@pytest.mark.parametrize("editor", ["nvim", "emacsclient"])
def test_the_reveal_waits_for_servers_started_from_before_the_launch(
    monkeypatch, shown, tmp_path, editor
) -> None:
    """The new editor's server can register before open-beside returns. emacsclient joins an
    emacs that may already run a server, which started before, so it gets the line only."""
    code = (tmp_path / "scratch" / "code.py").resolve()
    _row_showed_older(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    monkeypatch.setenv("EDITOR", editor)
    during_launch: list[float] = []
    opening = cli.host.open_beside

    def open_beside(lemon, command, focus):
        during_launch.append(time.time())
        opening(lemon, command, focus)

    monkeypatch.setattr(cli.host, "open_beside", open_beside)
    cutoffs: list[float] = []
    monkeypatch.setattr(
        cli.reveal_later,
        "start",
        lambda path, comment, focus, launched_at: cutoffs.append(launched_at),
    )

    _editor_open(str(code), "--lemon", "claude:abc", "--focus")

    assert len(cutoffs) == 1 and cutoffs[0] <= during_launch[0]


@pytest.mark.parametrize("launch", ["missing", "refused"])
def test_a_new_editor_that_doesn_t_start_is_given_nothing_to_reveal(
    monkeypatch, shown, tmp_path, revealed_later, launch
) -> None:
    code = (tmp_path / "scratch" / "code.py").resolve()
    _row_showed_older(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    if launch == "missing":
        monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    else:
        monkeypatch.setenv("FAKE_TERMINAL_REFUSES", "1")

    status = _editor_open(str(code), "--lemon", "claude:abc", "--focus")

    assert (status, revealed_later) == (1, [])


def test_an_editor_in_your_workspace_is_sent_the_reveal_itself(
    monkeypatch, tmp_path, revealed_later
) -> None:
    """From a shell, with no lemon: the editor in your terminal workspace shows the file."""
    code = (tmp_path / "scratch" / "code.py").resolve()
    _two_threads_with_lemon_replies(code)
    _editor(os.getpid(), workspace="lma")
    asked: list[dict] = []

    def request(record, message, timeout=None):
        if message["op"] in ("buffer", "holds"):
            return {"open": False} if message["op"] == "buffer" else {"holds": False}
        asked.append(message)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))

    _editor_open(str(code), "--comment", "Older")

    assert [m.get("reveal") for m in asked] == ["Older"]
    assert revealed_later == []


def test_with_a_line_nothing_is_revealed(monkeypatch, shown, tmp_path, revealed_later) -> None:
    code = (tmp_path / "scratch" / "code.py").resolve()
    _row_showed_older(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))

    _editor_open(str(code), "--lemon", "claude:abc", "--line", "2")

    assert revealed_later == []


def test_an_empty_buffer_in_the_editor_holding_the_file_has_no_reply_to_open_at(
    monkeypatch, tmp_path
) -> None:
    """The buffer is what the reader sees, so a reply only the saved file still holds isn't
    one to go to."""
    code = tmp_path / "scratch" / "code.py"
    _replied_in(code)
    _editor(os.getpid(), workspace="other")
    asked_to_show: list[object] = []

    def request(record, message, timeout=None):
        match message["op"]:
            case "holds":
                return {"holds": True}
            case "buffer":
                return {"open": True, "text": "", "state": "unsaved"}
        asked_to_show.append(message.get("reply"))
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(code))

    assert asked_to_show == [None]


def test_with_kint_s_store_broken_the_editor_opens_without_a_line(
    monkeypatch, shown, tmp_path, capsys
) -> None:
    from ..conftest import break_kint

    code = tmp_path / "scratch" / "code.py"
    _replied_in(code)
    lemons = {"claude:abc": {"front_end": "tmux", "instance": _SERVER, "workspace": "work"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    break_kint()

    exit_code = _editor_open(str(code), "--lemon", "claude:abc")

    assert exit_code == 0
    assert terminal_commands()[0][4:] == ["/opt/bin/nvim", str(code.resolve())]
    assert "couldn't ask kint" in capsys.readouterr().err


def test_a_file_whose_replier_has_ended_opens_beside_the_caller_at_that_reply(
    monkeypatch, shown, tmp_path
) -> None:
    code = tmp_path / "scratch" / "code.py"
    _replied_in(code)  # from claude:abc, which lemonaid no longer has
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    monkeypatch.setenv("FAKE_LEMONS", json.dumps({"codex:self": {"front_end": "plain"}}))

    exit_code = _editor_open(str(code))

    assert (exit_code, terminal_commands()) == (
        0,
        [["lemon", "open-beside", "codex:self", "--", "/opt/bin/nvim", "+5", str(code.resolve())]],
    )


def _ends_after_we_ask(monkeypatch) -> None:
    """Every replier still runs when marj asks, and may have ended when it opens beside it."""
    monkeypatch.setattr(cli.host, "has_ended", lambda lemon: False)


def _lemons_replied(note: pathlib.Path, *lemon_ids: str) -> None:
    """*note* holds a thread caleb.gregory started, with an unread reply from each lemon of
    *lemon_ids*, signed with its Lemon-ID, each a minute after the one before."""
    kind, text = "markdown", "# Guide\n\nSome text.\n"
    added = edits.add_comment(
        text, kind, 9, 19, author="caleb.gregory", body="why?",
        at="2026-12-01T00:00:00Z", comment_id="Root",
    )  # fmt: skip
    text = edits.apply(text, added.edits)
    for minute, lemon_id in enumerate(lemon_ids, start=1):
        signer = model.Signer(model.IdentityKey("lemonaid", lemon_id), f"{lemon_id} (Author)")
        replied = edits.reply(
            text, kind, "Root", author=signer.name, body="because",
            at=f"2026-12-01T00:0{minute}:00Z", comment_id=f"By{minute}", by_lemon=True,
            signer=signer,
        )  # fmt: skip
        text = edits.apply(text, replied.edits)
    _report(note, text)


def test_lemon_names_whom_to_open_beside_over_the_latest_replier(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "a-session", "b-session")
    lemons = {
        "claude:a": {"front_end": "tmux", "instance": _SERVER, "workspace": "a-session"},
        "B.work": {"front_end": "tmux", "instance": _SERVER, "workspace": "b-session"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    _lemons_replied(note, "A.work", "B.work")

    _editor_open(str(note), "--lemon", "claude:a")

    assert (shown, terminal_commands()[0][:3]) == ([], ["lemon", "open-beside", "claude:a"])


@pytest.mark.parametrize("line", [(), ("--line", "2")], ids=["at the reply", "--line"])
def test_a_remembered_lemons_file_that_isn_t_utf_8_doesn_t_stop_an_open(
    monkeypatch, shown, tmp_path, line
) -> None:
    note = tmp_path / "notes" / "guide.md"
    monkeypatch.setenv("FAKE_LEMONS", json.dumps({"A.work": {"front_end": "plain"}}))
    _lemons_replied(note, "A.work")
    identity._my_lemons_path().write_bytes(b"\xff\n")

    exit_code = _editor_open(str(note), *line)

    assert (exit_code, terminal_commands()[0][:3]) == (0, ["lemon", "open-beside", "A.work"])


def test_without_lemon_the_open_goes_beside_the_newest_replier(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    lemons = {name: {"front_end": "plain"} for name in ("A.work", "B.work", "codex:self")}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    _lemons_replied(note, "A.work", "B.work")

    _editor_open(str(note))

    assert terminal_commands()[0][:3] == ["lemon", "open-beside", "B.work"]


def test_a_replier_that_has_ended_gives_way_to_the_latest_one_still_running(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    lemons = {"A.work": {"front_end": "plain"}, "codex:self": {"front_end": "plain"}}
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    _lemons_replied(note, "A.work", "Ended.work")

    _editor_open(str(note))

    assert terminal_commands()[0][:3] == ["lemon", "open-beside", "A.work"]


def test_from_a_shell_a_file_whose_replier_has_ended_opens_in_your_editor(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "work", "lma")
    _lemons_replied(note, "Ended.work")

    exit_code = _editor_open(str(note))

    assert (exit_code, shown, terminal_commands()) == (0, ["lma"], [])


def test_from_a_shell_a_replier_that_ends_while_we_open_gives_way_to_your_editor(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "work", "lma")
    _lemons_replied(note, "Ended.work")
    _ends_after_we_ask(monkeypatch)

    exit_code = _editor_open(str(note))

    assert (exit_code, shown, terminal_commands()) == (0, ["lma"], [])


def test_a_read_newer_reply_leaves_the_open_to_the_older_replier_s(
    monkeypatch, shown, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "a-session", "b-session")
    lemons = {
        "A.work": {"front_end": "tmux", "instance": _SERVER, "workspace": "a-session"},
        "B.work": {"front_end": "tmux", "instance": _SERVER, "workspace": "b-session"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    _lemons_replied(note, "A.work", "B.work")
    doc, mine = parse.parse(note.read_text(), "markdown"), identity.mine(config.load())
    notifications.mark_seen(note, doc, ["By2"], mine)

    _editor_open(str(note))

    assert (shown, terminal_commands()[0][:3]) == ([], ["lemon", "open-beside", "A.work"])


def test_with_every_reply_read_an_open_goes_beside_the_caller(monkeypatch, shown, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editors(tmp_path, "alpha", "beta")
    lemons = {
        "Alpha.work": {"front_end": "tmux", "instance": _SERVER, "workspace": "alpha"},
        "claude:beta": {"front_end": "tmux", "instance": _SERVER, "workspace": "beta"},
    }
    monkeypatch.setenv("FAKE_LEMONS", json.dumps(lemons))
    monkeypatch.setenv("FAKE_CHANNEL", "claude:beta")  # the calling lemon
    _lemons_replied(note, "Alpha.work")
    doc, mine = parse.parse(note.read_text(), "markdown"), identity.mine(config.load())
    notifications.mark_seen(note, doc, ["By1"], mine)

    _editor_open(str(note))

    assert (shown, terminal_commands()[0][:3]) == ([], ["lemon", "open-beside", "claude:beta"])


def test_a_replier_that_ends_while_we_open_gives_way_to_the_caller_at_its_reply(
    monkeypatch, shown, tmp_path
) -> None:
    code = tmp_path / "scratch" / "code.py"
    _replied_in(code)  # from claude:abc
    _ends_after_we_ask(monkeypatch)
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    monkeypatch.setenv("FAKE_LEMONS", json.dumps({"codex:self": {"front_end": "plain"}}))

    exit_code = _editor_open(str(code))

    assert (exit_code, terminal_commands()) == (
        0,
        [["lemon", "open-beside", "codex:self", "--", "/opt/bin/nvim", "+5", str(code.resolve())]],
    )


def test_a_named_lemon_that_has_ended_fails_so_the_inbox_can_fall_back(
    monkeypatch, capsys, shown, tmp_path
) -> None:
    monkeypatch.setenv("FAKE_CHANNEL", "codex:self")
    monkeypatch.setenv("FAKE_LEMONS", json.dumps({"codex:self": {"front_end": "plain"}}))

    exit_code = _editor_open(str(tmp_path / "guide.md"), "--lemon", "claude:ended")

    assert (exit_code, terminal_commands()) == (1, [])
    assert "couldn't open an editor beside claude:ended" in capsys.readouterr().err


def test_a_named_lemon_s_file_opens_in_a_new_editor_beside_it(monkeypatch, shown, tmp_path) -> None:
    guide = tmp_path / "repo" / "guide.md"
    _editors(tmp_path, "work", "lma")  # both started just now, neither with the file open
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
) -> None:
    """A live editor server in tmux session *workspace*."""
    registry.write(
        registry.Record(
            pid=pid,
            socket="/nowhere.sock",
            roots=roots,
            location=location.Location("tmux", _SERVER, workspace, pane=f"%{pid}"),
            started=started,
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
        if message["op"] == "buffer":
            return {"open": False}  # no unsaved text to look in
        if message["op"] == "holds":
            return {"holds": record.pid == holding}
        shown_by.append(record.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    return shown_by


def test_a_stalled_editor_doesn_t_hold_up_one_that_has_the_file_open(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    healthy, stalled = os.getppid(), os.getpid()
    _editor(stalled)
    _editor(healthy)
    _lemon_in_work(monkeypatch)
    asked: list[tuple[int, str, float | None]] = []

    def request(record, message, timeout=None):
        if message["op"] == "buffer":
            return {"open": False}  # no unsaved text to look in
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
        if message["op"] == "buffer":
            return {"open": False}  # no unsaved text to look in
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
    guide = tmp_path / "repo" / "guide.md"  # no lemon wrote in it, so no lemon to open beside
    healthy, stalled = os.getppid(), os.getpid()
    repo = (str(tmp_path / "repo"),)
    _editor(stalled, workspace="lma", roots=repo, started=2.0)  # yours, and newer: else first
    _editor(healthy, workspace="work", roots=repo)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("tmux", _SERVER, "lma"))
    shows: list[int] = []

    def request(record, message, timeout=None):
        if message["op"] == "buffer":
            return {"open": False}  # no unsaved text to look in
        if message["op"] == "holds":
            if record.pid != stalled:
                return {"holds": False}
            if silence == "its server doesn't answer":
                raise registry.Unreachable("the editor server didn't answer: timed out")
            return {"holds": None}
        shows.append(record.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)

    _editor_open(str(guide))

    assert shows == [healthy]


def test_an_editor_with_the_file_open_is_used_wherever_it_is(monkeypatch, tmp_path) -> None:
    note = tmp_path / "notes" / "guide.md"
    elsewhere, beside = os.getpid(), os.getppid()
    _editor(elsewhere, workspace="other")
    _editor(beside)
    _lemon_in_work(monkeypatch)
    shown_by = _shown_by(monkeypatch, holding=elsewhere)

    _editor_open(str(note), "--lemon", "claude:abc")

    assert (shown_by, terminal_commands()) == ([elsewhere], [])


def test_an_editor_with_the_file_open_shows_it_without_asking_where_the_replier_is(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    _editor(os.getpid(), workspace="other")
    _report(note, _with_a_lemon_s_reply("# Guide\n\nSome text.\n", "markdown", anchor=(9, 19)))
    shown_by = _shown_by(monkeypatch, holding=os.getpid())
    asked_lemonaid: list[str] = []
    monkeypatch.setattr(cli.host, "has_ended", lambda lemon: asked_lemonaid.append(lemon) or False)
    monkeypatch.setattr(cli.host, "own_channel", lambda: asked_lemonaid.append("self") or "")

    _editor_open(str(note))

    assert (shown_by, asked_lemonaid) == ([os.getpid()], [])


def test_a_server_older_than_holds_is_asked_whether_it_has_the_buffer(
    monkeypatch, tmp_path
) -> None:
    note = tmp_path / "notes" / "guide.md"
    older = os.getpid()
    _editor(older, workspace="other")  # outside the lemon's workspace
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

    # the second `buffer` looks in its text for an unread reply to open at
    assert (asked, terminal_commands()) == (["holds", "buffer", "buffer", "show"], [])


def test_the_editors_holding_a_file_count_each_editor_s_servers_once(monkeypatch) -> None:
    """Each of an editor's servers says it holds what the editor holds; the one with the
    file open itself answers for it."""

    def record(pid: int, editor: int, started: float) -> registry.Record:
        return registry.Record(
            pid=pid,
            socket="/nowhere.sock",
            roots=(),
            location=location.Location("plain"),
            started=started,
            editor=editor,
        )

    for_its_cwd, for_the_root, another_editor = (
        record(1, 7, 3.0),
        record(2, 7, 2.0),
        record(3, 9, 1.0),
    )
    monkeypatch.setattr(
        cli.registry,
        "request",
        lambda server, message, timeout=None: (
            {"holds": True, "open": True} if server.pid == 2 else {"holds": True}
        ),
    )
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("plain"))

    holding, silent = cli._probe(
        [for_its_cwd, for_the_root, another_editor], pathlib.Path("/notes/plan.md")
    )

    assert (holding, silent) == ([for_the_root, another_editor], set())


def test_a_comment_isn_t_shown_from_disk_by_another_server_of_an_editor_that_didn_t_answer(
    monkeypatch, tmp_path
) -> None:
    """The editor's server that has the file open doesn't answer the show; its other server,
    whose root covers the file, would show the file from disk, without a reply still unsaved
    in the editor's buffer."""
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    target = tmp_path / "repo" / "guide.md"
    target.parent.mkdir()
    target.write_text("# guide\n")

    def record(pid: int, started: float) -> registry.Record:
        return registry.Record(
            pid=pid,
            socket="/nowhere.sock",
            roots=(str(tmp_path / "repo"),),
            location=location.Location("plain"),
            started=started,
            editor=7,
        )

    has_it_open, its_sibling = record(os.getpid(), 2.0), record(os.getppid(), 1.0)
    registry.write(has_it_open)
    registry.write(its_sibling)
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("plain"))
    shown_by: list[int] = []

    def request(server, message, timeout=None):
        if message["op"] == "holds":
            return {"holds": True, "open": True} if server.pid == os.getpid() else {"holds": True}
        if message["op"] == "buffer":
            return {"open": False}
        if server.pid == os.getpid():
            raise registry.Unreachable("it didn't answer")
        shown_by.append(server.pid)
        return {"shown": True}

    monkeypatch.setattr(cli.registry, "request", request)
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", str(target), "--comment", "c01"])

    with pytest.raises(SystemExit):
        args.func(args)

    assert shown_by == []


def test_an_editor_that_didn_t_answer_is_asked_to_show_the_file_once(monkeypatch, tmp_path) -> None:
    """Neither of the editor's servers said whether it holds the file; once one of them
    doesn't answer the show, the other would show the file from disk."""
    monkeypatch.setenv("MARJ_STATE_DIR", str(tmp_path / "state"))
    target = tmp_path / "repo" / "guide.md"
    target.parent.mkdir()
    target.write_text("# guide\n")
    for pid, started in ((os.getpid(), 2.0), (os.getppid(), 1.0)):
        registry.write(
            registry.Record(
                pid=pid,
                socket="/nowhere.sock",
                roots=(str(tmp_path / "repo"),),
                location=location.Location("plain"),
                started=started,
                editor=7,
            )
        )
    monkeypatch.setattr(cli.location, "here", lambda: location.Location("plain"))
    asked_to_show: list[int] = []

    def request(server, message, timeout=None):
        if message["op"] == "show":
            asked_to_show.append(server.pid)
        raise registry.Unreachable("it didn't answer")

    monkeypatch.setattr(cli.registry, "request", request)
    parser = argparse.ArgumentParser()
    cli.setup_parser(parser.add_subparsers(dest="command"))
    args = parser.parse_args(["editor", "open", str(target), "--comment", "c01"])

    with pytest.raises(SystemExit):
        args.func(args)

    assert len(asked_to_show) == 1
