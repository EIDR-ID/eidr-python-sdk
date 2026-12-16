"""``from_xml`` refuses a root it cannot read (BMR-Review, via eidr-core).

The defect, found on BMR-Review's first live sandbox2 run on
2026-09-13: ``ContentRecord.from_xml()`` accepted their submission
envelope, ``<Message><Operation><FullMetadata>…</Message>``, and
returned a ``ContentRecord`` whose every accessor answered ``None``.
Twelve of their unit tests passed against a stub registry, because the
parse happens in the SDK one line before the stub. The failure surfaced
only on the wire, where ``match()`` re-serialised the original
``<Message>`` root and refused it.

So the SDK was lenient where the write path was strict, and the cost of
the leniency was a silent wrong answer. All four record models had it.

The class of bug matters more than this instance. A record that parses
and then reports nothing is indistinguishable from a record that is
genuinely empty, which is the same shape of failure as the invented
traversal fixture and `set_service_parent` before it: a plausible
result that nothing contradicts.
"""

from __future__ import annotations

import pathlib

import pytest

from eidr.errors import EIDRClientError
from eidr.models.content import ContentRecord
from eidr.models.party import PartyRecord
from eidr.models.service import ServiceRecord
from eidr.models.user import UserRecord

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
NS = 'xmlns="http://www.eidr.org/schema"'

#: The consumer envelope that started this. A request shape, not a
#: registry response, so it is committed with its provenance in the file.
ENVELOPE = (FIXTURES / "consumer_submission_envelope.xml").read_text(encoding="utf-8")

ALL_MODELS = [ContentRecord, PartyRecord, ServiceRecord, UserRecord]


class TestTheEnvelopeIsRefused:
    def test_content_record_refuses_it(self) -> None:
        with pytest.raises(EIDRClientError, match="cannot read a <Message> document"):
            ContentRecord.from_xml(ENVELOPE)

    def test_the_message_names_the_root_and_what_is_accepted(self) -> None:
        with pytest.raises(EIDRClientError) as excinfo:
            ContentRecord.from_xml(ENVELOPE)
        text = str(excinfo.value)
        assert "<Message>" in text
        assert "FullMetadata" in text
        assert "BaseObjectData" in text

    def test_the_message_explains_what_to_do_about_an_envelope(self) -> None:
        # The caller's next action is to pass the record from inside it,
        # so the error says that rather than only listing roots.
        with pytest.raises(EIDRClientError, match="from inside it"):
            ContentRecord.from_xml(ENVELOPE)

    @pytest.mark.parametrize("model", ALL_MODELS)
    def test_every_record_model_refuses_it(self, model: type) -> None:
        with pytest.raises(EIDRClientError, match="cannot read"):
            model.from_xml(ENVELOPE)


class TestWhyRefusingRatherThanUnwrapping:
    def test_the_envelope_carries_two_candidate_record_roots(self) -> None:
        """The justification, asserted rather than argued.

        One ``<Operation>`` holds both a ``<FullMetadata>`` and a
        ``<SelfDefinedMetadata>``. An unwrapping ``from_xml`` would have
        to pick one silently, which replaces a silent empty record with
        a silent wrong record. BMR-Review's driver picks FullMetadata
        because that is what their shim sent the registry — a consumer
        policy the SDK has no basis to choose.
        """
        assert ENVELOPE.count("<FullMetadata>") == 1
        assert ENVELOPE.count("<SelfDefinedMetadata>") == 1

    def test_unwrapping_the_envelope_yourself_works(self) -> None:
        # What the caller is told to do, shown to work. lxml carries the
        # in-scope namespace map with the extracted element.
        from lxml import etree

        root = etree.fromstring(ENVELOPE.encode("utf-8"))
        record_el = root.find(".//{http://www.eidr.org/schema}FullMetadata")
        assert record_el is not None
        record = ContentRecord.from_xml(etree.tostring(record_el))
        assert record.referent_type == "Movie"
        assert record.resource_name == "The Film"


class TestReadableRootsStillRead:
    """The guard must not narrow what legitimately worked."""

    @pytest.mark.parametrize(
        "root",
        [
            "FullMetadata",
            "SelfDefinedMetadata",
            "SimpleMetadata",
            "ProvenanceMetadata",
            "InheritedMetadata",
            "BaseObjectData",
        ],
    )
    def test_content_roots(self, root: str) -> None:
        body = (
            f"<{root} {NS}><BaseObjectData>"
            "<ReferentType>Movie</ReferentType>"
            f"</BaseObjectData></{root}>"
        )
        assert isinstance(ContentRecord.from_xml(body), ContentRecord)

    def test_a_bare_base_object_data_still_reads_its_fields(self) -> None:
        # The modification-base shape: no outer wrapper at all.
        body = f"<BaseObjectData {NS}><ReferentType>Movie</ReferentType></BaseObjectData>"
        assert ContentRecord.from_xml(body).referent_type == "Movie"

    @pytest.mark.parametrize(
        ("model", "root"),
        [
            (PartyRecord, "Party"),
            (ServiceRecord, "Service"),
            (UserRecord, "User"),
            (UserRecord, "CreateUser"),
        ],
    )
    def test_sibling_roots(self, model: type, root: str) -> None:
        assert isinstance(model.from_xml(f"<{root} {NS}/>"), model)

    def test_the_readable_set_is_wider_than_the_writable_set(self) -> None:
        """Deliberately, and this records why the two differ.

        ``SimpleMetadata`` and ``InheritedMetadata`` are readable views
        that are not valid submissions, so ``from_xml`` accepting more
        than ``match()`` does is correct. The defect was never that the
        sets differ — it was that the read set was unbounded.
        """
        from eidr.models.content import _READABLE_ROOTS

        assert {"SimpleMetadata", "InheritedMetadata"} <= _READABLE_ROOTS

        # The write path's set, from the error it raises.
        client_writable = {
            "FullMetadata",
            "SelfDefinedMetadata",
            "ProvenanceMetadata",
            "BaseObjectData",
        }
        assert client_writable < _READABLE_ROOTS


