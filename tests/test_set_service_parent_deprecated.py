"""``set_service_parent`` is deprecated: the registry has no such operation.

Verified on sandbox2 on 2026-09-12 with two freshly created services:
``POST /service/parent/{id}?parent=`` answers ``Code 3 invalid request``.
Until 1.4 the method sent that request and raised the rejection. Since 1.4
(operator ruling D25, 2026-12-04) it warns and refuses with
``EIDRSDKPolicyError`` before anything is sent.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from eidr.client import AsyncClient, Client
from eidr.client._http import TransportConfig
from eidr.client._shared import SERVICE_REPARENT_UNSUPPORTED_POLICY
from eidr.credentials import Credentials
from eidr.errors import EIDRSDKPolicyError
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/superparty", password="p")


def _no_request(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"set_service_parent must not send anything: {request.url}")


def test_sync_warns_and_refuses_before_sending() -> None:
    client = Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(_no_request)
        ),
    )
    with (
        client,
        pytest.warns(DeprecationWarning, match="no reparent-service operation"),
        pytest.raises(EIDRSDKPolicyError, match="modify_service") as ei,
    ):
        client.set_service_parent("10.5239/0C5A-A76A", "10.5239/B3B3-9194")
    assert ei.value.policy == SERVICE_REPARENT_UNSUPPORTED_POLICY
    assert ei.value.operation == "set_service_parent"


def test_async_warns_and_refuses_before_sending() -> None:
    async def run() -> None:
        async with AsyncClient(
            REGISTRY,
            CREDS,
            transport_config=TransportConfig(
                max_retries=0, async_httpx_transport=httpx.MockTransport(_no_request)
            ),
        ) as client:
            await client.set_service_parent("10.5239/0C5A-A76A", "10.5239/B3B3-9194")

    with (
        pytest.warns(DeprecationWarning),
        pytest.raises(EIDRSDKPolicyError) as ei,
    ):
        asyncio.run(run())
    assert ei.value.policy == SERVICE_REPARENT_UNSUPPORTED_POLICY


def test_an_empty_id_is_still_a_value_error() -> None:
    """The arguments are checked before the refusal, as before 1.4."""
    with (
        Client(REGISTRY, CREDS) as client,
        pytest.warns(DeprecationWarning),
        pytest.raises(ValueError),
    ):
        client.set_service_parent("", "10.5239/B3B3-9194")
