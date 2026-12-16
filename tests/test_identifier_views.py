"""The three identifier views: ``AlternateIDList``, ``LinkedAlternateIDList``,
``KernelMetadata``.

Until 1.3.0 these three resolution types had no model, so ``resolve()``
refused them and callers used ``resolve_xml()`` and parsed the bytes.

Every fixture here is a response body captured from sandbox2 on
2026-09-13 and committed under ``tests/fixtures/view_*.xml``:

* ``view_alternate_ids.xml`` and ``view_linked_alternate_ids.xml`` —
  the same series, 18 identifiers, so the two views can be compared
  against each other rather than against an assumption.
* ``view_doi_kernel_creation.xml`` — that series' DOI kernel, 15
  identifiers, 5 principal agents, 3 linked creations, and a Wikidata
  identifier carrying 5 URLs including a content-negotiating one.
* ``view_doi_kernel_party.xml`` — the superparty's kernel, which
  exercises the ``<referentParty>`` half of the schema choice and uses
  a different field set from ``<referentCreation>``.
"""

from __future__ import annotations

import pathlib

import pytest

from eidr.models import (
    AlternateIDList,
    KernelMetadata,
    LinkedAlternateIDList,
    parse,
)
from eidr.models._value_objects import AlternateID

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
SERIES = "10.5240/F6C3-8904-A094-7EBC-9B5B-N"


