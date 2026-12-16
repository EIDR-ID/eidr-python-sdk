# Reading a Registry Dump

> **Path:** both   **Audience:** Anyone pre-populating a local mirror from an EIDR registry dump on disk.

A registry dump is a bulk export of the registry as files on disk. You
read it once to seed a local mirror before switching to the transaction
feed for ongoing updates. This article covers the dump layout and how
`iter_dump_records()` walks it.

## The dump layout

A dump is organized by DOI prefix, then sharded into subdirectories,
with one directory per record:

```
<root>/
  10.5240/<shard>/<record>/   Full.xml SelfDefined.xml Provenance.xml | Alias.xml
  10.5237/<shard>/<record>/   Party.xml | PartyAlias.xml
  10.5239/<shard>/<record>/   Service.xml | ServiceAlias.xml
```

The three prefixes are Content (`10.5240`), Party (`10.5237`), and
Video Service (`10.5239`) — see [EIDR IDs Explained](eidr-ids-explained).

## Walking the dump

```python
from eidr.mirror import iter_dump_records, DumpKind

for rec in iter_dump_records("/data/eidr-dump"):
    if rec.kind is DumpKind.CONTENT and not rec.is_alias:
        full = rec.full_metadata          # ContentRecord | None
        store(full)
```

`iter_dump_records()` yields a `DumpRecord` per record directory,
lazily (files aren't read until you access them) and in deterministic
sorted order.

You can point it at the dump root **or** at a single prefix directory
to walk just one kind:

```python
for rec in iter_dump_records("/data/eidr-dump/10.5237"):   # parties only
    ...
```

Or restrict by kind from the root:

```python
for rec in iter_dump_records("/data/eidr-dump", kinds=[DumpKind.PARTY, DumpKind.SERVICE]):
    ...
```

## Access modes on a dump record

Each `DumpRecord` offers the same three access modes as the rest of the
SDK, plus typed accessors per kind:

{include: inc-access-modes}

```python
rec.xml("Full.xml")          # raw bytes
rec.json("Full.xml")         # JSON string (the SDK's encoding)
rec.full_metadata            # typed ContentRecord (content records)
rec.party                    # typed PartyRecord (party records)
rec.service                  # typed ServiceRecord (service records)
```

## Aliased records

A record may be an alias rather than a full record. Check and follow it:

```python
if rec.is_alias:
    cont = rec.alias_continuation       # AliasContinuation
    print(rec.record_id, "->", cont.target_of_last_aliased)
```

The alias-continuation handling covers all three kinds (content, party,
and service alias files).

## From dump to feed

Once you've seeded your store from the dump, switch to the transaction
feed to stay current. **Before** you start the load, call `mc.latest()`
and save `latest() + 1` as your starting cursor, so you don't miss
changes made during the load. See
[Consuming the Transaction Feed](mirror-transaction-feed).

## Prerequisites

- [Pull Mirror: Overview](pull-mirror-overview)

## Next steps

- [Consuming the Transaction Feed](mirror-transaction-feed)

## Related

- [Access Modes: XML, JSON, and Python Objects](access-modes-xml-json-objects)

## Reference

- [Error Handling](error-handling)

{include: inc-support-footer}
