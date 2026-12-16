# Modifying Records

> **Path:** both   **Audience:** Anyone changing an existing Content record.

Modifying a record is a three-step round-trip: fetch the record's
current state as a *modification base*, edit it, and submit the
modify. Doing it through the SDK's record object — not raw XML — is
what keeps the submission valid.

## The round-trip

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    # 1. Fetch the modification base
    record = client.modification_base_auto("10.5240/1489-B815-3AAF-8A55-A612-A")

    # 2. Edit through the record object
    record.base["Status"] = "valid"

    # 3. Submit
    token = client.modify(record)
```

`modification_base_auto()` fetches the record in the form the registry
expects back for a modify, inferring the record type for you. Edit the
`base` dictionary, then `modify()`.

## Why the modification base, not a plain resolve

A modify must submit the record in a specific shape, with the ID
present and the right metadata block. `modification_base_auto()`
returns exactly that shape. Starting from a plain `resolve()` and
trying to reshape it yourself invites subtle errors; use the
modification base.

## Edit through the object, never the XML

The single most important rule: **make changes through
`record.base[...]`, not by editing XML strings.** The SDK's record
object preserves namespace context and structure that hand-edited XML
easily breaks — the classic symptom being a `Code 9` / `cvc-elt.4.2`
rejection. This matters especially for Alternate IDs, which carry a
namespaced `xsi:type` (see [Working with Alternate IDs](working-with-alt-ids)).

### When you do want the XML

There is one legitimate reason to hold the bytes: writing the
modification base to a file for a person to edit, or for a tool whose
job is to reproduce registry output. `modification_base_xml()` returns
the registry's verbatim response instead of a parsed record.

```python
from eidr.models import CreationType

raw = client.modification_base_xml(asset_id, creation_type=CreationType.Basic)
```

Two things to know before you take that route. The registry leaves the
`<ID>` out of a modification-base body, and `modification_base()`
stamps it back in so the record round-trips through `modify()` — the
raw bytes have no `<ID>` and you must add one. And everything in the
rule above still applies to whatever you do with those bytes
afterwards.

## Immediate vs deferred

Like registration, `modify()` is deferred by default (returns a
`Token`) and takes `immediate=True` for a synchronous result:

```python
updated = client.modify(record, immediate=True)   # returns ContentRecord
```

See [Deferred Operations and Status](deferred-operations-and-status).

## Validate before submitting

Validate in modify mode, which requires the ID to be present:

```python
report = record.validate(mode="modify")
if not report:
    token = client.modify(record)
```

Or pass `validate=True` to `modify()`. The check covers required
fields, the four controlled vocabularies, credit caps, and the
empty-tag rule; it does not check country/region codes or resolve ID
references.

## Modifying inherited vs self-defined values

Remember that FullMetadata folds in inherited values. When you modify,
you generally want to change a value that is *self-defined* on this
record, not accidentally create a local override of an inherited one.
If in doubt, inspect the SelfDefinedMetadata view first — see
[Records and Metadata Blocks](records-and-metadata-blocks).

## De-duplication on modify

Modifications can also trigger de-duplication. The `dedupe_mode`
keyword applies here too:

{include: inc-dedupe-modes}

## Prerequisites

- [Registering Content Records](registering-content)
- [Credentials and Authentication](credentials-and-auth)

## Next steps

- [Working with Alternate IDs](working-with-alt-ids)
- [Deferred Operations and Status Polling](deferred-operations-and-status)

## Related

- [Records and Metadata Blocks](records-and-metadata-blocks)
- [Promoting, Deleting, and Aliasing](promote-delete-alias)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
