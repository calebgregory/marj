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
import sqlite3
import sys
import time
import typing as ty

from .. import config, host, identity, lemonaid_inbox, location
from ..comments import listing, model, notifications, parse
from . import registry, reveal_later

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
    if a.line is not None and a.comment is not None:
        raise _NoEditor("--line or --comment, not both")
    servers = registry.live()

    # First the editors that already have it open, wherever they are, since a second nvim on the
    # file would stop at the swap-file prompt, and two buffers on one file can overwrite each
    # other. They come before any question to lemonaid, so a slow one can't hold them up.
    holding, silent = _probe(servers, target) if servers else ([], set())

    # The lemons' replies you haven't read, the newest first, which an editor finds in its
    # buffer, where an unsaved reply is too. With no line asked for, it opens at the newest
    # comment `--lemon`'s inbox row showed, else at the newest of these. A lemon that has
    # ended still counts here: you haven't read its reply, though there is nothing to open
    # an editor beside.
    doc = _doc_in_view(target, holding)
    by_lemons = _unread_by_lemons(target, doc)
    reply = (
        a.comment
        if a.comment is not None
        else None
        if a.line is not None
        else _newest_in_row(target, a.lemon, doc) or (by_lemons[0].id if by_lemons else None)
    )
    show = functools.partial(_show_in_one_of, a, target, reply)
    unreachable: list[str] = []
    if show(holding, unreachable):
        return
    line = a.line or (_line_on_disk(target, reply) if reply else None)
    failed = _NoEditor("no lemon to open an editor beside")
    for lemon in _yield_lemons(a.lemon, _repliers(by_lemons)):
        if not lemon:
            others = _without_a_lemon(servers, target, silent)
            editors_asked = {registry.editor_of(record) for record in holding}
            not_asked = [r for r in others if registry.editor_of(r) not in editors_asked]
            if show(not_asked, unreachable):
                return
        try:
            _open_beside(lemon, target, line, a.focus, unreachable, reveal=reply)
            return
        except host.NoLemon as error:  # it ended since we asked, so on to the next
            failed = _NoEditor(f"couldn't open an editor beside {lemon}: {error}")
    raise failed


def _repliers(by_lemons: list[model.Comment]) -> list[str]:
    """The Lemon-IDs of the lemons that wrote *by_lemons*, in their order, each once. A lemon
    without one can't be found."""
    lemon_ids = [
        c.who.id for c in by_lemons if c.who is not None and c.who.source == identity.LEMONS
    ]
    return list(dict.fromkeys(lemon_ids))


def _yield_lemons(named: str, repliers: list[str]) -> ty.Iterator[str]:
    """The lemons to open beside, in the order to try them: the *named* one alone, else each
    of *repliers* still running, then the caller ("" when no lemon runs the command).
    lemonaid takes a Lemon-ID where it takes a channel."""
    if named:
        yield named
        return
    for lemon_id in repliers:
        if not host.has_ended(lemon_id):
            yield lemon_id
    yield host.own_channel()


def _show_in_one_of(
    a: argparse.Namespace,
    target: pathlib.Path,
    reply: str | None,
    servers: list[registry.Record],
    unreachable: list[str],
) -> bool:
    """Whether one of *servers*, asked in turn, showed *target*. Why each that didn't answer
    didn't is added to *unreachable*."""
    message = {
        "op": "show",
        "path": str(target),
        "line": a.line,
        "reply": reply,
        "focus": a.focus,
    }
    if reply is not None:  # however it was picked: as following a link to it does
        message["reveal"] = reply
    tried: set[tuple[str, int]] = set()
    for server in servers:
        # another server of an editor that didn't answer would show the file from disk,
        # without a reply unsaved in the editor's buffer
        if registry.editor_of(server) in tried:
            continue
        tried.add(registry.editor_of(server))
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
        return True
    return False


def _without_a_lemon(
    servers: list[registry.Record], target: pathlib.Path, silent: set[int]
) -> list[registry.Record]:
    """The editors to ask in turn when there is no lemon to open one beside, as when you run the
    command in a shell: those whose workspace holds *target*, then those in your own terminal
    workspace. One that didn't say quickly whether it has the file open is asked last."""
    covering = [record for record in servers if record.covers(target)]
    ordered = _unique([*covering, *_near(servers, location.here())])
    return sorted(ordered, key=lambda record: record.pid in silent)


def _probe(
    servers: list[registry.Record], path: pathlib.Path
) -> tuple[list[registry.Record], set[int]]:
    """The servers that have *path* open, the one in the caller's terminal workspace first,
    then the newest, and the pids of those that didn't answer in time. All are asked at once, so a stalled editor
    holds up the rest no longer than one probe."""
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(servers)) as pool:
        answers = list(pool.map(lambda record: _has_open(record, path), servers))
    holders = [
        registry.Holder(record, has_it == "itself")
        for record, has_it in zip(servers, answers, strict=True)
        if has_it in ("itself", "its editor")
    ]
    silent = {record.pid for record, has_it in zip(servers, answers, strict=True) if has_it is None}
    return registry.by_preference(registry.one_per_editor(holders), location.here()), silent


def _unique(records: list[registry.Record]) -> list[registry.Record]:
    """*records* without repeats, each where it first appears."""
    seen: set[int] = set()
    unique = []
    for record in records:
        if record.pid not in seen:
            seen.add(record.pid)
            unique.append(record)
    return unique


