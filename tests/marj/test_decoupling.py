"""lemonaid and marj know each other only through lemonaid's commands and its document
plugin protocol."""

import re
from pathlib import Path

_SRC = Path(__file__).parents[2] / "src"


def test_marj_never_imports_lemonaid() -> None:
    for path in sorted((_SRC / "marj").rglob("*.py")):
        assert not re.search(r"^\s*(from|import) lemonaid", path.read_text(), re.M), path


def test_lemonaid_never_imports_marj() -> None:
    for path in sorted((_SRC / "lemonaid").rglob("*.py")):
        assert not re.search(r"^\s*(from|import) marj\b", path.read_text(), re.M), path
