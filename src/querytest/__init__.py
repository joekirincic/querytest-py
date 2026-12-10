from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .api import render_mocked, run_mocked
from .assertions import assert_query_result
from .errors import (
    AmbiguousTypeError,
    LargeMockWarning,
    MissingSchemaError,
    MockKeyError,
    MockShapeError,
    MockTooLargeError,
    MultipleStatementsError,
    QuerytestError,
    SchemaTypeError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    UnknownCTEError,
    UnmockedTableError,
    UnusedSchemaError,
)
from .plan import RewritePlan, analyze
from .types import SchemaType, SqlglotType

try:
    # One source of truth: the version in pyproject.toml, via package metadata.
    __version__ = _version("querytest")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0+unknown"

__all__ = [
    "AmbiguousTypeError",
    "LargeMockWarning",
    "MissingSchemaError",
    "MockKeyError",
    "MockShapeError",
    "MockTooLargeError",
    "MultipleStatementsError",
    "QuerytestError",
    "RewritePlan",
    "SchemaType",
    "SchemaTypeError",
    "SqlglotType",
    "TranslationGapWarning",
    "UnfaithfulTranslationError",
    "UnknownCTEError",
    "UnmockedTableError",
    "UnusedSchemaError",
    "analyze",
    "assert_query_result",
    "render_mocked",
    "run_mocked",
]
