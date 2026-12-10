import os
from pathlib import Path

import duckdb
import pytest
import querytest
from querytest import analyze, assert_query_result

SQL_DIR = Path(__file__).parent.parent / "sql"
SNAPSHOT_DIR = Path(__file__).parent / "snapshots"

# The dialect the .sql files are written in: "postgres", "bigquery", ...
SOURCE_DIALECT = "postgres"


def load_sql(name):
    return (SQL_DIR / f"{name}.sql").read_text()


def make_checker(connection):
    def check(name, mocks, expected, **kwargs):
        """Assert that sql/<name>.sql, run against `mocks`, returns `expected`."""
        __tracebackhide__ = True  # pytest: show the test's line, not this one
        return assert_query_result(
            load_sql(name), mocks, expected, connection=connection, **kwargs
        )

    return check


@pytest.fixture(scope="session", autouse=True)
def querytest_defaults():
    # Arguments every call would repeat. The shared connection below is still
    # passed explicitly: a `connection` option is a factory, and querytest
    # closes the connection it makes after each call.
    with querytest.options(source_dialect=SOURCE_DIALECT, strict_translation=True):
        yield


@pytest.fixture(scope="session")
def duckdb_connection():
    connection = duckdb.connect()
    # A connection you open uses the machine's time zone; pin it.
    connection.execute("SET TimeZone = 'UTC'")
    yield connection
    connection.close()


@pytest.fixture
def check_sql(duckdb_connection):
    return make_checker(duckdb_connection)


@pytest.fixture
def snapshot():
    def check(name, mocks, *, schemas=None):
        plan = analyze(load_sql(name), mocks, schemas=schemas)
        sql = plan.to_sql("duckdb", pretty=True) + "\n"
        path = SNAPSHOT_DIR / f"{name}.sql"
        if os.environ.get("UPDATE_SNAPSHOTS"):
            path.write_text(sql)
        assert path.exists(), "no snapshot yet: rerun with UPDATE_SNAPSHOTS=1"
        assert path.read_text() == sql

    return check


@pytest.fixture(scope="session")
def postgres_connection():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("set DATABASE_URL to run the Postgres tests")
    import psycopg

    # autocommit: otherwise one failing query aborts the transaction, and
    # every later query on the connection fails with it.
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute("SET TIME ZONE 'UTC'")
        yield connection


@pytest.fixture
def check_sql_on_postgres(postgres_connection):
    return make_checker(postgres_connection)
