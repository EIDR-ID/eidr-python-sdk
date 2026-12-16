# Working with Alternate IDs

> **Path:** both   **Audience:** Anyone adding, changing, or removing non-EIDR identifiers on a record.

Alternate IDs let an EIDR record carry identifiers from other systems
— a studio house ID, an IMDb ID, a ShortDOI, an Ad-ID, and so on. This
article shows how to read and modify
them correctly; getting the details wrong is a common cause of
rejected submissions.

## The rules

{include: inc-alt-id-rules}

## Reading Alternate IDs

There are three ways, and which you want depends on whether you also
need URLs.

### The dedicated view, when Alternate IDs are all you need

`resolution_type="altids"` asks the registry for just the identifiers.
It returns an `AlternateIDList`, and iterating it gives you typed
`AlternateID` values:

```python
from eidr import Client, Credentials

# Authenticate: an anonymous resolve leaves the alternate IDs out.
with Client("sandbox2", Credentials.load()) as client:
    alts = client.resolve("10.5240/1489-B815-3AAF-8A55-A612-A", resolution_type="altids")

print(alts.id, len(alts), "identifiers")
for alt in alts:
    print(alt.type, "->", alt.value, "(domain:", alt.domain, ")")
```

Two filters save the usual list comprehension. `of_type("IMDB")`
matches the `xsi:type`, and `in_domain("wikidata.org")` matches the
domain. The domain is normally the one you want: `Proprietary` is by
far the commonest type and says nothing about who issued the
identifier, while the domain says exactly that.

```python
imdb = alts.of_type("IMDB")
wikidata = alts.in_domain("wikidata.org")
```

### With resolvable URLs

`resolution_type="linkedaltids"` returns the same identifiers with the
URLs that resolve them, as a `LinkedAlternateIDList`:

```python
linked = client.resolve(asset_id, resolution_type="linkedaltids")
for entry in linked:
    print(entry.value, "->", entry.url_for("text/html"))

pages = linked.urls_for_type("text/html")   # {identifier: url}
```

One identifier can carry several URLs for different media types — a
Wikidata identifier came back with five, covering HTML, JSON, RDF,
Turtle and a content-negotiating entry point. An identifier the
registry has no URL pattern for still appears, with an empty `urls`
list, so check `urls` rather than assuming every entry has one.

### From a record you already have

Alternate IDs also live under the `AlternateID` key of a resolved
record's base data. This is the route to use when you already hold a
full record and do not want a second round trip:

```python
record = client.resolve("10.5240/1489-B815-3AAF-8A55-A612-A")
alt = record.base.get("AlternateID", [])
# A single Alt ID may come back as a dict; multiple as a list.
entries = alt if isinstance(alt, list) else [alt]
for e in entries:
    print(e.get("_xsi:type"), "->", e.get("value"),
          "(domain:", e.get("_domain", "n/a"), ")")
```

## Adding an Alternate ID

Fetch the record's modification base, append to the `AlternateID`
list, and submit the modify. (For the full modify round-trip, see
[Modifying Records](modifying-records).)

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    record = client.modification_base_auto("10.5240/1489-B815-3AAF-8A55-A612-A")

    alt = record.base.setdefault("AlternateID", [])
    if not isinstance(alt, list):
        alt = record.base["AlternateID"] = [alt]

    alt.append({"_xsi:type": "Proprietary",
                "_domain": "studio.com/HouseID",
                "value": "ABC-123"})

    token = client.modify(record)
```

## The ShortDOI case

`ShortDOI` is a valid Alternate ID type. A record's modification base
often already includes the record's own ShortDOI, and it is correct to
submit it back unchanged. **Do not strip ShortDOI entries** in the
belief that they cause rejections — they do not. Stripping them, or
rewriting the record's XML by hand, is itself the usual cause of the
`Code 9` / `cvc-elt.4.2` error people mistakenly blame on ShortDOI.

The safe pattern is to leave system-generated IDs alone and edit only
the entries you intend to change, always through the record object
rather than through raw XML. The SDK preserves the namespace context
that makes the `xsi:type` resolve correctly; hand-editing XML is what
breaks it.

> **Version note:** SDK 1.1.1 fixed a codec bug in which a
> resolve → modify → submit round-trip could serialize an Alternate
> ID's type as a bare, schema-invalid `type=` attribute, producing
> exactly this `Code 9` / `cvc-elt.4.2` rejection. If you hit this
> error on a round-trip, confirm you're on 1.1.1 or later. See
> [Stability and Versioning](stability-and-versioning).

## Removing an Alternate ID

Filter the list and submit:

```python
record.base["AlternateID"] = [
    e for e in entries
    if not (e.get("_xsi:type") == "IMDB" and e.get("value") == "tt0000000")
]
token = client.modify(record)
```

Keep the remaining entries in their original list order; the registry
preserves document order and the SDK's codec round-trips it.

## Prerequisites

- [Modifying Records](modifying-records)
- [Credentials and Authentication](credentials-and-auth)

## Related

- [Registering Content Records](registering-content)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
