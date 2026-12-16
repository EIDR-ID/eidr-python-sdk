# Content Relationships

> **Path:** both   **Audience:** Anyone linking Content records with typed relationships.

Beyond the parent/child structural tree, Content records can carry
typed **relationships** to other records — a composite made of parts, a
supplemental featurette, a promotional piece. This article covers adding,
replacing, and removing them.

## The relationship operations

```python
from eidr import Client, Credentials
from eidr.client import RelationshipType

with Client("sandbox2", Credentials.load()) as client:
    token = client.add_relationship(
        "10.5240/1489-B815-3AAF-8A55-A612-A",   # source record
        RelationshipType.COMPOSITE,               # the relationship type
        info_xml,                                  # the relationship payload
    )
```

- `add_relationship(source_id, relationship_type, info_xml)` — add one.
- `replace_relationship(source_id, relationship_type, info_xml)` —
  replace the existing relationship of that type.
- `remove_relationship(source_id, relationship_type, target_id=None)` —
  remove every relationship of that type, or only the one pointing at
  `target_id`.

Each returns a `Token` by default and accepts `immediate=True` and
`wait_timeout`. With `immediate=True` a success returns `None`, and a
rejection raises.

## The relationship types

| `RelationshipType` | Wire value | Info element | Links a record to |
|--------------------|------------|--------------|-------------------|
| `COMPOSITE` | `CompositeRelationship` | `<CompositeInfo>` | The components it's composed from |
| `PACKAGING` | `PackagingRelationship` | `<PackagingInfo>` | A packaging/bundle relationship |
| `SUPPLEMENTAL` | `SupplementalRelationship` | `<SupplementalContentInfo>` | Supplemental material: interviews, featurettes, making-of, outtakes, deleted scenes |
| `PROMOTIONAL` | `PromotionalRelationship` | `<PromotionInfo>` | A promotional piece (trailer, spot) |
| `ALTERNATE_CONTENT` | `AlternateContentRelationship` | `<AlternateContentInfo>` | Alternate content (alternate scene, commentary, censored cut) |

These five are the registry's `targetRelationshipType` enumeration.
`RelationshipType.ADJUNCT` is a deprecated alias of `SUPPLEMENTAL` (the
Java SDK's name for it). SDK versions before 1.2.0 sent
`AdjunctRelationship` for it and also offered a `LanguageRelationship`;
the registry rejects both with code 9 `syntax error`, so a supplemental
relationship could not be written until 1.2.0.

## The info payload

The `info_xml` argument carries the relationship details as an XML
fragment. Its exact shape depends on the relationship type. Build it to
match the relationship's schema; the SDK validates and re-serializes
the fragment as part of the call. When constructing these for the first
time for a given type, verify the fragment against a sandbox before
relying on it — the payload shape is relationship-specific.

## Relationships vs the structural tree

Don't confuse typed relationships with the parent/child structural tree
(covered in [Navigating the Video Service Graph](service-graph) and the
data model). The structural tree expresses "this edit belongs to that
abstraction." Relationships express richer, typed links like "this is
the trailer for that" or "this is a featurette for that." They
coexist.

## Prerequisites

- [Modifying Records](modifying-records)

## Next steps

- [Promoting, Deleting, and Aliasing](promote-delete-alias)

## Related

- [The EIDR Data Model](the-data-model)
- [Navigating the Video Service Graph](service-graph)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
