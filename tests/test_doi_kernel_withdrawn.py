"""The DOI kernel view is withdrawn until the registry's new format lands.

Operator ruling, 2026-11-24. Registry engineering said on 2026-10-11 that
it is "about to replace the doi resolution format code", and the SDK's
``KernelMetadata`` was built from bodies captured in the current format.
Rather than keep a typed view that may break or quietly read empty when
the format changes, ``resolve()`` and ``resolve_xml()`` refuse the view
for every record kind, before any request is sent, with a polite
``EIDRSDKPolicyError`` (policy ``"doi_kernel_unavailable"``).

What is deliberately kept, and pinned here so restoring the view is
deleting one guard: the ``ResolutionType.DOI_KERNEL`` member and every
shorthand for it, and the offline ``KernelMetadata`` parser for kernel
XML a caller already holds. The request-side tests the view must pass
when it returns are in ``tests/test_resolution_types.py`` under a strict
``xfail``.

No response bodies are asserted here: every test checks that no request
was made at all.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest

from eidr.client import AsyncClient, Client, ResolutionType
from eidr.client._http import TransportConfig
from eidr.client._shared import DOI_KERNEL_UNAVAILABLE_POLICY
from eidr.credentials import Credentials
from eidr.errors import EIDRClientError, EIDRSDKPolicyError
from eidr.models import KernelMetadata
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/FFDA-9947", password="p")
FIXTURES = Path(__file__).parent / "fixtures"

IDS = [
    pytest.param("10.5240/C093-2E28-D96C-96D6-2D3D-2", id="content"),
    pytest.param("10.5237/superparty", id="party"),
    pytest.param("10.5239/1575-4C9C", id="service"),
]
SPELLINGS = [
    ResolutionType.DOI_KERNEL,
    "DOIKernel",
    "doikernel",
    "doi",
    "kernel",
    "kernelmetadata",
    "dk",
]


def _refuse(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"no request may be sent, got {request.url}")


def _client() -> Client:
    return Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(_refuse)
        ),
    )


def _async_client() -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(_refuse)
        ),
    )


class TestRefusedBeforeAnyRequest:
    @pytest.mark.parametrize("eidr_id", IDS)
    @pytest.mark.parametrize("spelling", SPELLINGS)
    def test_resolve_xml(self, eidr_id: str, spelling: ResolutionType | str) -> None:
        with _client() as client, pytest.raises(EIDRSDKPolicyError) as info:
            client.resolve_xml(eidr_id, resolution_type=spelling)
        assert info.value.policy == DOI_KERNEL_UNAVAILABLE_POLICY == "doi_kernel_unavailable"
        assert info.value.operation == "resolve_xml"

    @pytest.mark.parametrize("eidr_id", IDS)
    def test_resolve(self, eidr_id: str) -> None:
        with _client() as client, pytest.raises(EIDRSDKPolicyError) as info:
            client.resolve(eidr_id, resolution_type="doi")
        assert info.value.policy == DOI_KERNEL_UNAVAILABLE_POLICY
        assert info.value.operation == "resolve"

    @pytest.mark.parametrize("eidr_id", IDS)
    def test_async_resolve_xml(self, eidr_id: str) -> None:
        async def go() -> None:
            async with _async_client() as client:
                await client.resolve_xml(eidr_id, resolution_type="doi")

        with pytest.raises(EIDRSDKPolicyError) as info:
            asyncio.run(go())
        assert info.value.operation == "resolve_xml"

    @pytest.mark.parametrize("eidr_id", IDS)
    def test_async_resolve(self, eidr_id: str) -> None:
        async def go() -> None:
            async with _async_client() as client:
                await client.resolve(eidr_id, resolution_type=ResolutionType.DOI_KERNEL)

        with pytest.raises(EIDRSDKPolicyError) as info:
            asyncio.run(go())
        assert info.value.operation == "resolve"


class TestTheMessage:
    def test_it_is_polite_names_the_id_and_says_what_to_do(self) -> None:
        with _client() as client, pytest.raises(EIDRSDKPolicyError) as info:
            client.resolve_xml(" 10.5237/superparty ", resolution_type="doi")
        message = str(info.value)
        assert message.startswith("Sorry, the DOI kernel view is temporarily unavailable")
        assert "'10.5237/superparty'" in message
        assert "resolve_xml()" in message
        assert "replacing its DOI resolution format" in message
        assert "will return" in message
        assert "Full view" in message

    def test_existing_handlers_still_catch_it(self) -> None:
        # EIDRSDKPolicyError is an EIDRClientError, so a caller already
        # catching client-side errors needs no change.
        with _client() as client, pytest.raises(EIDRClientError):
            client.resolve_xml("10.5237/superparty", resolution_type="doi")


class TestWhatIsKept:
    def test_the_member_and_shorthands_still_parse(self) -> None:
        for spelling in SPELLINGS:
            assert ResolutionType.parse(spelling) is ResolutionType.DOI_KERNEL

    def test_other_views_are_untouched(self) -> None:
        sent: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(str(request.url))
            return httpx.Response(200, text="<AlternateIDs xmlns='http://www.eidr.org/schema'/>")

        client = Client(
            REGISTRY,
            CREDS,
            transport_config=TransportConfig(
                max_retries=0, httpx_transport=httpx.MockTransport(handler)
            ),
        )
        with client:
            client.resolve_xml("10.5240/C093-2E28-D96C-96D6-2D3D-2", resolution_type="altids")
        assert len(sent) == 1
        assert "type=AlternateIDs" in sent[0]

    @pytest.mark.parametrize(
        "fixture", ["view_doi_kernel_creation.xml", "view_doi_kernel_party.xml"]
    )
    def test_kernel_xml_already_held_still_parses_offline(self, fixture: str) -> None:
        kernel = KernelMetadata.from_xml((FIXTURES / fixture).read_text(encoding="utf-8"))
        assert kernel.referent_doi_name
