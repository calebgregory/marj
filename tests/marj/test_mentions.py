import time
import typing as ty

import peop
import pytest

from marj import config, identity, mentions

_CALEB = {"id": "u123", "name": "Caleb Gregory", "handle": "caleb.gregory", "email": "c@x.com"}
_SAM = {"id": "u9", "name": "Sam Lee", "handle": "sam", "email": "sam@x.com"}
_SAM_LEE = {"id": "u8", "name": "Sam L. Lee", "handle": "sam.lee"}
_OBRIEN = {"id": "u7", "name": "Pat O'Brien", "handle": "o'brien"}

_WITH_RELAY: ty.Final = config.Config(identity_prefer=("relay", "config", "system"))


@pytest.fixture(autouse=True)
def _everyone_in_relay() -> None:
    identity.remember_everyone("relay", [_CALEB, _SAM, _SAM_LEE, _OBRIEN])


def _named(body: str, settings: config.Config = _WITH_RELAY) -> dict[str, str]:
    """The key each handle in *body* names, in a person's comment."""
    found = mentions.mentions_in(body, settings, None, by_lemon=False)
    return {handle: who.key.text() for handle, who in found.by_handle.items() if who.key}


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("@caleb.gregory is this still true?", {"caleb.gregory": "relay:u123"}),
        ("ask @sam.", {"sam": "relay:u9"}),
        ("ask @sam.lee.", {"sam.lee": "relay:u8"}),
        ("(@sam, @caleb.gregory)", {"sam": "relay:u9", "caleb.gregory": "relay:u123"}),
        ("**@sam**: *@sam.lee*", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("@sam/@sam.lee", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("@sam...", {"sam": "relay:u9"}),
        (
            "[a](https://x/a(b)?q=@x), @sam and [b](c) @sam.lee",
            {"sam": "relay:u9", "sam.lee": "relay:u8"},
        ),
        (
            "so @sam, or [@sam.lee](https://example.com)",
            {"sam": "relay:u9", "sam.lee": "relay:u8"},
        ),
        ("ask @sam.'", {"sam": "relay:u9"}),
        ("O\u2019Brien is @O\u2019Brien\u2019s", {"O\u2019Brien": "relay:u7"}),
        ("@sam's draft and @o'brien's", {"sam": "relay:u9", "o'brien": "relay:u7"}),
        ("@sam\u2019s draft\u2014@sam.lee\u2014too", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("@Sam, and again @sam", {"Sam": "relay:u9"}),
        ("first\n@sam\n", {"sam": "relay:u9"}),
        ("> [x](\n> notes?q=@sam) @sam.lee", {"sam.lee": "relay:u8"}),
        ("- @sam\n\n| a |\n|---|\n| @sam.lee |", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("<div>\n@sam\n</div>", {"sam": "relay:u9"}),
        ("<code>@x</code> @sam <i>@sam.lee</i>", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("the <code> element, @sam", {"sam": "relay:u9"}),
        ("<div>&#64;sam &#x40;sam &commat;sam @sam.lee</div>", {"sam.lee": "relay:u8"}),
        ("&#64;sam &commat;sam <b>&#x40;sam</b> @sam.lee", {"sam.lee": "relay:u8"}),
        ("<div>\n@o&#39;brien &amp; @sam</div>", {"o'brien": "relay:u7", "sam": "relay:u9"}),
        ("a < b, @sam, c > d & @sam.lee", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
        ("[x]( notes ) @sam\n[r]: notes @sam.lee", {"sam": "relay:u9", "sam.lee": "relay:u8"}),
    ],
)
def test_a_handle_is_found_where_prose_ends_it(body: str, expected: dict[str, str]) -> None:
    assert _named(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "`@sam` is a decorator",
        "```\n@sam\n```",
        "    @sam",
        "write to pat@sam",
        "write to foo_@sam.lee or a.b-@sam",
        "so...@sam",
        "[a link](https://example.com/?q=@sam)",
        "[a link](notes/x?q=@sam) and <https://example.com/a,@sam>",
        "https://example.com/@sam",
        "npm's @sam/node",
        "[a link](https://x/a(b)?q=@sam) and https://x/a(b)?q=@sam",
        "[a link](<notes/a b?q=@sam>) and [another](a\\)b?q=@sam)",
        "[x]( notes?q=@sam )",
        "[x][r]\n\n[r]: notes?q=@sam\n[s]:\n  <a b?q=@sam>",
        "[x][r]\n\n- [r]: notes?q=@sam\n",
        "[x][r]\n\n1. [r]: notes?q=@sam\n",
        "[x][a\\]b]\n\n[a\\]b]: notes?q=@sam",
        "![@sam](notes.png) <b title='@sam'>x</b> <!-- @sam -->",
        "<div title='@sam'>\nx\n</div>",
        "&#64;sam",
        "<code>@sam</code> and <pre>@sam</pre>",
        "<pre>\n@sam\n</pre>",
        '<script>let x = "@sam";</script>',
        "<script>\n@sam",
        '<div title="a > @sam">x</div> and <b title="a > @sam">x</b>',
        "@+ and @_",
        r"not \@sam",
        "@ sam",
        "@...",
    ],
)
def test_what_isn_t_a_handle_mentions_nobody_and_warns_of_nothing(body: str) -> None:
    assert mentions.mentions_in(body, _WITH_RELAY, None, by_lemon=False) == mentions.NOBODY


def test_part_of_someone_s_handle_doesn_t_name_them() -> None:
    result = mentions.mentions_in("@sam.roe and @caleb", _WITH_RELAY, None, by_lemon=False)

    assert result.by_handle == {}
    assert result.unmatched == [
        "@sam.roe mentions nobody: marj knows no one by that handle",
        "@caleb mentions nobody: marj knows no one by that handle",
    ]


@pytest.mark.parametrize("body", ["@sam_", "@o'Brian", "@sam-lee", "@sam+x", "@sam_."])
def test_a_shorter_handle_is_never_guessed(body: str) -> None:
    result = mentions.mentions_in(body, _WITH_RELAY, None, by_lemon=False)

    assert result.by_handle == {} and len(result.unmatched) == 1


def test_the_whole_handle_wins_over_a_shorter_one() -> None:
    identity.remember_everyone(
        "relay",
        [
            _SAM,
            {"id": "u5", "name": "S", "handle": "sam_"},
            {"id": "u6", "name": "T", "handle": "sam-"},
        ],
    )

    assert _named("@sam_. and @sam- and @sam") == {
        "sam_": "relay:u5",
        "sam-": "relay:u6",
        "sam": "relay:u9",
    }


def test_a_handle_two_people_have_mentions_neither_and_says_who() -> None:
    identity.remember_everyone("slack", [{"id": "s1", "name": "Sam Roe", "handle": "sam"}])
    settings = config.Config(identity_prefer=("relay", "slack"))

    result = mentions.mentions_in("@sam", settings, None, by_lemon=False)

    assert result == mentions.Mentions(
        {}, ["@sam mentions nobody, since it could be Sam Lee (sam@x.com) and Sam Roe"]
    )


def test_a_file_mentions_people_only_where_its_folder_lists_their_source(tmp_path) -> None:
    vault = (tmp_path / "notes").resolve()
    settings = config.Config(identity_roots=(config.IdentityRoot(vault, ("relay",)),))

    in_vault = mentions.mentions_in("@sam", settings, vault / "plan.md", by_lemon=False)
    in_code = mentions.mentions_in(
        "@sam uses @dataclass", settings, tmp_path / "code.py", by_lemon=False
    )

    assert in_vault.by_handle.keys() == {"sam"} and in_vault.unmatched == []
    assert in_code == mentions.Mentions(
        {},
        ["@sam mentions nobody here: [identity] in marj's config doesn't list relay for this file"],
    )


def test_a_lemon_mentions_people_unless_the_config_says_not() -> None:
    off = config.Config(identity_prefer=("relay",), mentions_by_lemons=False)

    by_default = mentions.mentions_in("@sam", _WITH_RELAY, None, by_lemon=True)
    lemon_s = mentions.mentions_in("@sam", off, None, by_lemon=True)
    person_s = mentions.mentions_in("@sam", off, None, by_lemon=False)

    assert by_default.by_handle["sam"].key == peop.IdentityKey("relay", "u9")
    assert lemon_s == mentions.Mentions({}, ["@sam isn't mentioned: [mentions] by_lemons is off"])
    assert person_s == by_default


@pytest.mark.parametrize(
    "filler",
    [
        "x" * 1_000_000,
        "x." * 500_000,
        "@x " * 2_000,
        "https://x/" * 100_000,
        "https://x/?q=@sam " * 20_000,
        "[a](b?q=@sam) `@sam` " * 5_000,
        "](" * 100_000,
        "[a" * 50_000,
        "<div>\n" + "<a" * 50_000 + "-->\n<!--" * 20_000 + "-->\n</div>\n\n",
        "<code>" * 20_000 + "</pre>" * 20_000,
        "<div>\n" + "&amp;&" * 50_000 + "\n</div>\n\n",
        "\n[a]:" * 50_000,
        "@x" + "." * 300_000,
    ],
    ids=[
        "a word",
        "dots",
        "handles",
        "a URL",
        "URLs",
        "links and code",
        "targets",
        "labels",
        "tags",
        "elements",
        "references",
        "definitions",
        "endings",
    ],
)
def test_a_long_comment_is_searched_in_good_time(filler: str) -> None:
    started = time.monotonic()

    result = mentions.mentions_in(f"{filler} @sam", _WITH_RELAY, None, by_lemon=False)

    assert "sam" in result.by_handle
    assert time.monotonic() - started < 5.0


def _offered(before: str, after: str = "", settings: config.Config = _WITH_RELAY) -> list[str]:
    return [each.handle for each in mentions.offer(before, after, settings, None).people]


@pytest.mark.parametrize(
    ("before", "expected"),
    [
        ("ask @s", ["sam.lee", "sam"]),
        ("ask @SAM.", ["sam.lee"]),
        ("@greg", ["caleb.gregory"]),  # a word of the handle, or of the name
        ("@lee", ["sam.lee", "sam"]),
        ("@o\u2019b", ["o'brien"]),
        ("(@cal", ["caleb.gregory"]),
        ("@sam/@cal", ["caleb.gregory"]),
        ("@cale.g", []),
        ("@zed", []),
    ],
)
def test_people_are_offered_by_the_start_of_a_handle_or_a_name(
    before: str, expected: list[str]
) -> None:
    assert _offered(before) == expected


def test_an_offer_says_what_was_typed_and_who_each_is() -> None:
    result = mentions.offer("hi @Cal", ", ok?", _WITH_RELAY, None)

    assert result == mentions.Offer(
        "Cal", [mentions.Offered("caleb.gregory", "Caleb Gregory", shared=False)]
    )


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("@", ""),
        ("hello", ""),
        ("@sam and", ""),
        ("pat@s", ""),
        ("example.com/@s", ""),
        ("https://example.com/?q=@s", ""),
        ("`@s", "`"),
        ("```\n@s", "\n```"),
        ("[x](notes?q=@s", ")"),
        ("\\\\@s", ""),
        ("@o&#39;b", ""),
        ("@s&#57344; @", ""),
        ("@s&#99;ursor `@s", "`"),
        ("@s", "/node"),
    ],
)
def test_nobody_is_offered_where_no_mention_is_being_typed(before: str, after: str) -> None:
    assert mentions.offer(before, after, _WITH_RELAY, None) == mentions.NO_OFFER


def test_people_are_offered_only_where_the_folder_lists_their_source(tmp_path) -> None:
    vault = (tmp_path / "notes").resolve()
    settings = config.Config(identity_roots=(config.IdentityRoot(vault, ("relay",)),))

    in_vault = mentions.offer("@sam", "", settings, vault / "plan.md")
    in_code = mentions.offer("@sam", "", settings, tmp_path / "code.py")

    assert [each.handle for each in in_vault.people] == ["sam", "sam.lee"]
    assert in_code.people == []


def test_a_handle_two_people_share_is_offered_for_both_and_says_so() -> None:
    identity.remember_everyone("slack", [{"id": "s1", "name": "Sam Roe", "handle": "sam"}])
    settings = config.Config(identity_prefer=("relay", "slack"))

    result = mentions.offer("@sam", "", settings, None)

    assert [(each.name, each.shared) for each in result.people] == [
        ("Sam Lee", True),
        ("Sam Roe", True),
        ("Sam L. Lee", False),
    ]


def test_a_long_list_is_cut_short() -> None:
    everyone = [{"id": f"u{n}", "name": f"Sam {n}", "handle": f"sam{n}"} for n in range(300)]
    identity.remember_everyone("relay", everyone)

    assert len(_offered("@sam")) == 50
    assert _offered("@sam299") == ["sam299"]


@pytest.mark.parametrize(
    ("before", "after", "expected"),
    [
        ("@s", "", ["sam.lee", "sam"]),
        ("@s", ".", ["sam.lee", "sam"]),
        ("@s", "'s draft", ["sam.lee", "sam"]),
        ("@s", "/@pat", ["sam.lee", "sam"]),
        ("@sam", " and", ["sam", "sam.lee"]),
        ("@s", ".lee", []),  # `sam` would become `sam.lee`, who is someone else
        ("@s", "am", []),
        ("@s", "_", []),
        ("@sam", ".le", []),
    ],
)
def test_everyone_offered_is_whom_the_comment_mentions_once_picked(
    before: str, after: str, expected: list[str]
) -> None:
    offered = mentions.offer(before, after, _WITH_RELAY, None)

    assert [each.handle for each in offered.people] == expected
    for person in offered.people:
        picked = f"{before.removesuffix(offered.typed)}{person.handle}{after}"
        found = mentions.mentions_in(picked, _WITH_RELAY, None, by_lemon=False)
        assert found.by_handle[person.handle].name == person.name


def test_an_offer_in_a_long_comment_comes_in_good_time() -> None:
    started = time.monotonic()

    offered = _offered(f"cursor{'x' * 1_000_000} {'@x ' * 5_000}@s", " @sam" * 5_000)

    assert offered == ["sam.lee", "sam"]
    assert time.monotonic() - started < 5.0
