"""Typed view of a status-lookup response page.

The four ``status_lookup*`` methods return a
:class:`~eidr.client._response.ParsedResponse` whose page-level fields
are raw lxml. The per-operation model was already typed —
:class:`~eidr.client._response.OperationStatusEntry`,
:class:`~eidr.client._response.DuplicateCandidate` and
:class:`~eidr.client._response.BatchStatus` — but nothing wrapped the
page around them, so every caller re-walked ``<RequestStatus>`` and
``<RequestStatusResults>`` for the echo, the counters and the batch
verdict. :func:`parse_status_page` does that once.

Wire shape, captured from sandbox2 on 2026-09-12::

    <Response>
      <Status><Code>0</Code><Type>success</Type></Status>
      <RequestStatus>
        <UserID>10.5238/example-user</UserID>
        <PageNumber>2</PageNumber>
        <PageSize>2</PageSize>
      </RequestStatus>
      <RequestStatusResults>
        <CurrentSize>2</CurrentSize>
        <TotalMatches>31</TotalMatches>
        <OperationStatus>
          <Token>1789084749612004238</Token>
          <Status><Code>0</Code><Type>success</Type></Status>
          <ID>10.5240/3E90-ED8A-5A8A-AC99-74F1-Q</ID>
        </OperationStatus>
      </RequestStatusResults>
    </Response>

``<RequestStatus>`` echoes whichever selector the request used — a
``<Token>``, or a ``<UserID>`` / ``<Registrant>`` with optional status
and date filters (``api.xsd`` ``requestStatusType``). ``<BatchStatus>``
appears only for batch tokens, and ``<Duplicate>`` only when
de-duplication found candidates.

**This does not change what any client method returns.** Changing a
public return type needs a major version, so ``status_lookup*`` still
hand back a ``ParsedResponse``; pass it through here when you want the
typed page.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from eidr.client._response import (
    BatchStatus,
    OperationStatusEntry,
    ParsedResponse,
)
from eidr.errors import EIDRProtocolError

if TYPE_CHECKING:
    from lxml.etree import _Element

# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = ["RequestEcho", "StatusPage", "parse_status_page"]

_NS = {"eidr": "http://www.eidr.org/schema"}


@dataclass(frozen=True, slots=True)
class RequestEcho:
    """The registry's echo of the status request it answered.

    Useful for confirming what was actually asked — the registry
    applies its own defaults to an omitted page size, and a filter it
    did not understand simply does not come back.

    Exactly one of :attr:`token`, :attr:`user_id` and
    :attr:`registrant` is populated, matching the ``<choice>`` in
    ``api.xsd`` ``requestStatusType``.

    Attributes:
        token: The token looked up, for a single-token request.
        user_id: The user whose operations were listed.
        registrant: The registrant whose operations were listed.
        status_filter: The ``<Status>`` filter the request carried.
        after: The ``<After>`` bound, as the registry echoed it.
        from_: The ``<From>`` bound of an explicit range.
        to: The ``<To>`` bound of an explicit range.
        page_number: The page returned.
        page_size: The page size applied.
    """

    token: str | None = None
    user_id: str | None = None
    registrant: str | None = None
    status_filter: str | None = None
    after: str | None = None
    from_: str | None = None
    to: str | None = None
    page_number: int | None = None
    page_size: int | None = None


@dataclass(frozen=True, slots=True)
class StatusPage:
    """One page of status-lookup results.

    Attributes:
        code: The request-level ``<Status><Code>``. Zero on success;
            a non-zero code would already have raised, so a
            :class:`StatusPage` in hand means the *request* succeeded.
            Whether the *operations* it reports succeeded is a
            separate question, answered per entry.
        status_type: The request-level ``<Status><Type>``.
        details: The request-level ``<Status><Details>``, when present.
        request: The registry's echo of what it was asked.
        current_size: Operations on this page.
        total_matches: Operations across all pages.
        continuation_token: An opaque token for continuing a result
            set too large for ordinary pagination.
        batch_status: The batch's own verdict, for a batch token.
            ``None`` for a single operation or a per-user listing.
            Note that ``QUEUED`` is terminal for the batch while its
            operations are still running — see
            :class:`~eidr.client.BatchStatus`.
        batch_code: The raw ``<BatchStatus><Code>``, which is present
            even when the ``<Type>`` is one this SDK does not know.
        batch_details: The ``<BatchStatus><Details>`` text.
        entries: The page's operations, in registry order.
        raw_response: The envelope this was parsed from.
    """

    code: int | None = None
    status_type: str | None = None
    details: str | None = None
    request: RequestEcho | None = None
    current_size: int = 0
    total_matches: int = 0
    continuation_token: str | None = None
    batch_status: BatchStatus | None = None
    batch_code: int | None = None
    batch_details: str | None = None
    entries: list[OperationStatusEntry] = field(default_factory=list)
    raw_response: ParsedResponse | None = None

    def __iter__(self) -> Iterator[OperationStatusEntry]:
        """Iterate :attr:`entries`."""
        return iter(self.entries)

    def __len__(self) -> int:
        """The number of :attr:`entries` on this page."""
        return len(self.entries)

    @property
    def has_more_pages(self) -> bool:
        """``True`` when pages remain after this one.

        Computed from the echoed page number and size rather than
        from ``current_size``, which is short on the last page and
        would otherwise read as "more to come".
        """
        echo = self.request
        if echo is None or echo.page_number is None or echo.page_size is None:
            return False
        return echo.page_number * echo.page_size < self.total_matches

    @property
    def all_terminal(self) -> bool:
        """``True`` when every operation on this page has a verdict.

        An empty page is vacuously terminal, so check :attr:`entries`
        as well if that distinction matters to you.
        """
        return all(entry.terminal for entry in self.entries)

    @property
    def pending(self) -> list[OperationStatusEntry]:
        """The entries the registry has not yet reached a verdict on."""
        return [entry for entry in self.entries if not entry.terminal]


def parse_status_page(parsed: ParsedResponse) -> StatusPage:
    """Extract a :class:`StatusPage` from a status-lookup response.

    Args:
        parsed: The :class:`ParsedResponse` from any of
            ``status_lookup``, ``status_lookup_by_user``,
            ``status_lookup_by_registrant`` or
            ``status_lookup_superparty``.

    Returns:
        The populated :class:`StatusPage`.

    Raises:
        EIDRProtocolError: When the envelope has no
            ``<RequestStatusResults>`` — an unexpected shape, not an
            empty page. An empty page still carries the element, with
            ``<CurrentSize>0</CurrentSize>``.
    """
    root = parsed.root
    results = root.find("eidr:RequestStatusResults", _NS)
    if results is None:
        raise EIDRProtocolError(
            "Expected a <RequestStatusResults> element in the status response, "
            "but none was found. An empty page still carries the element with "
            "CurrentSize 0, so this indicates a different response shape; "
            "enable tracing to inspect the raw body."
        )

    batch_el = results.find("eidr:BatchStatus", _NS)
    batch_code: int | None = None
    batch_status: BatchStatus | None = None
    batch_details: str | None = None
    if batch_el is not None:
        batch_code = _int_child(batch_el, "Code")
        batch_details = _text_child(batch_el, "Details")
        type_text = _text_child(batch_el, "Type")
        if type_text is not None:
            try:
                batch_status = BatchStatus(type_text)
            except ValueError:
                batch_status = None
        if batch_status is None and batch_code is not None:
            # The code is the more reliable of the two: an unknown
            # <Type> string still has a code this SDK can map.
            batch_status = BatchStatus.from_code(batch_code)

    status_el = root.find("eidr:Status", _NS)
    entries = [
        OperationStatusEntry.from_element(op) for op in results.findall("eidr:OperationStatus", _NS)
    ]

    return StatusPage(
        code=_int_child(status_el, "Code") if status_el is not None else parsed.status_code,
        status_type=(
            _text_child(status_el, "Type") if status_el is not None else parsed.status_type
        ),
        details=_text_child(status_el, "Details") if status_el is not None else None,
        request=_parse_echo(root.find("eidr:RequestStatus", _NS)),
        current_size=_int_child(results, "CurrentSize") or 0,
        total_matches=_int_child(results, "TotalMatches") or 0,
        continuation_token=_text_child(results, "ContinuationToken"),
        batch_status=batch_status,
        batch_code=batch_code,
        batch_details=batch_details,
        entries=entries,
        raw_response=parsed,
    )


def _parse_echo(el: _Element | None) -> RequestEcho | None:
    """Wrap a ``<RequestStatus>`` element, or ``None`` when absent."""
    if el is None:
        return None
    return RequestEcho(
        token=_text_child(el, "Token"),
        user_id=_text_child(el, "UserID"),
        registrant=_text_child(el, "Registrant"),
        status_filter=_text_child(el, "Status"),
        after=_text_child(el, "After"),
        from_=_text_child(el, "From"),
        to=_text_child(el, "To"),
        page_number=_int_child(el, "PageNumber"),
        page_size=_int_child(el, "PageSize"),
    )


def _text_child(parent: _Element, local_name: str) -> str | None:
    """The stripped text of a child element, or ``None``."""
    child = parent.find(f"eidr:{local_name}", _NS)
    if child is None or not child.text:
        return None
    return child.text.strip() or None


def _int_child(parent: _Element, local_name: str) -> int | None:
    """The integer text of a child element, or ``None`` if absent or not an integer."""
    text = _text_child(parent, local_name)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None
