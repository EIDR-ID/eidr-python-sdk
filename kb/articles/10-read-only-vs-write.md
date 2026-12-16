# Read-Only vs Write Access

> **Path:** both   **Audience:** Anyone figuring out what they can do with or without credentials and permissions.

EIDR draws a clear line between what anyone can do (read) and what
requires an account and permissions (write). Knowing which side of the
line an operation falls on saves confusion about why a call needs
credentials.

## Resolving is free and anonymous

Resolving a record by its ID works **without credentials** against the
`resolve` service:

```python
from eidr import Client

with Client("resolve") as client:
    record = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
```

No account, no cost, no header. This is by design — EIDR IDs are meant
to be embedded and resolved everywhere.

Registry policy keeps only ID resolution public, and an anonymous
resolve leaves out a record's alternate IDs and a Party's contact
details. Queries, party and service searches, alternate-ID lookups,
graph traversal, and virtual fields refuse anonymous callers with
`EIDRAuthenticationError` (checked against `resolve` on 2026-12-01). The
Video Service parent and children lookups work anonymously.

## Writes require an account and permissions

Registering, modifying, deleting, promoting, aliasing, managing
relationships, and video service writes all **require
credentials** and the appropriate permissions on your EIDR account:

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    token = client.register(new_record)
```

Two things gate a write:

1. **Authentication** — valid credentials identify you. See
   [Credentials and Authentication](credentials-and-auth).
2. **Authorization** — your account's role and access-control settings
   determine what you're permitted to do. A record's registrant, for
   example, can modify it; another party generally cannot. The
   registry enforces this and returns an authorization error
   (`EIDRAuthorizationError`) when a permitted-but-not-for-you
   operation is attempted.

### Seeing who may change a record

Each Content record carries seven access-control lists, one per
permission, named by the `AclType` enum (`MODIFY`, `DELETE`, `PROMOTE`,
`VIEW`, `READ_PROVENANCE`, `READ_ACL`, `WRITE_ACL`). Read one with
`acl_read`:

```python
from eidr import AclType

parties = client.acl_read("10.5240/XXXX-XXXX-XXXX-XXXX-XXXX-C", AclType.MODIFY)
```

It returns the distinct Party IDs on that list, in registry order.
`acl_read` arrived in SDK 1.3.0. Changing an ACL is done by EIDR
operations.

## The pull mirror is read-only

The pull mirror lets you maintain a local copy of the registry, but it
is strictly read-only — it's a way to *consume* the registry's data,
not to write to it. It does require credentials for the feed (unlike
anonymous resolves). See [Pull Mirror: Overview](pull-mirror-overview).

## Anonymous reads

When you construct a client with no credentials, the SDK operates in
anonymous mode and sends no `Authorization` header. It does not warn
you that a result is thinner than an authenticated one would be: an
anonymous resolve simply comes back without alternate IDs or Party
contact details. Reads the registry keeps private fail with
`EIDRAuthenticationError`.

## Next steps

- [Credentials and Authentication](credentials-and-auth)
- [Registries and Environments](registries-and-environments)

## Related

- [What Is EIDR?](what-is-eidr)

## Reference

- [Error Handling](error-handling)

{include: inc-support-footer}
