# Querying Content

> **Path:** both   **Audience:** Anyone searching the Content registry by field values rather than looking up a known ID.

When you don't have an ID but you do have criteria — a title, a
referent type, a status — you query. This article covers the query
expression syntax, paging, and the auto-paging iterators.

## A basic query

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:   # queries need credentials
    results = client.query('/FullMetadata/BaseObjectData/ResourceName IS "Fight Club"')
    print(results.total_matches)
    for rec in results.records:
        print(rec.id, rec.resource_name)
```

`query()` returns a `QueryResults` with `records`, `total_matches`,
`page_number`, `page_size`, and `has_more_pages`.

## Query expressions

Expressions are path-based, addressing fields by their location in the
record. The examples below shorten the common prefix as
`BASE = "/FullMetadata/BaseObjectData"`:

```
/FullMetadata/BaseObjectData/ResourceName IS "Fight Club"
/FullMetadata/BaseObjectData/ReferentType "Movie"
/FullMetadata/BaseObjectData/Status valid
```

- The **path** identifies the field (here, under
  `FullMetadata/BaseObjectData`).
- **`IS`** requests an exact match; omitting it does a looser match.
- **Quote** string values.
- Combine terms with **`AND`**:

```python
expr = ('(/FullMetadata/BaseObjectData/ResourceName IS "Fight Club") '
        'AND /FullMetadata/BaseObjectData/ReferentType "Movie"')
results = client.query(expr)
```

`OR`, `NOT` and `EXISTS` work too:

```python
BASE = "/FullMetadata/BaseObjectData"

client.query(f'({BASE}/ReferentType "Movie") OR ({BASE}/ReferentType "TV")')
client.query(f'NOT ({BASE}/ReferentType "Movie")')
client.query(f"{BASE}/AlternateID EXISTS")
```

Every form on this page was run against sandbox2 on 2026-09-22 and
returned results rather than a syntax error. One thing worth knowing
about quoting: `IS "Fight Club"` and `IS Fight Club` both matched the
same 27 records, so an unquoted multi-word value was **not** treated as
a truncated term. Quote anyway — the registry's tolerance here is not
something to build on.

The full expression grammar is defined in the EIDR Registry Technical
Overview; treat that as the authority for advanced operators. When
building a complex expression, validate it against a sandbox before
relying on it in production — subtle path or operator differences can
change what matches.

## Paging

`query()` returns one page. Advance with `page_number`:

```python
page1 = client.query(expr, page_number=1, page_size=25)
page2 = client.query(expr, page_number=2, page_size=25)
```

## Auto-paging with iterators

For most code, let the SDK page for you. `iter_query()` yields typed
records across all pages transparently:

```python
for rec in client.iter_query(expr):
    process(rec)                 # walks every page automatically
```

If you only need IDs, `iter_query_ids()` is lighter — it yields ID
strings without fetching full records:

```python
for eidr_id in client.iter_query_ids(expr):
    print(eidr_id)
```

Cap the total with `max_results` when you don't want to walk an
enormous result set:

```python
for rec in client.iter_query(expr, max_results=100):
    ...
```

## ID-only queries

When you want counts or IDs rather than records, pass `id_only=True`
to `query()` for a lighter response:

```python
results = client.query(expr, id_only=True)
print(results.ids)
```

## Narrowing a query to one record's family

`root_id=` restricts a query to the family of a single record. It is
the difference between searching the registry and searching one
series, and the difference is large: an "is a season" expression that
matched 96,213 records across sandbox2 matched 3 when rooted at one
series.

```python
seasons = client.query(
    "/FullMetadata/BaseObjectData/ReferentType IS Season",
    root_id="10.5240/F6C3-8904-A094-7EBC-9B5B-N",
)
```

`iter_query()` and `iter_query_ids()` take `root_id=` too, so a rooted
walk still auto-pages.

`extended_family=True` widens the search past the strict structural
family. If you are building the request yourself rather than through
the SDK, send it as the `extendedFamily` attribute of `<Query>`: as a
URL query parameter the registry accepts it and silently ignores it,
which looks like a working answer with records missing.

## Reaching the raw response

Every `QueryResults` carries the parsed envelope it came from on
`.raw_response`, for the cases the typed wrapper does not cover.

If what you want is the registry's own bytes, ask for them directly.
`query_xml()` takes the same arguments as `query()` and returns the
verbatim `<Response>` body, and `graph_traversal_xml()` does the same
for a traversal:

```python
raw = client.query_xml(expr, root_id=series_id)
```

Both still check the status envelope, so a rejected read raises the
same exception it would through the parsed method. That matters more
than it sounds: the registry answers HTTP 200 even when it is
reporting a failure, so bytes fetched without that check can be an
error document that looks like data.

## Prerequisites

- [Resolving Records](resolving-records)

## Next steps

- [Finding Parties and Services](finding-parties-and-services)

## Related

- [Navigating the Video Service Graph](service-graph)
- [Virtual Fields](virtual-fields)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
