"""Which of the release workflow's jobs run, for each way kint's and marj's releases can go.

GitHub decides that from each job's `needs` and `if`, so this evaluates them as GitHub does:
a condition that calls no status function also needs every job before it, however far back, to
have succeeded, and a skipped job hasn't.
"""

import re
import typing as ty

import pytest
import yaml

from .shared import SCRIPTS

_JOBS: ty.Final = yaml.safe_load((SCRIPTS.parent / ".github/workflows/release.yml").read_text())[
    "jobs"
]
_STATUS_FUNCTION: ty.Final = re.compile(r"\b(always|cancelled|success|failure)\(\)")


def _needs(job: str) -> list[str]:
    needs = _JOBS[job].get("needs", [])
    return [needs] if isinstance(needs, str) else needs


def _ancestors(job: str) -> set[str]:
    return {a for needed in _needs(job) for a in {needed, *_ancestors(needed)}}


def _runs(job: str, results: dict[str, str], outputs: dict[str, str], ref: str) -> bool:
    condition = re.sub(r"^\$\{\{|\}\}$", "", str(_JOBS[job].get("if", "true")).strip())
    succeeded = all(results[a] == "success" for a in _ancestors(job))
    if not _STATUS_FUNCTION.search(condition) and not succeeded:
        return False

    def value(match: re.Match[str]) -> str:
        needed, what = match.groups()
        assert needed in _needs(job), f"{job} reads {needed}, which it doesn't need"
        if what == "result":
            return repr(results[needed])
        assert what == "outputs.release"
        # a skipped job has no outputs
        return repr(outputs[needed] if results[needed] != "skipped" else "")

    expression = re.sub(r"needs\.([\w-]+)\.(result|outputs\.[\w-]+)", value, condition)
    for github, python in [
        ("github.ref", repr(ref)),
        ("cancelled()", "False"),
        ("true", "True"),
        ("&&", " and "),
        ("||", " or "),
    ]:
        expression = expression.replace(github, python)
    expression = re.sub(r"!(?!=)", " not ", expression)
    return bool(eval(expression.strip(), {"__builtins__": {}}))


def _run(*, due: set[str], failing: str = "", ref: str = "refs/heads/main") -> dict[str, str]:
    """Each job's result, when the projects in `due` have a release to make or finish."""
    results: dict[str, str] = {}
    outputs = {f"{name}-plan": "true" if name in due else "false" for name in ("kint", "marj")}
    for job in _JOBS:  # each job comes after the ones it needs
        if not _runs(job, results, outputs, ref):
            results[job] = "skipped"
        elif job == failing:
            results[job] = "failure"
            outputs[job] = "false"  # what the planner writes when it defers
        else:
            results[job] = "success"
    return results


def _succeeded(results: dict[str, str]) -> list[str]:
    return [job for job, result in results.items() if result == "success"]


_KINT = ["kint-plan", "kint-build", "kint-pypi", "kint-github-release"]
_MARJ = ["marj-plan", "marj-build", "marj-pypi", "marj-github-release"]


@pytest.mark.parametrize(
    ("due", "expected"),
    [
        (set(), ["kint-plan", "marj-plan"]),
        ({"kint"}, [*_KINT, "marj-plan"]),
        ({"marj"}, ["kint-plan", *_MARJ]),
        ({"kint", "marj"}, [*_KINT, *_MARJ]),
    ],
)
def test_each_project_is_released_only_when_it_is_due(due: set[str], expected: list[str]):
    assert _succeeded(_run(due=due)) == expected


@pytest.mark.parametrize("failing", _KINT)
def test_a_failed_kint_job_stops_marj_before_it_is_tagged(failing: str):
    results = _run(due={"kint", "marj"}, failing=failing)

    assert _succeeded(results) == _KINT[: _KINT.index(failing)]
    assert {results[job] for job in _MARJ} == {"skipped"}


@pytest.mark.parametrize("due", [{"marj"}, {"kint", "marj"}])
@pytest.mark.parametrize("failing", _MARJ)
def test_a_failed_marj_job_stops_the_marj_jobs_after_it(due: set[str], failing: str):
    results = _run(due=due, failing=failing)

    assert [job for job in _succeeded(results) if job in _MARJ] == _MARJ[: _MARJ.index(failing)]


def test_nothing_runs_off_main():
    assert _succeeded(_run(due={"kint", "marj"}, ref="refs/heads/topic")) == []


@pytest.mark.parametrize("job", ["build", "pypi", "github-release"])
def test_the_projects_jobs_differ_only_in_what_they_release(job: str):
    kint, marj = (_JOBS[f"{name}-{job}"] for name in ("kint", "marj"))

    assert kint["steps"] == marj["steps"]
    assert kint.get("permissions") == marj.get("permissions")
    assert (kint["env"]["PROJECT"], marj["env"]["PROJECT"]) == ("kint", "marj")


def test_both_projects_publish_from_the_environment_pypi_s_publishers_name():
    assert [_JOBS[f"{name}-pypi"]["environment"]["name"] for name in ("kint", "marj")] == [
        "pypi",
        "pypi",
    ]
