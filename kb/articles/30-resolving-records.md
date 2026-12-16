# Resolving Records

> **Path:** both   **Audience:** Anyone looking up a record by its ID or by an alternate ID.

Resolving is the most common EIDR operation: given an ID, get the
record. This article covers resolving by EIDR ID, by alternate ID,
choosing a resolution type, and handling aliases.

## Resolve by EIDR ID

```python
from eidr import Client

with Client("resolve") as client:
    rec = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
    print(rec.resource_name)
```

`resolve()` returns a typed record — `ContentRecord`, `PartyRecord`,
or `ServiceRecord` depending on the ID's registry. For a Content ID
you get a `ContentRecord`. When you know you hold a Party or Video
Service ID, `resolve_party()` and `resolve_service()` (SDK 1.2.0) are
typed wrappers that return `PartyRecord` / `ServiceRecord`, or an
`AliasContinuation` with `follow_alias=False` on an aliased record.
A deleted Party resolves to the tombstone `10.5237/0000-0000`.

## Choose what you get back

The `resolution_type` keyword selects the metadata view:

```python
full = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")                     # Full (default)
prov = client.resolve("10.5240/7791-8534-2C23-9030-8610-5", resolution_type="Provenance")
self = client.resolve("10.5240/7791-8534-2C23-9030-8610-5", resolution_type="SelfDefined")
```

The full list of resolution types and when to use each is in
[Records and Metadata Blocks](records-and-metadata-blocks).

Every one of the eight views returns a typed object. Five of them
return a `ContentRecord`; the other three return something else,
because they are not records:

| `resolution_type` | Returns |
|---|---|
| `altids` | `AlternateIDList` — see [Working with Alternate IDs](working-with-alt-ids) |
| `linkedaltids` | `LinkedAlternateIDList`, the same identifiers with URLs |
| `doi` | `KernelMetadata`, the DOI Foundation's own declaration format |

Those three were bytes-only before SDK 1.3.0: `resolve()` refused them
and you had to use `resolve_xml()`. It still works if you want the
bytes.

> **Temporarily unavailable since SDK 1.3.1.** The EIDR registry is
> replacing its DOI resolution format, so the SDK does not request the
> DOI kernel view until it supports the new one. `resolve()` and
> `resolve_xml()` raise `EIDRSDKPolicyError` with
> `policy="doi_kernel_unavailable"` before sending anything.
> `KernelMetadata.from_xml()` still parses kernel XML you already hold.
> Meanwhile, `linkedaltids` gives the identifiers with their URLs.
> The rest of this section describes the view as it was, and will be.

The DOI kernel is worth knowing about for one reason. It carries the
record's cross-references **with resolvable URLs and their media
types**, which the plain Alternate-ID view gives you without URLs:

```python
kernel = client.resolve(asset_id, resolution_type="doi")
imdb = kernel.identifier_of_type("IMDbID")
print(imdb.value, imdb.uri_for("text/html"))
```

It uses the DOI vocabulary rather than EIDR's — `IMDbID` not `IMDB`,
`ProprietaryIdentifier` not `Proprietary`, and the issuer is in
`valid_namespace` rather than `domain`. Filter with
`identifiers_in_namespace("wikidata.org")`.

## Resolve as XML

When you want the wire form rather than a typed object:

```python
raw = client.resolve_xml("10.5240/7791-8534-2C23-9030-8610-5")   # bytes
```

See [Access Modes](access-modes-xml-json-objects) for moving between
XML, JSON, and typed objects.

## Resolve by an alternate ID

If you have a non-EIDR identifier (a studio house ID, an IMDb ID),
resolve by it to find the EIDR record(s) that carry it:

```python
matches = client.resolve_altid("tt0000000", alt_type="IMDB")
for rec in matches:
    print(rec.id, rec.resource_name)
```

`resolve_altid()` returns a list, because an alternate ID can appear on
more than one record. You can narrow with `alt_type` and `domain`, and
choose the relation with `relation=`. The records are always the query
service's `SimpleMetadata` view: `resolution_type=` is checked but not
applied. For another view, use `resolve_altid_xml()`, which resolves
each match again in the view you ask for, or `resolve()` per ID. Like
every read except resolving by ID, it needs credentials.

## Aliases are followed by default

When an ID has been aliased to another record, `resolve()` follows the
alias automatically and returns the surviving record. To see the alias
itself rather than its target, pass `follow_alias=False`:

```python
rec = client.resolve(some_id, follow_alias=False)
```

See [Promoting, Deleting, and Aliasing](promote-delete-alias) for how
aliases are created.

## When the record isn't there

A missing ID raises `EIDRNotFoundError`. `resolve()` does not check the
ID itself, so a malformed one (a bad check character, say) reaches the
registry and comes back as `EIDRNotFoundError` too. To reject it before
sending, parse it first:

```python
from eidr import EIDRID
from eidr.errors import EIDRNotFoundError, EIDRIDFormatError

try:
    rec = client.resolve(str(EIDRID.parse(candidate_id)))
except EIDRIDFormatError:
    ...   # the ID string is malformed
except EIDRNotFoundError:
    ...   # no such record
```

## Prerequisites

- [Your First Resolve](your-first-resolve)
- [Records and Metadata Blocks](records-and-metadata-blocks)

## Next steps

- [Querying Content](querying-content)

## Related

- [Access Modes: XML, JSON, and Python Objects](access-modes-xml-json-objects)
- [Working with Alternate IDs](working-with-alt-ids)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
