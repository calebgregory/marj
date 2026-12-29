"""Moving the unread replies marj 0.5.0 and earlier kept (`unread.db`) to kint, once, at the
first open of kint's store."""

import datetime as dt
import json
import os
import pathlib
import re
import sqlite3
import threading
import time
import typing as ty

import pytest

from marj import config, identity, upgrades
from marj.comments import messages, notifications, parse
from marj.upgrades import v0_6_0_unread_db_to_kint as upgrade

from ..comments.notifications.shared import CALEBS_ROOT, note, record, unread_file
from ..conftest import add_lemonaid_deliveries, inbox_rows

# The schema of marj's own unread store before kint (`comments/notice.py` until step 2).
_OLD_SCHEMA: ty.Final = (
    "CREATE TABLE unread (lemon TEXT NOT NULL, path TEXT NOT NULL, comment TEXT NOT NULL,"
    " author TEXT NOT NULL, first_line TEXT NOT NULL, at REAL NOT NULL,"
    " PRIMARY KEY (lemon, path, comment))",
    "CREATE TABLE shown (lemon TEXT NOT NULL, path TEXT NOT NULL, row_id INTEGER NOT NULL,"
    " PRIMARY KEY (lemon, path))",
    "CREATE TABLE seen (path TEXT NOT NULL, comment TEXT NOT NULL, PRIMARY KEY (path, comment))",
)
_RECORDED_AT: ty.Final = 1766880000.25


def _state() -> pathlib.Path:
    return pathlib.Path(os.environ["MARJ_STATE_DIR"])


def _old_db(
    *,
    unread: ty.Iterable[tuple[str, pathlib.Path, str]] = (),
    shown: ty.Iterable[tuple[str, pathlib.Path, int]] = (),
    seen: ty.Iterable[tuple[pathlib.Path, str]] = (),
) -> pathlib.Path:
    """An `unread.db` as marj left it: *unread* replies as (lemon, path, id), the *shown* rows'
    ids, and the comments marj had *seen*, as (path, `<id>@<time>`)."""
    db_path = _state() / "unread.db"
    conn = sqlite3.connect(db_path)
    for statement in _OLD_SCHEMA:
        conn.execute(statement)
    conn.executemany(
        "INSERT INTO unread VALUES (?, ?, ?, 'A', 'x', ?)",
        [(lemon, str(path.resolve()), comment, _RECORDED_AT) for lemon, path, comment in unread],
    )
    conn.executemany(
        "INSERT INTO shown VALUES (?, ?, ?)",
        [(lemon, str(path.resolve()), row_id) for lemon, path, row_id in shown],
    )
    conn.executemany(
        "INSERT INTO seen VALUES (?, ?)", [(str(path.resolve()), key) for path, key in seen]
    )
    conn.commit()
    conn.close()
    return db_path


def _rows(**rows: dict[str, ty.Any]) -> None:
    """The fake inbox holds *rows*, by channel."""
    pathlib.Path(os.environ["FAKE_LEMONAID_STATE"]).write_text(json.dumps(rows))


def _row(channel: str, row_id: int, *, status: str = "unread", replies=()) -> dict[str, ty.Any]:
    return {
        "id": row_id,
        "channel": channel,
        "status": status,
        "metadata": {"replies": list(replies)},
        "under": "",
        "name": "",
        "message": "",
    }


def _hillys_thread() -> str:
    """A thread a lemon started, which Caleb hasn't written in: kint alone wouldn't tell him of
    it, and old marj did."""
    return note(
        record(id="k7q", author="Hilly", at="2026-12-16T10:00:00Z", body="a note", by="lemon")
    )


def _unread(path: pathlib.Path) -> list[str]:
    text = path.read_text()
    found = notifications.unread(path, parse.parse(text, "markdown"), identity.mine(config.load()))
    assert found is not None
    return found.comment_ids


def _imported(caplog: pytest.LogCaptureFixture) -> dict[str, ty.Any]:
    """What the last move logged that it moved."""
    return [r.counts for r in caplog.records if hasattr(r, "counts")][-1]


def test_an_unread_reply_moves_to_kint_before_kint_records_anything(tmp_path, caplog) -> None:
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])

    unread = _unread(path)

    assert unread == ["k7q"]
    assert re.findall(r"#marj:(\w+)", unread_file()) == ["k7q"]
    assert _imported(caplog) == {
        "unread_before": 1,
        "imported_unread": 1,
        "imported_read": 0,
        "gone": 0,
        "rows_cleared": 0,
        "turned_on": "2026-12-16T10:00:01+00:00",
    }


