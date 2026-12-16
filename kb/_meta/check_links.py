"""Validate cross-links and include markers across the KB package.

Checks that every [text](slug) link target and every {include: slug}
marker resolves to a file in the package. Run from the package root:

    python _meta/check_links.py

Pass a package root to check another package with the same layout:

    python kb/_meta/check_links.py OTHER_PACKAGE

Exit code 0 if clean, 1 if any dangling references are found.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
ARTICLES = ROOT / "articles"
INCLUDES = ROOT / "includes"

INCLUDE_RE = re.compile(r"\{include:\s*([a-z0-9-]+)\s*\}")
# Markdown links whose target is a bare slug (no scheme, no path, no anchor-only).
LINK_RE = re.compile(r"\[[^\]]+\]\(([a-z0-9-]+)\)")


def article_slugs() -> set[str]:
    # Slug = filename minus the NN- prefix and .md suffix.
    slugs = set()
    for p in ARTICLES.glob("*.md"):
        name = p.stem
        name = re.sub(r"^\d+-", "", name)
        slugs.add(name)
    return slugs


def include_slugs() -> set[str]:
    return {p.stem for p in INCLUDES.glob("*.md")}


def main() -> int:
    if not ARTICLES.is_dir():
        print(f"error: {ARTICLES} not found; run from package root", file=sys.stderr)
        return 2

    known_articles = article_slugs()
    known_includes = include_slugs()

    bad_links: list[str] = []
    bad_includes: list[str] = []
    link_count = 0
    include_count = 0

    for article in sorted(ARTICLES.glob("*.md")):
        text = article.read_text(encoding="utf-8")
        for m in LINK_RE.finditer(text):
            target = m.group(1)
            link_count += 1
            if target not in known_articles:
                bad_links.append(f"{article.name}: -> {target}")
        for m in INCLUDE_RE.finditer(text):
            slug = m.group(1)
            include_count += 1
            if slug not in known_includes:
                bad_includes.append(f"{article.name}: {{include: {slug}}}")

    print(
        f"checked {link_count} cross-links and {include_count} include markers "
        f"across {len(list(ARTICLES.glob('*.md')))} articles"
    )
    print(f"known articles: {len(known_articles)}, known includes: {len(known_includes)}")

    ok = True
    if bad_links:
        ok = False
        print("\nDANGLING CROSS-LINKS (target slug not found):")
        for b in sorted(set(bad_links)):
            print(f"  {b}")
    if bad_includes:
        ok = False
        print("\nUNRESOLVED INCLUDE MARKERS:")
        for b in sorted(set(bad_includes)):
            print(f"  {b}")

    if ok:
        print("\nAll cross-links and includes resolve.")
        return 0
    print("\nFAILED: fix the references above.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
