#!/usr/bin/env python3
"""Check a PR's change file against its base: CI's `changes` workflow runs this.

    scripts/check-change-file.py <base-ref>

Prints each problem and exits 1 if there are any. A PR that doesn't change src/ needs no
change file.
"""

import subprocess
import sys
import typing as ty
from pathlib import Path

import changecheck
import changefiles

_ROOT: ty.Final = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=_ROOT, check=True, capture_output=True, text=True
    ).stdout


def main() -> int:
    base = sys.argv[1]
    changed = [
        (line.split("\t")[0], line.split("\t")[-1])
        for line in _git("diff", "--no-renames", "--name-status", f"{base}...HEAD").splitlines()
    ]
    problems = list(
        changecheck.check(
            changefiles.pyproject_version(_git("show", f"{base}:pyproject.toml")),
            changefiles.pyproject_version((_ROOT / "pyproject.toml").read_text()),
            changed,
            lambda path: (_ROOT / path).read_text(),
        )
    )
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print("See changes/README.md. A PR that changes src/ adds a change file.", file=sys.stderr)
        return 1

    print("change file looks right")
    return 0


if __name__ == "__main__":
    sys.exit(main())
