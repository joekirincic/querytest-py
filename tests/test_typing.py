"""querytest as a typed package (#31). The static side is tests/typing/,
which CI's `ty check` covers; these tests cover what that can't."""

from __future__ import annotations

import ast
import importlib.resources
import inspect
from types import MappingProxyType

from sqlglot import exp

import querytest
import querytest.types
from querytest import QueryTestType, mock_table, run_mocked


def test_package_is_marked_typed() -> None:
    # PEP 561: without the marker, type checkers treat querytest as untyped.
    assert importlib.resources.files("querytest").joinpath("py.typed").is_file()


def _static_querytest_type_members() -> list[str]:
    """The members of the QueryTestType class written out for type checkers."""
    tree = ast.parse(inspect.getsource(querytest.types))
    (cls,) = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "QueryTestType"
    ]
    return [
        target.id
        for node in cls.body
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Name)
    ]


def test_static_querytest_type_names_exist_at_runtime() -> None:
    # The class type checkers see lists sqlglot's types as of the locked
    # version. A newer sqlglot may add types (they exist at runtime, just not
    # to a type checker); one that removes a type fails here: drop it from the
    # class under TYPE_CHECKING in querytest/types.py.
    runtime = [member.name for member in QueryTestType]
    static = _static_querytest_type_members()
    assert set(static) - set(runtime) == set()
    assert len(static) > 100
    assert [m.value for m in QueryTestType] == list(exp.DataType.Type)


def test_read_only_mappings_are_accepted() -> None:
    rows = run_mocked(
        "SELECT a FROM t",
        MappingProxyType({"t": (MappingProxyType({"a": 1}),)}),
        "duckdb",
    )
    assert rows == [{"a": 1}]
    rows = run_mocked(
        "SELECT a FROM t",
        MappingProxyType(
            {
                "t": mock_table(
                    (MappingProxyType({"a": 1}),),
                    types=MappingProxyType({"a": "BIGINT"}),
                )
            }
        ),
        "duckdb",
    )
    assert rows == [{"a": 1}]


def test_the_old_name_is_gone() -> None:
    # SqlglotType was renamed QueryTestType, with no alias.
    assert not hasattr(querytest, "SqlglotType")
    assert "SqlglotType" not in querytest.__all__