def test_a_reply_whose_row_was_dismissed_moves_as_read_though_marj_never_saw_it(
    tmp_path, caplog
) -> None:
    """kint takes over after the newest comment marj saw, so without the import the reply,
    newer than that, would be new."""
    path = tmp_path / "plan.md"
    peters = record(id="p1", re="k7q", author="Peter", at="2026-12-16T10:01:00Z", body="yes")
    path.write_text(note(CALEBS_ROOT, peters))
    channel = f"marj:claude:a|{path.resolve()}"
    _rows(**{channel: _row(channel, 7, status="read", replies=[f"p1@{_RECORDED_AT!r}"])})
    _old_db(
        unread=[("claude:a", path, "p1")],
        shown=[("claude:a", path, 7)],
        seen=[(path, "k7q@2026-12-16T10:00:00Z")],
    )

    unread = _unread(path)

    assert unread == []
    assert _imported(caplog)["imported_read"] == 1


def test_a_comment_after_the_newest_marj_saw_is_new_and_one_before_is_read(tmp_path) -> None:
    path = tmp_path / "plan.md"
    before = record(id="b1", re="k7q", author="Peter", at="2026-12-16T09:59:00Z", body="old")
    after = record(id="a1", re="k7q", author="Peter", at="2026-12-16T10:05:00Z", body="new")
    path.write_text(note(CALEBS_ROOT, before, after))
    _old_db(seen=[(path, "k7q@2026-12-16T10:00:00Z")])

    assert _unread(path) == ["a1"]


def test_a_reply_gone_from_its_file_is_left_and_one_in_a_file_with_errors_moves(
    tmp_path, caplog
) -> None:
    gone_from = tmp_path / "gone.md"
    gone_from.write_text(note(CALEBS_ROOT))
    broken = tmp_path / "broken.md"
    broken.write_text(_hillys_thread().replace("\n-->", '\n{"id": \n-->'))
    _old_db(
        unread=[("claude:a", gone_from, "p9"), ("claude:a", broken, "k7q")],
        seen=[(broken, "k7q@2026-12-16T10:00:00Z")],
    )

    _unread(gone_from)

    assert (_imported(caplog)["imported_unread"], _imported(caplog)["gone"]) == (1, 1)
    broken.write_text(_hillys_thread())  # mended, so it can be read whole
    assert _unread(broken) == ["k7q"]


def test_marj_s_old_rows_are_read_unless_a_lemonaid_delivery_updates_them(
    tmp_path, monkeypatch, caplog
) -> None:
    path, other = tmp_path / "plan.md", tmp_path / "other.md"
    path.write_text(_hillys_thread())
    other.write_text(note(CALEBS_ROOT))
    rows = {
        f"marj:claude:a|{path.resolve()}": 1,
        f"marj:|{other.resolve()}": 2,
        "claude:a": 3,  # a lemon's own row, not marj's
    }
    _rows(**{channel: _row(channel, row_id) for channel, row_id in rows.items()})
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])

    _unread(path)

    assert {c: r["status"] for c, r in inbox_rows().items()} == {
        f"marj:claude:a|{path.resolve()}": "read",
        f"marj:|{other.resolve()}": "read",
        "claude:a": "unread",
    }
    assert _imported(caplog)["rows_cleared"] == 2


def test_with_marj_s_lemonaid_delivery_an_imported_file_s_rows_are_updated_in_place(
    tmp_path, monkeypatch, caplog
) -> None:
    add_lemonaid_deliveries()
    monkeypatch.setenv("FAKE_LEMON_CHANNELS", json.dumps({"Hilly.work": "claude:a"}))
    path, other = tmp_path / "plan.md", tmp_path / "other.md"
    path.write_text(_hillys_thread())
    other.write_text(note(CALEBS_ROOT))
    old_row, others = f"marj:claude:a|{path.resolve()}", f"marj:|{other.resolve()}"
    _rows(**{old_row: _row(old_row, 1), others: _row(others, 2)})
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])

    _unread(path)

    rows = inbox_rows()
    assert _imported(caplog)["rows_cleared"] == 1  # the other file's; the delivery has this one's
    assert rows[others]["status"] == "read"
    assert rows[f"marj:|{path.resolve()}"]["status"] == "unread"  # Hilly signed by name alone
    assert rows[old_row]["status"] == "read"  # the delivery found it and cleared it


