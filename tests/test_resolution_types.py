"""The eight content resolution views and their wire values (1.2.0).

Verified against ``resolve.eidr.org`` on 2026-09-09 (ID
``10.5240/FB0D-0A93-CAD6-8E8D-80C2-4``): the registry rejects
``type=Self`` and ``type=SimpleMetadata`` with code 3 ``invalid
request`` and accepts ``SelfDefined`` / ``Simple``; a ``DOIKernel``
resolution comes back as ``<kernelMetadata>`` in the DOI namespace;
``AlternateIDs`` and ``LinkedAlternateIDs`` are different views with
different roots. Response bodies below are the captured ones (sandbox2
probe run 2026-09-07 for ``AlternateIDs`` / ``LinkedAlternateIDs`` /
``kernelMetadata`` / alias continuations).
"""

from __future__ import annotations

import httpx
import pytest

from eidr.client import Client, ResolutionType
from eidr.client._http import TransportConfig
from eidr.client._response import _RESOLVE_ROOTS
from eidr.credentials import Credentials
from eidr.models import AliasContinuation, PartyRecord
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/FFDA-9947", password="p")

CONTENT_ID = "10.5240/C093-2E28-D96C-96D6-2D3D-2"

#: The DOI kernel view is withdrawn while the registry replaces its DOI
#: resolution format (operator, 2026-11-24; ``tests/test_doi_kernel_withdrawn.py``).
#: These tests are what the view must do once it returns. Strict, so the day
#: the guard call is deleted they XPASS and fail, and the mark comes off with it.
DOI_KERNEL_WITHDRAWN = pytest.mark.xfail(
    reason="DOI kernel view withdrawn 2026-11-24; restore with the view",
    strict=True,
)

_KERNEL = (
    '<?xml version="1.0" ?>'
    '<kernelMetadata xmlns="http://www.doi.org/2010/DOISchema">'
    "<referentDoiName>10.5237/superparty</referentDoiName>"
    "<primaryReferentType>Party</primaryReferentType>"
    "<registrationAgencyDoiName>10.1000/ra-5</registrationAgencyDoiName>"
    "<issueDate>0001-01-01</issueDate><issueNumber>0</issueNumber>"
    "</kernelMetadata>"
)

_ALT_IDS = (
    '<?xml version="1.0" ?>'
    '<AlternateIDs xmlns="http://www.eidr.org/schema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    f"<ID>{CONTENT_ID}</ID>"
    '<AlternateID domain="citwf.com" relation="Deprecated" xsi:type="Proprietary">503660'
    "</AlternateID>"
    '<AlternateID relation="IsSameAs" xsi:type="ShortDOI">10/gtth8t</AlternateID>'
    "</AlternateIDs>"
)

_LINKED_ALT_IDS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<LinkedAlternateIDs xmlns="http://www.eidr.org/schema" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    f"<ID>{CONTENT_ID}</ID>"
    "<LinkedAlternateID>"
    '<AlternateID domain="citwf.com" relation="Deprecated" xsi:type="Proprietary">503660'
    "</AlternateID>"
    '<URL type="text/html">https://www.citwf.com/film503660.htm</URL>'
    "</LinkedAlternateID>"
    "</LinkedAlternateIDs>"
)

_PARTY_ALIAS_CONTINUATION = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<PartyAliasContinuation xmlns="http://www.eidr.org/schema">'
    "<LastAliased>10.5237/8340-5F9F</LastAliased>"
    "<TargetOfLastAliased>10.5237/805A-BE88</TargetOfLastAliased>"
    "</PartyAliasContinuation>"
)

_PARTY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/superparty</ID>"
    "<PartyName><md:DisplayName>EIDR Operations</md:DisplayName></PartyName>"
    "<Active>true</Active>"
    "</Party>"
)


def _client(handler) -> Client:  # type: ignore[no-untyped-def]
    return Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _capture_url(body: str) -> tuple[Client, dict[str, str]]:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        return httpx.Response(200, text=body)

    return _client(handler), captured


