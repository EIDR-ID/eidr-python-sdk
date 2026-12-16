# Promoting, Deleting, and Aliasing

> **Path:** both   **Audience:** Anyone managing a record's lifecycle after it's created.

Beyond create and modify, three lifecycle operations manage a record's
publication state and identity: promote, delete, and alias. Each is a
write and returns a token by default.

## Promote

New records can be created *in development* — visible to you but not
yet published. **Promote** moves an in-development record to the public
`valid` state, which triggers de-duplication review:

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    token = client.promote("10.5240/1489-B815-3AAF-8A55-A612-A")
```

Use the in-development → promote flow when you want to stage a record,
verify it, and only then expose it publicly. A direct registration
into `valid` skips this staging.

## Delete

**Delete** aliases a record to the EIDR tombstone record
(`10.5240/0000-0000-0000-0000-0000-X`); the ID still resolves, following
the alias to the tombstone. Because EIDR IDs are permanent, delete is
used for records that should never have been public (mistakes,
test data in production); it does not make the ID reusable:

```python
token = client.delete("10.5240/1489-B815-3AAF-8A55-A612-A")
```

Delete is distinct from marking a record inactive or invalid via its
status — deletion is a stronger, administrative action.

## Alias

When two records turn out to describe the same thing, **alias** points
one at the other. The aliased (source) ID still resolves, but it
directs callers to the surviving (target) record:

```python
token = client.alias(
    "10.5240/AAAA-...-source",     # the ID being aliased away
    "10.5240/BBBB-...-target",     # the surviving record
)
```

After aliasing, `resolve()` on the source ID follows the alias to the
target by default (see [Resolving Records](resolving-records)). This is
how EIDR reconciles duplicates without ever breaking an ID that's
already in use out in the world.

## Immediate vs deferred

All three return a `Token` to poll by default. With `immediate=True`
they return `None` on success, and a rejection raises. They also accept `wait_timeout` to block for
a bounded time. See
[Deferred Operations and Status](deferred-operations-and-status).

## De-duplication

Promoting a record to `valid` runs de-duplication on it. A single
`promote()` always uses the `normal` mode; to choose a mode, promote
through `promote_batch()`, which takes `dedupe_mode`:

{include: inc-dedupe-modes}

## Prerequisites

- [Registering Content Records](registering-content)
- [Modifying Records](modifying-records)

## Next steps

- [Content Relationships](relationships)

## Related

- [Resolving Records](resolving-records)
- [Deferred Operations and Status Polling](deferred-operations-and-status)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
