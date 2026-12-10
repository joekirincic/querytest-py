from decimal import Decimal

from querytest import assert_query_result, run_mocked

SQL = "SELECT AVG(a) AS mean FROM t"
mocks = {"t": [{"a": 1}, {"a": 2}, {"a": 2}]}

# Postgres returns AVG of integers as numeric, which psycopg gives as a
# Decimal. DuckDB returns a DOUBLE.
(row,) = run_mocked(SQL, mocks, "postgres")
assert isinstance(row["mean"], float)
assert row["mean"] != Decimal("1.6666666666666667")  # == between them is exact

# assert_query_result compares numbers by value, so either passes there.
assert_query_result(SQL, mocks, [{"mean": Decimal("1.6666666666666667")}], "postgres")
