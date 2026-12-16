# Access Modes: XML, JSON, and Python Objects

> **Path:** both   **Audience:** Anyone deciding how to consume records the SDK returns.

Every record the SDK gives you is available in three interchangeable
forms. You pick whichever suits the task — they all describe the same
record, and you can move between them freely.

## The three modes

{include: inc-access-modes}

## Working with the typed object

The typed object is the default and the most ergonomic. Convenience
properties cover common fields; the `base` dictionary holds everything:

```python
from eidr import Client

with Client("resolve") as client:
    rec = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")

rec.resource_name             # convenience property
rec.id                        # the record's ID
rec.base.get("ReferentType")  # any field, via the base dict
rec.base.get("Status")
```

To edit, change a value in `base` and serialize back — this is the
basis of the modify workflow (see [Modifying Records](modifying-records)).

## Getting XML bytes

When you need the exact wire form — to store it, forward it, or hash
it — ask for XML:

```python
raw = client.resolve_xml("10.5240/7791-8534-2C23-9030-8610-5")   # bytes
# or from a typed record you already have:
raw = rec.to_xml()
```

The bytes are self-contained, with all namespace declarations present,
so they parse standalone.

## Getting JSON

For JSON pipelines, serialize to the SDK's JSON encoding:

```python
js = rec.to_json()            # str, the SDK's JSON encoding
```

This JSON is a faithful round trip of the XML: `from_json` gives back the
same record. It borrows the MovieLabs MDDF JSON conventions (an `_`
prefix on attributes, a `value` key for text), but it is not guaranteed
to conform to the MDDF JSON Encoding Best Practice. Element keys keep
their namespace prefix (`md:DisplayName`), and an element any bundled
schema repeats is always a list. Do not hand it to a consumer that
expects practice-conformant MDDF JSON.

For that, use the strict MDDF methods (**not yet released**; on `main`,
for the release after 1.4.0):

```python
js = rec.to_mddf_json()                    # the practice's standalone form
api = rec.to_mddf_json(profile="api")      # its API profile
back = ContentRecord.from_mddf_json(js)    # and back
```

They follow the MovieLabs MDDF JSON Encoding Best Practice, which is still
a draft: `eidr.codecs.mddf.SPEC_VERSION` names the version the output
follows, and the output can change when that version does. Keys lose
their `md:` prefix, and an element is a list only where EIDR's published
schema lets it repeat. `to_json()` stays exactly as it is.

There's also a canonical JSON form (RFC 8785 JCS, `to_json_canonical()`)
for signing workflows, and a canonical XML form (W3C Canonical XML,
`to_xml_canonical()`). Use these only when you specifically need
byte-stable canonical output.

## Parsing back in

You can construct a record from XML or JSON you already have, without
a network call:

```python
from eidr.models import ContentRecord

rec = ContentRecord.from_xml(open("record.xml", "rb").read())
rec = ContentRecord.from_json(open("record.json", encoding="utf-8").read())
```

`eidr.parse()` is a convenience dispatcher that returns the right type
from the root element when you don't know it in advance: a
`ContentRecord`, `PartyRecord`, `ServiceRecord`, or `UserRecord`, or a
resolution result such as `AliasContinuation`, `AlternateIDList`,
`LinkedAlternateIDList`, or `KernelMetadata`. A root it does not know
raises `EIDRClientError`. If you already hold a codec dict (for
example from `eidr.codecs.json.from_json`), `eidr.models.parse_codec_dict()`
does the same dispatch without the XML step.

## Why this matters for the mirror

Records from the pull mirror — both feed transactions and dump files —
surface through these same three modes. That means the code that
handles a record doesn't care whether it came from a resolve, a query,
or the mirror. Write your consumer once. See
[Pull Mirror: Overview](pull-mirror-overview).

## Prerequisites

- [The EIDR Data Model](the-data-model)

## Next steps

- [Resolving Records](resolving-records)

## Related

- [Records and Metadata Blocks](records-and-metadata-blocks)
- [Modifying Records](modifying-records)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
