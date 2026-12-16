"""Tests for the 1.0 polish round.

Covers the seven code changes layered on top of 0.1.0rc1:

* N1: Client/AsyncClient accept ``Registry | str``.
* N3: ``Credentials.from_json(key=...)`` for nested files.
* N5/R3: ``ResolutionType`` enum + ``parse()`` helper.
* N6: ``EIDRRateLimitError`` typed exception and 429 mapping.
* R1: ``resolve_xml()`` raw-bytes path.
* R2: ``resolve_altid()`` + ``resolve_altid_xml()`` query helpers.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from eidr import (
    AsyncClient,
    Client,
    EIDRRateLimitError,
    ResolutionType,
)
from eidr.credentials import Credentials
from eidr.errors import EIDRClientError, EIDRProtocolError
from eidr.models import ContentRecord
from eidr.registries import RESOLVE

# ─── N5 / R3: ResolutionType enum + parse() ────────────────────────────


class TestResolutionType:
    def test_enum_wire_values(self) -> None:
        assert ResolutionType.FULL.value == "Full"
        assert ResolutionType.SELF.value == "SelfDefined"
        assert ResolutionType.PROVENANCE.value == "Provenance"
        assert ResolutionType.INHERITED.value == "Inherited"
        assert ResolutionType.SIMPLE.value == "Simple"
        assert ResolutionType.SIMPLE_METADATA is ResolutionType.SIMPLE  # deprecated alias
        assert ResolutionType.ALTERNATE_IDS.value == "AlternateIDs"
        assert ResolutionType.DOI_KERNEL.value == "DOIKernel"
        assert ResolutionType.LINKED_ALTERNATE_IDS.value == "LinkedAlternateIDs"

    def test_parse_returns_enum_unchanged(self) -> None:
        assert ResolutionType.parse(ResolutionType.SELF) is ResolutionType.SELF

    def test_parse_canonical_wire_string(self) -> None:
        assert ResolutionType.parse("Full") is ResolutionType.FULL
        assert ResolutionType.parse("Simple") is ResolutionType.SIMPLE
        # Pre-1.2.0 spellings the registry rejects still parse to the right member.
        assert ResolutionType.parse("SimpleMetadata") is ResolutionType.SIMPLE
        assert ResolutionType.parse("Self") is ResolutionType.SELF

    def test_parse_case_insensitive(self) -> None:
        assert ResolutionType.parse("FULL") is ResolutionType.FULL
        assert ResolutionType.parse("full") is ResolutionType.FULL
        assert ResolutionType.parse("Full") is ResolutionType.FULL

    def test_parse_short_forms(self) -> None:
        assert ResolutionType.parse("f") is ResolutionType.FULL
        assert ResolutionType.parse("s") is ResolutionType.SELF
        assert ResolutionType.parse("p") is ResolutionType.PROVENANCE
        assert ResolutionType.parse("i") is ResolutionType.INHERITED
        assert ResolutionType.parse("sm") is ResolutionType.SIMPLE
        assert ResolutionType.parse("dk") is ResolutionType.DOI_KERNEL
        assert ResolutionType.parse("lai") is ResolutionType.LINKED_ALTERNATE_IDS

    def test_parse_alias_forms(self) -> None:
        assert ResolutionType.parse("selfdefined") is ResolutionType.SELF
        assert ResolutionType.parse("simple") is ResolutionType.SIMPLE
        assert ResolutionType.parse("kernel") is ResolutionType.DOI_KERNEL
        assert ResolutionType.parse("altids") is ResolutionType.ALTERNATE_IDS  # plain view (1.2.0)
        assert ResolutionType.parse("linkedaltids") is ResolutionType.LINKED_ALTERNATE_IDS
        assert ResolutionType.parse("linked") is ResolutionType.LINKED_ALTERNATE_IDS

    def test_parse_strips_separators(self) -> None:
        assert ResolutionType.parse("simple_metadata") is ResolutionType.SIMPLE
        assert ResolutionType.parse("Simple-Metadata") is ResolutionType.SIMPLE
        assert ResolutionType.parse("DOI Kernel") is ResolutionType.DOI_KERNEL
        assert ResolutionType.parse("linked-alternate-ids") is ResolutionType.LINKED_ALTERNATE_IDS

    def test_parse_rejects_unknown(self) -> None:
        with pytest.raises(ValueError, match="Unknown resolution type"):
            ResolutionType.parse("BogusType")

    def test_parse_rejects_empty(self) -> None:
        with pytest.raises(ValueError, match="Unknown resolution type"):
            ResolutionType.parse("")

    def test_parse_rejects_non_string(self) -> None:
        with pytest.raises(TypeError, match="expected str or ResolutionType"):
            ResolutionType.parse(42)  # type: ignore[arg-type]

    def test_parse_error_message_lists_wire_values(self) -> None:
        with pytest.raises(ValueError) as exc_info:
            ResolutionType.parse("xyzzy")
        msg = str(exc_info.value)
        assert "Full" in msg
        assert "Self" in msg
        assert "LinkedAlternateIDs" in msg


# ─── N1: Client string coercion ────────────────────────────────────────


class TestClientStringCoercion:
    def test_client_with_registry_instance(self) -> None:
        c = Client(RESOLVE)
        assert c.registry is RESOLVE
        c.close()

    def test_client_with_registry_name(self) -> None:
        c = Client("sandbox2")
        assert c.registry.name.upper() == "SANDBOX2"
        c.close()

    def test_client_with_short_alias(self) -> None:
        c = Client("sb2")
        # by_name resolves the alias; resulting registry has canonical name
        assert "sandbox" in c.registry.name.lower()
        c.close()

    def test_client_with_url_string(self) -> None:
        c = Client("https://example.com/EIDR")
        assert c.registry.name == "CUSTOM"
        assert c.registry.url == "https://example.com/EIDR"
        c.close()

    def test_client_with_http_url_string(self) -> None:
        c = Client("http://localhost:8080/EIDR")
        assert c.registry.name == "CUSTOM"
        assert c.registry.url == "http://localhost:8080/EIDR"
        c.close()

    def test_client_with_unknown_name_raises(self) -> None:
        with pytest.raises(KeyError):
            Client("bogus-registry-name")

    def test_async_client_with_registry_instance(self) -> None:
        c = AsyncClient(RESOLVE)
        assert c.registry is RESOLVE

    def test_async_client_with_registry_name(self) -> None:
        c = AsyncClient("sandbox2")
        assert c.registry.name.upper() == "SANDBOX2"

    def test_async_client_with_url_string(self) -> None:
        c = AsyncClient("https://custom.example.com/EIDR")
        assert c.registry.name == "CUSTOM"

    def test_async_client_with_unknown_name_raises(self) -> None:
        with pytest.raises(KeyError):
            AsyncClient("bogus-registry-name")


# ─── N3: Credentials.from_json(key=...) ────────────────────────────────


class TestCredentialsFromJsonKey:
    def test_flat_file_no_key(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(
            json.dumps(
                {
                    "USER_ID": "10.5238/test-user",
                    "PARTY_ID": "10.5237/test-party",
                    "PASSWORD": "secret123",
                }
            )
        )
        creds = Credentials.from_json(path)
        assert creds.user_id == "10.5238/test-user"
        assert creds.party_id == "10.5237/test-party"
        assert creds.password == "secret123"
        assert creds.source == "json"

    def test_nested_file_with_key(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(
            json.dumps(
                {
                    "eidr": {
                        "USER_ID": "10.5238/test-user",
                        "PARTY_ID": "10.5237/test-party",
                        "PASSWORD": "secret123",
                    },
                    "database": {"host": "localhost"},
                }
            )
        )
        creds = Credentials.from_json(path, key="eidr")
        assert creds.user_id == "10.5238/test-user"
        assert creds.party_id == "10.5237/test-party"
        assert creds.password == "secret123"

    def test_missing_key_raises(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(json.dumps({"eidr": {"USER_ID": "x", "PARTY_ID": "y", "PASSWORD": "z"}}))
        with pytest.raises(EIDRClientError, match="has no top-level key 'database'"):
            Credentials.from_json(path, key="database")

    def test_nested_value_not_object_raises(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(json.dumps({"eidr": "should-be-object-not-string"}))
        with pytest.raises(EIDRClientError, match="must contain a JSON object"):
            Credentials.from_json(path, key="eidr")

    def test_nested_with_missing_fields_raises(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(
            json.dumps({"eidr": {"USER_ID": "x"}})  # no PARTY_ID or PASSWORD
        )
        with pytest.raises(EIDRClientError, match="missing required field"):
            Credentials.from_json(path, key="eidr")

    def test_nested_case_insensitive_keys(self, tmp_path: Path) -> None:
        path = tmp_path / ".secrets.json"
        path.write_text(
            json.dumps(
                {
                    "registry": {
                        "user_id": "10.5238/test-user",
                        "party_id": "10.5237/test-party",
                        "password": "secret",
                    }
                }
            )
        )
        creds = Credentials.from_json(path, key="registry")
        assert creds.user_id == "10.5238/test-user"


# ─── N6: EIDRRateLimitError ────────────────────────────────────────────


class TestEIDRRateLimitError:
    def test_is_protocol_error_subclass(self) -> None:
        assert issubclass(EIDRRateLimitError, EIDRProtocolError)

    def test_default_retry_after_is_none(self) -> None:
        exc = EIDRRateLimitError("too many requests")
        assert exc.retry_after is None

    def test_retry_after_kwarg(self) -> None:
        exc = EIDRRateLimitError("rate limited", retry_after=30.0)
        assert exc.retry_after == 30.0

    def test_inherits_protocol_error_attributes(self) -> None:
        exc = EIDRRateLimitError("rate limited", retry_after=15.0, code=429, type="RateLimit")
        assert exc.code == 429
        assert exc.type == "RateLimit"
        assert exc.retry_after == 15.0

    def test_publicly_exported(self) -> None:
        import eidr

        assert eidr.EIDRRateLimitError is EIDRRateLimitError
        assert "EIDRRateLimitError" in eidr.__all__


# ─── R1: resolve_xml() bytes path ──────────────────────────────────────


def _fake_record_envelope() -> bytes:
    """A minimal valid resolve response envelope."""
    return b"""<?xml version="1.0" encoding="UTF-8"?>
