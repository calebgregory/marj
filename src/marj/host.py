"""What marj asks lemonaid, through lemonaid's own commands: marj imports nothing from it.
`MARJ_LEMONAID` names the command (tests point it at a fake); else `lemonaid` on PATH."""

import json
import os
import pathlib
import subprocess
import typing as ty
from collections import abc

from . import location

_TIMEOUT_SECONDS: ty.Final = 30.0


class Unavailable(OSError):
    """lemonaid isn't installed, or a command failed."""


class TooOld(Unavailable):
    """lemonaid doesn't have the command marj asked for: it is older than marj needs."""


class NoLemon(Unavailable):
    """lemonaid says no lemon runs on a channel: its row is gone, or archived."""


def lemonaid_command() -> str:
    return os.environ.get("MARJ_LEMONAID") or "lemonaid"


def _lemonaid(*args: str, holding: int | None = None) -> str:
    """Run a lemonaid command. *holding* is a file descriptor the command inherits, such as
    a lock's, so the lock stays held until the command ends even if we don't."""
    command = [lemonaid_command(), *args]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
            pass_fds=() if holding is None else (holding,),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Unavailable(f"{' '.join(command[:3])}: {error}") from error
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip()
        raise Unavailable(f"{' '.join(command[:3])}: {said or f'exit {done.returncode}'}")
    return done.stdout


def own_channel() -> str:
    """The calling lemon's inbox channel, or "" when it has none (a person, or no brief)."""
    return _own_brief_field("channel")


def own_lemon_id() -> str:
    """The calling lemon's Lemon-ID, or "" when it has none (a person, or no brief) or
    lemonaid can't say."""
    return _own_brief_field("lemon_id")


def _own_brief_field(name: ty.Literal["channel", "lemon_id"]) -> str:
    try:
        found = json.loads(_lemonaid("brief", "id", "--self", "--json"))
    except (Unavailable, json.JSONDecodeError):
        return ""
    value = found.get(name) if isinstance(found, dict) else None
    return value if isinstance(value, str) else ""


def signature(doc: pathlib.Path) -> str:
    """The name the calling lemon's own doc waiter counts as its own for *doc*."""
    return _lemonaid("watch", "doc", "--signature", str(doc)).strip()


def lemon_location(lemon: str) -> location.Location | None:
    """Where lemonaid recorded that *lemon* (its Lemon-ID or channel) runs, or None when it
    can't say."""
    try:
        found = json.loads(_lemonaid("lemon", "where", lemon, "--json"))
    except (Unavailable, json.JSONDecodeError):
        return None
    if not isinstance(found, dict):
        return None

    def text(field: str) -> str:
        return str(found.get(field) or "")

    return location.Location(
        text("front_end"),
        text("instance"),
        text("workspace"),
        text("slot"),
        text("pane"),
        text("tty"),
    )


def has_ended(lemon: str) -> bool:
    """Whether lemonaid says *lemon*, a Lemon-ID or channel, no longer runs. False when it
    can't say, so that failure isn't mistaken for a lemon that ended."""
    try:
        _ask_about(lemon, "where")
    except NoLemon:
        return True
    except Unavailable:
        return False
    return False


def _ask_about(lemon: str, command: str, *args: str) -> None:
    """Run `lemonaid lemon <command> <lemon>`; `NoLemon` when no lemon runs on that channel."""
    try:
        _lemonaid("lemon", command, lemon, *args)
    except Unavailable as error:
        # whole, since an ambiguous name's message differs from a missing one's only at its end
        missing = f"Expected one attached lemon for {lemon!r}; found 0"
        archived = f"No active lemon for {lemon!r}"
        if any(line.endswith((missing, archived)) for line in str(error).splitlines()):
            raise NoLemon(str(error)) from error
        raise


def open_beside(lemon: str, command: abc.Sequence[str], focus: bool) -> None:
    """Run *command* in a new window or tab of the terminal workspace *lemon* runs in, and with
    *focus* bring it forward in the caller's terminal, where lemonaid can. `NoLemon` when
    *lemon* has ended."""
    _ask_about(lemon, "open-beside", *(["--focus"] if focus else []), "--", *command)


def bring_forward(where: location.Location) -> None:
    """Show the pane *where* names in the caller's terminal. lemonaid refuses one on another tmux
    server or WezTerm instance than the caller's."""
    _lemonaid("go", "--pane", where.pane, "--instance", where.instance)


def lemon_channels() -> dict[str, str]:
    """The inbox channel of each lemon running with a brief, by its Lemon-ID. `TooOld` for a
    lemonaid without `lemon ls` (before 0.174.0), `Unavailable` when lemonaid can't say."""
    try:
        listed = json.loads(_lemonaid("lemon", "ls", "--json"))
    except json.JSONDecodeError as error:
        raise Unavailable(f"lemonaid lemon ls: {error}") from error
    except Unavailable as error:
        if "invalid choice: 'ls'" in str(error):
            raise TooOld("lemonaid is older than 0.174.0, which lists lemons") from error
        raise
    if not isinstance(listed, list):
        raise Unavailable("lemonaid lemon ls: not a list")
    return {
        lemon["lemon_id"]: lemon["channel"]
        for lemon in listed
        if isinstance(lemon, dict)
        and isinstance(lemon.get("lemon_id"), str)
        and isinstance(lemon.get("channel"), str)
        and lemon["lemon_id"]
        and lemon["channel"]
    }


def show_row(channel: str, message: str, name: str, under: str, metadata: str) -> None:
    """Show inbox row *channel* drawn under the lemon *under* ("" for none), unread, hidden
    once it is read."""
    _lemonaid(
        "inbox", "add", channel, message, "-n", name,
        "--under", under, "--hide-when-read", "--metadata", metadata,
    )  # fmt: skip


def row(row_id: int) -> dict[str, ty.Any] | None:
    """The inbox row *row_id* as lemonaid has it now (`status`, `metadata`), or None once it
    is gone."""
    try:
        found = json.loads(_lemonaid("inbox", "get", str(row_id), "--json"))
    except json.JSONDecodeError as error:
        raise Unavailable(f"lemonaid inbox get: {error}") from error
    return found if isinstance(found, dict) and "status" in found else None


def unread_rows() -> list[str]:
    """The channel of each inbox row lemonaid shows unread."""
    try:
        listed = json.loads(_lemonaid("inbox", "list", "--json"))
    except json.JSONDecodeError as error:
        raise Unavailable(f"lemonaid inbox list: {error}") from error
    if not isinstance(listed, list):
        raise Unavailable("lemonaid inbox list: not a list")
    return [
        row["channel"]
        for row in listed
        if isinstance(row, dict) and isinstance(row.get("channel"), str)
    ]


def read_row(channel: str) -> None:
    """Mark inbox row *channel* read. A row lemonaid no longer has, one the person deleted,
    needs nothing more."""
    try:
        _lemonaid("inbox", "read", "--channel", channel)
    except Unavailable as error:
        if "No notification" not in str(error):
            raise
