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
