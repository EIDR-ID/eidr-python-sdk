# Records and Metadata Blocks

> **Path:** both   **Audience:** Anyone who needs to understand the different views of a record and how to request them.

When you resolve a Content record, you can ask for different *views*
of it. Each view — the SDK and API call them resolution types — returns
a different metadata block. This article explains what each contains
and when to use it.

## The resolution types

Pass a `resolution_type` to `resolve()` to choose the view:

```python
from eidr import Client

with Client("resolve") as client:
    full = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")            # Full (default)
    prov = client.resolve("10.5240/7791-8534-2C23-9030-8610-5",
                          resolution_type="Provenance")
```

| Resolution type | Returns | Use when |
|-----------------|---------|----------|
| `Full` | The complete public record, with inherited values resolved | The default; you want everything. |
| `SelfDefined` | Only the fields the registrant explicitly supplied (SelfDefinedMetadata) | You need to know what was set directly vs inherited. |
| `Provenance` | Administrative history: issue number, status, registrant, dates | You want the "who and when," not the descriptive content. |
| `Inherited` | The values this record inherits from its ancestors | You're reasoning about inheritance. |
| `Simple` | A lightweight, flattened view | You want a compact summary. |
| `DOIKernel` | The DOI Kernel metadata form. **Temporarily unavailable since SDK 1.3.1** while the registry replaces its DOI resolution format | You need the cross-registry DOI Kernel representation. |
| `AlternateIDs` | The record's alternate IDs | You're working specifically with Alt IDs. |
| `LinkedAlternateIDs` | The alternate IDs with resolvable URLs | You want links, not just identifiers. |

The names above are the wire values the registry accepts (verified
against the live registry; SDK 1.2.0 corrected `Self` → `SelfDefined`
and `SimpleMetadata` → `Simple`, which the registry rejects). Every
`ResolutionType` member also parses from a shorthand, through
`ResolutionType.parse()` or the `resolution_type=` argument — `"self"`,
`"simple"`, `"doi"`, `"altids"`, `"linked"` — and the pre-1.2.0
spellings still parse to the right member. Since SDK 1.3.0 every view
has a typed model: `resolve()` returns an `AlternateIDList` or a
`LinkedAlternateIDList` for the two alternate-ID views, and
`resolve_xml()` returns the registry's bytes for any view. Both refuse
the DOI kernel view until the registry's new format ships.

## Full, Self, and Provenance — the three you'll use most

- **FullMetadata** is the richest view and the default. It includes
  the descriptive metadata plus values *inherited* from parent
  records (see below), so it's the complete public picture.
- **SelfDefinedMetadata** strips the inherited values and shows only
  what the registrant set on this specific record. Use it when the
  distinction matters — for example, before a modify, so you change
  only fields that are actually defined here.
- **ProvenanceMetadata** is the administrative record: the issue
  number (which increments on each modification), the status, the
  registrant Party, and the creation and last-modification
  timestamps.

## Inheritance

Content records form trees, and child records **inherit** metadata
from their parents. An edit of a movie inherits the movie's title,
language, and credits unless it overrides them. FullMetadata shows the
inherited values folded in; SelfDefinedMetadata shows only the
overrides. This is why the same field can appear in Full but be absent
from Self — it was inherited, not set locally.

Understanding inheritance matters most when you modify a record: you
generally want to change a self-defined value, not accidentally
introduce a local override of something that should keep inheriting.
See [Modifying Records](modifying-records).

## In the SDK

Whichever view you request, the SDK returns it in all three access
modes:

{include: inc-access-modes}

## Prerequisites

- [The EIDR Data Model](the-data-model)

## Next steps

- [Resolving Records](resolving-records)

## Related

- [Modifying Records](modifying-records)
- [Virtual Fields](virtual-fields)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
