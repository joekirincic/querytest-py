from decimal import Decimal

import pytest


# NUMERIC without a precision is a translation gap: unbounded in Postgres,
# DECIMAL(18, 3) on DuckDB. Amounts have two decimal places, so three hold
# every total exactly, and this test accepts the gap.
@pytest.mark.filterwarnings("ignore::querytest.TranslationGapWarning")
def test_totals_of_paid_orders(check_sql):
    check_sql(
        "customer_totals",
        mocks={
            "shop.orders": [
                {"customer_id": 7, "status": "paid", "amount": "19.99"},
                {"customer_id": 7, "status": "paid", "amount": "5.01"},
                {"customer_id": 8, "status": "pending", "amount": "1.00"},
            ],
        },
        expected=[{"customer_id": 7, "total": Decimal("25.00")}],
        schemas={"shop.orders": {"amount": "NUMERIC(10, 2)"}},
        strict_translation=False,
    )
