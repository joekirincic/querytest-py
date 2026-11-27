from __future__ import annotations

import tomllib
from importlib.metadata import version
from pathlib import Path

import querytest


def test_version_matches_package_metadata_and_pyproject() -> None:
    pyproject = Path(__file__).parents[1] / "pyproject.toml"
    declared = tomllib.loads(pyproject.read_text())["project"]["version"]
    assert querytest.__version__ == version("querytest") == declared
