# Registering Content Records

> **Path:** both   **Audience:** Anyone creating new Content records in the registry.

Registration creates a new Content record and gets back its
freshly-assigned EIDR ID. This article covers building a record,
submitting it, the immediate-vs-deferred choice, de-duplication, and
optional pre-submission validation.

## Before you start

Registration is a write, so you need credentials and a writable
registry (a sandbox while you develop). See
[Credentials and Authentication](credentials-and-auth) and
[Registries and Environments](registries-and-environments).

## Build a record

You can build a `ContentRecord` from XML or JSON you already have, or
construct one programmatically. From XML:

```python
from eidr.models import ContentRecord

record = ContentRecord.from_xml(open("new_record.xml", "rb").read())
```

When registering, **do not include an ID** — the registry assigns it.
The record carries the descriptive metadata (title, referent type,
structural type, status, language, and so on).

Language fields follow standard tags:

{include: inc-language-codes}

## Submit

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    token = client.register(record)
    print("submitted:", token)
```

By default `register()` is **deferred**: it returns a `Token` you poll
for the outcome and the new ID. See
[Deferred Operations and Status](deferred-operations-and-status).

## Immediate vs deferred

Pass `immediate=True` to get the created record back directly instead
of a token, when the registry can process the write synchronously:

```python
created = client.register(record, immediate=True)   # usually a ContentRecord
print("new ID:", created.id)
```

Under load the registry may deflect an `immediate=True` write to
asynchronous handling, and you then get a `Token` instead of the record.
Code that uses `immediate=True` must handle both; see
[Deferred Operations and Status](deferred-operations-and-status). For bulk or high-volume registration,
deferred (token) submission is the norm.

## De-duplication

Registration runs de-duplication to avoid creating a record that
duplicates an existing one. Control how matches are handled with
`dedupe_mode`:

{include: inc-dedupe-modes}

How a duplicate verdict reaches you depends on the write. With
`immediate=True` it raises `EIDRDuplicateError`; see
[Error Handling](error-handling). On a deferred write it is not an
exception: the token polls as `SUCCESS`, and each
`token.operation_statuses()[i].duplicates` lists `DuplicateCandidate`s
(`id`, `score`, `low_threshold`, `high_threshold`, `details`).

### Checking for duplicates first

`match()` asks the registry how it would de-duplicate a record without
registering it. It is always immediate, and it usually returns the
existing `ContentRecord` the registry judged closest, which is **not**
your submission:

```python
closest = client.match(record)
```

## Validate before you submit

Catch structural problems locally before the round-trip by passing
`validate=True`, or by calling the record's own validator:

```python
report = record.validate(mode="create")
if report:
    for err in report:
        print(err.code, err.message)
else:
    token = client.register(record)
```

`validate(mode="create")` enforces the EIDR submission profile:
required fields, controlled-vocabulary checks (ReferentType, Mode,
Status, StructuralType), credit caps, and the empty-tag rule. It does
**not** validate country/region codes or resolve ID references — those
remain the registry's job. `mode="create"` additionally requires the
ID to be absent, and `mode="modify"` requires it to be present. Any
other `mode` value raises `ValueError`.

A few fields the schema makes optional are reported in
`report.warnings` when absent, not as errors: `SeriesClass` on a
Series, `SequenceNumber` on a Season, and `EditClass` on an Edit (SDK
1.5.0; earlier releases refused records without them). Warnings never
make the report truthy, and `validate=True` ignores them.

The registry refuses any empty element outright. To see where a record
has them, `eidr.models.find_empty_tags(record.data)` returns the path of
each one; `eidr.models.strip_empty_tags(record.data)` removes them in place
(or pass `strip_empty=True` to the write call).

There is one exception. In a Manifestation's `Digital` block, each
container `Track` needs a track reference, and a track with none must
carry a single empty `<md:InternalTrackReference>`. The registry requires
that element and refuses the record without it. From SDK 1.5.1, neither
function touches it, and `validate()` does not flag it.

## Prerequisites

- [Credentials and Authentication](credentials-and-auth)
- [The EIDR Data Model](the-data-model)

## Next steps

- [Deferred Operations and Status Polling](deferred-operations-and-status)
- [Modifying Records](modifying-records)

## Related

- [Working with Alternate IDs](working-with-alt-ids)
- [Promoting, Deleting, and Aliasing](promote-delete-alias)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
