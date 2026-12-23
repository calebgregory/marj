import itertools
import random
import string

import pytest

from marj.comments import model, parse
from marj.comments.edits import _write


def _doc_holding(ids: list[str]) -> model.Document:
    return model.Document(
        kind="markdown",
        markers=tuple(model.Marker(i, False, (0, 0)) for i in ids),
        anchors=(),
        comments=(),
        resolutions=(),
        errors=(),
        section=None,
        newline="\n",
    )


_EVERY_3_CHARACTER_ID = [
    "".join(chars) for chars in itertools.product(string.ascii_lowercase + string.digits, repeat=3)
]


def test_the_one_free_id_is_found_and_no_forbidden_id_is_picked() -> None:
    free = "k7q"
    taken = [i for i in _EVERY_3_CHARACTER_ID if i != free and i not in _write.forbidden_ids()]

    result = _write.new_id(_doc_holding(taken))

    assert result == free


def test_a_file_that_holds_every_3_character_id_gets_a_4_character_one() -> None:
    result = _write.new_id(_doc_holding(_EVERY_3_CHARACTER_ID))

    assert len(result) == 4 and result not in _write.forbidden_ids()


def test_an_id_taken_in_another_case_or_named_in_also_taken_is_not_picked() -> None:
    free = "k7q"
    taken = [i for i in _EVERY_3_CHARACTER_ID if i not in (free, "abc")]

    result = _write.new_id(_doc_holding([*taken, "K7Q"]), also_taken=["ABC"])

    assert len(result) == 4


def test_the_same_seed_and_file_give_the_same_id() -> None:
    doc = _doc_holding(["abc"])

    ids = {_write.new_id(doc, seed="caleb\n2026-12-11T16:00:00Z\n\nhi") for _ in range(5)}

    assert len(ids) == 1


def test_the_forbidden_list_holds_only_lowercase_ids_and_no_comment_lines() -> None:
    forbidden = _write.forbidden_ids()

    assert forbidden and all(i == i.lower() and i.isalnum() for i in forbidden)
    assert {"ass", "a55", "fck"} <= forbidden


def test_an_id_a_later_marj_s_record_uses_is_taken() -> None:
    text = (
        "# [marj:abc]\nx = 1\n\n# [marj:threads]\n"
        '# {"kind": "comment", "id": "abc", "author": "a", "at": "2026-12-22T10:00:00Z", "body": "b"}\n'
        '# {"kind": "comment", "v": 3, "id": "xyz", "re": "abc", "author": "Alex"}\n'
    )
    doc = parse.parse(text, "python")

    with pytest.raises(ValueError, match="already used"):
        _write.check_id_free(doc, "xyz")
    assert "xyz" in _write.taken_ids(doc)


def test_new_id_passes_over_an_id_a_later_marj_s_record_uses(monkeypatch) -> None:
    text = 'x = 1\n\n# [marj:threads]\n# {"kind": "poll", "v": 3, "id": "xyz"}\n'
    letters = iter("xyzabd")
    monkeypatch.setattr(random.SystemRandom, "choice", lambda self, alphabet: next(letters))

    result = _write.new_id(parse.parse(text, "python"))

    assert result == "abd"
