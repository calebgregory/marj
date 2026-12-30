"""Revealing a comment in an editor that `marj editor open` has just started, which it could
give only a line. A small detached process (`start`) waits for the new editor's server to
appear and hold the file, then sends it the `show` with the reveal that a running editor gets
(`bridge`). An editor that takes longer than `_WAIT_SECONDS` to start gets the line only.

This is a workaround, and we know it: polling the registry for a while and guessing which new
server is the editor this launch started. We accept it because it needs nothing new in the
editors or the server, and should be right nearly always, and where it can't tell, it gives up
and leaves the line. If it turns out to miss or misdeliver often enough to bother people, the
next step is to name the launch: give the editor an id in its environment (`MARJ_LAUNCH`),
have its server put that id in its registry record, and wait for that server alone. That
covers nvim and emacs but not `emacsclient` joining an emacs already running, which never sees
the environment it is started with; there, `emacsclient --eval` calling the client's reveal
would be the way.
"""

import os
import pathlib
import subprocess
import sys
import time
import typing as ty

from . import registry

_WAIT_SECONDS: ty.Final = 10.0
_EVERY_SECONDS: ty.Final = 0.25


def start(path: pathlib.Path, comment_id: str, focus: bool, launched_at: float) -> None:
    """Start the process that reveals *comment_id* in *path* once the editor launched at
    *launched_at* holds it, and return at once; it outlives this command, with nothing to say
    to it."""
    subprocess.Popen(
        [
            sys.executable, "-c",
            "import sys; from marj.lsp import reveal_later; reveal_later.main(sys.argv[1:])",
            str(path), comment_id, "focus" if focus else "", str(launched_at),
        ],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )  # fmt: skip


def main(argv: list[str]) -> None:
    path, comment_id, focus, started = argv
    when_shown(pathlib.Path(path), comment_id, focus=bool(focus), started_after=float(started))


def when_shown(
    path: pathlib.Path,
    comment_id: str,
    *,
    focus: bool,
    started_after: float,
    wait_seconds: float = _WAIT_SECONDS,
) -> bool:
    """Reveal *comment_id* in the editor server started after *started_after* that holds
    *path*, asking every `_EVERY_SECONDS` for up to *wait_seconds*, every request within that
    time; whether it did. Only a server started since, so an editor that was already running
    isn't taken for the new one, nor any other server of that editor's; and when more than one editor
    does, another launch on the file is under way, so none is: the new editor keeps the line. An editor
    may run several servers (`registry.one_per_editor`), which count as one. Nothing names the editor a
    launch started, so a second launch whose editor holds the file first, alone, can still get it."""
    message = {"op": "show", "path": str(path), "line": None, "reply": comment_id,
               "reveal": comment_id, "focus": focus}  # fmt: skip
    deadline = time.monotonic() + wait_seconds

    def left() -> float:
        return deadline - time.monotonic()

    def ask(server: registry.Record, asked: dict[str, ty.Any]) -> dict[str, ty.Any]:
        if (remaining := left()) <= 0:
            raise TimeoutError
        return registry.request(server, asked, remaining)

    # an editor that ran a server before the launch isn't the new one, though it may have
    # started another since, for a file under another root; kept across passes, since its
    # older server may stop meanwhile
    running_before: set[tuple[str, int]] = set()
    while left() > 0:
        holders: list[registry.Holder] = []
        unanswered: list[registry.Record] = []
        try:
            servers = registry.live()
            running_before |= {
                registry.editor_of(s)
                for s in servers
                if s.started < started_after and s.editor is not None
            }
            for server in servers:
                if (
                    server.started < started_after
                    or registry.editor_of(server) in running_before
                    or server.pid == os.getpid()
                ):
                    continue
                try:
                    answer = ask(server, {"op": "holds", "path": str(path)})
                except registry.Unreachable:
                    unanswered.append(server)  # still starting: it may hold the file too
                    continue
                if answer.get("holds") is None:  # its editor didn't say
                    unanswered.append(server)
                elif answer["holds"]:
                    holders.append(registry.Holder(server, answer.get("open") is True))
            editors = registry.one_per_editor(holders)
            if len(editors) > 1:
                return False  # another launch on this file: which editor is ours is unknown
            only_its_servers_unanswered = all(
                registry.editor_of(server) in map(registry.editor_of, editors)
                for server in unanswered
            )
            if editors and only_its_servers_unanswered:
                return bool(ask(editors[0], message).get("shown"))
        except (TimeoutError, registry.Unreachable):
            return False
        time.sleep(max(0.0, min(_EVERY_SECONDS, left())))
    return False