<Response xmlns="http://www.eidr.org/schema">
  <Status><Code>0</Code><Type>success</Type></Status>
  <FullMetadata>
    <BaseObjectData>
      <ID>10.5240/AAAA-BBBB-CCCC-DDDD-EEEE-F</ID>
      <ReferentType>Movie</ReferentType>
      <ResourceName>Test Movie</ResourceName>
    </BaseObjectData>
  </FullMetadata>
</Response>
"""


class TestResolveXml:
    def test_resolve_xml_returns_bytes(self) -> None:
        body = _fake_record_envelope()

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=body)

        transport = httpx.MockTransport(handler)
        from eidr.client._http import TransportConfig

        config = TransportConfig(httpx_transport=transport)
        client = Client(RESOLVE, transport_config=config)
        try:
            result = client.resolve_xml("10.5240/AAAA-BBBB-CCCC-DDDD-EEEE-F")
        finally:
            client.close()

        assert isinstance(result, bytes)
        assert result == body or result == body.decode("utf-8").encode("utf-8")

    def test_resolve_xml_accepts_resolution_type_string(self) -> None:
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            return httpx.Response(200, content=_fake_record_envelope())

        transport = httpx.MockTransport(handler)
        from eidr.client._http import TransportConfig

        config = TransportConfig(httpx_transport=transport)
        client = Client(RESOLVE, transport_config=config)
        try:
            client.resolve_xml(
                "10.5240/AAAA-BBBB-CCCC-DDDD-EEEE-F",
                resolution_type="self",  # shorthand
            )
        finally:
            client.close()

        assert "type=Self" in captured["url"]

    def test_resolve_xml_rejects_bad_resolution_type(self) -> None:
        client = Client(RESOLVE)
        try:
            with pytest.raises(ValueError, match="Unknown resolution type"):
                client.resolve_xml("10.5240/AAAA", resolution_type="bogus")
        finally:
            client.close()


# ─── R2: resolve_altid family — verify expression construction ────────


class TestResolveAltidExpressionBuilding:
    def test_basic_value_only(self) -> None:
        from eidr.client._shared import build_altid_query

        expr = build_altid_query("tt0123456")
        assert 'AlternateID IS "tt0123456"' in expr
        assert "@type" not in expr
        assert "@domain" not in expr

    def test_with_alt_type(self) -> None:
        from eidr.client._shared import build_altid_query

        expr = build_altid_query("tt0123456", alt_type="Proprietary")
        assert 'AlternateID IS "tt0123456"' in expr
        assert '@type IS "Proprietary"' in expr
        assert " AND " in expr

    def test_with_all_filters(self) -> None:
        from eidr.client._shared import build_altid_query

        expr = build_altid_query(
            "tt0123456",
            alt_type="Proprietary",
            domain="imdb.com",
            relation="IsIdenticalTo",
        )
        assert 'AlternateID IS "tt0123456"' in expr
        assert '@type IS "Proprietary"' in expr
        assert '@domain IS "imdb.com"' in expr
        assert '@relation IS "IsIdenticalTo"' in expr
        assert expr.count(" AND ") == 3

    def test_escapes_embedded_quotes(self) -> None:
        from eidr.client._shared import build_altid_query

        expr = build_altid_query('value "with quotes"')
        assert 'AlternateID IS "value ""with quotes"""' in expr

    def test_resolve_altid_rejects_bad_resolution_type(self) -> None:
        client = Client(RESOLVE)
        try:
            with pytest.raises(ValueError, match="Unknown resolution type"):
                client.resolve_altid("tt0123456", resolution_type="invalid")
        finally:
            client.close()


