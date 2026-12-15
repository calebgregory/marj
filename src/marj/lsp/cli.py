"""`marj lsp`, which an editor starts, and `marj editor`, through which a lemon reaches
the editor that started it.

    marj lsp
    marj editor open <path> [--line <n>] [--lemon <channel>] [--focus]
    marj editor notify <message>
    marj editor nvim-path
    marj editor emacs-path
"""

import argparse
import concurrent.futures
import functools
import os
import pathlib
import shlex
import shutil
import sys
import time
import typing as ty

from .. import config, host, location
from ..comments import listing, model, notice
from . import registry

_PROBE_SECONDS: ty.Final = 0.5
# The nvim client: a plugin directory to put on nvim's 'runtimepath' (see `nvim/lua/marj`).
_NVIM_CLIENT: ty.Final = pathlib.Path(__file__).parent / "nvim"
# The emacs client: a directory to put on emacs's `load-path` (see `emacs/marj.el`).
_EMACS_CLIENT: ty.Final = pathlib.Path(__file__).parent / "emacs"
# The editors with a marj client, by the program `$EDITOR` names.
_EDITORS_WITH_A_CLIENT: ty.Final = frozenset({"nvim", "emacs", "emacsclient"})


class _NoEditor(Exception):
    pass


class _Unreachable(_NoEditor):
    """No editor asked answered at all, as against one that answered with a refusal."""


def _lsp(_: argparse.Namespace) -> None:
    from . import server  # imported here, so other commands start without loading pygls

    server.main()


def _open(a: argparse.Namespace) -> None:
    target = a.path.resolve()
    if a.line is not None and a.line < 1:
        raise _NoEditor("--line counts from 1")
    servers = registry.live()

    # The reply the file is about, the latest unread one (from the named lemon, if one is),
    # after dismissals, so the lemon chosen and the reply opened at belong together.
    latest = notice.latest_reply(target, a.lemon)

    @functools.cache
    def lemon() -> str:
        replier = latest.lemon if latest else ""
        return a.lemon or replier or host.own_channel()

    # With no line asked for, it opens at that reply, which an editor finds in its buffer,
    # where an unsaved reply is too.
    reply = latest.comment if latest and a.line is None else None
    message = {
        "op": "show",
        "path": str(target),
        "line": a.line,
        "reply": reply,
        "focus": a.focus,
    }
    unreachable: list[str] = []
    for server in _editors_to_ask(servers, target, a.lemon, lemon):
        try:
            answer = registry.request(server, message)
        except registry.Unreachable as error:
            unreachable.append(str(error))
            continue
        if "error" in answer:
            raise _NoEditor(answer["error"])
        if not answer.get("shown"):
            raise _NoEditor(f"the editor didn't open {a.path}")
        if a.focus and server.location.pane:  # and take you there
            try:
                host.bring_forward(server.location)
            except host.Unavailable as error:
                print(f"marj editor: not brought forward: {error}", file=sys.stderr)
        return
    line = a.line or (_line_on_disk(target, reply) if reply else None)
    _open_beside(lemon(), target, line, a.focus, unreachable)


def _editors_to_ask(
    servers: list[registry.Record],
    target: pathlib.Path,
    named_lemon: str,
    lemon: ty.Callable[[], str],
) -> list[registry.Record]:
    """The editors to ask in turn to show *target*. When none of them shows it, the caller
    opens a new one beside the lemon.

    First, an editor that already has the file open, wherever it is: a second nvim on the file
    would stop at the swap-file prompt, and two buffers on one file can overwrite each other.
    Then, among the editors allowed, the one you were in most recently, if you were in it
    within `recent_focus_minutes` (marj's config). With a lemon named (as a reply row's Enter
    does), the editors allowed are those in its terminal workspace: an editor elsewhere would
    be in some other workspace, often not the one you mean. With none named, they are those
    whose workspace holds the file, those beside the lemon the file is about, and those in
    your own terminal workspace. With no lemon to open a new editor beside, every editor
    allowed comes last, however long ago you were in it. An editor that doesn't say quickly
    whether it has the file open is asked last."""
    if not servers:
        return []
    allowed = (
        _near(servers, host.lemon_location(named_lemon))
        if named_lemon
        else [
            *[record for record in servers if record.covers(target)],
            *_near(servers, host.lemon_location(lemon()) if lemon() else None),
            *_near(servers, location.here()),
        ]
    )
    holding, silent = _probe(servers, target)
    recent_seconds = config.load().recent_focus_minutes * 60
    now = time.time()
    recently_focused = [
        record
        for record in registry.by_focus(allowed)
        if record.focused_within(recent_seconds, now)
    ]
    stale = [] if lemon() else registry.by_focus(allowed)
    ordered = _unique([*holding, *recently_focused, *stale])
    return sorted(ordered, key=lambda record: record.pid in silent)


