"""Strict MDDF JSON: ``eidr.codecs.mddf`` and the records' ``to_mddf_*``.

Three kinds of evidence:

* eidr-core's conformance corpus (``tests/fixtures/mddf/``, copied from
  eidr-core 0.97.0, ``specs/mddf_json/`` at ``27742a7``) through the SDK's
  functions, compared byte for byte with the expected JSON;
* cross-path: on every registry record captured in
  ``tests/fixtures/baseline_XML_*.xml`` and the alternate-ID views, the
  record method equals the module function on the original XML, and both
  equal the vendored converter called directly;
* round trips at the JSON level (promised) and the record level (tested on
  the captured records only; not promised, see STABILITY.md).
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path
from typing import Any

import pytest
from lxml import etree

from eidr._core import mddf_json as engine
from eidr.codecs import mddf
from eidr.errors import EIDRClientError, EIDRCodecError
from eidr.models import AlternateIDList, LinkedAlternateIDList
from eidr.models.content import ContentRecord
from eidr.models.party import PartyRecord

FIXTURES = Path(__file__).parent / "fixtures"
CORPUS = FIXTURES / "mddf"
MANIFEST = json.loads((CORPUS / "cases-v9.json").read_text(encoding="utf-8"))
CASES = [c for c in MANIFEST["cases"] if "schema" not in c]


def _expected(name: str) -> str:
    return (CORPUS / name).read_text(encoding="utf-8").replace("\r\n", "\n")


def _xml(case: dict[str, Any]) -> bytes:
    return (CORPUS / f"{case['id']}.xml").read_bytes()


def _captured_records() -> list[bytes]:
    out: list[bytes] = []
    for f in sorted(FIXTURES.glob("baseline_XML_*.xml")):
        out.extend(etree.tostring(child) for child in etree.parse(str(f)).getroot())
    return out


RECORDS = _captured_records()


def test_spec_version_is_the_vendored_converters() -> None:
    assert mddf.SPEC_VERSION == engine.SPEC_VERSION == MANIFEST["version"] == "1.1.0"


# ─── the conformance corpus ─────────────────────────────────────────────────


@pytest.mark.parametrize("case", [c for c in CASES if "standalone" in c], ids=lambda c: c["id"])
def test_corpus_standalone(case: dict[str, Any]) -> None:
    got = mddf.xml_to_mddf_json(_xml(case), strict=True) + "\n"
    assert got == _expected(case["standalone"])


@pytest.mark.parametrize("case", [c for c in CASES if "api" in c], ids=lambda c: c["id"])
def test_corpus_api_profile(case: dict[str, Any]) -> None:
    got = (
        mddf.xml_to_mddf_json(_xml(case), profile="api", embed=case.get("embed", ()), strict=True)
        + "\n"
    )
    assert got == _expected(case["api"])


def test_mixed_content_is_refused_in_both_profiles() -> None:
    xml = (CORPUS / "mixed-content.xml").read_bytes()
    for profile in ("standalone", "api"):
        with pytest.raises(EIDRCodecError, match="MDDF JSON") as ei:
            mddf.xml_to_mddf_dict(xml, profile=profile)  # type: ignore[arg-type]
        assert isinstance(ei.value.original, engine.MddfJsonError)


# ─── input policy and errors ────────────────────────────────────────────────


def test_a_doctype_is_refused_by_the_sdk_parser() -> None:
    hostile = (
        b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e "boom">]>'
        b'<Party xmlns="http://www.eidr.org/schema"><ID>&e;</ID></Party>'
    )
    with pytest.raises(EIDRCodecError, match="DOCTYPE"):
        mddf.xml_to_mddf_dict(hostile)


def test_malformed_xml_is_a_codec_error() -> None:
    with pytest.raises(EIDRCodecError):
        mddf.xml_to_mddf_json(b"<FullMetadata")


def test_embed_needs_the_api_profile() -> None:
    xml = (CORPUS / "api-embed.xml").read_bytes()
    with pytest.raises(EIDRCodecError, match="embed"):
        mddf.xml_to_mddf_dict(xml, embed=["Digital"])


def test_embed_accepts_a_bare_eidr_name() -> None:
    xml = (CORPUS / "api-embed.xml").read_bytes()
    bare = mddf.xml_to_mddf_dict(xml, profile="api", embed=["Digital"])
    qualified = mddf.xml_to_mddf_dict(
        xml, profile="api", embed=["{http://www.eidr.org/schema}Digital"]
    )
    assert bare == qualified


def test_reading_back_the_api_profile_needs_root() -> None:
    with pytest.raises(EIDRCodecError, match="root"):
        mddf.mddf_json_to_xml({"ID": "10.5237/0000-ANON"}, profile="api")


def test_invalid_json_is_a_codec_error() -> None:
    with pytest.raises(EIDRCodecError, match="not valid JSON"):
        mddf.mddf_json_to_xml("{not json")
    with pytest.raises(EIDRCodecError, match="must be an object"):
        mddf.mddf_json_to_xml("[1, 2]")


def test_json_options() -> None:
    xml = (CORPUS / "registry-party-anonymous.xml").read_bytes()
    compact = mddf.xml_to_mddf_json(xml, indent=None)
    assert "\n" not in compact
    assert json.loads(compact) == mddf.xml_to_mddf_dict(xml)


# ─── cross-path: records, module, and converter agree ──────────────────────


@pytest.mark.parametrize("profile", ["standalone", "api"])
def test_records_module_and_converter_agree_on_captured_records(profile: str) -> None:
    assert len(RECORDS) >= 90
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # every captured record is in the schema
        for xml in RECORDS:
            direct = engine.xml_to_json(xml, profile=profile)  # type: ignore[arg-type]
            assert mddf.xml_to_mddf_dict(xml, profile=profile) == direct  # type: ignore[arg-type]
            record = ContentRecord.from_xml(xml)
            assert record.to_mddf_dict(profile=profile) == direct  # type: ignore[arg-type]


def test_alternate_id_views_agree() -> None:
    for cls, name in (
        (AlternateIDList, "view_alternate_ids.xml"),
        (LinkedAlternateIDList, "view_linked_alternate_ids.xml"),
    ):
        xml = (FIXTURES / name).read_bytes()
        view = cls.from_xml(xml)
        assert view.to_mddf_dict() == engine.xml_to_json(xml)


# ─── round trips ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if "standalone" in c and c.get("standalone_fixed_point", True)],
    ids=lambda c: c["id"],
)
def test_standalone_json_is_a_fixed_point(case: dict[str, Any]) -> None:
    first = mddf.xml_to_mddf_dict(_xml(case))
    again = mddf.xml_to_mddf_dict(mddf.mddf_json_to_xml(first))
    assert again == first


def _without_declarations(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_declarations(v) for k, v in value.items() if not k.startswith("_xmlns")}
    if isinstance(value, list):
        return [_without_declarations(v) for v in value]
    return value


def test_captured_records_round_trip_in_both_profiles() -> None:
    """Promised: the JSON is a fixed point, compared as parsed JSON because
    a Manifestation's Digital block comes back with Container and Track
    regrouped, so key order moves. In the API profile it settles within
    three round trips: an element left empty after the first pass (reading
    R-1, ``{}``) is left out by the next, as the converter documents.

    Tested, not promised: from the standalone form, the record that comes
    back is equal to the original, and from the API profile (which omits
    namespace declarations) it is equal apart from where ``xmlns:xsi`` is
    declared, whenever the API JSON settled on the first pass."""
    for xml in RECORDS:
        record = ContentRecord.from_xml(xml)
        root = etree.QName(etree.fromstring(xml)).localname
        text = record.to_mddf_json()
        back = ContentRecord.from_mddf_json(text)
        assert json.loads(back.to_mddf_json()) == json.loads(text)
        assert back == record

        api = json.loads(record.to_mddf_json(profile="api"))
        current, rounds = api, 0
        while True:
            again = ContentRecord.from_mddf_json(current, profile="api", root=root).to_mddf_dict(
                profile="api"
            )
            rounds += 1
            if again == current:
                break
            assert rounds < 3, f"{record.id}: API JSON did not settle in three round trips"
            current = again
        if rounds == 1:
            back_api = ContentRecord.from_mddf_json(api, profile="api", root=root)
            assert _without_declarations(back_api.to_codec_dict()) == _without_declarations(
                record.to_codec_dict()
            )


def test_content_api_profile_needs_root_but_party_does_not() -> None:
    party_xml = (CORPUS / "registry-edit-full.xml").read_bytes()
    record = ContentRecord.from_xml(party_xml)
    api = record.to_mddf_dict(profile="api")
    with pytest.raises(EIDRClientError, match="root="):
        ContentRecord.from_mddf_json(api, profile="api")
    assert ContentRecord.from_mddf_json(api, profile="api", root="FullMetadata") is not None

    anon = PartyRecord.from_xml((CORPUS / "registry-party-anonymous.xml").read_bytes())
    party_api = anon.to_mddf_dict(profile="api")
    back = PartyRecord.from_mddf_json(party_api, profile="api")
    assert back.id == anon.id


def test_to_json_is_unchanged_and_a_different_shape() -> None:
    """The SDK's own encoding keeps md: prefixes and its array rule; the
    strict output does not. Both exist side by side (operator, 2026-12-05)."""
    record = ContentRecord.from_xml((CORPUS / "registry-edit-full.xml").read_bytes())
    sdk = record.to_json()
    strict = record.to_mddf_json()
    assert '"md:DisplayName"' in sdk
    assert sdk != strict
