import json

from marj.comments import edits, model, parse

_MINE = json.dumps({"id": "abc", "author": "A", "at": "2026-12-11T16:00:00Z", "body": "mine"})
_THEIRS = json.dumps({"id": "abc", "author": "B", "at": "2026-12-11T16:00:30Z", "body": "theirs"})


def _record(comment_id: str, author: str, at: str, body: str, **fields: object) -> str:
    return json.dumps({"id": comment_id, **fields, "author": author, "at": at, "body": body})


def _md(body: str, *records: str) -> str:
    return f"{body}\n\n<!-- [marj:threads]\n" + "".join(f"{r}\n" for r in records) + "-->\n"


def _repaired(text: str, before: str, kind: str = "markdown") -> str:
    return edits.apply(text, edits.repair_duplicate_ids(text, kind, before))  # type: ignore[arg-type]


def test_the_later_comment_its_replies_and_its_anchor_get_a_new_id() -> None:
    our_reply = _record("r01", "A", "2026-12-11T16:01:00Z", "A's reply", re="abc")
    resolution = '{"resolves": "abc", "author": "A", "at": "2026-12-11T16:01:30Z"}'
    their_reply = _record("r02", "B", "2026-12-11T16:02:00Z", "B's reply", re="abc")
    before = _md("One <!--[marj:abc]-->a<!--[/marj:abc]--> two b.", _MINE, our_reply, resolution)
    # the other side's records came first in the merge, and their anchor too
    synced = _md(
        "One <!--[marj:abc]-->a<!--[/marj:abc]--> two <!--[marj:abc]-->b<!--[/marj:abc]-->.",
        _THEIRS,
        their_reply,
        _MINE,
        our_reply,
        resolution,
    )

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    new_id = next(c.id for c in doc.comments if c.body == "theirs")
    assert doc.errors == ()
    assert new_id != "abc"
    assert [(c.body, c.id, c.re) for c in doc.comments] == [
        ("theirs", new_id, None),
        ("B's reply", "r02", new_id),
        ("mine", "abc", None),
        ("A's reply", "r01", "abc"),
    ]
    assert [r.resolves for r in doc.resolutions] == ["abc"]
    assert {a.id: repaired[a.start : a.end] for a in doc.anchors} == {"abc": "a", new_id: "b"}


def test_a_later_comment_anchored_before_ours_keeps_its_own_text() -> None:
    before = _md("One a two <!--[marj:abc]-->b<!--[/marj:abc]-->.", _MINE)
    synced = _md(
        "One <!--[marj:abc]-->a<!--[/marj:abc]--> two <!--[marj:abc]-->b<!--[/marj:abc]-->.",
        _MINE,
        _THEIRS,
    )

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    new_id = next(c.id for c in doc.comments if c.body == "theirs")
    assert {a.id: repaired[a.start : a.end] for a in doc.anchors} == {"abc": "b", new_id: "a"}


def test_the_earlier_comment_keeps_the_id_even_when_it_is_theirs() -> None:
    earlier = _record("abc", "B", "2026-12-11T15:00:00Z", "earlier")
    before = _md("Text.", _MINE)
    synced = _md("Text.", _MINE, earlier)

    doc = parse.parse(_repaired(synced, before), "markdown")

    assert next(c.id for c in doc.comments if c.body == "earlier") == "abc"
    assert next(c.id for c in doc.comments if c.body == "mine") != "abc"


def test_every_copy_of_their_comment_gets_one_new_id_and_a_reply_after_a_copy_follows() -> None:
    their_reply = _record("r02", "B", "2026-12-11T16:02:00Z", "B's reply", re="abc")
    before = _md("Text.", _MINE)
    synced = _md("Text.", _MINE, _THEIRS, _THEIRS, their_reply)

    doc = parse.parse(_repaired(synced, before), "markdown")

    ids = [c.id for c in doc.comments]
    assert ids[0] == "abc" and ids[1] == ids[2] != "abc"
    assert doc.comments[3].re == ids[1]


def test_two_machines_repairing_the_same_text_write_the_same_ids() -> None:
    synced = _md("Text.", _MINE, _THEIRS)

    from_our_side = _repaired(synced, _md("Text.", _MINE))
    from_their_side = _repaired(synced, _md("Text.", _THEIRS))

    assert from_our_side == from_their_side != synced