def test_the_import_runs_once(tmp_path, monkeypatch) -> None:
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    imports: list[pathlib.Path] = []
    moving = upgrade._move
    monkeypatch.setattr(
        upgrade,
        "_move",
        lambda old_db, progress, linked: imports.append(old_db) or moving(old_db, progress, linked),
    )

    for _ in range(3):
        _unread(path)

    assert len(imports) == 1


def test_moving_again_leaves_the_same_state(tmp_path, monkeypatch, caplog) -> None:
    """As a retry after a failure does."""
    add_lemonaid_deliveries()
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    old_row = f"marj:claude:a|{path.resolve()}"
    _rows(**{old_row: _row(old_row, 1)})
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    first = (_unread(path), inbox_rows(), unread_file(), _imported(caplog))
    (_state() / "last-upgraded-to").unlink()

    second = (_unread(path), inbox_rows(), unread_file(), _imported(caplog))

    assert second == first


def test_a_retry_takes_the_dismissals_decided_before_the_move_marked_rows_read(
    tmp_path, monkeypatch
) -> None:
    """A row the move marked read itself, which names the replies it showed, isn't a dismissal."""
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    channel = f"marj:claude:a|{path.resolve()}"
    _rows(**{channel: _row(channel, 7, replies=[f"k7q@{_RECORDED_AT!r}"])})
    _old_db(
        unread=[("claude:a", path, "k7q")],
        shown=[("claude:a", path, 7)],
        seen=[(path, "k7q@2026-12-16T10:00:00Z")],
    )
    writing = upgrades.core._write_whole

    def no_record_the_first_time(target: pathlib.Path, text: str) -> None:
        if target.name == "last-upgraded-to":
            monkeypatch.setattr(upgrades.core, "_write_whole", writing)
            raise OSError("the disk is full")
        writing(target, text)

    monkeypatch.setattr(upgrades.core, "_write_whole", no_record_the_first_time)
    doc, mine = parse.parse(path.read_text(), "markdown"), identity.mine(config.load())
    with pytest.raises(upgrades.NotYetUpgraded):
        notifications.observe(path, path.read_text(), doc, mine)
    row_after_the_first_try = inbox_rows()[channel]["status"]

    unread = _unread(path)

    assert (row_after_the_first_try, unread) == ("read", ["k7q"])


@pytest.mark.parametrize("record", ["lost", "garbled"])
def test_moving_again_after_the_record_is_lost_keeps_what_the_first_move_did(
    tmp_path, record
) -> None:
    """The second move no longer has the first one's dismissal decisions, and finds the row the
    first one marked read itself; kint keeps what it holds, so the reply stays unread."""
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    channel = f"marj:claude:a|{path.resolve()}"
    _rows(**{channel: _row(channel, 7, replies=[f"k7q@{_RECORDED_AT!r}"])})
    _old_db(
        unread=[("claude:a", path, "k7q")],
        shown=[("claude:a", path, 7)],
        seen=[(path, "k7q@2026-12-16T10:00:00Z")],
    )
    first = _unread(path)
    recorded = _state() / "last-upgraded-to"
    if record == "lost":
        recorded.unlink()
    else:
        recorded.write_text("garbled")

    second = _unread(path)

    assert (first, second) == (["k7q"], ["k7q"])


def test_a_reply_whose_parent_is_missing_moves_and_stays_unread_once_the_parent_is_back(
    tmp_path,
) -> None:
    path = tmp_path / "plan.md"
    hillys = record(
        id="h1", re="k7q", author="Hilly", at="2026-12-16T10:01:00Z", body="yes", by="lemon"
    )
    path.write_text(note(hillys))  # Caleb's comment it answers is gone for now
    _old_db(unread=[("claude:a", path, "h1")], seen=[(path, "h1@2026-12-16T10:01:00Z")])
    doc, mine = parse.parse(path.read_text(), "markdown"), identity.mine(config.load())
    notifications.unread(path, doc, mine)

    path.write_text(note(CALEBS_ROOT, hillys))

    assert _unread(path) == ["h1"]


