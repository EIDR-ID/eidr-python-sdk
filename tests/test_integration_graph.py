"""Live verification of rooted queries, extendedFamily, and traversal generations.

Marked ``integration``; skipped by default. Read-only throughout —
nothing here writes to the registry — so it runs on any sandbox2
credentials::

    pytest -m integration tests/test_integration_graph.py

Everything asserted here was measured by hand on sandbox2 on
2026-09-12 before being written down, and three of the findings are
the reason the code under test changed:

* a traversal response has **no** ``<QueryResults>`` wrapper, so every
  ``graph_traversal`` that returned a record raised
  ``EIDRProtocolError`` through v1.2.0;
* the filter elements are ``<ReferentType>`` and friends, **without**
  the ``Filter`` suffix v1.2.0 sent, which the registry rejected with
  ``Code 9``;
* ``extendedFamily`` works only as the XML attribute. As a URL
  parameter the registry accepts it and silently ignores it.

The anchor is a series with a stable descendant tree. Sandbox IDs are
impermanent in general, but this one has been in place across the
whole 1.x verification history; if it disappears, the module skips
rather than failing, and the counts are all relative so a tree that
grows does not break the run.
"""

from __future__ import annotations

import os

import pytest

from eidr import Client, Credentials, GraphTraversalType, registries
from eidr.client import GraphResults
from eidr.errors import EIDRError, EIDRRegistryError
from eidr.models.enums import CreationType

pytestmark = pytest.mark.integration

#: Kung Fu Panda: Legends of Awesomeness — 156 structural descendants
#: on 2026-09-12, plus one more in the extended family.
SERIES = "10.5240/F6C3-8904-A094-7EBC-9B5B-N"

#: The record that only an extendedFamily walk reaches.
EXTENDED_ONLY = "10.5240/8F6C-5B16-5021-603D-C563-L"

#: Withdrawn 2026-11-24 while the registry replaces its DOI resolution format
#: (``tests/test_doi_kernel_withdrawn.py``). Strict: these XPASS, and fail,
#: the day the guard is deleted, and the mark comes off with it.
DOI_KERNEL_WITHDRAWN = pytest.mark.xfail(
    reason="DOI kernel view withdrawn 2026-11-24; restore with the view",
    strict=True,
)


SEASON_EXPR = "/FullMetadata/BaseObjectData/ReferentType IS Season"


def _credentials() -> Credentials:
    user = os.environ.get("EIDR_TEST_USER_ID")
    party = os.environ.get("EIDR_TEST_PARTY_ID")
    pw = os.environ.get("EIDR_TEST_PASSWORD")
    if not (user and party and pw):
        pytest.skip("EIDR_TEST_USER_ID / EIDR_TEST_PARTY_ID / EIDR_TEST_PASSWORD not set")
    return Credentials(user_id=user, party_id=party, password=pw)


@pytest.fixture(scope="module")
def client() -> Client:
    with Client(registries.SANDBOX2, _credentials()) as c:
        try:
            c.resolve(SERIES)
        except EIDRError as exc:  # pragma: no cover - environment, not logic
            pytest.skip(f"anchor series {SERIES} unavailable on sandbox2: {exc}")
        yield c


@pytest.fixture(scope="module")
def descendants(client: Client) -> GraphResults:
    return client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES)


class TestTraversalParses:
    """v1.2.0 raised EIDRProtocolError on every one of these."""

    def test_full_metadata_traversal_returns_records(self, descendants: GraphResults) -> None:
        assert isinstance(descendants, GraphResults)
        assert len(descendants) > 100
        assert len(descendants.records) == len(descendants)
        assert descendants.current_size == len(descendants)

    def test_every_descendant_carries_a_distance(self, descendants: GraphResults) -> None:
        assert all(row.generations_below is not None for row in descendants)
        assert all(row.generations_above is None for row in descendants)
        # A season/episode tree spans more than one level, so a parser
        # that attached every count to the same row would show one.
        assert len({row.distance for row in descendants}) > 1

    def test_rows_and_records_agree(self, descendants: GraphResults) -> None:
        assert [row.eidr_id for row in descendants] == [str(r.id) for r in descendants.records]

    def test_ancestors_report_the_other_direction(
        self, client: Client, descendants: GraphResults
    ) -> None:
        deep = next(row.eidr_id for row in descendants if row.distance and row.distance > 1)
        assert deep is not None
        ancestors = client.graph_traversal(GraphTraversalType.FIND_ANCESTORS, deep)
        assert ancestors.rows
        assert all(row.generations_above is not None for row in ancestors)
        assert all(row.generations_below is None for row in ancestors)
        # Ancestors come back furthest-first, one per level.
        above = [row.generations_above for row in ancestors]
        assert above == sorted(above, reverse=True)

    def test_series_ancestry_is_its_own_shape(self, client: Client) -> None:
        result = client.graph_traversal(GraphTraversalType.GET_SERIES_ANCESTRY, SERIES)
        assert result.rows == []
        ancestry = result.series_ancestry
        assert ancestry is not None
        assert ancestry.origin is not None
        assert str(ancestry.origin.id) == SERIES


