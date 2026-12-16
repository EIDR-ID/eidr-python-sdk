"""Tests for query-side operations: ``query``, ``graph_traversal``,
``party_query``, ``service_query``, plus the inner-XML builders and
the :class:`QueryResults` parser.
"""

from __future__ import annotations

import pathlib
from collections.abc import Callable
from typing import cast

import httpx
import pytest

from eidr.client import Client, GraphResults, GraphTraversalType, QueryResults
from eidr.client._http import TransportConfig
from eidr.client._operations import (
    EXTENDED_FAMILY_OPERATIONS,
    build_graph_traversal,
    build_query,
)
from eidr.client._query_results import parse_graph_results, parse_query_results
from eidr.client._response import parse_response
from eidr.credentials import Credentials
from eidr.errors import EIDRProtocolError
from eidr.models.content import ContentRecord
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

NS = 'xmlns="http://www.eidr.org/schema" xmlns:md="http://www.movielabs.com/schema/md/v2.8/md"'

#: Graph-traversal response bodies captured from sandbox2 on
#: 2026-09-12. These are the registry's own bytes, trimmed to the
#: first few results; the shape — no <QueryResults> wrapper, the
#: generation count a SIBLING of the record — is verbatim. The
#: fabricated fixtures they replaced had invented a wrapper, which is
#: why the traversal parser passed its tests for a year while failing
#: against every real response.
FIXTURES = pathlib.Path(__file__).parent / "fixtures"


def _fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Client:
    config = TransportConfig(
        max_retries=0,
        retry_backoff_base=0.001,
        retry_backoff_max=0.01,
        httpx_transport=httpx.MockTransport(handler),
    )
    return Client(REGISTRY, CREDS, transport_config=config)


# ─────────────────────────────────────────────────────────────────────────────
# build_query
# ─────────────────────────────────────────────────────────────────────────────


class TestBuildQuery:
    def test_basic_shape(self) -> None:
        xml = build_query(
            "/FullMetadata/BaseObjectData/Status valid",
            page_number=1,
            page_size=25,
        )
        assert xml.startswith("<Query>")
        assert xml.endswith("</Query>")
        assert "<Expression>/FullMetadata/BaseObjectData/Status valid</Expression>" in xml
        assert "<PageNumber>1</PageNumber>" in xml
        assert "<PageSize>25</PageSize>" in xml

    def test_expression_escaped(self) -> None:
        # Ampersands inside expressions survive XML-escaping
        xml = build_query("a & b", page_number=1, page_size=10)
        assert "<Expression>a &amp; b</Expression>" in xml

    def test_defaults(self) -> None:
        xml = build_query("foo")
        assert "<PageNumber>1</PageNumber>" in xml
        assert "<PageSize>25</PageSize>" in xml

    def test_rejects_non_positive_page_number(self) -> None:
        with pytest.raises(ValueError, match="page_number"):
            build_query("x", page_number=0)

    def test_rejects_non_positive_page_size(self) -> None:
        with pytest.raises(ValueError, match="page_size"):
            build_query("x", page_size=0)

    def test_root_id_precedes_expression(self) -> None:
        # queryType is a sequence: <ID> then <Expression>. The registry
        # rejects the other order outright.
        xml = build_query("foo", root_id="10.5240/F6C3-8904-A094-7EBC-9B5B-N")
        assert xml.index("<ID>") < xml.index("<Expression>")
        assert "<ID>10.5240/F6C3-8904-A094-7EBC-9B5B-N</ID>" in xml

    def test_no_root_id_emits_no_id_element(self) -> None:
        assert "<ID>" not in build_query("foo")

    def test_root_id_escaped(self) -> None:
        assert "<ID>10.5240/A&amp;B</ID>" in build_query("foo", root_id="10.5240/A&B")

    def test_extended_family_is_an_attribute_not_an_element(self) -> None:
        xml = build_query("foo", extended_family=True)
        assert xml.startswith('<Query extendedFamily="true">')
        assert "<ExtendedFamily>" not in xml

    def test_extended_family_absent_by_default(self) -> None:
        assert build_query("foo").startswith("<Query>")

    def test_root_id_and_extended_family_together(self) -> None:
        xml = build_query("foo", root_id="10.5240/X", extended_family=True)
        assert xml.startswith('<Query extendedFamily="true"><ID>10.5240/X</ID><Expression>')


