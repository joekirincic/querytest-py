from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as _version

from .api import render_mocked, run_mocked
from .ddl import schemas_from_ddl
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
    UnusedSchemaError,
)
from .plan import RewritePlan, analyze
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
    "SchemaType",
    "SchemaTypeError",
    "QueryTestType",
    "TranslationGapWarning",
    "UnfaithfulTranslationError",
    "UnsupportedColumnError",
    "UnknownCTEError",
    "UnmockedTableError",
    "UnusedSchemaError",
    "analyze",
    "render_mocked",
    "run_mocked",
    "schemas_from_ddl",
]