class TestIdOnlyTraversal:
    def test_ids_match_the_full_walk_and_keep_the_distances(
        self, client: Client, descendants: GraphResults
    ) -> None:
        ids = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES, id_only=True)
        assert ids.records == []
        assert ids.ids == [str(r.id) for r in descendants.records]
        assert [row.distance for row in ids] == [row.distance for row in descendants]


class TestExtendedFamily:
    def test_the_attribute_widens_the_walk(self, client: Client) -> None:
        plain = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES, id_only=True)
        wide = client.graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS, SERIES, id_only=True, extended_family=True
        )
        assert set(plain.ids) < set(wide.ids)
        assert EXTENDED_ONLY in set(wide.ids) - set(plain.ids)

    def test_the_url_parameter_is_silently_ignored(self, client: Client) -> None:
        """The finding that made the attribute the only supported route.

        Sent the way python-tools sent it through 2026-09-12, the
        registry answers 200 with the *unwidened* set. Nothing in the
        response says the parameter was dropped, so a caller cannot
        tell. This test exists to fail loudly if that ever changes,
        because the SDK's docstrings assert it.
        """
        from eidr.client._envelope import build_request_envelope

        inner = f"<FindDescendants><ID>{SERIES}</ID></FindDescendants>"
        envelope = build_request_envelope([inner])
        body = client._transport.post(
            "/object/graph/?type=ID&extendedFamily=true",
            envelope,
            immediate=True,
            requires_writable=False,
        )
        plain = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES, id_only=True)
        assert body.count("<ID>") == len(plain.ids)
        assert EXTENDED_ONLY not in body

    def test_refused_where_the_registry_would_refuse_it(self, client: Client) -> None:
        with pytest.raises(ValueError, match="extended_family is not available"):
            client.graph_traversal(GraphTraversalType.FIND_ANCESTORS, SERIES, extended_family=True)


class TestFilters:
    def test_a_referent_type_filter_narrows_instead_of_erroring(
        self, client: Client, descendants: GraphResults
    ) -> None:
        seasons = client.graph_traversal(
            GraphTraversalType.FIND_DESCENDANTS, SERIES, referent_type_filter="Season"
        )
        assert 0 < len(seasons) < len(descendants)
        assert all(row.record is not None for row in seasons)
        assert {row.record.referent_type for row in seasons} == {"Season"}


class TestNoResultTraversals:
    def test_get_children_on_a_leaf_is_a_registry_error(
        self, client: Client, descendants: GraphResults
    ) -> None:
        leaf = max(descendants.rows, key=lambda row: row.distance or 0).eidr_id
        assert leaf is not None
        with pytest.raises(EIDRRegistryError) as excinfo:
            client.graph_traversal(GraphTraversalType.GET_CHILDREN, leaf)
        assert "no children" in str(excinfo.value)

    def test_no_lightweight_relationships_is_a_success(
        self, client: Client, descendants: GraphResults
    ) -> None:
        leaf = max(descendants.rows, key=lambda row: row.distance or 0).eidr_id
        assert leaf is not None
        result = client.graph_traversal(GraphTraversalType.GET_LIGHTWEIGHT_RELATIONSHIPS, leaf)
        assert len(result) == 0
        assert result.series_ancestry is None