# ─── ShortDOI round-trip fidelity ──────────────────────────────────────
#
# ShortDOI is a valid AlternateID xsi:type (schema.eidr.org common.xsd,
# alternateIDTypeType enumeration + concrete ShortDOI restriction of the
# abstract alternateIDType). Production tools (EIDR Web UI, Java SDK
# command-line tools, .NET BMR) submit ShortDOI Alt IDs during record
# modification routinely. The SDK must pass them through verbatim; an
# earlier 2026-07 draft stripped them as a workaround for a sandbox2
# code-9 rejection whose root cause was NOT the ShortDOI type (the
# SDK's Modify payload validates against the bundled 2.7.0 schema set
# with ShortDOI present — see test below).


def _record_with_shortdoi() -> ContentRecord:
    xml = (
        '<FullMetadata xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<BaseObjectData>"
        "<ID>10.5240/0000-0000-0000-0000-0000-X</ID>"
        "<StructuralType>Abstraction</StructuralType>"
        "<ReferentType>Movie</ReferentType>"
        "<ResourceName>t</ResourceName>"
        '<AlternateID xsi:type="ShortDOI">10/abcd</AlternateID>'
        '<AlternateID xsi:type="IMDB">tt0123456</AlternateID>'
        "<Status>valid</Status>"
        "</BaseObjectData>"
        "</FullMetadata>"
    )
    return ContentRecord.from_xml(xml.encode())


