# Registries and Environments

> **Path:** both   **Audience:** Anyone deciding which EIDR environment to point their code at.

EIDR runs several environments: a production registry, two sandboxes
for testing, and a fast read-only resolver. Choosing the right one —
and never testing writes against production — is basic operational
hygiene.

## The environments

{include: inc-registry-endpoints}

## Which one to use

- **Developing or testing anything that writes?** Use a **sandbox**.
  Sandboxes are full read/write registries with separate data, so you
  can register, modify, and delete freely without touching production.
- **Reading production data anonymously?** Use **`resolve`**. It's
  optimized for fast reads and needs no credentials. It's also where
  the production pull-mirror feed lives.
- **Making live registrations or modifications?** Use **`production`**,
  with credentials, once you've validated your workflow on a sandbox.

## The read-only resolver

`resolve` is read-only by design. If you try to write to it, the SDK
raises `EIDRReadOnlyRegistryError` before making a network call — a
guard against accidentally pointing a write workflow at the resolver.
For writes, target `production` or a sandbox.

## Sandboxes have their own everything

Each sandbox has its own data, its own credentials, and its own mirror
feed service. A record you register in `sandbox2` does not appear in
`sandbox1` or `production`. Credentials are environment-specific too:
a sandbox account is separate from a production account.

## Selecting an environment in code

```python
from eidr import Client, Credentials, registries

# Anonymous read against the resolver
with Client("resolve") as client:
    ...

# Authenticated work against a sandbox
with Client("sandbox2", Credentials.load()) as client:
    ...

# Production (constant or name both work)
with Client(registries.PRODUCTION, Credentials.load()) as client:
    ...
```

## Prerequisites

- [What Is EIDR?](what-is-eidr)

## Next steps

- [Installing the SDK](install-the-sdk)
- [Credentials and Authentication](credentials-and-auth)

## Related

- [Read-Only vs Write Access](read-only-vs-write)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
