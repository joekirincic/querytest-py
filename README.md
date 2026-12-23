# querytest

<p align="left"><img src="https://raw.githubusercontent.com/joekirincic/querytest-py/main/assets/logo.png" height="139" alt="" /></p>

[![CI](https://github.com/joekirincic/querytest-py/actions/workflows/ci.yml/badge.svg)](https://github.com/joekirincic/querytest-py/actions/workflows/ci.yml)
[![Docs](https://img.shields.io/badge/docs-site-blue)](https://joekirincic.github.io/querytest-py/)
[![PyPI](https://img.shields.io/pypi/v/querytest)](https://pypi.org/project/querytest/)
![Python versions](https://img.shields.io/badge/python-3.12%20%7C%203.13%20%7C%203.14-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](https://github.com/joekirincic/querytest-py/blob/main/LICENSE)

A SQL query can run without an error and still give the wrong answer.
querytest lets you test a query the way you test a function: write a few rows
for each table it reads, and the rows it should return.

## Install

```bash
uv add --dev "querytest[duckdb]" pytest
```

Or `pip install "querytest[duckdb]" pytest`. The `duckdb` extra is the database
your tests run on. You don't need it if you always pass your own connection.

## A first test

This query should count each customer's orders. Save it with its test as
`test_orders.py`:

```python
from querytest import assert_query_result

ORDERS_PER_CUSTOMER = """
SELECT c.name, COUNT(*) AS orders
FROM shop.customers AS c
LEFT JOIN shop.orders AS o ON o.customer_id = c.id
GROUP BY c.name
ORDER BY c.name
"""


def test_a_customer_with_no_orders_counts_zero():
    assert_query_result(
        ORDERS_PER_CUSTOMER,
        mocks={
            "shop.customers": [
                {"id": 1, "name": "Ann"},
                {"id": 2, "name": "Bo"},
            ],
            "shop.orders": [
                {"id": 10, "customer_id": 1},
                {"id": 11, "customer_id": 1},
            ],
        },
        expected=[
            {"name": "Ann", "orders": 2},
            {"name": "Bo", "orders": 0},
        ],
        source_dialect="postgres",
    )
```

Run `uv run pytest`, and the test finds a bug:

```text
AssertionError: The query's rows differ from `expected`.

Row 2, 'orders': actual 1, expected 0
```

`COUNT(*)` counts the row that the `LEFT JOIN` keeps for Bo. Change it to
`COUNT(o.id)`, and the test passes.

## How it works

querytest rewrites the query so that each table you mock becomes a CTE holding
your rows. The result is one statement that needs no tables, so there is no
schema to set up and nothing to clean up. By default it runs on an in-memory
DuckDB database, translated from your dialect. Pass `connection=` to run it on
your own database instead.

`run_mocked` returns the rows instead of comparing them, `render_mocked` returns
the rewritten SQL, and `select_cte="name"` tests one CTE of a longer query.
Mocks can also be pandas or polars DataFrames.

## When to use it

- **Good for:** the logic of a `SELECT` (joins, filters, grouping, window
  functions), on a handful of rows.
- **Not for:** checking the quality of real data, testing statements other than
  `SELECT`, or measuring performance.
- **In a dbt project:** dbt's own unit tests are the natural choice for models.

**How far to trust it.** On DuckDB, a test is as good as the translation from
your dialect. Postgres translations are checked against a real Postgres.
Snowflake, BigQuery and Redshift ones are checked against the engines'
documentation. Other dialects are mostly unchecked. [How well each dialect is
supported](https://joekirincic.github.io/querytest-py/user-guide/dialects.html#how-well-each-dialect-is-supported)
has the details and the known problems. For the queries that matter most, run
the same tests on your own database too.

## Where next

- [Get started](https://joekirincic.github.io/querytest-py/user-guide/get-started.html):
  the example above step by step, and common mistakes.
- [Testing with pytest](https://joekirincic.github.io/querytest-py/user-guide/testing-with-pytest.html):
  a test suite for a project, with `.sql` files and CI.
- [Mocks and column types](https://joekirincic.github.io/querytest-py/user-guide/mocks-and-column-types.html):
  when a column needs a type, and what the errors mean.
- [Recipes](https://joekirincic.github.io/querytest-py/user-guide/recipes.html):
  the rewritten SQL, project-wide defaults, logging and time zones.
- [Dialects](https://joekirincic.github.io/querytest-py/user-guide/dialects.html):
  dialect names, translation, and how well each is supported.
- [What a passing test shows](https://joekirincic.github.io/querytest-py/user-guide/what-a-passing-test-shows.html):
  what a green test doesn't cover.
- [Reference](https://joekirincic.github.io/querytest-py/reference/): every
  function, option and error.

Using R? See [querytest for R](https://joekirincic.github.io/querytest-r/).
