"""The code in the documentation runs: the scripts it includes
(examples/<page>/*.py), and the Python blocks of the README and the guide."""

from __future__ import annotations

import re
import runpy
from pathlib import Path

import pytest

import querytest

ROOT = Path(__file__).parent.parent
EXAMPLES = sorted((ROOT / "examples").glob("*/*.py"))
PAGES = [ROOT / "README.md", *sorted((ROOT / "user_guide").glob("*.qmd"))]


def _blocks(page: Path) -> list[tuple[int, str]]:
    """Each ```python block of a page, with the line its code starts on."""
    text = page.read_text(encoding="utf-8")
    return [
        (text.count("\n", 0, m.start(1)) + 1, m[1])
        for m in re.finditer(r"^```python\n(.*?)^```$", text, re.M | re.S)
    ]


def test_there_are_examples() -> None:
    assert EXAMPLES
    assert _blocks(ROOT / "README.md")


@pytest.mark.parametrize("path", EXAMPLES, ids=lambda p: f"{p.parent.name}/{p.name}")
def test_example_runs(path: Path) -> None:
    runpy.run_path(str(path))


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.name)
def test_page_blocks_run(page: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # In order, in one namespace: a later block may use an earlier one's names.
    # The guide's blocks may import the example project's modules.
    monkeypatch.syspath_prepend(ROOT / "examples" / "pytest-suite" / "tests")
    namespace: dict[str, object] = {"__name__": "docs"}
    with querytest.options():  # undo any options a block sets
        for line, code in _blocks(page):
            # Blank lines first, so that a traceback names the page's own line.
            exec(compile("\n" * (line - 1) + code, str(page), "exec"), namespace)
