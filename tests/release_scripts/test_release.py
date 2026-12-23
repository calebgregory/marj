"""scripts/release.py prints the next version and notes from files added since a tag."""

import subprocess
from pathlib import Path

import pytest

from .shared import load

release = load("release.py", "release")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _commit(root: Path, files: dict[str, str], message: str) -> None:
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "sam@example.com")
    _git(tmp_path, "config", "user.name", "Sam")
    _commit(
        tmp_path,
        {"changes/README.md": "about\n", "changes/2026-10-01-old-break.md": "# Major\n\n- Old.\n"},
        "start",
    )
    _git(tmp_path, "tag", "v0.115.3")
    _git(tmp_path, "tag", "v0.9.0")
    return tmp_path


def _run(
    repo: Path, capsys: pytest.CaptureFixture[str], *args: str, project: str = "marj"
) -> tuple[int, str]:
    code = release.main([project, *args, "--root", str(repo)])
    return code, capsys.readouterr().out


def test_counts_only_files_added_since_the_highest_tag(repo: Path, capsys):
    _commit(repo, {"changes/2026-10-12-small-fix.md": "# Patch\n\n- **A fix.**\n"}, "fix")
    _commit(repo, {"changes/2026-10-14-new-feature.md": "# Minor\n\n- **A feature.**\n"}, "feat")

    assert _run(repo, capsys, "version") == (0, "0.116.0\n")
    assert _run(repo, capsys, "notes") == (0, "- **A fix.**\n\n- **A feature.**\n")


def test_since_and_until_pick_another_range(repo: Path, capsys):
    _commit(repo, {"changes/2026-10-12-small-fix.md": "# Patch\n\n- **A fix.**\n"}, "fix")
    _git(repo, "tag", "v0.115.4")
    _commit(repo, {"changes/2026-10-14-new-feature.md": "# Minor\n\n- **A feature.**\n"}, "feat")

    assert _run(repo, capsys, "notes", "--since", "v0.115.3", "--until", "v0.115.4") == (
        0,
        "- **A fix.**\n",
    )
    assert _run(repo, capsys, "version") == (0, "0.116.0\n")


def test_notes_merge_sections_from_every_commit_in_the_range(repo: Path, capsys):
    _commit(
        repo,
        {"changes/2026-10-12-first-fix.md": "# Patch\n\n#### Fixed\n\n- First fix.\n"},
        "first",
    )
    _commit(
        repo,
        {"changes/2026-10-14-last-fix.md": "# Patch\n\n#### Fixed\n\n- Last fix.\n"},
        "last",
    )
    assert _run(repo, capsys, "notes", "--since", "v0.115.3", "--until", "HEAD") == (
        0,
        "#### Fixed\n\n- First fix.\n\n- Last fix.\n",
    )


def test_nothing_added_exits_2(repo: Path, capsys):
    _commit(repo, {"changes/README.md": "edited\n"}, "docs")
    assert _run(repo, capsys, "version") == (2, "")


def test_malformed_file_exits_1(repo: Path, capsys):
    _commit(repo, {"changes/2026-10-14-bad-file.md": "- no heading\n"}, "bad")
    assert _run(repo, capsys, "version") == (1, "")


def test_odd_file_names_are_reported_not_crashed_on(repo: Path, capsys):
    _commit(repo, {"changes/2026-10-14-caf\u00e9 thing.md": "# Patch\n\n- x\n"}, "odd")
    assert release.main(["marj", "version", "--root", str(repo)]) == 1
    assert "not named" in capsys.readouterr().err


def test_latest_prints_the_highest_tag_or_the_highest_below_a_version(repo: Path, capsys):
    _git(repo, "tag", "v0.116.0")
    assert _run(repo, capsys, "latest") == (0, "0.116.0\n")
    assert _run(repo, capsys, "latest", "--below", "0.116.0") == (0, "0.115.3\n")


@pytest.fixture
def untagged_repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "sam@example.com")
    _git(tmp_path, "config", "user.name", "Sam")
    _commit(
        tmp_path,
        {
            "changes/README.md": "about\n",
            "changes/2026-10-12-small-fix.md": "# Patch\n\n- **A fix.**\n",
            "changes/2026-10-14-new-feature.md": "# Minor\n\n- **A feature.**\n",
        },
        "start",
    )
    return tmp_path


def test_before_the_first_tag_every_change_file_counts_from_0_0_0(untagged_repo: Path, capsys):
    assert _run(untagged_repo, capsys, "latest") == (0, "0.0.0\n")
    assert _run(untagged_repo, capsys, "version") == (0, "0.1.0\n")
    assert _run(untagged_repo, capsys, "notes") == (0, "- **A fix.**\n\n- **A feature.**\n")