# ─────────────────────────────────────────────────────────────────────────────
# build_graph_traversal
# ─────────────────────────────────────────────────────────────────────────────


class TestBuildGraphTraversal:
    def test_get_parent_minimal(self) -> None:
        xml = build_graph_traversal(GraphTraversalType.GET_PARENT, "10.5240/X")
        assert xml == "<GetParent><ID>10.5240/X</ID></GetParent>"

    def test_find_ancestors_minimal(self) -> None:
        xml = build_graph_traversal(GraphTraversalType.FIND_ANCESTORS, "10.5240/X")
        assert xml == "<FindAncestors><ID>10.5240/X</ID></FindAncestors>"

    def test_find_descendants_with_all_filters(self) -> None:
        xml = build_graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS,
            "10.5240/X",
            referent_type_filter="Movie",
            structural_type_filter="Performance",
            relationship_type_filter="isPackagingOf",
        )
        assert "<FindDescendants>" in xml
        assert "<ID>10.5240/X</ID>" in xml
        assert "<ReferentType>Movie</ReferentType>" in xml
        assert "<StructuralType>Performance</StructuralType>" in xml
        assert "<RelationshipType>isPackagingOf</RelationshipType>" in xml

    def test_filters_carry_no_filter_suffix(self) -> None:
        # Through v1.2.0 these were <ReferentTypeFilter> and friends,
        # and sandbox2 answered every filtered traversal with
        # "Code 9, syntax error: Invalid content was found starting
        # with element 'ReferentTypeFilter'". The schema names them
        # without the suffix (api.xsd findDescendantsType).
        xml = build_graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS,
            "10.5240/X",
            referent_type_filter="Movie",
            structural_type_filter="Performance",
            relationship_type_filter="isPackagingOf",
        )
        assert "Filter>" not in xml

    def test_filter_order_matches_schema_sequence(self) -> None:
        xml = build_graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS,
            "10.5240/X",
            referent_type_filter="Movie",
            structural_type_filter="Performance",
            relationship_type_filter="isPackagingOf",
        )
        ref_pos = xml.find("<ReferentType>")
        struct_pos = xml.find("<StructuralType>")
        rel_pos = xml.find("<RelationshipType>")
        assert 0 < ref_pos < struct_pos < rel_pos

    def test_extended_family_is_an_attribute(self) -> None:
        xml = build_graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS, "10.5240/X", extended_family=True
        )
        assert xml.startswith('<FindDescendants extendedFamily="true"><ID>')

    def test_extended_family_allowed_on_exactly_the_schema_three(self) -> None:
        assert {
            GraphTraversalType.FIND_DESCENDANTS,
            GraphTraversalType.GET_LEAF_DESCENDANTS,
            GraphTraversalType.GET_CHILDREN,
        } == EXTENDED_FAMILY_OPERATIONS
        for op in GraphTraversalType:
            if op in EXTENDED_FAMILY_OPERATIONS:
                assert 'extendedFamily="true"' in build_graph_traversal(
                    op, "10.5240/X", extended_family=True
                )
            else:
                # sandbox2: "Attribute 'extendedFamily' is not allowed
                # to appear in element 'FindAncestors'" (Code 9).
                with pytest.raises(ValueError, match="extended_family is not available"):
                    build_graph_traversal(op, "10.5240/X", extended_family=True)

    def test_extended_family_false_emits_no_attribute(self) -> None:
        xml = build_graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS, "10.5240/X", extended_family=False
        )
        assert "extendedFamily" not in xml

    def test_id_escaped(self) -> None:
        xml = build_graph_traversal(GraphTraversalType.GET_PARENT, "10.5240/A&B")
        assert "10.5240/A&amp;B" in xml

    def test_all_nine_operations_produce_correct_tag(self) -> None:
        for op in GraphTraversalType:
            xml = build_graph_traversal(op, "10.5240/X")
            assert f"<{op.value}>" in xml
            assert f"</{op.value}>" in xml


# ─────────────────────────────────────────────────────────────────────────────
# parse_query_results
# ─────────────────────────────────────────────────────────────────────────────


