# Consuming the Transaction Feed

> **Path:** both   **Audience:** Developers keeping a local copy of the registry current from the mirror feed.

The EIDR pull mirror lets you maintain a local copy of the registry.
This article covers the *transaction feed* — the stream of changes you
poll to stay current. To pre-populate a local store from a bulk export
first, see [Reading a Registry Dump](mirror-registry-dump). For the
big picture, see [Pull Mirror: Overview](pull-mirror-overview).

The feed is **read-only**. There is no write surface on the mirror.

## Authentication

The feed requires credentials (unlike anonymous resolves):

{include: inc-auth-header-formula}

You provide the plaintext password to `Credentials`; the SDK builds
the header. See [Credentials and Authentication](credentials-and-auth).

## The client

`MirrorClient` reuses the SDK transport, so timeouts, retries,
rate-limit handling, and tracing all work as they do on `Client`.

```python
from eidr import Credentials
from eidr.mirror import MirrorClient, MirrorStream

with MirrorClient("resolve", Credentials.load()) as mc:
    head = mc.latest()          # newest transaction id, no data
    print("registry head:", head)
```

The production feed is served by the `resolve` endpoint; each sandbox
has its own mirror service. See
[Registries and Environments](registries-and-environments).

## Draining new transactions

Give `iter_transactions` a starting point and it yields transactions
up to the current head:

```python
cursor = load_saved_cursor() or 1   # your persisted resume point

with MirrorClient("resolve", Credentials.load()) as mc:
    for txn in mc.iter_transactions(start=cursor):
        handle(txn)
        cursor = txn.txn_id + 1     # advance past what you processed

save_cursor(cursor)                 # persist for the next run
```

**Resume by persisting `txn.txn_id + 1`.** The feed does not push;
you poll. Between runs, sleep your chosen interval and call again from
the saved cursor. Gaps in transaction ids are normal — non-public
transactions are omitted — and need no special handling.

## What a transaction carries

Each `MirrorTransaction` names a stream, an action, and an object:

```python
for txn in mc.iter_transactions(start=cursor):
    if txn.stream is MirrorStream.ASSET:
        # Content transactions carry record payloads in every access mode.
        record = txn.full_metadata          # ContentRecord | None
        raw    = txn.xml("FullMetadata")     # bytes | None
        js     = txn.json("FullMetadata")    # str | None
    elif txn.stream is MirrorStream.PARTY:
        summary = txn.party_summary()        # normalized party fields
    elif txn.stream is MirrorStream.SERVICE:
        summary = txn.service_summary()      # normalized service fields

    if txn.is_alias:
        target = txn.alias_target            # this object now aliases to target
```

- **Stream** is `ASSET` (content), `PARTY`, or `SERVICE`.
- **Action** is a `MirrorAction`: `REGISTER` (create), `REREGISTER`
  (update), or `DEREGISTER` (delete), available as `txn.action`.
  `txn.time` is a timezone-aware datetime, and `txn.object_id` and
  `txn.object_type` name the object.
- **Asset** transactions carry `FullMetadata`, `SelfDefinedMetadata`,
  and `ProvenanceMetadata` payloads, each available in all three
  access modes:

{include: inc-access-modes}

- **Party and Service** transactions are attribute-encoded, so they
  have no XML or JSON payload. `party_summary()` returns a
  `MirrorPartySummary` (`party_id`, `display_name`,
  `alternate_names`, `allowed_roles`, `active`, `contact_name`,
  `contact_email`, `alias_target`, and more) and `service_summary()` a
  `MirrorServiceSummary` (`service_id`, `display_name`,
  `delivery_model`, `parent`, `other_affiliates`, `active`, and more).
  Calling the wrong one for the stream raises `EIDRClientError`. The
  raw name/value pairs stay on `txn.atts`, with `txn.att(name)` and
  `txn.att_values(name)` to read them.

## Fetching one batch

`iter_transactions(start, batch_size=500)` pages for you. To control
paging yourself, fetch one batch at a time:

```python
batch = mc.fetch(cursor, count=500)      # a MirrorBatch
for txn in batch.transactions:
    ...
if batch.transactions:
    cursor = batch.next_start            # newest id + 1
if not batch.has_more:
    ...                                  # caught up with batch.last
```

`count` caps how many transactions come back from `start` on; it is not
a range of ids, so a gap in the ids costs nothing. An empty batch means
you are caught up: poll again later from the same cursor, not from that
batch's `next_start`, which can lie past transactions published later.

Always pass `count`: `fetch(start)` with no count asks for everything
from `start`. `mc.latest()` returns the newest transaction number
without fetching any.

## Parsing a saved feed body

If you fetch the feed some other way, or saved a response to disk,
`parse_txns()` turns the body into the same `MirrorBatch`:

```python
from eidr.mirror import parse_txns

batch = parse_txns(open("txns-response.xml", "rb").read())
```

It takes bytes or text, decompresses a gzip body automatically, and
raises `EIDRCodecError` on malformed XML, a gzip body that does not
decompress, a root element other than `<txns>`, or a missing or
non-numeric transaction id.

## Once you have the record

What you do with each transaction is up to you — write it to your
mirror database, update a search index, trigger downstream processing.
The SDK's job ends at handing you the parsed record; storage is yours.

## Related

- [Pull Mirror: Overview](pull-mirror-overview)
- [Reading a Registry Dump](mirror-registry-dump)
- [Access Modes: XML, JSON, and Python Objects](access-modes-xml-json-objects)

## Reference

- [Error Handling](error-handling)
- [Async Usage](async-usage) — `AsyncMirrorClient` mirrors this API

{include: inc-support-footer}
