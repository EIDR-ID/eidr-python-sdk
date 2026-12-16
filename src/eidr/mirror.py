"""EIDR pull-mirror integration.

Read-only services for EIDR *pull mirror* consumers: applications
that maintain a local copy of the registry by (1) pre-populating from
an EIDR registry dump on disk, then (2) staying fresh by polling the
registry's mirror transaction feed. Both inputs surface records
through the SDK's established access modes: raw XML bytes, JSON (the
SDK's codec encoding; see :mod:`eidr.codecs`), and typed Python objects
(:class:`~eidr.models.ContentRecord`,
:class:`~eidr.models.PartyRecord`,
:class:`~eidr.models.ServiceRecord`, and
:class:`~eidr.models.AliasContinuation`).

The mirror is read-only; no write operations are offered here.

Two input layers, one convergent record surface
-----------------------------------------------

**Transaction feed** (``GET {registry}/EIDR/system/txns``)::

    from eidr import Credentials
    from eidr.mirror import MirrorClient

    with MirrorClient("resolve", Credentials.load()) as mc:
        newest = mc.latest()                    # count=0 probe
        for txn in mc.iter_transactions(start=cursor):
            if txn.stream is MirrorStream.ASSET:
                rec = txn.full_metadata          # ContentRecord | None
                raw = txn.xml("FullMetadata")    # bytes | None
                js  = txn.json("FullMetadata")   # str | None
            cursor = txn.txn_id + 1              # persist for resume

**Registry dump on disk**::

    from eidr.mirror import iter_dump_records

    for rec in iter_dump_records("/data/eidr-dump"):
        if rec.kind is DumpKind.CONTENT and not rec.is_alias:
            full = rec.full_metadata             # ContentRecord | None

The two sources yield the same underlying record types, so downstream
storage code (the SDK user's own mirror database) is written once.

Feed format notes (from the EIDR pull-mirror documentation)
-----------------------------------------------------------

- ``/txns@start`` and ``/txns@count`` echo the request;
  ``/txns@last`` is the newest transaction id known to the registry.
- ``/txns/txn@reg`` is ``default`` (assets), ``party`` (parties), or
  ``network`` (video services); ``@name`` is ``register`` (create),
  ``reregister`` (update), or ``deregister`` (delete).
- Asset transactions carry ``<el id="...">`` payloads holding the
  exact anonymous-view ``FullMetadata``, ``SelfDefinedMetadata``, and
  ``ProvenanceMetadata`` XML. Aliased assets, parties, and services
  are att-encoded (``<att name="..." value="..."/>``) instead.
- Transactions involving non-public data are omitted from the feed,
  so **gaps in transaction ids are normal**. Resume by requesting
  ``start = last received txn id + 1``.
"""

from __future__ import annotations

import gzip
import io
import json as _json
import os
import zlib
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING

from lxml import etree

from eidr.codecs._parser import parse_untrusted
from eidr.codecs._rules import CodecDict
from eidr.errors import EIDRClientError, EIDRCodecError
from eidr.models import (
    AliasContinuation,
    ContentRecord,
    PartyRecord,
    ServiceRecord,
)

if TYPE_CHECKING:
    from eidr.client._http import TransportConfig
    from eidr.client._tracing import TraceSink
    from eidr.credentials import Credentials
    from eidr.registries import Registry

__all__ = [  # noqa: RUF022 — grouped by layer for readability
    # Feed vocabulary and parsing
    "MirrorStream",
    "MirrorAction",
    "MirrorTransaction",
    "MirrorBatch",
    "MirrorPartySummary",
    "MirrorServiceSummary",
    "parse_txns",
    # Registry dump (disk)
    "DumpKind",
    "DumpRecord",
    "iter_dump_records",
    # Feed clients (require the [client] extra)
    "MirrorClient",
    "AsyncMirrorClient",
]


# ─── feed vocabulary ────────────────────────────────────────────────────


class MirrorStream(StrEnum):
    """The ``/txns/txn@reg`` registry stream a transaction belongs to."""

    ASSET = "default"
    PARTY = "party"
    SERVICE = "network"

    @classmethod
    def parse(cls, value: str) -> MirrorStream:
        """Parse the wire value; unknown values raise EIDRCodecError."""
        try:
            return cls(value)
        except ValueError:
            raise EIDRCodecError(
                f"Unknown mirror transaction stream {value!r}; expected "
                f"one of 'default', 'party', 'network'."
            ) from None


class MirrorAction(StrEnum):
    """The ``/txns/txn@name`` operation kind."""

    REGISTER = "register"  # create
    REREGISTER = "reregister"  # update
    DEREGISTER = "deregister"  # delete

    @classmethod
    def parse(cls, value: str) -> MirrorAction:
        """Parse the wire value; unknown values raise EIDRCodecError."""
        try:
            return cls(value)
        except ValueError:
            raise EIDRCodecError(
                f"Unknown mirror transaction action {value!r}; expected "
                f"one of 'register', 'reregister', 'deregister'."
            ) from None


# ─── att-encoded summaries (parties and services) ───────────────────────


