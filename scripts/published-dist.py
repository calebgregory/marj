#!/usr/bin/env python3
"""Replace built distributions with the copies PyPI already holds for a version.

    scripts/published-dist.py <project> <version> <dist-dir>

Each file PyPI has for the version is downloaded, checked against PyPI's sha256, and written
over the built file of the same name. Built files PyPI lacks are left to be uploaded. Prints
nothing to replace when PyPI has no such version.
"""

import hashlib
import json
import sys
import typing as ty
import urllib.error
import urllib.request
from collections import abc
from pathlib import Path


class PublishedFile(ty.NamedTuple):
    filename: str
    url: str
    sha256: str


def published_files(release_json: abc.Mapping[str, ty.Any]) -> list[PublishedFile]:
    """The files in PyPI's JSON for one release (`/pypi/<project>/<version>/json`)."""
    return [
        PublishedFile(entry["filename"], entry["url"], entry["digests"]["sha256"])
        for entry in release_json["urls"]
    ]


def replace_with_published(
    dist: Path, files: abc.Iterable[PublishedFile], download: abc.Callable[[str], bytes]
) -> list[str]:
    """Write each published file into `dist`; the names it wrote."""
    written: list[str] = []
    for file in files:
        content = download(file.url)
        if hashlib.sha256(content).hexdigest() != file.sha256:
            raise ValueError(f"{file.filename}: download doesn't match PyPI's sha256")
        (dist / file.filename).write_bytes(content)
        written.append(file.filename)
    return written


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def main(argv: list[str]) -> int:
    project, version, dist = argv
    try:
        release_json = json.loads(_download(f"https://pypi.org/pypi/{project}/{version}/json"))
    except urllib.error.HTTPError as err:
        if err.code != 404:
            raise
        print(f"PyPI has no {project} {version} yet; nothing to replace")
        return 0

    for name in replace_with_published(Path(dist), published_files(release_json), _download):
        print(f"using PyPI's {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
