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
    ("toml", "minutes", "warned"),
    [
        ("recent_focus_minutes = 30\n", 30.0, False),
        ("recent_focus_minutes = 2.5\n", 2.5, False),
        ("recent_focus_minutes = 0\n", 0.0, False),
        ("", 10.0, False),
        ("recent_focus_minutes = -1\n", 10.0, True),
        ('recent_focus_minutes = "5"\n', 10.0, True),
        ("recent_focus_minutes = true\n", 10.0, True),
    ],
)
def test_recent_focus_minutes_comes_from_marjs_config(
    tmp_path, monkeypatch, capsys, toml, minutes, warned
) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("MARJ_CONFIG", str(path))

    loaded = config.load()

    assert loaded == config.Config(recent_focus_minutes=minutes)
    assert ("recent_focus_minutes" in capsys.readouterr().err) == warned
