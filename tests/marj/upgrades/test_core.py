import pathlib

import pytest

from marj import upgrades


def _step(
    version: str, ran: list[str], *, needed: bool = True, fails: bool = False
) -> upgrades.Step:
    def run(work_dir: pathlib.Path) -> None:
        ran.append(version)
        (work_dir / "kept for a retry").write_text("x")
        if fails:
            raise OSError("the disk is full")

    return upgrades.Step(version, lambda: needed, run)


def test_the_pending_steps_run_oldest_first_once_each_and_leave_no_work_behind(tmp_path) -> None:
    ran: list[str] = []
    steps = [_step("0.10.0", ran), _step("0.6.0", ran), _step("0.7.0", ran)]

    upgrades.run_pending(tmp_path, steps)
    upgrades.run_pending(tmp_path, steps)

    assert ran == ["0.6.0", "0.7.0", "0.10.0"]
    assert upgrades.last_upgraded_to(tmp_path) == (0, 10, 0)
    assert not (tmp_path / "upgrades").exists() or not any((tmp_path / "upgrades").iterdir())


def test_state_with_nothing_to_upgrade_records_the_version_without_running(tmp_path) -> None:
    ran: list[str] = []

    upgrades.run_pending(tmp_path, [_step("0.6.0", ran, needed=False)])

    assert (ran, upgrades.last_upgraded_to(tmp_path)) == ([], (0, 6, 0))


def test_a_failed_step_stops_there_keeps_its_work_and_is_run_again(tmp_path) -> None:
    ran: list[str] = []
    upgrades.run_pending(tmp_path, [_step("0.6.0", ran)])

    with pytest.raises(upgrades.NotYetUpgraded):
        upgrades.run_pending(tmp_path, [_step("0.7.0", ran, fails=True), _step("0.8.0", ran)])
    after_the_failure = (
        upgrades.last_upgraded_to(tmp_path),
        (tmp_path / "upgrades" / "0.7.0").exists(),
    )
    upgrades.run_pending(tmp_path, [_step("0.7.0", ran), _step("0.8.0", ran)])

    assert after_the_failure == ((0, 6, 0), True)
    assert ran == ["0.6.0", "0.7.0", "0.7.0", "0.8.0"]


@pytest.mark.parametrize("recorded", [b"garbled", b"\xff\xfe"], ids=["not a version", "not text"])
def test_a_record_that_isn_t_a_version_runs_every_step_again(tmp_path, recorded) -> None:
    (tmp_path / "last-upgraded-to").write_bytes(recorded)
    ran: list[str] = []

    upgrades.run_pending(tmp_path, [_step("0.6.0", ran)])

    assert ran == ["0.6.0"]


def test_steps_given_once_through_still_run(tmp_path) -> None:
    ran: list[str] = []

    upgrades.run_pending(tmp_path, iter([_step("0.6.0", ran)]))

    assert ran == ["0.6.0"]


def test_a_step_that_opens_what_the_upgrades_guard_passes_the_gate(tmp_path) -> None:
    reached: list[str] = []

    def run(work_dir: pathlib.Path) -> None:
        upgrades.run_pending(tmp_path, [step])  # as a report opening kint does
        reached.append("past the gate")

    step = upgrades.Step("0.6.0", lambda: True, run)

    upgrades.run_pending(tmp_path, [step])

    assert reached == ["past the gate"]
