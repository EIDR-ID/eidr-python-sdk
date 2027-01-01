"""``service_children`` against a response captured from sandbox2.

``fixtures/service_children_full.xml`` is the body of an anonymous
``GET /service/children/10.5239/1575-4C9C`` on sandbox2, 2026-12-31,
committed byte for byte. The registry answers with a
``<ServiceQueryResults>`` holding one full ``<Service>`` record per child,
each with its own ``<Parent>``. Until 1.5.0, ``child_ids`` was filled only
from ID-only entries, so it was empty for this response.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from eidr.client import AsyncClient, Client, ServiceChildrenResults
from eidr.client._http import TransportConfig
from eidr.registries import Registry

PARENT = "10.5239/1575-4C9C"
BODY = (Path(__file__).parent / "fixtures" / "service_children_full.xml").read_bytes()
REGISTRY = Registry(
    name="TEST", url="https://test.example/EIDR", writable=False, description="Test"
)


def _handler(request: httpx.Request) -> httpx.Response:
    assert f"/service/children/{PARENT}" in str(request.url)
    return httpx.Response(200, content=BODY)


def _config() -> TransportConfig:
    mock = httpx.MockTransport(_handler)
    return TransportConfig(max_retries=0, httpx_transport=mock, async_httpx_transport=mock)


def _check(result: ServiceChildrenResults) -> None:
    assert len(result.children) == 12
    assert len(result) == 12
    records = result.child_records
    assert result.child_ids == [str(r.id) for r in records]
    assert PARENT not in result.child_ids
    assert all(cid.startswith("10.5239/") for cid in result.child_ids)
    assert len(set(result.child_ids)) == 12


def test_sync_client_fills_child_ids_from_full_records() -> None:
    with Client(REGISTRY, transport_config=_config()) as client:
        _check(client.service_children(PARENT))


async def test_async_client_fills_child_ids_from_full_records() -> None:
    async with AsyncClient(REGISTRY, transport_config=_config()) as client:
        _check(await client.service_children(PARENT))
