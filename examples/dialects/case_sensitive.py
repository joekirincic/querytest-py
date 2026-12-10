from querytest import analyze

plan = analyze(
    "SELECT * FROM Orders JOIN orders ON TRUE",
    mocks={"Orders": [{"id": 1}]},
    source_dialect="duckdb, normalization_strategy = case_sensitive",
)
assert plan.mocked == {"Orders"}
assert plan.passthrough == {"orders"}
