"""The rewritten SQL with each mock CTE collapsed to one line (#75).

`assert_query_result` shows the SQL that ran when it fails. Written out in
full, the mock CTEs come first and take a line per column per row, so a cut
to the first lines showed mock rows and not the query. Here each mock CTE is
written as ``<name> AS (<N mock rows>)`` instead, and the rest of the
statement exactly as the target dialect's generator writes it.

The collapsing happens in the generator, on the parsed statement: a mock CTE
is known by the mark `build_cte` puts on it, never by its text, so the mock's
values are never rendered and nothing in them can be mistaken for SQL.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlglot import exp
from sqlglot.dialects.dialect import Dialect
from sqlglot.errors import ErrorLevel
from sqlglot.generator import Generator

from .cte import MOCK_CTE

# On a mock CTE: its row count, for the line that stands for it.
_MOCK_ROWS = "qt_mock_rows"


def mock_rows_text(n: int) -> str:
    """What stands for a mock CTE's body: ``<3 mock rows>``, ``<1 mock row>``."""
    return f"<{n} mock row{'' if n == 1 else 's'}>"


def generate_collapsed(
    tree: exp.Expression,
    dialect: Dialect,
    mock_rows: Mapping[str, int],
    *,
    pretty: bool,
) -> str:
    """`tree` written in `dialect`, each mock CTE as ``<name> AS (<N mock
    rows>)`` and everything else as the dialect's own generator writes it.

    `mock_rows` maps each mock CTE's name to its row count. `tree` is
    consumed. Messages about constructs the generator can't translate are
    ignored: the render that ran has already reported them. Raises
    `RuntimeError` if a mock CTE was written out in full after all.
    """
    lines = []
    for cte in tree.find_all(exp.CTE):
        if cte.meta.get(MOCK_CTE):
            cte.meta[_MOCK_ROWS] = mock_rows[cte.alias]
            lines.append(_line(cte))
    generator = dialect.generator(pretty=pretty, unsupported_level=ErrorLevel.IGNORE)
    _collapse(generator)
    sql = generator.generate(tree, copy=False)
    if not all(line in sql for line in lines):
        raise RuntimeError("a mock CTE was not collapsed")
    return sql


def _collapse(generator: Generator) -> None:
    """Make `generator`, and any generator it hands the work to (Athena's
    passes a statement to a Trino or a Hive one), write each mock CTE as one
    line and, in a ``WITH``, put each of them on a line of its own.

    Only the handlers for CTEs and ``WITH`` change, in the generator's own
    table of handlers (sqlglot's private ``_dispatch``), and each calls the
    one it replaces for anything but a mock. Should sqlglot change that
    table, `generate_collapsed` finds the mocks written out and raises."""
    dispatch = dict(generator._dispatch)
    base_cte = dispatch.get(exp.CTE) or type(generator).cte_sql
    base_with = dispatch.get(exp.With) or type(generator).with_sql

    def cte_sql(self: Generator, expression: exp.CTE) -> str:
        if _MOCK_ROWS in expression.meta:
            return _line(expression)
        return base_cte(self, expression)

    def with_sql(self: Generator, expression: exp.With) -> str:
        sql = base_with(self, expression)
        # The mock CTEs come first in the WITH (`_splice_mock_ctes` prepends
        # them), and the generator joins CTEs with ", " on one line. The
        # lines for the mocks are known exactly, so a WITH that starts with
        # them is laid out one per line. Only this clause's text is looked
        # at, and only its start: the query's own CTEs follow unchanged.
        lines = [_line(e) for e in expression.expressions if _MOCK_ROWS in e.meta]
        if not lines:
            return sql
        flat = ", ".join(lines)
        for head in ("WITH ", "WITH RECURSIVE "):
            if sql.startswith(head + flat):
                rest = sql[len(head + flat) :]
                if rest.startswith(", "):
                    rest = ",\n" + rest[2:]
                return head + ",\n".join(lines) + rest
        return sql

    dispatch[exp.CTE] = cte_sql
    dispatch[exp.With] = with_sql
    generator._dispatch = dispatch
    for cls in type(generator).__mro__:
        for slot in getattr(cls, "__slots__", ()):
            inner = getattr(generator, slot, None)
            if isinstance(inner, Generator) and inner is not generator:
                _collapse(inner)


def _line(cte: exp.CTE) -> str:
    # No column list or materialization hint: the name is enough. Mock CTE
    # names never need quoting, by construction.
    return f"{cte.alias} AS ({mock_rows_text(cte.meta[_MOCK_ROWS])})"
