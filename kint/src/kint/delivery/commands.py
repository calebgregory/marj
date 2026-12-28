"""Configured commands: a template split into words once, its `{name}` values filled in word by
word, and run with no shell, so a value can't become part of a command."""

import contextlib
import os
import re
import shlex
import signal
import subprocess
import typing as ty

VALUE_NAMES: ty.Final = frozenset(
    {"channel", "summary", "title", "metadata", "path", "document_key", "count"}
)
_VALUE: ty.Final = re.compile(r"\{([a-z_]+)\}")


class Commands(ty.NamedTuple):
    """`show` runs when a document's unread messages change, and `clear`, when there is one,
    once none is left. *name* tells apart what each delivery has shown."""

    name: str
    show: tuple[str, ...]
    clear: tuple[str, ...] | None


class Failed(Exception):
    """A command couldn't start, exited with an error, or ran past its time."""


def from_templates(name: str, show: str, clear: str | None = None) -> Commands:
    """*show* and *clear* as templates such as `notify {title} {summary}`; ValueError for one
    that names a value there isn't, doesn't split into words, or takes the program it runs
    from a value."""
    if not name:
        raise ValueError("a delivery needs a name")
    return Commands(name, _words(show), None if clear is None else _words(clear))


def _words(template: str) -> tuple[str, ...]:
    try:
        words = tuple(shlex.split(template))
    except ValueError as error:
        raise ValueError(f"{template!r}: {error}") from None
    if not words:
        raise ValueError("a command can't be empty")
    if _VALUE.search(words[0]) or "{" in words[0]:
        raise ValueError(f"{template!r}: the program to run can't be a value")
    unknown = {name for word in words for name in _VALUE.findall(word)} - VALUE_NAMES
    if unknown:
        known = ", ".join(sorted(VALUE_NAMES))
        raise ValueError(f"{template!r} names {', '.join(sorted(unknown))}; it can use {known}")
    return words


def fill(words: tuple[str, ...], values: ty.Mapping[str, str]) -> list[str]:
    return [_VALUE.sub(lambda found: values[found[1]], word) for word in words]


def run(argv: list[str], stdin: str, *, timeout: float, holding: int) -> None:
    """Run *argv* with *stdin*. *holding* is a file descriptor it inherits, such as a lock's, so
    the lock stays held until the command ends even if we don't. A command that runs past
    *timeout* is killed with everything it started."""
    try:
        process = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            pass_fds=(holding,),
            start_new_session=True,
        )
    except OSError as error:
        raise Failed(f"{argv[0]}: {error}") from error
    try:
        _, err = process.communicate(stdin.encode(), timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        raise Failed(f"{argv[0]} ran past {timeout:g} s and was stopped") from None
    if process.returncode != 0:
        said = err.decode(errors="replace").strip()
        raise Failed(f"{argv[0]}: {said or f'exit {process.returncode}'}")