@dataclass(frozen=True)
class MirrorPartySummary:
    """Normalized view of an att-encoded Party mirror transaction.

    Mirror Party data arrives as name/value ``<att>`` pairs, not as
    Party XML. This summary applies the documented att vocabulary:
    ``alternatePartyNames`` and ``allowedRoles`` are comma-separated
    lists in a single att. Attributes absent from the transaction are
    ``None`` (or empty tuples). The raw pairs remain available on
    :attr:`MirrorTransaction.atts` for anything not mapped here.
    """

    party_id: str
    account_name: str | None = None
    display_name: str | None = None
    alternate_names: tuple[str, ...] = ()
    allowed_roles: tuple[str, ...] = ()
    active: bool | None = None
    contact_name: str | None = None
    contact_email: str | None = None
    alias_target: str | None = None
    """Set when the transaction aliases this Party to another."""


@dataclass(frozen=True)
class MirrorServiceSummary:
    """Normalized view of an att-encoded Video Service mirror transaction.

    Unlike Party ``alternatePartyNames``, Service ``alternateNames``
    (and ``alternateNamesAbbreviations``) are delivered one value per
    ``<att>`` element; repeated atts accumulate here in feed order.
    """

    service_id: str
    display_name: str | None = None
    alternate_names: tuple[str, ...] = ()
    alternate_name_abbreviations: tuple[str, ...] = ()
    name_abbreviation: str | None = None
    primary_audio_language: str | None = None
    primary_time_zone: str | None = None
    delivery_model: str | None = None
    format: str | None = None
    parent: str | None = None
    other_affiliates: tuple[str, ...] = ()
    description: str | None = None
    active: bool | None = None
    alias_target: str | None = None
    """Set when the transaction aliases this Service to another."""


def _parse_active(value: str | None) -> bool | None:
    if value is None:
        return None
    s = value.strip().lower()
    if s in ("1", "true", "t", "yes", "y"):
        return True
    if s in ("0", "false", "f", "no", "n"):
        return False
    return None


def _split_csv(value: str | None) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(x.strip() for x in value.split(",") if x and x.strip())


# ─── transactions ───────────────────────────────────────────────────────

#: ``<el id="...">`` names carried by asset transactions.
_ASSET_ELEMENT_IDS = ("FullMetadata", "SelfDefinedMetadata", "ProvenanceMetadata")


@dataclass(frozen=True)
class MirrorTransaction:
    """One ``<txn>`` from the pull-mirror feed.

    Asset transactions expose their record payloads through the
    standard SDK access modes: :meth:`xml` (bytes), :meth:`json`
    (JSON string in the SDK codec's encoding), and :meth:`record` /
    :attr:`full_metadata` / :attr:`self_defined` /
    :attr:`provenance` (typed records). Party and Service
    transactions are att-encoded; use :meth:`party_summary` /
    :meth:`service_summary` (or the raw :attr:`atts`).
    """

    txn_id: int
    stream: MirrorStream
    action: MirrorAction
    time: datetime
    object_id: str
    """The affected object's handle (``/txns/txn/do@id``)."""
    object_type: str
    """The feed's type label (``/txns/txn/do@type``), e.g.
    ``CreateEdit``, ``Modify``, ``Alias``, ``party``, ``service``."""
    atts: tuple[tuple[str, str], ...] = ()
    """All ``<att>`` name/value pairs in feed order. Names may repeat
    (Service ``alternateNames`` arrive one value per att)."""
    elements: Mapping[str, bytes] = field(default_factory=dict)
    """``<el id="...">`` payloads: element name → inner record XML."""

    # ── att access ──────────────────────────────────────────────────

    def att(self, name: str) -> str | None:
        """First value of att ``name``, or ``None``."""
        for n, v in self.atts:
            if n == name:
                return v
        return None

    def att_values(self, name: str) -> tuple[str, ...]:
        """All values of att ``name`` in feed order (may be empty)."""
        return tuple(v for n, v in self.atts if n == name)

    # ── alias detection ─────────────────────────────────────────────

    @property
    def is_alias(self) -> bool:
        """True when this transaction aliases the object to another.

        Aliased assets are att-encoded with ``name="alias"``; Party
        and Service feeds use ``name="target"``. Both are honored.
        """
        return self.alias_target is not None

    @property
    def alias_target(self) -> str | None:
        """The alias destination ID, if this is an alias transaction."""
        return self.att("alias") or self.att("target")

    # ── record access (asset transactions) ──────────────────────────

    def xml(self, element: str) -> bytes | None:
        """Raw record XML for ``element``, or ``None`` if absent.

        ``element`` is one of ``FullMetadata``,
        ``SelfDefinedMetadata``, or ``ProvenanceMetadata`` for asset
        transactions. The bytes are the exact anonymous-view XML the
        registry published, re-serialized with all in-scope namespace
        declarations preserved.
        """
        return self.elements.get(element)

    def record(self, element: str) -> ContentRecord | None:
        """``element`` parsed as a :class:`ContentRecord`, or ``None``."""
        raw = self.elements.get(element)
        if raw is None:
            return None
        return ContentRecord.from_xml(raw)

    def json(self, element: str) -> str | None:
        """``element`` as JSON in the SDK codec's encoding, or ``None`` if absent."""
        rec = self.record(element)
        if rec is None:
            return None
        return rec.to_json()

    @property
    def full_metadata(self) -> ContentRecord | None:
        """The transaction's ``FullMetadata`` payload, if present."""
        return self.record("FullMetadata")

    @property
    def self_defined(self) -> ContentRecord | None:
        """The transaction's ``SelfDefinedMetadata`` payload, if present."""
        return self.record("SelfDefinedMetadata")

    @property
    def provenance(self) -> ContentRecord | None:
        """The transaction's ``ProvenanceMetadata`` payload, if present."""
        return self.record("ProvenanceMetadata")

    # ── att-encoded summaries ───────────────────────────────────────

    def party_summary(self) -> MirrorPartySummary:
        """Normalize an att-encoded Party transaction.

        Raises :class:`~eidr.errors.EIDRClientError` when called on a
        non-Party transaction.
        """
        if self.stream is not MirrorStream.PARTY:
            raise EIDRClientError(
                f"party_summary() called on a {self.stream.name} transaction (txn {self.txn_id})."
            )
        return MirrorPartySummary(
            party_id=self.object_id,
            account_name=self.att("partyAccountName"),
            display_name=self.att("partyName.displayName"),
            alternate_names=_split_csv(self.att("alternatePartyNames")),
            allowed_roles=_split_csv(self.att("allowedRoles")),
            active=_parse_active(self.att("active")),
            contact_name=self.att("contactInfo.name"),
            contact_email=self.att("contactInfo.primaryEmail"),
            alias_target=self.alias_target,
        )

    def service_summary(self) -> MirrorServiceSummary:
        """Normalize an att-encoded Video Service transaction.

        Raises :class:`~eidr.errors.EIDRClientError` when called on a
        non-Service transaction.
        """
        if self.stream is not MirrorStream.SERVICE:
            raise EIDRClientError(
                f"service_summary() called on a {self.stream.name} transaction (txn {self.txn_id})."
            )
        return MirrorServiceSummary(
            service_id=self.object_id,
            display_name=self.att("name.displayName"),
            alternate_names=self.att_values("alternateNames"),
            alternate_name_abbreviations=self.att_values("alternateNamesAbbreviations"),
            name_abbreviation=self.att("nameAbbreviation"),
            primary_audio_language=self.att("primaryAudioLanguage"),
            primary_time_zone=self.att("primaryTimeZone"),
            delivery_model=self.att("deliveryModel"),
            format=self.att("format"),
            parent=self.att("parent"),
            other_affiliates=self.att_values("otherAffiliates"),
            description=self.att("description"),
            active=_parse_active(self.att("active")),
            alias_target=self.alias_target,
        )


