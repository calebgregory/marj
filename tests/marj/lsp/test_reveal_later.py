import pathlib
import typing as ty

from marj import location
from marj.lsp import registry, reveal_later

_PLAN: ty.Final = pathlib.Path("/notes/plan.md")


def _server(pid: int, started: float, *, editor: int | None = None) -> registry.Record:
    return registry.Record(
        pid=pid,
        socket="/nowhere.sock",
        roots=(),
        location=location.Location("plain"),
        started=started,
        editor=editor,
    )


class _Servers:
    """Editor servers that hold the file, the time each takes to answer, and a clock that
    moves only as they answer, so a slow one uses up the time it should."""

    def __init__(
        self,
        monkeypatch,
        servers: list[registry.Record],
        *,
        slow: float = 0.0,
        open_in: frozenset[int] = frozenset(),
        editor_silent_once: frozenset[int] = frozenset(),
    ) -> None:
        self.open_in = open_in  # the pids of servers that have the file open themselves
        # the pids of servers whose editor doesn't answer `holds` the first time
        self.editor_silent_once = set(editor_silent_once)
        self.now = 0.0
        self.asked: list[tuple[int, str, float]] = []  # pid, op, the timeout it was given
        self.unreachable_once = {s.pid for s in servers if s.pid == 2}
        self.slow = slow
        self.servers = servers  # what `live` answers; a test may change it between passes
        monkeypatch.setattr(reveal_later.registry, "live", lambda: self.servers)
        monkeypatch.setattr(reveal_later.registry, "request", self.request)
        monkeypatch.setattr(reveal_later.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(reveal_later.time, "sleep", self.sleep)

    def request(self, server, message, timeout=None):
        self.asked.append((server.pid, message["op"], timeout))
        self.now += self.slow
        if server.pid in self.unreachable_once:
            self.unreachable_once.discard(server.pid)
            raise registry.Unreachable("still starting")
        if message["op"] == "holds" and server.pid in self.editor_silent_once:
            self.editor_silent_once.discard(server.pid)
            return {"holds": None}
        if message["op"] == "holds":
            return {"holds": True, "open": True} if server.pid in self.open_in else {"holds": True}
        return {"shown": True}

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.after_a_pass()

    def after_a_pass(self) -> None:
        """What changes between passes; a test replaces it."""


def test_the_new_editor_is_sent_the_reveal_once_it_holds_the_file(monkeypatch) -> None:
    servers = _Servers(monkeypatch, [_server(1, 5.0), _server(2, 20.0)])

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0)

    assert shown is True
    assert [(pid, op) for pid, op, _ in servers.asked] == [(2, "holds"), (2, "holds"), (2, "show")]


def test_an_editor_running_before_is_never_taken_for_the_new_one(monkeypatch) -> None:
    servers = _Servers(monkeypatch, [_server(1, 5.0)])

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=False, started_after=10.0)

    assert (shown, servers.asked) == (False, [])


def test_with_two_new_editors_holding_the_file_neither_is_sent_anything(monkeypatch) -> None:
    """Two launches on one file, or a comment's launch and a later `--line` one."""
    servers = _Servers(monkeypatch, [_server(21, 21.0), _server(22, 22.0)])

    first = reveal_later.when_shown(_PLAN, "p1a", focus=True, started_after=10.0)
    second = reveal_later.when_shown(_PLAN, "p1b", focus=False, started_after=11.0)

    assert (first, second) == (False, False)
    assert {op for _, op, _ in servers.asked} == {"holds"}


def test_a_slow_answer_uses_up_the_wait_and_nothing_is_shown_after_it(monkeypatch) -> None:
    servers = _Servers(monkeypatch, [_server(21, 21.0), _server(23, 23.0)], slow=0.5)

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0, wait_seconds=0.25)

    assert shown is False
    assert servers.asked == [(21, "holds", 0.25)]  # given what was left, and no one after


def test_a_pass_with_a_new_editor_that_didn_t_answer_decides_nothing(monkeypatch) -> None:
    """Server 2 doesn't answer the first time; it may hold the file too."""
    servers = _Servers(monkeypatch, [_server(22, 22.0), _server(2, 21.0)])

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0)

    assert shown is False
    assert "show" not in {op for _, op, _ in servers.asked}


def test_the_servers_of_one_new_editor_are_one_editor(monkeypatch) -> None:
    """nvim set up as the docs say runs a server for its cwd and one for the file's root."""
    servers = _Servers(
        monkeypatch,
        [_server(21, 21.0, editor=7), _server(22, 22.0, editor=7)],
        open_in=frozenset({22}),
    )

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0)

    assert shown is True
    assert [(pid, op) for pid, op, _ in servers.asked] == [
        (21, "holds"),
        (22, "holds"),
        (22, "show"),
    ]


def test_a_new_editor_s_server_that_didn_t_answer_doesn_t_hold_up_its_reveal(monkeypatch) -> None:
    """Server 2 doesn't answer the first time, but it runs in the editor that holds the
    file, so it can't be another launch's."""
    servers = _Servers(
        monkeypatch,
        [_server(22, 22.0, editor=7), _server(2, 21.0, editor=7)],
        open_in=frozenset({22}),
    )

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0)

    assert shown is True
    assert [(pid, op) for pid, op, _ in servers.asked] == [
        (22, "holds"),
        (2, "holds"),
        (22, "show"),
    ]


def test_an_editor_running_before_is_never_taken_for_the_new_one_by_a_server_it_started_since(
    monkeypatch,
) -> None:
    """An nvim that was running starts a server for a file under another root after the
    launch; that server is new, but its editor isn't."""
    servers = _Servers(
        monkeypatch,
        [_server(1, 5.0, editor=7), _server(22, 22.0, editor=7)],
        open_in=frozenset({22}),
    )

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0, wait_seconds=1.0)

    assert (shown, servers.asked) == (False, [])


def test_a_new_server_whose_editor_didn_t_say_whether_it_holds_the_file_decides_nothing(
    monkeypatch,
) -> None:
    """Server 21's editor doesn't answer the first time, and once it does, it holds the file
    too: another launch's editor, so neither is sent the comment."""
    servers = _Servers(
        monkeypatch,
        [_server(21, 21.0, editor=8), _server(22, 22.0, editor=7)],
        open_in=frozenset({22}),
        editor_silent_once=frozenset({21}),
    )

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0)

    assert shown is False
    assert "show" not in {op for _, op, _ in servers.asked}


def test_an_editor_running_before_stays_known_after_its_older_server_stops(monkeypatch) -> None:
    """Its server from before the launch stops after the first pass, leaving only the one it
    started since."""
    older, newer = _server(1, 5.0, editor=7), _server(22, 22.0, editor=7)
    servers = _Servers(monkeypatch, [older, newer], open_in=frozenset({22}))

    def older_stops() -> None:
        servers.servers = [newer]

    servers.after_a_pass = older_stops

    shown = reveal_later.when_shown(_PLAN, "p1b", focus=True, started_after=10.0, wait_seconds=1.0)

    assert (shown, servers.asked) == (False, [])
