"""The raw-XML read variants: ``query_xml`` / ``graph_traversal_xml`` /
``modification_base_xml``.

Three tools in the EIDR command-line suite reproduce the registry's
own XML: a query's ``-raw`` output, a traversal's ``-f xml``, and a
modification base written to a file for a human to edit. Before these
methods the last of those reached into ``Client._transport`` directly,
which meant it also had to re-implement the SDK's error mapping —
because the registry answers HTTP 200 with a failure status, and a
caller who skips the envelope check hands the user an error document
that looks like data.

So the property that matters most here is not "returns bytes". It is
**the bytes are verbatim AND a failure still raises**, and both are
asserted for each method.
"""

from __future__ import annotations

import pathlib
from collections.abc import Callable

import httpx
import pytest

from eidr.client import Client, GraphTraversalType
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRNotFoundError, EIDRValidationError
from eidr.models.enums import CreationType
from eidr.registries import Registry

REGISTRY = Registry(
    name="TEST",
    url="https://test.example/EIDR",
    writable=True,
    description="Test registry",
)
CREDS = Credentials(
    user_id="10.5238/testuser",
    party_id="10.5237/FFDA-9947",
    password="testpw",
)
NS = 'xmlns="http://www.eidr.org/schema"'
FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> Client:
    return Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0,
            retry_backoff_base=0.001,
            retry_backoff_max=0.01,
            httpx_transport=httpx.MockTransport(handler),
        ),
    )


def _responder(text: str, captured: dict[str, object] | None = None) -> Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200, text=text)

    return make_client(handler)


#: A query response, shaped as the registry sends it.
QUERY_BODY = (
    f"<Response {NS}>"
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<Query><Expression>x</Expression>"
    "<PageNumber>1</PageNumber><PageSize>25</PageSize></Query>"
    "<QueryResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<ID>10.5240/8003-C30A-E81F-5461-AE68-G</ID>"
    "</QueryResults></Response>"
)

#: A modification base, envelope-wrapped, as the M10 live test found it.
MODBASE_BODY = (
    f"<Response {NS}>"
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<BaseObjectData><StructuralType>Abstraction</StructuralType>"
    "<ReferentType>Movie</ReferentType>"
    '<ResourceName lang="en">A Film</ResourceName>'
    "</BaseObjectData></Response>"
)


def _error_body(code: int, type_: str) -> str:
    return f"<Response {NS}><Status><Code>{code}</Code><Type>{type_}</Type></Status></Response>"


class TestQueryXml:
    def test_returns_the_bytes_verbatim(self) -> None:
        with _responder(QUERY_BODY) as client:
            body = client.query_xml("expr")
        assert body == QUERY_BODY.encode("utf-8")

    def test_sends_the_same_request_as_query(self) -> None:
        raw_captured: dict[str, object] = {}
        typed_captured: dict[str, object] = {}
        with _responder(QUERY_BODY, raw_captured) as client:
            client.query_xml("expr", root_id="10.5240/X", page_size=5, extended_family=True)
        with _responder(QUERY_BODY, typed_captured) as client:
            client.query("expr", root_id="10.5240/X", page_size=5, extended_family=True)
        assert raw_captured == typed_captured

    def test_id_only_switches_the_endpoint(self) -> None:
        captured: dict[str, object] = {}
        with _responder(QUERY_BODY, captured) as client:
            client.query_xml("expr", id_only=True)
        assert captured["url"] == "https://test.example/EIDR/query/?type=ID"

    def test_a_rejected_query_still_raises(self) -> None:
        # The point of the method over reaching for the transport.
        with (
            _responder(_error_body(9, "syntax error")) as client,
            pytest.raises(EIDRValidationError),
        ):
            client.query_xml("not a valid expression")


