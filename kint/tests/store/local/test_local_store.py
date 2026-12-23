import datetime as dt
import multiprocessing
import multiprocessing.synchronize
import pathlib

import kint
from kint.store import local

_PROCESS_TIMEOUT_SECONDS = 30
_PROCESSES = 4


def _open_in_another_process(
    db_path: pathlib.Path,
    turned_on: dt.datetime,
    all_ready: multiprocessing.synchronize.Barrier,
    answers: "multiprocessing.Queue[dt.datetime | str]",
) -> None:
    all_ready.wait(timeout=_PROCESS_TIMEOUT_SECONDS)
    try:
        answers.put(kint.open_local_store(db_path, turned_on=turned_on).turned_on)
    except Exception as error:
        answers.put(repr(error))


def test_processes_opening_a_new_store_at_once_agree_on_when_it_was_turned_on(
    tmp_path: pathlib.Path,
) -> None:
    db_path = tmp_path / "kint.db"
    turned_on_by_process = [dt.datetime(2026, 12, 22, n, tzinfo=dt.UTC) for n in range(_PROCESSES)]
    context = multiprocessing.get_context("spawn")
    all_ready = context.Barrier(_PROCESSES)
    answers: multiprocessing.Queue[dt.datetime | str] = context.Queue()
    processes = [
        context.Process(
            target=_open_in_another_process, args=(db_path, turned_on, all_ready, answers)
        )
        for turned_on in turned_on_by_process
    ]
    try:
        for process in processes:
            process.start()

        results = [answers.get(timeout=_PROCESS_TIMEOUT_SECONDS) for _ in processes]
    finally:
        for process in processes:
            process.join(timeout=_PROCESS_TIMEOUT_SECONDS)
            if process.is_alive():
                process.kill()
                process.join()

    assert len(set(results)) == 1
    assert results[0] in turned_on_by_process


def test_the_store_module_implements_the_store_protocol() -> None:
    """A type checker holds the module to the protocol; at run time this only names it."""
    local_store: kint.Store[kint.LocalStore] = local

    assert local_store is local