def test_python_markers_and_records_are_repaired_and_crlf_is_kept() -> None:
    before = (
        f"# [marj:abc]\r\nx = 1\r\n# [/marj:abc]\r\ny = 2\r\n\r\n# [marj:threads]\r\n# {_MINE}\r\n"
    )
    synced = (
        "# [marj:abc]\r\nx = 1\r\n# [/marj:abc]\r\n"
        "# [marj:abc]\r\ny = 2\r\n# [/marj:abc]\r\n"
        f"\r\n# [marj:threads]\r\n# {_MINE}\r\n# {_THEIRS}\r\n"
    )

    planned = edits.repair_duplicate_ids(synced, "python", before)

    repaired = edits.apply(synced, planned)
    new_id = next(c.id for c in parse.parse(repaired, "python").comments if c.body == "theirs")
    assert f"# [marj:{new_id}]\r\ny = 2\r\n# [/marj:{new_id}]\r\n" in repaired
    assert all("\r" not in synced[e.start : e.end] and "\r" not in e.text for e in planned)


def test_ids_are_left_shared_when_the_evidence_can_t_tell_whose_is_whose() -> None:
    point_inside_a_range = _md(
        "<!--[marj:abc]-->One <!--[marj:abc]-->two<!--[/marj:abc]-->.", _MINE, _THEIRS
    )
    # the sync changed text inside our anchor, and theirs covers what ours covered
    text_changed_before = _md("First <!--[marj:abc]-->same<!--[/marj:abc]--> then same.", _MINE)
    text_changed = _md(
        "First <!--[marj:abc]-->changed<!--[/marj:abc]--> then <!--[marj:abc]-->same<!--[/marj:abc]-->.",
        _MINE,
        _THEIRS,
    )
    # the sync changed the prose just around ours, in a paragraph that repeats another
    prose = "We drop the whole Occurrence row when its {} is missing from the claim.\n\n"
    marked = "<!--[marj:abc]-->source<!--[/marj:abc]-->"
    prose_changed_before = _md(prose.format(marked) + prose.format("source"), _MINE)
    prose_changed = _md(
        prose.format(marked).replace("when its", "if its").replace("missing", "absent")
        + prose.format(marked),
        _MINE,
        _THEIRS,
    )
    our_reply = _record("r01", "A", "2026-12-11T16:01:00Z", "A's reply", re="abc")
    a_reply_that_names_another_comment = _record(
        "r01", "B", "2026-12-11T16:01:00Z", "B's reply", re="abc"
    )
    cases = [
        # before held no comment with the id: the file opened with it shared
        (_md("Text.", _MINE, _THEIRS), _md("Text.")),
        (point_inside_a_range, _md("<!--[marj:abc]-->One two.", _MINE)),
        (text_changed, text_changed_before),
        # the body changed, and theirs now stands where ours stood
        (
            _md(
                "<!--[marj:abc]-->zz<!--[/marj:abc]--> <!--[marj:abc]-->xx<!--[/marj:abc]-->.",
                _MINE,
                _THEIRS,
            ),
            _md("<!--[marj:abc]-->xx<!--[/marj:abc]--> yy.", _MINE),
        ),
        (prose_changed, prose_changed_before),
        # a reply with our reply's id but another author: we can't say whose it is
        (
            _md("Text.", _MINE, _THEIRS, a_reply_that_names_another_comment),
            _md("Text.", _MINE, our_reply),
        ),
        # only copies of one comment
        (_md("Text.", _MINE, _MINE), _md("Text.", _MINE)),
    ]

    planned = [edits.repair_duplicate_ids(text, "markdown", before) for text, before in cases]

    assert planned == [[], [], [], [], [], [], []]


def test_a_repair_that_would_leave_as_many_errors_is_not_made() -> None:
    # a reply that came with their comment, quoting more of a body than theirs holds
    long_mine = _record("abc", "A", "2026-12-11T16:00:00Z", "a much longer body of mine")
    their_reply = _record("r02", "B", "2026-12-11T16:02:00Z", "B", re="abc", span=[0, 20])
    synced = _md("Text.", long_mine, _THEIRS, their_reply)

    planned = edits.repair_duplicate_ids(synced, "markdown", _md("Text.", long_mine))

    assert planned == []


def test_our_reply_with_an_edited_body_stays_ours() -> None:
    our_reply = _record("r01", "A", "2026-12-11T16:01:00Z", "A's reply", re="abc")
    edited = _record("r01", "A", "2026-12-11T16:01:00Z", "A's reply, edited", re="abc")
    before = _md("Text.", _MINE, our_reply)
    synced = _md("Text.", _MINE, edited, _THEIRS)

    doc = parse.parse(_repaired(synced, before), "markdown")

    assert [(c.body, c.re) for c in doc.comments][1] == ("A's reply, edited", "abc")
    assert doc.errors == ()