def _probe(
    servers: list[registry.Record], path: pathlib.Path
) -> tuple[list[registry.Record], set[int]]:
    """The servers that have *path* open, the one you were in most recently first, and the
    pids of those that didn't answer in time. All are asked at once, so a stalled editor
    holds up the rest no longer than one probe."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(servers)) as pool:
        answers = list(pool.map(lambda record: _has_open(record, path), servers))
    holding = [record for record, has_it in zip(servers, answers, strict=True) if has_it]
    silent = {record.pid for record, has_it in zip(servers, answers, strict=True) if has_it is None}
    return registry.by_focus(holding), silent


def _unique(records: list[registry.Record]) -> list[registry.Record]:
    """*records* without repeats, each where it first appears."""
    seen: set[int] = set()
    unique = []
    for record in records:
        if record.pid not in seen:
            seen.add(record.pid)
            unique.append(record)
    return unique


def _line_on_disk(target: pathlib.Path, reply: str) -> int | None:
    """The line of the anchor whose thread holds *reply* in the file as saved: for a new
    editor, which has no buffer of it yet."""
    kind = model.file_kind(str(target))
    if kind is None:
        return None
    try:
        with open(target, encoding="utf-8", newline="") as file:  # offsets need its line endings
            text = file.read()
    except (OSError, UnicodeDecodeError):
        return None
    return listing.reply_line(text, kind, reply)


def _near(servers: list[registry.Record], where: location.Location | None) -> list[registry.Record]:
    return [record for record in servers if where and location.near(record.location, where)]


def _open_beside(
    lemon: str, target: pathlib.Path, line: int | None, focus: bool, unreachable: list[str]
) -> None:
    if not lemon:
        raise _NoEditor(
            "; ".join(unreachable)
            if unreachable
            else f"no editor server has a workspace that holds {target}, none runs in your"
            " terminal workspace, and no lemon wrote in it to open an editor beside"
        )
    command = _editor_argv(target, line)
    # By its full path: a pane that can't find the program would close at once, and lemonaid
    # would already have said it opened, so a missing editor must fail here, where the inbox
    # can still fall back to the row's URI.
    program = shutil.which(command[0])
    if program is None:
        raise _NoEditor(f"{command[0]} isn't on PATH, so no editor can open beside {lemon}")
    if pathlib.Path(program).name not in _EDITORS_WITH_A_CLIENT:
        print(
            f"marj editor: $EDITOR is {command[0]}; only nvim and emacs have a marj client, so"
            " the file opens without its comments",
            file=sys.stderr,
        )
    # absolute, since the new window runs it in the lemon's directory, not ours
    command = [str(pathlib.Path(program).absolute()), *command[1:]]
    try:
        host.open_beside(lemon, command, focus)
    except host.Unavailable as error:
        raise _NoEditor(f"couldn't open an editor beside {lemon}: {error}") from error


def _editor_argv(target: pathlib.Path, line: int | None) -> list[str]:
    """`$EDITOR` (else nvim) on *target*, at *line* in the `+<line>` form vi and emacs take."""
    command = shlex.split(os.environ.get("EDITOR") or "") or ["nvim"]
    return [*command, *([f"+{line}"] if line else []), str(target)]


def _notify(a: argparse.Namespace) -> None:
    servers = registry.live()
    if not servers:
        raise _NoEditor("no editor server is running")
    _ask(servers, {"op": "message", "text": a.message})  # shown wherever that editor is


def _nvim_path(_: argparse.Namespace) -> None:
    print(_NVIM_CLIENT)


def _emacs_path(_: argparse.Namespace) -> None:
    print(_EMACS_CLIENT)


def _ask(
    servers: list[registry.Record], message: dict[str, ty.Any]
) -> tuple[registry.Record, dict[str, ty.Any]]:
    """Ask the server in the caller's terminal workspace, else the newest, passing over any
    that doesn't answer."""
    unreachable = []
    for server in registry.by_preference(servers, location.here()):
        try:
            answer = registry.request(server, message)
        except registry.Unreachable as error:
            unreachable.append(str(error))
            continue
        if "error" in answer:
            raise _NoEditor(answer["error"])
        return server, answer
    raise _Unreachable("; ".join(unreachable))