class TestOtherUnreadableRoots:
    @pytest.mark.parametrize(
        "root",
        [
            "Response",  # a registry response envelope
            "Request",  # a registry request envelope
            "QueryResults",  # the inside of a query response
            "AlternateIDs",  # a real record shape, but not a ContentRecord
            "kernelMetadata",  # likewise
            "Party",  # right family, wrong model
        ],
    )
    def test_content_record_refuses_them(self, root: str) -> None:
        with pytest.raises(EIDRClientError, match="cannot read"):
            ContentRecord.from_xml(f"<{root} {NS}/>")

    def test_a_response_envelope_is_refused_not_silently_emptied(self) -> None:
        # The commonest way to hold the wrong thing: a whole resolve
        # response rather than the record inside it.
        body = (
            f"<Response {NS}><Status><Code>0</Code><Type>success</Type></Status>"
            "<FullMetadata><BaseObjectData><ReferentType>Movie</ReferentType>"
            "</BaseObjectData></FullMetadata></Response>"
        )
        with pytest.raises(EIDRClientError, match="cannot read a <Response> document"):
            ContentRecord.from_xml(body)


class TestMalformedInput:
    @pytest.mark.parametrize("model", ALL_MODELS)
    def test_broken_xml_is_a_clear_error_not_a_traceback(self, model: type) -> None:
        with pytest.raises(EIDRClientError, match="malformed XML"):
            model.from_xml("<FullMetadata><oops>")

    def test_empty_input_is_refused(self) -> None:
        with pytest.raises(EIDRClientError, match="malformed XML"):
            ContentRecord.from_xml(b"")

    def test_bytes_and_text_behave_the_same(self) -> None:
        with pytest.raises(EIDRClientError, match="cannot read"):
            ContentRecord.from_xml(ENVELOPE.encode("utf-8"))


class TestFromCodecDictKeepsItsTolerance:
    """The guard is on ``from_xml`` only, and deliberately so.

    A codec dict can legitimately arrive already unwrapped — that is
    what each model's ``_root_value`` tolerance is for — and a dict
    carries no record of which wrapper it came from. Only ``from_xml``
    knows the root element name it just read.
    """

    def test_an_unwrapped_dict_still_constructs(self) -> None:
        record = ContentRecord.from_codec_dict({"BaseObjectData": {"ReferentType": "Movie"}})
        assert record.referent_type == "Movie"

    def test_a_wrapped_dict_still_constructs(self) -> None:
        record = ContentRecord.from_codec_dict(
            {"FullMetadata": {"BaseObjectData": {"ReferentType": "Movie"}}}
        )
        assert record.referent_type == "Movie"


class TestParsedOnce:
    """FCR BP-01: the guard's parsed root goes to the codec.

    Before, ``require_known_root`` parsed the document only to read its
    root name and threw the tree away, and the codec parsed the same
    bytes again. The codec dict must be the same either way, because the
    returned root has no parent and carries exactly the bytes' namespace
    declarations.
    """

    @staticmethod
    def _record() -> bytes:
        # The corpus file wraps the record in <EIDRToolResults>; the
        # record element serialized alone is what from_xml is given.
        from lxml import etree

        wrapped = etree.fromstring((FIXTURES / "random_full.xml").read_bytes())
        return etree.tostring(wrapped[0])

    def test_one_parse_per_from_xml(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import eidr.codecs._parser as parser_mod
        import eidr.codecs.xml as xml_mod

        calls: list[bytes] = []
        real = parser_mod.parse_untrusted

        def counting(raw: bytes) -> object:
            calls.append(raw)
            return real(raw)

        monkeypatch.setattr(parser_mod, "parse_untrusted", counting)
        monkeypatch.setattr(xml_mod, "parse_untrusted", counting)
        ContentRecord.from_xml(self._record())
        assert len(calls) == 1

    def test_same_codec_dict_as_the_bytes_path(self) -> None:
        from eidr.codecs.xml import to_codec_dict

        body = self._record()
        assert ContentRecord.from_xml(body).data == to_codec_dict(body)