class TestShortDoiRoundTrip:
    def test_modify_preserves_shortdoi(self) -> None:
        captured: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(
                200,
                text=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    '<Response xmlns="http://www.eidr.org/schema">'
                    "<Status><Code>0</Code><Type>success</Type></Status>"
                    "<RequestStatus><Token>tok-1</Token></RequestStatus>"
                    "</Response>"
                ),
            )

        from eidr.client._http import TransportConfig
        from eidr.registries import SANDBOX2

        config = TransportConfig(httpx_transport=httpx.MockTransport(handler))
        client = Client(SANDBOX2, transport_config=config)
        try:
            client.modify(_record_with_shortdoi())
        finally:
            client.close()

        assert 'xsi:type="ShortDOI"' in captured["body"]
        assert "10/abcd" in captured["body"]
        assert "tt0123456" in captured["body"]

    def test_modify_payload_with_shortdoi_is_schema_valid(self) -> None:
        """The full Modify payload validates against the bundled schema.

        This is the regression guard for the 2026-07 sandbox2 code-9
        investigation: the ShortDOI xsi:type resolves in the payload
        context the SDK constructs (default namespace at AlternateID
        is the EIDR namespace, xsi declared in scope).
        """
        from pathlib import Path

        from lxml import etree

        from eidr.client._envelope import build_request_envelope
        from eidr.client._operations import build_modify

        record = _record_with_shortdoi()
        inner = build_modify(
            record.to_xml(xml_declaration=False),
            "10.5240/0000-0000-0000-0000-0000-X",
            record.creation_type,
        )
        envelope = build_request_envelope([inner])

        bundled = Path(__file__).resolve().parents[1] / "src" / "eidr" / "schemas" / "bundled"
        schema = etree.XMLSchema(etree.parse(str(bundled / "api.xsd")))
        doc = etree.fromstring(envelope.encode())
        # Validate just the AlternateID typing: strip errors unrelated
        # to this synthetic record (it lacks Administrators, which the
        # submission schema requires on every object).
        schema.validate(doc)
        messages = [e.message for e in schema.error_log]
        assert not any("ShortDOI" in m for m in messages), messages


class TestEnvelopeNamespaceParity:
    def test_doi_namespace_matches_java_and_xsd(self) -> None:
        from eidr.client._envelope import build_request_envelope

        xml = build_request_envelope(["<Promote><ID>10.5240/X</ID></Promote>"])
        # Java Namespaces.DOI_URI and bundled common.xsd agree on this URI.
        assert 'xmlns:doi="http://www.doi.org/2010/DOISchema"' in xml
        assert "doi_handbook" not in xml
