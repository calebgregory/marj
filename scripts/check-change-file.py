#!/usr/bin/env python3
"""Check a PR's change files against its base: CI's `changes` workflow runs this.

    scripts/check-change-file.py <base-ref>

Prints each problem and exits 1 if there are any. A PR needs a change file for each
project whose src/ it changes: src/ is marj's, kint/src/ is kint's and peop/src/ is
peop's.
"""

import subprocess
import sys
import typing as ty
from pathlib import Path

import changecheck
import changefiles
from projects import PROJECTS, Project

_ROOT: ty.Final = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=_ROOT, check=True, capture_output=True, text=True
    ).stdout


def _static_version(base: str, project: Project) -> str | None:
    """The version in the project's pyproject.toml at `base`, or None when it has none there."""
    if not _git("ls-tree", "--name-only", base, "--", project.pyproject):
        return None

    return changefiles.pyproject_version(_git("show", f"{base}:{project.pyproject}"))


def main() -> int:
    base = sys.argv[1]
    changed = [
        (line.split("\t")[0], line.split("\t")[-1])
        for line in _git("diff", "--no-renames", "--name-status", f"{base}...HEAD").splitlines()
    ]
    problems = [
        problem
        for project in PROJECTS.values()
        for problem in changecheck.check(
            project,
            _static_version(base, project),
            changefiles.pyproject_version((_ROOT / project.pyproject).read_text()),
            changed,
            lambda path: (_ROOT / path).read_text(),
        )
    ]
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print("See changes/README.md.", file=sys.stderr)
        return 1

    print("change files look right")
    return 0


if __name__ == "__main__":
    sys.exit(main())
