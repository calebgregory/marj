"""Change files in a project's changes/: one per PR that changes the project, versioned only
when a release picks them up.

A change file is `YYYY-MM-DD-<two-to-six-word-title>.md`, dated the day the work started.
Its first line names the bump (`# Patch`, `# Minor`, `# Major`) and the rest is the
changelog entry. A release is made of the files added since the project's previous
tag. See changes/README.md.
"""

import enum
import re
import tomllib
import typing as ty
from collections import abc, defaultdict

README: ty.Final = "README.md"
# The version before the first release: a project with no tag releases everything in its
# changes/ as this version raised by the highest bump among them.
START: ty.Final = "0.0.0"
_NAME: ty.Final = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9]+(?:-[a-z0-9]+){1,5}\.md$")
_BUMP_HEADING: ty.Final = re.compile(r"^# (Patch|Minor|Major)\s*$")
_VERSION: ty.Final = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


class Bump(enum.IntEnum):
    PATCH = 1
    MINOR = 2
    MAJOR = 3


class MalformedChange(ValueError):
    pass


class NothingToRelease(Exception):
    pass


def is_change_file_name(name: str) -> bool:
    return bool(_NAME.match(name))


def parse(name: str, text: str) -> tuple[Bump, str]:
    """The bump and the entry (everything after the bump heading)."""
    if not is_change_file_name(name):
        raise MalformedChange(f"{name}: not named `YYYY-MM-DD-two-to-six-word-title.md`")

    if text.startswith("---\n"):
        _, boundary, text = text[4:].partition("\n---\n")
        if not boundary:
            raise MalformedChange(f"{name}: unclosed YAML frontmatter")
        text = text.lstrip("\n")

    first, _, rest = text.partition("\n")
    heading = _BUMP_HEADING.match(first)
    if not heading:
        raise MalformedChange(f"{name}: first line must be `# Patch`, `# Minor` or `# Major`")

    if not rest.strip():
        raise MalformedChange(f"{name}: has no entry after its bump heading")

    return Bump[heading.group(1).upper()], rest.strip() + "\n"


def _parse_all(changes: abc.Mapping[str, str]) -> list[tuple[Bump, str]]:
    """Every change file in name (so date) order; MalformedChange names each bad one."""
    parsed: list[tuple[Bump, str]] = []
    errors: list[str] = []
    for name in sorted(changes):
        try:
            parsed.append(parse(name, changes[name]))
        except MalformedChange as err:
            errors.append(str(err))

    if errors:
        raise MalformedChange("\n".join(errors))

    if not parsed:
        raise NothingToRelease("no change files since the last release")

    return parsed


def is_version(version: str) -> bool:
    return bool(_VERSION.match(version))


def parse_version(version: str) -> tuple[int, int, int]:
    match = _VERSION.match(version)
    if not match:
        raise ValueError(f"not a release version: {version!r}")

    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch)


def latest_version(versions: abc.Iterable[str]) -> str:
    """The highest of `versions` (tags like `v1.2.3` or bare versions); others are skipped."""
    parsed = [parse_version(v) for v in versions if is_version(v)]
    if not parsed:
        raise ValueError("no release versions to start from")

    return ".".join(map(str, max(parsed)))


def bumped(version: str, bump: Bump) -> str:
    major, minor, patch = parse_version(version)
    if bump is Bump.MAJOR:
        return f"{major + 1}.0.0"

    if bump is Bump.MINOR:
        return f"{major}.{minor + 1}.0"

    return f"{major}.{minor}.{patch + 1}"


def next_version(changes: abc.Mapping[str, str], previous: str) -> str:
    """`previous` raised by the highest bump among `changes` (name -> text), the files
    added since it. Raises MalformedChange or NothingToRelease."""
    return bumped(previous, max(bump for bump, _ in _parse_all(changes)))


def release_notes(changes: abc.Mapping[str, str]) -> str:
    """Group entries by heading, preserving date order within each section."""
    heading_onto_entries: dict[str, list[str]] = defaultdict(list)
    for _, entry in _parse_all(changes):
        heading = ""
        lines: list[str] = []
        for line in entry.splitlines():
            match = re.fullmatch(r"#### ([^#].*?)\s*", line)
            if match:
                if text := "\n".join(lines).strip():
                    heading_onto_entries[heading].append(text)
                heading, lines = match.group(1), []
            else:
                lines.append(line)
        if text := "\n".join(lines).strip():
            heading_onto_entries[heading].append(text)

    order = ["", "Added", "Changed", "Deprecated", "Removed", "Fixed", "Security"]
    order.extend(heading for heading in heading_onto_entries if heading not in order)
    return (
        "\n\n".join(
            (f"#### {heading}\n\n" if heading else "") + "\n\n".join(heading_onto_entries[heading])
            for heading in order
            if heading in heading_onto_entries
        )
        + "\n"
    )


def pyproject_version(pyproject: str) -> str | None:
    """`[project]`'s static version, or None when the version is dynamic."""
    return tomllib.loads(pyproject).get("project", {}).get("version")


def pyproject_dependencies(pyproject: str) -> list[str]:
    return tomllib.loads(pyproject).get("project", {}).get("dependencies", [])
