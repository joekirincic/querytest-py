"""Render a mock CTE's rows as text instead of as one large expression tree.

A mock body is ``SELECT <cell> AS <col>, ... UNION ALL SELECT ...``, one branch
per row. Built as a sqlglot tree it costs about 20 microseconds and 2.6 KB per
cell (node construction, deep copies, the generator's recursion), so a large
mock dominates every render (#19). Every branch has the same structure,
though, so this module has the target dialect's own generator render:

* each *distinct* cell value once per column, in the parent context it has in
  the real tree, so spelling and escaping are sqlglot's;
* one row's fixed text and the row separator, from a two-row union of
  sentinel cells;
* the statement around the bodies, with a placeholder where each body goes.

The rows are then joined as strings and spliced in.

Nothing here is trusted to match sqlglot's layout. Every render is checked:
the statement is generated a second time as an ordinary tree holding only a
few rows of each mock (:attr:`MockBody.check_rows`), and that must equal the
text path's output for the same rows, character for character. On any
difference :func:`render_text_bodies` returns ``None`` and the caller renders
the whole statement as a tree, as before.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Any

from sqlglot import exp
from sqlglot.errors import ErrorLevel
from sqlglot.generator import Generator

logger = logging.getLogger(__name__)

# `.meta` key on a mock CTE whose rows are rendered as text.
MOCK_BODY = "qt_mock_body"

# From this many rows a mock is rendered as text. Below it, the text path's
# fixed cost (the templates and the check) outweighs what it saves.
TEXT_BODY_MIN_ROWS: int = 20

# Up to this many evenly spaced rows join the check, beyond the rows chosen
# for what they contain.
_SAMPLE_ROWS = 8


class _Mismatch(Exception):
    """The text path cannot reproduce sqlglot's output for this render."""


def cell_kind(cell: exp.Expression) -> Hashable:
    """What `annotate_types` types a mock cell by: a CAST's target type, or the
    literal's kind (string -> VARCHAR, integer -> INT, other number -> DOUBLE,
    NULL, boolean). Two cells of the same kind get the same type."""
    if isinstance(cell, exp.Alias):
        cell = cell.this
    if isinstance(cell, exp.Cast):
        # The DataType itself (structural equality and hash), not its SQL:
        # generating each cell's type was most of the cost of typing a mock.
        return ("cast", cell.to)
    if isinstance(cell, exp.Neg):
        cell = cell.this
    if isinstance(cell, exp.Literal):
        return "str" if cell.is_string else "int" if cell.is_int else "num"
    return type(cell).__name__


def _shape(cell: exp.Expression) -> Hashable:
    """The structure of a cell's value, finer than :func:`cell_kind`: a
    negative number is a different node from a positive one. The check covers
    every shape each column holds."""
    if isinstance(cell, exp.Neg):
        return ("neg", _shape(cell.this))
    return cell_kind(cell)


def _value_key(value: Any) -> Hashable:
    """A key under which two values render as the same cell.

    A cell's expression depends only on the value's type and, for anything but
    None and bool, on ``str(value)``. The type is part of the key so 1, 1.0,
    True and Decimal('1') stay apart, and ``str`` keeps Decimal('1.0') from
    Decimal('1.00'), -0.0 from 0.0, and one UTC offset from another.
    """
    t = type(value)
    if t is int or t is str or t is bool or value is None:
        return (t, value)
    return (t, str(value))


@dataclass
class MockBody:
    """A mock's rows, column by column, as indexes into each column's
    distinct cell values."""

    idents: list[exp.Identifier]
    # Per column: the CAST target, or None for bare literals.
    casts: list[exp.DataType | None]
    # Per column: one (uncast) expression per distinct value.
    distinct: list[list[exp.Expression]]
    # Per column, per row: an index into that column's `distinct`.
    codes: list[list[int]]
    nrows: int
    # One row per distinct tuple of cell kinds: all type inference needs.
    type_rows: list[int]
    # The rows every render generates through sqlglot and compares.
    check_rows: list[int]

    def __deepcopy__(self, memo: Any) -> MockBody:
        # Read-only once built, so copies of the tree share it.
        return self

    def _cell(self, column: int, row: int) -> exp.Expression:
        value = self.distinct[column][self.codes[column][row]].copy()
        to = self.casts[column]
        return value if to is None else exp.Cast(this=value, to=to.copy())

    def union(self, rows: list[int]) -> exp.Expression:
        """`rows` as the tree the tree path would build for them."""
        selects = [
            exp.Select(
                expressions=[
                    exp.Alias(this=self._cell(j, i), alias=ident.copy())
                    for j, ident in enumerate(self.idents)
                ]
            )
            for i in rows
        ]
        body: exp.Expression = selects[0]
        for select in selects[1:]:
            body = exp.union(body, select, distinct=False, copy=False)
        return body


