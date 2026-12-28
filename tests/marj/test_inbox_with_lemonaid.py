"""marj's rows in lemonaid's inbox, through kint, configured exactly as docs/marj.md says, against
the real `lemonaid inbox` commands with an inbox of the test's own."""

import json
import os
import subprocess

import pytest
from kint import delivery

from marj import config, identity
from marj.comments import edits, notifications, parse

from .conftest import lemonaid_deliveries_from_the_docs


def _row(command, channel: str) -> dict:
    listed = subprocess.run([command, "inbox", "list", "--json"], capture_output=True, text=True)
    return next((r for r in json.loads(listed.stdout) if r["channel"] == channel), {})


@pytest.fixture
def docs_config(tmp_path, monkeypatch, real_lemonaid) -> None:
    """The reader is Caleb, and marj delivers as the docs say, to the real lemonaid."""
    settings = tmp_path / "marj.toml"
    settings.write_text(
        'author = "Caleb"\n[identity]\nprefer = ["config"]\n\n'
        + lemonaid_deliveries_from_the_docs(str(real_lemonaid))
    )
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
    notifications.observe(path, text, parse.parse(text, "markdown"), identity.mine(config.load()))
    return text


def test_a_lemon_s_reply_shows_a_row_and_the_unread_file_lists_it(
    tmp_path, real_lemonaid, docs_config
) -> None:
    path = tmp_path / "guide.md"

    _write_a_reply(path, "# Guide\n", "First", "2026-12-01T00:01:00Z")

    shown = _row(real_lemonaid, delivery.channel(path.resolve()))
    assert {k: shown[k] for k in ("name", "message", "status")} == {
        "name": "↳ 💬 guide.md · 1 unread",
        "message": "A (Author): one",
        "status": "unread",
    }
    assert shown["metadata"] == {
        "opener": "editor",
        "path": str(path.resolve()),
        "open_uri": path.resolve().as_uri(),
        "hide_when_read": True,
        "under": "",
    }
    unread_file = os.path.join(os.environ["MARJ_STATE_DIR"], "kint", "unread.md")
    with open(unread_file) as listed:
        assert listed.read() == (
            f"## guide.md\n\n- [A (Author)](<{path.resolve()}:1#marj:First>): one\n"
        )


def test_a_dismissed_row_reads_nothing_and_comes_back_with_the_next_reply(
    tmp_path, real_lemonaid, docs_config
) -> None:
    path = tmp_path / "guide.md"
    row = delivery.channel(path.resolve())
    text = _write_a_reply(path, "# Guide\n", "First", "2026-12-01T00:01:00Z")
    subprocess.run(
        [real_lemonaid, "inbox", "read", "--channel", row], check=True, capture_output=True
    )

    text = _write_a_reply(path, text, "Second", "2026-12-01T00:02:00Z")

    again = _row(real_lemonaid, row)
    unread = notifications.unread(path, parse.parse(text, "markdown"), identity.mine(config.load()))
    assert unread is not None and unread.comment_ids == ["First", "Second"]
    assert (again["name"], again["status"]) == ("↳ 💬 guide.md · 2 unread", "unread")


def test_reading_every_reply_marks_the_row_read(tmp_path, real_lemonaid, docs_config) -> None:
    path = tmp_path / "guide.md"
    text = _write_a_reply(path, "# Guide\n", "First", "2026-12-01T00:01:00Z")

    doc, mine = parse.parse(text, "markdown"), identity.mine(config.load())
    notifications.mark_seen(path, doc, ["First"], mine)
    notifications.observe(path, text, doc, mine)

    assert _row(real_lemonaid, delivery.channel(path.resolve())).get("status") in (None, "read")
