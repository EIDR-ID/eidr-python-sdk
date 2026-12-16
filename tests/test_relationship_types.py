"""``RelationshipType`` must equal the schema's ``targetRelationshipType``.

Verified on sandbox2 (2026-09-10): ``AdjunctRelationship`` and
``LanguageRelationship`` — the pre-1.2.0 values — are rejected with
code 9 ``syntax error``, and ``SupplementalRelationship``, which the SDK
did not offer, is accepted. The bundled XSDs are the authority; this
test derives the expected values from them so the enum and the
info-element table cannot drift from the schema again.
"""

from __future__ import annotations

from pathlib import Path

from lxml import etree

from eidr.client import RelationshipType
from eidr.client._operations import _INFO_TAG_FOR_TYPE, build_add_relationship

XS = {"xs": "http://www.w3.org/2001/XMLSchema"}
BUNDLED = Path(__file__).resolve().parents[1] / "src" / "eidr" / "schemas" / "bundled"


def _schema_relationship_values() -> set[str]:
    tree = etree.parse(str(BUNDLED / "eidr-base.xsd"))
    (simple,) = tree.xpath('//xs:simpleType[@name="targetRelationshipType"]', namespaces=XS)
    return {el.get("value") for el in simple.xpath(".//xs:enumeration", namespaces=XS)}


def _schema_info_elements() -> set[str]:
    tree = etree.parse(str(BUNDLED / "api.xsd"))
    (complex_,) = tree.xpath('//xs:complexType[@name="addRelationshipType"]', namespaces=XS)
    return {el.get("name") for el in complex_.xpath(".//xs:choice/xs:element", namespaces=XS)}


def test_enum_values_equal_the_schema_enumeration() -> None:
    assert {m.value for m in RelationshipType} == _schema_relationship_values()


def test_info_tags_equal_the_schema_choice() -> None:
    assert set(_INFO_TAG_FOR_TYPE.values()) == _schema_info_elements()
    assert set(_INFO_TAG_FOR_TYPE) == set(RelationshipType)


def test_supplemental_builds_the_schema_shape() -> None:
    info = (
        "<SupplementalContentInfo><ID>10.5240/0000-02ED-1DCE-6AAF-99F7-M</ID>"
        "<SupplementalContentClass>Featurette</SupplementalContentClass>"
        "</SupplementalContentInfo>"
    )
    xml = build_add_relationship(
        "10.5240/7791-8534-2C23-9030-8610-5", RelationshipType.ADJUNCT, info
    )
    assert xml.startswith('<AddRelationship type="SupplementalRelationship">')
    assert "<SupplementalContentClass>Featurette</SupplementalContentClass>" in xml


def test_rejected_values_are_gone() -> None:
    assert not hasattr(RelationshipType, "LANGUAGE")
    for bad in ("AdjunctRelationship", "LanguageRelationship"):
        try:
            RelationshipType(bad)
        except ValueError:
            continue
        raise AssertionError(f"{bad} must not be a RelationshipType value")
