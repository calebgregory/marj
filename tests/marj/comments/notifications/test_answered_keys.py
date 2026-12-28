from marj import config, identity
from marj.comments import messages, notifications, parse

from .shared import CALEBS_ROOT, note, peters_reply, record


def test_a_reply_answers_the_comments_above_it_in_its_branch_and_no_others() -> None:
    above_that = peters_reply("p1")
    above = peters_reply("p2", re="p1", at="2026-12-16T10:02:00Z")
    other_branch = peters_reply("p3", at="2026-12-16T10:03:00Z")
    calebs_answer = record(id="c2", re="p2", author="Caleb", at="2026-12-16T10:04:00Z", body="ok")
    doc = parse.parse(note(CALEBS_ROOT, above_that, above, other_branch, calebs_answer), "markdown")
    the_reader = notifications.reader(identity.mine(config.load()))

    result = notifications._answered_keys(doc, messages.messages(doc), the_reader)

    assert result == {
        messages.key("p2", "2026-12-16T10:02:00Z"),
        messages.key("p1", "2026-12-16T10:01:00Z"),
        messages.key("k7q", "2026-12-16T10:00:00Z"),
    }


def test_someone_else_s_reply_answers_nothing_for_the_reader() -> None:
    peters_answer = peters_reply("p1")
    doc = parse.parse(note(CALEBS_ROOT, peters_answer), "markdown")
    the_reader = notifications.reader(identity.mine(config.load()))

    assert notifications._answered_keys(doc, messages.messages(doc), the_reader) == set()
