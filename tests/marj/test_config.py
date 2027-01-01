import pathlib
import textwrap

import pytest
from kint import delivery

from marj import config


@pytest.mark.parametrize(
    ("toml", "author"),
    [
        ('author = "Caleb Gregory"\n', "Caleb Gregory"),
        ('author = ""\n', None),
        ("author = 3\n", None),
        ("", None),
    ],
)
def test_the_author_comes_from_marjs_config(tmp_path, monkeypatch, toml, author) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    assert config.load() == config.Config(author=author)


def test_without_a_config_file_there_is_no_author(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MARJ_CONFIG", str(tmp_path / "absent.toml"))

    assert config.load() == config.Config()


def test_a_config_that_isnt_utf8_is_reported_and_ignored(tmp_path, monkeypatch, capsys) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b'author = "\xff"\n')
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded == config.Config()
    assert f"marj couldn't read {path}" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("toml", "reply_to", "warned"),
    [
        ('reply_to = "cursor"\n', "cursor", False),
        ('reply_to = "branch"\n', "branch", False),
        ("", "branch", False),
        ('reply_to = "sideways"\n', "branch", True),
        ("reply_to = []\n", "branch", True),
    ],
)
def test_which_comment_a_reply_answers_comes_from_marjs_config(
    tmp_path, monkeypatch, capsys, toml, reply_to, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded == config.Config(reply_to=reply_to)
    assert ("reply_to in" in capsys.readouterr().err) == warned


@pytest.mark.parametrize(
    ("toml", "autosave_on_comment", "warned"),
    [
        ("autosave_on_comment = true\n", True, False),
        ("autosave_on_comment = false\n", False, False),
        ("", False, False),
        ('autosave_on_comment = "yes"\n', False, True),
        ("autosave_on_comment = 1\n", False, True),
    ],
)
def test_whether_editors_save_after_a_comment_comes_from_marjs_config(
    tmp_path, monkeypatch, capsys, toml, autosave_on_comment, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded == config.Config(autosave_on_comment=autosave_on_comment)
    assert ("autosave_on_comment in" in capsys.readouterr().err) == warned


@pytest.mark.parametrize(
    ("toml", "notifications", "warned"),
    [
        ("[notifications]\nenabled = false\n", False, False),
        ("[notifications]\nenabled = true\n", True, False),
        ("", True, False),
        ('[notifications]\nenabled = "no"\n', True, True),
        ("notifications = false\n", True, True),
    ],
)
def test_whether_marj_notifies_comes_from_marjs_config(
    tmp_path, monkeypatch, capsys, toml, notifications, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded == config.Config(notifications=notifications)
    assert ("notifications" in capsys.readouterr().err) == warned


def test_deliveries_come_from_marjs_config(tmp_path, monkeypatch, capsys) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        textwrap.dedent(
            """
            [[notifications.deliveries]]
            unread_file = "~/unread.md"

            [[notifications.deliveries]]
            name = "lemonaid"
            show = "lemonaid inbox add {channel} {summary} -n {title} --under '' --metadata {metadata}"
            clear = "lemonaid inbox read --channel {channel}"

            [[notifications.deliveries]]
            name = "notify"
            show = "notify-send {title}"
            """
        )
    )
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded.deliveries == (
        delivery.UnreadFile(pathlib.Path.home() / "unread.md"),
        delivery.Commands(
            "lemonaid",
            ("lemonaid", "inbox", "add", "{channel}", "{summary}", "-n", "{title}", "--under", "",
             "--metadata", "{metadata}"),
            ("lemonaid", "inbox", "read", "--channel", "{channel}"),
        ),
        delivery.Commands("notify", ("notify-send", "{title}"), None),
    )  # fmt: skip
    assert capsys.readouterr().err == ""


def test_no_deliveries_listed_means_the_default(tmp_path, monkeypatch) -> None:
    path = tmp_path / "config.toml"
    path.write_text("[notifications]\nenabled = true\n")
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded.deliveries is None


@pytest.mark.parametrize(
    ("entry", "complaint"),
    [
        ('unread_file = "relative.md"', "absolute path"),
        ('name = "x"\nshow = "echo {nope}"', "names nope"),
        ('name = "x"', "needs unread_file, or name and show"),
        ('unread_file = "/a.md"\nname = "x"', "needs unread_file, or name and show"),
        ('name = "x"\nshow = 3', "needs unread_file, or name and show"),
    ],
)
def test_a_delivery_that_isn_t_one_is_reported_and_left_out(
    tmp_path, monkeypatch, capsys, entry, complaint
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        f'[[notifications.deliveries]]\n{entry}\n\n[[notifications.deliveries]]\nunread_file = "/kept.md"\n'
    )
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded.deliveries == (delivery.UnreadFile(pathlib.Path("/kept.md")),)
    assert complaint in capsys.readouterr().err


def test_two_command_deliveries_with_one_name_keep_the_first(tmp_path, monkeypatch, capsys) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        '[[notifications.deliveries]]\nname = "x"\nshow = "a"\n\n'
        '[[notifications.deliveries]]\nname = "x"\nshow = "b"\n'
    )
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded.deliveries == (delivery.Commands("x", ("a",), None),)
    assert "two named 'x'" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("toml", "prefer", "warned"),
    [
        ("", ("config", "system"), False),
        (
            '[identity]\nprefer = ["relay", "config", "system"]\n',
            ("relay", "config", "system"),
            False,
        ),
        ("[identity]\nprefer = 3\n", ("config", "system"), True),
        ('[identity]\nprefer = ["relay", ""]\n', ("config", "system"), True),
    ],
)
def test_the_identity_order_comes_from_marjs_config(
    tmp_path, monkeypatch, capsys, toml, prefer, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    result = config.load()

    assert result.identity_prefer == prefer
    assert ("must be a list of names" in capsys.readouterr().err) is warned


def test_identity_roots_come_from_marjs_config_and_bad_entries_are_left_out(
    tmp_path, monkeypatch, capsys
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        "[[identity.roots]]\n"
        f'path = "{tmp_path / "notes"}"\n'
        'prefer = ["relay", "config"]\n'
        "[[identity.roots]]\n"
        'prefer = ["relay"]\n'
    )
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    result = config.load()

    assert result.identity_roots == (
        config.IdentityRoot((tmp_path / "notes").resolve(), ("relay", "config")),
    )
    assert "needs a path and a prefer list" in capsys.readouterr().err


def test_the_most_specific_root_holding_a_file_gives_its_identity_order(tmp_path) -> None:
    notes, private = tmp_path / "notes", tmp_path / "notes" / "private"
    settings = config.Config(
        identity_prefer=("config", "system"),
        identity_roots=(
            config.IdentityRoot(notes.resolve(), ("relay", "config")),
            config.IdentityRoot(private.resolve(), ("system",)),
        ),
    )

    in_notes = config.identity_prefer_for(settings, notes / "plan.md")
    in_private = config.identity_prefer_for(settings, private / "diary.md")
    elsewhere = config.identity_prefer_for(settings, tmp_path / "repo" / "code.py")

    assert in_notes == ("relay", "config")
    assert in_private == ("system",)
    assert elsewhere == ("config", "system")


@pytest.mark.parametrize("bad", ["notes", "./notes", "~nosuchuser-marj-test/notes"])
def test_an_identity_root_that_isnt_absolute_is_left_out_and_its_siblings_kept(
    tmp_path, monkeypatch, capsys, bad
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        "[[identity.roots]]\n"
        f'path = "{bad}"\n'
        'prefer = ["relay"]\n'
        "[[identity.roots]]\n"
        f'path = "{tmp_path / "vault"}"\n'
        'prefer = ["relay", "config"]\n'
    )
    monkeypatch.setenv("MARJ_CONFIG", str(path))
    monkeypatch.chdir(tmp_path)

    result = config.load()

    assert result.identity_roots == (
        config.IdentityRoot((tmp_path / "vault").resolve(), ("relay", "config")),
    )
    assert "must be absolute" in capsys.readouterr().err


@pytest.mark.parametrize("unset", [None, ""], ids=["unset", "empty"])
def test_marj_s_state_is_where_marj_state_dir_says_else_in_the_home_folder(
    monkeypatch, tmp_path, unset
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MARJ_STATE_DIR", "~/elsewhere")
    named = config.state_dir()
    if unset is None:
        monkeypatch.delenv("MARJ_STATE_DIR")
    else:
        monkeypatch.setenv("MARJ_STATE_DIR", unset)

    default = config.state_dir()

    assert named == tmp_path / "elsewhere"
    assert default == tmp_path / ".local" / "state" / "marj"


@pytest.mark.parametrize(
    ("toml", "by_lemons", "warned"),
    [
        ("", True, False),
        ("[mentions]\nby_lemons = false\n", False, False),
        ('[mentions]\nby_lemons = "no"\n', True, True),
        ("mentions = false\n", True, True),
    ],
)
def test_lemons_mention_people_unless_turned_off(
    monkeypatch, tmp_path, capsys, toml, by_lemons, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    settings = config.load()

    assert settings.mentions_by_lemons is by_lemons
    assert ("[mentions] by_lemons" in capsys.readouterr().err) is warned
