"""Tests for eidr.mirror: pull-mirror feed parsing, registry dump
reading, and the mirror feed clients.

The feed fixtures are drawn from the EIDR pull-mirror documentation's
own examples (asset, Party, and Video Service transactions).
"""

from __future__ import annotations

import asyncio
import gzip
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eidr.client._http import TransportConfig
from eidr.errors import (
    EIDRAuthenticationError,
    EIDRClientError,
    EIDRCodecError,
    EIDRRegistryError,
)
from eidr.mirror import (
    AsyncMirrorClient,
    DumpKind,
    DumpRecord,
    MirrorAction,
    MirrorClient,
    MirrorStream,
    _parse_active,
    iter_dump_records,
    parse_txns,
)

FIXTURES = Path(__file__).parent / "fixtures"
EIDR_NS = "http://www.eidr.org/schema"

# ─── fixtures ───────────────────────────────────────────────────────────

ASSET_TXN = (
    '<txn id="7709819" reg="default" time="2015-05-19T20:15:01.303Z" '
    'name="register"><do id="10.5240/04E5-6AE1-6580-D559-0D52-A" '
    'type="CreateEdit"><att name="status" value="valid"/>'
    '<el id="ProvenanceMetadata"><data>'
    f'<ProvenanceMetadata xmlns="{EIDR_NS}">'
    "<ID>10.5240/04E5-6AE1-6580-D559-0D52-A</ID>"
    "<IssueNumber>1</IssueNumber><Status>valid</Status>"
    "</ProvenanceMetadata></data></el>"
    '<el id="FullMetadata"><data>'
    f'<FullMetadata xmlns="{EIDR_NS}" '
    'xmlns:md="http://www.movielabs.com/schema/md/v2.1/md" '
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "<BaseObjectData><ID>10.5240/04E5-6AE1-6580-D559-0D52-A</ID>"
    "<StructuralType>Performance</StructuralType><Mode>AudioVisual</Mode>"
    "<ReferentType>Movie</ReferentType>"
    '<ResourceName lang="en" titleClass="release">The King of Fighters'
    "</ResourceName>"
    '<AlternateID domain="NBCUNI.COM/VERSIONID" xsi:type="Proprietary">'
    "164566</AlternateID><Status>valid</Status></BaseObjectData>"
    "</FullMetadata></data></el></do></txn>"
)

# The contact is a placeholder.
PARTY_TXN = (
    '<txn id="7695381" reg="party" time="2015-04-30T12:35:25.531Z" '
    'name="reregister"><do id="10.5237/C5C0-F4BC" type="party">'
    '<att name="partyAccountName" value="C5C0-F4BC"/>'
    '<att name="partyName.displayName" value="Paramount Pictures Corporation"/>'
    '<att name="allowedRoles" '
    'value="AssociatedOrg,Registrant,MetadataAuthority,AltIDWriter"/>'
    '<att name="active" value="1"/>'
    '<att name="contactInfo.primaryEmail" value="Lee_Example@party.example"/>'
    '<att name="contactInfo.name" value="Lee Example"/></do></txn>'
)

SERVICE_TXN = (
    '<txn id="7676043" reg="network" time="2015-03-29T01:15:39.909Z" '
    'name="reregister"><do id="10.5239/FE99-4529" type="service">'
    '<att name="otherAffiliates" value="10.5239/46BA-7897"/>'
    '<att name="name.displayName" value="KGPX HDTV"/>'
    '<att name="primaryAudioLanguage" value="en"/>'
    '<att name="active" value="1"/>'
    '<att name="alternateNames" value="KGPX-DT"/>'
    '<att name="alternateNames" value="KGPX HD"/>'
    '<att name="deliveryModel" value="Linear"/>'
    '<att name="format" value="HD"/>'
    '<att name="parent" value="10.5239/F403-F10D"/></do></txn>'
)

ALIAS_TXN = (
    '<txn id="7700000" reg="default" time="2020-01-01T00:00:00.000Z" '
    'name="reregister"><do id="10.5240/9F00-0000-0000-0000-0000-A" '
    'type="Alias"><att name="status" value="alias"/>'
    '<att name="alias" value="10.5240/04E5-6AE1-6580-D559-0D52-A"/></do></txn>'
)


def feed(*txns: str, start: int = 1, count: int = 1, last: int = 7709822) -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<txns start="{start}" count="{count}" last="{last}">' + "".join(txns) + "</txns>"
    )


# ─── feed parsing ───────────────────────────────────────────────────────


