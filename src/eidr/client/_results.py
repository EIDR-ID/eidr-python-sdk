"""Typed result wrappers for Party / Service query responses.

The :meth:`Client.find_parties_by_name` / `find_parties_from_catalog` /
`find_services_by_name` / `find_services_from_catalog` helpers return
these typed wrappers rather than raw :class:`ParsedResponse`. They
expose the wire-level fields of a ``<PartyQueryResults>`` /
``<ServiceQueryResults>`` envelope without forcing callers to know
the XML structure.

For the underlying escape-hatch :meth:`Client.party_query` /
:meth:`Client.service_query` (which take raw XML query bodies),
:class:`ParsedResponse` is still the return type — those methods
exist precisely for callers who want to inspect the envelope
themselves.

Wire shapes (from ``api.xsd`` and ``service.xsd``):

.. code-block:: xml

    <PartyQueryResults>
      <CurrentSize>...</CurrentSize>
      <TotalMatches>...</TotalMatches>
      <ContinuationToken>...</ContinuationToken>  <!-- optional -->
      <!-- choice: -->
      <PartyID>10.5237/...</PartyID>*
      <!-- or: -->
      <Party>...</Party>*
    </PartyQueryResults>

    <ServiceQueryResults>
      <CurrentSize>...</CurrentSize>
      <TotalMatches>...</TotalMatches>
      <ContinuationToken>...</ContinuationToken>  <!-- optional -->
      <Service>...</Service>*
    </ServiceQueryResults>

Note that ``PageNumber`` and ``PageSize`` appear in the *request*
body but **not** in the response — the registry doesn't echo them
back. ``CurrentSize`` is the number of records in *this page*;
``TotalMatches`` is the count across all pages.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import TYPE_CHECKING

from lxml import etree

from eidr.client._response import ParsedResponse

if TYPE_CHECKING:
    from eidr.models.party import PartyRecord
    from eidr.models.service import ServiceRecord

_EIDR_NS = "http://www.eidr.org/schema"
_NS = {"eidr": _EIDR_NS}


def _scalar_text(el: etree._Element | None) -> str | None:
    if el is None or el.text is None:
        return None
    text = el.text.strip()
    return text or None


def _scalar_int(el: etree._Element | None) -> int | None:
    text = _scalar_text(el)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


@dataclass(frozen=True)
class PartyQueryResults:
    """Typed view of a ``<PartyQueryResults>`` envelope.

    Returned by :meth:`Client.find_parties_by_name`,
    :meth:`Client.find_parties_from_catalog`, and their async
    mirrors.

    Field semantics:

    - :attr:`current_size` — number of records in *this page*.
      ``None`` if the registry omitted the field (uncommon).
    - :attr:`total_matches` — count across all pages, useful for
      paging UIs that show "page 2 of 17" style indicators.
    - :attr:`continuation_token` — opaque token for stateful
      paging. Pass back to the next call as ``continuation_token=``.
      ``None`` when not provided by the registry.
    - :attr:`party_ids` — list of Party DOIs, populated when the
      caller did **not** request ``full=True`` (the default).
      Always a list, possibly empty.
    - :attr:`parties` — list of full Party record XML strings,
      populated when the caller requested ``full=True``. Each
      string is a serialized ``<Party>`` element body. The
      :attr:`party_records` property below provides a parsed
      :class:`~eidr.models.PartyRecord` view of these without
      callers having to call ``PartyRecord.from_xml()`` themselves.
      Always a list, possibly empty.
    - :attr:`raw_response` — the underlying :class:`ParsedResponse`,
      retained as an escape hatch for advanced inspection (custom
      XPath, registry-specific extensions, etc.).

    The :attr:`party_records` accessor parses the XML strings on
    each call (no internal caching). For high-frequency iteration,
    bind the result once: ``records = result.party_records``.
    """

    current_size: int | None
    total_matches: int | None
    continuation_token: str | None
    party_ids: list[str] = field(default_factory=list)
    parties: list[str] = field(default_factory=list)
    raw_response: ParsedResponse | None = None

    @cached_property
    def party_records(self) -> list[PartyRecord]:
        """Parse :attr:`parties` XML strings into typed Party records.

        Returns an empty list when ``full=True`` wasn't requested
        (in which case the registry sends ID-only results in
        :attr:`party_ids`). For ID-only results, callers can call
        :meth:`Client.resolve_party` on each entry of
        :attr:`party_ids` to get full records.

        Cached per instance via :class:`functools.cached_property`:
        the first access parses the XML, subsequent accesses return
        the cached list.
        """
        from eidr.models.party import PartyRecord

        return [PartyRecord.from_xml(xml) for xml in self.parties]

    @classmethod
    def from_response(cls, response: ParsedResponse) -> PartyQueryResults:
        """Parse a :class:`ParsedResponse` into a :class:`PartyQueryResults`."""
        # Per api.xsd, the registry returns ``<PartyQueryResults>`` as
        # the document root for successful queries (kind="record" in
        # parse_response). Handle both that shape and the legacy
        # nested-in-Response shape defensively.
        root_local = etree.QName(response.root).localname
        if root_local == "PartyQueryResults":
            results_el: etree._Element | None = response.root
        else:
            results_el = response.root.find(".//eidr:PartyQueryResults", _NS)
        if results_el is None:
            return cls(
                current_size=None,
                total_matches=None,
                continuation_token=None,
                raw_response=response,
            )

        party_ids: list[str] = []
        for el in results_el.findall("eidr:PartyID", _NS):
            text = _scalar_text(el)
            if text is not None:
                party_ids.append(text)

        parties: list[str] = []
        for el in results_el.findall("eidr:Party", _NS):
            xml_bytes = etree.tostring(el, encoding="unicode")
            assert isinstance(xml_bytes, str)
            parties.append(xml_bytes)

        return cls(
            current_size=_scalar_int(results_el.find("eidr:CurrentSize", _NS)),
            total_matches=_scalar_int(results_el.find("eidr:TotalMatches", _NS)),
            continuation_token=_scalar_text(results_el.find("eidr:ContinuationToken", _NS)),
            party_ids=party_ids,
            parties=parties,
            raw_response=response,
        )

    def __len__(self) -> int:
        """Number of result records on *this page*.

        Uses ``current_size`` if reported by the registry; otherwise
        falls back to ``len(party_ids) + len(parties)``.
        """
        if self.current_size is not None:
            return self.current_size
        return len(self.party_ids) + len(self.parties)

    def __bool__(self) -> bool:
        """Truthy when this page has any records."""
        return len(self) > 0


@dataclass(frozen=True)
class ServiceQueryResults:
    """Typed view of a ``<ServiceQueryResults>`` envelope.

    Returned by :meth:`Client.find_services_by_name`,
    :meth:`Client.find_services_from_catalog`, and their async
    mirrors.

    Field semantics mirror :class:`PartyQueryResults`. Note that
    Service queries always return full records (the schema's
    ``<Service>`` choice is the only option — no ID-only path),
    so :attr:`services` is the populated field and there's no
    parallel ``service_ids``.

    The :attr:`service_records` property below provides a parsed
    :class:`~eidr.models.ServiceRecord` view of :attr:`services`
    without callers having to call ``ServiceRecord.from_xml()``
    themselves.
    """

    current_size: int | None
    total_matches: int | None
    continuation_token: str | None
    services: list[str] = field(default_factory=list)
    raw_response: ParsedResponse | None = None

    @cached_property
    def service_records(self) -> list[ServiceRecord]:
        """Parse :attr:`services` XML strings into typed Service records.

        Cached per instance via :class:`functools.cached_property`:
        the first access parses the XML, subsequent accesses return
        the cached list.
        """
        from eidr.models.service import ServiceRecord

        return [ServiceRecord.from_xml(xml) for xml in self.services]

    @classmethod
    def from_response(cls, response: ParsedResponse) -> ServiceQueryResults:
        """Parse a :class:`ParsedResponse` into a :class:`ServiceQueryResults`."""
        # Per service.xsd, the registry returns ``<ServiceQueryResults>``
        # as the document root for successful queries.
        root_local = etree.QName(response.root).localname
        if root_local == "ServiceQueryResults":
            results_el: etree._Element | None = response.root
        else:
            results_el = response.root.find(".//eidr:ServiceQueryResults", _NS)
        if results_el is None:
            return cls(
                current_size=None,
                total_matches=None,
                continuation_token=None,
                raw_response=response,
            )

        services: list[str] = []
        for el in results_el.findall("eidr:Service", _NS):
            xml_bytes = etree.tostring(el, encoding="unicode")
            assert isinstance(xml_bytes, str)
            services.append(xml_bytes)

        return cls(
            current_size=_scalar_int(results_el.find("eidr:CurrentSize", _NS)),
            total_matches=_scalar_int(results_el.find("eidr:TotalMatches", _NS)),
            continuation_token=_scalar_text(results_el.find("eidr:ContinuationToken", _NS)),
            services=services,
            raw_response=response,
        )

    def __len__(self) -> int:
        """Number of result records on *this page*."""
        if self.current_size is not None:
            return self.current_size
        return len(self.services)

    def __bool__(self) -> bool:
        return len(self) > 0


@dataclass(frozen=True)
class ServiceChildrenResults:
    """Typed view of a ``service_children`` response.

    Returned by :meth:`Client.service_children` and its async mirror.
    The registry returns the immediate children of a parent Service
    in a single response (no paging at this endpoint); this wrapper
    extracts them in a Pythonic form rather than leaving callers to
    inspect the underlying ``ParsedResponse``.

    Field semantics:

    - :attr:`service_id` — the parent Service ID that was queried.
      Echoed back from the request so callers can correlate
      results across multiple concurrent calls.
    - :attr:`child_ids` — the child Service IDs as strings, in
      response order, whether the registry sent ID-only entries or
      full records. Empty only if the parent has no children.
    - :attr:`children` — list of full child Service record XML
      strings (one ``<Service>`` body per child), populated when
      the registry returns full child records. Empty when the
      registry returns ID-only children. The :attr:`child_records`
      property below provides a parsed
      :class:`~eidr.models.ServiceRecord` view of these.
    - :attr:`raw_response` — the underlying :class:`ParsedResponse`,
      retained as an escape hatch for advanced inspection.

    The registry answers ``/service/children/`` with a
    ``<ServiceQueryResults>`` holding one full ``<Service>`` record per
    child (captured from sandbox2, 2026-12-31). Before 1.5.0,
    :attr:`child_ids` was filled only from ID-only entries, so it was
    empty against the live registry. The response shape isn't pinned by
    the published XSD as tightly as the query-result shapes are, so this
    wrapper still extracts ``<ID>`` elements (for ID-only responses) and
    ``<Service>`` elements (for full responses) from anywhere in the
    envelope, defensively. If the live response shape evolves,
    ``raw_response`` is the escape hatch.
    """

    service_id: str
    child_ids: list[str] = field(default_factory=list)
    children: list[str] = field(default_factory=list)
    raw_response: ParsedResponse | None = None

    @classmethod
    def from_response(cls, response: ParsedResponse, *, service_id: str) -> ServiceChildrenResults:
        """Parse a :class:`ParsedResponse` into a :class:`ServiceChildrenResults`.

        Extraction strategy:

        1. Look for a known children-container element first
           (``<ServiceChildren>``, ``<Children>``, ``<ServiceList>``)
           and extract only from inside it if found.
        2. Otherwise fall back to a broader scan of the response
           root, but:

           - exclude ``<ID>`` elements that are descendants of any
             ``<Service>`` element (those are parts of full child
             records, not separate ID-only child entries);
           - exclude the parent's own ``service_id`` from the
             child-IDs list;
           - deduplicate the IDs.

        Each full ``<Service>`` record adds its own ``<ID>`` (its
        direct child, not any ID nested deeper) to :attr:`child_ids`.

        The live registry sends full records inside
        ``<ServiceQueryResults>``, which is none of the containers in
        step 1, so the broad scan does the work. Both paths stay active
        in case the shape changes. If the registry's response evolves,
        ``raw_response`` is the escape hatch.

        Args:
            response: Parsed registry response from
                :meth:`Client.service_children`.
            service_id: The parent Service ID that was queried,
                echoed into :attr:`service_id` for correlation
                and used to exclude the parent's own ID from the
                children list.
        """
        # Try known structured containers first.
        container: etree._Element | None = None
        for container_name in ("ServiceChildren", "Children", "ServiceList"):
            found = response.root.find(f".//eidr:{container_name}", _NS)
            if found is not None:
                container = found
                break

        scan_root = container if container is not None else response.root

        # Extract child IDs (ID-only path) and full Service bodies.
        # Descendant <ID> elements inside a <Service> body belong
        # to that record, not to the ID-only list — exclude them
        # by walking ancestors at extraction time. (lxml element
        # proxies are recreated on the fly, so id()-based tracking
        # of pre-collected elements isn't reliable; ancestor-walk
        # is.)
        seen_ids: set[str] = set()
        child_ids: list[str] = []
        children: list[str] = []
        parent_id_normalized = service_id.lower()

        def add_id(text: str | None) -> None:
            if not text or not text.startswith("10.5239/"):
                return
            # Skip the parent's own ID — defensive in case the
            # registry echoes it.
            if text.lower() == parent_id_normalized:
                return
            # Deduplicate.
            if text in seen_ids:
                return
            seen_ids.add(text)
            child_ids.append(text)

        for el in scan_root.iter():
            local_name = etree.QName(el).localname
            if local_name == "ID":
                # Skip <ID> elements that have a <Service> ancestor:
                # a full record's own ID is taken below, with its body.
                if any(
                    etree.QName(ancestor).localname == "Service" for ancestor in el.iterancestors()
                ):
                    continue
                add_id(_scalar_text(el))
            elif local_name == "Service":
                own_id = el.find("eidr:ID", _NS)
                if own_id is not None:
                    add_id(_scalar_text(own_id))
                xml_str = etree.tostring(el, encoding="unicode")
                assert isinstance(xml_str, str)
                children.append(xml_str)

        return cls(
            service_id=service_id,
            child_ids=child_ids,
            children=children,
            raw_response=response,
        )

    @cached_property
    def child_records(self) -> list[ServiceRecord]:
        """Parse :attr:`children` XML strings into typed ServiceRecord instances.

        Empty for ID-only responses (in which case use
        :attr:`child_ids` and :meth:`Client.resolve_service` per ID).

        Cached per instance via :class:`functools.cached_property`:
        the first access parses the XML, subsequent accesses return
        the cached list.
        """
        from eidr.models.service import ServiceRecord

        return [ServiceRecord.from_xml(xml) for xml in self.children]

    def __len__(self) -> int:
        """Total children.

        :attr:`child_ids` holds every child's ID, and :attr:`children`
        holds the full records when the registry sends them, so the
        larger of the two is the count.
        """
        return max(len(self.child_ids), len(self.children))

    def __bool__(self) -> bool:
        """Truthy when this parent has any children."""
        return len(self) > 0


# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = [
    "CancellationResult",
    "CredentialValidation",
    "PartyQueryResults",
    "PendingAcknowledgement",
    "ServiceChildrenResults",
    "ServiceQueryResults",
    "SystemStatus",
]


@dataclass(frozen=True)
class CancellationResult:
    """Outcome of :meth:`Client.cancel_tokens`.

    The registry answers a ``TokenCancellationRequest`` with status 0
    whether or not anything was canceled; the verdict is the list of
    ``<CancelledToken>`` elements (``api.xsd``
    ``tokenCancellationResultsType``). A token that was already
    transmitted to de-duplication, already terminal, unknown, or not
    the caller's to cancel simply does not appear in that list.

    Attributes:
        requested: The tokens the caller asked to cancel, in order.
        cancelled: The tokens the registry reports as canceled.
        not_cancelled: ``requested`` minus ``cancelled``, in order.
        raw_response: The parsed ``<Response>`` envelope.
    """

    requested: list[str]
    cancelled: list[str]
    not_cancelled: list[str]
    raw_response: ParsedResponse

    @classmethod
    def from_response(cls, response: ParsedResponse, *, requested: list[str]) -> CancellationResult:
        """Read ``<TokenCancellationResults>`` out of a ``/status/`` response."""
        cancelled = [
            (el.text or "").strip()
            for el in response.root.findall(
                "eidr:TokenCancellationResults/eidr:CancelledToken", _NS
            )
            if el.text and el.text.strip()
        ]
        cancelled_set = set(cancelled)
        return cls(
            requested=list(requested),
            cancelled=cancelled,
            not_cancelled=[t for t in requested if t not in cancelled_set],
            raw_response=response,
        )


@dataclass(frozen=True)
class CredentialValidation:
    """The answer from ``GET /credentials/validate/``.

    The registry reports this one on a NON-ZERO status code, which is
    why it has a result type rather than simply not raising: code 15
    ``all valid`` is the success case, 16 ``wrong group`` means the
    credentials are good but the user does not belong to the party
    asked about, and 17 ``invalid`` means they are not good. Any other
    code is a real failure and raises the usual typed exception.

    Attributes:
        valid: ``True`` only for code 15.
        code: The registry's status code (15, 16, or 17).
        type: The registry's status type, verbatim.
        details: The registry's ``<Details>`` text, when present.
    """

    valid: bool
    code: int
    type: str
    details: str | None = None

    def __bool__(self) -> bool:
        return self.valid


@dataclass(frozen=True)
class SystemStatus:
    """The registry's own health report (``GET /system/view``).

    Superparty-only. Captured from sandbox2 (2026-09-07 and
    2026-09-12)::

        <SystemStatus>
          <Code code="0">OK</Code>
          <Action code="0">Processing</Action>
          <LatestTransaction>32924419</LatestTransaction>
          <Exceptions/>
          <Emails><Email>support@eidr.org</Email></Emails>
        </SystemStatus>

    The four system controls answer with the same document
    (:meth:`~eidr.client.Client.system_reset`,
    :meth:`~eidr.client.Client.system_mirror`,
    :meth:`~eidr.client.Client.system_readonly`). Measured on sandbox2,
    2026-11-25: read-only mode is ``<Action code="1">Read-only</Action>``,
    and mirroring switched off is ``<LatestTransaction mirror="false">``
    (the attribute is absent while mirroring is on).

    Attributes:
        code: The ``code`` attribute of ``<Code>`` (0 is healthy).
        status: The text of ``<Code>`` (e.g. ``"OK"``).
        action_code: The ``code`` attribute of ``<Action>``.
        action: The text of ``<Action>`` (e.g. ``"Processing"``).
        latest_transaction: The newest transaction number the registry
            has processed — the number a pull mirror compares against
            to measure its own lag.
        exceptions: One entry per ``<Exceptions>`` child. The
            Administrators Handbook (6.1) gives an exception
            ``Code``, ``Type``, ``Details``, ``Date`` and ``Trace``
            children; an entry is the element's own text when it has
            any, otherwise its ``Code``, ``Type``, ``Details`` and
            ``Date`` joined with ``" | "``. No body carrying an
            exception has been captured yet, so every child counts,
            whatever its shape.
        emails: The operator contact addresses the registry advertises.
        raw_response: The parsed response, for anything not surfaced.
        is_mirroring: ``False`` when ``<LatestTransaction>`` carries
            ``mirror="false"``, meaning replication to the mirrors is
            switched off; ``True`` otherwise.
    """

    code: int | None
    status: str | None
    action_code: int | None
    action: str | None
    latest_transaction: int | None
    exceptions: list[str] = field(default_factory=list)
    emails: list[str] = field(default_factory=list)
    raw_response: ParsedResponse | None = None
    is_mirroring: bool = True

    @property
    def healthy(self) -> bool:
        """``True`` when the registry reports code 0, action 0, and no exceptions.

        Mirroring being off does not make a registry unhealthy.
        """
        return self.code == 0 and self.action_code == 0 and not self.exceptions

    @property
    def is_read_only(self) -> bool:
        """``True`` when the registry is refusing writes (``<Action code="1">``).

        Either an operator switched read-only mode on
        (:meth:`~eidr.client.Client.system_readonly`) or the registry
        put itself there after a problem, which
        :meth:`~eidr.client.Client.system_reset` clears.
        """
        return self.action_code == 1

    @classmethod
    def from_response(cls, response: ParsedResponse) -> SystemStatus:
        """Read a ``<SystemStatus>`` document."""
        root = response.root

        def _int_attr(el: etree._Element | None) -> int | None:
            if el is None:
                return None
            raw = el.get("code")
            if raw is None:
                return None
            try:
                return int(raw.strip())
            except ValueError:
                return None

        code_el = root.find("eidr:Code", _NS)
        action_el = root.find("eidr:Action", _NS)
        latest_el = root.find("eidr:LatestTransaction", _NS)
        latest = _scalar_int(latest_el)
        mirror_attr = latest_el.get("mirror") if latest_el is not None else None
        exceptions = [
            _exception_text(child)
            for parent in root.findall("eidr:Exceptions", _NS)
            for child in parent
            if isinstance(child.tag, str)
        ]
        emails = [
            text
            for text in (
                (child.text or "").strip()
                for parent in root.findall("eidr:Emails", _NS)
                for child in parent
            )
            if text
        ]
        return cls(
            code=_int_attr(code_el),
            status=_scalar_text(code_el),
            action_code=_int_attr(action_el),
            action=_scalar_text(action_el),
            latest_transaction=latest,
            exceptions=exceptions,
            emails=emails,
            raw_response=response,
            is_mirroring=(mirror_attr or "").strip().lower() != "false",
        )


def _exception_text(el: etree._Element) -> str:
    """One ``<Exceptions>`` child as a line of text; never empty."""
    own = (el.text or "").strip()
    if own:
        return own
    parts = [
        (part.text or "").strip()
        for name in ("Code", "Type", "Details", "Date")
        for part in el.findall(f"eidr:{name}", _NS)
    ]
    joined = " | ".join(p for p in parts if p)
    return joined or etree.QName(el).localname


#: The ``<Status>`` values :meth:`~eidr.client.Client.force_token_status`
#: will send. The Administrators Handbook (7.12) documents only
#: ``rejected``; nothing else has been seen accepted.
FORCEABLE_TOKEN_STATUSES: frozenset[str] = frozenset({"rejected"})


@dataclass(frozen=True)
class PendingAcknowledgement:
    """The registry's answer to ``PUT /admin/pending``.

    Captured from sandbox2, 2026-11-25. The registry answers HTTP 200
    with a bare ``<Message>``, not a status envelope::

        <Message xmlns="http://www.eidr.org/schema">
          <Acknowledgement>success</Acknowledgement>
        </Message>

    ``invalid`` comes back for a token the registry does not know and
    for one that has already finished;
    :meth:`~eidr.client.Client.force_token_status` raises on it, so an
    instance always holds ``success``.

    .. warning::
        **``success`` means the registry accepted the request, not that
        the token is now rejected.** Measured on sandbox2: a token still
        queued for processing answered ``success`` and then completed
        as a successful registration all the same. The documented use
        is a token waiting in manual de-duplication review. Re-read the
        token's status afterwards (:meth:`~eidr.client.Token.poll`) to
        learn what actually happened.

    Attributes:
        token: The token the request named.
        status: The status requested (``"rejected"``).
        acknowledgement: The ``<Acknowledgement>`` text.
        raw_body: The response body as received.
    """

    token: str
    status: str
    acknowledgement: str
    raw_body: str
