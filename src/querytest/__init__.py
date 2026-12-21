from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from ._options import Options, options
from .api import render_mocked, run_mocked
from .assertions import assert_query_result
from .errors import (
    AmbiguousTypeError,
    ExecutionError,
    InvalidArgumentError,
    InvalidMocksError,
    InvalidSchemasError,
    LargeMockWarning,
    MissingSchemaError,
    MockKeyError,
    MockShapeError,
    MockTooLargeError,
    MultipleStatementsError,
    ParseError,
    PassthroughError,
    QuerytestError,
    SchemaTypeError,
    TranslationGapWarning,
    UnfaithfulTranslationError,
    UnknownCTEError,
    UnmockedTableError,
    UnsupportedColumnError,
    UnsupportedStatementError,
    UnusedSchemaError,
)
from .matching import normalize_key
from .plan import RewritePlan, analyze
from .rows import Rows
from .types import QueryTestType, SchemaType

try:
    # One source of truth: the version in pyproject.toml, via package metadata.
    __version__ = _version("querytest")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0+unknown"

__all__ = [
    "AmbiguousTypeError",
    "ExecutionError",
    "InvalidArgumentError",
    "InvalidMocksError",
    "InvalidSchemasError",
    "LargeMockWarning",
    "MissingSchemaError",
    "MockKeyError",
    "MockShapeError",
    "MockTooLargeError",
    "MultipleStatementsError",
    "ParseError",
    "PassthroughError",
    "QuerytestError",
    "RewritePlan",
    "Rows",
    "SchemaType",
    "SchemaTypeError",
    "QueryTestType",
    "TranslationGapWarning",
    "UnfaithfulTranslationError",
    "UnsupportedColumnError",
    "UnknownCTEError",
    "UnmockedTableError",
    "UnsupportedStatementError",
    "UnusedSchemaError",
    "analyze",
    "assert_query_result",
    "normalize_key",
    "render_mocked",
    "options",
    "Options",
    "run_mocked",
]