class TestRawXmlVariants:
    """The bytes are the registry's, and errors still raise."""

    def test_query_xml_matches_what_query_parsed(self, client: Client) -> None:
        raw = client.query_xml(SEASON_EXPR, root_id=SERIES, page_size=25)
        parsed = client.query(SEASON_EXPR, root_id=SERIES, page_size=25)
        assert raw.startswith(b"<?xml")
        assert b"<QueryResults>" in raw
        for record in parsed.records:
            assert str(record.id).encode() in raw

    def test_graph_traversal_xml_keeps_the_generations(self, client: Client) -> None:
        raw = client.graph_traversal_xml(GraphTraversalType.FIND_DESCENDANTS, SERIES)
        parsed = client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES)
        assert raw.count(b"<GenerationsBelow>") == len(parsed)
        assert b"<QueryResults>" not in raw

    def test_modification_base_xml_is_not_the_reserialised_record(self, client: Client) -> None:
        """Why the raw variant exists: the typed one re-serializes.

        ``modification_base`` parses and re-emits through
        ``ContentRecord``, which is infoset-faithful but picks its own
        namespace prefixes and stamps in the ``<ID>`` the registry
        omits. A tool writing the base to a file for a human wants the
        registry's own document.
        """
        target = next(
            row.eidr_id
            for row in client.graph_traversal(GraphTraversalType.FIND_DESCENDANTS, SERIES)
            if row.record is not None and row.record.referent_type == "Season"
        )
        assert target is not None
        raw = client.modification_base_xml(target, creation_type=CreationType.Season)
        typed = client.modification_base(target, creation_type=CreationType.Season)
        assert raw.startswith(b"<?xml")
        # The registry omits the ID; the typed path injects it.
        assert target.encode() not in raw
        assert str(typed.id) == target

    def test_a_wrong_creation_type_raises_rather_than_returning_bytes(self, client: Client) -> None:
        with pytest.raises(EIDRError):
            client.modification_base_xml(SERIES, creation_type=CreationType.Manifestation)


class TestRootedQuery:
    def test_a_root_narrows_the_result_set(self, client: Client) -> None:
        unrooted = client.query(SEASON_EXPR, page_size=1)
        rooted = client.query(SEASON_EXPR, root_id=SERIES, page_size=25)
        assert rooted.total_matches < unrooted.total_matches
        assert rooted.total_matches > 0
        assert {str(r.referent_type) for r in rooted.records} == {"Season"}

    def test_the_iterators_pass_the_root_through(self, client: Client) -> None:
        rooted = client.query(SEASON_EXPR, root_id=SERIES, page_size=25)
        # page_size below the match count, so this also exercises paging
        records = list(client.iter_query(SEASON_EXPR, root_id=SERIES, page_size=2))
        ids = list(client.iter_query_ids(SEASON_EXPR, root_id=SERIES, page_size=2))
        assert len(records) == rooted.total_matches
        assert sorted(ids) == sorted(str(r.id) for r in records)

    def test_raw_response_is_available(self, client: Client) -> None:
        rooted = client.query(SEASON_EXPR, root_id=SERIES, page_size=5)
        assert rooted.raw_response is not None
        assert rooted.raw_response.root.tag.endswith("Response")

    def test_extended_family_is_accepted_on_a_query(self, client: Client) -> None:
        # Accepted by the schema on queryType; on this anchor it
        # returns the same set, so assert acceptance rather than a
        # count the registry does not owe us.
        rooted = client.query(SEASON_EXPR, root_id=SERIES, page_size=25)
        wide = client.query(SEASON_EXPR, root_id=SERIES, page_size=25, extended_family=True)
        assert wide.total_matches >= rooted.total_matches


class TestIdentifierViewsLive:
    """The three views resolve() used to refuse."""

    def test_alternate_ids_resolves_typed(self, client: Client) -> None:
        from eidr.models import AlternateIDList

        alts = client.resolve(SERIES, resolution_type="altids")
        assert isinstance(alts, AlternateIDList)
        assert alts.id == SERIES
        assert len(alts) > 0
        assert all(a.value for a in alts)

    def test_linked_view_has_the_same_identifiers_plus_urls(self, client: Client) -> None:
        from eidr.models import LinkedAlternateIDList

        alts = client.resolve(SERIES, resolution_type="altids")
        linked = client.resolve(SERIES, resolution_type="linkedaltids")
        assert isinstance(linked, LinkedAlternateIDList)
        assert linked.alternate_ids == alts.alternate_ids
        # Some identifiers have URLs and some do not; asserting both
        # keeps this honest if the registry's URL patterns change.
        assert any(e.urls for e in linked)
        html = linked.urls_for_type("text/html")
        assert 0 < len(html) <= len(linked)

    @DOI_KERNEL_WITHDRAWN
    def test_doi_kernel_resolves_typed(self, client: Client) -> None:
        from eidr.models import KernelMetadata

        kernel = client.resolve(SERIES, resolution_type="doi")
        assert isinstance(kernel, KernelMetadata)
        assert kernel.referent_doi_name == SERIES
        assert kernel.primary_referent_type == "Creation"
        assert kernel.registration_agency_doi_name == "10.1000/ra-5"
        creation = kernel.creation
        assert creation is not None and creation.title
        assert kernel.identifier_of_type("EidrContentID") is not None

    @DOI_KERNEL_WITHDRAWN
    def test_a_party_kernel_uses_the_other_referent(self, client: Client) -> None:
        from eidr.models import KernelMetadata

        kernel = client.resolve("10.5237/superparty", resolution_type="doi")
        assert isinstance(kernel, KernelMetadata)
        assert kernel.primary_referent_type == "Party"
        assert kernel.creation is None
        party = kernel.party
        assert party is not None
        assert party.name and party.structural_type

    @DOI_KERNEL_WITHDRAWN
    def test_the_kernel_carries_urls_the_plain_alt_id_view_does_not(self, client: Client) -> None:
        """Why the kernel is worth resolving at all.

        AlternateIDs gives identifiers without URLs; the kernel gives
        them with URLs and media types, using the DOI vocabulary.
        """
        kernel = client.resolve(SERIES, resolution_type="doi")
        with_uris = [i for i in kernel.identifiers if i.uris]
        assert with_uris, "the kernel is expected to carry resolvable URLs"
        assert any(u.return_type for i in with_uris for u in i.uris)


