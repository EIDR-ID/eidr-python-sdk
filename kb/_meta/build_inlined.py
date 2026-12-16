"""Resolve {include: slug} markers by inlining includes/slug.md.

Writes build/articles/*.md with every include marker replaced by the
fragment's content (leading HTML-comment header stripped). Run from the
package root:

    python _meta/build_inlined.py

Pass a package root to build another package with the same layout:

    python kb/_meta/build_inlined.py OTHER_PACKAGE
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
ARTICLES = ROOT / "articles"
INCLUDES = ROOT / "includes"
BUILD = ROOT / "build" / "articles"

INCLUDE_RE = re.compile(r"\{include:\s*([a-z0-9-]+)\s*\}")
LEADING_COMMENT_RE = re.compile(r"^<!--.*?-->\s*", re.DOTALL)


def load_fragment(slug: str) -> str | None:
    path = INCLUDES / f"{slug}.md"
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    return LEADING_COMMENT_RE.sub("", text).strip()


def main() -> int:
    if not ARTICLES.is_dir():
        print(f"error: {ARTICLES} not found; run from package root", file=sys.stderr)
        return 2
    BUILD.mkdir(parents=True, exist_ok=True)

    unresolved: list[str] = []
    count = 0
    for article in sorted(ARTICLES.glob("*.md")):
        text = article.read_text(encoding="utf-8")

        def repl(m: re.Match[str]) -> str:
            slug = m.group(1)
            frag = load_fragment(slug)
            if frag is None:
                unresolved.append(f"{article.name}: {slug}")
                return m.group(0)
            return frag

        out = INCLUDE_RE.sub(repl, text)
        (BUILD / article.name).write_text(out, encoding="utf-8")
        count += 1

    print(f"wrote {count} inlined articles to {BUILD}")
    if unresolved:
        print("\nUNRESOLVED INCLUDES:")
        for u in unresolved:
            print(f"  {u}")
        return 1
    print("all includes resolved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
