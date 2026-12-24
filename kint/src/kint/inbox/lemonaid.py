"""The lemonaid commands an inbox row needs, run as commands: kint imports nothing from
lemonaid."""

import json
import pathlib
import re
import subprocess
import typing as ty
from collections import abc

_TIMEOUT_SECONDS: ty.Final = 30.0


class Unavailable(OSError):
    """lemonaid isn't installed, or a command failed."""


def _run(command: str, *args: str, holding: int | None = None) -> str:
    """Run a lemonaid command. *holding* is a file descriptor the command inherits, such as a
    lock's, so the lock stays held until the command ends even if we don't."""
    argv = [command, *args]
    try:
        done = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
            pass_fds=() if holding is None else (holding,),
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise Unavailable(f"{' '.join(argv[:3])}: {error}") from error
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip()
        raise Unavailable(f"{' '.join(argv[:3])}: {said or f'exit {done.returncode}'}")
    return done.stdout


def show_row(
    command: str,
    channel: str,
    *,
    message: str,
    name: str,
    under: str,
    path: pathlib.Path,
    keys: abc.Sequence[str],
    holding: int | None = None,
) -> int | None:
    """Add or update the inbox row on *channel*, drawn under the lemon *under*, unread; its id,
    which stays the same for the channel. *keys* are the messages it shows, kept in its
    metadata, so a dismissal can be read back as those messages read."""
    metadata = {
        "opener": "editor",
        "path": str(path),
        "open_uri": path.as_uri(),
        "keys": list(keys),
    }
    said = _run(
        command, "inbox", "add", channel, message, "-n", name,
        "--under", under, "--hide-when-read", "--metadata", json.dumps(metadata),
        holding=holding,
    )  # fmt: skip
    found = re.search(r"Added notification (\d+)", said)
    return int(found[1]) if found else None


def row(command: str, row_id: int) -> dict[str, ty.Any] | None:
    """The inbox row *row_id* as lemonaid has it now (`status`, `metadata`), or None once it is
    gone."""
    found = json.loads(_run(command, "inbox", "get", str(row_id), "--json"))
    return found if isinstance(found, dict) and "status" in found else None


def read_row(command: str, channel: str, holding: int | None = None) -> None:
    """Mark the row on *channel* read; a row that was never shown is fine."""
    try:
        _run(command, "inbox", "read", "--channel", channel, holding=holding)
    except Unavailable as error:
        if "No notification" not in str(error):
            raise
