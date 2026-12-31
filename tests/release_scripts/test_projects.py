"""Each project's version comes from its own tags: the settings in its pyproject.toml that
hatch-vcs builds it with, and its entry in scripts/projects.py."""

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

from .shared import SCRIPTS, load, projects

release = load("release.py", "release")

_ROOT = SCRIPTS.parent


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _commit(root: Path, message: str) -> None:
    identity = ("-c", "user.name=Sam", "-c", "user.email=sam@example.com")
    _git(root, *identity, "commit", "-q", "--allow-empty", "-m", message)


def _hatch_vcs_options(project) -> dict:
    pyproject = tomllib.loads((_ROOT / project.pyproject).read_text())
    return pyproject["tool"]["hatch"]["version"]["raw-options"]


def _described_version(root: Path, project) -> str:
    """The version of the tag hatch-vcs would build the project from."""
    options = _hatch_vcs_options(project)
    described = subprocess.run(
        options["git_describe_command"], cwd=root, check=True, capture_output=True, text=True
    ).stdout.strip()
    tag, _distance, _node = described.rsplit("-", 2)
    match = re.match(options["tag_regex"], tag)
    assert match, f"{tag} is not a {project.name} tag"
    return match["version"]


_TAGS = ("v0.5.0", "kint-v0.2.0", "peop-v0.3.0")


@pytest.mark.parametrize("nearest", _TAGS)
def test_a_build_takes_its_own_project_s_tag_whichever_is_nearer(tmp_path: Path, nearest: str):
    _git(tmp_path, "init", "-q")
    _commit(tmp_path, "first")
    for tag in {*_TAGS} - {nearest}:
        _git(tmp_path, "tag", tag)
    _commit(tmp_path, "second")
    _git(tmp_path, "tag", nearest)

    assert _described_version(tmp_path, projects.MARJ) == "0.5.0"
    assert _described_version(tmp_path, projects.KINT) == "0.2.0"
    assert _described_version(tmp_path, projects.PEOP) == "0.3.0"


def test_a_build_of_a_commit_with_every_project_s_tag_takes_its_own_project_s(tmp_path: Path):
    _git(tmp_path, "init", "-q")
    _commit(tmp_path, "first")
    for tag in _TAGS:
        _git(tmp_path, "tag", tag)

    assert _described_version(tmp_path, projects.MARJ) == "0.5.0"
    assert _described_version(tmp_path, projects.KINT) == "0.2.0"
    assert _described_version(tmp_path, projects.PEOP) == "0.3.0"


@pytest.mark.parametrize("project", projects.PROJECTS.values(), ids=lambda project: project.name)
def test_pyproject_takes_the_tags_the_release_script_makes(project):
    pyproject = tomllib.loads((_ROOT / project.pyproject).read_text())
    match = re.match(_hatch_vcs_options(project)["tag_regex"], project.tag("1.20.3"))

    assert pyproject["project"]["name"] == project.name
    assert "version" in pyproject["project"]["dynamic"]
    assert match
    assert match["version"] == "1.20.3"
    assert project.version_of(project.tag("1.20.3")) == "1.20.3"


@pytest.mark.parametrize(
    ("tag", "marj", "kint", "peop"),
    [
        ("v0.5.0", "0.5.0", None, None),
        ("kint-v0.5.0", None, "0.5.0", None),
        ("peop-v0.5.0", None, None, "0.5.0"),
        ("vkint-v0.5.0", None, None, None),
        ("vv0.5.0", None, None, None),
        ("0.5.0", None, None, None),
        ("v0.5.0-rc1", None, None, None),
    ],
)
def test_a_tag_names_a_version_of_one_project_at_most(
    tag: str, marj: str | None, kint: str | None, peop: str | None
):
    assert projects.MARJ.version_of(tag) == marj
    assert projects.KINT.version_of(tag) == kint
    assert projects.PEOP.version_of(tag) == peop


@pytest.mark.parametrize("name", projects.MARJ.depends_on)
def test_marj_names_the_oldest_kint_and_peop_it_works_with(name: str):
    dependencies = tomllib.loads((_ROOT / "pyproject.toml").read_text())["project"]["dependencies"]

    [requirement] = release._requirements_on(name, dependencies)

    assert re.fullmatch(rf"{name}>=\d+\.\d+\.\d+", requirement)