@dataclass(frozen=True)
class MirrorBatch:
    """One parsed ``<txns>`` feed response.

    ``start`` and ``count`` echo the request; ``last`` is the newest
    transaction id known to the registry at response time. ``count``
    caps how many transactions the registry returns from ``start`` on;
    it is not an id window, so a gap in ids (non-public transactions)
    does not shorten a batch. Measured on sandbox2, 2026-12-03:
    ``start`` inside a 36-id gap with ``count=5`` returned five
    transactions from beyond the gap.
    """

    start: int
    count: int
    last: int
    transactions: tuple[MirrorTransaction, ...]

    @property
    def next_start(self) -> int:
        """The ``start`` value for the follow-up request.

        One higher than the newest transaction received (per the
        pull-mirror documentation). An empty batch means the feed holds
        nothing at or after ``start`` yet, because ``count`` is a cap
        rather than an id window; the property then returns
        ``start + count``. That value is not a safe place to resume a
        poll from: transactions published later can carry ids between
        ``start`` and it, so poll again from ``start`` itself.
        """
        if self.transactions:
            return max(t.txn_id for t in self.transactions) + 1
        return self.start + max(self.count, 0)

    @property
    def has_more(self) -> bool:
        """Whether the registry holds transactions beyond this batch."""
        return self.last >= self.next_start


_GZIP_MAGIC = b"\x1f\x8b"


def parse_txns(data: bytes | str) -> MirrorBatch:
    """Parse a mirror feed response into a :class:`MirrorBatch`.

    Accepts the raw response body as bytes or text. Gzip-compressed
    bytes (e.g. a feed response saved to disk with
    ``Accept-Encoding: gzip`` and no decompression) are detected by
    magic number and decompressed transparently.

    Raises :class:`~eidr.errors.EIDRCodecError` on a malformed feed body:
    XML that is not well-formed, a gzip body that does not decompress, a
    root other than ``<txns>``, or a non-numeric ``start``, ``count``,
    ``last`` or ``id`` attribute.
    """
    _raw, root = _feed_root(data)
    return _batch_from_root(root)