class TestParseTxns:
    def test_envelope_attributes(self) -> None:
        batch = parse_txns(feed(ASSET_TXN, start=7709819, count=1))
        assert batch.start == 7709819
        assert batch.count == 1
        assert batch.last == 7709822

    def test_asset_transaction_fields(self) -> None:
        batch = parse_txns(feed(ASSET_TXN))
        txn = batch.transactions[0]
        assert txn.txn_id == 7709819
        assert txn.stream is MirrorStream.ASSET
        assert txn.action is MirrorAction.REGISTER
        assert txn.object_id == "10.5240/04E5-6AE1-6580-D559-0D52-A"
        assert txn.object_type == "CreateEdit"
        assert txn.time.year == 2015
        assert txn.att("status") == "valid"

    def test_asset_record_access_modes(self) -> None:
        txn = parse_txns(feed(ASSET_TXN)).transactions[0]
        # XML bytes: self-contained with namespace declarations.
        raw = txn.xml("FullMetadata")
        assert raw is not None
        assert b"FullMetadata" in raw
        assert EIDR_NS.encode() in raw
        # Typed record.
        rec = txn.full_metadata
        assert rec is not None
        assert rec.resource_name == "The King of Fighters"
        assert rec.id == "10.5240/04E5-6AE1-6580-D559-0D52-A"
        # Alt ID typing survives the feed round-trip.
        alt = rec.base["AlternateID"]
        entries = alt if isinstance(alt, list) else [alt]
        assert entries[0]["_xsi:type"] == "Proprietary"
        assert entries[0]["_domain"] == "NBCUNI.COM/VERSIONID"
        # JSON mode.
        js = txn.json("FullMetadata")
        assert js is not None and '"FullMetadata"' in js
        # Provenance present; SelfDefined absent in this fixture.
        assert txn.provenance is not None
        assert txn.self_defined is None
        assert txn.xml("SelfDefinedMetadata") is None
        assert txn.json("SelfDefinedMetadata") is None

    def test_party_summary(self) -> None:
        txn = parse_txns(feed(PARTY_TXN)).transactions[0]
        assert txn.stream is MirrorStream.PARTY
        summary = txn.party_summary()
        assert summary.party_id == "10.5237/C5C0-F4BC"
        assert summary.account_name == "C5C0-F4BC"
        assert summary.display_name == "Paramount Pictures Corporation"
        # Comma-separated list in a single att.
        assert summary.allowed_roles == (
            "AssociatedOrg",
            "Registrant",
            "MetadataAuthority",
            "AltIDWriter",
        )
        assert summary.active is True
        assert summary.contact_name == "Lee Example"
        assert summary.contact_email == "Lee_Example@party.example"
        assert summary.alias_target is None

    def test_service_summary(self) -> None:
        txn = parse_txns(feed(SERVICE_TXN)).transactions[0]
        assert txn.stream is MirrorStream.SERVICE
        summary = txn.service_summary()
        assert summary.service_id == "10.5239/FE99-4529"
        assert summary.display_name == "KGPX HDTV"
        # One value per att, accumulated in feed order.
        assert summary.alternate_names == ("KGPX-DT", "KGPX HD")
        assert summary.delivery_model == "Linear"
        assert summary.format == "HD"
        assert summary.parent == "10.5239/F403-F10D"
        assert summary.other_affiliates == ("10.5239/46BA-7897",)
        assert summary.active is True

    def test_summary_wrong_stream_raises(self) -> None:
        asset = parse_txns(feed(ASSET_TXN)).transactions[0]
        with pytest.raises(EIDRClientError):
            asset.party_summary()
        with pytest.raises(EIDRClientError):
            asset.service_summary()

    def test_alias_transaction(self) -> None:
        txn = parse_txns(feed(ALIAS_TXN)).transactions[0]
        assert txn.is_alias
        assert txn.alias_target == "10.5240/04E5-6AE1-6580-D559-0D52-A"
        assert txn.object_type == "Alias"
        # No element payloads on att-encoded aliases.
        assert txn.full_metadata is None

    def test_gzip_autodetect(self) -> None:
        raw = feed(ASSET_TXN).encode("utf-8")
        batch = parse_txns(gzip.compress(raw))
        assert batch.transactions[0].txn_id == 7709819

    def test_malformed_xml_raises(self) -> None:
        with pytest.raises(EIDRCodecError):
            parse_txns(b"<txns><txn broken")

    def test_wrong_root_raises(self) -> None:
        with pytest.raises(EIDRCodecError):
            parse_txns(b"<NotTxns/>")

    def test_unknown_stream_raises(self) -> None:
        bad = feed(
            '<txn id="1" reg="bogus" time="2020-01-01T00:00:00.000Z" '
            'name="register"><do id="10.5240/X" type="Y"/></txn>'
        )
        with pytest.raises(EIDRCodecError):
            parse_txns(bad)

    def test_next_start_and_has_more(self) -> None:
        batch = parse_txns(feed(ASSET_TXN, ALIAS_TXN, last=7800000))
        # next_start is max txn id + 1, robust to feed ordering.
        assert batch.next_start == 7709820
        assert batch.has_more is True
        drained = parse_txns(feed(ASSET_TXN, last=7709819))
        assert drained.has_more is False

    # FCR CR-12: every malformed-body case is an EIDRCodecError, never a
    # bare ValueError, EOFError or zlib.error from the layer below.
    @pytest.mark.parametrize(
        "body",
        [
            b'<txns start="x" count="1" last="1"/>',
            b'<txns start="1" count="many" last="1"/>',
            b'<txns start="1" count="1" last=""/>',
        ],
    )
    def test_non_numeric_envelope_attribute_raises(self, body: bytes) -> None:
        with pytest.raises(EIDRCodecError, match="non-numeric"):
            parse_txns(body)

    @pytest.mark.parametrize(
        "body",
        [
            b"\x1f\x8bgarbage",  # EOFError from gzip
            gzip.compress(b"<txns/>")[:-5],  # truncated: EOFError
            b"\x1f\x8b\x08\x00" + b"\x00" * 6 + b"\xff\xff\xff",  # zlib.error
        ],
    )
    def test_bad_gzip_raises_codec_error(self, body: bytes) -> None:
        with pytest.raises(EIDRCodecError, match="not valid gzip"):
            parse_txns(body)

    def test_txn_without_id_raises(self) -> None:
        # It used to become id 0, below every cursor (FCR CR-10).
        bad = feed(
            '<txn reg="default" time="2020-01-01T00:00:00.000Z" '
            'name="register"><do id="10.5240/X" type="Y"/></txn>'
        )
        with pytest.raises(EIDRCodecError, match="no 'id' attribute"):
            parse_txns(bad)

    def test_txn_non_numeric_id_raises(self) -> None:
        bad = feed(
            '<txn id="seven" reg="default" time="2020-01-01T00:00:00.000Z" '
            'name="register"><do id="10.5240/X" type="Y"/></txn>'
        )
        with pytest.raises(EIDRCodecError, match="non-numeric 'id'"):
            parse_txns(bad)

    # FCR CR-14: each malformed-transaction branch, one row each.
    @pytest.mark.parametrize(
        ("txn", "message"),
        [
            (
                '<txn id="1" reg="default" time="2020-01-01T00:00:00.000Z" '
                'name="bogus"><do id="10.5240/X" type="Y"/></txn>',
                "action",
            ),
            (
                '<txn id="1" reg="default" time="2020-01-01T00:00:00.000Z" name="register"/>',
                "no <do> element",
            ),
            (
                '<txn id="1" reg="default" time="yesterday" '
                'name="register"><do id="10.5240/X" type="Y"/></txn>',
                "unparseable time",
            ),
        ],
    )
    def test_malformed_transaction_raises(self, txn: str, message: str) -> None:
        with pytest.raises(EIDRCodecError, match=message):
            parse_txns(feed(txn))

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None),
            ("1", True),
            (" Yes ", True),
            ("t", True),
            ("0", False),
            ("false", False),
            ("N", False),
            ("maybe", None),
            ("", None),
        ],
    )
    def test_parse_active_table(self, value: str | None, expected: bool | None) -> None:
        assert _parse_active(value) is expected

    def test_empty_batch_next_start(self) -> None:
        batch = parse_txns(feed(start=100, count=50, last=99))
        assert batch.transactions == ()
        assert batch.next_start == 150
        assert batch.has_more is False