def encode_body(
    idents: list[exp.Identifier],
    columns: list[
        tuple[list[Any], Callable[[Any], exp.Expression], exp.DataType | None]
    ],
) -> MockBody:
    """Encode a mock for text rendering.

    `columns[j]` is ``(values, render, cast)``: the column's values in row
    order, the function that builds one value's expression (raising on a value
    that can't be rendered), and the column's CAST target or None. Each
    distinct value is rendered once, in row order, so an unrenderable value
    raises exactly as it does on the tree path.
    """
    nrows = len(columns[0][0])
    casts = [cast for _, _, cast in columns]
    distinct: list[list[exp.Expression]] = []
    codes: list[list[int]] = []
    first_rows: list[list[int]] = []  # per column, per distinct value
    for values, render, _ in columns:
        seen: dict[Hashable, int] = {}
        cells: list[exp.Expression] = []
        firsts: list[int] = []
        column_codes: list[int] = []
        append = column_codes.append
        get = seen.get
        for i, value in enumerate(values):
            key = _value_key(value)
            code = get(key)
            if code is None:
                code = seen[key] = len(cells)
                cells.append(render(value))
                firsts.append(i)
            append(code)
        distinct.append(cells)
        codes.append(column_codes)
        first_rows.append(firsts)

    # Type inference needs one row per distinct tuple of kinds, in order of
    # first appearance (what `_translate._typing_copy` keeps). A CAST column
    # has one kind whatever it holds, so only bare columns can vary.
    kinds = [
        None if to is not None else [cell_kind(cell) for cell in cells]
        for cells, to in zip(distinct, casts)
    ]
    varying = [
        (codes[j], column_kinds)
        for j, column_kinds in enumerate(kinds)
        if column_kinds is not None and len(set(column_kinds)) > 1
    ]
    if varying:
        by_kinds: dict[tuple[Hashable, ...], int] = {}
        for i in range(nrows):
            by_kinds.setdefault(tuple(k[c[i]] for c, k in varying), i)
        type_rows = list(by_kinds.values())
    else:
        type_rows = [0]

    # The check renders the typing rows, the first two rows (for the row
    # separator), a row for every shape of value each column holds, and a
    # sample spread over the rest.
    check = set(type_rows) | {0, 1}
    for cells, firsts in zip(distinct, first_rows):
        shapes: dict[Hashable, int] = {}
        for cell, first in zip(cells, firsts):
            shapes.setdefault(_shape(cell), first)
        check.update(shapes.values())
    sample = min(_SAMPLE_ROWS, nrows // 16)
    if sample:
        check.update(range(0, nrows, max(1, nrows // sample)))
        check.add(nrows - 1)

    return MockBody(
        idents=idents,
        casts=casts,
        distinct=distinct,
        codes=codes,
        nrows=nrows,
        type_rows=type_rows,
        check_rows=sorted(check),
    )


def _sentinel(name: str) -> exp.Column:
    return exp.column(name)


def _split(text: str, marks: list[str]) -> list[str]:
    """`text` cut at each of `marks`, which must appear in order: the pieces
    around them."""
    pieces: list[str] = []
    pos = 0
    for mark in marks:
        at = text.find(mark, pos)
        if at < 0:
            raise _Mismatch(f"sentinel {mark} not found")
        pieces.append(text[pos:at])
        pos = at + len(mark)
    pieces.append(text[pos:])
    return pieces


def _row_template(
    generator: Generator, idents: list[exp.Identifier], token: str
) -> tuple[list[str], str]:
    """The fixed text of one row and the text between two rows.

    Generated from a two-row union whose cells are sentinels. Returns the
    row's fragments (the text before, between and after its cells) and the
    separator. Both rows must lay out alike, or the body is not simply rows
    joined by a separator.
    """
    first = [f"__qt_a{j}_{token}__" for j in range(len(idents))]
    second = [f"__qt_b{j}_{token}__" for j in range(len(idents))]

    def select(sentinels: list[str]) -> exp.Select:
        return exp.Select(
            expressions=[
                exp.Alias(this=_sentinel(s), alias=ident.copy())
                for s, ident in zip(sentinels, idents)
            ]
        )

    union = exp.union(select(first), select(second), distinct=False, copy=False)
    text = generator.generate(union, copy=False)
    second_cell = text.find(second[0])
    second_start = text.rfind("SELECT", 0, second_cell)
    union_at = text.rfind("UNION", 0, second_start)
    if second_cell < 0 or second_start < 0 or union_at < 0:
        raise _Mismatch("row template not recognized")
    first_end = len(text[:union_at].rstrip())
    fragments = _split(text[:first_end], first)
    if fragments != _split(text[second_start:], second):
        raise _Mismatch("rows of a union lay out differently")
    return fragments, text[first_end:second_start]


def _cell_texts(generator: Generator, body: MockBody, token: str) -> list[list[str]]:
    """Each column's distinct cells as SQL text.

    A cell is generated with the parent it has in the real tree. A CAST
    column's wrapper is generated once, around a sentinel, and each distinct
    value is generated inside it, so the type is written once per column
    rather than once per value.
    """
    sql = generator.sql
    texts: list[list[str]] = []
    for j, cells in enumerate(body.distinct):
        to = body.casts[j]
        holder: exp.Expression
        if to is None:
            holder = exp.Alias(this=exp.null(), alias=body.idents[j].copy())
            exp.Select(expressions=[holder])
            before = after = ""
        else:
            mark = f"__qt_v{j}_{token}__"
            holder = exp.Cast(this=_sentinel(mark), to=to.copy())
            exp.Select(
                expressions=[exp.Alias(this=holder, alias=body.idents[j].copy())]
            )
            before, after = _split(sql(holder), [mark])
            if mark in after:
                raise _Mismatch("CAST repeats its operand")
        column: list[str] = []
        for cell in cells:
            holder.set("this", cell)
            column.append(before + sql(cell) + after)
        holder.set("this", None)
        texts.append(column)
    return texts


def _rows_text(
    fragments: list[str],
    separator: str,
    texts: list[list[str]],
    codes: list[list[int]],
    rows: list[int] | None = None,
) -> str:
    """The body's text for `rows` (every row when None)."""
    head, middles, tail = fragments[0], fragments[1:-1], fragments[-1]
    if rows is None:
        columns = [[text[c] for c in code] for text, code in zip(texts, codes)]
    else:
        columns = [[text[code[i]] for i in rows] for text, code in zip(texts, codes)]
    if len(columns) == 1:
        return separator.join([head + value + tail for value in columns[0]])
    out: list[str] = []
    append = out.append
    for values in zip(*columns):
        parts = [head]
        for value, middle in zip(values, middles):
            parts.append(value)
            parts.append(middle)
        parts.append(values[-1])
        parts.append(tail)
        append("".join(parts))
    return separator.join(out)


@dataclass
class _Slot:
    """Where one mock body goes in the generated statement."""

    mark: str  # the placeholder's sentinel, unique in the statement
    placeholder: str  # the placeholder body's own text
    body: MockBody
    fragments: list[str]
    separator: str
    texts: list[list[str]]

    def text(self, rows: list[int] | None = None) -> str:
        return _rows_text(
            self.fragments, self.separator, self.texts, self.body.codes, rows
        )


def _fill(
    shell: str, slots: list[_Slot], texts: list[str], generator: Generator
) -> str:
    """`shell` with each slot's placeholder replaced by its text."""
    pieces: list[str] = []
    pos = 0
    for slot, text in zip(slots, texts):
        at = shell.find(slot.mark, pos)
        start = shell.rfind("SELECT", pos, at)
        if at < 0 or start < 0:
            raise _Mismatch("placeholder not found")
        placeholder = slot.placeholder
        if generator.pretty:
            # A nested body is indented as a block: every line after its
            # first takes the indentation of the first.
            indent = shell[shell.rfind("\n", 0, start) + 1 : start]
            if indent.strip():
                raise _Mismatch("placeholder does not start its line")
            placeholder = placeholder.replace("\n", "\n" + indent)
            text = text.replace("\n", "\n" + indent)
            # Only now may a line break inside a string literal become one:
            # it must not be indented.
            text = text.replace(generator.SENTINEL_LINE_BREAK, "\n")
        if not shell.startswith(placeholder, start):
            raise _Mismatch("placeholder text not recognized")
        pieces.append(shell[pos:start])
        pieces.append(text)
        pos = start + len(placeholder)
    if any(slot.mark in shell[pos:] for slot in slots):
        raise _Mismatch("placeholder appears twice")
    pieces.append(shell[pos:])
    return "".join(pieces)


def has_text_bodies(tree: exp.Expression) -> bool:
    return any(MOCK_BODY in cte.meta for cte in tree.find_all(exp.CTE))


def render_text_bodies(
    tree: exp.Expression, generator: Generator
) -> tuple[str, list[str]] | None:
    """Generate `tree`, writing each text-rendered mock body as text.

    Returns the SQL and every message the generator raised about a construct
    it could not render faithfully, or None when the text path's output for
    the check rows differs from sqlglot's, in which case the caller must
    render the statement as a tree. `tree` is consumed either way.
    """
    try:
        return _render(tree, generator)
    except _Mismatch as mismatch:
        logger.debug("rendering mock rows as a tree instead of text: %s", mismatch)
        return None


def _render(tree: exp.Expression, generator: Generator) -> tuple[str, list[str]]:
    token = secrets.token_hex(4)
    messages: list[str] = []

    def collect() -> None:
        messages.extend(generator.unsupported_messages)
        generator.unsupported_messages = []

    ctes = [cte for cte in tree.find_all(exp.CTE) if MOCK_BODY in cte.meta]
    slots: list[_Slot] = []
    placeholders: list[exp.Select] = []
    for k, cte in enumerate(ctes):
        body: MockBody = cte.meta[MOCK_BODY]
        fragments, separator = _row_template(generator, body.idents, token)
        generator.unsupported_messages = []
        texts = _cell_texts(generator, body, token)
        collect()
        # Aliased, so no dialect adds an alias of its own (T-SQL names every
        # CTE's output columns).
        mark = f"__qt_body{k}_{token}__"
        placeholder = exp.Select(
            expressions=[
                exp.Alias(
                    this=_sentinel(mark),
                    alias=exp.to_identifier(f"__qt_alias{k}_{token}__"),
                )
            ]
        )
        slots.append(
            _Slot(
                mark=mark,
                placeholder=generator.generate(placeholder),
                body=body,
                fragments=fragments,
                separator=separator,
                texts=texts,
            )
        )
        placeholders.append(placeholder)

    # What sqlglot makes of the statement when each mock holds only its check
    # rows. Generated from a copy, since the generator mutates what it is
    # given and the tree is generated once more below. At the default level
    # this is also the generation that logs the generator's warnings.
    for cte, slot in zip(ctes, slots):
        cte.set("this", slot.body.union(slot.body.check_rows))
    expected = generator.generate(tree)
    collect()
    for cte, placeholder in zip(ctes, placeholders):
        cte.set("this", placeholder)

    level = generator.unsupported_level
    generator.unsupported_level = ErrorLevel.IGNORE  # already logged above
    try:
        shell = generator.generate(tree, copy=False)
    finally:
        generator.unsupported_level = level
    collect()

    checked = _fill(
        shell, slots, [slot.text(slot.body.check_rows) for slot in slots], generator
    )
    if checked != expected:
        raise _Mismatch("text and tree renders of the check rows differ")
    return _fill(shell, slots, [slot.text() for slot in slots], generator), messages