class TestGraphTraversalXml:
    def test_returns_the_bytes_verbatim(self) -> None:
        fixture = _fixture("graph_find_descendants.xml")
        with _responder(fixture) as client:
            body = client.graph_traversal_xml(GraphTraversalType.FIND_DESCENDANTS, "10.5240/X")
        assert body == fixture.encode("utf-8")

    def test_the_generation_distances_survive_in_the_bytes(self) -> None:
        # The reason a tool wants the raw body at all.
        with _responder(_fixture("graph_find_descendants.xml")) as client:
            body = client.graph_traversal_xml(GraphTraversalType.FIND_DESCENDANTS, "10.5240/X")
        assert body.count(b"<GenerationsBelow>") == 3

    def test_sends_the_same_request_as_graph_traversal(self) -> None:
        fixture = _fixture("graph_find_descendants.xml")
        raw_captured: dict[str, object] = {}
        typed_captured: dict[str, object] = {}
        with _responder(fixture, raw_captured) as client:
            client.graph_traversal_xml(
                GraphTraversalType.FIND_DESCENDANTS,
                "10.5240/X",
                referent_type_filter="Season",
                extended_family=True,
            )
        with _responder(fixture, typed_captured) as client:
            client.graph_traversal(
                GraphTraversalType.FIND_DESCENDANTS,
                "10.5240/X",
                referent_type_filter="Season",
                extended_family=True,
            )
        assert raw_captured == typed_captured

    def test_id_only_switches_the_endpoint(self) -> None:
        captured: dict[str, object] = {}
        with _responder(_fixture("graph_find_descendants_ids.xml"), captured) as client:
            client.graph_traversal_xml(
                GraphTraversalType.FIND_DESCENDANTS, "10.5240/X", id_only=True
            )
        assert captured["url"] == "https://test.example/EIDR/object/graph/?type=ID"

    def test_extended_family_is_gated_the_same_way(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, text=_fixture("graph_find_ancestors.xml"))

        with make_client(handler) as client, pytest.raises(ValueError, match="FindAncestors"):
            client.graph_traversal_xml(
                GraphTraversalType.FIND_ANCESTORS, "10.5240/X", extended_family=True
            )
        assert calls == 0

    def test_a_no_children_traversal_still_raises(self) -> None:
        # Code 19, which the live registry answers for GetChildren on
        # a leaf. Raw bytes must not smuggle an error document past
        # the caller as if it were data.
        from eidr.errors import EIDRRegistryError

        with _responder(_error_body(19, "no children")) as client, pytest.raises(EIDRRegistryError):
            client.graph_traversal_xml(GraphTraversalType.GET_CHILDREN, "10.5240/X")


class TestModificationBaseXml:
    def test_returns_the_bytes_verbatim(self) -> None:
        with _responder(MODBASE_BODY) as client:
            body = client.modification_base_xml(
                "10.5240/0000-02ED-1DCE-6AAF-99F7-M", creation_type=CreationType.Basic
            )
        assert body == MODBASE_BODY.encode("utf-8")

    def test_sends_the_same_request_as_modification_base(self) -> None:
        raw_captured: dict[str, object] = {}
        typed_captured: dict[str, object] = {}
        asset = "10.5240/0000-02ED-1DCE-6AAF-99F7-M"
        with _responder(MODBASE_BODY, raw_captured) as client:
            client.modification_base_xml(asset, creation_type=CreationType.Episode)
        with _responder(MODBASE_BODY, typed_captured) as client:
            client.modification_base(asset, creation_type=CreationType.Episode)
        assert raw_captured["url"] == typed_captured["url"]
        assert "type=CreateEpisode" in str(raw_captured["url"])

    def test_the_typed_method_injects_an_id_and_the_raw_one_does_not(self) -> None:
        """The difference a caller has to know about.

        ``modification_base`` stamps the ``<ID>`` the registry omits so
        its result round-trips through ``modify``. The raw bytes carry
        no ``<ID>``, and a caller editing them must add one.
        """
        asset = "10.5240/0000-02ED-1DCE-6AAF-99F7-M"
        with _responder(MODBASE_BODY) as client:
            raw = client.modification_base_xml(asset, creation_type=CreationType.Basic)
            typed = client.modification_base(asset, creation_type=CreationType.Basic)
        assert asset.encode() not in raw
        assert str(typed.id) == asset

    def test_a_missing_asset_still_raises(self) -> None:
        # Code 8, "bad id error" (REST API Reference Table 5).
        with _responder(_error_body(8, "bad id error")) as client, pytest.raises(EIDRNotFoundError):
            client.modification_base_xml("10.5240/nope", creation_type=CreationType.Basic)

    def test_a_wrong_creation_type_still_raises(self) -> None:
        with (
            _responder(_error_body(9, "syntax error")) as client,
            pytest.raises(EIDRValidationError),
        ):
            client.modification_base_xml("10.5240/X", creation_type=CreationType.Episode)


class TestAsyncMirrors:
    """The async client must offer the same three, identically."""

    def test_all_three_exist_with_matching_signatures(self) -> None:
        import inspect

        from eidr.client import AsyncClient

        for name in ("query_xml", "graph_traversal_xml", "modification_base_xml"):
            sync = inspect.signature(getattr(Client, name))
            asyn = inspect.signature(getattr(AsyncClient, name))
            assert sync.parameters == asyn.parameters, name
            assert inspect.iscoroutinefunction(getattr(AsyncClient, name)), name
