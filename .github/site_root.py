"""Print the commit whose docs belong at the root of the site.

The site root describes what `pip install querytest` gives, so it is built
from, in this order:

1. The branch `docs/<release tag>`, such as `docs/v0.4.0`, if there is one. It
   is for a docs fix once `main` holds unreleased changes: branch from the
   commit this script prints, commit the fix, push, and run the Docs workflow.
2. The newest commit on `main` whose package code is the release's. Docs-only
   changes, docstrings included, are published as soon as they are merged,
   until the first merge that changes the code.

The release is the highest version tag on `main`. Run from the repository
root, with full history: `python .github/site_root.py`.
"""

from __future__ import annotations

import ast
import re
import subprocess
import sys

PACKAGE = "src/querytest"


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], check=True, capture_output=True, text=True, encoding="utf-8"
    ).stdout


def is_docstring(node: ast.AST) -> bool:
    """Any bare string, since one under an attribute is that attribute's
    docstring, or an assignment to `__doc__`."""
    if isinstance(node, ast.Expr):
        return isinstance(node.value, ast.Constant) and isinstance(
            node.value.value, str
        )
    return isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Attribute) and target.attr == "__doc__"
        for target in node.targets
    )


def without_docstrings(source: str) -> str:
    """The code as a syntax tree: no comments, layout or docstrings."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        for name in ("body", "orelse"):
            block = getattr(node, name, None)
            if isinstance(block, list):
                setattr(node, name, [s for s in block if not is_docstring(s)])
    return ast.dump(tree)


def package_code(commit: str) -> dict[str, str]:
    """What the package at `commit` does: its modules, and what it installs."""
    code = {}
    for path in git("ls-tree", "-r", "--name-only", commit, PACKAGE).splitlines():
        source = git("show", f"{commit}:{path}")
        code[path] = without_docstrings(source) if path.endswith(".py") else source
    pyproject = git("show", f"{commit}:pyproject.toml")
    for name in ("dependencies", "duckdb", "version", "requires-python"):
        found = re.search(rf"^{name} = (\[.*?^\]|.*?$)", pyproject, re.M | re.S)
        code[f"pyproject {name}"] = found[1] if found else ""
    return code


def latest_release(head: str) -> str:
    tags = git("tag", "--merged", head, "--sort=-version:refname", "--list", "v*")
    releases = [t for t in tags.splitlines() if re.fullmatch(r"v\d+(\.\d+)*", t)]
    if not releases:
        raise SystemExit("No version tag on this branch. Is the history shallow?")
    return releases[0]


def site_root(head: str = "HEAD") -> tuple[str, str]:
    """The commit to build the site root from, and why."""
    tag = latest_release(head)
    branch = git(
        "for-each-ref", "--format=%(objectname)", f"refs/remotes/origin/docs/{tag}"
    )
    if branch:
        return branch.strip(), f"the branch docs/{tag}"
    released = package_code(tag)
    commits = git("rev-list", "--first-parent", f"{tag}..{head}").split()
    for commit in commits:
        if package_code(commit) == released:
            return commit, f"the newest commit on main with the code of {tag}"
    return git("rev-parse", f"{tag}^{{commit}}").strip(), f"the release {tag}"


if __name__ == "__main__":
    commit, reason = site_root()
    print(f"Site root: {commit[:9]}, {reason}.", file=sys.stderr)
    print(commit)
