from datetime import date
from decimal import Decimal

SCHEMAS = {
    "shop.orders": {"created_at": "TIMESTAMPTZ", "amount": "NUMERIC(10, 2)"},
    "shop.refunds": {"order_id": "INTEGER", "amount": "NUMERIC(10, 2)"},
}


def order(id, created_at, amount, status="paid"):
    return {"id": id, "status": status, "created_at": created_at, "amount": amount}


def test_revenue_is_net_of_refunds(run_sql):
    rows = run_sql(
        "daily_revenue",
        mocks={
            "shop.orders": [
                order(1, "2024-03-01 09:00:00+00", "20.00"),
                order(2, "2024-03-01 17:00:00+00", "5.00"),
                order(3, "2024-03-01 18:00:00+00", "99.00", status="pending"),
            ],
            "shop.refunds": [
                {"order_id": 1, "amount": "1.50"},
                {"order_id": 1, "amount": "1.00"},
            ],
        },
        schemas=SCHEMAS,
    )
    assert rows == [{"day": date(2024, 3, 1), "revenue": Decimal("22.50")}]


def test_days_are_utc_days(run_sql):
    rows = run_sql(
        "daily_revenue",
        mocks={
            "shop.orders": [order(1, "2024-03-01 23:30:00+00", "10.00")],
            "shop.refunds": [],
        },
        schemas=SCHEMAS,
    )
    assert rows == [{"day": date(2024, 3, 1), "revenue": Decimal("10.00")}]


def test_refunds_are_summed_per_order(run_sql):
    rows = run_sql(
        "daily_revenue",
        mocks={
            "shop.orders": [order(1, "2024-03-01 09:00:00+00", "20.00")],
            "shop.refunds": [
                {"order_id": 1, "amount": "1.50"},
                {"order_id": 1, "amount": "1.00"},
            ],
        },
        schemas=SCHEMAS,
        select_cte="refunds_by_order",
    )
    assert rows == [{"order_id": 1, "refunded": Decimal("2.50")}]


def test_rewritten_sql(render_sql, snapshot):
    sql = render_sql(
        "daily_revenue",
        mocks={
            "shop.orders": [order(1, "2024-03-01 09:00:00+00", "20.00")],
            "shop.refunds": [{"order_id": 1, "amount": "1.50"}],
        },
        schemas=SCHEMAS,
    )
    snapshot("daily_revenue", sql)
