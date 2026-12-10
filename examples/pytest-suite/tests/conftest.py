import os
from pathlib import Path

import duckdb
import pytest
from querytest import analyze, run_mocked

SQL_DIR = Path(__file__).parent.parent / "sql"
SNAPSHOT_DIR = Path(__file__).parent / "snapshots"

# The dialect the .sql files are written in: "postgres", "bigquery", ...
SOURCE_DIALECT = "postgres"


def load_sql(name):
    return (SQL_DIR / f"{name}.sql").read_text()


def duckdb_sql(name, mocks, *, schemas=None, select_cte=None):
    """The SQL that run_sql runs on DuckDB, formatted for reading."""
    plan = analyze(
        load_sql(name), mocks, source_dialect=SOURCE_DIALECT, schemas=schemas
    )
    return plan.to_sql("duckdb", select_cte=select_cte, pretty=True)


@pytest.fixture(scope="session")
def duckdb_connection():
    connection = duckdb.connect()
    # A connection you open uses the machine's time zone; pin it.
    connection.execute("SET TimeZone = 'UTC'")
    yield connection
    connection.close()


@pytest.fixture
def run_sql(duckdb_connection):
    def run(name, mocks, *, schemas=None, select_cte=None, strict_translation=True):
        # run_mocked doesn't show the SQL it ran (#33), so print the same
        # query. pytest shows captured output only when a test fails.
        print(duckdb_sql(name, mocks, schemas=schemas, select_cte=select_cte))
        return run_mocked(
            load_sql(name),
            mocks,
            SOURCE_DIALECT,
            schemas=schemas,
            select_cte=select_cte,
            strict=True,
            strict_translation=strict_translation,
            connection=duckdb_connection,
        )

    return run


@pytest.fixture
def run_sql_with_params(duckdb_connection):
    """For queries with bind parameters, which run_mocked can't pass yet (#30)."""

    def run(name, mocks, params, *, schemas=None):
        plan = analyze(
            load_sql(name), mocks, source_dialect=SOURCE_DIALECT, schemas=schemas
        )
        assert not plan.unused_mocks, f"mocks that match no table: {plan.unused_mocks}"
        assert not plan.translation_gaps("duckdb"), plan.translation_gaps("duckdb")
        sql = plan.to_sql("duckdb", pretty=True)
        print(sql)
        cursor = duckdb_connection.execute(sql, params)
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    return run


@pytest.fixture
def snapshot():
    def check(name, mocks, *, schemas=None):
        sql = duckdb_sql(name, mocks, schemas=schemas) + "\n"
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
def run_sql_on_postgres(postgres_connection):
    def run(name, mocks, *, schemas=None):
        return run_mocked(
            load_sql(name),
            mocks,
            SOURCE_DIALECT,
            schemas=schemas,
            strict=True,
            connection=postgres_connection,
        )

    return run
