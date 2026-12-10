from querytest import run_mocked

# DuckDB sorts text by its bytes: every upper-case letter before any lower-case.
rows = run_mocked(
    "SELECT name FROM people ORDER BY name",
    {"people": [{"name": "adam"}, {"name": "Zoe"}, {"name": "bob"}]},
    "postgres",
)
assert [row["name"] for row in rows] == ["Zoe", "adam", "bob"]
# Postgres with a linguistic collation (en-US) gives adam, bob, Zoe.
