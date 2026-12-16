# Async Usage

> **Path:** both   **Audience:** Developers using the SDK from async code.

The SDK has a full async client that mirrors the sync `Client`. Every
method is a coroutine with the same arguments; the auto-paging
iterators become async iterators. If you know the sync API, you know
the async one.

## The async client

```python
import asyncio
from eidr import AsyncClient, Credentials

async def main():
    async with AsyncClient("sandbox2", Credentials.load()) as client:
        rec = await client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
        print(rec.resource_name)

asyncio.run(main())
```

Use `async with` for lifecycle (or call `await client.aclose()`; there
is no `close()`), and `await` every operation. The method names and
arguments match `Client` one-for-one. The return types match too,
except that deferred writes return `AsyncToken` and the batch methods
return `AsyncBatchToken`.

## Async iterators

The auto-paging iterators return async iterators — use `async for`:

```python
async with AsyncClient("sandbox2", Credentials.load()) as client:
    async for rec in client.iter_query('/FullMetadata/BaseObjectData/ReferentType "Movie"'):
        print(rec.id)
```

## Async tokens

Deferred writes return an `AsyncToken`, whose poll/wait methods are
coroutines:

```python
async with AsyncClient("sandbox2", Credentials.load()) as client:
    token = await client.register(record)
    status = await token.wait(timeout=300)
```

A token from the sync client can be bridged into async with
`token.to_async(async_client)` (and a `BatchToken` likewise) when you
need to continue an operation started synchronously in an async
context. The reverse conversion is
deliberately not offered.

## The async mirror client

The pull mirror has an async counterpart too — `AsyncMirrorClient`
mirrors `MirrorClient`, with `iter_transactions()` as an async
iterator:

```python
from eidr.mirror import AsyncMirrorClient

async with AsyncMirrorClient("resolve", Credentials.load()) as mc:
    head = await mc.latest()
    async for txn in mc.iter_transactions(start=cursor):
        await handle(txn)
```

## When to use async

Reach for the async client when your application is already
async (a FastAPI service, an asyncio pipeline) or when you're issuing
many concurrent registry calls and want to overlap their latency. For
simple scripts, the sync client is simpler and just as correct.

## Related

- [Deferred Operations and Status Polling](deferred-operations-and-status)
- [Consuming the Transaction Feed](mirror-transaction-feed)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
