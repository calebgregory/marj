import json
import os
import pathlib
import re
import typing as ty

import pytest
from peop.sources import given

from marj import config, identity
from marj.comments import model, notifications, parse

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
    assert unread_file() == f"## plan.md\n\n- [Peter](<{path.resolve()}:3#marj:p1>): yes\n"


def test_a_resolution_is_listed_on_its_comment_s_line_with_its_first_line(tmp_path) -> None:
    path = tmp_path / "plan.md"
    resolution = record(resolves="k7q", author="Peter", at="2026-12-16T11:00:00Z")

    _observe(path, note(CALEBS_ROOT, resolution))

    assert unread_file() == (
        f"## plan.md\n\n- [Peter](<{path.resolve()}:3#marj:k7q>) resolved: grams?\n"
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
    assert re.findall(r"#marj:(\w+)", unread_file()) == ["p3"]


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

    assert "[Peter](" in elsewhere.read_text()
    assert not (pathlib.Path(os.environ["MARJ_STATE_DIR"]) / "kint" / "unread.md").exists()


_HILLY: ty.Final = "lemonaid:HillyHad.review-comments"


def _hilly_s_thread(who: str = _HILLY) -> str:
    """A thread a lemon started, with an identity, which Caleb hasn't written in."""
    return note(
        record(kind="identity", key=who, name="HillyHad (Author)", at="2026-12-16T10:00:00Z"),
        record(
            id="k7q",
            author="HillyHad (Author)",
            who=who,
            by="lemon",
            at="2026-12-16T10:00:00Z",
            body="a note",
        ),
    )


@pytest.mark.parametrize("first_to_see_it", ["an editor", "a report"])
def test_your_own_lemon_s_comment_is_unread_in_any_thread_whoever_sees_it_first(
    tmp_path, first_to_see_it
) -> None:
    identity.remember_my_lemon(model.IdentityKey("lemonaid", "HillyHad.review-comments"))
    path, text = tmp_path / "plan.md", _hilly_s_thread()
    path.write_text(text)
    doc, mine = parse.parse(text, "markdown"), identity.mine(config.load())
    if first_to_see_it == "an editor":
        notifications.unread(path, doc, mine)

    result = notifications.observe(path, text, doc, mine)

    assert result == notifications.Unread(["k7q"], [])
    assert re.findall(r"#marj:(\w+)", unread_file()) == ["k7q"]


@pytest.mark.parametrize(
    "who", [_HILLY, "lemonaid:ShadyLamp.other-work"], ids=["unremembered", "another lemon"]
)
def test_a_lemon_not_remembered_as_yours_is_silent_outside_your_threads(tmp_path, who) -> None:
    if who != _HILLY:
        identity.remember_my_lemon(model.IdentityKey("lemonaid", "HillyHad.review-comments"))

    result = _observe(tmp_path / "plan.md", _hilly_s_thread(who))

    assert result == notifications.NOTHING_UNREAD


def _default_config_and_a_relay_login(tmp_path, monkeypatch) -> None:
    """Caleb set nothing in marj's config, and Obsidian gave marj his Relay login."""
    monkeypatch.setenv("MARJ_CONFIG", str(tmp_path / "none.toml"))
    identity.remember(given.from_json({"source": "relay", "id": "u123", "name": "Caleb Gregory"}))


def _peter_asks(handle: str, key: str, **fields: str) -> str:
    """A thread Peter started, which Caleb hasn't written in."""
    asked = {
        "kind": "comment",
        "id": "k7q",
        "author": "Peter",
        "who": "relay:u456",
        "at": "2026-12-16T10:00:00Z",
        "body": f"@{handle} is this still true?",
        "mentions": {handle: key},
    }
    return json.dumps(asked | fields)


@pytest.mark.parametrize("first_to_see_it", ["an editor", "a report"])
def test_a_mention_of_your_relay_identity_is_unread_with_the_default_config(
    tmp_path, monkeypatch, first_to_see_it
) -> None:
    _default_config_and_a_relay_login(tmp_path, monkeypatch)
    path, text = tmp_path / "plan.md", note(_peter_asks("caleb.gregory", "relay:u123"))
    if first_to_see_it == "an editor":
        notifications.unread(path, parse.parse(text, "markdown"), identity.mine(config.load()))

    result = _observe(path, text)

    assert result == notifications.Unread(["k7q"], [])
    assert "[Peter](" in unread_file() and "@caleb.gregory is this still true?" in unread_file()


def test_a_mention_in_a_resolved_thread_is_unread(tmp_path, monkeypatch) -> None:
    _default_config_and_a_relay_login(tmp_path, monkeypatch)
    resolved = record(
        kind="resolution",
        resolves="k7q",
        author="Peter",
        who="relay:u456",
        at="2026-12-16T11:00:00Z",
    )

    result = _observe(
        tmp_path / "plan.md", note(_peter_asks("caleb.gregory", "relay:u123"), resolved)
    )

    assert result == notifications.Unread(["k7q"], [])


@pytest.mark.parametrize(
    "asked",
    [
        _peter_asks("sam", "relay:u9"),
        _peter_asks("caleb.gregory", "relay:u123", author="Caleb Gregory", who="relay:u123"),
    ],
    ids=["someone else's", "your own"],
)
def test_a_mention_of_someone_else_or_by_yourself_is_silent(tmp_path, monkeypatch, asked) -> None:
    _default_config_and_a_relay_login(tmp_path, monkeypatch)

    result = _observe(tmp_path / "plan.md", note(asked))

    assert result == notifications.NOTHING_UNREAD


def test_a_bad_mention_doesn_t_silence_the_file(tmp_path, monkeypatch) -> None:
    _default_config_and_a_relay_login(tmp_path, monkeypatch)
    asked = json.loads(_peter_asks("caleb.gregory", "relay:u123"))
    asked["mentions"]["pat lee"] = 7

    result = _observe(tmp_path / "plan.md", note(json.dumps(asked)))

    assert result == notifications.Unread(["k7q"], [])
