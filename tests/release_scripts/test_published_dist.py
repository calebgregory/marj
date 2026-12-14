"""scripts/published-dist.py puts PyPI's copies of a version's files over a rebuild's."""

import hashlib
from pathlib import Path

import pytest

from .shared import load

published_dist = load("published-dist.py", "published_dist")


def _file(filename: str, content: bytes) -> "published_dist.PublishedFile":
    return published_dist.PublishedFile(
        filename, f"https://files.example/{filename}", hashlib.sha256(content).hexdigest()
    )


def test_published_files_replace_the_rebuilt_ones_and_others_stay(tmp_path: Path):
    (tmp_path / "marj-0.1.0-py3-none-any.whl").write_bytes(b"rebuilt wheel")
    (tmp_path / "marj-0.1.0.tar.gz").write_bytes(b"rebuilt sdist")
    contents = {"https://files.example/marj-0.1.0-py3-none-any.whl": b"published wheel"}

    written = published_dist.replace_with_published(
        tmp_path, [_file("marj-0.1.0-py3-none-any.whl", b"published wheel")], contents.__getitem__
    )

    assert written == ["marj-0.1.0-py3-none-any.whl"]
    assert (tmp_path / "marj-0.1.0-py3-none-any.whl").read_bytes() == b"published wheel"
    assert (tmp_path / "marj-0.1.0.tar.gz").read_bytes() == b"rebuilt sdist"


def test_a_download_that_doesnt_match_pypi_s_digest_is_refused(tmp_path: Path):
    (tmp_path / "marj-0.1.0.tar.gz").write_bytes(b"rebuilt sdist")

    with pytest.raises(ValueError, match="sha256"):
        published_dist.replace_with_published(
            tmp_path, [_file("marj-0.1.0.tar.gz", b"published sdist")], lambda url: b"corrupt"
        )

    assert (tmp_path / "marj-0.1.0.tar.gz").read_bytes() == b"rebuilt sdist"


def test_published_files_reads_pypi_s_release_json():
    release_json = {
        "urls": [
            {
                "filename": "marj-0.1.0.tar.gz",
                "url": "https://files.pythonhosted.org/x/marj-0.1.0.tar.gz",
                "digests": {"sha256": "abc", "md5": "def"},
            }
        ]
    }

    assert published_dist.published_files(release_json) == [
        published_dist.PublishedFile(
            "marj-0.1.0.tar.gz", "https://files.pythonhosted.org/x/marj-0.1.0.tar.gz", "abc"
        )
    ]
