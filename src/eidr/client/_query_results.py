"""Query-response parsing for the EIDR REST API.

The ``/query/`` endpoint returns a ``<Response>`` envelope whose body
contains a ``<QueryResults>`` element with pagination metadata and
zero or more ``<SimpleMetadata>`` or ``<ID>`` children (depending on
whether the query requested full-metadata or ID-only output).

This module provides :class:`QueryResults`, a frozen dataclass that
captures the pagination state plus the parsed records or ID strings.

Graph traversals answer in a **different shape**, which is why they
get their own parser here. A traversal response has no
``<QueryResults>`` wrapper at all: the ``<SimpleMetadata>`` (or
``<ID>``) elements are direct children of ``<Response>``, each
optionally followed by a sibling ``<GenerationsAbove>`` /
``<GenerationsBelow>`` giving its distance from the anchor record, or
by ``<RelationshipType>`` / ``<RelationshipClass>`` pairs.
``GetSeriesAncestry`` answers with a single ``<SeriesAncestry>``
instead. All three are parsed by :func:`parse_graph_results` into a
:class:`GraphResults`.

Captured from sandbox2 on 2026-09-12; the fixtures in
``tests/test_client_queries.py`` are copies of those bodies.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from lxml import etree

from eidr.client._response import ParsedResponse
from eidr.errors import EIDRProtocolError

if TYPE_CHECKING:
    from lxml.etree import _Element

    from eidr.models.content import ContentRecord


# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = [
    "GraphResults",
    "GraphRow",
    "QueryResults",
    "SeriesAncestry",
    "parse_graph_results",
    "parse_query_results",
]


#: EIDR namespace URI; used for all XPath lookups against response bodies.
_EIDR_NS = {"eidr": "http://www.eidr.org/schema"}


@dataclass(frozen=True, slots=True)
class QueryResults:
    """Results of a query or graph-traversal call.

    Attributes:
        current_size: Number of result items on this page.
        total_matches: Total number of results across all pages for
            this query. Compare against ``page_number * page_size``
            to decide whether more pages remain.
        page_number: 1-indexed page number this result set
            represents. ``None`` for graph-traversal results, which
            don't paginate.
        page_size: Records-per-page requested. ``None`` for graph
            traversal.
        continuation_token: When present, an opaque token that the
            registry returned to continue a result set too large for
            normal pagination. Currently not used by this SDK but
            captured for callers who want to talk to the registry
            directly.
        records: For full-metadata queries, the
            :class:`~eidr.models.content.ContentRecord` instances
            parsed from the ``<SimpleMetadata>`` children. Empty for
            ID-only queries.
        ids: For ID-only queries (``?type=ID``), the EIDR ID strings
            parsed from the ``<ID>`` children. Empty for full-metadata
            queries.
        raw_response: The parsed envelope this result came from, for
            callers who need something the typed wrapper does not
            surface — reproducing the registry's own XML, most often.

    A given :class:`QueryResults` will populate either :attr:`records`
    or :attr:`ids` but not both — the registry returns one or the
    other based on the query flavor. Callers generally know which
    they asked for and can index accordingly.
    """

    current_size: int
    total_matches: int
    page_number: int | None = None
    page_size: int | None = None
    continuation_token: str | None = None
    records: list[ContentRecord] = field(default_factory=list)
    ids: list[str] = field(default_factory=list)
    raw_response: ParsedResponse | None = None

    @property
    def has_more_pages(self) -> bool:
        """``True`` when cumulative items fetched so far < ``total_matches``.

        Uses ``page_number * page_size`` as the cumulative count —
        accurate on the last page (when ``current_size`` can be less
        than ``page_size``) unlike a ``current_size < total_matches``
        comparison.

        Returns ``False`` when pagination context isn't available
        (graph-traversal results) — callers who need a more nuanced
        answer there can compute it from :attr:`total_matches`
        directly.
        """
        if self.page_number is None or self.page_size is None:
            return False
        cumulative = self.page_number * self.page_size
        return cumulative < self.total_matches


def parse_query_results(
    parsed: ParsedResponse,
    *,
    page_number: int | None = None,
    page_size: int | None = None,
) -> QueryResults:
    """Extract a :class:`QueryResults` from a parsed response envelope.

    Expects ``parsed`` to be an envelope (``kind == "envelope"``)
    with a ``<QueryResults>`` child element. Raises
    :class:`EIDRProtocolError` if that shape isn't present —
    failures and empty result sets are distinguished (an empty
    result set has ``<QueryResults>`` with ``<CurrentSize>0``).

    Args:
        parsed: A :class:`~eidr.client._response.ParsedResponse`
            from a ``query``/``graph_traversal``/``party_query``/
            ``service_query`` call.
        page_number: The 1-indexed page the caller requested. Stored
            on the result so :attr:`QueryResults.has_more_pages` can
            compute correctly on the last page. Omit for
            graph-traversal responses.
        page_size: Records-per-page the caller requested. Omit for
            graph-traversal responses.

    Returns:
        The populated :class:`QueryResults`.

    Raises:
        EIDRProtocolError: When the envelope doesn't contain a
            ``<QueryResults>`` element — an unexpected response shape.
    """
    # Import here to avoid a circular-import trap (eidr.models →
    # eidr.codecs → eidr.errors which doesn't pull client, so fine,
    # but we also need ContentRecord only when there's at least one
    # SimpleMetadata child; importing eagerly is also fine but keeps
    # the module free of model dependencies at import time).
    from eidr.models.content import ContentRecord

    qr = parsed.root.find("eidr:QueryResults", _EIDR_NS)
    if qr is None:
        raise EIDRProtocolError(
            "Expected a <QueryResults> element in the response envelope, "
            "but none was found. This may indicate the endpoint returned "
            "a non-query response shape; enable tracing to inspect the "
            "raw body."
        )

    current_size = _int_child(qr, "CurrentSize", default=0)
    total_matches = _int_child(qr, "TotalMatches", default=0)

    cont_token_elem = qr.find("eidr:ContinuationToken", _EIDR_NS)
    continuation_token = (
        cont_token_elem.text.strip()
        if cont_token_elem is not None and cont_token_elem.text
        else None
    )

    records: list[ContentRecord] = []
    ids: list[str] = []

    # Walk children in document order. Queries return EITHER
    # SimpleMetadata or ID elements, not both, so these two loops
    # produce disjoint outputs.
    for child in qr:
        local = etree.QName(child).localname
        if local == "SimpleMetadata":
            # SimpleMetadata has the same shape as a resolved SimpleMetadata
            # record; it parses through the usual ContentRecord path.
            xml_bytes = etree.tostring(child, encoding="UTF-8")
            assert isinstance(xml_bytes, bytes)
            records.append(ContentRecord.from_xml(xml_bytes))
        elif local == "ID" and child.text:
            ids.append(str(child.text).strip())

    return QueryResults(
        current_size=current_size,
        total_matches=total_matches,
        page_number=page_number,
        page_size=page_size,
        continuation_token=continuation_token,
        records=records,
        ids=ids,
        raw_response=parsed,
    )


def _int_child(parent: _Element, local_name: str, *, default: int) -> int:
    """Parse an integer-text child element, returning ``default`` on anything unexpected."""
    elem = parent.find(f"eidr:{local_name}", _EIDR_NS)
    if elem is None or not elem.text:
        return default
    try:
        return int(elem.text.strip())
    except ValueError:
        return default


# ─── graph traversal ────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class GraphRow:
    """One traversal result, with how far it sits from the anchor record.

    The registry emits the distance as a **sibling** of the record,
    not as a child::

        <SimpleMetadata><ID>10.5240/2477-...</ID>...</SimpleMetadata>
        <GenerationsBelow>1</GenerationsBelow>
        <SimpleMetadata><ID>10.5240/8003-...</ID>...</SimpleMetadata>
        <GenerationsBelow>1</GenerationsBelow>

    which is why it cannot be read off a
    :class:`~eidr.models.content.ContentRecord` and why the row type
    exists at all.

    Attributes:
        record: The record, for a full-metadata traversal; ``None``
            for an ID-only one.
        eidr_id: The record's ID either way, so a caller can treat
            both flavours alike.
        generations_above: Distance up the tree. Populated by the
            ancestor traversals.
        generations_below: Distance down the tree. Populated by the
            descendant traversals.
        relationships: ``(RelationshipType, RelationshipClass)``
            pairs, populated by ``GetLightweightRelationships``.
    """

    record: ContentRecord | None = None
    eidr_id: str | None = None
    generations_above: int | None = None
    generations_below: int | None = None
    relationships: list[tuple[str, str]] = field(default_factory=list)

    @property
    def distance(self) -> int | None:
        """Whichever generation count the traversal reported, or ``None``.

        A traversal reports one direction or neither, never both, so
        callers building a tree view (a ``level`` column, say) can read
        this instead of choosing between the two attributes.
        """
        if self.generations_above is not None:
            return self.generations_above
        return self.generations_below


@dataclass(frozen=True, slots=True)
class SeriesAncestry:
    """The ``<SeriesAncestry>`` answer to ``GetSeriesAncestry``.

    A different shape from every other traversal: one origin record
    plus whichever of the episode / season / series chain applies to
    it (``api.xsd`` ``seriesAncestryType``). The registry sends
    ``EpisodeInfo`` / ``SeasonInfo`` / ``SeriesInfo`` alongside the
    basic-data records; those are not
    :class:`~eidr.models.content.ContentRecord` shapes, so reach them
    through :attr:`GraphResults.raw_response` if you need them.

    Attributes:
        origin: The record the traversal started from.
        episode: ``EpisodeBasicData``, when the chain has one.
        season: ``SeasonBasicData``, when the chain has one.
        series: ``SeriesBasicData``, when the chain has one.
    """

    origin: ContentRecord | None = None
    episode: ContentRecord | None = None
    season: ContentRecord | None = None
    series: ContentRecord | None = None


@dataclass(frozen=True, slots=True)
class GraphResults(QueryResults):
    """A graph traversal's results, each paired with its distance.

    Also a :class:`QueryResults` — :attr:`~QueryResults.records`,
    :attr:`~QueryResults.ids`, :attr:`~QueryResults.current_size` and
    :attr:`~QueryResults.total_matches` all mean what they do there,
    so code written against the old return type keeps working. The
    registry sends no counters for a traversal, so both are the number
    of results returned.

    Attributes:
        rows: One :class:`GraphRow` per result, in registry order,
            each carrying its generation distance.
        series_ancestry: Populated only by ``GetSeriesAncestry``,
            which answers with :class:`SeriesAncestry` instead of
            rows.
    """

    rows: list[GraphRow] = field(default_factory=list)
    series_ancestry: SeriesAncestry | None = None

    def __iter__(self) -> Iterator[GraphRow]:
        """Iterate :attr:`rows`, so ``for row in results`` reads naturally."""
        return iter(self.rows)

    def __len__(self) -> int:
        """The number of :attr:`rows`."""
        return len(self.rows)


#: Traversal children that are neither results nor distances.
_GRAPH_SKIP = frozenset({"Status", "SeriesAncestry"})

#: ``<SeriesAncestry>`` children that carry a simpleInfoType record,
#: mapped to their :class:`SeriesAncestry` attribute.
_ANCESTRY_FIELDS = {
    "Origin": "origin",
    "EpisodeBasicData": "episode",
    "SeasonBasicData": "season",
    "SeriesBasicData": "series",
}


def parse_graph_results(parsed: ParsedResponse) -> GraphResults:
    """Extract a :class:`GraphResults` from a graph-traversal response.

    Unlike :func:`parse_query_results` this expects results as direct
    children of ``<Response>``, which is how the registry actually
    answers ``/object/graph/`` — there is no ``<QueryResults>``
    wrapper. Through v1.2.0 traversals were parsed with
    :func:`parse_query_results`, so every traversal that returned a
    record raised :class:`~eidr.errors.EIDRProtocolError` against the
    live registry; the unit fixtures had invented the wrapper.

    A traversal with no results is not always a success. Measured on
    sandbox2 2026-09-12: ``GetParent`` on a root answers ``Code 18,
    no parent`` and ``GetChildren`` on a leaf answers ``Code 19, no
    children``, both of which reach the caller as
    :class:`~eidr.errors.EIDRRegistryError` before this parser runs.
    ``GetLightweightRelationships`` on a record with none answers
    ``Code 0`` and an empty body instead, and that parses here to a
    :class:`GraphResults` with no rows.

    Args:
        parsed: A :class:`~eidr.client._response.ParsedResponse` from
            a ``graph_traversal`` call.

    Returns:
        The populated :class:`GraphResults`.
    """
    from eidr.models.content import ContentRecord

    def _record(elem: _Element, *, relabel: bool = False) -> ContentRecord:
        # ContentRecord recognizes a handful of wrapper element names,
        # and SimpleMetadata is the one these carry the shape of. The
        # <SeriesAncestry> children are simpleInfoType too but are
        # named <Origin> / <SeasonBasicData> / ..., so relabel a COPY
        # before parsing; mutating the original would corrupt the tree
        # the caller reaches through raw_response.
        target = elem
        if relabel:
            target = copy.deepcopy(elem)
            target.tag = f"{{{_EIDR_NS['eidr']}}}SimpleMetadata"
        xml_bytes = etree.tostring(target, encoding="UTF-8")
        assert isinstance(xml_bytes, bytes)
        return ContentRecord.from_xml(xml_bytes)

    rows: list[GraphRow] = []
    records: list[ContentRecord] = []
    ids: list[str] = []
    pending_rel_type: str | None = None

    for child in parsed.root:
        local = etree.QName(child).localname
        if local in _GRAPH_SKIP:
            continue
        if local == "SimpleMetadata":
            record = _record(child)
            records.append(record)
            rows.append(GraphRow(record=record, eidr_id=str(record.id) if record.id else None))
        elif local == "ID":
            text = (child.text or "").strip()
            if text:
                ids.append(text)
            rows.append(GraphRow(eidr_id=text or None))
        elif local in ("GenerationsAbove", "GenerationsBelow") and rows:
            value = _int_text(child)
            if value is not None and local == "GenerationsAbove":
                rows[-1] = replace(rows[-1], generations_above=value)
            elif value is not None:
                rows[-1] = replace(rows[-1], generations_below=value)
        elif local == "RelationshipType":
            pending_rel_type = (child.text or "").strip()
        elif local == "RelationshipClass" and rows:
            # relationships is a plain list on a frozen dataclass;
            # appending mutates the list, not the row's bindings.
            rows[-1].relationships.append((pending_rel_type or "", (child.text or "").strip()))
            pending_rel_type = None

    ancestry_elem = parsed.root.find("eidr:SeriesAncestry", _EIDR_NS)
    ancestry: SeriesAncestry | None = None
    if ancestry_elem is not None:
        parts: dict[str, ContentRecord] = {}
        for child in ancestry_elem:
            attr = _ANCESTRY_FIELDS.get(etree.QName(child).localname)
            if attr is not None:
                parts[attr] = _record(child, relabel=True)
        ancestry = SeriesAncestry(**parts)
        records.extend(parts.values())

    return GraphResults(
        current_size=len(rows) or len(records),
        total_matches=len(rows) or len(records),
        records=records,
        ids=ids,
        raw_response=parsed,
        rows=rows,
        series_ancestry=ancestry,
    )


def _int_text(elem: _Element) -> int | None:
    """Parse an element's integer text, or ``None`` when it isn't one."""
    if not elem.text:
        return None
    try:
        return int(elem.text.strip())
    except ValueError:
        return None
