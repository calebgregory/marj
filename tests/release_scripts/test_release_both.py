"""scripts/plan-release.sh for the projects against a real repository, with only `gh` and `uv`
replaced: what one run of the release workflow tags, and what the next one does."""

import os
import shutil
import subprocess
import sys
import typing as ty
from pathlib import Path

import pytest
import yaml

from .shared import SCRIPTS

_FIX: ty.Final = "# Patch\n\n- **A fix.**\n"
_FEATURE: ty.Final = "# Minor\n\n- **A feature.**\n"

# `gh release view TAG` finds the tags listed in $PUBLISHED; every commit's tests passed.
_GH: ty.Final = """#!/usr/bin/env bash
case "$1 $2" in
  "release view") grep -qx "$3" "$PUBLISHED" && echo true ;;
  "run list") echo success ;;
  *) exit 1 ;;
esac
"""
_UV: ty.Final = f"""#!/usr/bin/env bash
[ "$1 $2" = "run --no-project" ] || exit 1
shift 2
exec "{sys.executable}" "$@"
"""


class _Repo(ty.NamedTuple):
    clone: Path
    published: Path
    bin: Path

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.clone, check=True, capture_output=True, text=True
        ).stdout

    def push(self, files: dict[str, str]) -> None:
        for path, text in files.items():
            (self.clone / path).parent.mkdir(parents=True, exist_ok=True)
            (self.clone / path).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "change")
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")

    def tags(self) -> set[str]:
        """The tags on the remote, brought here as each job's fresh checkout does."""
        self.git("fetch", "-q", "--tags", "origin")
        return set(self.git("tag", "--list").split())

    def publish(self, tag: str) -> None:
        with self.published.open("a") as published:
            published.write(f"{tag}\n")


@pytest.fixture
def repo(tmp_path: Path) -> _Repo:
    remote, clone, bin_dir = (tmp_path / name for name in ("remote.git", "clone", "bin"))
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(clone)], check=True)
    bin_dir.mkdir()
    for name, script in (("gh", _GH), ("uv", _UV)):
        (bin_dir / name).write_text(script)
        (bin_dir / name).chmod(0o755)
    published = tmp_path / "published"
    published.touch()
    shutil.copytree(SCRIPTS, clone / "scripts", ignore=shutil.ignore_patterns("__pycache__"))

    repo = _Repo(clone, published, bin_dir)
    repo.git("config", "user.email", "sam@example.com")
    repo.git("config", "user.name", "Sam")
    repo.git("remote", "add", "origin", str(remote))
    repo.push(
        {
            ".gitignore": "__pycache__/\n",
            "pyproject.toml": '[project]\ndependencies = ["kint>=0.1.0"]\n',
            "kint/pyproject.toml": "[project]\ndependencies = []\n",
            "changes/2026-10-01-marj-start.md": _FEATURE,
            "kint/changes/2026-10-01-kint-start.md": _FEATURE,
        }
    )
    for tag in ("v0.4.0", "kint-v0.1.0"):
        repo.git("tag", tag)
        repo.git("push", "-q", "origin", tag)
        repo.publish(tag)
    return repo


def _plan(repo: _Repo, project: str) -> tuple[int, dict[str, str]]:
    repo.tags()
    output = repo.published.with_name("output")
    output.write_text("")
    result = subprocess.run(
        ["scripts/plan-release.sh"],
        cwd=repo.clone,
        env={
            **os.environ,
            "PATH": f"{repo.bin}{os.pathsep}{os.environ['PATH']}",
            "PROJECT": project,
            "PUBLISHED": str(repo.published),
            "GITHUB_REPOSITORY": "example/repo",
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(repo.published.with_name("summary")),
        },
        capture_output=True,
        text=True,
        timeout=60,
    )
    lines = output.read_text().splitlines()
    return result.returncode, dict(line.split("=", 1) for line in lines)


def _release(version: str, tag: str, previous_tag: str) -> tuple[int, dict[str, str]]:
    outputs = {"release": "true", "version": version, "tag": tag, "previous-tag": previous_tag}
    return 0, outputs


_NOTHING: ty.Final = (0, {"release": "false"})
_DEFERRED: ty.Final = (1, {"release": "false"})


def test_only_kint_has_changes(repo: _Repo):
    repo.push({"kint/changes/2026-10-12-kint-fix.md": _FIX})

    assert _plan(repo, "kint") == _release("0.1.1", "kint-v0.1.1", "kint-v0.1.0")
    repo.publish("kint-v0.1.1")
    assert _plan(repo, "marj") == _NOTHING
    assert repo.tags() == {"v0.4.0", "kint-v0.1.0", "kint-v0.1.1"}


def test_only_marj_has_changes(repo: _Repo):
    repo.push({"changes/2026-10-12-marj-feature.md": _FEATURE})

    assert _plan(repo, "kint") == _NOTHING
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")
    assert repo.tags() == {"v0.4.0", "v0.5.0", "kint-v0.1.0"}


