import pytest

import kint

from .shared import CALEB, calebs_comment, message


@pytest.mark.parametrize(
    ("author", "expected"),
    [
        (kint.Author(name="Caleb", identity="relay:caleb"), True),
        # a key from a source the reader has decides, whatever the name
        (kint.Author(name="Caleb", identity="relay:another-caleb"), False),
        (kint.Author(name="Calvin", identity="relay:caleb"), True),
        # no key the reader could match, so the name decides
        (kint.Author(name="Caleb", identity="entra:c1"), True),
        (kint.Author(name="Caleb"), True),
        (kint.Author(name="Peter"), False),
        (kint.Author(name="AlertInk (Author)", identity="lemonaid:AlertInk.x"), False),
    ],
)
def test_is_readers(author: kint.Author, expected: bool) -> None:
    assert kint.is_readers(author, CALEB) is expected


def test_threads_taken_part_in_counts_only_the_readers_comments() -> None:
    in_document = [
        calebs_comment(thread="c01"),
        message(thread="c02"),
        message(kind="resolution", thread="c03", name="Caleb", identity="relay:caleb"),
    ]

    assert kint.threads_taken_part_in(in_document, CALEB) == {"c01"}


@pytest.mark.parametrize(
    ("concerning", "expected"),
    [
        (message(thread="c01"), ["takes_part"]),
        (message(thread="c02"), []),
        # any lemon is heard as a person is, in a thread the reader takes part in
        (
            message(thread="c01", name="Ghost (Author)", identity=None, by_lemon=True),
            ["takes_part"],
        ),
        # a reply in a resolved branch, as one written after the resolution
        (message(thread="c01", resolved=True), ["takes_part"]),
        (message(thread="c01", kind="resolution", resolved=True), ["takes_part"]),
        (message(thread="c01", name="Caleb", identity="relay:caleb"), []),
        (message(thread="c01", kind="resolution", name="Caleb", identity="relay:caleb"), []),
    ],
)
def test_reasons(concerning: kint.Message, expected: list[kint.Reason]) -> None:
    assert kint.reasons(concerning, CALEB, threads_reader_takes_part_in={"c01"}) == expected


def test_reasons_my_lemon_in_a_thread_the_reader_has_not_written_in() -> None:
    by_my_lemon = message(
        thread="c02", name="AlertInk (Author)", identity="lemonaid:AlertInk.x", by_lemon=True
    )

    result = kint.reasons(
        by_my_lemon,
        CALEB,
        threads_reader_takes_part_in={"c01"},
        is_my_lemon=lambda author: author.get("identity") == "lemonaid:AlertInk.x",
    )

    assert result == ["my_lemon"]


def test_reasons_my_lemon_needs_the_lemon_label() -> None:
    not_a_lemon = message(thread="c02", identity="lemonaid:AlertInk.x", by_lemon=False)

    result = kint.reasons(
        not_a_lemon, CALEB, threads_reader_takes_part_in={"c01"}, is_my_lemon=lambda _: True
    )

    assert result == []


@pytest.mark.parametrize(
    ("concerning", "expected"),
    [
        (message(thread="c02", mentions=["relay:caleb"]), ["mentioned"]),
        (message(thread="c02", mentions=["relay:sam", "relay:caleb"]), ["mentioned"]),
        (message(thread="c02", mentions=["relay:caleb"], resolved=True), ["mentioned"]),
        (message(thread="c01", mentions=["relay:caleb"]), ["takes_part", "mentioned"]),
        # someone else's lemon can mention the reader too
        (
            message(
                thread="c02",
                name="Ghost (Author)",
                identity="lemonaid:Ghost.x",
                by_lemon=True,
                mentions=["relay:caleb"],
            ),
            ["mentioned"],
        ),
        # their own mention of themselves, by key or by name
        (
            message(thread="c02", name="Caleb", identity="relay:caleb", mentions=["relay:caleb"]),
            [],
        ),
        (message(thread="c02", name="Caleb", identity=None, mentions=["relay:caleb"]), []),
        # someone else, and a name in place of a key
        (message(thread="c02", mentions=["relay:sam"]), []),
        (message(thread="c02", mentions=["Caleb"]), []),
        (message(thread="c02", mentions=[]), []),
    ],
)
def test_reasons_a_mention_in_any_thread_but_the_reader_s_own(
    concerning: kint.Message, expected: list[kint.Reason]
) -> None:
    assert kint.reasons(concerning, CALEB, threads_reader_takes_part_in={"c01"}) == expected
