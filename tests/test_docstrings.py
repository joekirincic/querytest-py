"""The docstrings the reference site is built from (#40)."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

import querytest
from querytest import (
    MockTable,
    RewritePlan,
    Rows,
    analyze,
    assert_query_result,
    mock_table,
    render_mocked,
    run_mocked,
)

DOCUMENTED = [
    run_mocked,
    assert_query_result,
    render_mocked,
    analyze,
    mock_table,
    RewritePlan.to_sql,
    RewritePlan.translation_gaps,
    Rows.copy,
    Rows.to_pandas,
    Rows.to_polars,
]


def _section(doc: str, title: str) -> list[str]:
    """The entry names of a numpy-style section: unindented lines under it."""
    lines = doc.splitlines()
    try:
        start = lines.index(title)
    except ValueError:
        return []
    names = []
    for line in lines[start + 2 :]:
        if line and not line.startswith(" "):
            if re.fullmatch(r"-+", line):  # the next section's underline
                names.pop()
                break
            names.append(line)
    return names


@pytest.mark.parametrize("func", DOCUMENTED, ids=lambda f: f.__qualname__)
def test_every_parameter_is_documented(func) -> None:
    params = [p for p in inspect.signature(func).parameters if p != "self"]
    documented = _section(inspect.getdoc(func) or "", "Parameters")
    assert documented == params


@pytest.mark.parametrize("func", DOCUMENTED, ids=lambda f: f.__qualname__)
def test_return_value_is_documented(func) -> None:
    assert len(_section(inspect.getdoc(func) or "", "Returns")) == 1


def _public_objects():
    for name in querytest.__all__:
        obj = getattr(querytest, name)
        if name == "SchemaType":
            continue  # a union; its runtime __doc__ is Python's, not ours
        yield name, obj
        if inspect.isclass(obj):
            for attr, value in vars(obj).items():
                if not attr.startswith("_") and callable(value):
                    yield f"{name}.{attr}", value


@pytest.mark.parametrize("name, obj", list(_public_objects()), ids=lambda x: x)
def test_summary_line_is_a_sentence(name: str, obj: object) -> None:
    # The site shows a docstring's first line as its summary, cut there.
    summary = (inspect.getdoc(obj) or "").splitlines()[0]
    assert summary.endswith("."), summary


@pytest.mark.parametrize("cls", [RewritePlan, MockTable])
def test_classes_made_by_a_function_show_no_constructor_arguments(cls) -> None:
    # analyze returns a plan and mock_table a MockTable; the site shows a
    # class's constructor signature.
    assert list(inspect.signature(cls).parameters) == []


@pytest.mark.parametrize("name, obj", list(_public_objects()), ids=lambda x: x)
def test_sections_are_numpy_style(name: str, obj: object) -> None:
    # The site is built with `parser: numpy`, which runs a Google-style
    # section such as "Attributes:" together as one paragraph (#129).
    doc = inspect.getdoc(obj) or ""
    google = re.findall(
        r"^(?:Args|Arguments|Attributes|Examples?|Parameters|Raises|Returns):$",
        doc,
        re.M,
    )
    assert google == []


ERRORS = {
    name: obj
    for name in querytest.__all__
    if inspect.isclass(obj := getattr(querytest, name)) and issubclass(obj, Exception)
}


@pytest.mark.parametrize("name", ERRORS)
def test_error_attributes_are_documented(name: str) -> None:
    init = vars(ERRORS[name]).get("__init__")
    attributes = [] if init is None else list(inspect.signature(init).parameters)[2:]
    doc = inspect.getdoc(ERRORS[name]) or ""
    documented = [entry.split(" ")[0] for entry in _section(doc, "Attributes")]
    assert documented == attributes


def test_plan_attributes_are_documented() -> None:
    # `help` shows the class docstring, not a string under an attribute.
    attributes = [a for a in RewritePlan.__annotations__ if not a.startswith("_")]
    assert _section(inspect.getdoc(RewritePlan) or "", "Attributes") == attributes


def test_the_error_table_is_complete_and_right() -> None:
    doc = inspect.getdoc(querytest.QuerytestError) or ""
    rows = re.findall(r"^\| `(\w+)` \|.*\|(.*)\|$", doc, re.M)
    errors = {n for n, e in ERRORS.items() if issubclass(e, querytest.QuerytestError)}
    assert {name for name, _ in rows} == errors - {"QuerytestError"}
    for name, also in rows:
        for builtin in (ValueError, TypeError):
            in_table = f"`{builtin.__name__}`" in also
            assert issubclass(ERRORS[name], builtin) == in_table, name


def test_every_public_name_has_a_reference_page() -> None:
    config = (Path(__file__).parent.parent / "great-docs.yml").read_text()
    listed = re.findall(r"^      - (?:name: )?(\w+)$", config, re.M)
    assert sorted(listed) == sorted(querytest.__all__)