def test_our_anchor_respelled_by_hand_is_still_ours() -> None:
    before = _md("One <!--[marj:abc]-->a<!--[/marj:abc]--> and b.", _MINE)
    synced = _md(
        "One <!-- [marj:abc] -->a<!--[/marj:abc]--> and <!--[marj:abc]-->b<!--[/marj:abc]-->.",
        _MINE,
        _THEIRS,
    )

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    new_id = next(c.id for c in doc.comments if c.body == "theirs")
    assert {a.id: repaired[a.start : a.end] for a in doc.anchors} == {"abc": "a", new_id: "b"}


def test_our_anchor_is_told_from_theirs_in_lines_alike_by_where_it_stood() -> None:
    line = "We drop the whole Occurrence row when its {} is missing.\n"
    plain, marked = line.format("source"), line.format("<!--[marj:abc]-->source<!--[/marj:abc]-->")
    before = _md(plain + marked + plain + plain, _MINE)
    synced = _md(plain + marked + marked + plain, _MINE, _THEIRS)

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    new_id = next(c.id for c in doc.comments if c.body == "theirs")
    assert [a.id for a in doc.anchors] == ["abc", new_id] and doc.errors == ()


def test_our_anchor_after_theirs_in_the_file_stays_ours() -> None:
    before = _md("One a and <!--[marj:abc]-->b<!--[/marj:abc]-->.", _MINE)
    synced = _md(
        "One <!--[marj:abc]-->a<!--[/marj:abc]--> and <!--[marj:abc]-->b<!--[/marj:abc]-->.",
        _MINE,
        _THEIRS,
    )

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    new_id = next(c.id for c in doc.comments if c.body == "theirs")
    assert {a.id: repaired[a.start : a.end] for a in doc.anchors} == {"abc": "b", new_id: "a"}


def test_ids_stay_shared_in_a_file_holding_records_a_later_marj_wrote() -> None:
    later = '{"kind": "comment", "v": 3, "id": "x01", "re": "abc", "author": "B"}'
    before = _md("One <!--[marj:abc]-->a<!--[/marj:abc]--> two b.", _MINE)
    synced = _md(
        "One <!--[marj:abc]-->a<!--[/marj:abc]--> two <!--[marj:abc]-->b<!--[/marj:abc]-->.",
        _THEIRS,
        later,
        _MINE,
    )

    assert edits.repair_duplicate_ids(synced, "markdown", before) == []


def test_resolutions_by_two_people_of_one_name_in_one_second_follow_their_own_comments() -> None:
    at = "2026-12-11T16:01:00Z"

    def resolution(who: str) -> str:
        return json.dumps(
            {"kind": "resolution", "resolves": "abc", "author": "Alex", "who": who, "at": at}
        )

    before = _md("One a two b.", _MINE, resolution("relay:1"))
    synced = _md("One a two b.", _MINE, resolution("relay:1"), _THEIRS, resolution("relay:2"))

    repaired = _repaired(synced, before)

    doc = parse.parse(repaired, "markdown")
    theirs = next(c.id for c in doc.comments if c.body == "theirs")
    assert theirs != "abc"
    assert {r.who: r.resolves for r in doc.resolutions} == {
        model.IdentityKey("relay", "1"): "abc",
        model.IdentityKey("relay", "2"): theirs,
    }


def _theirs_mentioning(mentions: dict[str, str]) -> str:
    return _record("abc", "B", "2026-12-11T16:00:30Z", "@sam @pat", mentions=mentions)


def test_copies_of_their_comment_are_told_apart_by_whom_they_mention() -> None:
    before = _md("Text.", _MINE)
    theirs = _theirs_mentioning({"sam": "relay:u1", "pat": "relay:u2"})
    in_another_order = _theirs_mentioning({"pat": "relay:u2", "sam": "relay:u1"})
    another_sam = _theirs_mentioning({"sam": "relay:u9", "pat": "relay:u2"})
    ambiguous = _md("Text.", _MINE, theirs, another_sam)

    copies = parse.parse(
        _repaired(_md("Text.", _MINE, theirs, in_another_order), before), "markdown"
    )

    mine, *renamed = [c.id for c in copies.comments]
    assert mine == "abc" and len(renamed) == 2 and len(set(renamed)) == 1 and "abc" not in renamed
    assert _repaired(ambiguous, before) == ambiguous


def test_a_repaired_comment_keeps_its_mentions_as_written_the_ignored_ones_too() -> None:
    mentions = {"sam": "relay:u1", "pat lee": "relay:u2", "x": 1}
    theirs = _record("abc", "B", "2026-12-11T16:00:30Z", "@sam", mentions=mentions)

    repaired = _repaired(_md("Text.", _MINE, theirs), _md("Text.", _MINE))

    [line] = [line for line in repaired.splitlines() if "@sam" in line]
    assert json.loads(line)["id"] != "abc"
    assert json.loads(line)["mentions"] == mentions