def _feed_root(data: bytes | str) -> tuple[bytes, etree._Element]:
    """Decode and parse a feed body once; return the bytes and the root.

    Shared by :func:`parse_txns` and the feed clients' body parser, so
    a batch is parsed once however it arrives. Every failure here is a
    malformed body and surfaces as EIDRCodecError, as the public
    docstring promises; a truncated or corrupt gzip body would otherwise
    escape as EOFError or zlib.error.
    """
    raw = data.encode("utf-8") if isinstance(data, str) else data
    if raw[:2] == _GZIP_MAGIC:
        try:
            raw = gzip.decompress(raw)
        except (OSError, EOFError, zlib.error) as exc:
            raise EIDRCodecError(f"Mirror feed body is not valid gzip: {exc}") from exc
    try:
        root = parse_untrusted(raw)
    except etree.XMLSyntaxError as exc:
        raise EIDRCodecError(f"Mirror feed XML is not well-formed: {exc}") from exc
    return raw, root


def _int_attr(el: etree._Element, name: str, *, required: bool = False) -> int:
    """Read an integer attribute, raising EIDRCodecError when it is bad.

    ``required`` is for ``<txn id>``: a transaction without an id used to
    become id 0, which put it below every cursor and could stall the
    feed iterator (FCR CR-10). The ``<txns>`` echo attributes keep their
    documented default of 0 when absent.
    """
    value = el.get(name)
    if value is None:
        if required:
            raise EIDRCodecError(f"Mirror <{el.tag}> has no {name!r} attribute.")
        return 0
    try:
        return int(value)
    except ValueError:
        raise EIDRCodecError(
            f"Mirror <{el.tag}> has a non-numeric {name!r} attribute: {value!r}."
        ) from None


def _batch_from_root(root: etree._Element) -> MirrorBatch:
    """Build a :class:`MirrorBatch` from an already-parsed feed root."""
    if root.tag != "txns":
        raise EIDRCodecError(f"Expected <txns> root in mirror feed response; got <{root.tag}>.")

    return MirrorBatch(
        start=_int_attr(root, "start"),
        count=_int_attr(root, "count"),
        last=_int_attr(root, "last"),
        transactions=tuple(_parse_txn_element(txn_el) for txn_el in root.findall("txn")),
    )


def _parse_txn_element(txn_el: etree._Element) -> MirrorTransaction:
    """Build a :class:`MirrorTransaction` from one ``<txn>`` element."""
    do_el = txn_el.find("do")
    if do_el is None:
        raise EIDRCodecError(f"Mirror <txn id={txn_el.get('id')!r}> has no <do> element.")

    atts: list[tuple[str, str]] = []
    elements: dict[str, bytes] = {}
    for child in do_el:
        if child.tag == "att":
            name = child.get("name")
            value = child.get("value")
            if name is not None and value is not None:
                atts.append((name, value))
        elif child.tag == "el":
            el_id = child.get("id")
            data_el = child.find("data")
            if el_id and data_el is not None and len(data_el):
                # The record root is the single child of <data>.
                # lxml re-declares all in-scope namespaces on the
                # extracted subtree, so the bytes are self-contained.
                elements[el_id] = etree.tostring(data_el[0], xml_declaration=True, encoding="UTF-8")

    time_raw = txn_el.get("time", "")
    try:
        # Feed timestamps are ISO 8601 with a Z suffix, which
        # fromisoformat accepts from Python 3.11, the SDK's floor.
        time_parsed = datetime.fromisoformat(time_raw)
    except ValueError as exc:
        raise EIDRCodecError(
            f"Mirror <txn id={txn_el.get('id')!r}> has unparseable time {time_raw!r}: {exc}"
        ) from exc

    return MirrorTransaction(
        txn_id=_int_attr(txn_el, "id", required=True),
        stream=MirrorStream.parse(txn_el.get("reg", "")),
        action=MirrorAction.parse(txn_el.get("name", "")),
        time=time_parsed,
        object_id=do_el.get("id", ""),
        object_type=do_el.get("type", ""),
        atts=tuple(atts),
        elements=elements,
    )


# ─── registry dump (disk) ───────────────────────────────────────────────


class DumpKind(StrEnum):
    """Record kind in a registry dump, keyed by DOI prefix directory."""

    CONTENT = "10.5240"
    PARTY = "10.5237"
    SERVICE = "10.5239"


#: Files that may appear in each record directory, by kind.
_DUMP_FILES: dict[DumpKind, tuple[str, ...]] = {
    DumpKind.CONTENT: ("Full.xml", "SelfDefined.xml", "Provenance.xml", "Alias.xml"),
    DumpKind.PARTY: ("Party.xml", "PartyAlias.xml"),
    DumpKind.SERVICE: ("Service.xml", "ServiceAlias.xml"),
}

#: The alias-continuation file of each kind. One table, so is_alias,
#: alias_continuation, and json() cannot disagree about it.
_ALIAS_FILES: dict[DumpKind, str] = {
    DumpKind.CONTENT: "Alias.xml",
    DumpKind.PARTY: "PartyAlias.xml",
    DumpKind.SERVICE: "ServiceAlias.xml",
}

#: Alias-continuation root element names accepted from dump files.
#: Content dumps use <AliasContinuation>; Party and Service dumps use
#: kind-prefixed roots with the same inner shape.
_ALIAS_ROOTS = frozenset(
    {"AliasContinuation", "PartyAliasContinuation", "ServiceAliasContinuation"}
)


