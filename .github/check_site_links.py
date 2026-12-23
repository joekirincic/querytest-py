"""Fail when a link inside the built site has no target.

Reads every page of the site and checks that each relative link names a file
that was built, and each `#fragment` an element on that page. Quarto and Great
Docs only warn about some of these, and not at all about a missing fragment.

Run after a build: `python .github/check_site_links.py great-docs/_site`.
"""

from __future__ import annotations

import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit


class Page(HTMLParser):
    """The ids and links of one page."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.ids: set[str] = set()
        self.links: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        for name, value in attrs:
            if value is None:
                continue
            if name == "id" or (tag == "a" and name == "name"):
                self.ids.add(value)
            elif name == "href" and tag == "a":
                self.links.append(value)


def broken_links(site: Path) -> tuple[list[str], int]:
    """A line for each broken link, and how many links were checked."""
    site = site.resolve()
    pages = {p: Page(p.read_text(encoding="utf-8")) for p in site.rglob("*.html")}
    broken, checked = [], 0
    for path, page in pages.items():
        for link in page.links:
            url = urlsplit(link)
            if url.scheme or url.netloc:
                continue
            checked += 1
            where = f"{path.relative_to(site)}: {link}"
            target = path
            if url.path:
                base = site if url.path.startswith("/") else path.parent
                target = (base / unquote(url.path).lstrip("/")).resolve()
                if target.is_dir():
                    target /= "index.html"
            if not target.is_file():
                broken.append(f"{where} (no such file)")
            elif url.fragment and target in pages:
                # "#top" is the top of the page, with or without such an id.
                fragment = unquote(url.fragment)
                if fragment != "top" and fragment not in pages[target].ids:
                    broken.append(f"{where} (no such anchor)")
    return sorted(set(broken)), checked


if __name__ == "__main__":
    broken, checked = broken_links(Path(sys.argv[1]))
    if not checked:
        raise SystemExit(f"No links found in {sys.argv[1]}. Is it a built site?")
    if broken:
        print(*broken, sep="\n")
        raise SystemExit(f"{len(broken)} broken links of {checked} checked.")
    print(f"{checked} links checked, none broken.")
