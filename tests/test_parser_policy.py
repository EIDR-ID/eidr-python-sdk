"""The pinned XML parser policy (FCR CR-19).

lxml's ``resolve_entities=False`` does not raise on an entity it was told
not to resolve: it keeps an entity node that the codec skips, so the text
disappears. These tests pin the policy that replaces it: a document with
a DOCTYPE is refused at every parse site the SDK owns, and ordinary
documents (including predefined entities and character references) are
read exactly as before.
"""

from __future__ import annotations

import threading

import pytest
from lxml import etree

from eidr.codecs._parser import _parser, parse_untrusted
from eidr.codecs.xml import parse_xml, to_codec_dict
from eidr.errors import EIDRClientError, EIDRCodecError
from eidr.mirror import parse_txns
from eidr.models import ContentRecord, PartyRecord

_ENTITY_DOC = b'<!DOCTYPE R [<!ENTITY e "hidden">]><R>&e;</R>'
_BARE_DOCTYPE = b"<!DOCTYPE R><R>text</R>"


class TestRefusesDoctype:
    @pytest.mark.parametrize("doc", [_ENTITY_DOC, _BARE_DOCTYPE])
    def test_parse_untrusted(self, doc: bytes) -> None:
        with pytest.raises(EIDRCodecError, match="DOCTYPE"):
            parse_untrusted(doc)

    def test_parse_xml_bytes_and_text(self) -> None:
        with pytest.raises(EIDRCodecError, match="DOCTYPE"):
            parse_xml(_ENTITY_DOC)
        with pytest.raises(EIDRCodecError, match="DOCTYPE"):
            parse_xml(_ENTITY_DOC.decode("utf-8"))

    def test_to_codec_dict_does_not_drop_entity_text(self) -> None:
        # The silent failure this guards against: {'R': None} with the
        # entity's text gone.
        with pytest.raises(EIDRCodecError):
            to_codec_dict(_ENTITY_DOC)

    @pytest.mark.parametrize("model", [ContentRecord, PartyRecord])
    def test_from_xml_keeps_its_error_type(self, model: type) -> None:
        doc = b'<!DOCTYPE FullMetadata [<!ENTITY e "x">]><FullMetadata>&e;</FullMetadata>'
        with pytest.raises(EIDRClientError, match="refused the document"):
            model.from_xml(doc)

    def test_mirror_feed(self) -> None:
        with pytest.raises(EIDRCodecError, match="DOCTYPE"):
            parse_txns(b'<!DOCTYPE txns [<!ENTITY e "x">]><txns>&e;</txns>')


class TestOrdinaryDocumentsUnchanged:
    def test_predefined_entities_and_char_refs(self) -> None:
        root = parse_untrusted(b"<R a='&lt;'>&amp;&#65;</R>")
        assert root.text == "&A"
        assert root.get("a") == "<"

    def test_malformed_raises_syntax_error_for_the_caller_to_wrap(self) -> None:
        with pytest.raises(etree.XMLSyntaxError):
            parse_untrusted(b"<R>")

    def test_undeclared_entity_is_malformed(self) -> None:
        with pytest.raises(etree.XMLSyntaxError):
            parse_untrusted(b"<R>&nope;</R>")


def test_one_parser_per_thread() -> None:
    """lxml parsers are not thread-safe; each thread gets its own."""
    seen: list[etree.XMLParser] = []

    def grab() -> None:
        seen.append(_parser())

    worker = threading.Thread(target=grab)
    worker.start()
    worker.join()
    assert _parser() is _parser()
    assert seen[0] is not _parser()
