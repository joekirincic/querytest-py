"""Which commit the documentation site is built from (.github/site_root.py)."""

from __future__ import annotations

import runpy
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / ".github" / "site_root.py"

PYPROJECT = """[project]
version = "{version}"
dependencies = [
    "{dependency}",
]
"""


class Repo:
    """A throwaway git repository holding a small package."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.path, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(
        self,
        code: str,
        *,
        readme: str = "",
        version: str = "1.0.0",
        dependency: str = "sqlglot>=30",
    ) -> str:
        package = self.path / "src" / "querytest"
        package.mkdir(parents=True, exist_ok=True)
        (package / "api.py").write_text(code)
        (self.path / "README.md").write_text(readme)
        (self.path / "pyproject.toml").write_text(
            PYPROJECT.format(version=version, dependency=dependency)
        )
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "a commit")
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Repo:
    monkeypatch.chdir(tmp_path)
    repo = Repo(tmp_path)
    repo.commit('def f():\n    """Old."""\n    return 1\n')
    repo.git("tag", "v1.0.0")
    return repo


def site_root() -> str:
    return runpy.run_path(str(SCRIPT))["site_root"]()[0]


def test_the_release_itself(repo: Repo) -> None:
    assert site_root() == repo.git("rev-parse", "HEAD")


def test_docs_and_docstring_changes_are_published(repo: Repo) -> None:
    docs = repo.commit(
        '# A comment.\ndef f():\n    """New."""\n    return 1\nf.__doc__ = "x"\n',
        readme="new",
    )
    assert site_root() == docs


@pytest.mark.parametrize(
    "change",
    [
        {"code": "def f():\n    return 2\n"},
        {"code": "def f():\n    return 1\n", "dependency": "sqlglot>=31"},
        # A release that is merged and not yet tagged is not on PyPI either.
        {"code": "def f():\n    return 1\n", "version": "1.1.0"},
    ],
    ids=["code", "dependency", "version"],
)
def test_the_root_stops_before_an_unreleased_change(repo: Repo, change) -> None:
    docs = repo.commit("def f():\n    return 1\n", readme="new")
    repo.commit(**change)
    later = repo.commit(**change, readme="newer")
    assert site_root() == docs
    repo.git("tag", "v1.1.0")
    assert site_root() == later


def test_a_docs_branch_for_the_release_wins(repo: Repo) -> None:
    repo.commit("def f():\n    return 2\n")
    # As a checkout of `main` on GitHub Actions has it: a remote branch.
    repo.git("update-ref", "refs/remotes/origin/docs/v1.0.0", "v1.0.0")
    assert site_root() == repo.git("rev-parse", "v1.0.0")
