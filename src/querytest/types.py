from __future__ import annotations

from enum import Enum
from typing import TYPE_CHECKING

from sqlglot import exp

if TYPE_CHECKING:
    # What type checkers see. At runtime the enum is built from sqlglot's own
    # list (below), so a sqlglot release that adds or drops a type can't break
    # the import; tests/test_typing.py checks the static names exist at runtime.
    class QueryTestType(Enum):
        """The SQL types `types` can name, as enum members: ``QueryTestType.DATE``.

        One member per type, named in upper case (``BIGINT``, ``DECIMAL``,
        ``TIMESTAMPTZ``, ...). A member carries no parameters: for
        ``DECIMAL(18, 2)`` or ``VARCHAR(10)``, give the type as a string. The
        list comes from the SQL parser querytest uses, so a newer version of
        it may add members. A member's value is internal to querytest.
        """

        ARRAY = exp.DataType.Type.ARRAY
        AGGREGATEFUNCTION = exp.DataType.Type.AGGREGATEFUNCTION
        SIMPLEAGGREGATEFUNCTION = exp.DataType.Type.SIMPLEAGGREGATEFUNCTION
        BIGDECIMAL = exp.DataType.Type.BIGDECIMAL
        BIGINT = exp.DataType.Type.BIGINT
        BIGNUM = exp.DataType.Type.BIGNUM
        BIGSERIAL = exp.DataType.Type.BIGSERIAL
        BINARY = exp.DataType.Type.BINARY
        BIT = exp.DataType.Type.BIT
        BLOB = exp.DataType.Type.BLOB
        BOOLEAN = exp.DataType.Type.BOOLEAN
        BPCHAR = exp.DataType.Type.BPCHAR
        CHAR = exp.DataType.Type.CHAR
        CHARACTER_SET = exp.DataType.Type.CHARACTER_SET
        DATE = exp.DataType.Type.DATE
        DATE32 = exp.DataType.Type.DATE32
        DATEMULTIRANGE = exp.DataType.Type.DATEMULTIRANGE
        DATERANGE = exp.DataType.Type.DATERANGE
        DATETIME = exp.DataType.Type.DATETIME
        DATETIME2 = exp.DataType.Type.DATETIME2
        DATETIME64 = exp.DataType.Type.DATETIME64
        DECIMAL = exp.DataType.Type.DECIMAL
        DECIMAL32 = exp.DataType.Type.DECIMAL32
        DECIMAL64 = exp.DataType.Type.DECIMAL64
        DECIMAL128 = exp.DataType.Type.DECIMAL128
        DECIMAL256 = exp.DataType.Type.DECIMAL256
        DECFLOAT = exp.DataType.Type.DECFLOAT
        DOUBLE = exp.DataType.Type.DOUBLE
        DYNAMIC = exp.DataType.Type.DYNAMIC
        ENUM = exp.DataType.Type.ENUM
        ENUM8 = exp.DataType.Type.ENUM8
        ENUM16 = exp.DataType.Type.ENUM16
        FILE = exp.DataType.Type.FILE
        FIXEDSTRING = exp.DataType.Type.FIXEDSTRING
        FLOAT = exp.DataType.Type.FLOAT
        GEOGRAPHY = exp.DataType.Type.GEOGRAPHY
        GEOGRAPHYPOINT = exp.DataType.Type.GEOGRAPHYPOINT
        GEOMETRY = exp.DataType.Type.GEOMETRY
        POINT = exp.DataType.Type.POINT
        RING = exp.DataType.Type.RING
        LINESTRING = exp.DataType.Type.LINESTRING
        MULTILINESTRING = exp.DataType.Type.MULTILINESTRING
        POLYGON = exp.DataType.Type.POLYGON
        MULTIPOLYGON = exp.DataType.Type.MULTIPOLYGON
        HLLSKETCH = exp.DataType.Type.HLLSKETCH
        HSTORE = exp.DataType.Type.HSTORE
        IMAGE = exp.DataType.Type.IMAGE
        INET = exp.DataType.Type.INET
        INT = exp.DataType.Type.INT
        INT128 = exp.DataType.Type.INT128
        INT256 = exp.DataType.Type.INT256
        INT4MULTIRANGE = exp.DataType.Type.INT4MULTIRANGE
        INT4RANGE = exp.DataType.Type.INT4RANGE
        INT8MULTIRANGE = exp.DataType.Type.INT8MULTIRANGE
        INT8RANGE = exp.DataType.Type.INT8RANGE
        INTERVAL = exp.DataType.Type.INTERVAL
        IPADDRESS = exp.DataType.Type.IPADDRESS
        IPPREFIX = exp.DataType.Type.IPPREFIX
        IPV4 = exp.DataType.Type.IPV4
        IPV6 = exp.DataType.Type.IPV6
        JSON = exp.DataType.Type.JSON
        JSONB = exp.DataType.Type.JSONB
        LIST = exp.DataType.Type.LIST
        LONGBLOB = exp.DataType.Type.LONGBLOB
        LONGTEXT = exp.DataType.Type.LONGTEXT
        LOWCARDINALITY = exp.DataType.Type.LOWCARDINALITY
        MAP = exp.DataType.Type.MAP
        MEDIUMBLOB = exp.DataType.Type.MEDIUMBLOB
        MEDIUMINT = exp.DataType.Type.MEDIUMINT
        MEDIUMTEXT = exp.DataType.Type.MEDIUMTEXT
        MONEY = exp.DataType.Type.MONEY
        NAME = exp.DataType.Type.NAME
        NCHAR = exp.DataType.Type.NCHAR
        NESTED = exp.DataType.Type.NESTED
        NOTHING = exp.DataType.Type.NOTHING
        NULL = exp.DataType.Type.NULL
        NUMMULTIRANGE = exp.DataType.Type.NUMMULTIRANGE
        NUMRANGE = exp.DataType.Type.NUMRANGE
        NVARCHAR = exp.DataType.Type.NVARCHAR
        OBJECT = exp.DataType.Type.OBJECT
        RANGE = exp.DataType.Type.RANGE
        ROWVERSION = exp.DataType.Type.ROWVERSION
        SERIAL = exp.DataType.Type.SERIAL
        SET = exp.DataType.Type.SET
        SMALLDATETIME = exp.DataType.Type.SMALLDATETIME
        SMALLINT = exp.DataType.Type.SMALLINT
        SMALLMONEY = exp.DataType.Type.SMALLMONEY
        SMALLSERIAL = exp.DataType.Type.SMALLSERIAL
        STRUCT = exp.DataType.Type.STRUCT
        SUPER = exp.DataType.Type.SUPER
        TEXT = exp.DataType.Type.TEXT
        TINYBLOB = exp.DataType.Type.TINYBLOB
        TINYTEXT = exp.DataType.Type.TINYTEXT
        TIME = exp.DataType.Type.TIME
        TIMETZ = exp.DataType.Type.TIMETZ
        TIME_NS = exp.DataType.Type.TIME_NS
        TIMESTAMP = exp.DataType.Type.TIMESTAMP
        TIMESTAMPNTZ = exp.DataType.Type.TIMESTAMPNTZ
        TIMESTAMPLTZ = exp.DataType.Type.TIMESTAMPLTZ
        TIMESTAMPTZ = exp.DataType.Type.TIMESTAMPTZ
        TIMESTAMP_S = exp.DataType.Type.TIMESTAMP_S
        TIMESTAMP_MS = exp.DataType.Type.TIMESTAMP_MS
        TIMESTAMP_NS = exp.DataType.Type.TIMESTAMP_NS
        TINYINT = exp.DataType.Type.TINYINT
        TSMULTIRANGE = exp.DataType.Type.TSMULTIRANGE
        TSRANGE = exp.DataType.Type.TSRANGE
        TSTZMULTIRANGE = exp.DataType.Type.TSTZMULTIRANGE
        TSTZRANGE = exp.DataType.Type.TSTZRANGE
        UBIGINT = exp.DataType.Type.UBIGINT
        UINT = exp.DataType.Type.UINT
        UINT128 = exp.DataType.Type.UINT128
        UINT256 = exp.DataType.Type.UINT256
        UMEDIUMINT = exp.DataType.Type.UMEDIUMINT
        UDECIMAL = exp.DataType.Type.UDECIMAL
        UDOUBLE = exp.DataType.Type.UDOUBLE
        UNION = exp.DataType.Type.UNION
        UNKNOWN = exp.DataType.Type.UNKNOWN
        USERDEFINED = exp.DataType.Type.USERDEFINED
        USMALLINT = exp.DataType.Type.USMALLINT
        UTINYINT = exp.DataType.Type.UTINYINT
        UUID = exp.DataType.Type.UUID
        VARBINARY = exp.DataType.Type.VARBINARY
        VARCHAR = exp.DataType.Type.VARCHAR
        VARIANT = exp.DataType.Type.VARIANT
        VECTOR = exp.DataType.Type.VECTOR
        XML = exp.DataType.Type.XML
        YEAR = exp.DataType.Type.YEAR
        TDIGEST = exp.DataType.Type.TDIGEST