# ─── registry dump ──────────────────────────────────────────────────────


@pytest.fixture()
def dump_root(tmp_path: Path) -> Path:
    content = tmp_path / "10.5240" / "04" / "04E5-6AE1-6580-D559-0D52-A"
    content.mkdir(parents=True)
    (content / "Full.xml").write_bytes(
        f'<FullMetadata xmlns="{EIDR_NS}" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<BaseObjectData><ID>10.5240/04E5-6AE1-6580-D559-0D52-A</ID>"
        "<StructuralType>Performance</StructuralType>"
        "<ReferentType>Movie</ReferentType>"
        "<ResourceName>The King of Fighters</ResourceName>"
        '<AlternateID xsi:type="ShortDOI">10/abc</AlternateID>'
        "<Status>valid</Status></BaseObjectData></FullMetadata>".encode()
    )
    (content / "SelfDefined.xml").write_bytes(
        f'<SelfDefinedMetadata xmlns="{EIDR_NS}">'
        "<BaseObjectData><ID>10.5240/04E5-6AE1-6580-D559-0D52-A</ID>"
        "<StructuralType>Performance</StructuralType>"
        "<Status>valid</Status></BaseObjectData></SelfDefinedMetadata>".encode()
    )
    (content / "Provenance.xml").write_bytes(
        f'<ProvenanceMetadata xmlns="{EIDR_NS}">'
        "<ID>10.5240/04E5-6AE1-6580-D559-0D52-A</ID>"
        "<IssueNumber>3</IssueNumber>"
        "<Status>valid</Status></ProvenanceMetadata>".encode()
    )

    aliased = tmp_path / "10.5240" / "9F" / "9F00-0000-0000-0000-0000-A"
    aliased.mkdir(parents=True)
    (aliased / "Alias.xml").write_bytes(
        f'<AliasContinuation xmlns="{EIDR_NS}">'
        "<LastAliased>10.5240/9F00-0000-0000-0000-0000-A</LastAliased>"
        "<TargetOfLastAliased>10.5240/04E5-6AE1-6580-D559-0D52-A"
        "</TargetOfLastAliased></AliasContinuation>".encode()
    )
    (aliased / "Provenance.xml").write_bytes(
        f'<ProvenanceMetadata xmlns="{EIDR_NS}">'
        "<ID>10.5240/9F00-0000-0000-0000-0000-A</ID>"
        "<IssueNumber>2</IssueNumber>"
        "<Status>alias</Status></ProvenanceMetadata>".encode()
    )

    party = tmp_path / "10.5237" / "C5" / "C5C0-F4BC"
    party.mkdir(parents=True)
    (party / "Party.xml").write_bytes(
        f'<Party xmlns="{EIDR_NS}" '
        'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
        "<ID>10.5237/C5C0-F4BC</ID>"
        "<PartyName><md:DisplayName>Paramount Pictures Corporation"
        "</md:DisplayName></PartyName>"
        "<AllowedRoles><Role>Registrant</Role></AllowedRoles></Party>".encode()
    )

    party_alias = tmp_path / "10.5237" / "AA" / "AAAA-BBBB"
    party_alias.mkdir(parents=True)
    (party_alias / "PartyAlias.xml").write_bytes(
        f'<PartyAliasContinuation xmlns="{EIDR_NS}">'
        "<LastAliased>10.5237/AAAA-BBBB</LastAliased>"
        "<TargetOfLastAliased>10.5237/C5C0-F4BC</TargetOfLastAliased>"
        "</PartyAliasContinuation>".encode()
    )

    service = tmp_path / "10.5239" / "FE" / "FE99-4529"
    service.mkdir(parents=True)
    (service / "Service.xml").write_bytes(
        f'<Service xmlns="{EIDR_NS}" '
        'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
        "<ID>10.5239/FE99-4529</ID>"
        "<Name><md:DisplayName>KGPX HDTV</md:DisplayName></Name>"
        "</Service>".encode()
    )
    return tmp_path


