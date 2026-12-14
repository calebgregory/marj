#!/usr/bin/env python3
"""Print the next release's version or notes from the change files added since a tag.

    scripts/release.py version [--since v0.1.0] [--until HEAD]
    scripts/release.py notes [--since v0.1.0] [--until HEAD]
    scripts/release.py latest [--below 0.2.0]

`--since` defaults to the highest `v*` tag. The version is that tag's raised by the
highest bump among the files added to changes/ between the two revisions, and the notes
group those files' entries by heading, in date order within each section.
`latest` prints the highest `v*` tag's version, or the highest below a version.
Before the first release there is no tag: `latest` prints 0.0.0, and `--since v0.0.0`
counts every change file in the tree. Changes nothing. Exits 2 when no change files were added
and 1 when one is malformed. The release workflow (.github/workflows/release.yml) runs it.
"""

import argparse
import subprocess
import sys
import typing as ty
from pathlib import Path

import changefiles

# git's empty tree: the revision before the first release, when there is no tag to start from.
_EMPTY_TREE: ty.Final = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _revision(root: Path, tag: str) -> str:
    is_untagged_start = tag == "v" + changefiles.START and not _git(root, "tag", "--list", tag)
    return _EMPTY_TREE if is_untagged_start else tag


def _added_changes(root: Path, since: str, until: str) -> dict[str, str]:
    paths = _git(
        root,
        "diff",
        "-z",
        "--no-renames",
        "--diff-filter=A",
        "--name-only",
        _revision(root, since),
        until,
        "--",
        "changes/",
    ).split("\0")
    return {
        Path(path).name: _git(root, "show", f"{until}:{path}")
        for path in paths
        if path and Path(path).name != changefiles.README
    }


def _tag_versions(root: Path, below: str) -> list[str]:
    """The `v*` tags, or those below a version, with the start's version so there is one."""
    tags = [*_git(root, "tag", "--list", "v*").split(), changefiles.START]
    if not below:
        return tags

    return [
        t
        for t in tags
        if changefiles.is_version(t)
        and changefiles.parse_version(t) < changefiles.parse_version(below)
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("what", choices=["version", "notes", "latest"])
    parser.add_argument("--since", help="the previous release's tag (default: the highest v*)")
    parser.add_argument("--until", default="HEAD", help="the revision to release")
    parser.add_argument("--below", default="", help="for `latest`: the version to stay under")
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parent.parent, help="the repo"
    )
    args = parser.parse_args(argv)

    root: Path = args.root
    if args.what == "latest":
        print(changefiles.latest_version(_tag_versions(root, args.below)))
        return 0

    since = args.since or "v" + changefiles.latest_version(_tag_versions(root, ""))
    changes = _added_changes(root, since, args.until)
    try:
        if args.what == "version":
            print(changefiles.next_version(changes, since))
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
