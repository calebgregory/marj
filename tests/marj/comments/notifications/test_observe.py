import os
import pathlib

from marj import config, identity
from marj.comments import notifications, parse

from .shared import CALEBS_ROOT, note, peters_reply, record, unread_file


def _observe(path: pathlib.Path, text: str) -> notifications.Unread | None:
    path.write_text(text)
    return notifications.observe(
        path, text, parse.parse(text, "markdown"), identity.mine(config.load())
    )


def test_by_default_the_unread_file_in_marj_s_state_links_each_unread_comment_to_its_line(
    tmp_path,
) -> None:
    path = tmp_path / "plan.md"

    result = _observe(path, note(CALEBS_ROOT, peters_reply("p1")))

    assert result == notifications.Unread(["p1"], [])
    assert unread_file() == f"## plan.md\n\n- [plan.md:3](<{path.resolve()}:3>) Peter: yes\n"


def test_a_resolution_is_listed_on_its_comment_s_line_with_its_first_line(tmp_path) -> None:
    path = tmp_path / "plan.md"
    resolution = record(resolves="k7q", author="Peter", at="2026-12-16T11:00:00Z")

    _observe(path, note(CALEBS_ROOT, resolution))

    assert unread_file() == (
        f"## plan.md\n\n- [plan.md:3](<{path.resolve()}:3>) Peter resolved: grams?\n"
    )


def test_replying_reads_the_comments_above_the_reply_in_its_branch_and_no_others(
    tmp_path,
) -> None:
    path = tmp_path / "plan.md"
    above = peters_reply("p1")
    above_that = peters_reply("p2", re="p1", at="2026-12-16T10:02:00Z")
    other_branch = peters_reply("p3", at="2026-12-16T10:03:00Z")
    calebs_answer = record(id="c2", re="p2", author="Caleb", at="2026-12-16T10:04:00Z", body="ok")

    result = _observe(path, note(CALEBS_ROOT, above, above_that, other_branch, calebs_answer))

    assert result == notifications.Unread(["p3"], [])
    assert "p3" not in unread_file() and unread_file().count("Peter: yes") == 1


def test_with_notifications_off_nothing_is_unread_and_nothing_delivered(
    tmp_path, monkeypatch
) -> None:
    settings = tmp_path / "off.toml"
    settings.write_text('author = "Caleb"\n[notifications]\nenabled = false\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))

    result = _observe(tmp_path / "plan.md", note(CALEBS_ROOT, peters_reply("p1")))

    assert result == notifications.NOTHING_UNREAD
    assert not (pathlib.Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "unread.md").exists()


def test_configured_deliveries_replace_the_unread_file(tmp_path, monkeypatch) -> None:
    elsewhere = tmp_path / "elsewhere.md"
    settings = tmp_path / "configured.toml"
    settings.write_text(
        f'author = "Caleb"\n[[notifications.deliveries]]\nunread_file = "{elsewhere}"\n'
    )
    monkeypatch.setenv("MARJ_CONFIG", str(settings))

    _observe(tmp_path / "plan.md", note(CALEBS_ROOT, peters_reply("p1")))

    assert "Peter: yes" in elsewhere.read_text()
    assert not (pathlib.Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "unread.md").exists()