else:
    QueryTestType = Enum(
        "QueryTestType",
        {t.name: t for t in exp.DataType.Type},
    )
    # What `help` and the reference site show.
    QueryTestType.__doc__ = """The SQL types `types` can name, as enum members: ``QueryTestType.DATE``.

One member per type, named in upper case (``BIGINT``, ``DECIMAL``,
``TIMESTAMPTZ``, ...). A member carries no parameters: for ``DECIMAL(18, 2)``
or ``VARCHAR(10)``, give the type as a string.

The common ones, and the Python values to write under each. Those
marked *inferred* are the type a column gets from its values, with
nothing in `types`:

| Member | Python values |
|---|---|
| `BIGINT`, `INT` | `int` |
| `DOUBLE` | `float` (inferred) |
| `DECIMAL` | `Decimal`, or a string such as `"19.99"` |
| `VARCHAR`, `TEXT` | `str` |
| `BOOLEAN` | `bool` |
| `DATE` | `datetime.date` (inferred), or `"2024-01-31"` |
| `TIMESTAMP` | `datetime.datetime` without a time zone (inferred), or a string |
| `TIMESTAMPTZ` | `datetime.datetime` with a time zone (inferred), or a string |
| `TIME` | `datetime.time` |
| `INTERVAL` | `datetime.timedelta` |
| `UUID` | `uuid.UUID`, or a string |
| `JSON` | a string of JSON |

A `Decimal` column is inferred as the narrowest `DECIMAL` that holds
its values. A list or dict needs its full type as a string, such as
``"INT[]"``.
"""  # noqa: E501

SchemaType = QueryTestType | str
"""What a mock's `types` may give as a column's type.

A `QueryTestType` member, or a type string read in the query's source
dialect, which may carry parameters: ``"NUMERIC(18, 2)"``, ``"VARCHAR(10)"``,
``"INT[]"``.
"""
