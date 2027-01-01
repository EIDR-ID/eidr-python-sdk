"""Multi-operation (batch) requests to the EIDR Registration Service.

Every ``POST /register/`` body is a batch: a ``<Request>`` holding one
to one hundred ``<Operation>`` elements (``api.xsd`` ``requestType``,
``maxOccurs="100"``; the Java SDK's ``Limits.MAX_BATCH_REQUEST``). A
single-operation call is a batch of one. What the registry does with a
batch (REST API Reference v2.3 §2, Programmer's Guide "Write
Operations", and the sandbox2 probe of 2026-09-07):

1. All operations in one request must be of the same type (Create,
   Modify, Delete, Alias, Promote, Add/Remove/ReplaceRelationship).
   Mixed types are rejected with request code 3 ``invalid request``.
2. A request with more than one operation must be sent with
   ``Immediate-Response: false``; immediate mode is rejected for
   multi-operation batches (code 3). Every batch method here is
   therefore asynchronous and returns a :class:`BatchToken`.
3. Operations within a batch execute in undefined order; operation
   tokens are issued in submission order.
4. Submission returns the batch token in ``<RequestStatus><Token>``
   and ``<RequestStatusResults><BatchStatus>`` code 1 ``batch
   received``. Looking the batch token up returns the
   :class:`~eidr.client.BatchStatus` (received / queued / invalid)
   plus one ``<OperationStatus>`` per operation, each with its own
   system token and a status *without* details. Looking an operation
   token up returns the full status: code, type, ``DetailsCode``,
   ``Details``, resulting ``ID``, and ``Duplicate`` candidates with
   scores and thresholds. :meth:`BatchToken.operation_results` does
   that second lookup for you.
5. ``userToken`` on ``<Request>`` and on each ``<Operation>`` are
   caller-defined correlation tokens (see
   :func:`~eidr.client._envelope.validate_user_token`); a user token
   can be looked up and canceled like a system token.
6. ``dedupMode`` per operation: ``normal``, ``manual``, ``accept``,
   ``review``; the last two are superparty-only, and all four are
   async-only.

The SDK never splits a batch, never submits batches in parallel, and
never retries a batch POST after the body was sent (that is still
:class:`~eidr.errors.EIDRUncertainWriteError`). Splitting into
batches of at most :data:`~eidr.client._envelope.MAX_BATCH_OPERATIONS`
is the caller's job. Party, user, and service operations have no batch
form — those endpoints are single-record and synchronous.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from eidr.client._async_token import AsyncToken
from eidr.client._envelope import MAX_BATCH_OPERATIONS, DedupeMode, validate_user_token
from eidr.client._operation_result import OperationResult, operation_result_from
from eidr.client._response import (
    BatchStatus,
    OperationStatusEntry,
    ParsedResponse,
    extract_batch_status,
    parse_response,
)
from eidr.client._shared import (
    apply_pre_submission_pipeline,
    check_superparty_gate,
    status_token_path,
)
from eidr.client._token import Token, TokenStatus, classify_entries
from eidr.errors import EIDRProtocolError

if TYPE_CHECKING:
    from eidr.client._async_client import AsyncClient
    from eidr.client._operations import RelationshipType
    from eidr.client._results import CancellationResult
    from eidr.models.content import ContentRecord


# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = [
    "AsyncBatchToken",
    "BatchPoll",
    "BatchToken",
    "PreparedBatch",
    "build_batch_operations",
    "prepare_batch",
]

_NS = {"eidr": "http://www.eidr.org/schema"}

#: Page size for batch-token status lookups: the largest batch the
#: registry accepts, so every poll of any batch is one round trip. The
#: registry honors it: on sandbox2 ``pageSize=100`` answered
#: ``CurrentSize`` 100 on a registrant lookup (2026-12-03) and 30 on a
#: 30-operation batch's token lookup, against 25 at ``pageSize=25``
#: (2026-12-04, tests/test_batch_paging_captured.py). The single-token
#: lookup's 25 cost a 100-operation batch four GETs per poll. The paging loop in
#: ``poll`` stays as the fallback for a registry that caps pages lower.
_BATCH_PAGE_SIZE = MAX_BATCH_OPERATIONS

_SUPERPARTY_ONLY_MODES = frozenset({DedupeMode.ACCEPT, DedupeMode.REVIEW})


# ─── preparation (shared by Client and AsyncClient) ─────────────────────────


@dataclass(frozen=True)
class PreparedBatch:
    """A validated batch ready for :func:`~eidr.client._envelope.build_request_envelope`."""

    operations_xml: list[str]
    dedupe_modes: list[DedupeMode | None] | None
    request_token: str | None
    operation_tokens: list[str | None] | None


def prepare_batch(
    operations_xml: Sequence[str],
    *,
    dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None,
    request_token: str | None,
    operation_tokens: Sequence[str | None] | None,
    enforce_superparty_gate: bool,
    superparty_id: str,
    caller_party_id: str | None,
    operation: str,
) -> PreparedBatch:
    """Apply the client-side batch rules before any HTTP.

    * 1 ≤ ``len(operations_xml)`` ≤ :data:`MAX_BATCH_OPERATIONS`, else
      ``ValueError`` — the SDK does not split batches.
    * ``operation_tokens``, when given, has one entry per operation
      (entries may be ``None``); every token and ``request_token`` is
      checked by :func:`~eidr.client._envelope.validate_user_token`,
      and duplicate tokens within the call raise ``ValueError``.
    * ``dedupe_mode`` is one mode for every operation or a
      per-operation sequence; ``accept`` and ``review`` are refused
      with :class:`~eidr.errors.EIDRSDKPolicyError` unless the
      client's party is the superparty (the same gate as party writes,
      the same ``enforce_superparty_gate=False`` bypass).
    """
    ops = list(operations_xml)
    n = len(ops)
    if n < 1:
        raise ValueError("A batch needs at least one operation.")
    if n > MAX_BATCH_OPERATIONS:
        raise ValueError(
            f"A batch holds at most {MAX_BATCH_OPERATIONS} operations, got {n}. "
            f"Split the input; the SDK does not split batches."
        )
    if any(not op or not op.strip() for op in ops):
        raise ValueError("Every operation must be non-empty XML.")

    if request_token is not None:
        validate_user_token(request_token, param_name="request_token")

    tokens: list[str | None] | None = None
    if operation_tokens is not None:
        tokens = list(operation_tokens)
        if len(tokens) != n:
            raise ValueError(
                f"operation_tokens must have one entry per operation ({n}), got {len(tokens)}."
            )
        seen: set[str] = set()
        for i, tok in enumerate(tokens):
            if tok is None:
                continue
            validate_user_token(tok, param_name=f"operation_tokens[{i}]")
            if tok in seen or tok == request_token:
                raise ValueError(f"Duplicate user token {tok!r} in one batch.")
            seen.add(tok)

    modes: list[DedupeMode | None] | None = None
    if dedupe_mode is not None:
        if isinstance(dedupe_mode, DedupeMode):
            modes = [dedupe_mode] * n
        else:
            modes = list(dedupe_mode)
            if len(modes) != n:
                raise ValueError(
                    f"dedupe_mode must be one mode or one entry per operation ({n}), "
                    f"got {len(modes)}."
                )
        if any(m in _SUPERPARTY_ONLY_MODES for m in modes if m is not None):
            check_superparty_gate(
                enforce=enforce_superparty_gate,
                superparty_id=superparty_id,
                caller_party_id=caller_party_id or "",
                operation=f"{operation} with dedupe_mode accept/review",
            )

    return PreparedBatch(
        operations_xml=ops,
        dedupe_modes=modes,
        request_token=request_token,
        operation_tokens=tokens,
    )


def build_batch_operations(
    kind: str,
    items: Sequence[Any],
    *,
    validate: bool = False,
    normalize: bool = False,
    strip_empty: bool = False,
) -> list[str]:
    """Turn the typed inputs of a batch method into inner operation XML.

    ``kind`` selects the operation: ``create`` / ``modify`` take
    :class:`~eidr.models.content.ContentRecord` instances (with the same
    optional pre-submission pipeline as :meth:`Client.register`);
    ``delete`` / ``promote`` take IDs; ``alias`` takes
    ``(source_id, target_id)`` pairs; ``add_relationship`` /
    ``replace_relationship`` take ``(source_id, RelationshipType,
    info_xml)``; ``remove_relationship`` takes ``(source_id,
    RelationshipType)`` or ``(source_id, RelationshipType, target_id)``.
    """
    from eidr.client._operations import (
        build_add_relationship,
        build_alias,
        build_create,
        build_delete,
        build_modify,
        build_promote,
        build_remove_relationship,
        build_replace_relationship,
    )
    from eidr.client._shared import coerce_id_to_str

    ops: list[str] = []
    if kind in ("create", "modify"):
        for i, record in enumerate(items):
            rec: ContentRecord = record
            if kind == "modify" and rec.id is None:
                raise ValueError(f"modify_batch: records[{i}] has no id; Modify needs one.")
            rec = apply_pre_submission_pipeline(
                rec,
                validate=validate,
                normalize=normalize,
                strip_empty=strip_empty,
                # Spelled out so the type checker sees a SubmissionMode, not str.
                submission_mode="create" if kind == "create" else "modify",
            )
            xml = rec.to_xml(xml_declaration=False)
            if kind == "create":
                ops.append(build_create(xml, rec.creation_type))
            else:
                ops.append(build_modify(xml, str(rec.id), rec.creation_type))
        return ops

    if kind in ("delete", "promote"):
        builder = build_delete if kind == "delete" else build_promote
        return [builder(coerce_id_to_str(i, param_name="ids[]")) for i in items]

    if kind == "alias":
        for pair in items:
            src, tgt = pair
            ops.append(
                build_alias(
                    coerce_id_to_str(src, param_name="source_id"),
                    coerce_id_to_str(tgt, param_name="target_id"),
                )
            )
        return ops

    if kind in ("add_relationship", "replace_relationship"):
        rel_builder = (
            build_add_relationship if kind == "add_relationship" else build_replace_relationship
        )
        for item in items:
            src, rel, info_xml = item
            rel_type: RelationshipType = rel
            ops.append(
                rel_builder(coerce_id_to_str(src, param_name="source_id"), rel_type, info_xml)
            )
        return ops

    if kind == "remove_relationship":
        for item in items:
            if len(item) == 2:
                src, rel = item
                target = None
            else:
                src, rel, target = item
            ops.append(
                build_remove_relationship(
                    coerce_id_to_str(src, param_name="source_id"),
                    rel,
                    target_id=(
                        coerce_id_to_str(target, param_name="target_id")
                        if target is not None
                        else None
                    ),
                )
            )
        return ops

    raise ValueError(f"Unknown batch kind {kind!r}")  # pragma: no cover


# ─── poll aggregation ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class BatchPoll:
    """One look at a batch: its :class:`BatchStatus` and every operation's verdict.

    Attributes:
        batch_status: The ``<BatchStatus>`` the registry reported, or
            ``None`` when the response carried none.
        operations: One :class:`~eidr.client.OperationStatusEntry` per
            operation the registry has listed so far, in registry
            order (submission order in practice). Empty until the batch
            has been queued.
        status: The aggregate verdict — FAILURE if the batch is
            invalid; otherwise PENDING while any operation is still
            pending, none are listed yet, or fewer are listed than the
            token submitted; otherwise FAILURE if any operation failed,
            else SUCCESS.
        responses: Every page fetched for this poll, first page first.
    """

    batch_status: BatchStatus | None
    operations: list[OperationStatusEntry]
    status: TokenStatus
    responses: list[ParsedResponse] = field(repr=False, default_factory=list)

    @property
    def terminal(self) -> bool:
        """``True`` when every operation has a verdict (or the batch is invalid)."""
        return self.status is not TokenStatus.PENDING

    @property
    def pending(self) -> list[OperationStatusEntry]:
        """The operations still awaiting a verdict."""
        return [op for op in self.operations if not op.terminal]

    @property
    def operation_tokens(self) -> list[str]:
        """System tokens of the listed operations, in registry order."""
        return [op.token for op in self.operations if op.token]


def _aggregate(pages: list[ParsedResponse], *, expected: int = 0) -> BatchPoll:
    """One :class:`BatchPoll` from every page of a status lookup.

    ``expected`` is the number of operations submitted, when known (a
    token rebuilt from its string has 0): until that many are listed,
    the batch is PENDING, as :func:`_absorb` waits for the same count
    before it caches the operation tokens.
    """
    batch_status = next((s for s in (extract_batch_status(p) for p in pages) if s), None)
    entries = [
        OperationStatusEntry.from_element(op)
        for page in pages
        for op in page.operation_status_elements()
    ]
    if batch_status is BatchStatus.INVALID:
        status = TokenStatus.FAILURE
    elif not entries or len(entries) < expected or any(not entry.terminal for entry in entries):
        # A batch is done only when every listed operation has a verdict.
        # classify_entries() puts FAILURE first, which is right for the
        # final verdict but, before 1.5.0, ended wait() at the first
        # refusal while other operations were still pending.
        status = TokenStatus.PENDING
    else:
        status = classify_entries(entries, batch_status=batch_status)
    return BatchPoll(batch_status=batch_status, operations=entries, status=status, responses=pages)


def _total_matches(page: ParsedResponse) -> int | None:
    el = page.root.find(".//eidr:RequestStatusResults/eidr:TotalMatches", _NS)
    if el is None or not el.text:
        return None
    try:
        return int(el.text.strip())
    except ValueError:
        return None


def _page_path(token: str, page_number: int) -> str:
    # The status_lookup GET shape (one builder in _shared), with the
    # batch page size instead of the single-token 25.
    return status_token_path(token, page_number=page_number, page_size=_BATCH_PAGE_SIZE)


def _needs_next_page(page: ParsedResponse, seen: int) -> bool:
    ops = len(page.operation_status_elements())
    if ops == 0:
        # An empty page ends the walk whatever TotalMatches says, so a
        # registry that over-reports cannot make poll() loop.
        return False
    total = _total_matches(page)
    if total is not None:
        # TotalMatches is authoritative: a registry that caps the page
        # below _BATCH_PAGE_SIZE still gets the rest of the batch read.
        return seen < total
    return ops >= _BATCH_PAGE_SIZE


def _absorb(token: BatchToken | AsyncBatchToken, batch: BatchPoll) -> None:
    """Record one poll's result on either token class.

    Module-level, not a shared method, so the two token classes (one a
    slots dataclass) need no common base beyond their own: see the
    gh-90562 note in :meth:`BatchToken.operation_statuses`.
    """
    token.last_batch = batch
    token.last_response = batch.responses[0]
    token.status = batch.status
    if (
        token._system_tokens is None
        and batch.operations
        and (token.operation_count == 0 or len(batch.operations) >= token.operation_count)
    ):
        token._system_tokens = batch.operation_tokens


def _lookup_tokens(batch: BatchPoll) -> list[str]:
    """The operation tokens whose own status lookup holds their details.

    None for an invalid batch: no operation was ever queued, so every
    result is built from the batch response instead.
    """
    if batch.batch_status is BatchStatus.INVALID:
        return []
    return [entry.token for entry in batch.operations if entry.token]


def _assemble_results(
    batch: BatchPoll,
    responses: dict[str, ParsedResponse],
    user_tokens: list[str | None],
) -> list[OperationResult]:
    """One :class:`OperationResult` per operation, from fetched lookups.

    Pure, so the sync and async tokens share it and differ only in how
    they fill ``responses`` (operation token -> its status lookup).
    """
    results: list[OperationResult] = []
    for i, entry in enumerate(batch.operations):
        user_token = user_tokens[i] if i < len(user_tokens) else None
        response = responses.get(entry.token) if entry.token else None
        if response is not None:
            entries = [
                OperationStatusEntry.from_element(op) for op in response.operation_status_elements()
            ]
            status = classify_entries(entries) if entries else TokenStatus.PENDING
        else:
            response = batch.responses[0]
            status = TokenStatus.FAILURE
        results.append(operation_result_from(response, status=status, user_token=user_token))
    if not results and batch.batch_status is BatchStatus.INVALID:
        results.append(operation_result_from(batch.responses[0], status=TokenStatus.FAILURE))
    return results


# ─── tokens ──────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class BatchToken(Token):
    """Handle to a multi-operation write, polled as a unit.

    Returned by the ``*_batch`` methods of :class:`~eidr.client.Client`.
    A :class:`~eidr.client.Token` whose :meth:`poll` fetches every page
    of the batch's status lookup, aggregates the per-operation verdicts
    (see :class:`BatchPoll`), and caches the operations' system tokens
    in submission order.

    :meth:`wait` (inherited) completes when every operation is terminal
    or the batch is invalid; ``duplicate`` counts as terminal SUCCESS,
    ``rejected`` (including canceled writes) as terminal FAILURE — see
    :func:`~eidr.client._token.classify_operation`.

    Attributes:
        request_token: The caller's request-level user token, if any.
        operation_tokens_user: The caller's per-operation user tokens
            in submission order (``None`` where none was given).
        operation_count: Number of operations submitted.
        last_batch: The :class:`BatchPoll` from the most recent poll.
    """

    request_token: str | None = None
    operation_tokens_user: list[str | None] = field(default_factory=list)
    operation_count: int = 0
    last_batch: BatchPoll | None = field(default=None, repr=False)
    _system_tokens: list[str] | None = field(default=None, repr=False)

    def poll(self) -> TokenStatus:
        """One status lookup of the batch (all pages); updates cached state."""
        if self._client is None:
            raise EIDRProtocolError(
                f"BatchToken {self.value!r} has no associated Client; call attach(client) first."
            )
        # Every page, the first included, is fetched at the batch page
        # size: status_lookup() would ask for the single-token 25.
        body = self._client._transport.get(_page_path(self.value, 1))
        pages = [parse_response(body, operation=f"status_lookup {self.value}")]
        seen = len(pages[0].operation_status_elements())
        page_number = 1
        while _needs_next_page(pages[-1], seen):
            page_number += 1
            body = self._client._transport.get(_page_path(self.value, page_number))
            page = parse_response(body, operation=f"status_lookup {self.value} page {page_number}")
            pages.append(page)
            seen += len(page.operation_status_elements())
        _absorb(self, _aggregate(pages, expected=self.operation_count))
        return self.status

    def batch_poll(self) -> BatchPoll:
        """Poll and return the full :class:`BatchPoll` instead of the aggregate status."""
        self.poll()
        assert self.last_batch is not None
        return self.last_batch

    def operation_statuses(self) -> list[OperationStatusEntry]:
        """Per-operation verdicts from the last poll (all pages)."""
        if self.last_batch is not None:
            return list(self.last_batch.operations)
        # Explicit base, not zero-arg super(): this is a slots=True dataclass,
        # and before 3.13 the decorator replaces the class while the method's
        # __class__ cell keeps the discarded original, so super() raises
        # "obj must be an instance or subtype of type" (CPython gh-90562,
        # never backported to 3.11/3.12). Found by CI on 2026-10-11.
        return Token.operation_statuses(self)

    def operation_tokens(self) -> list[str]:
        """System tokens of the operations, in submission order.

        Polls once if the batch has not yet been looked up. Empty until
        the registry has listed the operations (i.e. while the batch is
        merely received).
        """
        if self._system_tokens is None:
            self.poll()
        return list(self._system_tokens or [])

    def operation_results(self, *, timeout: float | None = None) -> list[OperationResult]:
        """Wait for the batch, then return one :class:`OperationResult` per operation.

        Each result comes from looking up that operation's own token,
        which is where the registry reports ``Details``,
        ``DetailsCode``, the resulting ``ID``, and duplicate candidates
        with scores; the batch-level lookup lists statuses without
        details. ``user_token`` on each result is the caller's token
        for that position, when one was given. For an invalid batch
        (no operations were ever queued) every result is FAILURE and
        built from the batch response.

        Args:
            timeout: Seconds to wait for every operation to become
                terminal. ``None`` waits indefinitely.

        Raises:
            EIDRTimeoutError: The batch was still pending at the
                deadline. Poll again later; the token stays valid.
        """
        effective = 10_000_000.0 if timeout is None else timeout
        self.wait(timeout=effective)
        assert self.last_batch is not None and self._client is not None
        batch = self.last_batch
        responses = {t: self._client.status_lookup(t) for t in _lookup_tokens(batch)}
        return _assemble_results(batch, responses, self.operation_tokens_user)

    def cancel(self) -> CancellationResult:
        """Cancel every operation in the batch that has not reached de-duplication."""
        if self._client is None:
            raise EIDRProtocolError(f"BatchToken {self.value!r} has no associated Client.")
        return self._client.cancel_tokens([self.value])

    def to_async(self, async_client: AsyncClient) -> AsyncBatchToken:
        """Convert to an :class:`AsyncBatchToken` bound to ``async_client``."""
        tok = AsyncBatchToken(
            value=self.value,
            _client=async_client,
            status=self.status,
            last_response=self.last_response,
            request_token=self.request_token,
            operation_tokens_user=list(self.operation_tokens_user),
            operation_count=self.operation_count,
            last_batch=self.last_batch,
        )
        tok._system_tokens = self._system_tokens
        return tok


@dataclass
class AsyncBatchToken(AsyncToken):
    """Async counterpart of :class:`BatchToken`; see it for semantics."""

    request_token: str | None = None
    operation_tokens_user: list[str | None] = field(default_factory=list)
    operation_count: int = 0
    last_batch: BatchPoll | None = field(default=None, repr=False)
    _system_tokens: list[str] | None = field(default=None, repr=False)

    async def poll(self) -> TokenStatus:
        """One status lookup of the batch (all pages); updates cached state."""
        if self._client is None:
            raise EIDRProtocolError(
                f"AsyncBatchToken {self.value!r} has no associated AsyncClient; "
                f"call attach(client) first."
            )
        # First page at the batch page size too; see BatchToken.poll.
        body = await self._client._transport.get(_page_path(self.value, 1))
        pages = [parse_response(body, operation=f"status_lookup {self.value}")]
        seen = len(pages[0].operation_status_elements())
        page_number = 1
        while _needs_next_page(pages[-1], seen):
            page_number += 1
            body = await self._client._transport.get(_page_path(self.value, page_number))
            page = parse_response(body, operation=f"status_lookup {self.value} page {page_number}")
            pages.append(page)
            seen += len(page.operation_status_elements())
        _absorb(self, _aggregate(pages, expected=self.operation_count))
        return self.status

    async def batch_poll(self) -> BatchPoll:
        """Poll and return the full :class:`BatchPoll`."""
        await self.poll()
        assert self.last_batch is not None
        return self.last_batch

    def operation_statuses(self) -> list[OperationStatusEntry]:
        """Per-operation verdicts from the last poll (all pages)."""
        if self.last_batch is not None:
            return list(self.last_batch.operations)
        return super().operation_statuses()

    async def operation_tokens(self) -> list[str]:
        """System tokens of the operations, in submission order."""
        if self._system_tokens is None:
            await self.poll()
        return list(self._system_tokens or [])

    async def operation_results(self, *, timeout: float | None = None) -> list[OperationResult]:
        """Wait for the batch, then one :class:`OperationResult` per operation.

        See :meth:`BatchToken.operation_results`.
        """
        effective = 10_000_000.0 if timeout is None else timeout
        await self.wait(timeout=effective)
        assert self.last_batch is not None and self._client is not None
        batch = self.last_batch
        # One lookup at a time, in order, as the sync token does.
        responses = {t: await self._client.status_lookup(t) for t in _lookup_tokens(batch)}
        return _assemble_results(batch, responses, self.operation_tokens_user)

    async def cancel(self) -> CancellationResult:
        """Cancel every operation in the batch that has not reached de-duplication."""
        if self._client is None:
            raise EIDRProtocolError(
                f"AsyncBatchToken {self.value!r} has no associated AsyncClient."
            )
        return await self._client.cancel_tokens([self.value])
