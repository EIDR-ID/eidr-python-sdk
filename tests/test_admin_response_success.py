"""Party / user administrative writes answer with ``<AdminResponse>`` on success.

Captured on sandbox2 (probe run 2026-09-07 12:20)::

    <AdminResponse xmlns="http://www.eidr.org/schema">
      <Code>0</Code><Type>success</Type><Details>10.5237/805A-BE88</Details>
    </AdminResponse>

Until 1.2.0 ``parse_response`` treated an ``AdminResponse`` with Code 0
as a protocol violation ("we've never seen one"), so a successful
``create_party`` raised ``EIDRProtocolError``. Service writes answer
with the ordinary ``<Response><Status>`` envelope and were unaffected.
"""

from __future__ import annotations

import httpx
import pytest

from eidr.client import Client
from eidr.client._http import TransportConfig
from eidr.client._response import extract_status_details, parse_response
from eidr.credentials import Credentials
from eidr.errors import EIDRRegistryError
from eidr.models import PartyRecord
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
SUPER = Credentials(user_id="10.5238/su", party_id="10.5237/superparty", password="p")

ADMIN_CREATED = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>0</Code><Type>success</Type><Details>10.5237/805A-BE88</Details>"
    "</AdminResponse>"
)
ADMIN_OK_NO_DETAILS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema"><Code>0</Code><Type>success</Type>'
    "</AdminResponse>"
)
ADMIN_BAD_USER = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>14</Code><Type>bad user</Type><Details>10.5238/zz-probe-nobody</Details>"
    "</AdminResponse>"
)
PARTY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/805A-BE88</ID>"
    "<PartyName><md:DisplayName>ZZ Probe Party</md:DisplayName></PartyName>"
    "<Active>true</Active></Party>"
)


class TestParseAdminResponse:
    def test_success_is_an_envelope_with_details(self) -> None:
        parsed = parse_response(ADMIN_CREATED, operation="create_party")
        assert parsed.kind == "envelope"
        assert parsed.status_code == 0
        assert parsed.status_type == "success"
        assert extract_status_details(parsed) == "10.5237/805A-BE88"

    def test_success_without_details(self) -> None:
        parsed = parse_response(ADMIN_OK_NO_DETAILS, operation="modify_party")
        assert parsed.status_code == 0
        assert extract_status_details(parsed) is None

    def test_error_still_raises(self) -> None:
        with pytest.raises(EIDRRegistryError) as ei:
            parse_response(ADMIN_BAD_USER, operation="resolve_user")
        assert "bad user" in str(ei.value)
        assert getattr(ei.value, "code", None) == 14


class TestCreatePartyAgainstTheCapturedShape:
    def test_create_party_returns_the_resolved_record(self) -> None:
        calls: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            if request.url.path.endswith("/party/create/"):
                return httpx.Response(200, text=ADMIN_CREATED)
            if "/party/resolve/" in request.url.path:
                return httpx.Response(200, text=PARTY)
            raise AssertionError(request.url)

        record = PartyRecord.from_xml(PARTY.replace("<ID>10.5237/805A-BE88</ID>", "").encode())
        client = Client(
            REGISTRY,
            SUPER,
            transport_config=TransportConfig(
                max_retries=0, httpx_transport=httpx.MockTransport(handler)
            ),
        )
        with client:
            created = client.create_party(record, password="initial-password")
        assert isinstance(created, PartyRecord)
        assert str(created.id) == "10.5237/805A-BE88"
        assert calls[0].endswith("/party/create/")
        assert calls[1].endswith("/party/resolve/10.5237/805A-BE88")

    def test_modify_party_bare_success(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=ADMIN_OK_NO_DETAILS)

        client = Client(
            REGISTRY,
            SUPER,
            transport_config=TransportConfig(
                max_retries=0, httpx_transport=httpx.MockTransport(handler)
            ),
        )
        with client:
            result = client.modify_party(PartyRecord.from_xml(PARTY.encode()))
        assert result is None