def _has_open(server: registry.Record, path: pathlib.Path) -> bool | None:
    """Whether *server*'s editor has *path* open, in any buffer, asked briefly; None when it
    didn't answer in time, so a stalled editor can't hold up one that answers. A server older
    than `holds` knows only the files it was given, so we ask it that."""
    try:
        answer = registry.request(
            server, {"op": "holds", "path": str(path)}, timeout=_PROBE_SECONDS
        )
        if "error" not in answer:
            holds = answer.get("holds")
            return None if holds is None else bool(holds)  # None: its editor didn't answer
        answer = registry.request(
            server, {"op": "buffer", "path": str(path)}, timeout=_PROBE_SECONDS
        )
    except registry.Unreachable:
        return None
    return bool(answer.get("open"))


def _run_editor(a: argparse.Namespace) -> ty.NoReturn:
    try:
        a.editor_func(a)
    except _NoEditor as error:
        print(f"marj editor: {error}", file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


def setup_parser(subparsers: argparse._SubParsersAction) -> None:
    lsp = subparsers.add_parser(
        "lsp", help="the review-comments language server, which an editor starts over stdio"
    )
    lsp.set_defaults(func=_lsp)

    editor = subparsers.add_parser(
        "editor",
        help="open a file or show a message in the editor running `marj lsp`",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = editor.add_subparsers(dest="editor_command", required=True)

    opening = sub.add_parser(
        "open",
        help="open a file in an editor: one that already has it open; else the one you were in"
        " most recently, if within recent_focus_minutes (marj's config), among those in the"
        " --lemon's terminal workspace (tmux session, WezTerm workspace), or without --lemon,"
        " those whose workspace holds the file, beside the lemon whose reply in it you haven't"
        " read, or in your terminal workspace; else a new one beside that lemon ($EDITOR, else"
        " nvim)",
    )
    opening.add_argument("path", type=pathlib.Path)
    opening.add_argument("--line", type=int, help="the line to show, from 1")
    opening.add_argument(
        "--lemon",
        default="",
        help="the lemon (its channel) the file is about, as an inbox opener's {under} gives it."
        " Naming one opens the file beside it: in an editor in its terminal workspace, else a"
        " new one there, and elsewhere only in an editor that already has the file open."
        " Without it, or empty, the lemon is the one whose reply in the file you haven't read,"
        " else the caller",
    )
    opening.add_argument(
        "--focus",
        action="store_true",
        help="move the cursor there, and switch your terminal to the editor's tmux window or"
        " WezTerm pane, on your own tmux server or WezTerm instance; by default the cursor"
        " stays put",
    )
    opening.set_defaults(editor_func=_open)

    notify = sub.add_parser("notify", help="show a message in the editor")
    notify.add_argument("message")
    notify.set_defaults(editor_func=_notify)

    nvim_path = sub.add_parser(
        "nvim-path",
        help="print the nvim client's plugin directory, to add to nvim's 'runtimepath'",
    )
    nvim_path.set_defaults(editor_func=_nvim_path)

    emacs_path = sub.add_parser(
        "emacs-path",
        help="print the emacs client's directory, to add to emacs's `load-path`",
    )
    emacs_path.set_defaults(editor_func=_emacs_path)

    editor.set_defaults(func=_run_editor)