@dataclass(frozen=True)
class DumpRecord:
    """One record directory in an EIDR registry dump.

    Dump layout (as produced by EIDR registry dumps and consumed by
    pull-mirror pre-population)::

        <root>/
          10.5240/<shard>/<suffix>/   Full.xml SelfDefined.xml
                                      Provenance.xml | Alias.xml
          10.5237/<shard>/<suffix>/   Party.xml | PartyAlias.xml
          10.5239/<shard>/<suffix>/   Service.xml | ServiceAlias.xml

    Access modes mirror :class:`MirrorTransaction`: :meth:`xml` for
    raw bytes, :meth:`json` for the SDK codec's JSON, and the typed accessors
    (:attr:`full_metadata`, :attr:`party`, :attr:`service`, ...) for
    SDK record objects. File reads are lazy; missing optional files
    yield ``None``.
    """

    kind: DumpKind
    record_id: str
    """The full DOI, reconstructed as ``<prefix>/<directory name>``."""
    path: Path
    """The record's directory."""

    # ── file access ─────────────────────────────────────────────────

    def available(self) -> tuple[str, ...]:
        """Names of the recognized files present in this directory."""
        return tuple(name for name in _DUMP_FILES[self.kind] if (self.path / name).is_file())

    def xml(self, name: str) -> bytes | None:
        """Raw bytes of dump file ``name`` (e.g. ``"Full.xml"``).

        Returns ``None`` when the file does not exist. Raises
        :class:`~eidr.errors.EIDRClientError` for names not valid for
        this record kind, to catch caller typos early.
        """
        if name not in _DUMP_FILES[self.kind]:
            raise EIDRClientError(
                f"{name!r} is not a {self.kind.name} dump file; expected "
                f"one of {', '.join(_DUMP_FILES[self.kind])}."
            )
        target = self.path / name
        # One read instead of a stat and then a read. The stat runs only
        # when the read fails, to tell "not a file" (None, as documented)
        # from a real I/O error on a file that exists (raised as before).
        try:
            return target.read_bytes()
        except OSError:
            if not target.is_file():
                return None
            raise

    def json(self, name: str) -> str | None:
        """Dump file ``name`` as JSON in the SDK codec's encoding, or ``None``.

        Alias-continuation files have no record form; they render
        as a plain JSON object with ``LastAliased`` and
        ``TargetOfLastAliased`` keys.
        """
        raw = self.xml(name)
        if raw is None:
            return None
        root_name = _root_localname(raw)
        if root_name in _ALIAS_ROOTS:
            cont = self._alias_from(raw)
            if cont is None:
                raise EIDRCodecError(
                    f"{self.path / name} has an alias-continuation root "
                    f"but no parseable LastAliased/TargetOfLastAliased."
                )
            return _json.dumps(cont.to_codec(), indent=2)
        model: type[ContentRecord | PartyRecord | ServiceRecord]
        if self.kind is DumpKind.CONTENT:
            model = ContentRecord
        elif self.kind is DumpKind.PARTY:
            model = PartyRecord
        else:
            model = ServiceRecord
        try:
            record = model.from_xml(raw)
        except EIDRClientError as exc:
            # Only the root start tag was read above, so a body that is
            # malformed past it now surfaces from from_xml, which reports
            # it as EIDRClientError. json() has always raised
            # EIDRCodecError for malformed dump XML (and, since the parser
            # policy, for a refused DOCTYPE); keep that contract.
            cause = exc.__cause__
            if isinstance(cause, etree.XMLSyntaxError):
                raise EIDRCodecError(f"Dump file XML is not well-formed: {cause}") from cause
            if isinstance(cause, EIDRCodecError):
                raise cause from None
            raise
        result = record.to_json()
        assert isinstance(result, str)
        return result

    # ── alias detection ─────────────────────────────────────────────

    @property
    def is_alias(self) -> bool:
        """True when this record is aliased (per its dump files)."""
        return (self.path / _ALIAS_FILES[self.kind]).is_file()

    @property
    def alias_continuation(self) -> AliasContinuation | None:
        """The alias pointer, when :attr:`is_alias` is true."""
        raw = self.xml(_ALIAS_FILES[self.kind])
        if raw is None:
            return None
        return self._alias_from(raw)

    @staticmethod
    def _alias_from(raw: bytes) -> AliasContinuation | None:
        """Parse any of the three alias-continuation root shapes."""
        try:
            root = parse_untrusted(raw)
        except etree.XMLSyntaxError as exc:
            raise EIDRCodecError(f"Alias-continuation XML is not well-formed: {exc}") from exc
        values: dict[str, str] = {}
        for el in root.iter():
            local = etree.QName(el).localname
            if local in ("LastAliased", "TargetOfLastAliased") and el.text:
                values[local] = el.text.strip()
        codec_values: CodecDict = dict(values)
        return AliasContinuation.from_codec(codec_values)

    # ── typed record accessors ──────────────────────────────────────

    @property
    def full_metadata(self) -> ContentRecord | None:
        """``Full.xml`` as a :class:`ContentRecord` (content records)."""
        return self._content_record("Full.xml")

    @property
    def self_defined(self) -> ContentRecord | None:
        """``SelfDefined.xml`` as a :class:`ContentRecord`."""
        return self._content_record("SelfDefined.xml")

    @property
    def provenance(self) -> ContentRecord | None:
        """``Provenance.xml`` as a :class:`ContentRecord`."""
        return self._content_record("Provenance.xml")

    def _content_record(self, name: str) -> ContentRecord | None:
        if self.kind is not DumpKind.CONTENT:
            raise EIDRClientError(
                f"{name!r} is a Content dump file; this is a {self.kind.name} record."
            )
        raw = self.xml(name)
        if raw is None:
            return None
        return ContentRecord.from_xml(raw)

    @property
    def party(self) -> PartyRecord | None:
        """``Party.xml`` as a :class:`PartyRecord` (party records)."""
        if self.kind is not DumpKind.PARTY:
            raise EIDRClientError(f"party accessor used on a {self.kind.name} record.")
        raw = self.xml("Party.xml")
        if raw is None:
            return None
        return PartyRecord.from_xml(raw)

    @property
    def service(self) -> ServiceRecord | None:
        """``Service.xml`` as a :class:`ServiceRecord` (service records)."""
        if self.kind is not DumpKind.SERVICE:
            raise EIDRClientError(f"service accessor used on a {self.kind.name} record.")
        raw = self.xml("Service.xml")
        if raw is None:
            return None
        return ServiceRecord.from_xml(raw)


