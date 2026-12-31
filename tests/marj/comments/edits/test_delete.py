import pytest

from marj.comments import edits, model, parse


def _two_threads() -> str:
    text = "x = 1\ny = 2\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 0, 5, author="Sam", body="q", comment_id="Root").edits,
    )
    at = text.index("y = 2")
    text = edits.apply(
        text,
        edits.add_comment(
            text, "python", at, at + 5, author="Sam", body="q2", comment_id="Other"
        ).edits,
    )
    text = edits.apply(
        text,
        edits.reply(text, "python", "Root", author="Lemon", body="a", comment_id="Answer").edits,
    )
    text = edits.apply(
        text,
        edits.reply(text, "python", "Answer", author="Sam", body="b", comment_id="Again").edits,
    )
    return edits.apply(text, [edits.resolve(text, "python", "Again", author="Sam")])


def test_deleting_a_first_comment_removes_its_thread_and_markers() -> None:
    text = _two_threads()

    result = edits.apply(text, edits.delete(text, "python", "Root"))

    doc = parse.parse(result, "python")
    assert [c.id for c in doc.comments] == ["Other"]
    assert doc.resolutions == ()
    assert {m.id for m in doc.markers} == {"Other"}
    assert not doc.errors


def test_deleting_a_reply_removes_it_and_its_replies_and_leaves_the_rest() -> None:
    text = _two_threads()

    result = edits.apply(text, edits.delete(text, "python", "Answer"))

    doc = parse.parse(result, "python")
    assert [c.id for c in doc.comments] == ["Root", "Other"]
    assert doc.resolutions == ()
    assert {m.id for m in doc.markers} == {"Root", "Other"}


def test_deleting_the_last_comment_gives_back_the_file_without_comments() -> None:
    text = "x = 1\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 0, 5, author="Sam", body="q", comment_id="Root").edits,
    )

    result = edits.apply(text, edits.delete(text, "python", "Root"))

    assert result == "x = 1\n"


def test_deleting_a_comment_that_is_not_there_is_refused() -> None:
    with pytest.raises(ValueError, match="no comment Nope"):
        edits.delete(_two_threads(), "python", "Nope")


def test_deleting_the_last_comment_leaves_the_rest_of_the_text_untouched() -> None:
    text = "x = 1\ny = 2\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 6, 11, author="Sam", body="q", comment_id="Root").edits,
    )

    planned = edits.delete(text, "python", "Root")

    assert edits.apply(text, planned) == "x = 1\ny = 2\n"
    assert all(e.start > 0 for e in planned)


def test_deleting_the_last_comment_refuses_a_section_with_a_line_it_cannot_read() -> None:
    text = "x = 1\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 0, 5, author="Sam", body="q", comment_id="Root").edits,
    )
    text += "# not a record\n"

    with pytest.raises(ValueError, match="isn't a record"):
        edits.delete(text, "python", "Root")


def test_deleting_a_thread_with_a_second_opening_marker_is_refused() -> None:
    text = _two_threads()
    text = text.replace("x = 1\n", "x = 1\n# [marj:Root]\n", 1)

    with pytest.raises(ValueError, match="more than one opening"):
        edits.delete(text, "python", "Root")


_ALEX = model.Signer(model.IdentityKey("relay", "u1"), "Alex")


def _alex_s_thread_and_another() -> str:
    text = "x = 1\ny = 2\n"
    text = edits.apply(
        text,
        edits.add_comment(
            text, "python", 0, 5, author="Alex", body="q", comment_id="Root", signer=_ALEX
        ).edits,
    )
    at = text.index("y = 2")
    return edits.apply(
        text,
        edits.add_comment(
            text, "python", at, at + 5, author="Sam", body="q2", comment_id="Other"
        ).edits,
    )


def test_deleting_a_signed_thread_removes_the_identity_records_no_comment_names() -> None:
    text = _alex_s_thread_and_another()

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    doc = parse.parse(after, "python")
    assert [c.id for c in doc.comments] == ["Other"]
    assert doc.identities == ()
    assert doc.errors == ()