def _text(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def alt_ids() -> AlternateIDList:
    return AlternateIDList.from_xml(_text("view_alternate_ids.xml"))


@pytest.fixture(scope="module")
def linked() -> LinkedAlternateIDList:
    return LinkedAlternateIDList.from_xml(_text("view_linked_alternate_ids.xml"))


@pytest.fixture(scope="module")
def kernel() -> KernelMetadata:
    return KernelMetadata.from_xml(_text("view_doi_kernel_creation.xml"))


@pytest.fixture(scope="module")
def party_kernel() -> KernelMetadata:
    return KernelMetadata.from_xml(_text("view_doi_kernel_party.xml"))


class TestAlternateIDList:
    def test_id_and_count(self, alt_ids: AlternateIDList) -> None:
        assert alt_ids.id == SERIES
        assert len(alt_ids) == 18

    def test_iterating_yields_alternate_ids(self, alt_ids: AlternateIDList) -> None:
        items = list(alt_ids)
        assert all(isinstance(a, AlternateID) for a in items)
        assert items == alt_ids.alternate_ids

    def test_the_xsi_type_and_attributes_survive(self, alt_ids: AlternateIDList) -> None:
        imdb = alt_ids.of_type("IMDB")
        assert len(imdb) == 1
        assert imdb[0].value == "tt1545214"
        assert imdb[0].relation == "IsSameAs"
        assert imdb[0].type == "IMDB"

    def test_filtering_by_domain(self, alt_ids: AlternateIDList) -> None:
        # Proprietary is much the commonest type, so the domain is what
        # actually identifies the issuer.
        wikidata = alt_ids.in_domain("wikidata.org")
        assert [a.value for a in wikidata] == ["Q94428"]
        assert wikidata[0].type == "Proprietary"

    def test_filters_are_case_insensitive(self, alt_ids: AlternateIDList) -> None:
        assert alt_ids.of_type("imdb") == alt_ids.of_type("IMDB")
        assert alt_ids.in_domain("WIKIDATA.ORG") == alt_ids.in_domain("wikidata.org")

    def test_an_unmatched_filter_is_empty_not_an_error(self, alt_ids: AlternateIDList) -> None:
        assert alt_ids.of_type("NoSuchType") == []
        assert alt_ids.in_domain("nowhere.example") == []

    def test_a_record_with_no_alternate_ids(self) -> None:
        body = f'<AlternateIDs xmlns="http://www.eidr.org/schema"><ID>{SERIES}</ID></AlternateIDs>'
        empty = AlternateIDList.from_xml(body)
        assert empty.id == SERIES
        assert len(empty) == 0
        assert list(empty) == []

    def test_round_trips_through_xml(self, alt_ids: AlternateIDList) -> None:
        again = AlternateIDList.from_xml(alt_ids.to_xml())
        assert again.id == alt_ids.id
        assert again.alternate_ids == alt_ids.alternate_ids

    def test_to_json_is_available(self, alt_ids: AlternateIDList) -> None:
        assert "AlternateIDs" in alt_ids.to_json()


class TestLinkedAlternateIDList:
    def test_id_and_count_match_the_plain_view(
        self, linked: LinkedAlternateIDList, alt_ids: AlternateIDList
    ) -> None:
        # Same record, same identifiers. The linked view adds URLs; it
        # does not drop identifiers that have none.
        assert linked.id == alt_ids.id
        assert len(linked) == len(alt_ids)
        assert linked.alternate_ids == alt_ids.alternate_ids

    def test_urls_carry_their_media_type(self, linked: LinkedAlternateIDList) -> None:
        imdb = next(e for e in linked if e.alternate_id.type == "IMDB")
        assert imdb.urls[0].type == "text/html"
        assert imdb.urls[0].value == "https://www.imdb.com/title/tt1545214"
        assert imdb.url_for("text/html") == imdb.urls[0].value

    def test_url_for_is_case_insensitive_and_returns_none_when_absent(
        self, linked: LinkedAlternateIDList
    ) -> None:
        imdb = next(e for e in linked if e.alternate_id.type == "IMDB")
        assert imdb.url_for("TEXT/HTML") == imdb.url_for("text/html")
        assert imdb.url_for("application/json") is None

    def test_one_identifier_can_carry_several_urls(self, linked: LinkedAlternateIDList) -> None:
        wikidata = next(e for e in linked if e.alternate_id.domain == "wikidata.org")
        assert len(wikidata.urls) == 5
        assert wikidata.url_for("application/json") is not None
        assert wikidata.url_for("text/html") is not None

    def test_an_entry_can_carry_no_urls(self, linked: LinkedAlternateIDList) -> None:
        # The registry sends the entry regardless, so emptiness is a
        # property of `urls`, not of the entry list.
        without = [e for e in linked if not e.urls]
        assert len(without) == 5
        assert "See-TiVo" in [e.value for e in without]

    def test_urls_for_type_skips_the_ones_without(self, linked: LinkedAlternateIDList) -> None:
        html = linked.urls_for_type("text/html")
        assert len(html) == 13
        assert html["tt1545214"] == "https://www.imdb.com/title/tt1545214"
        # Absent rather than present-with-None, so the result is safe to
        # iterate directly.
        assert "See-TiVo" not in html

    def test_value_shortcut_matches_the_identifier(self, linked: LinkedAlternateIDList) -> None:
        for entry in linked:
            assert entry.value == entry.alternate_id.value

    def test_round_trips_through_xml(self, linked: LinkedAlternateIDList) -> None:
        again = LinkedAlternateIDList.from_xml(linked.to_xml())
        assert again.id == linked.id
        assert len(again) == len(linked)
        assert again.urls_for_type("text/html") == linked.urls_for_type("text/html")


class TestKernelMetadataCreation:
    def test_declaration_fields(self, kernel: KernelMetadata) -> None:
        assert kernel.referent_doi_name == SERIES
        assert kernel.primary_referent_type == "Creation"
        assert kernel.registration_agency_doi_name == "10.1000/ra-5"
        assert kernel.issue_date == "2025-05-10"
        assert kernel.issue_number == 29

    def test_issue_number_is_an_int_and_tolerates_nonsense(self, kernel: KernelMetadata) -> None:
        assert isinstance(kernel.issue_number, int)
        odd = KernelMetadata.from_xml(
            '<kernelMetadata xmlns="http://www.doi.org/2010/DOISchema">'
            "<issueNumber>not a number</issueNumber></kernelMetadata>"
        )
        assert odd.issue_number is None

    def test_the_creation_referent_is_populated_and_the_party_one_is_not(
        self, kernel: KernelMetadata
    ) -> None:
        # <referentCreation> and <referentParty> are a schema choice.
        assert kernel.creation is not None
        assert kernel.party is None

    def test_creation_fields(self, kernel: KernelMetadata) -> None:
        creation = kernel.creation
        assert creation is not None
        assert creation.title == "Kung Fu Panda: Legends of Awesomeness"
        assert creation.type == "Series"
        assert creation.structural_type == "Abstraction"
        assert creation.modes == ["Audio", "Visual"]
        assert creation.characters == ["Language", "Image"]

    def test_the_name_carries_its_language_and_type(self, kernel: KernelMetadata) -> None:
        creation = kernel.creation
        assert creation is not None
        assert creation.names[0].primary_language == "en"
        assert creation.names[0].type == "Title"

    def test_identifiers_use_the_doi_vocabulary(self, kernel: KernelMetadata) -> None:
        # Not EIDR's: IMDbID rather than IMDB, ProprietaryIdentifier
        # rather than Proprietary, and the issuer is in
        # @validNamespace rather than @domain.
        imdb = kernel.identifier_of_type("IMDbID")
        assert imdb is not None
        assert imdb.value == "tt1545214"
        assert imdb.uri_for("text/html") == "https://www.imdb.com/title/tt1545214"

    def test_the_record_declares_its_own_eidr_id(self, kernel: KernelMetadata) -> None:
        own = kernel.identifier_of_type("EidrContentID")
        assert own is not None
        assert own.value == SERIES

    def test_identifier_of_type_is_case_insensitive_and_may_miss(
        self, kernel: KernelMetadata
    ) -> None:
        assert kernel.identifier_of_type("imdbid") == kernel.identifier_of_type("IMDbID")
        assert kernel.identifier_of_type("NoSuchType") is None

    def test_filtering_identifiers_by_namespace(self, kernel: KernelMetadata) -> None:
        wikidata = kernel.identifiers_in_namespace("wikidata.org")
        assert len(wikidata) == 1
        assert wikidata[0].value == "Q94428"
        assert wikidata[0].type == "ProprietaryIdentifier"

    def test_one_identifier_can_carry_several_uris(self, kernel: KernelMetadata) -> None:
        wikidata = kernel.identifiers_in_namespace("wikidata.org")[0]
        assert len(wikidata.uris) == 5
        assert wikidata.uri_for("application/json") is not None
        assert wikidata.uri_for("application/ttl") is not None

    def test_a_content_negotiating_uri_is_flagged_and_has_no_return_type(
        self, kernel: KernelMetadata
    ) -> None:
        wikidata = kernel.identifiers_in_namespace("wikidata.org")[0]
        negotiating = [u for u in wikidata.uris if u.does_content_negotiation]
        assert len(negotiating) == 1
        assert negotiating[0].return_type is None
        assert all(not u.does_content_negotiation for u in wikidata.uris if u.return_type)

    def test_an_identifier_can_have_no_uri(self, kernel: KernelMetadata) -> None:
        nbc = kernel.identifiers_in_namespace("nbcuni.com/sgenno")
        assert len(nbc) == 1
        assert nbc[0].uris == []
        assert nbc[0].uri_for("text/html") is None

    def test_principal_agents(self, kernel: KernelMetadata) -> None:
        creation = kernel.creation
        assert creation is not None
        assert len(creation.principal_agents) == 5
        studio = creation.principal_agents[0]
        assert studio.name == "Nickelodeon Animation Studios"
        assert studio.roles == ["CorporateCreator"]
        # An organization EIDR knows carries a Party ID; an actor
        # does not, and reads as None rather than raising.
        assert studio.eidr_party_id == "10.5237/89C3-1B75"
        actor = creation.principal_agents[1]
        assert actor.roles == ["Actor"]
        assert actor.eidr_party_id is None

    def test_agent_identifiers_use_the_deprecated_value_element(
        self, kernel: KernelMetadata
    ) -> None:
        # doi.xsd keeps <value> only so older documents stay valid, but
        # the registry still uses it for agent identifiers while using
        # <nonUriValue> for creation identifiers. Both are read.
        creation = kernel.creation
        assert creation is not None
        assert creation.principal_agents[0].identifiers[0].value == "10.5237/89C3-1B75"
        assert creation.identifiers[0].value == SERIES

    def test_linked_creations(self, kernel: KernelMetadata) -> None:
        creation = kernel.creation
        assert creation is not None
        assert [(lc.eidr_id, lc.role) for lc in creation.linked_creations] == [
            ("10.5240/8003-C30A-E81F-5461-AE68-G", "Season"),
            ("10.5240/2477-A6CB-EADB-11A7-252D-I", "Season"),
            ("10.5240/97C6-5F27-80BE-0104-599F-8", "Season"),
        ]

    def test_round_trips_through_xml(self, kernel: KernelMetadata) -> None:
        again = KernelMetadata.from_xml(kernel.to_xml())
        assert again.referent_doi_name == kernel.referent_doi_name
        assert again.issue_number == kernel.issue_number
        creation = again.creation
        assert creation is not None
        assert len(creation.identifiers) == 15

    def test_the_codec_dict_stays_reachable(self, kernel: KernelMetadata) -> None:
        # The escape hatch for anything doi.xsd allows and these
        # accessors do not surface.
        assert "kernelMetadata" in kernel.data

    def test_repr_identifies_the_declaration(self, kernel: KernelMetadata) -> None:
        text = repr(kernel)
        assert SERIES in text
        assert "issue_number=29" in text


class TestKernelMetadataParty:
    """The other half of the schema choice, with a different field set."""

    def test_the_party_referent_is_populated_and_the_creation_one_is_not(
        self, party_kernel: KernelMetadata
    ) -> None:
        assert party_kernel.primary_referent_type == "Party"
        assert party_kernel.party is not None
        assert party_kernel.creation is None

    def test_party_fields_follow_referent_party_not_referent_creation(
        self, party_kernel: KernelMetadata
    ) -> None:
        # A party's kind is <structuralType>, and it has
        # <associatedRole> where a creation has <type>.
        party = party_kernel.party
        assert party is not None
        assert party.name == "EIDR Operations"
        assert party.structural_type == "Organization"
        assert party.associated_roles == ["CorporateCreator"]

    def test_a_party_name_is_typed_principal_name(self, party_kernel: KernelMetadata) -> None:
        party = party_kernel.party
        assert party is not None
        assert party.names[0].type == "PrincipalName"

    def test_the_conveniences_work_for_either_referent(self, party_kernel: KernelMetadata) -> None:
        # title and identifiers answer without the caller first asking
        # which referent is present.
        assert party_kernel.title == "EIDR Operations"
        assert party_kernel.identifiers == []


class TestParseDispatch:
    @pytest.mark.parametrize(
        ("fixture", "expected"),
        [
            ("view_alternate_ids.xml", AlternateIDList),
            ("view_linked_alternate_ids.xml", LinkedAlternateIDList),
            ("view_doi_kernel_creation.xml", KernelMetadata),
            ("view_doi_kernel_party.xml", KernelMetadata),
        ],
    )
    def test_parse_routes_each_root(self, fixture: str, expected: type) -> None:
        assert isinstance(parse(_text(fixture)), expected)

    def test_exported_from_the_top_level_package(self) -> None:
        import eidr

        assert eidr.AlternateIDList is AlternateIDList
        assert eidr.LinkedAlternateIDList is LinkedAlternateIDList
        assert eidr.KernelMetadata is KernelMetadata


class TestConstructionErrors:
    @pytest.mark.parametrize("cls", [AlternateIDList, LinkedAlternateIDList, KernelMetadata])
    def test_a_non_dict_is_refused(self, cls: type) -> None:
        from eidr.errors import EIDRClientError

        with pytest.raises(EIDRClientError, match="requires a dict"):
            cls("not a dict")  # type: ignore[arg-type]
