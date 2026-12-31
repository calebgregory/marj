#!/usr/bin/env python3
"""Print a project's next version or release notes from the change files added since its last tag.

    scripts/release.py <marj|kint|peop> version [--since v0.1.0] [--until HEAD]
    scripts/release.py <marj|kint|peop> notes [--since v0.1.0] [--until HEAD]
    scripts/release.py <marj|kint|peop> latest [--below 0.2.0]
    scripts/release.py <marj|kint|peop> tag-prefix
    scripts/release.py <marj|kint|peop> check-dependencies [--until HEAD]

marj's tags are `v*` and its change files are in changes/; kint's are `kint-v*` and
kint/changes/, and peop's `peop-v*` and peop/changes/ (scripts/projects.py). `--since` defaults
to the project's highest tag. The version is that tag's raised by the highest bump among the
files added to the project's change folder between the two revisions, and the notes group those
files' entries by heading, in date order within each section.
`latest` prints the highest tag's version, or the highest below a version.
Before a project's first release it has no tag: `latest` prints 0.0.0, and `--since` that
version's tag counts every change file in the tree.
`check-dependencies` prints why the project can't be released yet: another project here that
it depends on has unreleased changes, or its minimum version of that project isn't released.
Changes nothing. Exits 2 when no change files were added, and 1 when one is malformed or
`check-dependencies` finds a problem. The release workflow (.github/workflows/release.yml)
runs it, through scripts/plan-release.sh.
"""

import argparse
import re
import subprocess
import sys
import typing as ty
from collections import abc
from pathlib import Path

import changefiles
from projects import PROJECTS, Project

# git's empty tree: the revision before the first release, when there is no tag to start from.
_EMPTY_TREE: ty.Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _revision(root: Path, project: Project, tag: str) -> str:
    is_untagged_start = tag == project.tag(changefiles.START) and not _git(
        root, "tag", "--list", tag
    )
    return _EMPTY_TREE if is_untagged_start else tag


def _added_changes(root: Path, project: Project, since: str, until: str) -> dict[str, str]:
    paths = _git(
        root,
        "diff",
        "-z",
        "--no-renames",
        "--diff-filter=A",
        "--name-only",
        _revision(root, project, since),
        until,
        "--",
        project.changes_dir,
    ).split("\0")
    return {
        Path(path).name: _git(root, "show", f"{until}:{path}")
        for path in paths
        if path and Path(path).name != changefiles.README
    }


def _latest_version(root: Path, project: Project, below: str = "") -> str:
    """The version of the project's highest tag, or its highest below a version."""
    tags = _git(root, "tag", "--list", project.tag_prefix + "*").split()
    versions = [changefiles.START, *filter(None, map(project.version_of, tags))]
    return changefiles.latest_version(
        version
        for version in versions
        if not below or changefiles.parse_version(version) < changefiles.parse_version(below)
    )


def _requirements_on(name: str, requirements: abc.Iterable[str]) -> list[str]:
    """The requirements on the package `name`, whose case doesn't matter, stripped of spaces."""
    stripped = (requirement.strip() for requirement in requirements)
    return [r for r in stripped if re.split(r"[^\w.-]", r, maxsplit=1)[0].lower() == name]


def _yield_dependency_problems(root: Path, project: Project, until: str) -> abc.Iterator[str]:
    requirements = changefiles.pyproject_dependencies(
        _git(root, "show", f"{until}:{project.pyproject}")
    )
    for name in project.depends_on:
        dependency = PROJECTS[name]
        latest = _latest_version(root, dependency)
        if _added_changes(root, dependency, dependency.tag(latest), until):
            yield f"{name} has changes to release first"

        for requirement in _requirements_on(name, requirements):
            minimum = re.fullmatch(rf"{name}\s*>=\s*(\d+\.\d+\.\d+)", requirement, re.IGNORECASE)
            if not minimum:
                yield f"{project.pyproject} must name the oldest {name} {project.name} works with, as `{name}>=X.Y.Z`, not `{requirement}`"
            elif changefiles.parse_version(minimum[1]) > changefiles.parse_version(latest):
                yield f"{project.pyproject} asks for `{requirement}`, but the latest {name} is {latest}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("project", choices=PROJECTS)
    parser.add_argument(
        "what", choices=["version", "notes", "latest", "tag-prefix", "check-dependencies"]
    )
    parser.add_argument("--since", help="the previous release's tag (default: the highest)")
    parser.add_argument("--until", default="HEAD", help="the revision to release")
    parser.add_argument("--below", default="", help="for `latest`: the version to stay under")
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent, help="the repo"
    )
    args = parser.parse_args(argv)

    root: Path = args.root
    project = PROJECTS[args.project]
    if args.what == "latest":
        print(_latest_version(root, project, args.below))
        return 0

    if args.what == "tag-prefix":
        print(project.tag_prefix)
        return 0

    if args.what == "check-dependencies":
        problems = list(_yield_dependency_problems(root, project, args.until))
        for problem in problems:
            print(problem)
        return 1 if problems else 0

    since = args.since or project.tag(_latest_version(root, project))
    changes = _added_changes(root, project, since, args.until)
    try:
        if args.what == "version":
            print(changefiles.next_version(changes, project.version_of(since) or since))
        else:
            sys.stdout.write(changefiles.release_notes(changes))
    except changefiles.NothingToRelease as err:
        print(f"{err} ({since})", file=sys.stderr)
        return 2

    except changefiles.MalformedChange as err:
        print(err, file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
