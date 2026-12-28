import getpass
import pathlib

import pytest

from marj import config, identity
from marj.comments import model

_RELAY = {"source": "relay", "id": "u123", "name": "Caleb Gregory", "email": "caleb@example.com"}


def test_by_default_the_config_author_signs_then_the_login_name() -> None:
    with_author = identity.signing(config.Config(author="Caleb G"))
    without = identity.signing(config.Config())

    assert with_author == identity.Identity("config", "Caleb G")
    assert without == identity.Identity("system", getpass.getuser())


def test_a_remembered_relay_identity_signs_only_when_the_order_lists_relay() -> None:
    identity.remember(identity.from_client(_RELAY))
    listed = config.Config(author="Caleb G", identity_prefer=("relay", "config", "system"))

    result = identity.signing(listed)

    assert result == identity.Identity("relay", "Caleb Gregory", "u123", "caleb@example.com")
    assert identity.signing(config.Config(author="Caleb G")) == identity.Identity(
        "config", "Caleb G"
    )


def test_a_source_listed_but_never_given_falls_to_the_next() -> None:
    settings = config.Config(author="Caleb G", identity_prefer=("relay", "config"))

    result = identity.signing(settings)

    assert result == identity.Identity("config", "Caleb G")


def test_an_identity_with_an_id_signs_by_its_key_and_one_without_doesnt() -> None:
    relay = identity.from_client(_RELAY)

    assert relay.signer() == model.Signer(
        model.IdentityKey("relay", "u123"), "Caleb Gregory", "caleb@example.com"
    )
    assert identity.Identity("config", "Caleb G").signer() is None


@pytest.mark.parametrize(
    "given",
    [
        {**_RELAY, "source": "../../evil"},
        {**_RELAY, "source": "config"},
        {**_RELAY, "source": "system"},
        {**_RELAY, "source": "lemonaid"},  # lemons' identities, never a person's
        {**_RELAY, "id": ""},
        {**_RELAY, "name": "  "},
        {**_RELAY, "email": 3},
        "relay",
    ],
)
def test_an_identity_a_client_sends_must_be_well_formed(given) -> None:
    with pytest.raises(ValueError):
        identity.from_client(given)


def test_mine_holds_every_name_and_identity_key_the_person_may_sign_with() -> None:
    identity.remember(identity.from_client(_RELAY))

    result = identity.mine(config.Config(author="Caleb G", identity_prefer=("relay", "config")))

    assert result == {
        "Caleb Gregory",
        model.IdentityKey("relay", "u123"),
        "Caleb G",
        getpass.getuser(),
    }


def test_a_lemon_s_identity_is_never_mine_even_when_one_is_stored_and_listed() -> None:
    identity.remember(identity.Identity("lemonaid", "HillyHad (Author)", "HillyHad.review"))
    settings = config.Config(author="Caleb G", identity_prefer=("lemonaid", "config"))

    assert identity.mine(settings) == {"Caleb G", getpass.getuser()}
    assert identity.signing(settings) == identity.Identity("config", "Caleb G")


def test_a_stored_relay_login_makes_a_colleague_s_reply_in_my_thread_unread(tmp_path) -> None:
    from marj.comments import notifications, parse

    identity.remember(identity.from_client(_RELAY))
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


def test_relay_signs_only_in_the_folders_whose_root_lists_it(tmp_path) -> None:
    identity.remember(identity.from_client(_RELAY))
    settings = config.Config(
        author="Caleb G",
        identity_roots=(config.IdentityRoot((tmp_path / "notes").resolve(), ("relay", "config")),),
    )

    in_vault = identity.signing(settings, tmp_path / "notes" / "plan.md")
    in_code = identity.signing(settings, tmp_path / "public-repo" / "code.py")

    assert in_vault.source == "relay"
    assert in_code == identity.Identity("config", "Caleb G")


def test_my_relay_comments_are_mine_from_any_folder() -> None:
    identity.remember(identity.from_client(_RELAY))
    settings = config.Config(
        identity_roots=(config.IdentityRoot(pathlib.Path("/vault"), ("relay",)),)
    )

    result = identity.mine(settings)

    assert model.IdentityKey("relay", "u123") in result
