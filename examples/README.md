# Examples

End-to-end workflow scripts demonstrating common patterns for using
the EIDR Python SDK. Each script is self-contained, runnable, and
heavily commented — read it as a guide as well as a reference.

## Running the examples

Most examples need EIDR credentials. Set them as environment variables:

```bash
export EIDR_USER_ID="10.5238/myuser"
export EIDR_PARTY_ID="10.5237/AAAA-BBBB"
export EIDR_PASSWORD="<your-password>"
```

Then run any example with:

```bash
python -m examples.<name>
```

Some examples (the resolve ones) work anonymously against the public
RESOLVE registry and don't need credentials.

## What's here

### Read paths

- **`resolve_basic.py`** — Resolve a single record anonymously
  against the public RESOLVE registry. The simplest possible
  end-to-end interaction.
- **`mirror_consumer.py`** — Pull-mirror consumer skeleton:
  pre-populate from a registry dump on disk with
  `eidr.mirror.iter_dump_records`, then stay fresh by draining the
  mirror transaction feed with `MirrorClient.iter_transactions`,
  persisting a resume cursor. Both sources surface records through
  the same XML / JSON / typed-object access modes. The feed phase
  requires authentication.
- **`virtual_fields_demo.py`** — Fetch the virtual-fields view of
  a record (the search-index strings the registry maintains).
  Requires authentication.
- **`find_parties.py`** — Use the typed `find_parties_by_name` and
  `find_parties_from_catalog` helpers to look up parties by name.
  Demonstrates pagination, role filtering, and the catalog vs
  open-namespace distinction.
- **`find_services.py`** — Same pattern for video services, plus
  the `find_services` expression query.

### Write paths

- **`register_and_modify.py`** — Register a new content record,
  then modify it via the `modification_base()` → mutate →
  `modify()` workflow. Demonstrates the M10 v2 / M11-C
  modification-base feature on a Basic-creation-type record.
- **`service_round_trip.py`** — Create / modify / resolve / delete
  a video service. Mirrors the smoke-test script but as documentation.
- **`batch_register.py`** — Register several records in one batch
  request with caller-defined operation tokens, read each verdict
  with `BatchToken.operation_results`, and clean up with a delete
  batch (SDK 1.2.0).

### Status / monitoring

- **`status_lookup_iterator.py`** — Use the auto-paging
  `iter_status_by_user` to walk all recent operations a user
  submitted, with a date-range filter and a `max_results` cap.
- **`token_polling.py`** — Submit an async write, cancel it, then
  poll its Token to the terminal verdict. Shows `poll`, `wait`,
  `operation_statuses`, `cancel_tokens`, and the raw
  `status_lookup` primitive.

### Async patterns

- **`async_concurrent_resolve.py`** — Resolve multiple records
  concurrently using `AsyncClient` and `asyncio.gather`. Good for
  bulk read workflows.

## Conventions used in the examples

Each example:

1. **Loads credentials from environment.** No hardcoded creds.
2. **Uses context-manager form.** `with Client(...) as client:` —
   ensures the underlying connection pool gets closed cleanly.
3. **Catches typed exceptions individually.** `EIDRNotFoundError`,
   `EIDRValidationError`, etc. rather than a blanket `except`.
4. **Prints structured output.** So you can tell what's happening.
5. **Does NOT enable destructive writes by default.** Examples that
   could create or delete records check for an explicit
   environment opt-in (`EXAMPLE_ENABLE_WRITES=1`).

## Recommended reading order

If you're new to the SDK:

1. `resolve_basic.py` — see the simplest path
2. `virtual_fields_demo.py` — understand authentication
3. `find_parties.py` — typed query helpers
4. `status_lookup_iterator.py` — auto-paging pattern
5. `register_and_modify.py` — full write lifecycle
6. `async_concurrent_resolve.py` — async / concurrency

## Adding a new example

Examples should be:

- **Single-file**, no helper modules.
- **Runnable as `python -m examples.<name>`** — each is a `__main__` script.
- **Commented narrative-style** — explain *why*, not just *what*.
- **Self-contained** — don't depend on side effects from other examples.
- **Conservative on writes** — gated by env var; clean up after themselves.