def _doc_in_view(target: pathlib.Path, holding: list[registry.Record]) -> model.Document | None:
    """*target* from the buffer of an editor that has it open, where an unsaved reply is too,
    else from the file."""
    kind = model.file_kind(str(target))
    in_a_buffer = next(
        (found for record in holding if (found := _buffer_text(record, target)) is not None),
        None,
    )
    text = in_a_buffer if in_a_buffer is not None else _text_on_disk(target)
    return None if kind is None or text is None else parse.parse(text, kind)


def _unread_by_lemons(target: pathlib.Path, doc: model.Document | None) -> list[model.Comment]:
    if doc is None:
        return []
    mine = identity.mine(config.load())
    try:
        return notifications.unread_by_lemons(target, doc, mine)
    except (OSError, sqlite3.Error) as error:  # it opens without a line to go to
        print(f"marj: couldn't ask kint for an unread reply: {error}", file=sys.stderr)
        return []


def _newest_in_row(target: pathlib.Path, lemon: str, doc: model.Document | None) -> str | None:
    if not lemon or doc is None:
        return None
    try:
        return lemonaid_inbox.newest_shown(target, lemon, doc)
    except OSError as error:  # it opens at the newest unread reply instead
        print(f"marj: couldn't read what the inbox row showed: {error}", file=sys.stderr)
        return None


def _line_on_disk(target: pathlib.Path, reply: str) -> int | None:
    """The line of the anchor whose thread holds *reply* in the file as saved: for a new
    editor, which has no buffer of it yet."""
    kind = model.file_kind(str(target))
    text = _text_on_disk(target)
    if kind is None or text is None:
        return None
    return listing.reply_line(text, kind, reply)


def _text_on_disk(target: pathlib.Path) -> str | None:
    try:
        with open(target, encoding="utf-8", newline="") as file:  # offsets need its line endings
            return file.read()
    except (OSError, UnicodeDecodeError):
        return None


def _near(servers: list[registry.Record], where: location.Location | None) -> list[registry.Record]:
    return [record for record in servers if where and location.near(record.location, where)]


def _open_beside(
    lemon: str,
    target: pathlib.Path,
    line: int | None,
    focus: bool,
    unreachable: list[str],
    *,
    reveal: str | None = None,
) -> None:
    """Start an editor on *target* beside *lemon*, at *line*. A new editor gets only the line,
    so once it has started, a process of its own reveals the comment to *reveal* there
    (`reveal_later`)."""
    if not lemon:
        raise _NoEditor(
            "; ".join(unreachable)
            if unreachable
            else f"no editor server has a workspace that holds {target}, none runs in your"
            " terminal workspace, and no running lemon wrote in it to open an editor beside"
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
    launched_at = time.time()  # before: the new editor's server can register while we wait
    try:
        host.open_beside(lemon, command, focus)
    except host.NoLemon:
        raise
    except host.Unavailable as error:
        raise _NoEditor(f"couldn't open an editor beside {lemon}: {error}") from error
    if reveal is not None and pathlib.Path(program).name in _EDITORS_WITH_A_CLIENT:
        reveal_later.start(target, reveal, focus, launched_at)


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


def _buffer_text(server: registry.Record, path: pathlib.Path) -> str | None:
    try:
        answer = registry.request(
            server, {"op": "buffer", "path": str(path)}, timeout=_PROBE_SECONDS
        )
    except registry.Unreachable:
        return None
    text = answer.get("text")
    return text if answer.get("open") and isinstance(text, str) else None


_HasOpen = ty.Literal["itself", "its editor", "no"]


def _has_open(server: registry.Record, path: pathlib.Path) -> _HasOpen | None:
    """Whether *server* has *path* open itself, or only its editor does, in any buffer, asked
    briefly; None when it didn't answer in time, so a stalled editor can't hold up one that
    answers. A server older than `holds` knows only the files it was given, so we ask it
    that."""
    try:
        answer = registry.request(
            server, {"op": "holds", "path": str(path)}, timeout=_PROBE_SECONDS
        )
        if "error" not in answer:
            holds = answer.get("holds")
            if holds is None:  # its editor didn't answer
                return None
            return "itself" if answer.get("open") is True else "its editor" if holds else "no"
        answer = registry.request(
            server, {"op": "buffer", "path": str(path)}, timeout=_PROBE_SECONDS
        )
    except registry.Unreachable:
        return None
    return "itself" if answer.get("open") else "no"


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
        help="open a file in an editor that already has it open, wherever it is; else in a new"
        " one ($EDITOR, else nvim) in a new window beside the lemon, in its terminal workspace"
        " (tmux session, WezTerm workspace). With no lemon, in an editor whose workspace holds"
        " the file or one in your terminal workspace",
    )
    opening.add_argument("path", type=pathlib.Path)
    opening.add_argument("--line", type=int, help="the line to show, from 1")
    opening.add_argument(
        "--comment",
        help="the id of a comment to show, as following a link to it does: at its thread, the"
        " panel open with the cursor on the comment it replies to, reading nothing, in an"
        " editor that has the file open or in a new one",
    )
    opening.add_argument(
        "--lemon",
        default="",
        help="the lemon (its channel) the file is about, as an inbox opener's {under} gives it."
        " A new editor opens beside it, at the newest comment its inbox row showed. Without it, or empty, the lemon is the one still"
        " running whose reply in the file you haven't read is newest, else the caller",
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