class TestDumpIteration:
    def test_iterates_all_kinds_sorted(self, dump_root: Path) -> None:
        records = list(iter_dump_records(dump_root))
        ids = [r.record_id for r in records]
        assert ids == [
            "10.5240/04E5-6AE1-6580-D559-0D52-A",
            "10.5240/9F00-0000-0000-0000-0000-A",
            "10.5237/AAAA-BBBB",
            "10.5237/C5C0-F4BC",
            "10.5239/FE99-4529",
        ]

    def test_kind_filter(self, dump_root: Path) -> None:
        parties = list(iter_dump_records(dump_root, kinds=[DumpKind.PARTY]))
        assert len(parties) == 2
        assert all(r.kind is DumpKind.PARTY for r in parties)

    def test_missing_root_raises(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError):
            list(iter_dump_records(tmp_path / "nope"))

    def test_no_prefix_dirs_raises(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError):
            list(iter_dump_records(tmp_path))

    def test_single_prefix_directory(self, dump_root: Path) -> None:
        # Point at a single <prefix> dir instead of the dump root.
        parties = list(iter_dump_records(dump_root / "10.5237"))
        assert len(parties) == 2
        assert all(r.kind is DumpKind.PARTY for r in parties)

        services = list(iter_dump_records(dump_root / "10.5239"))
        assert all(r.kind is DumpKind.SERVICE for r in services)

    def test_single_prefix_excluded_by_kinds_raises(self, dump_root: Path) -> None:
        with pytest.raises(EIDRClientError):
            list(iter_dump_records(dump_root / "10.5237", kinds=[DumpKind.CONTENT]))