class TestWireValues:
    def test_self_sends_selfdefined(self) -> None:  # R1
        client, captured = _capture_url(_ALT_IDS)
        with client:
            client.resolve_xml(CONTENT_ID, resolution_type=ResolutionType.SELF)
        assert "type=SelfDefined" in captured["url"]

    def test_simple_sends_simple(self) -> None:  # R2
        client, captured = _capture_url(_ALT_IDS)
        with client:
            client.resolve_xml(CONTENT_ID, resolution_type=ResolutionType.SIMPLE)
        assert "type=Simple" in captured["url"]
        assert "SimpleMetadata" not in captured["url"]

    def test_altids_is_the_plain_view(self) -> None:  # R3
        assert ResolutionType.parse("altids").value == "AlternateIDs"
        assert ResolutionType.parse("altids") is ResolutionType.ALTERNATE_IDS

    def test_linked_is_the_linked_view(self) -> None:  # R4
        assert ResolutionType.parse("linked").value == "LinkedAlternateIDs"

    @pytest.mark.parametrize("member", list(ResolutionType))
    def test_every_member_round_trips_through_parse(self, member: ResolutionType) -> None:  # R7
        assert ResolutionType.parse(member.value) is member

    def test_every_member_has_a_known_root(self) -> None:
        for member in ResolutionType:
            assert member.response_root in _RESOLVE_ROOTS, member

    def test_pre_120_spellings_still_parse(self) -> None:
        # Callers that passed the old strings must not start failing; they
        # get the member whose value the registry accepts.
        assert ResolutionType.parse("Self") is ResolutionType.SELF
        assert ResolutionType.parse("SimpleMetadata") is ResolutionType.SIMPLE


class TestRawViewsReturnBytes:
    @DOI_KERNEL_WITHDRAWN
    def test_kernel_metadata_root_is_accepted(self) -> None:  # R5
        client, _ = _capture_url(_KERNEL)
        with client:
            body = client.resolve_xml(CONTENT_ID, resolution_type="doi")
        assert b"<kernelMetadata" in body

    def test_alternate_ids_root_is_accepted(self) -> None:  # R6
        client, captured = _capture_url(_ALT_IDS)
        with client:
            body = client.resolve_xml(CONTENT_ID, resolution_type="altids")
        assert "type=AlternateIDs" in captured["url"]
        assert b"<AlternateIDs" in body

    def test_linked_alternate_ids_root_is_accepted(self) -> None:
        client, captured = _capture_url(_LINKED_ALT_IDS)
        with client:
            body = client.resolve_xml(CONTENT_ID, resolution_type="linked")
        assert "type=LinkedAlternateIDs" in captured["url"]
        assert b"<LinkedAlternateIDs" in body

    @pytest.mark.parametrize(
        ("view", "body", "expected"),
        [
            pytest.param("doi", _KERNEL, "KernelMetadata", marks=DOI_KERNEL_WITHDRAWN),
            ("altids", _ALT_IDS, "AlternateIDList"),
            ("linked", _LINKED_ALT_IDS, "LinkedAlternateIDList"),
        ],
    )
    def test_typed_resolve_now_handles_these_three(
        self, view: str, body: str, expected: str
    ) -> None:
        """These three were raw-only until 1.3.0.

        ``resolve()`` used to refuse them with "no typed model for this
        view; use resolve_xml()". They now have models, so every
        ``ResolutionType`` member has one and ``has_typed_model`` is
        true for all eight. ``resolve_xml()`` still works for callers
        who want the bytes.
        """
        client, _ = _capture_url(body)
        with client:
            record = client.resolve(CONTENT_ID, resolution_type=view)
        assert type(record).__name__ == expected

    def test_every_view_has_a_typed_model(self) -> None:
        assert all(view.has_typed_model for view in ResolutionType)


class TestPartyAndServiceVocabulary:
    @DOI_KERNEL_WITHDRAWN
    def test_party_doi_kernel_sends_type_doi(self) -> None:
        client, captured = _capture_url(_KERNEL)
        with client:
            body = client.resolve_xml("10.5237/superparty", resolution_type="doi")
        assert captured["url"].endswith("/party/resolve/10.5237/superparty?type=doi")
        assert b"<kernelMetadata" in body

    def test_service_full_sends_no_type(self) -> None:
        client, captured = _capture_url(_PARTY.replace("Party", "Service"))
        with client:
            client.resolve_xml("10.5239/1575-4C9C", follow_alias=False)
        assert captured["url"].endswith("/service/resolve/10.5239/1575-4C9C?followAlias=false")

    @pytest.mark.parametrize("view", ["self", "simple", "altids", "provenance"])
    def test_content_only_views_are_refused_for_parties(self, view: str) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request expected")

        with _client(handler) as client, pytest.raises(ValueError, match="Full and DOIKernel"):
            client.resolve_xml("10.5237/superparty", resolution_type=view)

    def test_party_alias_continuation_is_typed(self) -> None:
        client, _ = _capture_url(_PARTY_ALIAS_CONTINUATION)
        with client:
            rec = client.resolve("10.5237/8340-5F9F", follow_alias=False)
        assert isinstance(rec, AliasContinuation)
        assert rec.target_of_last_aliased == "10.5237/805A-BE88"

    def test_party_record_is_typed(self) -> None:
        client, _ = _capture_url(_PARTY)
        with client:
            rec = client.resolve("10.5237/superparty")
        assert isinstance(rec, PartyRecord)
