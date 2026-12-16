"""A malformed <VirtualFields> answer raises inside the SDK hierarchy (FCR BA-12).

``VirtualFields.from_codec_dict`` raises a bare ``ValueError`` when
``<ID>`` is missing; both clients now report that as
``EIDRProtocolError``, as they do every other malformed shape.

The body is the 2026-09-07 sandbox2 probe capture of
``GET /virtual/object/{id}`` (python-tools
docs/research/probe-results-2026-09-07-1220.md, "virtual.object"), used
as captured and then with ``<ID>`` removed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest

from eidr.client import AsyncClient, Client
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRProtocolError
from eidr.models.virtual import VirtualFields
from eidr.registries import Registry

REGISTRY = Registry(
    name="TEST",
    url="https://test.example/EIDR",
    writable=True,
    description="Test registry",
)
CREDS = Credentials(user_id="10.5238/testuser", party_id="10.5237/FFDA-9947", password="testpw")
ASSET = "10.5240/C093-2E28-D96C-96D6-2D3D-2"
# The capture verbatim; the SelfDefined text is held apart only to keep
# the source within the line limit.
SELF_DEFINED = "Kyohei Shibata Kiyokazu Nishikiori Kenji Otsuki ! [ai ou] Yukihiko Tsutsumi"
CAPTURED = f"""<?xml version="1.0" ?>
<Response xmlns="http://www.eidr.org/schema" version="2.7.1">
 <Status>
  <Code>0</Code>
  <Type>success</Type>
 </Status>
 <VirtualFields>
  <ID>{ASSET}</ID>
  <Full>Yukihiko Tsutsumi ! [ai ou] Kyohei Shibata Kiyokazu Nishikiori Kenji Otsuki</Full>
  <SelfDefined>{SELF_DEFINED}</SelfDefined>
 </VirtualFields>
</Response>
"""
WITHOUT_ID = CAPTURED.replace(f"  <ID>{ASSET}</ID>\n", "")


def _sync(body: str) -> VirtualFields:
    config = TransportConfig(
        max_retries=0,
        httpx_transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)),
    )
    with Client(REGISTRY, CREDS, transport_config=config) as client:
        return client.virtual_fields(ASSET)


def _async(body: str) -> VirtualFields:
    config = TransportConfig(
        max_retries=0,
        async_httpx_transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body)),
    )

    async def go() -> VirtualFields:
        async with AsyncClient(REGISTRY, CREDS, transport_config=config) as client:
            return await client.virtual_fields(ASSET)

    return asyncio.run(go())


RUNNERS = [pytest.param(_sync, id="sync"), pytest.param(_async, id="async")]


@pytest.mark.parametrize("run", RUNNERS)
def test_captured_body_reads(run: Callable[[str], VirtualFields]) -> None:
    vf = run(CAPTURED)
    assert vf.id == ASSET
    assert vf.full is not None
    assert vf.self_defined == SELF_DEFINED


@pytest.mark.parametrize("run", RUNNERS)
def test_missing_id_is_a_protocol_error(run: Callable[[str], VirtualFields]) -> None:
    with pytest.raises(EIDRProtocolError, match="malformed <VirtualFields>"):
        run(WITHOUT_ID)