class TestDumpRecordAccess:
    def _content(self, dump_root: Path):
        return next(
            r for r in iter_dump_records(dump_root, kinds=[DumpKind.CONTENT]) if not r.is_alias
        )

    def test_content_access_modes(self, dump_root: Path) -> None:
        rec = self._content(dump_root)
        assert rec.available() == ("Full.xml", "SelfDefined.xml", "Provenance.xml")
        # XML mode.
        raw = rec.xml("Full.xml")
        assert raw is not None and b"FullMetadata" in raw
        # Typed mode; ShortDOI preserved verbatim.
        full = rec.full_metadata
        assert full is not None
        assert full.resource_name == "The King of Fighters"
        alt = full.base["AlternateID"]
        entries = alt if isinstance(alt, list) else [alt]
        assert entries[0]["_xsi:type"] == "ShortDOI"
        assert rec.self_defined is not None
        assert rec.provenance is not None
        # JSON mode.
        js = rec.json("Full.xml")
        assert js is not None and '"FullMetadata"' in js

    def test_content_alias_continuation(self, dump_root: Path) -> None:
        aliased = next(
            r for r in iter_dump_records(dump_root, kinds=[DumpKind.CONTENT]) if r.is_alias
        )
        cont = aliased.alias_continuation
        assert cont is not None
        assert cont.last_aliased == "10.5240/9F00-0000-0000-0000-0000-A"
        assert cont.target_of_last_aliased == "10.5240/04E5-6AE1-6580-D559-0D52-A"
        # Alias file JSON renders the continuation shape.
        js = aliased.json("Alias.xml")
        assert js is not None and "TargetOfLastAliased" in js
        # Missing Full.xml on an aliased record yields None, not error.
        assert aliased.full_metadata is None

    def test_party_and_alias(self, dump_root: Path) -> None:
        records = list(iter_dump_records(dump_root, kinds=[DumpKind.PARTY]))
        plain = next(r for r in records if not r.is_alias)
        assert plain.party is not None
        aliased = next(r for r in records if r.is_alias)
        cont = aliased.alias_continuation
        assert cont is not None
        assert cont.target_of_last_aliased == "10.5237/C5C0-F4BC"

    def test_service(self, dump_root: Path) -> None:
        rec = next(iter(iter_dump_records(dump_root, kinds=[DumpKind.SERVICE])))
        assert rec.service is not None

    def test_party_and_service_json(self, dump_root: Path) -> None:
        # FCR CR-14: json() for the two non-content kinds and the party
        # alias file had no test.
        records = {r.record_id: r for r in iter_dump_records(dump_root)}
        party_js = records["10.5237/C5C0-F4BC"].json("Party.xml")
        assert party_js is not None and "Paramount Pictures Corporation" in party_js
        service_js = records["10.5239/FE99-4529"].json("Service.xml")
        assert service_js is not None and "KGPX HDTV" in service_js
        alias_js = records["10.5237/AAAA-BBBB"].json("PartyAlias.xml")
        assert alias_js is not None and "10.5237/C5C0-F4BC" in alias_js
        assert records["10.5237/AAAA-BBBB"].json("Party.xml") is None

    # FCR CP-02/CP-03: json() reads only the root start tag before
    # dispatching, xml() reads once, and the walk lists each directory
    # once. These pin the behavior those changes must keep.
    def _record(self, dump_root: Path, record_id: str) -> DumpRecord:
        return next(r for r in iter_dump_records(dump_root) if r.record_id == record_id)

    def test_json_dispatches_on_the_root_not_the_file_name(self, dump_root: Path) -> None:
        rec = self._record(dump_root, "10.5240/04E5-6AE1-6580-D559-0D52-A")
        (rec.path / "Full.xml").write_bytes(
            f'<AliasContinuation xmlns="{EIDR_NS}">'
            "<LastAliased>10.5240/04E5-6AE1-6580-D559-0D52-A</LastAliased>"
            "<TargetOfLastAliased>10.5240/9F00-0000-0000-0000-0000-A"
            "</TargetOfLastAliased></AliasContinuation>".encode()
        )
        js = rec.json("Full.xml")
        assert js is not None and "TargetOfLastAliased" in js

    @pytest.mark.parametrize(
        "body",
        [
            b"not xml at all",
            f'<FullMetadata xmlns="{EIDR_NS}"><BaseObjectData><ID>x'.encode(),
            b'<!DOCTYPE FullMetadata [<!ENTITY e "x">]><FullMetadata>&e;</FullMetadata>',
        ],
    )
    def test_json_malformed_or_refused_file_is_a_codec_error(
        self, dump_root: Path, body: bytes
    ) -> None:
        rec = self._record(dump_root, "10.5240/04E5-6AE1-6580-D559-0D52-A")
        (rec.path / "Full.xml").write_bytes(body)
        with pytest.raises(EIDRCodecError):
            rec.json("Full.xml")

    def test_json_malformed_alias_file_is_a_codec_error(self, dump_root: Path) -> None:
        rec = self._record(dump_root, "10.5240/9F00-0000-0000-0000-0000-A")
        (rec.path / "Alias.xml").write_bytes(
            f'<AliasContinuation xmlns="{EIDR_NS}"><LastAliased>'.encode()
        )
        with pytest.raises(EIDRCodecError):
            rec.json("Alias.xml")

    def test_json_unknown_root_is_a_client_error(self, dump_root: Path) -> None:
        rec = self._record(dump_root, "10.5240/04E5-6AE1-6580-D559-0D52-A")
        (rec.path / "Full.xml").write_bytes(
            f'<Message xmlns="{EIDR_NS}"><Operation/></Message>'.encode()
        )
        with pytest.raises(EIDRClientError, match="cannot read a <Message>"):
            rec.json("Full.xml")

    def test_xml_returns_none_for_a_directory_entry(self, dump_root: Path) -> None:
        rec = self._record(dump_root, "10.5240/9F00-0000-0000-0000-0000-A")
        (rec.path / "Full.xml").mkdir()
        assert rec.xml("Full.xml") is None
        assert "Full.xml" not in rec.available()

    def test_walk_skips_strays_and_unrecognized_directories(self, dump_root: Path) -> None:
        (dump_root / "10.5240" / "04" / "stray.txt").write_text("x")
        empty = dump_root / "10.5240" / "04" / "0000-EMPTY"
        empty.mkdir()
        (empty / "notes.xml").write_text("<x/>")
        (dump_root / "10.5240" / "README").write_text("x")
        ids = [r.record_id for r in iter_dump_records(dump_root, kinds=[DumpKind.CONTENT])]
        assert ids == [
            "10.5240/04E5-6AE1-6580-D559-0D52-A",
            "10.5240/9F00-0000-0000-0000-0000-A",
        ]

    def test_wrong_kind_accessors_raise(self, dump_root: Path) -> None:
        content = self._content(dump_root)
        with pytest.raises(EIDRClientError):
            _ = content.party
        with pytest.raises(EIDRClientError):
            _ = content.service
        with pytest.raises(EIDRClientError):
            content.xml("Party.xml")


