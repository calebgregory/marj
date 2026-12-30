import pathlib
import typing as ty

from marj import location
from marj.lsp import registry, reveal_later

_PLAN: ty.Final = pathlib.Path("/notes/plan.md")


def _server(pid: int, started: float) -> registry.Record:
    return registry.Record(
        pid=pid,
        socket="/nowhere.sock",
        roots=(),
        location=location.Location("plain"),
        started=started,
    )


class _Servers:
    """Editor servers that hold the file, the time each takes to answer, and a clock that
    moves only as they answer, so a slow one uses up the time it should."""

    def __init__(self, monkeypatch, servers: list[registry.Record], *, slow: float = 0.0) -> None:
        self.now = 0.0
        self.asked: list[tuple[int, str, float]] = []  # pid, op, the timeout it was given
        self.unreachable_once = {s.pid for s in servers if s.pid == 2}
        self.slow = slow
        monkeypatch.setattr(reveal_later.registry, "live", lambda: servers)
        monkeypatch.setattr(reveal_later.registry, "request", self.request)
        monkeypatch.setattr(reveal_later.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(reveal_later.time, "sleep", self.sleep)

    def request(self, server, message, timeout=None):
        self.asked.append((server.pid, message["op"], timeout))
        self.now += self.slow
        if server.pid in self.unreachable_once:
            self.unreachable_once.discard(server.pid)
            raise registry.Unreachable("still starting")
        return {"holds": True} if message["op"] == "holds" else {"shown": True}

    def sleep(self, seconds: float) -> None:
        self.now += seconds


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
