import pytest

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
        ("notifications = false\n", False, False),
        ("notifications = true\n", True, False),
        ("", True, False),
        ('notifications = "no"\n', True, True),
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
    assert ("notifications in" in capsys.readouterr().err) == warned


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
