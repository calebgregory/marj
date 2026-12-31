"""The current person's own lemons: the ones that have signed something on this machine, kept
in a file the caller chooses. They are never the person, so they aren't a source's answer to
who that is."""

import json
import os
import pathlib

from .key import LEMONS, IdentityKey


def remember(path: pathlib.Path, lemon: IdentityKey) -> None:
    """Keep *lemon* among the person's own lemons. A line, a JSON record, is appended in one
    write, so lemons signing at the same time keep each other's. It starts with a line break
    too, so it never joins a line a failed write left unfinished, and a record cut short
    doesn't parse, so it never names another lemon. OSError when it isn't all written, so the
    next time the lemon signs tries again."""
    if lemon in remembered(path):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    line = f"\n{json.dumps({'lemon_id': lemon.id})}\n".encode()
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
    try:
        written = os.write(fd, line)
    finally:
        os.close(fd)
    if written < len(line):
        raise OSError(f"wrote {written} of {len(line)} bytes to {path}")


def remembered(path: pathlib.Path) -> frozenset[IdentityKey]:
    """Every lemon kept, from the first time it signed on, so one that has since ended is
    still the person's. A line that isn't a whole record names no lemon, and costs the
    others nothing."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return frozenset()
    lemon_ids = (_lemon_id(line) for line in text.splitlines())
    return frozenset(IdentityKey(LEMONS, each) for each in lemon_ids if each)


def _lemon_id(line: str) -> str | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    lemon_id = record.get("lemon_id") if isinstance(record, dict) else None
    return lemon_id if isinstance(lemon_id, str) and lemon_id else None