# ─── feed clients ───────────────────────────────────────────────────────

LAST = 105
FEED_IDS = tuple(range(100, LAST + 1))
_Handler = Callable[[httpx.Request], httpx.Response]


def _make_feed_handler(feed_ids: tuple[int, ...]) -> _Handler:
    """A feed double with the registry's measured ``count`` semantics.

    ``count`` caps the transactions returned from ``start`` on; it is not
    an id window (sandbox2 capture, tests/test_mirror_feed_captured.py).
    So the double returns the first ``count`` ids at or after ``start``,
    skipping any gap, and ``count=0`` returns only the head.
    """
    last = max(feed_ids)

    def handler(request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        start = int(q["start"])
        count = int(q["count"]) if "count" in q else len(feed_ids)
        ids = [i for i in feed_ids if i >= start][:count]
        txns = "".join(
            f'<txn id="{i}" reg="default" time="2026-07-15T00:00:00.000Z" '
            f'name="reregister"><do id="10.5240/1489-B815-3AAF-8A55-A612-A" '
            f'type="Modify"></do></txn>'
            for i in ids
        )
        return httpx.Response(
            200,
            text=(
                '<?xml version="1.0" encoding="UTF-8"?>'
                f'<txns start="{start}" count="{count}" last="{last}">{txns}</txns>'
            ),
        )

    return handler


_feed_handler = _make_feed_handler(FEED_IDS)


def _mock_config(handler: _Handler = _feed_handler) -> TransportConfig:
    return TransportConfig(
        httpx_transport=httpx.MockTransport(handler),
        async_httpx_transport=httpx.MockTransport(handler),
    )


class TestMirrorClient:
    def test_url_and_params(self) -> None:
        captured: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(str(request.url))
            return _feed_handler(request)

        config = TransportConfig(httpx_transport=httpx.MockTransport(handler))
        with MirrorClient("resolve", transport_config=config) as mc:
            mc.latest()
            mc.fetch(100, 3)
        assert captured[0].endswith("/EIDR/system/txns?start=0&count=0")
        assert captured[1].endswith("/EIDR/system/txns?start=100&count=3")

    def test_latest(self) -> None:
        with MirrorClient("resolve", transport_config=_mock_config()) as mc:
            assert mc.latest() == LAST

    def test_fetch_batch(self) -> None:
        with MirrorClient("resolve", transport_config=_mock_config()) as mc:
            batch = mc.fetch(100, 3)
        assert [t.txn_id for t in batch.transactions] == [100, 101, 102]
        assert batch.next_start == 103
        assert batch.has_more is True

    def test_fetch_omits_count_when_none(self) -> None:
        captured: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(str(request.url))
            return _feed_handler(request)

        config = TransportConfig(httpx_transport=httpx.MockTransport(handler))
        with MirrorClient("resolve", transport_config=config) as mc:
            mc.fetch(103)
        assert captured[0].endswith("?start=103")
        assert "count" not in captured[0]

    def test_iter_transactions_drains_to_head(self) -> None:
        with MirrorClient("resolve", transport_config=_mock_config()) as mc:
            ids = [t.txn_id for t in mc.iter_transactions(100, batch_size=2)]
        assert ids == [100, 101, 102, 103, 104, 105]

    def test_iter_transactions_crosses_a_gap_wider_than_the_batch(self) -> None:
        # FCR CR-11: with count a cap, a gap of 30 ids costs nothing even
        # with batch_size=2; an id-window reading would have stopped at it.
        ids = (100, 101, 102, 133, 134, 140)
        config = _mock_config(_make_feed_handler(ids))
        with MirrorClient("resolve", transport_config=config) as mc:
            got = [t.txn_id for t in mc.iter_transactions(100, batch_size=2)]
        assert got == list(ids)

    def test_iter_transactions_refuses_a_feed_that_does_not_advance(self) -> None:
        # FCR CR-10: a feed that ignores start and keeps answering ids
        # below the cursor, with last ahead, used to loop forever.
        def stale(request: httpx.Request) -> httpx.Response:
            q = dict(request.url.params)
            return httpx.Response(
                200,
                text=feed(
                    '<txn id="90" reg="default" time="2026-07-15T00:00:00.000Z" '
                    'name="reregister"><do id="10.5240/X" type="Modify"/></txn>',
                    start=int(q["start"]),
                    count=int(q["count"]),
                    last=500,
                ),
            )

        config = TransportConfig(httpx_transport=httpx.MockTransport(stale))
        with (
            MirrorClient("resolve", transport_config=config) as mc,
            pytest.raises(EIDRCodecError, match="did not advance"),
        ):
            list(mc.iter_transactions(100, batch_size=10))

    def test_invalid_args_rejected(self) -> None:
        with MirrorClient("resolve", transport_config=_mock_config()) as mc:
            with pytest.raises(EIDRClientError):
                mc.fetch(-1)
            with pytest.raises(EIDRClientError):
                mc.fetch(0, -5)
            with pytest.raises(EIDRClientError):
                list(mc.iter_transactions(0, batch_size=0))

    def test_error_envelope_maps_to_typed_exception(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=(
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    f'<AdminResponse xmlns="{EIDR_NS}">'
                    "<Code>4</Code><Type>authentication error</Type>"
                    "</AdminResponse>"
                ),
            )

        config = TransportConfig(httpx_transport=httpx.MockTransport(handler))
        with (
            MirrorClient("resolve", transport_config=config) as mc,
            pytest.raises(EIDRAuthenticationError),
        ):
            mc.latest()

    def _client_serving(self, body: bytes) -> MirrorClient:
        config = TransportConfig(
            httpx_transport=httpx.MockTransport(lambda _request: httpx.Response(200, content=body))
        )
        return MirrorClient("resolve", transport_config=config)

    def test_code_zero_envelope_is_a_codec_error(self) -> None:
        # A captured Code 0 <Response> (status lookup, sandbox2): a
        # success envelope where <txns> belongs is not a feed body.
        body = (FIXTURES / "status_by_token.xml").read_bytes()
        with self._client_serving(body) as mc, pytest.raises(EIDRCodecError, match="Code 0"):
            mc.latest()

    def test_non_zero_response_envelope_maps_to_registry_error(self) -> None:
        # Captured on sandbox2: Code 6 "bad token error".
        body = (FIXTURES / "status_token_encoded_slash_unknown.xml").read_bytes()
        with self._client_serving(body) as mc, pytest.raises(EIDRRegistryError):
            mc.latest()

    def test_captured_feed_body_through_the_client(self) -> None:
        raw = (FIXTURES / "mirror_txns_count10.xml").read_bytes()
        with self._client_serving(raw) as mc:
            batch = mc.fetch(34056116, 10)
        assert len(batch.transactions) == 10
        assert batch.last == 34058116

    def test_malformed_body_through_the_client(self) -> None:
        with self._client_serving(b"<txns><txn broken") as mc, pytest.raises(EIDRCodecError):
            mc.latest()

    def test_overlapping_batches_yield_no_duplicates(self) -> None:
        # A feed that re-sends the id just before start on every batch:
        # the iterator skips it rather than yielding it twice.
        inner = _make_feed_handler(FEED_IDS)

        def overlapping(request: httpx.Request) -> httpx.Response:
            q = dict(request.url.params)
            start = int(q["start"])
            if start > FEED_IDS[0] and q.get("count") != "0":
                q["start"] = str(start - 1)
                request = httpx.Request("GET", request.url.copy_with(params=q))
            return inner(request)

        with MirrorClient("resolve", transport_config=_mock_config(overlapping)) as mc:
            ids = [t.txn_id for t in mc.iter_transactions(100, batch_size=2)]
        assert ids == list(FEED_IDS)

    def test_feed_body_is_parsed_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """FCR CP-01: the client used to parse every batch twice."""
        import eidr.mirror as mirror_mod

        calls: list[int] = []
        real = mirror_mod.parse_untrusted

        def counting(raw: bytes) -> object:
            calls.append(len(raw))
            return real(raw)

        monkeypatch.setattr(mirror_mod, "parse_untrusted", counting)
        with MirrorClient("resolve", transport_config=_mock_config()) as mc:
            mc.fetch(100, 3)
        assert len(calls) == 1


class TestMirrorRegistryCoercion:
    """FCR CR-13: the mirror clients use the client's registry coercion."""

    def test_named_url_becomes_the_named_registry(self) -> None:
        from eidr.registries import RESOLVE

        with MirrorClient(RESOLVE.url, transport_config=_mock_config()) as mc:
            assert mc._registry is RESOLVE
        with MirrorClient("https://resolve.eidr.org/EIDR", transport_config=_mock_config()) as mc:
            assert mc._registry is RESOLVE

    def test_unknown_url_is_a_read_only_custom_mirror(self) -> None:
        with MirrorClient("https://example.test/EIDR", transport_config=_mock_config()) as mc:
            assert mc._registry.name == "CUSTOM"
            assert mc._registry.writable is False
            assert mc._registry.description == "Custom mirror endpoint"

    def test_async_unknown_url_is_a_read_only_custom_mirror(self) -> None:
        amc = AsyncMirrorClient("https://example.test/EIDR", transport_config=_mock_config())
        assert amc._registry.writable is False
        asyncio.run(amc.aclose())

    def test_unknown_name_raises(self) -> None:
        with pytest.raises(KeyError):
            MirrorClient("sandbox3")


class TestAsyncMirrorClient:
    def test_async_parity(self) -> None:
        async def run() -> tuple[int, list[int]]:
            async with AsyncMirrorClient("resolve", transport_config=_mock_config()) as amc:
                latest = await amc.latest()
                ids = [t.txn_id async for t in amc.iter_transactions(103, batch_size=2)]
                return latest, ids

        latest, ids = asyncio.run(run())
        assert latest == LAST
        assert ids == [103, 104, 105]

    def test_async_refuses_a_feed_that_does_not_advance(self) -> None:
        def stale(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=feed(
                    '<txn id="90" reg="default" time="2026-07-15T00:00:00.000Z" '
                    'name="reregister"><do id="10.5240/X" type="Modify"/></txn>',
                    start=100,
                    count=10,
                    last=500,
                ),
            )

        async def run() -> None:
            config = TransportConfig(async_httpx_transport=httpx.MockTransport(stale))
            async with AsyncMirrorClient("resolve", transport_config=config) as amc:
                async for _ in amc.iter_transactions(100, batch_size=10):
                    pass

        with pytest.raises(EIDRCodecError, match="did not advance"):
            asyncio.run(run())
