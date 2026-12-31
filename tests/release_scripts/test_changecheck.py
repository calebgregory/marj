"""scripts/changecheck.py: what CI lets a PR do to changes/ and the version."""

import pytest

from .shared import changecheck, projects

_FILES = {
    "changes/2026-10-14-new-feature.md": "# Minor\n\n- **A feature.**\n",
    "changes/2026-10-14-other-feature.md": "# Patch\n\n- **Another.**\n",
    "changes/2026-10-14-bad-file.md": "- no heading\n",
    "changes/new-feature.md": "# Minor\n\n- **Misnamed.**\n",
    "kint/changes/2026-10-14-kint-feature.md": "# Minor\n\n- **A kint feature.**\n",
    "kint/changes/2026-10-14-bad-file.md": "- no heading\n",
    "peop/changes/2026-10-14-peop-feature.md": "# Minor\n\n- **A peop feature.**\n",
}
_ADDED = ("A", "changes/2026-10-14-new-feature.md")
_KINT_ADDED = ("A", "kint/changes/2026-10-14-kint-feature.md")


def _check(changed, base=None, head=None, project=projects.MARJ):
    return list(changecheck.check(project, base, head, changed, _FILES.__getitem__))


def test_one_added_change_file_passes():
    assert _check([("M", "src/x.py"), ("M", "changes/README.md"), _ADDED]) == []


def test_no_change_file_fails():
    assert _check([("M", "src/x.py")]) == [
        "a PR that changes src/ adds exactly one change file to changes/, and any other at most "
        "one; this one adds 0"
    ]


def test_two_change_files_fail():
    changed = [_ADDED, ("A", "changes/2026-10-14-other-feature.md")]
    assert [problem.rpartition("; ")[2] for problem in _check(changed)] == ["this one adds 2"]


def test_malformed_or_misnamed_change_file_fails():
    assert len(_check([("A", "changes/2026-10-14-bad-file.md")])) == 1
    assert len(_check([("A", "changes/new-feature.md")])) == 1


def test_editing_an_old_change_file_or_adding_a_version_fails():
    assert len(_check([_ADDED, ("M", "changes/2026-10-01-older-change.md")])) == 1
    assert len(_check([_ADDED, ("D", "changes/2026-10-01-older-change.md")])) == 1
    assert len(_check([_ADDED, ("M", "pyproject.toml")], head="0.2.0")) == 1


def test_pr_changing_nothing_under_src_needs_no_change_file():
    assert _check([("M", "docs/marj.md"), ("A", "tests/test_x.py"), ("M", "README.md")]) == []
    assert _check([("M", "scripts/release.py"), ("M", ".github/workflows/ci.yml")]) == []
    assert _check([]) == []


def test_pr_changing_src_needs_a_change_file():
    assert len(_check([("M", "src/marj/x.py")])) == 1
    assert len(_check([("M", "src/marj/x.py"), ("M", "docs/marj.md")])) == 1
    assert len(_check([("D", "src/marj/x.py")])) == 1


def test_paths_merely_containing_src_do_not_count():
    assert _check([("M", "docs/src/x.md"), ("M", "tests/src/x.py"), ("M", "srcs/x.py")]) == []


def test_pr_outside_src_still_may_not_touch_old_change_files_or_the_version():
    assert len(_check([("M", "docs/x.md")], head="0.2.0")) == 1
    assert len(_check([("M", "tests/x.py"), ("M", "changes/2026-10-01-older-change.md")])) == 1


def test_pr_outside_src_may_add_a_change_file():
    assert _check([("M", "docs/x.md"), _ADDED]) == []


@pytest.mark.parametrize(
    ("changed", "marj_ok", "kint_ok"),
    [
        ([("M", "kint/src/kint/x.py")], True, False),
        ([("M", "kint/src/kint/x.py"), _KINT_ADDED], True, True),
        ([("M", "kint/src/kint/x.py"), _ADDED], True, False),
        ([("M", "src/marj/x.py"), _KINT_ADDED], False, True),
        ([("M", "src/marj/x.py"), ("M", "kint/src/kint/x.py"), _ADDED], True, False),
        ([("M", "src/marj/x.py"), ("M", "kint/src/kint/x.py"), _ADDED, _KINT_ADDED], True, True),
        ([("M", "kint/tests/test_x.py"), ("M", "kint/README.md")], True, True),
        ([("M", "kint/changes/README.md")], True, True),
        ([("M", "kint/changes/2026-10-01-older-change.md")], True, False),
        ([("A", "kint/changes/2026-10-14-bad-file.md")], True, False),
    ],
)
def test_each_project_s_src_needs_a_change_file_of_its_own(changed, marj_ok, kint_ok):
    assert (_check(changed) == []) is marj_ok
    assert (_check(changed, project=projects.KINT) == []) is kint_ok


def test_peop_s_src_needs_a_change_file_in_peop_s_changes():
    changed = [("M", "peop/src/peop/x.py")]
    added = ("A", "peop/changes/2026-10-14-peop-feature.md")

    assert len(_check(changed, project=projects.PEOP)) == 1
    assert _check([*changed, added], project=projects.PEOP) == []
    assert _check([*changed, added]) == _check([*changed, added], project=projects.KINT) == []


def test_a_static_version_may_be_removed_but_not_set():
    assert _check([], base="0.1.0", head=None, project=projects.KINT) == []
    assert _check([], base=None, head="0.1.0", project=projects.KINT) == [
        "kint/pyproject.toml sets a version (0.1.0); it comes from the release tag"
    ]
