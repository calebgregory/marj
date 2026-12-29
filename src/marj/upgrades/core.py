"""Running the upgrades: marj's state directory records the version of the last upgrade that
finished, in `last-upgraded-to`, written after it. `run_pending` runs the steps newer than
that, in version order, under one lock, so a failure stops at its step and the next run resumes
there. A step must leave the same state when run again, since a failure can come at any point
in it, and keeps what a retry needs in the work directory it is given (`upgrades/<version>/` in
marj's state), which is deleted once the step is recorded. State with nothing to upgrade, such
as a fresh install's, records the version without running it.
"""

import contextvars
import fcntl
import logging
import os
import pathlib
import shutil
import tempfile
import typing as ty
from collections import abc

_LOG: ty.Final = logging.getLogger(__name__)
_MARK: ty.Final = "last-upgraded-to"
# Set while a step runs: a step that opens what the upgrades guard passes the gate.
_UPGRADING: ty.Final = contextvars.ContextVar("upgrading", default=False)

Version = tuple[int, ...]


class Step(ty.NamedTuple):
    version: str  # the version it upgrades to, such as "0.6.0"
    needed: abc.Callable[[], bool]  # whether the state holds anything to upgrade
    run: abc.Callable[[pathlib.Path], None]  # given its work directory


class NotYetUpgraded(OSError):
    """A step failed, so what it guards stays closed until it succeeds. Callers take it as what
    they asked for being unavailable."""


def run_pending(state_dir: pathlib.Path, steps: abc.Iterable[Step]) -> None:
    """Run the *steps* newer than the version *state_dir* last upgraded to, oldest first,
    recording each as it finishes. One process upgrades at a time, and the next finds them
    recorded. A step that fails raises `NotYetUpgraded`, and is run again next time."""
    if _UPGRADING.get():
        return
    steps = list(steps)
    if not pending(last_upgraded_to(state_dir), steps):
        return
    state_dir.mkdir(parents=True, exist_ok=True)
    with (state_dir / "upgrade.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for step in pending(last_upgraded_to(state_dir), steps):
            work_dir = state_dir / "upgrades" / step.version
            _run(step, work_dir, state_dir / _MARK)
            shutil.rmtree(work_dir, ignore_errors=True)


def pending(last: Version | None, steps: abc.Iterable[Step]) -> list[Step]:
    """The *steps* newer than *last*, oldest first; all of them when nothing is recorded."""
    newer = [step for step in steps if last is None or _version(step.version) > last]
    return sorted(newer, key=lambda step: _version(step.version))


def last_upgraded_to(state_dir: pathlib.Path) -> Version | None:
    """The version recorded, or None when none is, or what is recorded isn't one: every step
    then runs again, which each must allow."""
    try:
        text = (state_dir / _MARK).read_bytes().decode("utf-8").strip()
        return _version(text)
    except FileNotFoundError:
        return None
    except ValueError as error:  # not UTF-8, or not a version
        _LOG.warning("%s isn't a version (%s); upgrading again", state_dir / _MARK, error)
        return None


def _run(step: Step, work_dir: pathlib.Path, mark: pathlib.Path) -> None:
    """Run *step* past the gate, then record it in *mark*."""
    upgrading = _UPGRADING.set(True)
    try:
        if step.needed():
            work_dir.mkdir(parents=True, exist_ok=True)
            step.run(work_dir)
        _write_whole(mark, step.version)
    except Exception as error:
        _LOG.warning(
            "couldn't upgrade marj's state to %s; trying again later: %s", step.version, error
        )
        raise NotYetUpgraded(
            f"marj's state isn't upgraded to {step.version} yet: {error}"
        ) from error
    finally:
        _UPGRADING.reset(upgrading)


def _version(text: str) -> Version:
    return tuple(int(part) for part in text.split("."))


def _write_whole(path: pathlib.Path, text: str) -> None:
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temp, path)
    except BaseException:
        pathlib.Path(temp).unlink(missing_ok=True)
        raise
