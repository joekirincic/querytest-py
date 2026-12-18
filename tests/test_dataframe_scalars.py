"""Mock rows containing optional pandas and NumPy scalar types."""

import math

import pytest

import querytest as q


def test_numpy_scalars():
    np = pytest.importorskip("numpy")
    row = {"i": np.int64(3), "f": np.float32(1.5), "b": np.bool_(True)}
    assert q.run_mocked("select * from t", {"t": [row]}, "databricks") == [
        {"i": 3, "f": 1.5, "b": True}
    ]
    assert isinstance(row["i"], np.int64)


@pytest.mark.parametrize("sentinel", ["NaT", "NA"])
def test_pandas_missing_values(sentinel):
    pd = pytest.importorskip("pandas")
    rows = [{"a": getattr(pd, sentinel)}, {"a": 1}]
    assert q.run_mocked("select count(a) as n from t", {"t": rows}, "databricks") == [
        {"n": 1}
    ]


def test_dataframe_hint():
    pd = pytest.importorskip("pandas")
    with pytest.raises(q.InvalidMocksError, match="to_dict"):
        q.run_mocked("select * from t", {"t": pd.DataFrame({"a": [1]})}, "databricks")


def test_float_nan_stays_nan():
    rows = q.run_mocked("select a from t", {"t": [{"a": float("nan")}]}, "databricks")
    assert math.isnan(rows[0]["a"])


def test_nat_needs_a_schema_like_none():
    pd = pytest.importorskip("pandas")
    mocks = {"t": [{"ts": pd.NaT}]}
    with pytest.raises(q.MissingSchemaError):
        q.run_mocked("select * from t", mocks, "databricks")
    assert q.run_mocked(
        "select * from t", mocks, "databricks", schemas={"t": {"ts": "TIMESTAMP"}}
    ) == [{"ts": None}]