def _root_localname(raw: bytes) -> str:
    """Local name of the XML root element, read from its start tag alone.

    :meth:`DumpRecord.json` only needs the root's name to choose between
    the alias and record paths, and both paths parse the file in full
    afterwards (under the SDK's parser policy, which refuses a DOCTYPE).
    Stopping at the first start tag saves one full parse of what can be
    a large record. The parser options match that policy, so nothing is
    fetched or expanded on the way to the root.
    """
    try:
        for _event, element in etree.iterparse(
            io.BytesIO(raw),
            events=("start",),
            no_network=True,
            huge_tree=False,
            load_dtd=False,
            resolve_entities=False,
        ):
            return str(etree.QName(element).localname)
    except etree.XMLSyntaxError as exc:
        raise EIDRCodecError(f"Dump file XML is not well-formed: {exc}") from exc
    raise EIDRCodecError("Dump file XML has no root element.")


def iter_dump_records(
    root: str | Path,
    *,
    kinds: Sequence[DumpKind] | None = None,
) -> Iterator[DumpRecord]:
    """Iterate the record directories of an EIDR registry dump.

    Walks ``<root>/<prefix>/<shard>/<record>`` in sorted, deterministic
    order and yields a :class:`DumpRecord` per record directory that
    contains at least one recognized dump file. File contents are not
    read during iteration; access is lazy via the record's methods.

    ``root`` may be either the dump root (the directory containing the
    ``10.5240`` / ``10.5237`` / ``10.5239`` prefix directories) or a
    single prefix directory itself (e.g. ``.../10.5237`` to walk only
    parties). When a single prefix directory is given, the ``kinds``
    filter, if also supplied, must include that prefix's kind.

    Args:
        root: The dump root, or a single ``<prefix>`` directory.
        kinds: Restrict to these kinds; default is all three. Ignored
            for the portion of a walk outside the selection.

    Raises:
        EIDRClientError: If ``root`` is not a directory, contains none
            of the expected prefix directories (root mode), or is a
            prefix directory excluded by ``kinds``.
    """
    base = Path(root)
    if not base.is_dir():
        raise EIDRClientError(f"Dump root {base} is not a directory.")

    selected = tuple(kinds) if kinds is not None else tuple(DumpKind)

    # Single-prefix mode: root is itself a <prefix> directory whose
    # name matches a DumpKind value (e.g. ".../10.5237").
    prefix_kind = next((k for k in DumpKind if k.value == base.name), None)
    if prefix_kind is not None:
        if prefix_kind not in selected:
            raise EIDRClientError(
                f"Dump directory {base} is a {prefix_kind.name} prefix, "
                f"but kinds={[k.name for k in selected]} excludes it."
            )
        prefix_dirs = [(prefix_kind, base)]
    else:
        # Root mode: expect prefix directories beneath base.
        prefix_dirs = [
            (kind, base / kind.value) for kind in selected if (base / kind.value).is_dir()
        ]
        if not prefix_dirs:
            raise EIDRClientError(
                f"Dump root {base} contains none of the expected prefix "
                f"directories ({', '.join(k.value for k in selected)}). "
                f"Pass either the dump root (containing the prefix "
                f"directories) or a single prefix directory."
            )

    # os.scandir answers is_dir()/is_file() from the directory entry where
    # the filesystem reports the type, so the walk costs one listing per
    # directory instead of one stat per entry and per candidate file name.
    # Sorting Path objects (not names) keeps the order exactly as before,
    # including Windows' case-insensitive Path ordering.
    for kind, prefix_dir in prefix_dirs:
        names = frozenset(_DUMP_FILES[kind])
        for shard in _sorted_subdirs(prefix_dir):
            for record_dir in _sorted_subdirs(shard):
                with os.scandir(record_dir) as entries:
                    present = {e.name for e in entries if e.is_file()}
                if names & present:
                    yield DumpRecord(
                        kind=kind,
                        record_id=f"{kind.value}/{record_dir.name}",
                        path=record_dir,
                    )