class TestOutOfScopeCreationTypes:
    """``Composite`` and ``Interactive Material`` are out of scope.

    Operator ruling, 2026-09-22: both ReferentTypes are defined in the
    schema and not active in the registry. These lanes hold the evidence
    against the live registry, so the ruling can be re-checked rather
    than taken on trust — and so it fails loudly if the registry ever
    activates either.
    """

    def test_create_interactive_is_refused_by_the_registry(self, client: Client) -> None:
        """``bulk.xsd`` declares it; the endpoint answers Code 3.

        Asserted through the transport rather than ``CreationType``,
        because the enum deliberately has no ``Interactive`` member. The
        raw transport does not check the status envelope, so the body is
        passed through ``raise_for_status`` — the same check the client
        methods apply. If this ever stops raising, the registry has
        activated the type and the ruling is worth revisiting.
        """
        from eidr.client import raise_for_status
        from eidr.errors import EIDRError

        body = client._transport.get(
            f"/object/modificationbase/{SERIES}",
            params={"type": "CreateInteractive"},
        )
        assert "<Code>3</Code>" in body
        with pytest.raises(EIDRError) as excinfo:
            raise_for_status(body, operation="CreateInteractive probe")
        assert getattr(excinfo.value, "code", None) == 3

    def test_interactive_material_exists_only_as_test_records(self, client: Client) -> None:
        """Three records, superparty-registered, named "First/Second/Third Display".

        Content would not look like this. The count being tiny and the
        names being placeholders is the evidence that the ReferentType is
        not in real use.
        """
        found = client.query(
            '/FullMetadata/BaseObjectData/ReferentType "Interactive Material"',
            page_size=10,
        )
        assert found.total_matches < 20, (
            f"{found.total_matches} records now carry Interactive Material. If the "
            f"registry has activated it, CreationType and ReferentType should be "
            f"revisited — see the CreationType docstring."
        )
        assert all("Display" in (r.resource_name or "") for r in found.records)

    def test_a_composite_is_an_episode_carrying_an_extra_block(self, client: Client) -> None:
        """Why Composite is not a distinct record shape.

        ``CompositeInfo`` co-occurs with a Basic or Episode record rather
        than replacing it, so a composite resolves carrying BOTH blocks
        and infers as ``Episode``. That is the structural reason it does
        not belong in the CreationType vocabulary, independent of the
        activation question.

        The record must be RESOLVED. A query answers with
        ``SimpleMetadata``, which carries no ``ExtraObjectMetadata`` at
        all, so a query hit infers as ``Basic`` for every record
        regardless of its real type.
        """
        from eidr.models.enums import CreationType

        found = client.query(
            "/FullMetadata/ExtraObjectMetadata/CompositeInfo EXISTS",
            page_size=1,
            id_only=True,
        )
        if not found.ids:
            pytest.skip("no composite record on sandbox2")
        record = client.resolve(found.ids[0])
        assert record.composite_info is not None
        assert "EpisodeInfo" in record.extra or "BaseObjectData" in record.data
        assert record.creation_type in (CreationType.Basic, CreationType.Episode)

    def test_a_query_result_cannot_report_a_creation_type(self, client: Client) -> None:
        """The trap the test above avoids, pinned so it is not re-set.

        ``SimpleMetadata`` has no ``ExtraObjectMetadata``, so
        ``creation_type`` on a query result is always ``Basic``. Infer a
        creation type from a resolved record, never from a query hit.
        """
        from eidr.models.enums import CreationType

        found = client.query(
            "/FullMetadata/ExtraObjectMetadata/CompositeInfo EXISTS",
            page_size=1,
        )
        if not found.records:
            pytest.skip("no composite record on sandbox2")
        from_query = found.records[0]
        assert from_query.extra == {}
        assert from_query.creation_type is CreationType.Basic
        assert client.resolve(str(from_query.id)).extra != {}