def test_each_comment_with_a_moving_id_moves_by_its_own_key(tmp_path) -> None:
    """Two comments can share an id until marj repairs the file."""
    import kint

    path = tmp_path / "plan.md"
    first = record(id="p1", re="k7q", author="Peter", at="2026-12-16T10:01:00Z", body="one")
    second = record(id="p1", re="k7q", author="Peter", at="2026-12-16T10:02:00Z", body="two")
    path.write_text(note(CALEBS_ROOT, first, second))
    _old_db(unread=[("claude:a", path, "p1")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    doc = parse.parse(path.read_text(), "markdown")

    store = notifications._open_store()
    found = [messages.comment_message(doc, c) for c in doc.comments]
    unread = kint.list_unread(store, str(path.resolve()), found, notifications.reader(frozenset()))

    assert unread == ["p1@2026-12-16T10:01:00Z", "p1@2026-12-16T10:02:00Z"]


def test_a_file_that_can_t_be_read_for_now_fails_the_move_and_one_that_isn_t_text_is_gone(
    tmp_path, caplog
) -> None:
    path, binary = tmp_path / "plan.md", tmp_path / "binary.md"
    path.write_text(_hillys_thread())
    binary.write_bytes(b"\xff\xfe not text")
    _old_db(
        unread=[("claude:a", path, "k7q"), ("claude:a", binary, "x1")],
        seen=[(path, "k7q@2026-12-16T10:00:00Z")],
    )
    path.chmod(0)
    try:
        with pytest.raises(upgrades.NotYetUpgraded):
            notifications._open_store()
    finally:
        path.chmod(0o644)

    unread = _unread(path)

    assert unread == ["k7q"]
    assert (_imported(caplog)["imported_unread"], _imported(caplog)["gone"]) == (1, 1)


def test_a_relative_state_directory_still_moves(tmp_path, monkeypatch) -> None:
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    monkeypatch.chdir(_state().parent)
    monkeypatch.setenv("MARJ_STATE_DIR", _state().name)

    assert _unread(path) == ["k7q"]


def test_a_moved_file_is_reported_as_it_is_when_reported(tmp_path, monkeypatch) -> None:
    """The file can change while the move runs; the unread file must hold what kint holds."""
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    moving = upgrade._move
    peters = record(id="p2", re="c1", author="Peter", at="2026-12-16T10:05:00Z", body="yes")
    calebs = record(id="c1", author="Caleb", at="2026-12-16T10:04:00Z", body="q")
    written_during_the_move = note(
        record(id="k7q", author="Hilly", at="2026-12-16T10:00:00Z", body="a note", by="lemon"),
        calebs,
        peters,
    )

    def and_meanwhile_a_reply(*args: ty.Any) -> upgrade._Moved:
        moved = moving(*args)
        path.write_text(written_during_the_move)
        return moved

    monkeypatch.setattr(upgrade, "_move", and_meanwhile_a_reply)

    notifications._open_store()

    assert re.findall(r"#marj:(\w+)", unread_file()) == ["k7q", "p2"]


def test_a_report_that_fails_fails_the_move_and_is_tried_again(tmp_path, monkeypatch) -> None:
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    observing = notifications.observe

    def fails_once(*args: ty.Any) -> ty.Any:
        monkeypatch.setattr(notifications, "observe", observing)
        raise OSError("the inbox is down")

    monkeypatch.setattr(notifications, "observe", fails_once)
    with pytest.raises(upgrades.NotYetUpgraded):
        notifications._open_store()
    unread = _unread(path)

    assert unread == ["k7q"]
    assert re.findall(r"#marj:(\w+)", unread_file()) == ["k7q"]


def test_a_failed_import_keeps_kint_closed_until_it_is_tried_again(tmp_path, caplog) -> None:
    """kint stays closed meanwhile: a reply it recorded first would keep its record."""
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    (_state() / "unread.db").write_bytes(b"not a database")
    doc, mine = parse.parse(path.read_text(), "markdown"), identity.mine(config.load())

    with pytest.raises(upgrades.NotYetUpgraded):
        notifications.observe(path, path.read_text(), doc, mine)
    (_state() / "unread.db").unlink()
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])
    second = _unread(path)

    assert second == ["k7q"]
    assert _imported(caplog)["imported_unread"] == 1
    assert "couldn't upgrade marj's state to 0.6.0" in caplog.text


