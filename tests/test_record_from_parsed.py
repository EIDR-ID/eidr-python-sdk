"""The resolve and immediate-write paths parse a record once (FCR AP-01).

``record_from_parsed`` hands the already-parsed document root to the
codec instead of serializing it to bytes and parsing those again. That is
only safe because, for a document root, the two routes give identical
codec dicts. These tests pin that agreement across every captured
fixture, as ordered JSON, since key order reaches ``to_xml`` and
``to_json`` output. (For an element inside a larger tree the routes do
NOT agree: lxml's serializer reorders the inherited namespace
declarations. That is why the query and graph paths still go through
bytes.)
"""

from __future__ import annotations

import json
import warnings
from pathlib import Path

import pytest
from lxml import etree

from eidr.client._response import extract_record_xml, parse_response
from eidr.client._shared import record_from_parsed
from eidr.codecs.xml import to_codec_dict
from eidr.errors import EIDRClientError, EIDRError
from eidr.models import parse

_FIXTURES = Path(__file__).parent / "fixtures"


def _parseable_fixtures() -> list[Path]:
    paths = []
    for path in sorted(_FIXTURES.rglob("*.xml")):
        try:
            etree.fromstring(path.read_bytes())
        except etree.XMLSyntaxError:
            continue
        paths.append(path)
    return paths


@pytest.mark.parametrize("path", _parseable_fixtures(), ids=lambda p: p.name)
@pytest.mark.parametrize("hints", [True, False])
def test_document_root_element_equals_bytes_hop(path: Path, hints: bool) -> None:
    root = etree.fromstring(path.read_bytes())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        via_bytes = to_codec_dict(
            etree.tostring(root, xml_declaration=True, encoding="UTF-8"),
            use_bundled_hints=hints,
        )
        via_element = to_codec_dict(root, use_bundled_hints=hints)
    assert json.dumps(via_element) == json.dumps(via_bytes)


def _record_responses() -> list[Path]:
    """Every fixture ``parse_response`` reads as a ``"record"`` response."""
    paths = []
    for path in _parseable_fixtures():
        try:
            parsed = parse_response(path.read_text(encoding="utf-8"), operation="probe")
        except EIDRError:
            continue
        if parsed.kind == "record":
            paths.append(path)
    return paths


@pytest.mark.parametrize("path", _record_responses(), ids=lambda p: p.name)
def test_record_from_parsed_matches_the_old_route(path: Path) -> None:
    parsed = parse_response(path.read_text(encoding="utf-8"), operation="test")
    try:
        old = parse(extract_record_xml(parsed))
    except EIDRClientError as exc:
        # A root parse() does not dispatch (for example SystemStatus):
        # the new route must refuse it the same way.
        with pytest.raises(type(exc)):
            record_from_parsed(parsed)
        return
    new = record_from_parsed(parsed)
    assert type(new) is type(old)
    assert json.dumps(new.data) == json.dumps(old.data)


def test_refuses_a_non_record_response() -> None:
    body = (_FIXTURES / "status_by_token.xml").read_text(encoding="utf-8")
    parsed = parse_response(body, operation="test")
    assert parsed.kind != "record"
    with pytest.raises(ValueError, match="expects a record response"):
        record_from_parsed(parsed)
