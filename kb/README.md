# EIDR Python SDK Knowledge Base

A Confluence-ready documentation package for the EIDR Python SDK,
built as topic-specific, cross-linked articles with reusable include
fragments — not monolithic manuals.

## What this is

- **Two reader paths** through one article pool: a guided path for
  readers new to EIDR and Python, and a fast path for experienced
  Python developers who want only the EIDR specifics.
- **Topic-specific articles** sized to answer the questions a reader
  actually searches for.
- **Cross-linked** so an implementer can assemble a full picture
  without being sent to other manuals.
- **Include fragments** that hold repeated facts (auth formula,
  install commands, ID rules, and so on) in exactly one place.

## Where to start

1. Read `_meta/ARCHITECTURE.md` — the master plan. It defines the
   article inventory, the two paths, the link topology, and the
   include set.
2. Read `articles/00-documentation-map.md` — the index of every article.

## Layout

```
articles/     KB articles, one per file (NN-slug.md; NN sets tree order)
includes/     reusable fragments (inc-slug.md), maintained once
_meta/        ARCHITECTURE and the tooling
README.md     this file
```

## Tooling

From the package root:

```bash
python _meta/check_links.py      # validate cross-links and include markers
python _meta/build_inlined.py    # produce build/ with includes inlined (Route B)
```

`check_links.py` reports any dangling cross-link or unresolved
include.

## Maintenance rule

A fact that repeats, or is costly to get wrong, lives in `includes/`
and nowhere else. Article prose lives in `articles/` and links out
rather than restating. Change a shared fact once, in its fragment.

## Source of truth

These Markdown files are the source of record. Article content is
grounded in the EIDR SDK itself (docstrings, README, STABILITY) and
the EIDR specification documents, with the specs remaining the
wire-level authority. Keep editing here and re-deploy; do not edit
the deployed Confluence copies as the primary source unless you adopt
Confluence as the system of record.