def test_the_first_release_is_finished_from_0_0_0_after_it_is_tagged(untagged_repo: Path, capsys):
    _git(untagged_repo, "tag", "v0.1.0")

    assert _run(untagged_repo, capsys, "latest", "--below", "0.1.0") == (0, "0.0.0\n")
    assert _run(untagged_repo, capsys, "notes", "--since", "v0.0.0", "--until", "v0.1.0") == (
        0,
        "- **A fix.**\n\n- **A feature.**\n",
    )


_FIX = "# Patch\n\n- **A fix.**\n"
_FEATURE = "# Minor\n\n- **A feature.**\n"


def _pyproject(*dependencies: str) -> str:
    return f"[project]\ndependencies = {list(dependencies)!r}\n"


def test_neither_project_takes_the_other_s_tags(repo: Path, capsys):
    _git(repo, "tag", "kint-v0.200.0")
    _git(repo, "tag", "kint-v0.3.0")
    _git(repo, "tag", "v0.116.0")
    for not_a_release in ("v0.300.0-rc1", "vkint-v0.300.0", "kint-v0.300.0.dev1", "kint-0.300.0"):
        _git(repo, "tag", not_a_release)

    assert _run(repo, capsys, "latest") == (0, "0.116.0\n")
    assert _run(repo, capsys, "latest", "--below", "0.116.0") == (0, "0.115.3\n")
    assert _run(repo, capsys, "latest", project="kint") == (0, "0.200.0\n")
    assert _run(repo, capsys, "latest", "--below", "0.200.0", project="kint") == (0, "0.3.0\n")


def test_each_project_counts_only_its_own_change_files(repo: Path, capsys):
    _git(repo, "tag", "kint-v0.3.0")
    _commit(repo, {"kint/changes/2026-10-12-kint-fix.md": _FIX}, "kint fix")

    assert _run(repo, capsys, "version") == (2, "")
    assert _run(repo, capsys, "version", project="kint") == (0, "0.3.1\n")
    assert _run(repo, capsys, "notes", project="kint") == (0, "- **A fix.**\n")

    _git(repo, "tag", "kint-v0.3.1")
    _commit(repo, {"changes/2026-10-14-new-feature.md": _FEATURE}, "marj feature")

    assert _run(repo, capsys, "version") == (0, "0.116.0\n")
    assert _run(repo, capsys, "notes") == (0, "- **A feature.**\n")
    assert _run(repo, capsys, "version", project="kint") == (2, "")


def test_kint_s_first_release_counts_from_0_0_0_beside_marj_s_tags(repo: Path, capsys):
    _commit(repo, {"kint/changes/2026-10-12-first-release.md": _FEATURE}, "kint")

    assert _run(repo, capsys, "latest", project="kint") == (0, "0.0.0\n")
    assert _run(repo, capsys, "version", "--since", "kint-v0.0.0", project="kint") == (
        0,
        "0.1.0\n",
    )


@pytest.mark.parametrize(
    ("requirement", "problem"),
    [
        ("kint>=0.3.0", None),
        ("kint >= 0.2.0", None),
        ("Kint>=0.3.0", None),
        (" kint>=0.3.0 ", None),
        ("kint-extras", None),
        ("Kint-extras>=0.10.0", None),
        ("kint", "must name the oldest kint"),
        ("kint==0.3.0", "must name the oldest kint"),
        ("kint[x]>=0.3.0", "must name the oldest kint"),
        ("kint>=0.10.0", "asks for `kint>=0.10.0`, but the latest kint is 0.3.0"),
        ("Kint>=0.10.0", "asks for `Kint>=0.10.0`, but the latest kint is 0.3.0"),
        (" kint>=0.10.0", "asks for `kint>=0.10.0`, but the latest kint is 0.3.0"),
        ("KINT", "must name the oldest kint"),
    ],
)
def test_check_dependencies_wants_a_released_minimum(
    repo: Path, capsys, requirement: str, problem: str | None
):
    _commit(repo, {"pyproject.toml": _pyproject("pygls>=2.1", requirement)}, "deps")
    _git(repo, "tag", "kint-v0.3.0")

    code, out = _run(repo, capsys, "check-dependencies")

    if problem is None:
        assert (code, out) == (0, "")
    else:
        assert code == 1
        assert problem in out


def test_check_dependencies_refuses_marj_while_kint_has_changes_to_release(repo: Path, capsys):
    _commit(repo, {"pyproject.toml": _pyproject(), "kint/pyproject.toml": _pyproject()}, "deps")
    _git(repo, "tag", "kint-v0.3.0")
    _commit(repo, {"kint/changes/2026-10-12-kint-fix.md": _FIX}, "kint fix")

    assert _run(repo, capsys, "check-dependencies") == (1, "kint has changes to release first\n")
    assert _run(repo, capsys, "check-dependencies", "--until", "kint-v0.3.0") == (0, "")
    assert _run(repo, capsys, "check-dependencies", project="kint") == (0, "")
