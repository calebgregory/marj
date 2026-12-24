"""marj's inbox rows, through kint, against the real `lemonaid inbox` commands, with an inbox of
the test's own: the contract kint's inbox relies on (the id `inbox add` prints, `inbox get
--json`, and `inbox read --channel` on a row that was never shown)."""

import json
import subprocess

import pytest
from kint.inbox import delivery, lemonaid

from marj import config, identity
from marj.comments import edits, notifications, parse


def _row(command, channel: str) -> dict:
    listed = subprocess.run([command, "inbox", "list", "--json"], capture_output=True, text=True)
    return next((r for r in json.loads(listed.stdout) if r["channel"] == channel), {})


@pytest.fixture(autouse=True)
def _reader_is_caleb(tmp_path, monkeypatch) -> None:
    settings = tmp_path / "marj.toml"
    settings.write_text('author = "Caleb"\n[identity]\nprefer = ["config"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))


def _write_a_reply(path, text: str, reply_id: str, at: str) -> str:
    """*text* with a lemon's reply *reply_id* to Caleb's thread, written to *path* and reported
    to kint, as marj's CLI does."""
    if "Root" not in text:
        added = edits.add_comment(
            text, "markdown", 0, 7, author="Caleb", body="why?",
            at="2026-12-01T00:00:00Z", comment_id="Root",
        )  # fmt: skip
        text = edits.apply(text, added.edits)
    replied = edits.reply(
        text, "markdown", "Root", author="A (Author)", body="one",
        at=at, comment_id=reply_id, by_lemon=True,
    )  # fmt: skip
    text = edits.apply(text, replied.edits)
    path.write_text(text)
    notifications.observe(path, parse.parse(text, "markdown"), identity.mine(config.load()))
    return text


def test_a_lemon_s_reply_shows_and_a_dismissal_holds(tmp_path, real_lemonaid) -> None:
    path = tmp_path / "guide.md"
    row = delivery.channel(path.resolve())
    text = _write_a_reply(path, "# Guide\n", "First", "2026-12-01T00:01:00Z")
    shown = _row(real_lemonaid, row)
    subprocess.run(
        [real_lemonaid, "inbox", "read", "--channel", row], check=True, capture_output=True
    )

    text = _write_a_reply(path, text, "Second", "2026-12-01T00:02:00Z")

    again = _row(real_lemonaid, row)
    unread = notifications.observe(
        path, parse.parse(text, "markdown"), identity.mine(config.load())
    )
    assert (shown["name"], [k.partition("@")[0] for k in shown["metadata"]["keys"]]) == (
        "↳ 💬 guide.md · 1 unread",
        ["First"],
    )
    assert unread.comment_ids == ["Second"]
    assert (again["name"], [k.partition("@")[0] for k in again["metadata"]["keys"]]) == (
        "↳ 💬 guide.md · 1 unread",
        ["Second"],
    )


def test_reading_every_reply_marks_the_row_read(tmp_path, real_lemonaid) -> None:
    path = tmp_path / "guide.md"
    text = _write_a_reply(path, "# Guide\n", "First", "2026-12-01T00:01:00Z")

    doc, mine = parse.parse(text, "markdown"), identity.mine(config.load())
    notifications.mark_seen(path, doc, ["First"], mine)
    notifications.observe(path, doc, mine)

    assert _row(real_lemonaid, delivery.channel(path.resolve())) == {}


def test_a_row_never_shown_can_be_marked_read(tmp_path, real_lemonaid) -> None:
    lemonaid.read_row(str(real_lemonaid), delivery.channel(tmp_path / "never.md"))
