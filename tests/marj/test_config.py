import pytest

from marj import config


@pytest.mark.parametrize(
    ("toml", "author"),
    [
        ('[plugin.marj]\nauthor = "Caleb Gregory"\n', "Caleb Gregory"),
        ('plugin = "unrelated"\n', None),
        ("[plugin]\nmarj = 3\n", None),
        ('[plugin.marj]\nauthor = ""\n', None),
        ("", None),
    ],
)
def test_the_author_comes_from_plugin_marj_or_nowhere(tmp_path, monkeypatch, toml, author) -> None:
    path = tmp_path / "config.toml"
    path.write_text(toml)
    monkeypatch.setenv("LEMONAID_CONFIG", str(path))

    assert config.load() == config.Config(author=author)
