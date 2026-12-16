# Pull Mirror: Overview

> **Path:** both   **Audience:** Anyone maintaining a local, continuously-updated copy of the EIDR registry.

A **pull mirror** is a local copy of the registry that you keep current
by pulling changes from EIDR. The SDK's `eidr.mirror` module wires both
mirror data sources into the same typed records the rest of the SDK
uses. The mirror is strictly **read-only**.

## The two data sources

Maintaining a mirror is a two-phase pattern:

1. **Pre-populate from a registry dump.** A dump is a bulk export of
   the registry as files on disk. You read it once to seed your local
   store. See [Reading a Registry Dump](mirror-registry-dump).
2. **Stay current from the transaction feed.** The feed is a stream of
   every public change. You poll it, apply the changes, and persist a
   cursor so you resume where you left off. See
   [Consuming the Transaction Feed](mirror-transaction-feed).

Content records arrive as the same record types from both sources, so
the code that stores or indexes them is written once. Party and Video
Service changes in the feed are different: they arrive as normalized
summaries (`MirrorPartySummary`, `MirrorServiceSummary`), not records.

## Records surface in all three access modes

A dump record, or a Content transaction from the feed, can be read as a
typed object, XML bytes, or JSON:

{include: inc-access-modes}

## What the SDK does and doesn't do

- **Does:** fetch, parse, and hand you records from both sources in all
  three access modes; manage feed paging and resume cursors; map
  registry errors to typed exceptions; reuse the SDK transport (auth,
  retries, tracing).
- **Doesn't:** store anything. What you do with each record — write it
  to a database, update a search index, trigger downstream work — is
  yours to implement. The SDK's job ends at handing you the parsed
  record.

## Read-only

There is no write surface on the mirror. It's a consumption path for
the registry's data, not a way to modify the registry. Writes go
through the normal client (see [Registering Content](registering-content)).

## A typical consumer

```python
from eidr import Credentials
from eidr.mirror import iter_dump_records, MirrorClient

# Phase 1: one-time pre-population from a dump
for rec in iter_dump_records("/data/eidr-dump"):
    store(rec)

# Phase 2: stay fresh from the feed
cursor = load_cursor() or 1
with MirrorClient("resolve", Credentials.load()) as mc:
    for txn in mc.iter_transactions(start=cursor):
        apply(txn)
        cursor = txn.txn_id + 1
save_cursor(cursor)
```

## Next steps

- [Consuming the Transaction Feed](mirror-transaction-feed)
- [Reading a Registry Dump](mirror-registry-dump)

## Related

- [Access Modes: XML, JSON, and Python Objects](access-modes-xml-json-objects)
- [Credentials and Authentication](credentials-and-auth)

## Reference

- [Error Handling](error-handling)
- [Async Usage](async-usage)

{include: inc-support-footer}