def _query_envelope(
    *,
    current_size: int,
    total_matches: int,
    items_xml: str = "",
    continuation_token: str | None = None,
) -> str:
    cont = (
        f"<ContinuationToken>{continuation_token}</ContinuationToken>" if continuation_token else ""
    )
    return (
        f"<Response {NS}>"
        "<Status><Code>0</Code><Type>Success</Type></Status>"
        "<QueryResults>"
        f"<CurrentSize>{current_size}</CurrentSize>"
        f"<TotalMatches>{total_matches}</TotalMatches>"
        f"{cont}"
        f"{items_xml}"
        "</QueryResults>"
        "</Response>"
    )


def _simple_metadata_item(eidr_id: str, name: str) -> str:
    # SimpleMetadata is a registry-defined shape; for parsing, we just
    # need a full-metadata-parseable envelope. ContentRecord's from_xml
    # accepts FullMetadata or SimpleMetadata roots.
    return (
        "<SimpleMetadata>"
        f"<ID>{eidr_id}</ID>"
        "<StructuralType>Abstraction</StructuralType>"
        "<Mode>AudioVisual</Mode>"
        "<ReferentType>Movie</ReferentType>"
        f"<ResourceName>{name}</ResourceName>"
        "<OriginalLanguage>en</OriginalLanguage>"
        "<Status>valid</Status>"
        "<Administrators><Registrant>10.5237/FFDA-9947</Registrant></Administrators>"
        "</SimpleMetadata>"
    )


class TestParseQueryResults:
    def test_empty_results(self) -> None:
        body = _query_envelope(current_size=0, total_matches=0)
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed)
        assert qr.current_size == 0
        assert qr.total_matches == 0
        assert qr.records == []
        assert qr.ids == []
        assert qr.continuation_token is None

    def test_single_simple_metadata_result(self) -> None:
        item = _simple_metadata_item("10.5240/0000-02ED-1DCE-6AAF-99F7-M", "A Movie")
        body = _query_envelope(current_size=1, total_matches=1, items_xml=item)
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed)
        assert qr.current_size == 1
        assert qr.total_matches == 1
        assert len(qr.records) == 1
        assert isinstance(qr.records[0], ContentRecord)
        assert qr.records[0].resource_name == "A Movie"
        assert qr.ids == []

    def test_id_only_results(self) -> None:
        items = (
            "<ID>10.5240/0000-02ED-1DCE-6AAF-99F7-M</ID><ID>10.5240/0000-043A-FEBE-F925-2E1C-7</ID>"
        )
        body = _query_envelope(current_size=2, total_matches=2, items_xml=items)
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed)
        assert qr.current_size == 2
        assert qr.ids == [
            "10.5240/0000-02ED-1DCE-6AAF-99F7-M",
            "10.5240/0000-043A-FEBE-F925-2E1C-7",
        ]
        assert qr.records == []

    def test_continuation_token_captured(self) -> None:
        body = _query_envelope(
            current_size=25,
            total_matches=1000,
            continuation_token="cont-abc-123",
        )
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed)
        assert qr.continuation_token == "cont-abc-123"

    def test_has_more_pages_true(self) -> None:
        body = _query_envelope(current_size=25, total_matches=100)
        parsed = parse_response(body, operation="query")
        # page 1 of 25 with 100 total → 25 cumulative < 100 → more pages
        qr = parse_query_results(parsed, page_number=1, page_size=25)
        assert qr.has_more_pages is True

    def test_has_more_pages_false_when_exhausted(self) -> None:
        body = _query_envelope(current_size=25, total_matches=25)
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed, page_number=1, page_size=25)
        assert qr.has_more_pages is False

    def test_has_more_pages_false_on_last_partial_page(self) -> None:
        # page 4 of 25, current_size=10 (partial), total_matches=85.
        # The old current_size < total_matches heuristic would return True
        # (10 < 85) which is wrong — we're on the last page, having
        # cumulatively fetched 4 * 25 = 100 ≥ 85 items.
        body = _query_envelope(current_size=10, total_matches=85)
        parsed = parse_response(body, operation="query")
        qr = parse_query_results(parsed, page_number=4, page_size=25)
        assert qr.has_more_pages is False

    def test_has_more_pages_false_without_page_context(self) -> None:
        # Graph-traversal results don't carry page context.
        body = _query_envelope(current_size=5, total_matches=100)
        parsed = parse_response(body, operation="graph_traversal x")
        qr = parse_query_results(parsed)
        assert qr.has_more_pages is False
        assert qr.page_number is None
        assert qr.page_size is None

    def test_raw_response_is_carried(self) -> None:
        body = _query_envelope(current_size=0, total_matches=0)
        parsed = parse_response(body, operation="query")
        assert parse_query_results(parsed).raw_response is parsed

    def test_missing_query_results_raises(self) -> None:
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>Success</Type></Status>"
            # No QueryResults element
            "</Response>"
        )
        parsed = parse_response(body, operation="query")
        with pytest.raises(EIDRProtocolError, match="QueryResults"):
            parse_query_results(parsed)