def _sorted_subdirs(directory: Path) -> list[Path]:
    """The subdirectories of ``directory`` from one listing, sorted as Paths."""
    with os.scandir(directory) as entries:
        return sorted(Path(e.path) for e in entries if e.is_dir())


# ─── feed clients ───────────────────────────────────────────────────────

_TXNS_PATH = "/system/txns"


def _advance(cursor: int, batch: MirrorBatch) -> int:
    """The next cursor, refusing a batch that would not move it forward.

    A batch whose every id lies below the cursor (a feed that ignored
    ``start``) gives ``next_start <= cursor``; following it would fetch
    the same window forever while ``has_more`` stays true. Shared by
    both feed clients so the guard cannot drift between them.
    """
    if batch.next_start <= cursor:
        raise EIDRCodecError(
            f"Mirror feed did not advance past txn {cursor - 1} "
            f"(batch next_start={batch.next_start}, last={batch.last}); "
            f"refusing to fetch the same window again."
        )
    return batch.next_start


def _parse_feed_body(body: str | bytes) -> MirrorBatch:
    """Parse a feed response, mapping error envelopes to typed errors.

    The mirror endpoint answers failures (authentication errors, and
    so on) with an ``<AdminResponse>`` or ``<Response>`` envelope
    instead of ``<txns>``. Those are routed through the SDK's
    response parser so callers get the same typed exceptions
    (:class:`~eidr.errors.EIDRAuthenticationError`, ...) that the
    main client raises.
    """
    raw, root = _feed_root(body)
    local = etree.QName(root).localname if root.tag[:1] == "{" else root.tag
    if local in ("AdminResponse", "Response"):
        from eidr.client._response import parse_response

        # Raises the typed registry exception for non-zero status.
        parse_response(raw.decode("utf-8"), operation="mirror feed")
        raise EIDRCodecError(
            "Mirror feed returned a Code 0 envelope instead of <txns>; "
            "unexpected registry response shape."
        )
    # The root is already parsed: build the batch from it rather than
    # handing the bytes to parse_txns, which would parse them again.
    return _batch_from_root(root)


class MirrorClient:
    """Synchronous pull-mirror feed client.

    Requires the ``[client]`` install extra. Authenticated GET-only:
    the mirror feed is read-only, and no write operations exist here.
    Reuses the SDK transport, so TLS settings, retries with backoff,
    rate-limit mapping (:class:`~eidr.errors.EIDRRateLimitError` with
    ``retry_after``), typed registry errors, and trace sinks all work
    exactly as they do on :class:`eidr.client.Client`.

    Registry selection mirrors :class:`~eidr.client.Client` string
    coercion. The production mirror feed is served by the ``resolve``
    endpoint; Sandbox 1 and Sandbox 2 have their own mirror services
    on their own hosts::

        MirrorClient("resolve", creds)      # production mirror feed
        MirrorClient("sandbox2", creds)     # sandbox2 mirror feed
    """

    def __init__(
        self,
        registry: Registry | str = "resolve",
        credentials: Credentials | None = None,
        *,
        transport_config: TransportConfig | None = None,
        tracing: TraceSink | bool | None = None,
    ) -> None:
        """Initialize a mirror feed client.

        Args:
            registry: Registry instance, name (``"resolve"``,
                ``"sandbox1"``, ``"sandbox2"``, ...), or raw URL,
                exactly as :class:`eidr.client.Client` accepts.
                Defaults to ``"resolve"``, the production mirror.
            credentials: :class:`~eidr.credentials.Credentials`.
                The mirror feed requires authentication; anonymous
                clients receive an authentication error from the
                registry.
            transport_config: Optional transport tuning (timeouts,
                retries, TLS). Shared with the main client.
            tracing: Optional trace sink; see
                :class:`eidr.client.TraceSink`.
        """
        from eidr.client._http import _Transport
        from eidr.client._shared import coerce_registry
        from eidr.client._tracing import resolve_tracing_arg

        # The client's coercion, so a URL naming a known endpoint becomes
        # that registry here too; an unknown URL is a read-only CUSTOM one.
        registry = coerce_registry(
            registry,
            None,
            custom_writable=False,
            custom_description="Custom mirror endpoint",
        )
        self._registry = registry
        self._trace_sink = resolve_tracing_arg(tracing)
        self._transport = _Transport(
            registry=registry,
            credentials=credentials,
            config=transport_config,
            trace_sink=self._trace_sink,
        )

    # ── lifecycle ───────────────────────────────────────────────────

    def close(self) -> None:
        """Release the underlying HTTP resources."""
        self._transport.close()

    def __enter__(self) -> MirrorClient:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # ── feed operations ─────────────────────────────────────────────

    def latest(self) -> int:
        """The newest transaction id known to the registry.

        Issues the documented ``start=0&count=0`` probe, which
        returns the ``last`` attribute without transactional data.
        """
        body = self._transport.get(_TXNS_PATH, params={"start": "0", "count": "0"})
        return _parse_feed_body(body).last

    def fetch(self, start: int, count: int | None = None) -> MirrorBatch:
        """Fetch one batch of transactions.

        Args:
            start: First transaction id requested. Set one higher
                than the last transaction received previously.
            count: How many transactions to return. ``None`` omits
                the parameter, which the registry treats as "all
                transactions from ``start``" — use with care against
                the production feed.
        """
        if start < 0:
            raise EIDRClientError(f"start must be >= 0, got {start}.")
        params = {"start": str(start)}
        if count is not None:
            if count < 0:
                raise EIDRClientError(f"count must be >= 0, got {count}.")
            params["count"] = str(count)
        body = self._transport.get(_TXNS_PATH, params=params)
        return _parse_feed_body(body)

    def iter_transactions(
        self,
        start: int,
        *,
        batch_size: int = 500,
    ) -> Iterator[MirrorTransaction]:
        """Iterate transactions from ``start`` to the registry's head.

        Fetches batches of at most ``batch_size`` transactions and
        yields them in feed order until the registry's ``last`` is
        reached, then returns. ``batch_size`` is sent as ``count``,
        which caps the transactions returned rather than bounding an id
        window, so an empty batch means the feed is caught up. Overlapping
        re-fetches are deduplicated (ids below the running cursor are
        skipped, matching the benign duplicate case in operational mirror
        consumers). Gaps in ids are normal (non-public transactions are
        omitted from the feed) and require no special handling.

        Raises :class:`~eidr.errors.EIDRCodecError` if a batch reports
        more to come but does not move the cursor forward, rather than
        fetching the same window forever.

        This iterator drains the feed once; it does not poll. For a
        long-running consumer, persist ``txn.txn_id + 1`` after each
        processed transaction, sleep your polling interval, and call
        this again with the persisted cursor.
        """
        if batch_size <= 0:
            raise EIDRClientError(f"batch_size must be > 0, got {batch_size}.")
        cursor = start
        while True:
            batch = self.fetch(cursor, batch_size)
            for txn in batch.transactions:
                if txn.txn_id < cursor:
                    continue  # overlap duplicate; benign
                yield txn
            if not batch.has_more or not batch.transactions:
                return
            cursor = _advance(cursor, batch)