def test_both_have_changes(repo: _Repo):
    repo.push(
        {
            "pyproject.toml": '[project]\ndependencies = ["kint>=0.2.0"]\n',
            "changes/2026-10-12-marj-feature.md": _FEATURE,
            "kint/changes/2026-10-12-kint-feature.md": _FEATURE,
        }
    )

    assert _plan(repo, "marj") == _DEFERRED
    assert repo.tags() == {"v0.4.0", "kint-v0.1.0"}

    assert _plan(repo, "kint") == _release("0.2.0", "kint-v0.2.0", "kint-v0.1.0")
    repo.publish("kint-v0.2.0")
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")
    assert repo.tags() == {"v0.4.0", "v0.5.0", "kint-v0.1.0", "kint-v0.2.0"}
    assert repo.git("rev-parse", "v0.5.0") == repo.git("rev-parse", "kint-v0.2.0")


def test_marj_waits_for_the_first_release_of_a_peop_it_starts_to_need(repo: _Repo):
    repo.push(
        {
            "pyproject.toml": '[project]\ndependencies = ["kint>=0.1.0", "peop>=0.1.0"]\n',
            "changes/2026-10-12-marj-feature.md": _FEATURE,
            "peop/pyproject.toml": "[project]\ndependencies = []\n",
            "peop/changes/2026-10-12-peop-start.md": _FEATURE,
        }
    )

    assert _plan(repo, "kint") == _NOTHING
    assert _plan(repo, "marj") == _DEFERRED

    assert _plan(repo, "peop") == _release("0.1.0", "peop-v0.1.0", "peop-v0.0.0")
    repo.publish("peop-v0.1.0")
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")
    assert repo.tags() == {"v0.4.0", "v0.5.0", "kint-v0.1.0", "peop-v0.1.0"}


def test_a_rerun_finishes_kint_s_release_and_then_makes_marj_s(repo: _Repo):
    repo.push(
        {
            "changes/2026-10-12-marj-feature.md": _FEATURE,
            "kint/changes/2026-10-12-kint-feature.md": _FEATURE,
        }
    )
    _plan(repo, "kint")  # tags kint-v0.2.0, and then its upload fails

    assert _plan(repo, "kint") == _release("0.2.0", "kint-v0.2.0", "kint-v0.1.0")
    repo.publish("kint-v0.2.0")
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")


def test_a_rerun_finishes_marj_s_release_when_kint_s_is_done(repo: _Repo):
    repo.push({"changes/2026-10-12-marj-feature.md": _FEATURE})
    _plan(repo, "marj")  # tags v0.5.0, and then its upload fails

    assert _plan(repo, "kint") == _NOTHING
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")


def test_marj_waits_when_the_run_finished_an_older_kint_release(repo: _Repo):
    repo.push({"kint/changes/2026-10-12-kint-feature.md": _FEATURE})
    _plan(repo, "kint")  # tags kint-v0.2.0, and then its upload fails
    repo.push(
        {
            "changes/2026-10-13-marj-feature.md": _FEATURE,
            "kint/changes/2026-10-13-kint-fix.md": _FIX,
        }
    )

    assert _plan(repo, "kint") == _release("0.2.0", "kint-v0.2.0", "kint-v0.1.0")
    repo.publish("kint-v0.2.0")
    assert _plan(repo, "marj") == _DEFERRED

    assert _plan(repo, "kint") == _release("0.2.1", "kint-v0.2.1", "kint-v0.2.0")
    repo.publish("kint-v0.2.1")
    assert _plan(repo, "marj") == _release("0.5.0", "v0.5.0", "v0.4.0")


def test_a_build_takes_its_notes_from_a_tag_older_than_these_scripts(repo: _Repo):
    new_script = (repo.clone / "scripts/release.py").read_text()
    repo.push(
        {
            "scripts/release.py": "raise SystemExit(2)  # an old command line\n",
            "changes/2026-10-12-marj-feature.md": _FEATURE,
        }
    )
    repo.git("tag", "v0.5.0")
    repo.push({"scripts/release.py": new_script})
    workflow_commit = repo.git("rev-parse", "HEAD").strip()
    repo.git("checkout", "-q", "v0.5.0")
    workflow = yaml.safe_load((SCRIPTS.parent / ".github/workflows/release.yml").read_text())
    commands = [step["run"] for step in workflow["jobs"]["marj-build"]["steps"] if "run" in step]
    without_building = [command for command in commands if "uv build" not in command]
    runner_temp = repo.published.with_name("runner-temp")
    runner_temp.mkdir()

    subprocess.run(
        ["bash", "-e", "-o", "pipefail", "-c", "\n".join(without_building)],
        cwd=repo.clone,
        env={
            **os.environ,
            "PATH": f"{repo.bin}{os.pathsep}{os.environ['PATH']}",
            "GITHUB_SHA": workflow_commit,
            "RUNNER_TEMP": str(runner_temp),
            "PROJECT": "marj",
            "TAG": "v0.5.0",
            "PREVIOUS_TAG": "v0.4.0",
        },
        check=True,
        timeout=60,
    )

    assert (repo.clone / "release-notes.md").read_text() == "- **A feature.**\n"