def test_without_lemonaid_the_import_still_finishes(tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("FAKE_INBOX_DOWN", "1")
    path = tmp_path / "plan.md"
    path.write_text(_hillys_thread())
    _old_db(unread=[("claude:a", path, "k7q")], seen=[(path, "k7q@2026-12-16T10:00:00Z")])

    assert _unread(path) == ["k7q"]
    assert _imported(caplog)["rows_cleared"] == 0


def test_two_processes_opening_at_once_import_once(tmp_path, monkeypatch) -> None:
    _old_db()
    imports: list[int] = []

    def slow_import(*_: object) -> upgrade._Moved:
        imports.append(1)
        time.sleep(0.2)
        return upgrade._Moved({}, [])

    monkeypatch.setattr(upgrade, "_move", slow_import)
    opening = [threading.Thread(target=notifications._open_store) for _ in range(2)]
    for each in opening:
        each.start()
    for each in opening:
        each.join(timeout=10)

    assert imports == [1]


@pytest.fixture(autouse=True)
def _a_kint_store_from_an_earlier_run() -> None:
    """Every test here starts with kint's store already made, as a development run leaves it
    (the suite's conftest makes one, turned on long ago), so it can't stand for the import."""
    assert (_state() / "kint" / "kint.db").exists()


_NOW = dt.datetime(2026, 12, 29, tzinfo=dt.UTC)


def _old(*, newest_seen: dt.datetime | None, last_written: dt.datetime) -> upgrade.Old:
    return upgrade.Old(replies=[], row_ids={}, newest_seen=newest_seen, last_written=last_written)


def test_the_newest_seen_comment_is_read_from_its_key() -> None:
    keys = ["a1@2026-12-20T10:00:00Z", "b2@2026-12-28T01:28:39Z", "c3@not a time"]

    assert upgrade.newest_seen(keys) == dt.datetime(2026, 12, 28, 1, 28, 39, tzinfo=dt.UTC)


def test_kint_takes_over_a_second_after_the_newest_seen_comment() -> None:
    newest = dt.datetime(2026, 12, 28, 1, 28, 39, tzinfo=dt.UTC)
    old = _old(newest_seen=newest, last_written=dt.datetime(2026, 12, 28, 1, 54, 59, tzinfo=dt.UTC))

    assert upgrade.turned_on(old, _NOW) == newest + dt.timedelta(seconds=1)


def test_a_comment_with_a_clock_in_the_future_moves_it_no_later_than_now() -> None:
    old = _old(newest_seen=dt.datetime(2030, 1, 1, tzinfo=dt.UTC), last_written=_NOW)

    assert upgrade.turned_on(old, _NOW) == _NOW


def test_with_nothing_seen_kint_takes_over_at_the_last_write() -> None:
    last_written = dt.datetime(2026, 12, 28, 1, 54, 59, tzinfo=dt.UTC)

    assert (
        upgrade.turned_on(_old(newest_seen=None, last_written=last_written), _NOW) == last_written
    )


_REPLY = upgrade.Reply("claude:a", "/n/plan.md", "r1", 1766880000.25)


def test_a_read_row_that_showed_the_reply_dismissed_it() -> None:
    shown = {"status": "read", "metadata": {"replies": ["r1@1766880000.25"]}}
    an_earlier_reply_with_its_id = {"status": "read", "metadata": {"replies": ["r1@1766800000.0"]}}

    assert upgrade.dismissed(_REPLY, shown) is True
    assert upgrade.dismissed(_REPLY, an_earlier_reply_with_its_id) is False
    assert upgrade.dismissed(_REPLY, {**shown, "status": "unread"}) is False
    assert upgrade.dismissed(_REPLY, None) is False


_NOTE = '# Plan\n\n<!-- [marj:threads]\n{"id": "r1", "author": "A", "at": "2026-12-20T10:00:00Z", "body": "x"}\n{"id": "r2", "author": "A", "at": "2026-12-20T10:01:00Z", "body": "y"}\n-->\n'


def test_unread_replies_move_as_unread_dismissed_ones_as_read_and_gone_ones_not_at_all() -> None:
    doc = parse.parse(_NOTE, "markdown")
    unread = _REPLY
    dismissed = upgrade.Reply("claude:a", "/n/plan.md", "r2", 2.0)
    gone = upgrade.Reply("", "/n/plan.md", "r9", 3.0)
    in_a_file_gone = upgrade.Reply("", "/n/gone.md", "r1", 4.0)

    result = upgrade.moving(
        [unread, dismissed, gone, in_a_file_gone],
        {"/n/plan.md": doc, "/n/gone.md": None},
        {dismissed},
    )

    assert result == upgrade.Moving(
        unread_by_path={"/n/plan.md": ["r1"]}, read_by_path={"/n/plan.md": ["r2"]}, gone=2
    )