class AsyncMirrorClient:
    """Async counterpart to :class:`MirrorClient`.

    Identical surface with coroutine methods;
    :meth:`iter_transactions` returns an async iterator for use with
    ``async for``. Use with ``async with``.
    """

    def __init__(
        self,
        registry: Registry | str = "resolve",
        credentials: Credentials | None = None,
        *,
        transport_config: TransportConfig | None = None,
        tracing: TraceSink | bool | None = None,
    ) -> None:
        """Initialize an async mirror feed client.

        Same arguments as :class:`MirrorClient`.
        """
        from eidr.client._async_http import _AsyncTransport
        from eidr.client._shared import coerce_registry
        from eidr.client._tracing import resolve_tracing_arg

        # The client's coercion, so a URL naming a known endpoint becomes
        # that registry here too; an unknown URL is a read-only CUSTOM one.
        registry = coerce_registry(
            registry,
            None,
            custom_writable=False,
            custom_description="Custom mirror endpoint",
        )
        self._registry = registry
        self._trace_sink = resolve_tracing_arg(tracing)
        self._transport = _AsyncTransport(
            registry=registry,
            credentials=credentials,
            config=transport_config,
            trace_sink=self._trace_sink,
        )

    async def aclose(self) -> None:
        """Release the underlying HTTP resources."""
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncMirrorClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def latest(self) -> int:
        """Async mirror of :meth:`MirrorClient.latest`."""
        body = await self._transport.get(_TXNS_PATH, params={"start": "0", "count": "0"})
        return _parse_feed_body(body).last

    async def fetch(self, start: int, count: int | None = None) -> MirrorBatch:
        """Async mirror of :meth:`MirrorClient.fetch`."""
        if start < 0:
            raise EIDRClientError(f"start must be >= 0, got {start}.")
        params = {"start": str(start)}
        if count is not None:
            if count < 0:
                raise EIDRClientError(f"count must be >= 0, got {count}.")
            params["count"] = str(count)
        body = await self._transport.get(_TXNS_PATH, params=params)
        return _parse_feed_body(body)

    async def iter_transactions(
        self,
        start: int,
        *,
        batch_size: int = 500,
    ) -> AsyncIterator[MirrorTransaction]:
        """Async mirror of :meth:`MirrorClient.iter_transactions`.

        Use with ``async for``.
        """
        if batch_size <= 0:
            raise EIDRClientError(f"batch_size must be > 0, got {batch_size}.")
        cursor = start
        while True:
            batch = await self.fetch(cursor, batch_size)
            for txn in batch.transactions:
                if txn.txn_id < cursor:
                    continue  # overlap duplicate; benign
                yield txn
            if not batch.has_more or not batch.transactions:
                return
            cursor = _advance(cursor, batch)
