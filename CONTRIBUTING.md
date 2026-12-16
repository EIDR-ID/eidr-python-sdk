# Contributing

Issues and pull requests are welcome. EIDR is a small team, so there is no
promised response time. For help with your EIDR account or with the registry
itself, write to <support@eidr.org>. Report security problems privately, as
[SECURITY.md](SECURITY.md) describes.

Please open an issue before starting a large change. The public API is stable
through 1.x ([STABILITY.md](STABILITY.md)), so some changes have to wait for a
major version.

The documentation is in [`kb/`](kb/README.md) and the README. There is no
generated documentation site.

## Development setup

```bash
git clone https://github.com/EIDR-ID/eidr-python-sdk.git
cd eidr-python-sdk
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -e '.[dev,client,aws,digital]'
```

## Before you open a pull request

```bash
pytest                         # unit and codec tests, no network
ruff check src tests
ruff format --check .
mypy src/eidr
python kb/_meta/check_links.py # after a documentation change
```

`pytest -m integration` runs the tests that reach the sandbox registry. Those
that need an account are skipped unless you set `EIDR_TEST_USER_ID`,
`EIDR_TEST_PARTY_ID`, and `EIDR_TEST_PASSWORD`. Never commit credentials.

## Coding standards

- **Style:** [Ruff](https://docs.astral.sh/ruff/).
- **Types:** `mypy --strict` against Python 3.11, the oldest supported version.
- **Docstrings:** Google style.
- **Tests:** every public function has at least one unit test. A codec change
  has a round-trip test.
- **Fixtures:** build them from captured registry responses. Replace user IDs,
  names, and contact details with placeholders first.
- **Generated code:** `src/eidr/_core` and
  `src/eidr/models/_digital_generated.py` are generated. Do not edit them.

## Releases

Maintainers publish releases to PyPI by hand.