# ─────────────────────────────────────────────────────────────────────────────
# Client.query()
# ─────────────────────────────────────────────────────────────────────────────


class TestClientQuery:
    def test_posts_to_query_endpoint(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=_query_envelope(current_size=0, total_matches=0),
            )

        with make_client(handler) as client:
            qr = client.query("/FullMetadata/BaseObjectData/Status valid")

        assert captured["url"] == "https://test.example/EIDR/query/"
        body = cast(str, captured["body"])
        assert "<Query>" in body
        assert "<Expression>/FullMetadata/BaseObjectData/Status valid</Expression>" in body
        assert "<PageNumber>1</PageNumber>" in body
        assert "<PageSize>25</PageSize>" in body
        assert isinstance(qr, QueryResults)

    def test_id_only_adds_type_param(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            return httpx.Response(
                200,
                text=_query_envelope(
                    current_size=1,
                    total_matches=1,
                    items_xml="<ID>10.5240/0000-02ED-1DCE-6AAF-99F7-M</ID>",
                ),
            )

        with make_client(handler) as client:
            qr = client.query("foo", id_only=True)

        assert "?type=ID" in cast(str, captured["url"])
        assert qr.ids == ["10.5240/0000-02ED-1DCE-6AAF-99F7-M"]

    def test_pagination_parameters_passed(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=_query_envelope(current_size=0, total_matches=0),
            )

        with make_client(handler) as client:
            client.query("foo", page_number=3, page_size=50)

        body = cast(str, captured["body"])
        assert "<PageNumber>3</PageNumber>" in body
        assert "<PageSize>50</PageSize>" in body

    def test_wrapped_in_request_operation_envelope(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=_query_envelope(current_size=0, total_matches=0),
            )

        with make_client(handler) as client:
            client.query("foo")

        body = cast(str, captured["body"])
        # <Request><Operation><Query>...</Query></Operation></Request>
        assert "<Request " in body
        assert "<Operation>" in body
        # <Query> must be inside <Operation>, not bare at request root
        req_start = body.find("<Request ")
        op_start = body.find("<Operation>")
        query_start = body.find("<Query>")
        assert req_start < op_start < query_start


# ─────────────────────────────────────────────────────────────────────────────
# Client.graph_traversal()
# ─────────────────────────────────────────────────────────────────────────────


def _graph_client(fixture: str, captured: dict[str, object] | None = None) -> Client:
    """A client answering any graph POST with one captured live body."""

    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode("utf-8")
        return httpx.Response(200, text=_fixture(fixture))

    return make_client(handler)


class TestParseGraphResults:
    """Parsed from the registry's own bytes, captured on sandbox2."""

    def test_descendants_carry_generations_below(self) -> None:
        parsed = parse_response(_fixture("graph_find_descendants.xml"), operation="graph_traversal")
        gr = parse_graph_results(parsed)
        assert isinstance(gr, GraphResults)
        assert len(gr) == 3
        assert len(gr.records) == 3
        assert [row.generations_below for row in gr] == [1, 1, 1]
        assert all(row.generations_above is None for row in gr)
        assert all(row.distance == 1 for row in gr)

    def test_generations_belong_to_the_record_they_follow(self) -> None:
        # The count is a SIBLING of the record, so mis-pairing is the
        # obvious failure mode: assert each row's id against its own
        # count rather than the multiset of counts.
        parsed = parse_response(_fixture("graph_find_ancestors.xml"), operation="graph_traversal")
        gr = parse_graph_results(parsed)
        # The three ancestors sit at distinct distances, so a shifted,
        # reversed or all-to-the-last pairing fails here.
        assert [row.generations_above for row in gr] == [3, 2, 1]
        assert all(row.record is not None for row in gr)
        assert all(row.generations_below is None for row in gr)

    def test_id_only_traversal_keeps_the_distances(self) -> None:
        parsed = parse_response(
            _fixture("graph_find_descendants_ids.xml"), operation="graph_traversal"
        )
        gr = parse_graph_results(parsed)
        assert len(gr) == 5
        assert gr.records == []
        assert len(gr.ids) == 5
        assert all(row.record is None for row in gr)
        assert all(row.eidr_id is not None for row in gr)
        # Three seasons then two episodes, as the registry sent them.
        assert [row.generations_below for row in gr] == [1, 1, 1, 2, 2]

    def test_rows_and_records_agree_on_order(self) -> None:
        parsed = parse_response(_fixture("graph_find_descendants.xml"), operation="graph_traversal")
        gr = parse_graph_results(parsed)
        assert [row.eidr_id for row in gr] == [str(r.id) for r in gr.records]

    def test_lightweight_relationships(self) -> None:
        parsed = parse_response(
            _fixture("graph_lightweight_relationships.xml"), operation="graph_traversal"
        )
        gr = parse_graph_results(parsed)
        assert len(gr) == 1
        assert gr.rows[0].eidr_id == "10.5240/CEFD-A579-C781-CC22-73F6-1"
        assert gr.rows[0].relationships == [("PromotionalRelationship", "Theatrical Trailer")]
        assert gr.rows[0].distance is None

    def test_series_ancestry(self) -> None:
        parsed = parse_response(_fixture("graph_series_ancestry.xml"), operation="graph_traversal")
        gr = parse_graph_results(parsed)
        assert gr.rows == []
        ancestry = gr.series_ancestry
        assert ancestry is not None
        assert ancestry.origin is not None
        # <Origin> is a simpleInfoType under a non-standard element
        # name; the parser relabels a copy so the accessors work.
        assert str(ancestry.origin.id) == "10.5240/8F6C-5B16-5021-603D-C563-L"
        assert ancestry.origin.resource_name is not None
        assert gr.records == [ancestry.origin]
        assert gr.records[0] is ancestry.origin

    def test_relabelling_does_not_mutate_the_raw_tree(self) -> None:
        parsed = parse_response(_fixture("graph_series_ancestry.xml"), operation="graph_traversal")
        gr = parse_graph_results(parsed)
        assert gr.raw_response is parsed
        ancestry_elem = parsed.root.find("{http://www.eidr.org/schema}SeriesAncestry")
        assert ancestry_elem is not None
        assert [child.tag for child in ancestry_elem] == ["{http://www.eidr.org/schema}Origin"]

    def test_empty_traversal_is_not_an_error(self) -> None:
        # GetLightweightRelationships on a record with none: Code 0,
        # nothing else. (GetParent on a root and GetChildren on a leaf
        # answer Codes 18 and 19, which never reach this parser.)
        body = f"<Response {NS}><Status><Code>0</Code><Type>success</Type></Status></Response>"
        gr = parse_graph_results(parse_response(body, operation="graph_traversal"))
        assert len(gr) == 0
        assert gr.total_matches == 0
        assert gr.series_ancestry is None

    def test_a_traversal_response_has_no_query_results_wrapper(self) -> None:
        # The regression that motivated the parser: parse_query_results
        # raises on every real traversal body.
        parsed = parse_response(_fixture("graph_find_descendants.xml"), operation="graph_traversal")
        with pytest.raises(EIDRProtocolError, match="QueryResults"):
            parse_query_results(parsed)


class TestClientGraphTraversal:
    def test_posts_to_graph_endpoint(self) -> None:
        captured: dict[str, object] = {}
        with _graph_client("graph_find_ancestors.xml", captured) as client:
            client.graph_traversal(
                GraphTraversalType.FIND_ANCESTORS,
                "10.5240/0000-02ED-1DCE-6AAF-99F7-M",
            )
        assert captured["url"] == "https://test.example/EIDR/object/graph/"
        body = cast(str, captured["body"])
        assert "<FindAncestors>" in body
        assert "<ID>10.5240/0000-02ED-1DCE-6AAF-99F7-M</ID>" in body

    def test_filters_appear_in_body(self) -> None:
        captured: dict[str, object] = {}
        with _graph_client("graph_find_descendants.xml", captured) as client:
            client.graph_traversal(
                GraphTraversalType.FIND_DESCENDANTS,
                "10.5240/X",
                referent_type_filter="Movie",
                structural_type_filter="Performance",
            )
        body = cast(str, captured["body"])
        assert "<ReferentType>Movie</ReferentType>" in body
        assert "<StructuralType>Performance</StructuralType>" in body
        assert "Filter>" not in body

    def test_extended_family_goes_on_the_element_not_the_url(self) -> None:
        captured: dict[str, object] = {}
        with _graph_client("graph_find_descendants.xml", captured) as client:
            client.graph_traversal(
                GraphTraversalType.FIND_DESCENDANTS, "10.5240/X", extended_family=True
            )
        # sandbox2 accepts ?extendedFamily=true and ignores it; only
        # the attribute changes the answer.
        assert "extendedFamily" not in cast(str, captured["url"])
        assert '<FindDescendants extendedFamily="true">' in cast(str, captured["body"])

    def test_extended_family_refused_without_a_round_trip(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            return httpx.Response(200, text=_fixture("graph_find_ancestors.xml"))

        with make_client(handler) as client, pytest.raises(ValueError, match="FindAncestors"):
            client.graph_traversal(
                GraphTraversalType.FIND_ANCESTORS, "10.5240/X", extended_family=True
            )
        assert calls == 0

    def test_id_only_switches_the_endpoint(self) -> None:
        captured: dict[str, object] = {}
        with _graph_client("graph_find_descendants_ids.xml", captured) as client:
            gr = client.graph_traversal(
                GraphTraversalType.FIND_DESCENDANTS, "10.5240/X", id_only=True
            )
        assert captured["url"] == "https://test.example/EIDR/object/graph/?type=ID"
        assert len(gr.ids) == 5 and not gr.records

    def test_returns_records_and_distances(self) -> None:
        with _graph_client("graph_find_descendants.xml") as client:
            gr = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, "10.5240/X")
        assert isinstance(gr, GraphResults)
        assert gr.current_size == 3
        assert gr.records[0].resource_name == ("Kung Fu Panda: Legends of Awesomeness: Season 2")
        assert gr.rows[0].distance == 1

    def test_result_is_still_a_query_results(self) -> None:
        # Callers written against the old return type keep working.
        with _graph_client("graph_find_descendants.xml") as client:
            gr = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, "10.5240/X")
        assert isinstance(gr, QueryResults)
        assert gr.has_more_pages is False
        assert gr.page_number is None


