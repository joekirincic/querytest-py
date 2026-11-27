from __future__ import annotations

from enum import Enum

from sqlglot import exp

SqlglotType = Enum(
    "SqlglotType",
    {t.name: t for t in exp.DataType.Type},
)
SqlglotType.__doc__ = (
    "Canonical SQL types mirroring sqlglot.exp.DataType.Type. "
    "Each member's value is the underlying sqlglot DataType.Type."
)

SchemaType = SqlglotType | exp.DataType | str
"""What a schema may give as a column's type: a `SqlglotType` member, a sqlglot
``exp.DataType`` (which may carry parameters, e.g. ``DECIMAL(18, 2)``), or a
type string read in the query's source dialect, e.g. ``"NUMERIC(18, 2)"`` or
``"INT[]"``."""
