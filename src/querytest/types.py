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
