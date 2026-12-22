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
