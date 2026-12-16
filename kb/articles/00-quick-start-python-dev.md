# Quick Start for Python Developers

> **Path:** fast   **Audience:** Fluent Python developers who want the EIDR specifics and a jump table into the rest of the KB.

The EIDR Python SDK gives you typed, ergonomic access to EIDR's
Content, Party, and Video Service registries over the native XML REST
API. Here is the shortest path to a working call, then an index into
everything else.

## Install

{include: inc-install-commands}

## Resolve a record (no credentials)

Reads against the public `resolve` service are anonymous:

```python
from eidr import Client

with Client("resolve") as client:
    record = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
    print(record.resource_name)   # The Great Train Robbery
```

That's the whole loop: construct a `Client`, call a method, use the
typed result. Every record is also available as XML bytes or MDDF
JSON — see [Access Modes](access-modes-xml-json-objects).

## Authenticate (for writes and non-public reads)

{include: inc-credential-sources}

Then pass the credentials and target a writable registry:

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:
    result = client.register(new_record, immediate=True)  # usually the new ContentRecord; a Token if the registry defers
```

## Jump table

**Reading:**
[Resolving Records](resolving-records) ·
[Querying Content](querying-content) ·
[Finding Parties and Services](finding-parties-and-services) ·
[Video Service Graph](service-graph) ·
[Virtual Fields](virtual-fields)

**Writing:**
[Registering Content](registering-content) ·
[Modifying Records](modifying-records) ·
[Alternate IDs](working-with-alt-ids) ·
[Promote / Delete / Alias](promote-delete-alias) ·
[Relationships](relationships) ·
[Deferred Operations and Status](deferred-operations-and-status) ·
[Party and Service Writes](party-and-service-writes)

**Pull mirror:**
[Overview](pull-mirror-overview) ·
[Transaction Feed](mirror-transaction-feed) ·
[Registry Dump](mirror-registry-dump)

**Reference:**
[Client Method Reference](client-method-reference) ·
[Error Handling](error-handling) ·
[Async Usage](async-usage) ·
[Tracing](tracing-and-support) ·
[Stability and Versioning](stability-and-versioning)

## Related

- [Start Here: New to EIDR and Python](start-here-new-to-eidr) — the guided path
- [Documentation Map](documentation-map)

{include: inc-support-footer}
