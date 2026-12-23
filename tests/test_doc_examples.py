"""The code in the documentation runs: the scripts it includes
(examples/<page>/*.py), and the Python blocks of the README and the guide."""

from __future__ import annotations

import re
import runpy
from pathlib import Path

import pytest

import querytest
from querytest import analyze, assert_query_result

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


GET_STARTED = ROOT / "examples" / "get-started"


@pytest.fixture
def first_test(monkeypatch: pytest.MonkeyPatch):
    """The arguments the first test of Get started calls querytest with."""
    module = runpy.run_path(str(GET_STARTED / "test_orders.py"))
    test = module["test_a_customer_with_no_orders_counts_zero"]
    calls = []

    def record(sql, **kwargs):
        calls.append((sql, kwargs))
        return assert_query_result(sql, **kwargs)

    monkeypatch.setitem(test.__globals__, "assert_query_result", record)
    with pytest.raises(AssertionError) as failure:
        test()
    ((sql, kwargs),) = calls
    return sql, kwargs, str(failure.value)


def _text(name: str) -> str:
    return (GET_STARTED / name).read_text(encoding="utf-8").rstrip()


def test_get_started_shows_the_real_failure(first_test) -> None:
    _, _, failure = first_test
    assert _text("failure.txt") == failure.rstrip()


def test_get_started_shows_the_fix_and_the_sql_that_ran(first_test) -> None:
    sql, kwargs, _ = first_test
    fixed = sql.replace("COUNT(*)", "COUNT(o.id)")
    assert_query_result(fixed, **kwargs)
    plan = analyze(fixed, kwargs["mocks"], kwargs["source_dialect"])
    assert _text("rewritten.sql") == plan.to_sql("duckdb", pretty=True)


def test_the_readme_has_the_same_first_test() -> None:
    assert _text("test_orders.py") in [code.rstrip() for _, code in _blocks(PAGES[0])]
