import pytest


@pytest.fixture(autouse=True)
def reader_caleb(tmp_path, monkeypatch) -> None:
    """The reader is Caleb, by marj's config, so a thread he writes in is one he takes part in."""
    settings = tmp_path / "marj.toml"
    settings.write_text('author = "Caleb"\n[identity]\nprefer = ["config"]\n')
    monkeypatch.setenv("MARJ_CONFIG", str(settings))
