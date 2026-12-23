"""Exercise the release planner's shell without network, tags or publishing."""

import os
import subprocess
import textwrap
from pathlib import Path

import pytest

from .shared import SCRIPTS


@pytest.mark.parametrize(
    ("test_status", "current", "published", "expected", "polls", "extra_env"),
    [
        ("in_progress", "tip", "true", "defer", 3, {}),
        ("queued", "tip", "true", "defer", 3, {}),
        ("missing", "tip", "true", "defer", 0, {}),
        ("failure", "tip", "true", "defer", 0, {}),
        ("cancelled", "tip", "true", "defer", 0, {}),
        ("success", "new-tip", "true", "defer", 0, {}),
        ("success", "tip", "true", "tag", 0, {}),
        ("in_progress", "tip", "false", "resume", 0, {}),
        ("queued in_progress success", "tip", "true", "tag", 2, {}),
        ("in_progress failure", "tip", "true", "defer", 1, {}),
        ("waiting pending requested success", "tip", "true", "tag", 3, {}),
        ("in_progress success", "new-tip", "true", "defer", 1, {}),
        ("success", "tip", "true", "defer", 0, {"DIFF_STATUS": "1"}),
        ("success", "tip", "true", "quiet", 0, {"NOTHING_TO_RELEASE": "1"}),
        ("failure", "tip", "true", "quiet", 0, {"NOTHING_TO_RELEASE": "1"}),
        ("missing", "tip", "true", "quiet", 0, {"NOTHING_TO_RELEASE": "1"}),
        ("in_progress", "tip", "true", "quiet", 0, {"NOTHING_TO_RELEASE": "1"}),
        ("success", "tip", "true", "defer", 0, {"PROBLEMS": "kint has changes to release first"}),
        # Before the first tag there is no Release to finish, whatever `gh` would say.
        ("success", "tip", "false", "tag", 0, {"LATEST": "0.0.0"}),
        ("failure", "tip", "false", "defer", 0, {"LATEST": "0.0.0"}),
    ],
)
def test_plan_requires_success_on_current_main(
    tmp_path: Path,
    test_status: str,
    current: str,
    published: str,
    expected: str,
    polls: int,
    extra_env: dict[str, str],
):
    planner = (SCRIPTS / "plan-release.sh").read_text()
    stubs = r"""
    gh() {
      case "$1 $2" in
        "release view") echo "$PUBLISHED" ;;
        "run list")
          [[ " $* " == *" --commit tip "* ]] || return 1
          [[ " $* " != *" --status success "* ]] || return 1
          statuses=($TEST_STATUS)
          index=$(cat "$STATUS_INDEX")
          echo "${statuses[index]:-${statuses[${#statuses[@]}-1]}}"
          echo "$((index + 1))" > "$STATUS_INDEX" ;;
        *) return 1 ;;
      esac
    }
    uv() {
      case "$*" in
        *"release.py marj tag-prefix") echo v ;;
        *"marj check-dependencies --until tip") echo "$PROBLEMS"; [ -z "$PROBLEMS" ] ;;
        *"latest --below"*) echo 0.115.2 ;;
        *latest) echo "${LATEST:-0.115.3}" ;;
        *"version --since v${LATEST:-0.115.3} --until tip") [ -z "$NOTHING_TO_RELEASE" ] || return 2; echo 0.115.4 ;;
        *) return 1 ;;
      esac
    }
    git() {
      case "$1" in
        fetch) return 0 ;;
        rev-parse) echo tip ;;
        diff) return "${DIFF_STATUS:-0}" ;;
        ls-remote) printf '%s\trefs/heads/main\n' "$CURRENT" ;;
        push) echo "$*" > "$PUSH_LOG" ;;
        *) return 1 ;;
      esac
    }
    sleep() {
      echo "$1" >> "$SLEEP_LOG"
      SECONDS=$((SECONDS + 300))
    }
    """
    output, summary, pushed = (tmp_path / name for name in ("output", "summary", "pushed"))
    status_index, sleeps = tmp_path / "status-index", tmp_path / "sleeps"
    status_index.write_text("0\n")
    result = subprocess.run(
        ["bash", "-c", textwrap.dedent(stubs) + planner],
        env={
            **os.environ,
            **extra_env,
            "PROJECT": "marj",
            "TEST_STATUS": test_status,
            "CURRENT": current,
            "PUBLISHED": published,
            "GITHUB_OUTPUT": str(output),
            "GITHUB_STEP_SUMMARY": str(summary),
            "GITHUB_REPOSITORY": "example/repo",
            "PUSH_LOG": str(pushed),
            "STATUS_INDEX": str(status_index),
            "SLEEP_LOG": str(sleeps),
        },
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert result.returncode == (1 if expected == "defer" else 0), result.stderr
    assert (sleeps.read_text().splitlines() if sleeps.exists() else []) == ["30"] * polls
    if test_status in ("in_progress", "queued") and published == "true" and expected != "quiet":
        assert "timed out after 15 minutes" in summary.read_text()
    if expected == "defer":
        assert output.read_text() == "release=false\n"
        assert "release deferred:" in summary.read_text()
        assert not pushed.exists()
    elif expected == "quiet":
        assert output.read_text() == "release=false\n"
        assert not pushed.exists()
    elif expected == "tag":
        assert "version=0.115.4\n" in output.read_text()
        assert "tag=v0.115.4\n" in output.read_text()
        assert f"previous-tag=v{extra_env.get('LATEST', '0.115.3')}\n" in output.read_text()
        assert pushed.read_text() == "push origin tip:refs/tags/v0.115.4\n"
        assert "Releasing main commit tip" in summary.read_text()
    else:
        assert "version=0.115.3\n" in output.read_text()
        assert "previous-tag=v0.115.2\n" in output.read_text()
        assert "Finishing existing tag" in summary.read_text()
        assert not pushed.exists()
