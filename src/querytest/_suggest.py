"""Near-miss suggestions: the table an unused mock was probably meant for, and
the mock an unused schema key was probably meant for. The rules are the R
package's, so the two packages suggest the same names.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from sqlglot import exp

from .matching import normalize_key


def edit_distance(a: str, b: str) -> int:
    """Levenshtein distance, ignoring case."""
    a, b = a.lower(), b.lower()
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def near_names(name: str, candidates: Iterable[str]) -> list[str]:
    """Candidates within a few edits of `name`, nearest first. The threshold
    shrinks for short names, so a three-letter key never "matches" an
    unrelated three-letter table: up to 3 characters, none; up to 5, one
    edit; longer, two."""
    n = len(name)
    max_d = 0 if n <= 3 else 1 if n <= 5 else 2
    if max_d == 0:
        return []
    scored = [(edit_distance(name, c), c) for c in dict.fromkeys(candidates)]
    # Stable on ties: candidates keep their given order.
    return [c for d, c in sorted(scored, key=lambda dc: dc[0]) if d <= max_d]


def key_for(name: str, dialect: str) -> str:
    """A mock key that normalizes to the normalized table name `name`: `name`
    itself when it round-trips, otherwise every part quoted (so a quoted,
    case-sensitive table such as "Orders" gets the key '"Orders"')."""
    try:
        if normalize_key(name, dialect) == name:
            return name
    except ValueError:
        pass
    return ".".join(
        exp.to_identifier(part, quoted=True).sql(dialect=dialect)
        for part in name.split(".")
    )


def _last(name: str) -> str:
    return name.rsplit(".", 1)[-1]


def mock_suggestions(
    unused_mocks: Iterable[str], passthrough: Iterable[str], dialect: str
) -> dict[str, tuple[str, ...]]:
    """For each unused mock (a normalized name), the passthrough tables it was
    probably meant for, as mock keys you could write. The first rule that
    finds any wins: the same table name, the same name ignoring case, a table
    name a few edits away. Unused mocks with no suggestion are left out."""
    tables = sorted(passthrough)
    out: dict[str, tuple[str, ...]] = {}
    for unused in sorted(unused_mocks):
        last = _last(unused)
        near = set(near_names(last, dict.fromkeys(_last(p) for p in tables)))
        for rule in (
            lambda p: _last(p) == last,
            lambda p: _last(p).lower() == last.lower(),
            lambda p: _last(p) in near,
        ):
            hit = [p for p in tables if rule(p)]
            if hit:
                out[unused] = tuple(key_for(p, dialect) for p in hit)
                break
    return out


def schema_suggestions(
    unused_schemas: Iterable[str], mock_labels: Mapping[str, str]
) -> dict[str, tuple[str, ...]]:
    """For each unused schema key (a normalized name), the mock keys, as
    written, a few edits away. `mock_labels` maps each normalized mock name
    to its key as written. Keys with no suggestion are left out."""
    out: dict[str, tuple[str, ...]] = {}
    for unused in sorted(unused_schemas):
        near = near_names(unused, mock_labels)
        if near:
            out[unused] = tuple(dict.fromkeys(mock_labels[n] for n in near))
    return out


def describe_mock_suggestions(suggestions: Mapping[str, tuple[str, ...]]) -> list[str]:
    return [
        f"mock `{unused}` matched no table; did you mean {_quoted_or(near)}?"
        for unused, near in suggestions.items()
    ]


def describe_with_suggestions(
    names: Iterable[str], suggestions: Mapping[str, tuple[str, ...]]
) -> list[str]:
    return [
        f"`{n}`"
        + (f" (did you mean {_quoted_or(suggestions[n])}?)" if n in suggestions else "")
        for n in names
    ]


def _quoted_or(names: Iterable[str]) -> str:
    return " or ".join(f"`{n}`" for n in names)
