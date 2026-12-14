"""What a pull request may change in changes/ and the version.

A PR adds at most one change file, and exactly one when it changes src/. It adds no version
to pyproject.toml, since the version comes from the release tag. Change files already on
main are never edited or removed: a release is made of the files added since the previous
tag.
"""

import typing as ty
from collections import abc

import changefiles

CHANGES_DIR: ty.Final = "changes/"


def changes_src(paths: abc.Iterable[str]) -> bool:
    """True when any path is under the top-level `src/`; only such a PR needs a change file."""
    return any(path.startswith("src/") for path in paths)


def _yield_change_paths(
    changed: abc.Iterable[tuple[str, str]],
) -> abc.Iterator[tuple[str, str]]:
    for status, path in changed:
        if path.startswith(CHANGES_DIR) and path != CHANGES_DIR + changefiles.README:
            yield status, path.removeprefix(CHANGES_DIR)


def check(
    base_version: str | None,
    head_version: str | None,
    changed: abc.Iterable[tuple[str, str]],
    read: abc.Callable[[str], str],
) -> abc.Iterator[str]:
    """Problems with a PR, given its `(status, path)` changes from `git diff --name-status
    --no-renames` and a reader of its files by path."""
    changed = list(changed)
    if base_version != head_version:
        yield f"pyproject.toml's version changed ({base_version} -> {head_version}); it comes from the release tag"

    added: list[str] = []
    for status, name in _yield_change_paths(changed):
        if status == "A":
            added.append(name)
        else:
            yield f"changes/{name} ({status}): a PR only adds its own change file"

    if len(added) > 1 or (not added and changes_src(path for _, path in changed)):
        yield f"a PR adds exactly one change file; this one adds {len(added)}"

    for name in added:
        try:
            changefiles.parse(name, read(CHANGES_DIR + name))
        except changefiles.MalformedChange as err:
            yield str(err)
