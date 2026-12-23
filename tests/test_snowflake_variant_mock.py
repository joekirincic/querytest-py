"""Snowflake semi-structured values in mocked tables."""

import json

import pytest

import querytest as q


@pytest.mark.parametrize("schema_type", ["VARIANT", "OBJECT", "JSON"])
@pytest.mark.parametrize("value", [{"status": "OK"}, '{"status": "OK"}'])
def test_snowflake_object_values(schema_type, value):
    rows = q.run_mocked(
        "SELECT payload FROM e",
        {"e": q.mock_table([{"payload": value}], types={"payload": schema_type})},
        "snowflake",
    )
    assert json.loads(rows[0]["payload"]) == {"status": "OK"}


@pytest.mark.parametrize("schema_type", ["VARIANT", "OBJECT", "JSON"])
def test_nested_data_and_null(schema_type):
    payload = {"items": [1, None, {"quote": "'yes%"}], "flag": True}
    rows = q.run_mocked(
        "SELECT payload FROM e",
        {
            "e": q.mock_table(
                [{"payload": payload}, {"payload": None}],
                types={"payload": schema_type},
            )
        },
        "snowflake",
    )
    assert json.loads(rows[0]["payload"]) == payload
    assert rows[1]["payload"] is None


def test_empty_object_typed_mock():
    assert (
        q.run_mocked(
            "SELECT payload FROM e",
            {"e": q.mock_table([], types={"payload": "OBJECT"})},
            "snowflake",
        )
        == []
    )


@pytest.mark.parametrize("schema_type", ["VARIANT", "OBJECT", "JSON"])
def test_many_mock_rows_use_the_same_json_encoding(schema_type):
    values = [{"n": i, "nested": [None, {"s": "x'y"}]} for i in range(25)]
    rows = q.run_mocked(
        "SELECT payload FROM e",
        {
            "e": q.mock_table(
                [{"payload": v} for v in values], types={"payload": schema_type}
            )
        },
        "snowflake",
    )
    assert [json.loads(row["payload"]) for row in rows] == values


def test_non_json_values_report_a_querytest_error():
    with pytest.raises(q.UnsupportedColumnError, match="cannot encode value as JSON"):
        q.run_mocked(
            "SELECT payload FROM e",
            {
                "e": q.mock_table(
                    [{"payload": {"x": float("nan")}}], types={"payload": "VARIANT"}
                )
            },
            "snowflake",
        )
