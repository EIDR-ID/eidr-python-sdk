"""Resolve multiple records concurrently using AsyncClient.

Demonstrates the bulk-read pattern with ``AsyncClient`` and
``asyncio.gather``. For workflows that need to resolve dozens or
hundreds of records, parallel async resolution can be 10-50× faster
than sequential sync resolves, depending on registry latency.

The httpx connection pool is shared across all concurrent requests
within one ``AsyncClient`` instance, so connection overhead is
amortized.

Run with::

    python -m examples.async_concurrent_resolve
"""

from __future__ import annotations

import asyncio

from eidr import AsyncClient, registries
from eidr.errors import EIDRNotFoundError

# A handful of stable EIDR test records.
TEST_IDS = [
    "10.5240/7791-8534-2C23-9030-8610-5",  # The Great Train Robbery (1903)
    # Add more known-good IDs here for a real bulk-resolve demonstration.
    # "10.5240/...",
]


async def resolve_one(client: AsyncClient, asset_id: str) -> str:
    """Resolve one record; return a one-line summary or an error message."""
    try:
        record = await client.resolve(asset_id)
    except EIDRNotFoundError:
        return f"  {asset_id}: NOT FOUND"
    except Exception as exc:
        return f"  {asset_id}: ERROR ({type(exc).__name__}: {exc})"

    return (
        f"  {asset_id}: "
        f"name={record.resource_name!r} "
        f"year={record.release_date} "
        f"country={record.country_of_origin}"
    )


async def main() -> None:
    # Anonymous client against the public RESOLVE registry.
    async with AsyncClient(registries.RESOLVE) as client:
        print(f"Resolving {len(TEST_IDS)} records concurrently...")
        print("=" * 70)

        # asyncio.gather schedules all resolves to run concurrently.
        # The connection pool inside the AsyncClient handles
        # multiplexing across HTTP/2 streams (where supported) and
        # falls back to multiple parallel connections otherwise.
        results = await asyncio.gather(
            *(resolve_one(client, asset_id) for asset_id in TEST_IDS),
        )

        for line in results:
            print(line)

        print("=" * 70)
        print(f"Resolved {len(results)} records.")


if __name__ == "__main__":
    asyncio.run(main())
