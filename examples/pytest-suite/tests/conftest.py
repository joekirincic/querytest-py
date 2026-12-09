import os
from pathlib import Path

import duckdb
import pytest
from querytest import render_mocked

SQL_DIR = Path(__file__).parent.parent / "sql"
SNAPSHOT_DIR = Path(__file__).parent / "snapshots"

# The dialect the .sql files are written in: "postgres", "bigquery", ...
SOURCE_DIALECT = "postgres"


def render(name, mocks, target_dialect, *, schemas=None, select_cte=None):
    """sql/<name>.sql with its tables replaced by mocks, in `target_dialect`."""
    return render_mocked(
        (SQL_DIR / f"{name}.sql").read_text(),
        mocks,
        SOURCE_DIALECT,
        target_dialect=target_dialect,
        schemas=schemas,
        strict=True,
        strict_translation=True,
        select_cte=select_cte,
        pretty=True,
    )


def make_runner(connection, target_dialect):
    def run(name, mocks, *, schemas=None, select_cte=None, params=None):
        sql = render(
            name, mocks, target_dialect, schemas=schemas, select_cte=select_cte
        )
        print(sql)  # pytest shows captured output only when a test fails
        cursor = connection.cursor()
        cursor.execute(sql, params)
        columns = [d[0] for d in cursor.description]
        return [dict(zip(columns, row)) for row in cursor.fetchall()]

    return run


@pytest.fixture(scope="session")
def duckdb_connection():
    connection = duckdb.connect()
    # GLOBAL: each query runs on connection.cursor(), which in DuckDB is a
    # new connection that doesn't inherit a plain SET.
    connection.execute("SET GLOBAL TimeZone = 'UTC'")
    yield connection
    connection.close()


@pytest.fixture
def run_sql(duckdb_connection):
    return make_runner(duckdb_connection, "duckdb")


@pytest.fixture
def render_sql():
    def render_for_duckdb(name, mocks, **kwargs):
        return render(name, mocks, "duckdb", **kwargs)

    return render_for_duckdb


@pytest.fixture
def snapshot():
    def check(name, text):
        path = SNAPSHOT_DIR / f"{name}.sql"
        if os.environ.get("UPDATE_SNAPSHOTS"):
            path.write_text(text + "\n")
        assert path.exists(), "no snapshot yet: rerun with UPDATE_SNAPSHOTS=1"
        assert path.read_text() == text + "\n"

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
    return make_runner(postgres_connection, "postgres")
