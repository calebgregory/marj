"""Where running `marj lsp` servers say they are, and how a lemon's command reaches one.

Each server listens on a unix socket in marj's state directory and writes a record
beside it. A request is one JSON object on one line, and so is its answer. This module
uses only the standard library, so `marj comments` and `marj editor` start without pygls.
"""

import dataclasses
import hashlib
import json
import os
import socket
import typing as ty
from pathlib import Path

from .. import location

_TIMEOUT_SECONDS: ty.Final = 10.0
# macOS limits a unix socket's path to 104 bytes, Linux to 108.
_MAX_SOCKET_PATH: ty.Final = 103


class Unreachable(Exception):
    """The server didn't answer: it exited, or it is stuck."""


@dataclasses.dataclass(frozen=True)
class Record:
    pid: int
    socket: str
    roots: tuple[str, ...]
    location: location.Location  # the editor's terminal, where the server started
    started: float
    # The editor's process, as the editor gave it (LSP's `processId`). An editor may run
    # several servers, one per workspace root, and each of them holds what the editor holds.
    editor: int | None = None

    def covers(self, path: Path) -> bool:
        return any(path.is_relative_to(root) for root in self.roots)


_RECORD_FIELDS: ty.Final = frozenset(field.name for field in dataclasses.fields(Record))


def text_digest(text: str) -> str:
    """What a request names a buffer's text by, to say which text it was computed from."""
    return hashlib.sha1(text.encode("utf-8", "surrogatepass")).hexdigest()


def directory() -> Path:
    state = os.environ.get("MARJ_STATE_DIR") or "~/.local/state/marj"
    return Path(state).expanduser() / "lsp"


def socket_path(pid: int) -> Path | None:
    """Where server `pid` listens, or None when the state directory's path is too long
    for a socket."""
    path = directory() / f"{pid}.sock"
    return path if len(os.fsencode(path)) <= _MAX_SOCKET_PATH else None


def write(record: Record) -> None:
    directory().mkdir(parents=True, exist_ok=True)
    path = directory() / f"{record.pid}.json"
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(dataclasses.asdict(record)))
    temporary.replace(path)


def remove(pid: int) -> None:
    for suffix in (".json", ".sock"):
        (directory() / f"{pid}{suffix}").unlink(missing_ok=True)


def live() -> list[Record]:
    """Every server whose process still runs, newest first. A record whose process is gone
    is removed. A field a record has that `Record` doesn't, as one another version of marj
    wrote may, is ignored, so that server is still found."""
    records = []
    for path in directory().glob("*.json"):
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                continue
            record = Record(
                **{
                    **{name: value for name, value in data.items() if name in _RECORD_FIELDS},
                    "roots": tuple(data["roots"]),
                    "location": location.Location(**data["location"]),
                }
            )
        except (OSError, ValueError, TypeError, KeyError):
            continue
        if _running(record.pid):
            records.append(record)
        else:
            remove(record.pid)
    return sorted(records, key=lambda r: r.started, reverse=True)


def by_preference(records: ty.Iterable[Record], caller: location.Location) -> list[Record]:
    """Servers in the caller's workspace (`location.near`) first, then the rest; newest
    first within each."""
    newest_first = sorted(records, key=lambda r: r.started, reverse=True)
    return sorted(newest_first, key=lambda r: not location.near(r.location, caller))


class Holder(ty.NamedTuple):
    """A server that says it holds a file, and whether it has the file open itself rather
    than only in its editor."""

    server: Record
    has_it_open: bool


def editor_of(record: Record) -> tuple[str, int]:
    """Which editor *record*'s server runs in: by its editor's process, or, when the editor
    gave none, the server itself, as an editor of its own."""
    return ("editor", record.editor) if record.editor is not None else ("server", record.pid)


def one_per_editor(holders: ty.Iterable[Holder]) -> list[Record]:
    """A server for each editor among *holders*, in the order the editors first appear: of
    an editor's servers, the first that has the file open itself, else its first."""
    by_editor: dict[tuple[str, int], Holder] = {}
    for holder in holders:
        chosen = by_editor.get(editor_of(holder.server))
        if chosen is None or (holder.has_it_open and not chosen.has_it_open):
            by_editor[editor_of(holder.server)] = holder
    return [holder.server for holder in by_editor.values()]


def request(
    record: Record, message: dict[str, ty.Any], timeout: float = _TIMEOUT_SECONDS
) -> dict[str, ty.Any]:
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(record.socket)
            connection.sendall(json.dumps(message).encode() + b"\n")
            answer = connection.makefile("rb").readline()
    except OSError as error:
        raise Unreachable(f"the editor server (pid {record.pid}) didn't answer: {error}") from None
    try:
        return json.loads(answer)
    except ValueError:
        raise Unreachable(f"the editor server (pid {record.pid}) closed the connection") from None


def _running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True
