# Virtual Fields

> **Path:** both   **Audience:** Anyone who needs the registry's computed search-index view of a record.

Beyond the stored metadata, EIDR maintains a set of *virtual fields* —
computed, search-oriented views of a record that the registry derives
for indexing. The SDK exposes them through one call.

## Fetching virtual fields

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    vf = client.virtual_fields("10.5240/7791-8534-2C23-9030-8610-5")
```

It **requires credentials**: an anonymous call raises
`EIDRAuthenticationError`.

`virtual_fields()` returns a `VirtualFields` object with four
attributes:

| Attribute | Holds |
|-----------|-------|
| `id` | The record's EIDR ID (always present) |
| `full` | The full view, as a serialized XML string, or `None` |
| `self_defined` | The self-defined view, as a string, or `None` |
| `alias` | The alias view, as a string, or `None` |

The SDK does not parse the strings. Parse one when you need a typed
record:

```python
from eidr.models import ContentRecord

if vf.full is not None:
    record = ContentRecord.from_xml(vf.full.encode("utf-8"))
```

## What they're for

Virtual fields are the registry's index-oriented renderings of a
record, the views it builds for search. They're useful when you are
building tooling that mirrors or debugs what the registry indexes.

## Virtual fields vs resolution types

- A **resolution type** (Full, Self, Provenance, and so on — see
  [Records and Metadata Blocks](records-and-metadata-blocks)) gives
  you the record's *stored* metadata in a chosen view.
- **Virtual fields** give you the registry's index renderings of the
  record, as unparsed strings.

Reach for virtual fields specifically when you need that derived view;
for ordinary record content, resolve with the resolution type you want.

## Prerequisites

- [Records and Metadata Blocks](records-and-metadata-blocks)

## Next steps

- [Querying Content](querying-content)

## Related

- [Resolving Records](resolving-records)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