# ─────────────────────────────────────────────────────────────────────────────
# Client.party_query() / service_query()
# ─────────────────────────────────────────────────────────────────────────────


class TestRawQueryEndpoints:
    def test_party_query_posts_to_party_endpoint(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=(
                    f"<Response {NS}><Status><Code>0</Code><Type>Success</Type></Status></Response>"
                ),
            )

        query_xml = (
            '<FindPartiesByName xmlns="http://www.eidr.org/schema">'
            "<Name>Acme</Name>"
            "</FindPartiesByName>"
        )
        with make_client(handler) as client:
            parsed = client.party_query(query_xml)

        assert captured["url"] == "https://test.example/EIDR/party/query/"
        # Body must contain the query XML directly, NOT wrapped in
        # <Request><Operation> — that's the Party-specific wire rule.
        body = cast(str, captured["body"])
        assert "<FindPartiesByName" in body
        # The multipart wrapper's name= parameter varies; what matters
        # is the inner payload is the raw query element.
        assert "<Request " not in body  # no Request/Operation wrapper
        assert parsed.status_code == 0

    def test_service_query_posts_to_service_endpoint(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=(
                    f"<Response {NS}><Status><Code>0</Code><Type>Success</Type></Status></Response>"
                ),
            )

        query_xml = (
            '<FindServicesByName xmlns="http://www.eidr.org/schema">'
            "<Name>TestService</Name>"
            "</FindServicesByName>"
        )
        with make_client(handler) as client:
            parsed = client.service_query(query_xml)

        assert captured["url"] == "https://test.example/EIDR/service/query/"
        body = cast(str, captured["body"])
        assert "<FindServicesByName" in body
        assert "<Request " not in body
        assert parsed.status_code == 0

    def test_party_query_rejects_empty(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("Transport should not be called")

        with make_client(handler) as client, pytest.raises(ValueError, match="empty"):
            client.party_query("")

    def test_service_query_rejects_empty(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
            raise AssertionError("Transport should not be called")

        with make_client(handler) as client, pytest.raises(ValueError, match="empty"):
            client.service_query("   \n ")
