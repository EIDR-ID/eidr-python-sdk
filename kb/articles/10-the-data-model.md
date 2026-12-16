# The EIDR Data Model

> **Path:** both   **Audience:** Anyone who needs to understand what an EIDR record contains before reading or writing one.

EIDR is not one registry but three, each identifying a different kind
of thing. Understanding which is which — and what metadata each record
carries — is the foundation for everything else.

## Three entity types, three registries

| Entity | Identifies | ID prefix | Example |
|--------|-----------|-----------|---------|
| **Content** | An audiovisual work and all its versions (abstractions, edits, manifestations, clips) | `10.5240` | A movie, a series, an episode, a specific encoding |
| **Party** | A company involved in creating, distributing, or presenting content | `10.5237` | A studio, a distributor, a broadcaster (as a company) |
| **Video Service** | A delivery channel | `10.5239` | A broadcast network, a cable channel, an OTT service |

A Content record answers "what is this work?" A Party record answers
"who is this company?" A Video Service record answers "where/how is
content delivered?" They reference each other: a Content record names
its registrant Party; a Video Service can name a parent service and affiliated Parties or
services.

For the exact ID shapes and check digits, see
[EIDR IDs Explained](eidr-ids-explained):

{include: inc-id-format}

## Metadata blocks on a Content record

When you resolve a Content record, you can ask for different *views* of
it. The three you'll use most:

- **FullMetadata** — the complete public record: title, type,
  language, release date, credits, alternate IDs, administrators, and
  the structural relationships to parent/child records. This is the
  default and the richest view.
- **SelfDefinedMetadata** — only the fields the registrant themselves
  supplied, without inherited or system-derived values. Useful when
  you need to know what was explicitly set versus what EIDR filled in.
- **ProvenanceMetadata** — the administrative history: issue number,
  status, registrant, creation and last-modification dates. This is
  the "who and when" of the record, not its descriptive content.

[Records and Metadata Blocks](records-and-metadata-blocks) covers how
to request each view and what fields live in each.

## Records are versioned and related

Content records form trees. An abstract work (the *abstraction*) has
edits beneath it; edits have manifestations; manifestations can have
clips. Each is its own record with its own ID, linked by parent/child
relationships. When you register a new version of something, you point
it at its parent. See [Content Relationships](relationships).

## Publication status

Every record has a status. The two that matter most day to day are
**valid** (the normal published state) and **in development** (a
record created but not yet promoted to public visibility). Moving from
in-development to valid is the *promote* operation, which triggers
de-duplication review. See
[Promoting, Deleting, and Aliasing](promote-delete-alias).

## Language fields

Several fields carry a language: a Content record's original language,
a Video Service's primary audio language, and language attributes on
titles and other text. These all use standard language tags:

{include: inc-language-codes}

## How the SDK represents all this

Whichever entity and view you fetch, the SDK gives it to you in three
interchangeable forms:

{include: inc-access-modes}

## Prerequisites

- [What Is EIDR?](what-is-eidr)

## Next steps

- [Records and Metadata Blocks](records-and-metadata-blocks)
- [Installing the SDK](install-the-sdk)

## Related

- [EIDR IDs Explained](eidr-ids-explained)
- [Registering Content Records](registering-content)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
