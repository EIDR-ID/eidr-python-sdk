# eidr: the official EIDR Python SDK

`README.md` describes the package, `STABILITY.md` the public API contract,
`CONTRIBUTING.md` how to contribute, and `kb/` is the user guide. This file
holds the rules for changing the code.

## The gate

Run all of it after any nontrivial change:

    python -m pytest --no-cov -q
    python -m ruff check src tests
    python -m ruff format --check .
    python -m mypy src/eidr --strict
    python kb/_meta/check_links.py

`python -m eidr_core.vendor check --config vendor.toml` runs in CI as well.
It needs eidr-core installed as a tool, at the commit in `vendor.toml`.

Install with `pip install -e ".[client,digital,aws,dev]"` first, and check that
`python -c "import eidr; print(eidr.__file__)"` points into `src/eidr`. An
installed release is easy to test by mistake.

## Rules

- **`src/eidr/_core` is generated** from
  [eidr-core](https://github.com/EIDR-ID/eidr-core) at the commit in
  `vendor.toml`. Never edit it by hand: fix it there, then move the pin. The
  SDK does not import eidr-core at run time.
- **Fixtures mirror the wire.** Build them from captured response bodies, not
  from what a specification seems to say. Two defects shipped because their
  tests used invented bodies. `src/eidr/schemas/` is the authority on element
  shapes.
- **No real accounts or people in the repository.** Replace user IDs, names,
  email addresses, and phone numbers in a captured body with placeholders
  before committing it, and say so beside it.
- **Report security problems privately** (`SECURITY.md`). Do not describe one
  in code, a test, the changelog, or an issue.
- **The public API is stable through 1.x.** Changing a return type or removing
  a name needs a major version.
- `Client` and `AsyncClient` change together.
- Never point the opt-in live tests that write, or that switch registry-wide
  state, at production.
- Releases are manual. A pushed tag starts nothing.

## Wording in comments

"The operator" is the EIDR maintainer who decides what this project does. "FCR" followed by a code
names a finding of a 2026-12 internal code review; the comment beside it says
what matters.
