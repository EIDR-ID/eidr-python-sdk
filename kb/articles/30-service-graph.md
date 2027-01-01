# Navigating the Video Service Graph

> **Path:** both   **Audience:** Anyone walking parent/child relationships among Video Services or content.

Video Services form hierarchies — a master channel with regional feeds,
a network with affiliated stations. Content forms trees too. The SDK
exposes both the direct parent/child accessors and a general graph
traversal operation.

## Video Service parent and children

Direct accessors for the immediate neighbors:

```python
from eidr import Client

with Client("resolve") as client:
    parent = client.service_parent("10.5239/FE99-4529")     # ServiceRecord | None
    children = client.service_children("10.5239/F403-F10D")
    for child in children.child_records:
        print(child.id, child.service_name.display_name if child.service_name else None)
```

- `service_parent()` returns the one parent, or `None` if the service
  has none (parent/child is one-to-many: a service has at most one
  parent).
- `service_children()` returns a `ServiceChildrenResults`. Pass
  `include_inactive=True` to include services no longer active. The
  registry sends a full record for each child: `child_records` holds
  them parsed, and `child_ids` their IDs (SDK 1.5.0; before that,
  `child_ids` was empty).

## The Video Service hierarchy

A parent Video Service can have many children — a master channel and
its regional or format variants (HD feeds, time-zone feeds). A child
has exactly one parent. This models "the same service, differentiated"
rather than corporate ownership, which is captured separately through
affiliations. See
[Video Service Registration Best Practices](video-service-best-practices)
for how to model these relationships well.

## General graph traversal

For content and for richer walks, `graph_traversal()` takes an
operation and a starting ID. Unlike the two Video Service accessors
above, it **needs credentials**: an anonymous call raises
`EIDRAuthenticationError`, so use an authenticated client such as
`Client("sandbox2", Credentials.load())`:

```python
from eidr.client import GraphTraversalType

results = client.graph_traversal(
    GraphTraversalType.FIND_DESCENDANTS,
    "10.5240/7791-8534-2C23-9030-8610-5",
)
for row in results:
    print(row.distance, row.eidr_id, row.record.resource_name)
```

Available traversals (`GraphTraversalType` members) include
`FIND_ANCESTORS`, `FIND_DESCENDANTS`, `GET_PARENT`, `GET_CHILDREN`,
`GET_DEPENDENTS`, `GET_SERIES_ANCESTRY`, `GET_REMOTEST_ANCESTOR`,
`GET_LEAF_DESCENDANTS`, and `GET_LIGHTWEIGHT_RELATIONSHIPS`.

### How far each result sits from the start

`graph_traversal()` returns a `GraphResults`. It is a `QueryResults` —
`.records` and `.ids` work as they always have — with one addition
that matters for anything drawing a tree. Each result also arrives as
a `GraphRow` in `.rows`, carrying the generation distance the registry
reported for it:

| Attribute | Meaning |
|-----------|---------|
| `record` | The record, on a full-metadata walk |
| `eidr_id` | The ID, either way |
| `generations_above` | Levels up, on the ancestor traversals |
| `generations_below` | Levels down, on the descendant traversals |
| `distance` | Whichever of the two the traversal reported |
| `relationships` | `(type, class)` pairs, from `GET_LIGHTWEIGHT_RELATIONSHIPS` |

The distance is what a `level` column needs, and it cannot be read off
a record: the registry sends it as a sibling element, not as part of
the record. Iterating a `GraphResults` iterates its rows.

Building a tree is usually cheaper without the metadata. Pass
`id_only=True` and the distances still come back — a 156-record walk
measured 73 KB with metadata and 13 KB without:

```python
tree = client.graph_traversal(
    GraphTraversalType.FIND_DESCENDANTS, series_id, id_only=True
)
for row in tree:
    print("  " * (row.distance or 0), row.eidr_id)
```

`GET_SERIES_ANCESTRY` answers in a shape of its own — one origin
record plus the episode / season / series chain — so it fills
`.series_ancestry` and leaves `.rows` empty.

### Filters and the extended family

Optional filters narrow the results. `referent_type_filter`,
`structural_type_filter`, and `relationship_type_filter` apply to
`FIND_ANCESTORS` and `FIND_DESCENDANTS` only; the schema declares them
nowhere else, and the SDK does not check, so the registry rejects them
on other traversals:

```python
results = client.graph_traversal(
    GraphTraversalType.FIND_DESCENDANTS,
    some_id,
    referent_type_filter="Movie",
    structural_type_filter="Performance",
)
```

`extended_family=True` widens a walk past the strict structural tree.
It is available on `FIND_DESCENDANTS`, `GET_LEAF_DESCENDANTS` and
`GET_CHILDREN`, the three the schema declares it on; asking for it
elsewhere raises `ValueError` rather than making a round-trip the
registry would reject.

```python
wide = client.graph_traversal(
    GraphTraversalType.FIND_DESCENDANTS, series_id, extended_family=True
)
```

If you are calling the registry directly rather than through the SDK,
note that `extendedFamily` is an attribute of the traversal element.
Sent as a URL query parameter it is accepted and silently ignored, so
the answer looks right and quietly omits records.

### No results is not always success

`GET_PARENT` on a root and `GET_CHILDREN` on a leaf are registry
errors, not empty results — codes 18 and 19, raised as
`EIDRRegistryError`. `GET_LIGHTWEIGHT_RELATIONSHIPS` on a record with
none succeeds with no rows. Catch the error where a walk may run off
the end of the tree.

## When to use which

- Immediate Video Service neighbor? Use `service_parent()` /
  `service_children()` — simplest and clearest.
- Walking content ancestry, series structure, or multi-level
  descendants? Use `graph_traversal()` with the matching operation.

## Prerequisites

- [Finding Parties and Services](finding-parties-and-services)

## Next steps

- [Content Relationships](relationships)

## Related

- [Video Service Registration Best Practices](video-service-best-practices)
- [Querying Content](querying-content)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
