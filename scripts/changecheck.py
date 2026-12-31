"""What a pull request may change in each project's changes/ and version.

A PR adds at most one change file for a project, and exactly one when it changes the project's
src/, so a PR that changes both src/ and kint/src/ adds one to changes/ and one to
kint/changes/, and likewise for peop/src/. It adds no version to a pyproject.toml, since the
version comes from the release tag. Change files already on main are never edited or removed:
a release is made of the files added since the previous tag.
"""

from collections import abc

import changefiles
from projects import Project


def _yield_change_paths(
    project: Project, changed: abc.Iterable[tuple[str, str]]
) -> abc.Iterator[tuple[str, str]]:
    for status, path in changed:
        if (
            path.startswith(project.changes_dir)
            and path != project.changes_dir + changefiles.README
        ):
            yield status, path.removeprefix(project.changes_dir)


def check(
    project: Project,
    base_version: str | None,
    head_version: str | None,
    changed: abc.Iterable[tuple[str, str]],
    read: abc.Callable[[str], str],
) -> abc.Iterator[str]:
    """Problems with what a PR does to one project, given the static version in the project's
    pyproject.toml before and after, the PR's `(status, path)` changes from `git diff
    --name-status --no-renames` and a reader of its files by path."""
    changed = list(changed)
    if head_version is not None and head_version != base_version:
        yield f"{project.pyproject} sets a version ({head_version}); it comes from the release tag"

    added: list[str] = []
    for status, name in _yield_change_paths(project, changed):
        if status == "A":
            added.append(name)
        else:
            yield f"{project.changes_dir}{name} ({status}): a PR only adds its own change file"

    changes_src = any(path.startswith(project.src_dir) for _, path in changed)
    if len(added) > 1 or (not added and changes_src):
        yield (
            f"a PR that changes {project.src_dir} adds exactly one change file to "
            f"{project.changes_dir}, and any other at most one; this one adds {len(added)}"
        )

    for name in added:
        try:
            changefiles.parse(name, read(project.changes_dir + name))
        except changefiles.MalformedChange as err:
            yield f"{project.changes_dir}{err}"
