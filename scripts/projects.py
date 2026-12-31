"""The projects this repository releases: marj at its root, kint in kint/ and peop in
peop/.

Each has its own versions, tags and change files, and no project's tags or paths can be taken
for another's.
"""

import re
import typing as ty


class Project(ty.NamedTuple):
    name: str
    folder: str  # from the repo's root, with a trailing slash, or "" for the root itself
    tag_prefix: str  # a release's tag is this and its version
    depends_on: tuple[str, ...] = ()  # the projects here that are released before it

    @property
    def changes_dir(self) -> str:
        return self.folder + "changes/"

    @property
    def src_dir(self) -> str:
        return self.folder + "src/"

    @property
    def pyproject(self) -> str:
        return self.folder + "pyproject.toml"

    def tag(self, version: str) -> str:
        return self.tag_prefix + version

    def version_of(self, tag: str) -> str | None:
        """The version a tag names, or None when the tag isn't a release of this project."""
        match = re.fullmatch(re.escape(self.tag_prefix) + r"(\d+\.\d+\.\d+)", tag)
        return match.group(1) if match else None


KINT: ty.Final = Project("kint", folder="kint/", tag_prefix="kint-v")
PEOP: ty.Final = Project("peop", folder="peop/", tag_prefix="peop-v")
MARJ: ty.Final = Project("marj", folder="", tag_prefix="v", depends_on=("kint", "peop"))
PROJECTS: ty.Final = {project.name: project for project in (KINT, PEOP, MARJ)}