def test_an_identity_a_delete_removed_under_a_new_comment_comes_back_with_its_signer_s_next() -> (
    None
):
    # Two copies of one file: one deletes Alex's thread while the other adds a comment as
    # Alex, which reuses the file's identity record. A sync applies both.
    text = _alex_s_thread_and_another()
    deleted = edits.delete(text, "python", "Root")
    added = edits.reply(
        text, "python", "Other", author="Alex", body="a", comment_id="New", signer=_ALEX
    )
    merged = edits.apply(text, [*deleted, *added.edits])
    merged_doc = parse.parse(merged, "python")

    healed = edits.apply(
        merged,
        edits.reply(
            merged, "python", "New", author="Alex", body="b", comment_id="Next", signer=_ALEX
        ).edits,
    )

    assert merged_doc.comment("New") is not None
    assert merged_doc.comment("New").who == _ALEX.key  # type: ignore[union-attr]
    assert merged_doc.identity(_ALEX.key) is None
    assert merged_doc.errors == ()
    assert parse.parse(healed, "python").identity(_ALEX.key) is not None


def test_deleting_the_last_comment_keeps_records_a_later_marj_wrote() -> None:
    text = "x = 1\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 0, 5, author="Sam", body="q", comment_id="Root").edits,
    )
    later = '{"kind": "poll", "title": "Lunch?"}'
    text += f"# {later}\n"

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    doc = parse.parse(after, "python")
    assert doc.comments == ()
    assert f"# {later}\n" in after
    assert after.startswith("x = 1\n")


@pytest.mark.parametrize(
    ("kind", "page", "opening"),
    [
        ("markdown", "One\n", "\n<!-- [marj:threads]\n"),
        ("html", "<p>One</p>", "<!--[marj:threads]\n"),
    ],
)
def test_deleting_the_last_comment_on_the_section_s_closing_line_keeps_the_closing(
    kind: model.FileKind, page: str, opening: str
) -> None:
    poll = '{"kind": "poll", "title": "Lunch?"}'
    comment = (
        '{"kind": "comment", "id": "k7q", "author": "a", "at": "2026-12-22T10:00:00Z", "body": "b"}'
    )
    text = f"<!--[marj:k7q]-->{page}{opening}{poll}\n{comment}-->\n"
    before = parse.parse(text, kind)

    after = edits.apply(text, edits.delete(text, kind, "k7q"))

    assert before.errors == ()
    assert after == f"{page}{opening}{poll}\n-->\n"
    assert parse.parse(after, kind).errors == ()


def test_deleting_the_last_signed_thread_gives_back_the_file_without_comments() -> None:
    text = "x = 1\ny = 2\n"
    signed = edits.apply(
        text,
        edits.add_comment(
            text, "python", 0, 5, author="Alex", body="q", comment_id="Root", signer=_ALEX
        ).edits,
    )

    after = edits.apply(signed, edits.delete(signed, "python", "Root"))

    assert after == text


def test_identity_records_stay_in_a_file_holding_records_a_later_marj_wrote() -> None:
    text = _alex_s_thread_and_another() + '# {"kind": "poll", "on": "Other"}\n'

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    assert [i.key for i in parse.parse(after, "python").identities] == [_ALEX.key]


def test_a_comment_a_later_marj_s_reply_answers_isnt_deleted() -> None:
    text = "x = 1\n"
    text = edits.apply(
        text,
        edits.add_comment(text, "python", 0, 5, author="Sam", body="q", comment_id="abc").edits,
    )
    text += '# {"kind": "comment", "v": 3, "id": "xyz", "re": "abc", "author": "Alex"}\n'

    with pytest.raises(ValueError, match="later marj"):
        edits.delete(text, "python", "abc")


def test_a_comment_no_later_record_names_is_still_deleted_beside_one() -> None:
    text = _alex_s_thread_and_another() + '# {"kind": "poll", "on": "Other"}\n'

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    assert [c.id for c in parse.parse(after, "python").comments] == ["Other"]


def test_an_identity_a_remaining_resolution_names_is_kept() -> None:
    text = _alex_s_thread_and_another()
    text = edits.apply(text, [edits.resolve(text, "python", "Other", author="Alex", signer=_ALEX)])

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    assert [i.key for i in parse.parse(after, "python").identities] == [_ALEX.key]


def test_deleting_a_thread_keeps_the_identity_record_of_someone_another_comment_mentions() -> None:
    text = _alex_s_thread_and_another().replace(
        '"body": "q2"', '"body": "@alex q2", "mentions": {"alex": "relay:u1", "x": 1}'
    )

    after = edits.apply(text, edits.delete(text, "python", "Root"))

    doc = parse.parse(after, "python")
    assert [c.id for c in doc.comments] == ["Other"]
    assert [i.key for i in doc.identities] == [_ALEX.key]
