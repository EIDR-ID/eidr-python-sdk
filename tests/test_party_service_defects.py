"""Four Party / Service defects reported by python-tools on 2026-09-10.

1. ``ContactInfo.from_codec`` only read bare field names; the wire form
   is the MovieLabs namespace (``<md:Name>``), so ``contact_info`` was
   ``None`` for every real party record.
2. ``service_parent`` only recognized ``Code 4`` as "no parent"; the
   registry answers ``Code 18 no parent`` for a root-level service.
3. ``service_children`` did not recognize ``Code 19 no children`` at all.
4. The parameter-only party / service writes discarded the response
   body, so a registry rejection (HTTP 200, non-zero ``<Code>``) read as
   success.

Bodies are the ones captured on production / sandbox2 (probe runs of
2026-09-07 and 2026-09-10) or reproduced with the registry's envelope.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest

from eidr.client import AsyncClient, Client
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRNotFoundError, EIDRRegistryError, EIDRValidationError
from eidr.models import EIDRID, PartyRecord
from eidr.models._value_objects import ContactInfo
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
SUPER = Credentials(user_id="10.5238/su", party_id="10.5237/superparty", password="p")
Handler = Callable[[httpx.Request], httpx.Response]


def make_client(handler: Handler) -> Client:
    return Client(
        REGISTRY,
        SUPER,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def make_async_client(handler: Handler) -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        SUPER,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _envelope(code: int, type_str: str, details: str | None = None) -> str:
    d = f"<Details>{details}</Details>" if details else ""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Response xmlns="http://www.eidr.org/schema" version="2.7.1">'
        f"<Status><Code>{code}</Code><Type>{type_str}</Type>{d}</Status></Response>"
    )


# Production, 10.5237/9DD9-E249 (MovieLabs), 2026-09-10. The contact is a placeholder.
MOVIELABS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/9DD9-E249</ID>"
    "<PartyName><md:DisplayName>MovieLabs</md:DisplayName></PartyName>"
    "<ContactInfo><md:Name>Jo Example</md:Name>"
    "<md:PrimaryEmail>jo@party.example</md:PrimaryEmail></ContactInfo>"
    "<Active>true</Active><AllowedRoles>Registrant</AllowedRoles></Party>"
)
# Sandbox2 superparty record (probe 2026-09-07): every ContactInfo field.
# The address and phone number are placeholders.
SUPERPARTY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/superparty</ID>"
    '<PartyName organizationID="EIDR"><md:DisplayName>EIDR Operations</md:DisplayName>'
    "<md:SortName>EIDR Operations</md:SortName></PartyName>"
    "<ContactInfo><md:Name>EIDR Support</md:Name>"
    "<md:PrimaryEmail>support@eidr.org</md:PrimaryEmail>"
    "<md:AlternateEmail>info@eidr.org</md:AlternateEmail>"
    "<md:Address>EIDR, 1 Example Street, Example City, CA, 90000"
    "</md:Address>"
    '<md:Phone type="work">555-010-0100</md:Phone></ContactInfo>'
    "<Active>true</Active><AllowedRoles>Registrant</AllowedRoles></Party>"
)


class TestContactInfoWireForm:
    def test_md_prefixed_fields_are_read(self) -> None:
        ci = PartyRecord.from_xml(MOVIELABS.encode()).contact_info
        assert ci is not None
        assert ci.name == "Jo Example"
        assert ci.primary_email == "jo@party.example"

    def test_every_field(self) -> None:
        ci = PartyRecord.from_xml(SUPERPARTY.encode()).contact_info
        assert ci is not None
        assert ci.alternate_emails == ("info@eidr.org",)
        assert ci.addresses[0].startswith("EIDR, 1 Example Street")
        assert ci.phones[0].number == "555-010-0100"
        assert ci.phones[0].type == "work"

    def test_bare_names_still_accepted_for_hand_built_dicts(self) -> None:
        ci = ContactInfo.from_codec({"Name": "x", "PrimaryEmail": "x@y.z"})
        assert ci is not None and ci.name == "x"

    def test_to_codec_emits_the_wire_spelling(self) -> None:
        ci = ContactInfo(name="x", primary_email="x@y.z", addresses=("a",))
        assert ci.to_codec() == {"md:Name": "x", "md:PrimaryEmail": "x@y.z", "md:Address": ["a"]}
        assert ContactInfo.from_codec(ci.to_codec()) == ci

    def test_superparty_id_parses(self) -> None:
        eid = EIDRID.parse("10.5237/superparty")
        assert eid.suffix == "superparty"
        assert eid.canonical() == "10.5237/superparty"
        assert PartyRecord.from_xml(SUPERPARTY.encode()).id == eid


class TestServiceGraphEmptyAnswers:
    def test_no_parent_is_none(self) -> None:  # code 18, resolve.eidr.org 10.5239/1575-4C9C
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_envelope(18, "no parent", "10.5239/1575-4C9C"))

        with make_client(handler) as client:
            assert client.service_parent("10.5239/1575-4C9C") is None

    def test_no_children_is_empty(self) -> None:  # code 19, resolve.eidr.org 10.5239/6C21-2D32
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_envelope(19, "no children", "10.5239/6C21-2D32"))

        with make_client(handler) as client:
            result = client.service_children("10.5239/6C21-2D32")
        assert result.service_id == "10.5239/6C21-2D32"
        assert result.child_ids == [] and result.children == []
        assert not result

    def test_other_errors_still_raise(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_envelope(8, "bad id error", "10.5239/0000-0000"))

        with make_client(handler) as client:
            with pytest.raises(EIDRNotFoundError):
                client.service_parent("10.5239/0000-0000")
            with pytest.raises(EIDRNotFoundError):
                client.service_children("10.5239/0000-0000")

    def test_async_mirrors(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if "/service/parent/" in request.url.path:
                return httpx.Response(200, text=_envelope(18, "no parent"))
            return httpx.Response(200, text=_envelope(19, "no children"))

        async def run() -> tuple[object, int]:
            async with make_async_client(handler) as client:
                parent = await client.service_parent("10.5239/1575-4C9C")
                children = await client.service_children("10.5239/6C21-2D32")
                return parent, len(children.child_ids)

        assert asyncio.run(run()) == (None, 0)


REJECTED = _envelope(4, "validation error", "no such party")
OK = _envelope(0, "success")

WRITES: list[tuple[str, tuple[object, ...]]] = [
    ("delete_party", ("10.5237/805A-BE88",)),
    ("alias_party", ("10.5237/805A-BE88", "10.5237/8340-5F9F")),
    ("activate_party", ("10.5237/805A-BE88",)),
    ("deactivate_party", ("10.5237/805A-BE88",)),
    ("change_party_password", ("10.5237/805A-BE88", "new-pw")),
    ("delete_service", ("10.5239/CB5F-4F4E",)),
    ("alias_service", ("10.5239/B375-AF2D", "10.5239/CB5F-4F4E")),
]


class TestParameterOnlyWritesReadTheirResponse:
    @pytest.mark.parametrize(("method", "args"), WRITES, ids=[w[0] for w in WRITES])
    def test_rejection_raises(self, method: str, args: tuple[object, ...]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=REJECTED)

        with make_client(handler) as client, pytest.raises(EIDRValidationError) as ei:
            getattr(client, method)(*args)
        assert "no such party" in str(ei.value)

    @pytest.mark.parametrize(("method", "args"), WRITES, ids=[w[0] for w in WRITES])
    def test_success_returns_none(self, method: str, args: tuple[object, ...]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=OK)

        with make_client(handler) as client:
            assert getattr(client, method)(*args) is None

    @pytest.mark.parametrize(("method", "args"), WRITES, ids=[w[0] for w in WRITES])
    def test_async_rejection_raises(self, method: str, args: tuple[object, ...]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=REJECTED)

        async def run() -> None:
            async with make_async_client(handler) as client:
                await getattr(client, method)(*args)

        with pytest.raises(EIDRValidationError):
            asyncio.run(run())

    def test_admin_response_rejection_raises_too(self) -> None:
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<AdminResponse xmlns="http://www.eidr.org/schema">'
            "<Code>13</Code><Type>bad party</Type><Details>10.5237/0000-0001</Details>"
            "</AdminResponse>"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=body)

        with make_client(handler) as client, pytest.raises(EIDRRegistryError):
            client.deactivate_party("10.5237/0000-0001")
