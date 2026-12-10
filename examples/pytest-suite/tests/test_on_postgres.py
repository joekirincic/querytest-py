"""Tests on a real Postgres. Skipped unless DATABASE_URL is set."""

from datetime import date
from decimal import Decimal


def test_revenue_on_postgres(run_sql_on_postgres):
    late_order = {
        "id": 1,
        "status": "paid",
        "created_at": "2024-03-01 23:30:00+00",
        "amount": "20.00",
    }
    rows = run_sql_on_postgres(
        "daily_revenue",
        mocks={
            "shop.orders": [late_order],
            "shop.refunds": [{"order_id": 1, "amount": "2.50"}],
        },
        schemas={
            "shop.orders": {"created_at": "TIMESTAMPTZ", "amount": "NUMERIC(10, 2)"},
            "shop.refunds": {"amount": "NUMERIC(10, 2)"},
        },
    )
    assert rows == [{"day": date(2024, 3, 1), "revenue": Decimal("17.50")}]
