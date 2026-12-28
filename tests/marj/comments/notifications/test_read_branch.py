from marj import config, identity
from marj.comments import notifications, parse

from .shared import CALEBS_ROOT, note, peters_reply, record


def test_resolving_reads_the_branch_as_the_text_held_it_and_a_reply_synced_in_later_stays_unread(
    tmp_path,
) -> None:
    """The later reply was written before the resolution, but the reader never saw it."""
    path = tmp_path / "plan.md"
    seen = note(CALEBS_ROOT, peters_reply("p1"))
    resolution = record(resolves="k7q", author="Caleb", at="2026-12-16T11:00:00Z")
    synced_in = note(
        CALEBS_ROOT,
        peters_reply("p1"),
        peters_reply("p2", re="p1", at="2026-12-16T10:30:00Z"),
        resolution,
    )
    mine = identity.mine(config.load())

    notifications.read_branch(path, parse.parse(seen, "markdown"), "k7q", mine)

    unread = notifications.unread(path, parse.parse(synced_in, "markdown"), mine)
    assert unread == notifications.Unread(["p2"], [])


def test_resolving_a_reply_leaves_the_comments_above_it_and_beside_it_unread(tmp_path) -> None:
    path = tmp_path / "plan.md"
    text = note(CALEBS_ROOT, peters_reply("p1"), peters_reply("p2", at="2026-12-16T10:02:00Z"))
    doc, mine = parse.parse(text, "markdown"), identity.mine(config.load())

    notifications.read_branch(path, doc, "p1", mine)

    assert notifications.unread(path, doc, mine) == notifications.Unread(["p2"], [])
