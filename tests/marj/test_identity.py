import getpass
import pathlib

import peop
import pytest
from peop.sources import given

from marj import config, identity
from marj.comments import model

_RELAY = {"source": "relay", "id": "u123", "name": "Caleb Gregory", "email": "caleb@example.com"}


def test_by_default_the_config_author_signs_then_the_login_name() -> None:
    with_author = identity.signing(config.Config(author="Caleb G"))
    without = identity.signing(config.Config())

    assert with_author == peop.Identity("Caleb G")
    assert without == peop.Identity(getpass.getuser())


def test_a_remembered_relay_identity_signs_only_when_the_order_lists_relay() -> None:
    identity.remember(given.from_json(_RELAY))
    listed = config.Config(author="Caleb G", identity_prefer=("relay", "config", "system"))

    result = identity.signing(listed)

    assert result == peop.Identity(
        "Caleb Gregory", peop.IdentityKey("relay", "u123"), "caleb@example.com"
    )
    assert identity.signing(config.Config(author="Caleb G")) == peop.Identity("Caleb G")


def test_a_source_listed_but_never_given_falls_to_the_next() -> None:
    settings = config.Config(author="Caleb G", identity_prefer=("relay", "config"))

    result = identity.signing(settings)

    assert result == peop.Identity("Caleb G")


def test_an_identity_with_a_key_signs_by_it_and_one_without_doesnt() -> None:
    relay = given.from_json(_RELAY)

    assert model.signer(relay) == model.Signer(
        peop.IdentityKey("relay", "u123"), "Caleb Gregory", "caleb@example.com"
    )
    assert model.signer(peop.Identity("Caleb G")) is None


def test_mine_holds_every_name_and_identity_key_the_person_may_sign_with() -> None:
    identity.remember(given.from_json(_RELAY))

    result = identity.mine(config.Config(author="Caleb G", identity_prefer=("relay", "config")))

    assert result == {
        "Caleb Gregory",
        peop.IdentityKey("relay", "u123"),
        "Caleb G",
        getpass.getuser(),
    }


def test_a_lemon_s_identity_is_never_mine_even_when_one_is_stored_and_listed() -> None:
    stored = identity._directory() / "lemonaid.json"
    stored.parent.mkdir(parents=True)
    stored.write_text(
        '{"source": "lemonaid", "name": "HillyHad (Author)", "id": "HillyHad.review"}'
    )
    settings = config.Config(author="Caleb G", identity_prefer=("lemonaid", "config"))

    assert identity.mine(settings) == {"Caleb G", getpass.getuser()}
    assert identity.signing(settings) == peop.Identity("Caleb G")


def test_a_stored_relay_login_makes_a_colleague_s_reply_in_my_thread_unread(tmp_path) -> None:
    from marj.comments import notifications, parse

    identity.remember(given.from_json(_RELAY))
    settings = config.Config(identity_prefer=("relay", "config", "system"))
    note = (
        "# [marj:Root]\nx = 1\n\n# [marj:threads]\n"
        '# {"kind": "identity", "key": "relay:u123", "name": "Caleb Gregory", "at": "2026-12-22T10:00:00Z"}\n'
        '# {"kind": "comment", "id": "Root", "author": "Caleb Gregory", "who": "relay:u123", "at": "2026-12-22T10:00:00Z", "body": "q"}\n'
        '# {"kind": "identity", "key": "relay:u9", "name": "Peter", "at": "2026-12-22T10:01:00Z"}\n'
        '# {"kind": "comment", "id": "Ans", "re": "Root", "author": "Peter", "who": "relay:u9", "at": "2026-12-22T10:01:00Z", "body": "a"}\n'
    )

    result = notifications.observe(
        tmp_path / "note.py", note, parse.parse(note, "python"), identity.mine(settings)
    )

    assert result.comment_ids == ["Ans"]


def test_an_identity_no_order_lists_is_mine_though_it_never_signs() -> None:
    identity.remember(given.from_json(_RELAY))
    settings = config.Config(author="Caleb G")

    assert identity.mine(settings) == {
        "Caleb Gregory",
        peop.IdentityKey("relay", "u123"),
        "Caleb G",
        getpass.getuser(),
    }
    assert identity.signing(settings) == peop.Identity("Caleb G")


def test_relay_signs_only_in_the_folders_whose_root_lists_it(tmp_path) -> None:
    identity.remember(given.from_json(_RELAY))
    settings = config.Config(
        author="Caleb G",
        identity_roots=(config.IdentityRoot((tmp_path / "notes").resolve(), ("relay", "config")),),
    )

    in_vault = identity.signing(settings, tmp_path / "notes" / "plan.md")
    in_code = identity.signing(settings, tmp_path / "public-repo" / "code.py")

    assert in_vault.key == peop.IdentityKey("relay", "u123")
    assert in_code == peop.Identity("Caleb G")


def test_my_relay_comments_are_mine_from_any_folder() -> None:
    identity.remember(given.from_json(_RELAY))
    settings = config.Config(
        identity_roots=(config.IdentityRoot(pathlib.Path("/vault"), ("relay",)),)
    )

    result = identity.mine(settings)

    assert peop.IdentityKey("relay", "u123") in result


@pytest.mark.parametrize(
    ("author", "prefer", "name", "signs"),
    [
        ("Caleb G", ("config", "system"), "Web Caleb", "Caleb G"),
        (None, ("config", "system"), "Web Caleb", "Web Caleb"),
        (None, ("relay", "config"), "Web Caleb", "Web Caleb"),
        ("Caleb G", ("system", "config"), "Web Caleb", "Web Caleb"),
        (None, ("config", "system"), "", getpass.getuser()),
    ],
)
def test_the_name_lemonaid_has_signs_only_in_place_of_the_login_name(
    author, prefer, name, signs
) -> None:
    settings = config.Config(author=author, identity_prefer=prefer)

    result = identity.signing_from_web(settings, pathlib.Path("/notes/plan.md"), name)

    assert result == (peop.Identity(signs), signs == "Web Caleb")


def test_the_latest_name_lemonaid_gave_is_mine_and_never_signs_in_an_editor() -> None:
    identity.remember_web_name("Cal")
    identity.remember_web_name("Web Caleb")
    settings = config.Config(author="Caleb G")

    assert identity.mine(settings) == {"Web Caleb", "Caleb G", getpass.getuser()}
    assert identity.signing(config.Config()) == peop.Identity(getpass.getuser())
