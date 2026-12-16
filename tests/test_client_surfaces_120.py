"""Client surfaces added in 1.2.0 for the command-line tools.

- ``Client(registry=None, credentials=...)`` honours ``Credentials.base_url``
- ``resolve_party`` / ``resolve_service`` typed wrappers
- ``find_parties`` / ``find_services`` expression queries; empty service
  names are allowed for the by-name / catalog helpers
- ``cancel_tokens``
- ``request_token`` / ``operation_token`` on every single-operation write
- sync / async surface parity

Response bodies are the ones captured on sandbox2 (probe run
2026-09-07 12:20). Nothing here touches the network.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from eidr.client import AsyncClient, Client
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRClientError, EIDRReadOnlyRegistryError
from eidr.models import AliasContinuation, PartyRecord, ServiceRecord
from eidr.models.content import ContentRecord
from eidr.registries import RESOLVE, SANDBOX2, Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
READONLY = Registry(name="RO", url="https://ro.example/EIDR", writable=False, description="ro")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/FFDA-9947", password="p")
NS = 'xmlns="http://www.eidr.org/schema" xmlns:md="http://www.movielabs.com/schema/md/v2.8/md"'

Handler = Callable[[httpx.Request], httpx.Response]


def make_client(handler: Handler, *, registry: Registry = REGISTRY) -> Client:
    return Client(
        registry,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def make_async_client(handler: Handler, *, registry: Registry = REGISTRY) -> AsyncClient:
    return AsyncClient(
        registry,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _capture(body: str) -> tuple[Handler, dict[str, Any]]:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["method"] = request.method
        captured["body"] = request.content.decode("utf-8")
        captured["immediate"] = request.headers.get("Immediate-Response")
        return httpx.Response(200, text=body)

    return handler, captured


def _content_record() -> ContentRecord:
    return ContentRecord.from_xml(
        (
            f"<FullMetadata {NS}><BaseObjectData>"
            "<StructuralType>Abstraction</StructuralType><Mode>AudioVisual</Mode>"
            "<ReferentType>Movie</ReferentType><ResourceName>Test Movie</ResourceName>"
            "<OriginalLanguage>en</OriginalLanguage><Status>valid</Status>"
            "<Administrators><Registrant>10.5237/FFDA-9947</Registrant></Administrators>"
            "</BaseObjectData></FullMetadata>"
        ).encode()
    )


# ── captured bodies ─────────────────────────────────────────────────────────

_PARTY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/superparty</ID>"
    "<PartyName><md:DisplayName>EIDR Operations</md:DisplayName></PartyName>"
    "<Active>true</Active><AllowedRoles>Registrant</AllowedRoles>"
    "</Party>"
)
_PARTY_TOMBSTONE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Party xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5237/0000-0000</ID>"
    "<PartyName><md:DisplayName>EIDR Party Tombstone Object</md:DisplayName></PartyName>"
    "<ContactInfo><md:Name></md:Name><md:PrimaryEmail></md:PrimaryEmail></ContactInfo>"
    "<Active>false</Active><AllowedRoles>Reader</AllowedRoles></Party>"
)
_SERVICE_ALIAS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<ServiceAliasContinuation xmlns="http://www.eidr.org/schema">'
    "<LastAliased>10.5239/B375-AF2D</LastAliased>"
    "<TargetOfLastAliased>10.5239/CB5F-4F4E</TargetOfLastAliased>"
    "</ServiceAliasContinuation>"
)
_SERVICE = (
    '<?xml version="1.0" ?>'
    '<Service xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<ID>10.5239/1575-4C9C</ID>"
    "<ServiceName><md:DisplayName>A &amp; E Network</md:DisplayName></ServiceName>"
    "<Active>true</Active><PrimaryAudioLanguage>en</PrimaryAudioLanguage>"
    "<DeliveryModel>Linear</DeliveryModel></Service>"
)
_PARTY_QUERY_IDS = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<PartyQueryResults xmlns="http://www.eidr.org/schema">'
    "<CurrentSize>2</CurrentSize><TotalMatches>2</TotalMatches>"
    "<PartyID>10.5237/9DD9-E249</PartyID><PartyID>10.5237/50D1-E164</PartyID>"
    "</PartyQueryResults>"
)
_SERVICE_QUERY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<ServiceQueryResults xmlns="http://www.eidr.org/schema" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
    "<CurrentSize>1</CurrentSize><TotalMatches>2746</TotalMatches>"
    "<Service><ID>10.5239/5794-B466</ID>"
    "<ServiceName><md:DisplayName>88 TV DirecTV</md:DisplayName></ServiceName>"
    "<Active>false</Active><PrimaryAudioLanguage>en</PrimaryAudioLanguage>"
    "<DeliveryModel>Linear</DeliveryModel></Service>"
    "</ServiceQueryResults>"
)
_CANCEL_ONE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Response version="2.7.1" xmlns="http://www.eidr.org/schema" '
    'xmlns:ns2="http://www.movielabs.com/schema/md/v2.8/md" '
    'xmlns:ns3="http://www.doi.org/2010/DOISchema">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<TokenCancellationResults><CancelledTokenCount>1</CancelledTokenCount>"
    "<CancelledToken>1788808825910002744</CancelledToken></TokenCancellationResults>"
    "</Response>"
)
_CANCEL_NONE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Response version="2.7.1" xmlns="http://www.eidr.org/schema">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<TokenCancellationResults><CancelledTokenCount>0</CancelledTokenCount>"
    "</TokenCancellationResults></Response>"
)
_ASYNC_WRITE_ACCEPTED = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Response xmlns="http://www.eidr.org/schema" version="2.7.1">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<RequestStatus><Token>1788808825910002744</Token></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<BatchStatus><Code>1</Code><Type>batch received</Type></BatchStatus>"
    "</RequestStatusResults></Response>"
)


# ── A1: Credentials.base_url ────────────────────────────────────────────────


class TestRegistryFromCredentials:
    def test_base_url_matching_a_named_registry_selects_it(self) -> None:
        creds = Credentials("10.5238/u", "10.5237/FFDA-9947", "p", base_url=SANDBOX2.url)
        with Client(credentials=creds) as client:
            assert client.registry is SANDBOX2

    def test_base_url_of_a_read_only_registry_keeps_it_read_only(self) -> None:
        creds = Credentials("10.5238/u", "10.5237/FFDA-9947", "p", base_url=RESOLVE.url + "/")
        with Client(credentials=creds) as client:
            assert client.registry is RESOLVE
            assert client.registry.writable is False

    def test_unknown_base_url_becomes_custom_endpoint(self) -> None:
        creds = Credentials(
            "10.5238/u", "10.5237/FFDA-9947", "p", base_url="https://reg.example/EIDR"
        )
        with Client(credentials=creds) as client:
            assert client.registry.name == "CUSTOM"
            assert client.registry.url == "https://reg.example/EIDR"

    def test_explicit_registry_wins_over_base_url(self) -> None:
        creds = Credentials("10.5238/u", "10.5237/FFDA-9947", "p", base_url=SANDBOX2.url)
        with Client(RESOLVE, creds) as client:
            assert client.registry is RESOLVE

    def test_neither_raises_client_error(self) -> None:
        with pytest.raises(EIDRClientError, match="No registry given"):
            Client()
        with pytest.raises(EIDRClientError, match="base_url"):
            Client(credentials=CREDS)

    def test_async_client_mirrors(self) -> None:
        creds = Credentials("10.5238/u", "10.5237/FFDA-9947", "p", base_url=SANDBOX2.url)

        async def run() -> Registry:
            async with AsyncClient(credentials=creds) as client:
                return client.registry

        assert asyncio.run(run()) is SANDBOX2
        with pytest.raises(EIDRClientError):
            AsyncClient()


# ── A2: resolve_party / resolve_service ──────────────────────────────────────


class TestResolvePartyAndService:
    def test_resolve_party_returns_party_record(self) -> None:
        handler, captured = _capture(_PARTY)
        with make_client(handler) as client:
            rec = client.resolve_party("10.5237/superparty")
        assert isinstance(rec, PartyRecord)
        assert captured["url"] == "https://t.example/EIDR/party/resolve/10.5237/superparty"

    def test_deleted_party_resolves_to_tombstone_record(self) -> None:
        handler, _ = _capture(_PARTY_TOMBSTONE)
        with make_client(handler) as client:
            rec = client.resolve_party("10.5237/805A-BE88")
        assert isinstance(rec, PartyRecord)
        assert rec.id == "10.5237/0000-0000"

    def test_resolve_service_alias_continuation(self) -> None:
        handler, captured = _capture(_SERVICE_ALIAS)
        with make_client(handler) as client:
            rec = client.resolve_service("10.5239/B375-AF2D", follow_alias=False)
        assert isinstance(rec, AliasContinuation)
        assert rec.target_of_last_aliased == "10.5239/CB5F-4F4E"
        assert captured["url"].endswith("/service/resolve/10.5239/B375-AF2D?followAlias=false")

    def test_resolve_service_returns_service_record(self) -> None:
        handler, _ = _capture(_SERVICE)
        with make_client(handler) as client:
            rec = client.resolve_service("10.5239/1575-4C9C")
        assert isinstance(rec, ServiceRecord)

    def test_wrong_prefix_is_refused_locally(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request expected")

        with make_client(handler) as client:
            with pytest.raises(ValueError, match=r"10\.5237/"):
                client.resolve_party("10.5240/0000-02ED-1DCE-6AAF-99F7-M")
            with pytest.raises(ValueError, match=r"10\.5239/"):
                client.resolve_service("10.5237/superparty")

    def test_async_mirrors(self) -> None:
        handler, _ = _capture(_PARTY)

        async def run() -> object:
            async with make_async_client(handler) as client:
                return await client.resolve_party("10.5237/superparty")

        assert isinstance(asyncio.run(run()), PartyRecord)


# ── A5: service and party queries ────────────────────────────────────────────


class TestExpressionQueries:
    def test_find_parties_posts_findparties_body(self) -> None:
        handler, captured = _capture(_PARTY_QUERY_IDS)
        with make_client(handler) as client:
            results = client.find_parties("(/Party/PartyName/DisplayName MovieLabs)", page_size=5)
        assert captured["url"] == "https://t.example/EIDR/party/query/"
        body = captured["body"]
        assert "<FindParties " in body
        assert "<Expression>(/Party/PartyName/DisplayName MovieLabs)</Expression>" in body
        assert "<PageNumber>1</PageNumber><PageSize>5</PageSize>" in body
        assert results.party_ids == ["10.5237/9DD9-E249", "10.5237/50D1-E164"]

    def test_find_parties_full_requests_full_records(self) -> None:
        handler, captured = _capture(_PARTY_QUERY_IDS)
        with make_client(handler) as client:
            client.find_parties("(/Party/PartyName/DisplayName x)", full=True)
        assert "type=full" in captured["url"]

    def test_find_services_posts_findservices_body(self) -> None:
        handler, captured = _capture(_SERVICE_QUERY)
        with make_client(handler) as client:
            results = client.find_services("(/Service/ServiceName/DisplayName tv)")
        assert captured["url"] == "https://t.example/EIDR/service/query/"
        assert "<FindServices " in captured["body"]
        assert "<Expression>(/Service/ServiceName/DisplayName tv)</Expression>" in captured["body"]
        assert results.total_matches == 2746
        assert results.service_records[0].id == "10.5239/5794-B466"

    def test_expression_is_xml_escaped(self) -> None:
        handler, captured = _capture(_SERVICE_QUERY)
        with make_client(handler) as client:
            client.find_services("(/Service/ServiceName/DisplayName A&E <tv>)")
        assert "A&amp;E &lt;tv&gt;" in captured["body"]

    def test_empty_expression_refused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request expected")

        with make_client(handler) as client, pytest.raises(ValueError, match="expression"):
            client.find_parties("  ")


class TestServiceByNameHelpers:
    def test_empty_service_name_is_sent_as_whole_catalog(self) -> None:
        # The legacy ServiceTool default: the registry accepts an empty name.
        handler, captured = _capture(_SERVICE_QUERY)
        with make_client(handler) as client:
            client.find_services_from_catalog("")
            body_catalog = captured["body"]
            client.find_services_by_name("", active_filter="all")
            body_name = captured["body"]
        assert "<ServiceName></ServiceName>" in body_catalog
        assert "<ServiceName></ServiceName>" in body_name

    def test_by_name_envelope_matches_the_registry_schema(self) -> None:
        # Verified on sandbox2: includeAlternateNames is rejected on
        # FindServicesByName and ActiveFilter values are lower-case.
        handler, captured = _capture(_SERVICE_QUERY)
        with make_client(handler) as client:
            client.find_services_by_name("tv", active_filter="inactive")
        body = captured["body"]
        assert "includeAlternateNames" not in body
        assert "<ActiveFilter>inactive</ActiveFilter>" in body


# ── A6: cancel_tokens ────────────────────────────────────────────────────────


class TestCancelTokens:
    def test_envelope_and_result(self) -> None:
        handler, captured = _capture(_CANCEL_ONE)
        with make_client(handler) as client:
            result = client.cancel_tokens(["1788808825910002744", "zz-user-token"])
        assert captured["url"] == "https://t.example/EIDR/status/"
        assert captured["method"] == "POST"
        assert captured["immediate"] == "true"
        body = captured["body"]
        assert "name=statusrequest" in body
        assert (
            '<Request xmlns="http://www.eidr.org/schema" '
            'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            "<Operation><TokenCancellationRequest>"
            "<Token>1788808825910002744</Token><Token>zz-user-token</Token>"
            "</TokenCancellationRequest></Operation></Request>"
        ) in body
        assert result.requested == ["1788808825910002744", "zz-user-token"]
        assert result.cancelled == ["1788808825910002744"]
        assert result.not_cancelled == ["zz-user-token"]

    def test_nothing_cancelled_is_not_an_error(self) -> None:
        handler, _ = _capture(_CANCEL_NONE)
        with make_client(handler) as client:
            result = client.cancel_tokens(["bogus"])
        assert result.cancelled == []
        assert result.not_cancelled == ["bogus"]

    def test_empty_input_refused(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request expected")

        with make_client(handler) as client:
            with pytest.raises(ValueError, match="non-empty sequence"):
                client.cancel_tokens([])
            with pytest.raises(ValueError, match="non-empty sequence"):
                client.cancel_tokens(["ok", " "])

    def test_read_only_registry_refuses(self) -> None:
        handler, _ = _capture(_CANCEL_NONE)
        with (
            make_client(handler, registry=READONLY) as client,
            pytest.raises(EIDRReadOnlyRegistryError),
        ):
            client.cancel_tokens(["1788808825910002744"])

    def test_async_mirrors(self) -> None:
        handler, _ = _capture(_CANCEL_ONE)

        async def run() -> list[str]:
            async with make_async_client(handler) as client:
                return (await client.cancel_tokens(["1788808825910002744"])).cancelled

        assert asyncio.run(run()) == ["1788808825910002744"]


# ── B5: user tokens on single writes ─────────────────────────────────────────


class TestUserTokensOnSingleWrites:
    def test_register_puts_tokens_on_request_and_operation(self) -> None:
        handler, captured = _capture(_ASYNC_WRITE_ACCEPTED)
        with make_client(handler) as client:
            token = client.register(_content_record(), request_token="RT0", operation_token="OT0")
        body = captured["body"]
        assert 'userToken="RT0">' in body  # on <Request ...>
        assert '<Operation userToken="OT0">' in body
        assert token.value == "1788808825910002744"  # type: ignore[union-attr]

    def test_tokens_are_sent_in_immediate_mode_too(self) -> None:
        handler, captured = _capture(
            f"<Response {NS}><Status><Code>0</Code><Type>success</Type></Status></Response>"
        )
        with make_client(handler) as client:
            client.delete(
                "10.5240/0000-02ED-1DCE-6AAF-99F7-M", immediate=True, operation_token="del-1"
            )
        assert captured["immediate"] == "true"
        assert '<Operation userToken="del-1"><Delete>' in captured["body"]

    def test_no_tokens_means_no_attributes(self) -> None:
        handler, captured = _capture(_ASYNC_WRITE_ACCEPTED)
        with make_client(handler) as client:
            client.promote("10.5240/0000-02ED-1DCE-6AAF-99F7-M")
        assert "userToken" not in captured["body"]

    @pytest.mark.parametrize(
        "bad",
        ["", "has space", "1788808825910002744", "tab\there"],
        ids=["empty", "whitespace", "19-chars", "control"],
    )
    def test_invalid_tokens_are_refused_before_any_request(self, bad: str) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("no request expected")

        with make_client(handler) as client:
            with pytest.raises(ValueError, match="operation_token"):
                client.alias("10.5240/a", "10.5240/b", operation_token=bad)
            with pytest.raises(ValueError, match="request_token"):
                client.alias("10.5240/a", "10.5240/b", request_token=bad)

    def test_every_write_method_accepts_both_tokens(self) -> None:
        for name in (
            "register",
            "match",
            "modify",
            "delete",
            "promote",
            "alias",
            "add_relationship",
            "remove_relationship",
            "replace_relationship",
        ):
            for cls in (Client, AsyncClient):
                params = inspect.signature(getattr(cls, name)).parameters
                assert "request_token" in params, (cls, name)
                assert "operation_token" in params, (cls, name)

    def test_async_mirrors(self) -> None:
        handler, captured = _capture(_ASYNC_WRITE_ACCEPTED)

        async def run() -> None:
            async with make_async_client(handler) as client:
                await client.delete("10.5240/0000-02ED-1DCE-6AAF-99F7-M", request_token="RT9")

        asyncio.run(run())
        assert 'userToken="RT9">' in captured["body"]


# ── T13-style parity ─────────────────────────────────────────────────────────


def _public_methods(cls: type) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for name, member in inspect.getmembers(cls):
        if name.startswith("_") or not callable(member):
            continue
        out[name] = [p for p in inspect.signature(member).parameters if p != "self"]
    return out


class TestSyncAsyncParity:
    def test_every_public_method_exists_on_both_with_the_same_parameters(self) -> None:
        sync = _public_methods(Client)
        async_ = _public_methods(AsyncClient)
        # Lifecycle differs by design: close() vs aclose().
        sync.pop("close", None)
        async_.pop("aclose", None)
        assert set(sync) == set(async_), {
            "sync_only": sorted(set(sync) - set(async_)),
            "async_only": sorted(set(async_) - set(sync)),
        }
        for name, params in sync.items():
            assert params == async_[name], name
