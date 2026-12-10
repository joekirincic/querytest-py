import pytest


# EXTRACT from a TIMESTAMPTZ is a translation gap: DuckDB answers in the
# session's time zone. The duckdb_connection session is UTC, as production is,
# so this test accepts the gap.
@pytest.mark.filterwarnings("ignore::querytest.TranslationGapWarning")
def test_orders_are_counted_by_utc_hour(run_sql):
    rows = run_sql(
        "orders_by_hour",
        mocks={
            "shop.orders": [
                {"status": "paid", "created_at": "2024-03-01 23:30:00+00"},
                {"status": "paid", "created_at": "2024-03-02 23:10:00+00"},
                {"status": "pending", "created_at": "2024-03-02 09:00:00+00"},
            ],
        },
        schemas={"shop.orders": {"created_at": "TIMESTAMPTZ"}},
        strict_translation=False,
    )
    assert rows == [{"hour": 23, "orders": 2}]
