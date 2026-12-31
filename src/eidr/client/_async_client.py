"""Async connected client for the EIDR REST API.

Mirror of :class:`eidr.client._client.Client`, built on top of
:class:`httpx.AsyncClient`. Every public method that :class:`Client`
exposes synchronously has an ``async def`` counterpart here, with
the same signature and semantics. The machinery under the transport
— envelope builder, operation builders, response parser, query
result parser, codec layer, record models — is shared verbatim
between the two clients.

Design notes
------------

**Separate class, not sync/async polymorphism.** Python can't type
"this method is sync or async depending on the instance," and
method-prefix naming (``aregister``, ``aresolve``) would make
every call site ugly. Two parallel classes let callers import the
one they want and use normal method names. The two classes share
modules, not instances — an :class:`AsyncClient` does not contain a
:class:`Client` and vice versa.

**Tokens are also separate.** :class:`Token` polls sync;
:class:`AsyncToken` polls async. A sync token produced by a
sync-under-load fallback (EIDR REST API §2.1.1) can be converted
to an :class:`AsyncToken` via :meth:`Token.to_async` for callers
who want to ``await`` it from an async workflow. The reverse
conversion is deliberately not offered.

**Tracing stays sync.** The :class:`TraceSink` protocol is
synchronous because all built-in sinks (logger, file, list) are
in-process and don't block. An ``AsyncTraceSink`` protocol for
network-backed sinks could be added later; it's not in scope for
this milestone.

**Context-manager lifecycle.** Always use ``async with`` —
``httpx.AsyncClient`` holds a connection pool that must be closed
with ``await client.aclose()``. Forgetting to close leaks file
descriptors and can log a warning on interpreter shutdown.
"""

from __future__ import annotations

import warnings
from collections.abc import AsyncIterator, Sequence
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING, cast, overload
from urllib.parse import quote

from eidr.client._async_http import _AsyncTransport
from eidr.client._async_token import AsyncToken
from eidr.client._batch import AsyncBatchToken, build_batch_operations, prepare_batch
from eidr.client._envelope import DedupeMode, build_request_envelope, validate_user_token
from eidr.client._http import TransportConfig
from eidr.client._operations import (
    AclType,
    GraphTraversalType,
    RelationshipType,
    ResolutionType,
    build_add_relationship,
    build_alias,
    build_create,
    build_create_party_body,
    build_create_service_body,
    build_create_user_body,
    build_delete,
    build_find_parties,
    build_find_parties_by_name,
    build_find_parties_from_catalog,
    build_find_services,
    build_find_services_by_name,
    build_find_services_from_catalog,
    build_graph_traversal,
    build_modify,
    build_modify_party_body,
    build_modify_service_body,
    build_modify_user_body,
    build_promote,
    build_query,
    build_remove_relationship,
    build_replace_relationship,
    build_status_request,
    build_token_cancellation_request,
)
from eidr.client._query_results import (
    GraphResults,
    QueryResults,
    parse_graph_results,
    parse_query_results,
)
from eidr.client._response import (
    OperationStatusEntry,
    ParsedResponse,
    _extract_first_non_status_child,
    extract_duplicate_id,
    extract_inline_record_xml,
    extract_status_details,
    extract_token,
    parse_response,
    raise_for_operation_status,
)
from eidr.client._results import (
    CancellationResult,
    CredentialValidation,
    PartyQueryResults,
    PendingAcknowledgement,
    ServiceChildrenResults,
    ServiceQueryResults,
    SystemStatus,
)
from eidr.client._shared import (
    DEFAULT_SUPERPARTY_ID,
    _is_registry_status,
    apply_pre_submission_pipeline,
    build_altid_query,
    check_superparty_gate,
    coerce_id_to_str,
    coerce_registry,
    confirm_system_state,
    credential_validation_from,
    embed_party_password,
    id_list_from,
    pending_acknowledgement_from,
    pending_request_xml,
    record_from_parsed,
    refuse_service_reparent,
    require_user_id,
    resolve_query_params,
    resolve_resource_path,
    status_token_path,
    system_control_path,
    user_record_from,
    xml_to_record_codec_dict,
)
from eidr.client._token import TokenStatus
from eidr.client._tracing import TraceSink, resolve_tracing_arg
from eidr.errors import (
    EIDRClientError,
    EIDRNotFoundError,
    EIDRProtocolError,
    EIDRRegistryError,
    EIDRSDKPolicyError,
    EIDRTimeoutError,
)
from eidr.models.enums import CreationType
from eidr.models.party import PartyRecord
from eidr.models.user import UserRecord

if TYPE_CHECKING:
    from eidr.client._operations import (
        AltIdsViewArg,
        DoiKernelViewArg,
        LinkedAltIdsViewArg,
        RecordViewArg,
    )
    from eidr.credentials import Credentials
    from eidr.models import (
        AliasContinuation,
        AlternateIDList,
        KernelMetadata,
        LinkedAlternateIDList,
    )
    from eidr.models._validation import SubmissionMode
    from eidr.models.content import ContentRecord
    from eidr.models.service import ServiceRecord
    from eidr.models.virtual import VirtualFields
    from eidr.registries import Registry

    #: Everything ``resolve()`` can return, across every view.
    ResolveResult = (
        ContentRecord
        | PartyRecord
        | ServiceRecord
        | AliasContinuation
        | AlternateIDList
        | LinkedAlternateIDList
        | KernelMetadata
    )


# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = ["AsyncClient"]


class AsyncClient:
    """Async connected client for an EIDR registry.

    Mirror of :class:`~eidr.client.Client` with identical semantics
    and signatures, differing only in coroutine-ness. See
    :class:`Client` for design rationale, wire-protocol notes, and
    the full list of operations. This docstring covers only the
    async-specific aspects.

    Usage pattern::

        async with AsyncClient(
            registries.SANDBOX2,
            Credentials.load(),
        ) as client:
            record = await client.resolve("10.5240/...")
            token = await client.register(new_record, immediate=False)
            result = await token.operation_result(timeout=120)

    The ``async with`` is required (not just recommended): the
    underlying :class:`httpx.AsyncClient`'s connection pool holds
    file descriptors that must be released via ``aclose``.

    **Read operations:** :meth:`resolve`, :meth:`query`,
    :meth:`graph_traversal`, :meth:`party_query`, :meth:`service_query`,
    :meth:`status_lookup`.

    **Write operations:** :meth:`register`, :meth:`match`,
    :meth:`modify`, :meth:`delete`, :meth:`promote`, :meth:`alias`,
    :meth:`add_relationship`, :meth:`remove_relationship`,
    :meth:`replace_relationship`.

    All methods are ``async def`` and must be awaited.
    """

    __slots__ = (
        "_credentials",
        "_enforce_superparty_gate",
        "_registry",
        "_superparty_id",
        "_trace_sink",
        "_transport",
    )

    def __init__(
        self,
        registry: Registry | str | None = None,
        credentials: Credentials | None = None,
        *,
        transport_config: TransportConfig | None = None,
        tracing: TraceSink | bool | None = None,
        superparty_id: str = DEFAULT_SUPERPARTY_ID,
        enforce_superparty_gate: bool = True,
    ) -> None:
        """Initialize an asynchronous EIDR client.

        See :class:`eidr.client.Client.__init__` for the full
        argument list and the ``registry`` coercion rules
        (Registry instance, registry name, or URL string).
        AsyncClient uses the same gate semantics for
        ``superparty_id`` and ``enforce_superparty_gate``.
        """
        registry = coerce_registry(registry, credentials)
        self._registry = registry
        self._credentials = credentials
        self._superparty_id = superparty_id
        self._enforce_superparty_gate = enforce_superparty_gate
        self._trace_sink = resolve_tracing_arg(tracing)
        self._transport = _AsyncTransport(
            registry=registry,
            credentials=credentials,
            config=transport_config,
            trace_sink=self._trace_sink,
        )

    # ─── lifecycle ──────────────────────────────────────────────────────

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool.

        Idempotent — safe to call more than once. The first call
        closes the pool; subsequent calls are no-ops. The
        ``async with`` protocol guarantees exactly-once close; this
        method is also safe for callers who prefer explicit
        ``try``/``finally`` or teardown helpers that may double-close.
        Matches the idempotence contract on :meth:`Client.close`.
        """
        await self._transport.aclose()

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    @property
    def registry(self) -> Registry:
        """The :class:`~eidr.registries.Registry` this client is bound to."""
        return self._registry

    def _check_superparty_gate(self, operation: str) -> None:
        """Async mirror of :meth:`Client._check_superparty_gate`.

        Note this is a *sync* method even on the async client — the
        gate check is purely client-side (a string comparison plus
        an optional raise) with no I/O, so making it ``async``
        would just force callers to ``await`` for no benefit.
        """
        if not self._enforce_superparty_gate:
            return
        if self._credentials is None:
            raise EIDRSDKPolicyError(
                f"{operation}() requires Superparty credentials but the "
                f"client was constructed without credentials. Provide "
                f"credentials whose Party ID matches the configured "
                f"Superparty ID ({self._superparty_id!r}), or pass "
                f"enforce_superparty_gate=False to disable the gate.",
                policy="superparty_required",
                operation=operation,
                configured_value=None,
                required_value=self._superparty_id,
            )
        check_superparty_gate(
            enforce=True,
            superparty_id=self._superparty_id,
            caller_party_id=self._credentials.party_id,
            operation=operation,
        )

    # ─── read operations ────────────────────────────────────────────────

    @overload
    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: RecordViewArg = ...,
        follow_alias: bool = ...,
    ) -> ContentRecord | PartyRecord | ServiceRecord | AliasContinuation: ...

    @overload
    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: AltIdsViewArg,
        follow_alias: bool = ...,
    ) -> AlternateIDList | AliasContinuation: ...

    @overload
    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: LinkedAltIdsViewArg,
        follow_alias: bool = ...,
    ) -> LinkedAlternateIDList | AliasContinuation: ...

    @overload
    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: DoiKernelViewArg,
        follow_alias: bool = ...,
    ) -> KernelMetadata | AliasContinuation: ...

    @overload
    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str,
        follow_alias: bool = ...,
    ) -> ResolveResult: ...

    async def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str = "Full",
        follow_alias: bool = True,
    ) -> ResolveResult:
        """Resolve an EIDR ID to its registered record.

        Async mirror of :meth:`Client.resolve`. Dispatches to the
        right endpoint based on the ID prefix:

        * ``10.5240/...`` → ``/object/{id}`` (Content)
        * ``10.5237/...`` → ``/party/resolve/{id}``
        * ``10.5239/...`` → ``/service/resolve/{id}``

        Args:
            eidr_id: The EIDR ID to resolve.
            resolution_type: A :class:`ResolutionType` enum value, or
                a string accepted by :meth:`ResolutionType.parse`
                (case-insensitive shorthand: ``"full"``, ``"self"``,
                ``"altids"``, etc.). Defaults to
                :attr:`ResolutionType.FULL`. Invalid values raise
                :class:`ValueError` before any network round-trip.
            follow_alias: When ``False``, the registry does not
                chase alias pointers and the returned record may
                itself be an alias. Appended as ``?followAlias=false``.

        Returns:
            A :class:`ContentRecord`, :class:`PartyRecord`, or
            :class:`ServiceRecord` depending on the ID prefix. The
            alternate-ID views return
            :class:`~eidr.models.AlternateIDList` (``altids``) or
            :class:`~eidr.models.LinkedAlternateIDList`
            (``linkedaltids``) instead, and the DOI kernel view
            :class:`~eidr.models.KernelMetadata`. Any view can also
            return an :class:`~eidr.models.AliasContinuation` (see
            ``follow_alias``). The overloads type each view's result
            when ``resolution_type`` is an enum member, its wire
            string, or its lowercase shorthand (since 1.4).

        Raises:
            ValueError: ``resolution_type`` not a recognized value.
        """
        from eidr.client._operations import ResolutionType

        rt = ResolutionType.parse(resolution_type)

        if not rt.has_typed_model:
            raise EIDRClientError(
                f"resolve() has no typed model for the {rt.value!r} view "
                f"(<{rt.response_root}>); use resolve_xml() to fetch it as bytes."
            )
        resource_path = resolve_resource_path(eidr_id)
        params = resolve_query_params(eidr_id, rt, follow_alias=follow_alias)

        body = await self._transport.get(resource_path, params=params)
        parsed = parse_response(body, operation=f"resolve {eidr_id}")
        if parsed.kind != "record":
            raise EIDRProtocolError(
                f"Expected a record response from resolve {eidr_id}, "
                f"got envelope kind={parsed.kind!r} "
                f"(status_code={parsed.status_code}, status_type="
                f"{parsed.status_type!r})."
            )
        return record_from_parsed(parsed)  # type: ignore[return-value]

    async def resolve_party(
        self,
        party_id: str,
        *,
        follow_alias: bool = True,
    ) -> PartyRecord | AliasContinuation:
        """Resolve a Party ID (``10.5237/…``) to its :class:`PartyRecord`.

        Typed wrapper over :meth:`resolve` for callers that know they
        hold a Party ID. GETs ``/party/resolve/{id}``. With
        ``follow_alias=False`` the registry returns the raw alias
        entry, which surfaces as an
        :class:`~eidr.models.AliasContinuation` (root
        ``<PartyAliasContinuation>``, verified on sandbox2 2026-09-07).
        A deleted party resolves to the tombstone ``10.5237/0000-0000``
        ("EIDR Party Tombstone Object"), not to an error.

        The DOI-kernel view of a party is temporarily unavailable
        while the registry replaces its DOI resolution format;
        ``resolve_xml(party_id, resolution_type="doi")`` raises
        :class:`~eidr.errors.EIDRSDKPolicyError`.

        Raises:
            ValueError: ``party_id`` is not a Party ID.
            EIDRProtocolError: The registry returned something other
                than a Party record or alias continuation.
        """
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        if not party_id.startswith("10.5237/"):
            raise ValueError(f"resolve_party() expects a 10.5237/ Party ID, got {party_id!r}")
        record = await self.resolve(party_id, follow_alias=follow_alias)
        from eidr.models import AliasContinuation as _AliasContinuation
        from eidr.models.party import PartyRecord as _PartyRecord

        if not isinstance(record, (_PartyRecord, _AliasContinuation)):
            raise EIDRProtocolError(
                f"resolve_party {party_id}: expected a Party record, got {type(record).__name__}."
            )
        return record

    async def resolve_service(
        self,
        service_id: str,
        *,
        follow_alias: bool = True,
    ) -> ServiceRecord | AliasContinuation:
        """Resolve a Video Service ID (``10.5239/…``) to its :class:`ServiceRecord`.

        Typed wrapper over :meth:`resolve` for callers that know they
        hold a Service ID. GETs ``/service/resolve/{id}``. With
        ``follow_alias=False`` an aliased service surfaces as an
        :class:`~eidr.models.AliasContinuation` (root
        ``<ServiceAliasContinuation>``, verified on sandbox2
        2026-09-07).

        The DOI-kernel view of a service is temporarily unavailable
        while the registry replaces its DOI resolution format;
        ``resolve_xml(service_id, resolution_type="doi")`` raises
        :class:`~eidr.errors.EIDRSDKPolicyError`.

        Raises:
            ValueError: ``service_id`` is not a Service ID.
            EIDRProtocolError: The registry returned something other
                than a Service record or alias continuation.
        """
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        if not service_id.startswith("10.5239/"):
            raise ValueError(f"resolve_service() expects a 10.5239/ Service ID, got {service_id!r}")
        record = await self.resolve(service_id, follow_alias=follow_alias)
        from eidr.models import AliasContinuation as _AliasContinuation
        from eidr.models.service import ServiceRecord as _ServiceRecord

        if not isinstance(record, (_ServiceRecord, _AliasContinuation)):
            raise EIDRProtocolError(
                f"resolve_service {service_id}: expected a Service record, "
                f"got {type(record).__name__}."
            )
        return record

    async def resolve_xml(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str = "Full",
        follow_alias: bool = True,
    ) -> bytes:
        """Resolve an EIDR ID and return the raw registry response.

        Async mirror of :meth:`Client.resolve_xml`. See that method
        for full documentation.
        """
        from eidr.client._operations import ResolutionType

        rt = ResolutionType.parse(resolution_type)

        resource_path = resolve_resource_path(eidr_id)
        params = resolve_query_params(
            eidr_id, rt, follow_alias=follow_alias, operation="resolve_xml"
        )

        body = await self._transport.get(resource_path, params=params)
        parse_response(body, operation=f"resolve_xml {eidr_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    async def resolve_altid(
        self,
        value: str,
        *,
        alt_type: str | None = None,
        domain: str | None = None,
        relation: str | None = None,
        resolution_type: ResolutionType | str = "Full",
        page_size: int = 25,
    ) -> list[ContentRecord]:
        """Resolve one or more records by alternate ID.

        Async mirror of :meth:`Client.resolve_altid`. See that
        method for full documentation; as there, ``resolution_type`` is
        validated but not applied.
        """
        from eidr.client._operations import ResolutionType

        ResolutionType.parse(resolution_type)

        expr = build_altid_query(value, alt_type=alt_type, domain=domain, relation=relation)
        results = await self.query(expr, page_size=page_size)
        return list(results.records)

    async def resolve_altid_xml(
        self,
        value: str,
        *,
        alt_type: str | None = None,
        domain: str | None = None,
        relation: str | None = None,
        resolution_type: ResolutionType | str = "Full",
        page_size: int = 25,
    ) -> list[bytes]:
        """Resolve by alternate ID and return raw XML for each match.

        Async mirror of :meth:`Client.resolve_altid_xml`. See that
        method for full documentation, including the cost: every
        query page first, then one resolve per match, awaited one
        after another.
        """
        from eidr.client._operations import ResolutionType

        ResolutionType.parse(resolution_type)

        expr = build_altid_query(value, alt_type=alt_type, domain=domain, relation=relation)
        ids = [eidr_id async for eidr_id in self.iter_query_ids(expr, page_size=page_size)]
        return [
            await self.resolve_xml(
                eidr_id,
                resolution_type=resolution_type,
                follow_alias=True,
            )
            for eidr_id in ids
        ]

    async def status_lookup(
        self,
        token: str,
        *,
        page_number: int | None = None,
        page_size: int | None = None,
    ) -> ParsedResponse:
        """Fetch the current status of an async operation token.

        Async mirror of :meth:`Client.status_lookup`. Used internally
        by :class:`AsyncToken.poll`; also available as a low-level
        entry point for callers inspecting a token directly.
        Pagination kwargs switch to the POST path (Java parity with
        ``statusLookupViaToken(..., pageNumber, pageSize)``).

        Args:
            token: The registry-issued token string.
            page_number: Optional 1-indexed page number; switches
                to the POST path.
            page_size: Optional page size; switches to the POST path.

        Returns:
            The :class:`ParsedResponse` envelope carrying the current
            status and any per-operation status children.
        """
        if not token or not isinstance(token, str):
            raise ValueError(f"token must be a non-empty string, got {token!r}")

        if page_number is None and page_size is None:
            # /status/token/{token} + required pageNumber (2026-07-14 fix;
            # see sync client for rationale).
            body = await self._transport.get(status_token_path(token))
            return parse_response(body, operation=f"status_lookup {token}")

        body_xml = build_status_request(
            token=token,
            page_number=page_number if page_number is not None else 1,
            page_size=page_size if page_size is not None else 20,
        )
        body = await self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup {token}")

    async def cancel_tokens(self, tokens: Sequence[str]) -> CancellationResult:
        """Cancel pending operations by token before they reach de-duplication.

        POSTs a ``<TokenCancellationRequest>`` to ``/status/`` (the
        ``<Request><Operation>`` wrapper is required; verified on
        sandbox2 2026-09-07, where canceling a just-submitted
        registration returned ``CancelledTokenCount 1`` and the
        operation then read ``rejected`` / ``cancelled``). Operation,
        batch, and caller-defined user tokens may all be named.
        Registrants may cancel their own party's tokens; the
        superparty may cancel any.

        The registry answers status 0 whether or not anything was
        canceled: a token already transmitted to de-duplication,
        already terminal, unknown, or not the caller's simply does not
        appear in the ``cancelled`` list. Read
        :attr:`CancellationResult.not_cancelled` for those.

        Args:
            tokens: One or more token strings.

        Returns:
            A :class:`CancellationResult` naming what was and was not
            canceled.

        Raises:
            ValueError: ``tokens`` is empty or contains an empty token.
            EIDRReadOnlyRegistryError: The registry is read-only.
        """
        requested = [t.strip() for t in tokens]
        body_xml = build_token_cancellation_request(requested)
        body = await self._transport.post("/status/", body_xml, immediate=True)
        parsed = parse_response(body, operation="cancel_tokens")
        return CancellationResult.from_response(parsed, requested=requested)

    async def status_lookup_by_user(
        self,
        user_id: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """List recent operations submitted by a user.

        See :meth:`Client.status_lookup_by_user`.
        """
        user_id = coerce_id_to_str(user_id, param_name="user_id")
        body_xml = build_status_request(
            user_id=user_id,
            page_number=page_number,
            page_size=page_size,
            status=status,
            after=after,
            before=before,
        )
        body = await self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup_by_user {user_id}")

    async def status_lookup_by_registrant(
        self,
        registrant: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """List ops by registrant. See :meth:`Client.status_lookup_by_registrant`."""
        registrant = coerce_id_to_str(registrant, param_name="registrant")
        body_xml = build_status_request(
            registrant=registrant,
            page_number=page_number,
            page_size=page_size,
            status=status,
            after=after,
            before=before,
        )
        body = await self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup_by_registrant {registrant}")

    async def status_lookup_superparty(
        self,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """Superparty-only status lookup. See :meth:`Client.status_lookup_superparty`."""
        body_xml = build_status_request(
            superparty=True,
            page_number=page_number,
            page_size=page_size,
            status=status,
            after=after,
            before=before,
        )
        body = await self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation="status_lookup_superparty")

    async def iter_status_by_user(
        self,
        user_id: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> AsyncIterator[OperationStatusEntry]:
        """Async iterator over status-lookup entries for a user.

        See :meth:`Client.iter_status_by_user` for argument semantics.
        Same contract; async-iteration variant for use with
        ``async for``.
        """
        yielded = 0
        page_number = 1
        while True:
            response = await self.status_lookup_by_user(
                user_id,
                page_number=page_number,
                page_size=page_size,
                status=status,
                after=after,
                before=before,
            )
            ops = response.operation_status_elements()
            if not ops:
                return
            for op in ops:
                yield OperationStatusEntry.from_element(op)
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if len(ops) < page_size:
                return
            page_number += 1

    async def iter_status_by_registrant(
        self,
        registrant: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> AsyncIterator[OperationStatusEntry]:
        """Async iterator over status-lookup entries for a registrant.

        See :meth:`Client.iter_status_by_registrant` for semantics.
        """
        yielded = 0
        page_number = 1
        while True:
            response = await self.status_lookup_by_registrant(
                registrant,
                page_number=page_number,
                page_size=page_size,
                status=status,
                after=after,
                before=before,
            )
            ops = response.operation_status_elements()
            if not ops:
                return
            for op in ops:
                yield OperationStatusEntry.from_element(op)
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if len(ops) < page_size:
                return
            page_number += 1

    async def iter_status_superparty(
        self,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> AsyncIterator[OperationStatusEntry]:
        """Async iterator (Superparty-only) over recent operations.

        See :meth:`Client.iter_status_superparty` for semantics.
        """
        yielded = 0
        page_number = 1
        while True:
            response = await self.status_lookup_superparty(
                page_number=page_number,
                page_size=page_size,
                status=status,
                after=after,
                before=before,
            )
            ops = response.operation_status_elements()
            if not ops:
                return
            for op in ops:
                yield OperationStatusEntry.from_element(op)
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if len(ops) < page_size:
                return
            page_number += 1

    async def iter_status_by_token(
        self,
        token: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
    ) -> AsyncIterator[OperationStatusEntry]:
        """Async iterator over operation-status entries for a token.

        See :meth:`Client.iter_status_by_token` for argument
        semantics. Same contract; async-iteration variant for use
        with ``async for``.
        """
        if not token or not isinstance(token, str):
            raise ValueError(f"token must be a non-empty string, got {token!r}")

        yielded = 0
        page_number = 1
        while True:
            response = await self.status_lookup(
                token,
                page_number=page_number,
                page_size=page_size,
            )
            ops = response.operation_status_elements()
            if not ops:
                return
            for op in ops:
                yield OperationStatusEntry.from_element(op)
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if len(ops) < page_size:
                return
            page_number += 1

    async def modification_base(
        self,
        asset_id: str,
        *,
        creation_type: CreationType,
    ) -> ContentRecord:
        """Fetch a modification-base record. See :meth:`Client.modification_base`."""
        from eidr.models.content import ContentRecord

        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        type_param = f"Create{creation_type.value}"
        body = await self._transport.get(
            f"/object/modificationbase/{asset_id}",
            params={"type": type_param},
        )
        parsed = parse_response(body, operation=f"modification_base {asset_id}")
        if parsed.kind == "record":
            return ContentRecord.from_xml(body)
        record_xml = _extract_first_non_status_child(parsed.root)
        if record_xml is None:
            raise EIDRProtocolError(
                f"modification_base returned a Code 0 envelope with "
                f"no record content (status_code={parsed.status_code}, "
                f"status_type={parsed.status_type!r}). The registry "
                f"is expected to return either a bare record body "
                f"or an envelope wrapping the record alongside Status."
            )
        record = ContentRecord.from_xml(record_xml)
        # See Client.modification_base for why we inject the ID.
        if record.base.get("ID") is None:
            record.base["ID"] = asset_id
        return record

    # ─── write operations ───────────────────────────────────────────────

    async def register(
        self,
        record: ContentRecord,
        *,
        immediate: bool = False,
        dedupe_mode: DedupeMode | None = None,
        wait_timeout: float | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | ContentRecord:
        """Register a new Content record.

        Async mirror of :meth:`Client.register`. Same sync-under-load
        fallback applies (REST API §2.1.1): an ``immediate=True``
        call may return an :class:`AsyncToken` if the registry
        defers to async processing under load.

        See :meth:`Client.register` for full semantics including the
        opt-in pre-submission pipeline (``validate`` / ``normalize`` /
        ``strip_empty``).
        """
        return await self._create_or_match(
            record,
            resource_path="/register/",
            op_name="register",
            immediate=immediate,
            dedupe_mode=dedupe_mode,
            wait_timeout=wait_timeout,
            validate=validate,
            normalize=normalize,
            strip_empty=strip_empty,
            submission_mode="create",
            request_token=request_token,
            operation_token=operation_token,
        )

    async def match(
        self,
        record: ContentRecord,
        *,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> ContentRecord | AsyncToken:
        """Dry-run dedupe check against a Content record.

        Async mirror of :meth:`Client.match`. Always immediate; the
        sync-under-load fallback does not apply to Match per EIDR
        REST API. The returned record is the registry's dedupe
        candidate, not the caller's submission — see
        :meth:`Client.match` for the full distinction.
        """
        return await self._create_or_match(
            record,
            resource_path="/match/",
            op_name="match",
            immediate=True,
            dedupe_mode=None,
            wait_timeout=None,
            validate=validate,
            normalize=normalize,
            strip_empty=strip_empty,
            submission_mode=None,
            request_token=request_token,
            operation_token=operation_token,
        )

    async def _create_or_match(
        self,
        record: ContentRecord,
        *,
        resource_path: str,
        op_name: str,
        immediate: bool,
        dedupe_mode: DedupeMode | None,
        wait_timeout: float | None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
        submission_mode: SubmissionMode = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | ContentRecord:
        """Shared submit path for :meth:`register` and :meth:`match`.

        Applies the optional pre-submission pipeline by delegating
        to :func:`eidr.client._shared.apply_pre_submission_pipeline` —
        the function is shared between sync and async clients (the
        pipeline itself doesn't do any I/O).
        """
        record = apply_pre_submission_pipeline(
            record,
            validate=validate,
            normalize=normalize,
            strip_empty=strip_empty,
            submission_mode=submission_mode,
        )
        creation_type = record.creation_type
        record_xml = record.to_xml(xml_declaration=False)
        inner = build_create(record_xml, creation_type)

        result = await self._submit_write(
            resource_path=resource_path,
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=[dedupe_mode] if dedupe_mode is not None else None,
            wait_timeout=wait_timeout,
            operation_desc=f"{op_name} Content",
            request_token=request_token,
            operation_token=operation_token,
            record_on_success=True,
        )
        if result is None:
            raise EIDRProtocolError(
                f"{op_name} succeeded but the registry returned "
                f"neither a record nor a token. Consider enabling "
                f"tracing to inspect the response."
            )
        return result

    async def modification_base_auto(self, asset_id: str) -> ContentRecord:
        """Async mirror of :meth:`Client.modification_base_auto`."""
        from eidr.models.content import ContentRecord

        record = await self.resolve(asset_id)
        if not isinstance(record, ContentRecord):
            raise EIDRClientError(
                f"{asset_id} resolved to a {type(record).__name__}, not a "
                "ContentRecord. modification_base_auto only supports content "
                "records (Party and Service records have separate workflows)."
            )
        if record.alias_continuation is not None:
            raise EIDRClientError(
                f"{asset_id} is an Alias record (carries <AliasContinuation>); "
                "alias records are not modifiable. Aliases are handled by "
                "the Alias operation, not Modify."
            )
        return await self.modification_base(asset_id, creation_type=record.creation_type)

    async def modify(
        self,
        record: ContentRecord,
        *,
        immediate: bool = False,
        dedupe_mode: DedupeMode | None = None,
        wait_timeout: float | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | ContentRecord:
        """Modify an existing Content record.

        Async mirror of :meth:`Client.modify`. Requires
        ``record.id``. Same sync-under-load fallback as
        :meth:`register`. Same opt-in pre-submission pipeline.
        """
        eidr_id = record.id
        if eidr_id is None:
            raise ValueError(
                "modify() requires record.id to be set; Modify operations "
                "cannot target an unidentified record."
            )
        record = apply_pre_submission_pipeline(
            record,
            validate=validate,
            normalize=normalize,
            strip_empty=strip_empty,
            submission_mode="modify",
        )
        creation_type = record.creation_type
        record_xml = record.to_xml(xml_declaration=False)
        inner = build_modify(record_xml, str(eidr_id), creation_type)
        result = await self._submit_write(
            # /register/, NOT /modify/ (fixed 2026-07-14): Modify is an
            # operation of the EIDR Registration Service (REST API
            # Reference v2.3 §2.3.3 — Create/Modify/Delete/Alias/... all
            # POST to /EIDR/register/). POSTing to /EIDR/modify/ returns
            # an opaque code=3 "invalid request"; verified empirically on
            # sandbox2: the identical envelope succeeds against
            # /register/ (Code 0 + token) and the modification lands.
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=[dedupe_mode] if dedupe_mode is not None else None,
            wait_timeout=wait_timeout,
            operation_desc=f"modify {eidr_id}",
            request_token=request_token,
            operation_token=operation_token,
            record_on_success=True,
        )
        if result is None:
            raise EIDRProtocolError(
                f"modify {eidr_id} succeeded but the registry returned "
                f"neither a record nor a token. Enable tracing for details."
            )
        return result

    async def delete(
        self,
        eidr_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Delete (alias-to-tombstone) a Content record.

        Async mirror of :meth:`Client.delete`. Returns ``None`` on
        immediate success (no body to echo), or an :class:`AsyncToken`
        for async polling.
        """
        inner = build_delete(eidr_id)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"delete {eidr_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    async def promote(
        self,
        eidr_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Promote an InDev record to Valid status.

        Async mirror of :meth:`Client.promote`.
        """
        inner = build_promote(eidr_id)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"promote {eidr_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    async def alias(
        self,
        source_id: str,
        target_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Alias one record to another.

        Async mirror of :meth:`Client.alias`.
        """
        inner = build_alias(source_id, target_id)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"alias {source_id} -> {target_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    async def add_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        info_xml: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Add a lightweight relationship to a record.

        Async mirror of :meth:`Client.add_relationship`.
        """
        inner = build_add_relationship(source_id, relationship_type, info_xml)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=(f"add_relationship {relationship_type.value} on {source_id}"),
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    async def remove_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        *,
        target_id: str | None = None,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Remove lightweight relationships of a given type.

        Async mirror of :meth:`Client.remove_relationship`.
        """
        inner = build_remove_relationship(source_id, relationship_type, target_id=target_id)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=(f"remove_relationship {relationship_type.value} on {source_id}"),
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    async def replace_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        info_xml: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> AsyncToken | None:
        """Atomically replace all relationships of a given type.

        Async mirror of :meth:`Client.replace_relationship`.
        """
        inner = build_replace_relationship(source_id, relationship_type, info_xml)
        result = await self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=(f"replace_relationship {relationship_type.value} on {source_id}"),
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, AsyncToken):
            return result
        return None

    # ─── query operations ───────────────────────────────────────────────

    # ─── batch (multi-operation) writes ─────────────────────────────────

    async def register_batch(
        self,
        records: Sequence[ContentRecord],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
    ) -> AsyncBatchToken:
        """Register up to 100 Content records in one request.

        See :meth:`Client.register_batch`.
        """
        operations = build_batch_operations(
            "create", records, validate=validate, normalize=normalize, strip_empty=strip_empty
        )
        return await self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="register_batch",
        )

    async def modify_batch(
        self,
        records: Sequence[ContentRecord],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
    ) -> AsyncBatchToken:
        """Modify up to 100 Content records in one request.

        See :meth:`Client.modify_batch`.
        """
        operations = build_batch_operations(
            "modify", records, validate=validate, normalize=normalize, strip_empty=strip_empty
        )
        return await self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="modify_batch",
        )

    async def delete_batch(
        self,
        ids: Sequence[str],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Delete (alias-to-tombstone) up to 100 records in one request.

        See :meth:`Client.delete_batch`.
        """
        operations = build_batch_operations("delete", ids)
        return await self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="delete_batch",
        )

    async def promote_batch(
        self,
        ids: Sequence[str],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Promote up to 100 InDev records in one request.

        See :meth:`Client.promote_batch`.
        """
        operations = build_batch_operations("promote", ids)
        return await self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="promote_batch",
        )

    async def alias_batch(
        self,
        pairs: Sequence[tuple[str, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Alias up to 100 records in one request. See :meth:`Client.alias_batch`."""
        operations = build_batch_operations("alias", pairs)
        return await self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="alias_batch",
        )

    async def add_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Add up to 100 lightweight relationships in one request.

        See :meth:`Client.add_relationship_batch`.
        """
        operations = build_batch_operations("add_relationship", items)
        return await self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="add_relationship_batch",
        )

    async def remove_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType] | tuple[str, RelationshipType, str | None]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Remove up to 100 lightweight relationships in one request.

        See :meth:`Client.remove_relationship_batch`.
        """
        operations = build_batch_operations("remove_relationship", items)
        return await self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="remove_relationship_batch",
        )

    async def replace_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Replace up to 100 lightweight relationships in one request.

        See :meth:`Client.replace_relationship_batch`.
        """
        operations = build_batch_operations("replace_relationship", items)
        return await self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="replace_relationship_batch",
        )

    async def submit_batch(
        self,
        operations_xml: Sequence[str],
        *,
        dedupe_modes: Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> AsyncBatchToken:
        """Submit pre-built operation XML as one batch (escape hatch).

        See :meth:`Client.submit_batch`.
        """
        return await self._submit_batch(
            list(operations_xml),
            dedupe_mode=list(dedupe_modes) if dedupe_modes is not None else None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="submit_batch",
        )

    async def _submit_batch(
        self,
        operations_xml: Sequence[str],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None,
        request_token: str | None,
        operation_tokens: Sequence[str | None] | None,
        operation_desc: str,
    ) -> AsyncBatchToken:
        """Validate, envelope, POST (never immediate), and wrap the batch token."""
        prepared = prepare_batch(
            operations_xml,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            enforce_superparty_gate=self._enforce_superparty_gate,
            superparty_id=self._superparty_id,
            caller_party_id=self._credentials.party_id if self._credentials else None,
            operation=operation_desc,
        )
        envelope = build_request_envelope(
            prepared.operations_xml,
            request_user_token=prepared.request_token,
            operation_user_tokens=prepared.operation_tokens,
            dedupe_modes=prepared.dedupe_modes,
        )
        body = await self._transport.post("/register/", envelope, immediate=False)
        parsed = parse_response(body, operation=operation_desc)

        # A token, if there is one, WINS over an operation-level error in
        # the acceptance envelope. Raising here instead would hand the
        # caller one exception naming the first failure and discard both
        # the token and the other operations' statuses — for a batch of a
        # hundred, ninety-nine verdicts lost to report the first. They
        # stay readable through operation_statuses() / last_response.
        #
        # Request-level errors still raise, inside parse_response above:
        # there nothing was queued, so there is nothing to report per
        # operation. Measured on sandbox2 2026-09-20, a malformed or
        # mixed-type batch is exactly that case — Code 9 at the request
        # level, whole batch refused.
        #
        # What the registry does TODAY makes this unreachable: a batch
        # acceptance envelope carries <BatchStatus> and no
        # <OperationStatus> at all (measured, same date; a bad operation
        # is reported later, on the poll, as Code 4 validation error).
        # The ordering is still the right way round, because
        # requestStatusResultsType permits BatchStatus and OperationStatus
        # together, so the shape is schema-legal and a registry that
        # starts sending it must not cost the caller the other verdicts.
        # Raised from a code read by python-tools, 2026-09-20.
        token_value = extract_token(parsed)
        if token_value is None:
            # Nothing to return, so surface the most specific reason
            # available before falling back to the generic complaint.
            raise_for_operation_status(parsed, operation=operation_desc)
            raise EIDRProtocolError(
                f"{operation_desc}: the registry accepted the request but returned "
                f"no batch token. Enable tracing to see the exact response."
            )
        user_tokens = prepared.operation_tokens or [None] * len(prepared.operations_xml)
        tok = AsyncBatchToken(
            value=token_value,
            _client=self,
            request_token=prepared.request_token,
            operation_tokens_user=list(user_tokens),
            operation_count=len(prepared.operations_xml),
        )
        tok.last_response = parsed
        return tok

    async def query(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_number: int = 1,
        page_size: int = 25,
        id_only: bool = False,
        extended_family: bool = False,
    ) -> QueryResults:
        """Run a content-registry query.

        Async mirror of :meth:`Client.query`. Returns a
        :class:`QueryResults` carrying the same pagination metadata
        and records as its sync counterpart.
        """
        inner = build_query(
            expression,
            root_id=root_id,
            page_number=page_number,
            page_size=page_size,
            extended_family=extended_family,
        )
        envelope = build_request_envelope([inner])
        resource_path = "/query/?type=ID" if id_only else "/query/"
        body = await self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parsed = parse_response(body, operation="query")
        return parse_query_results(parsed, page_number=page_number, page_size=page_size)

    async def iter_query(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_size: int = 25,
        max_results: int | None = None,
        extended_family: bool = False,
    ) -> AsyncIterator[ContentRecord]:
        """Async iterator over full-metadata query results.

        See :meth:`Client.iter_query` for argument semantics.
        """
        yielded = 0
        page_number = 1
        while True:
            results = await self.query(
                expression,
                root_id=root_id,
                page_number=page_number,
                page_size=page_size,
                id_only=False,
                extended_family=extended_family,
            )
            if not results.records:
                return
            for record in results.records:
                yield record
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if not results.has_more_pages:
                return
            page_number += 1

    async def iter_query_ids(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_size: int = 25,
        max_results: int | None = None,
        extended_family: bool = False,
    ) -> AsyncIterator[str]:
        """Async iterator over ID-only query results.

        See :meth:`Client.iter_query_ids` for argument semantics.
        """
        yielded = 0
        page_number = 1
        while True:
            results = await self.query(
                expression,
                root_id=root_id,
                page_number=page_number,
                page_size=page_size,
                id_only=True,
                extended_family=extended_family,
            )
            if not results.ids:
                return
            for id_str in results.ids:
                yield id_str
                yielded += 1
                if max_results is not None and yielded >= max_results:
                    return
            if not results.has_more_pages:
                return
            page_number += 1

    async def graph_traversal(
        self,
        operation: GraphTraversalType,
        eidr_id: str,
        *,
        referent_type_filter: str | None = None,
        structural_type_filter: str | None = None,
        relationship_type_filter: str | None = None,
        extended_family: bool = False,
        id_only: bool = False,
    ) -> GraphResults:
        """Walk the EIDR graph relative to a given record.

        Async mirror of :meth:`Client.graph_traversal`.
        """
        inner = build_graph_traversal(
            operation,
            eidr_id,
            referent_type_filter=referent_type_filter,
            structural_type_filter=structural_type_filter,
            relationship_type_filter=relationship_type_filter,
            extended_family=extended_family,
        )
        envelope = build_request_envelope([inner])
        resource_path = "/object/graph/?type=ID" if id_only else "/object/graph/"
        body = await self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parsed = parse_response(body, operation=f"graph_traversal {operation.value} {eidr_id}")
        return parse_graph_results(parsed)

    async def query_xml(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_number: int = 1,
        page_size: int = 25,
        id_only: bool = False,
        extended_family: bool = False,
    ) -> bytes:
        """Run a query and return the registry's verbatim response bytes.

        Async mirror of :meth:`Client.query_xml`.
        """
        inner = build_query(
            expression,
            root_id=root_id,
            page_number=page_number,
            page_size=page_size,
            extended_family=extended_family,
        )
        envelope = build_request_envelope([inner])
        resource_path = "/query/?type=ID" if id_only else "/query/"
        body = await self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parse_response(body, operation="query_xml")
        return body.encode("utf-8") if isinstance(body, str) else body

    async def graph_traversal_xml(
        self,
        operation: GraphTraversalType,
        eidr_id: str,
        *,
        referent_type_filter: str | None = None,
        structural_type_filter: str | None = None,
        relationship_type_filter: str | None = None,
        extended_family: bool = False,
        id_only: bool = False,
    ) -> bytes:
        """Walk the graph and return the verbatim response bytes.

        Async mirror of :meth:`Client.graph_traversal_xml`.
        """
        inner = build_graph_traversal(
            operation,
            eidr_id,
            referent_type_filter=referent_type_filter,
            structural_type_filter=structural_type_filter,
            relationship_type_filter=relationship_type_filter,
            extended_family=extended_family,
        )
        envelope = build_request_envelope([inner])
        resource_path = "/object/graph/?type=ID" if id_only else "/object/graph/"
        body = await self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parse_response(body, operation=f"graph_traversal_xml {operation.value} {eidr_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    async def modification_base_xml(
        self,
        asset_id: str,
        *,
        creation_type: CreationType,
    ) -> bytes:
        """Fetch a modification base as verbatim response bytes.

        Async mirror of :meth:`Client.modification_base_xml`.
        """
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        body = await self._transport.get(
            f"/object/modificationbase/{asset_id}",
            params={"type": f"Create{creation_type.value}"},
        )
        parse_response(body, operation=f"modification_base_xml {asset_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    async def party_query(
        self,
        query_xml: str,
        *,
        full: bool = False,
    ) -> ParsedResponse:
        """Query the Party registry. See :meth:`Client.party_query`."""
        if not query_xml or not query_xml.strip():
            raise ValueError("query_xml must not be empty")
        params = {"type": "full"} if full else None
        body = await self._transport.post(
            "/party/query/",
            query_xml,
            immediate=True,
            requires_writable=False,
            params=params,
        )
        return parse_response(body, operation="party_query")

    async def service_query(
        self,
        query_xml: str,
        *,
        full: bool = False,
    ) -> ParsedResponse:
        """Query the Video Service registry. See :meth:`Client.service_query`."""
        if not query_xml or not query_xml.strip():
            raise ValueError("query_xml must not be empty")
        params = {"type": "full"} if full else None
        body = await self._transport.post(
            "/service/query/",
            query_xml,
            immediate=True,
            requires_writable=False,
            params=params,
        )
        return parse_response(body, operation="service_query")

    # ─── Typed query helpers (M11-B) ─────────────────────────────────────

    async def find_parties(
        self,
        expression: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> PartyQueryResults:
        """Query the Party registry with a query expression.

        Typed wrapper over :meth:`party_query` that posts a
        ``<FindParties>`` body (``api.xsd`` ``expressionPartyQueryType``).
        The expression grammar is the registry's own, e.g.
        ``(/Party/PartyName/DisplayName MovieLabs)``; verified on
        sandbox2 2026-09-07.

        Args:
            expression: The party query expression, passed verbatim
                (XML-escaped only).
            page_number: 1-indexed page number. Default 1.
            page_size: Page size. Default 20.
            continuation_token: Optional continuation token for
                stateful paging across very large result sets.
            full: If true, request full Party records (``?type=full``).
                Default false (ID-only).

        Returns:
            A :class:`PartyQueryResults`, as for
            :meth:`find_parties_by_name`.
        """
        body_xml = build_find_parties(
            expression=expression,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    async def find_parties_by_name(
        self,
        party_name: str,
        *,
        include_alt_names: bool = True,
        role_filter: str | None = None,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> PartyQueryResults:
        """Find Parties matching a name. See :meth:`Client.find_parties_by_name`."""
        body_xml = build_find_parties_by_name(
            party_name=party_name,
            include_alt_names=include_alt_names,
            role_filter=role_filter,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    async def find_parties_from_catalog(
        self,
        party_name: str,
        *,
        role_filter: str | None = None,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> PartyQueryResults:
        """Find catalog Parties. See :meth:`Client.find_parties_from_catalog`."""
        body_xml = build_find_parties_from_catalog(
            party_name=party_name,
            role_filter=role_filter,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    async def find_services(
        self,
        expression: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
    ) -> ServiceQueryResults:
        """Query the Video Service registry with a query expression.

        Typed wrapper over :meth:`service_query` that posts a
        ``<FindServices>`` body (``api.xsd``
        ``expressionServiceQueryType``), e.g.
        ``(/Service/ServiceName/DisplayName tv)``. Verified on sandbox2
        2026-09-07 (2,746 matches for that expression).

        Service query results are always full ``<Service>`` records;
        the registry ignores ``?type=`` on ``/service/query/``, so there
        is no ``full`` parameter here.

        Args:
            expression: The service query expression, passed verbatim
                (XML-escaped only).
            page_number: 1-indexed page number. Default 1.
            page_size: Page size. Default 20.
            continuation_token: Optional continuation token.

        Returns:
            A :class:`ServiceQueryResults`.
        """
        body_xml = build_find_services(
            expression=expression,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.service_query(body_xml)
        return ServiceQueryResults.from_response(response)

    async def find_services_by_name(
        self,
        service_name: str,
        *,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> ServiceQueryResults:
        """Find Services by name. See :meth:`Client.find_services_by_name`."""
        body_xml = build_find_services_by_name(
            service_name=service_name,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.service_query(body_xml, full=full)
        return ServiceQueryResults.from_response(response)

    async def find_services_from_catalog(
        self,
        service_name: str,
        *,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> ServiceQueryResults:
        """Find catalog Services. See :meth:`Client.find_services_from_catalog`."""
        body_xml = build_find_services_from_catalog(
            service_name=service_name,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = await self.service_query(body_xml, full=full)
        return ServiceQueryResults.from_response(response)

    # ─── Party / Video Service write operations ─────────────────────────
    #
    # Async mirror of :class:`Client`'s Party/Service writes — see
    # the sync class for full design notes and the wire-shape
    # rationale (asymmetric Create/Modify wrapper element names,
    # bare-element body without ``<Operations>`` envelope).

    async def create_service(
        self,
        record: ServiceRecord,
        *,
        wait_timeout: float | None = None,
    ) -> ServiceRecord | AsyncToken | None:
        """Create a new Video Service record. See :meth:`Client.create_service`."""
        body_xml = build_create_service_body(record.to_xml())
        return cast(
            "ServiceRecord | AsyncToken | None",
            await self._submit_admin(
                resource_path="/service/create/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"create_service {record.id or '<new>'}",
                record_kind="service",
            ),
        )

    async def modify_service(
        self,
        record: ServiceRecord,
        *,
        wait_timeout: float | None = None,
    ) -> ServiceRecord | AsyncToken | None:
        """Modify a Video Service record. See :meth:`Client.modify_service`."""
        if not record.id:
            raise ValueError(
                "modify_service requires record.id to be set; "
                "the registry needs to know which service to modify."
            )
        body_xml = build_modify_service_body(record.to_xml())
        return cast(
            "ServiceRecord | AsyncToken | None",
            await self._submit_admin(
                resource_path="/service/modify/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"modify_service {record.id}",
                record_kind="service",
            ),
        )

    async def delete_service(self, service_id: str) -> None:
        """Delete a Video Service. See :meth:`Client.delete_service`."""
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = await self._transport.post(f"/service/delete/{service_id}", "", immediate=True)
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"delete_service {service_id}")

    async def alias_service(self, source_id: str, target_id: str) -> None:
        """Alias a service to another. See :meth:`Client.alias_service`."""
        source_id = coerce_id_to_str(source_id, param_name="source_id")
        target_id = coerce_id_to_str(target_id, param_name="target_id")
        body = await self._transport.post(
            f"/service/alias/{source_id}",
            "",
            immediate=True,
            params={"target": target_id},
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"alias_service {source_id} -> {target_id}")

    async def set_service_parent(self, service_id: str, parent_id: str) -> None:
        """DEPRECATED; always refuses. See :meth:`Client.set_service_parent`."""
        warnings.warn(
            "AsyncClient.set_service_parent() is deprecated: the registry has no "
            "reparent-service operation (POST /service/parent/ answers code 3 "
            "invalid request; verified 2026-09-12). Set the Parent field of the "
            "service record and call modify_service() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        parent_id = coerce_id_to_str(parent_id, param_name="parent_id")
        refuse_service_reparent(service_id, parent_id, operation="set_service_parent")

    async def service_children(
        self,
        service_id: str,
        *,
        include_inactive: bool = False,
    ) -> ServiceChildrenResults:
        """List a service's children. See :meth:`Client.service_children`."""
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = await self._transport.get(
            f"/service/children/{service_id}",
            params={"all": "true" if include_inactive else "false"},
        )
        try:
            parsed = parse_response(body, operation=f"service_children {service_id}")
        except EIDRRegistryError as exc:
            # Code 19 "no children" is the registry's answer for a leaf
            # service, not a failure (api-common.xsd statusTypeType; verified
            # on resolve.eidr.org, 10.5239/6C21-2D32, 2026-09-10).
            if _is_registry_status(exc, 19, "no children"):
                return ServiceChildrenResults(service_id=service_id)
            raise
        return ServiceChildrenResults.from_response(parsed, service_id=service_id)

    async def service_parent(self, service_id: str) -> ServiceRecord | None:
        """Return a service's parent, or ``None``. See :meth:`Client.service_parent`."""
        from eidr.models.service import ServiceRecord

        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = await self._transport.get(f"/service/parent/{service_id}")
        try:
            parsed = parse_response(body, operation=f"service_parent {service_id}")
        except EIDRRegistryError as exc:
            # Code 18 "no parent" is the registry's own enumerated answer
            # for a root-level service (api-common.xsd statusTypeType;
            # verified on resolve.eidr.org, 10.5239/1575-4C9C, 2026-09-10).
            if _is_registry_status(exc, 18, "no parent"):
                return None
            raise
        except EIDRNotFoundError as exc:
            # See Client.service_parent for the disambiguation logic.
            details = (getattr(exc, "details", None) or "").lower()
            if not details or "parent" in details:
                return None
            if service_id.lower() in details:
                raise
            raise
        if parsed.kind == "record":
            return ServiceRecord.from_xml(body)
        return None

    async def create_party(
        self,
        record: PartyRecord,
        password: str,
        *,
        wait_timeout: float | None = None,
    ) -> PartyRecord | AsyncToken | None:
        """Create a Party. See :meth:`Client.create_party`."""
        self._check_superparty_gate("create_party")
        if not password:
            raise ValueError("password must be non-empty")
        body_xml = embed_party_password(record.to_xml(), password)
        body_xml = build_create_party_body(body_xml)
        return cast(
            "PartyRecord | AsyncToken | None",
            await self._submit_admin(
                resource_path="/party/create/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"create_party {record.id or '<new>'}",
                record_kind="party",
            ),
        )

    async def modify_party(
        self,
        record: PartyRecord,
        *,
        wait_timeout: float | None = None,
    ) -> PartyRecord | AsyncToken | None:
        """Modify a Party. See :meth:`Client.modify_party`."""
        self._check_superparty_gate("modify_party")
        if not record.id:
            raise ValueError(
                "modify_party requires record.id to be set; "
                "the registry needs to know which party to modify."
            )
        body_xml = build_modify_party_body(record.to_xml())
        return cast(
            "PartyRecord | AsyncToken | None",
            await self._submit_admin(
                resource_path="/party/modify/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"modify_party {record.id}",
                record_kind="party",
            ),
        )

    async def delete_party(self, party_id: str) -> None:
        """Delete a Party. See :meth:`Client.delete_party`."""
        self._check_superparty_gate("delete_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.post(f"/party/delete/{party_id}", "", immediate=True)
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"delete_party {party_id}")

    async def alias_party(self, source_id: str, target_id: str) -> None:
        """Alias a party. See :meth:`Client.alias_party`."""
        self._check_superparty_gate("alias_party")
        source_id = coerce_id_to_str(source_id, param_name="source_id")
        target_id = coerce_id_to_str(target_id, param_name="target_id")
        body = await self._transport.post(
            f"/party/alias/{source_id}",
            "",
            immediate=True,
            params={"target": target_id},
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"alias_party {source_id} -> {target_id}")

    async def activate_party(self, party_id: str) -> None:
        """Activate a Party. See :meth:`Client.activate_party`."""
        self._check_superparty_gate("activate_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.post(f"/party/activate/{party_id}", "", immediate=True)
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"activate_party {party_id}")

    async def deactivate_party(self, party_id: str) -> None:
        """Deactivate a Party. See :meth:`Client.deactivate_party`."""
        self._check_superparty_gate("deactivate_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.post(f"/party/deactivate/{party_id}", "", immediate=True)
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"deactivate_party {party_id}")

    async def change_party_password(self, party_id: str, new_password: str) -> None:
        """Change a Party password. See :meth:`Client.change_party_password`."""
        self._check_superparty_gate("change_party_password")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        if not new_password:
            raise ValueError("new_password must be non-empty")
        body = await self._transport.post(
            f"/party/password/{party_id}",
            "",
            immediate=True,
            params={"password": new_password},
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"change_party_password {party_id}")

    # ─── Administrative surface: users, ACLs, party roles, system ───────
    #
    # Every method here is administrative and most are restricted by the
    # registry to the Superparty. They live in this package rather than a
    # separate one because the portfolio's rule is that all registry
    # traffic goes through the SDK, and a second distribution would need
    # this one's transport, authentication, tracing, retry and error
    # mapping -- or its private modules. They are gated exactly as the Party
    # writes are: `enforce_superparty_gate` refuses early and clearly,
    # and the registry remains the security boundary.
    #
    # The gate covers the operations the Superparty performs:
    #
    #   gated      list_users, create_user, modify_user, reparent_user,
    #              activate_user, deactivate_user, acl_add, acl_remove,
    #              acl_clear, set_party_roles, system_status, system_sql,
    #              system_reset, system_mirror, system_readonly,
    #              force_token_status
    #   NOT gated  resolve_user, change_user_password,
    #              validate_credentials, acl_read
    #
    # Ordinary accounts have a legitimate use for the ungated four, so
    # the SDK sends them and lets the registry answer.

    async def resolve_user(self, user_id: str) -> UserRecord:
        """Resolve an EIDR User ID (``10.5238/…``) to its record.

        GETs ``/user/resolve/{id}?type=full``. ``type=doi`` is not
        offered: the registry answers it with ``Code 1 system error``
        (``NotImplementedException``), verified on sandbox2 2026-09-07.

        A User record holds personal data (a contact name and email).
        Handle it accordingly, and do not store or log more than you
        need. The registry decides what each caller may read.

        Args:
            user_id: The user's EIDR ID.

        Returns:
            A :class:`~eidr.models.user.UserRecord`.

        Raises:
            ValueError: ``user_id`` is not a User ID.
            EIDRRegistryError: Code 14 ``bad user`` for an unknown user.
        """
        user_id = require_user_id(user_id)
        body = await self._transport.get(f"/user/resolve/{user_id}", params={"type": "full"})
        parsed = parse_response(body, operation=f"resolve_user {user_id}")
        return user_record_from(parsed, user_id)

    async def list_users(self, party_id: str) -> list[str]:
        """List the User IDs belonging to a Party.

        GETs ``/user/get/?partyID=``, which answers with a
        ``<UserIDList>``. This is the only query the User registry has:
        there is no user search.

        Superparty-only on the registry side — an ordinary caller gets
        ``Code 5 authorization error`` even for its own party (probed
        2026-09-07) — so the gate applies.

        Args:
            party_id: The Party whose users to list.

        Returns:
            The user IDs, in registry order, de-duplicated.
        """
        self._check_superparty_gate("list_users")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.get("/user/get/", params={"partyID": party_id})
        parsed = parse_response(body, operation=f"list_users {party_id}")
        return id_list_from(parsed, "UserID")

    async def create_user(self, record: UserRecord, password: str) -> UserRecord:
        """Create a User account under a Party.

        POSTs a ``<CreateUser>`` body to ``/user/create/``. The registry
        assigns the ID from the username (``10.5238/<Username>``) and
        returns it in ``<AdminResponse><Details>``; this resolves that
        ID and returns the created record, as :meth:`create_party` does.

        Args:
            record: The user to create. Its ``ID`` is ignored — the
                registry derives one from ``Username``.
            password: The account's initial password, 6 to 32 characters
                (schema ``simplePasswordType``). Treat as sensitive: it
                travels in the request body.

        Returns:
            The created :class:`~eidr.models.user.UserRecord`.

        Raises:
            ValueError: The password is empty. The 6-to-32-character
                bounds are the registry's to enforce; the SDK does not
                check them.
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRDuplicateError: Code 12 ``duplicate user``.
        """
        self._check_superparty_gate("create_user")
        if not password:
            raise ValueError("password must be non-empty")
        body_xml = build_create_user_body(record.to_xml(), password)
        body = await self._transport.post("/user/create/", body_xml, immediate=True)
        parsed = parse_response(body, operation="create_user")
        new_id = extract_status_details(parsed)
        if not new_id or not new_id.startswith("10.5238/"):
            raise EIDRProtocolError(
                "create_user succeeded but the registry returned no new user ID "
                f"in <Details> (got {new_id!r}). Enable tracing for details."
            )
        return await self.resolve_user(new_id)

    async def modify_user(self, record: UserRecord) -> None:
        """Replace a User record.

        POSTs a ``<User>`` body to ``/user/modify/``. The registry
        replaces the whole record, so resolve first, edit, and submit
        everything you want to keep — the same contract as
        :meth:`modify_party`. The answer is a bare success
        acknowledgement with no body, so there is nothing to return;
        re-resolve if you want to see the result.

        Args:
            record: The user, with its ``ID`` set.

        Raises:
            ValueError: The record has no ID.
            EIDRSDKPolicyError: The Superparty gate refused.
        """
        self._check_superparty_gate("modify_user")
        if not record.id:
            raise ValueError(
                "modify_user requires record.id to be set; "
                "the registry needs to know which user to modify."
            )
        body_xml = build_modify_user_body(record.to_xml())
        body = await self._transport.post("/user/modify/", body_xml, immediate=True)
        parse_response(body, operation=f"modify_user {record.id}")

    async def reparent_user(self, user_id: str, party_id: str) -> None:
        """Move a User to another Party.

        POSTs an empty body to ``/user/reparent/{id}?partyID=``. The
        Party a user belongs to is what the registry authorizes its
        calls against, so this changes what the account can do.
        """
        self._check_superparty_gate("reparent_user")
        user_id = require_user_id(user_id)
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.post(
            f"/user/reparent/{user_id}", "", immediate=True, params={"partyID": party_id}
        )
        parse_response(body, operation=f"reparent_user {user_id} -> {party_id}")

    async def activate_user(self, user_id: str) -> None:
        """Allow a User account to authenticate again."""
        self._check_superparty_gate("activate_user")
        user_id = require_user_id(user_id)
        body = await self._transport.post(f"/user/activate/{user_id}", "", immediate=True)
        parse_response(body, operation=f"activate_user {user_id}")

    async def deactivate_user(self, user_id: str) -> None:
        """Stop a User account from authenticating.

        This is how a user is retired: the registry has no user-delete
        operation, so a deactivated account stays resolvable with
        ``Active`` false.
        """
        self._check_superparty_gate("deactivate_user")
        user_id = require_user_id(user_id)
        body = await self._transport.post(f"/user/deactivate/{user_id}", "", immediate=True)
        parse_response(body, operation=f"deactivate_user {user_id}")

    async def change_user_password(self, user_id: str, new_password: str) -> None:
        """Change a User's password.

        POSTs an empty body to ``/user/password/{id}?password=``. Not
        gated: the REST API Reference states any user may change its own
        password, and the Superparty may change anyone's — so a gate
        would refuse the ordinary, legitimate case.

        Like :meth:`change_party_password`, the password travels in the
        URL query string. The SDK URL-encodes it and **redacts the
        ``password=`` parameter from trace records**, but treat the URL
        itself as sensitive.

        Args:
            user_id: The account to change.
            new_password: 6 to 32 characters (schema
                ``simplePasswordType``).
        """
        user_id = require_user_id(user_id)
        if not new_password:
            raise ValueError("new_password must be non-empty")
        body = await self._transport.post(
            f"/user/password/{user_id}", "", immediate=True, params={"password": new_password}
        )
        parse_response(body, operation=f"change_user_password {user_id}")

    async def validate_credentials(
        self, party_id: str, user_id: str, password: str
    ) -> CredentialValidation:
        """Ask the registry whether a credential triple is good.

        GETs ``/credentials/validate/?partyID&userID&password``. The
        registry answers on a NON-ZERO status code — 15 ``all valid``,
        16 ``wrong group``, 17 ``invalid`` — so this returns a
        :class:`~eidr.client.CredentialValidation` instead of raising for
        the two negative answers, which are answers rather than faults.
        Anything else still raises the usual typed exception.

        The password is redacted from trace records, as for
        :meth:`change_user_password`.

        Args:
            party_id: The Party the user should belong to.
            user_id: The user.
            password: The password to check.

        Returns:
            A :class:`~eidr.client.CredentialValidation`; it is falsey
            unless the registry said ``all valid``.
        """
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        user_id = require_user_id(user_id)
        body = await self._transport.get(
            "/credentials/validate/",
            params={"partyID": party_id, "userID": user_id, "password": password},
        )
        return credential_validation_from(body, user_id)

    async def acl_read(self, asset_id: str, acl_type: AclType | str) -> list[str]:
        """List the Parties on one of a record's access-control lists.

        GETs ``/permissions/read/{id}?aclType=``, which answers with a
        ``<PartyIDList>``. Not gated by the SDK: the registry decides
        what each caller may read.

        The registry can list the same party more than once — adding a
        party already present appends a second entry — so the result is
        de-duplicated while keeping registry order.

        Args:
            asset_id: The Content record.
            acl_type: One of the seven :class:`~eidr.client.AclType`
                values, or its string.

        Returns:
            The Party IDs holding that permission.
        """
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        acl = AclType(acl_type)
        body = await self._transport.get(
            f"/permissions/read/{asset_id}", params={"aclType": acl.value}
        )
        parsed = parse_response(body, operation=f"acl_read {acl.value} on {asset_id}")
        return id_list_from(parsed, "PartyID")

    async def acl_add(self, asset_id: str, acl_type: AclType | str, party_id: str) -> None:
        """Grant a Party a permission on a record.

        POSTs an empty body to
        ``/permissions/add/{id}?aclType=&partyID=``. Adding a party
        already on the list appends a duplicate entry rather than
        failing; :meth:`acl_read` de-duplicates what it returns.
        """
        self._check_superparty_gate("acl_add")
        await self._acl_write("add", asset_id, acl_type, party_id=party_id)

    async def acl_remove(self, asset_id: str, acl_type: AclType | str, party_id: str) -> None:
        """Revoke a Party's permission on a record."""
        self._check_superparty_gate("acl_remove")
        await self._acl_write("remove", asset_id, acl_type, party_id=party_id)

    async def acl_clear(self, asset_id: str, acl_type: AclType | str) -> None:
        """Empty one of a record's access-control lists.

        The Superparty remains on the list afterwards (probed
        2026-09-07): the registry keeps its own access.
        """
        self._check_superparty_gate("acl_clear")
        await self._acl_write("clear", asset_id, acl_type, party_id=None)

    async def _acl_write(
        self,
        operation: str,
        asset_id: str,
        acl_type: AclType | str,
        *,
        party_id: str | None,
    ) -> None:
        """Shared body of the three ACL writes."""
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        acl = AclType(acl_type)
        params = {"aclType": acl.value}
        if party_id is not None:
            params["partyID"] = coerce_id_to_str(party_id, param_name="party_id")
        body = await self._transport.post(
            f"/permissions/{operation}/{asset_id}", "", immediate=True, params=params
        )
        parse_response(body, operation=f"acl_{operation} {acl.value} on {asset_id}")

    async def set_party_roles(self, party_id: str, roles: Sequence[str]) -> PartyRecord:
        """Replace a Party's ``AllowedRoles`` list.

        Roles are a field of the Party record and the registry's modify
        is a whole-record replace, so this resolves the party, swaps the
        roles, and submits — the round trip every caller would otherwise
        write for itself.

        The roles a party holds decide what its users may do (Registrant
        to register, ServiceAdmin for Video Service writes, and so on),
        so this is the access-control operation for parties, the way
        :meth:`acl_add` is for records.

        Args:
            party_id: The Party to change.
            roles: The complete new role list, from the schema's
                ``administratorTypeType`` vocabulary. Passing an empty
                sequence clears the list, which leaves the party unable
                to do anything.

        Returns:
            The Party as re-resolved after the change, so the caller
            sees what the registry actually stored.

        Raises:
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRValidationError: A role is not in the vocabulary (the
                record validator checks it before submission).
        """
        self._check_superparty_gate("set_party_roles")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        current = await self.resolve_party(party_id)
        if not isinstance(current, PartyRecord):
            raise EIDRProtocolError(
                f"set_party_roles {party_id}: expected a Party record, "
                f"got {type(current).__name__} (an alias?)."
            )
        root = current.data.get("Party", current.data)
        if not isinstance(root, dict):  # pragma: no cover - defensive
            raise EIDRProtocolError(f"set_party_roles {party_id}: unexpected record shape.")
        wanted = [str(role) for role in roles]
        if wanted:
            root["AllowedRoles"] = wanted
        else:
            root.pop("AllowedRoles", None)
        current.validate_strict(mode="modify")
        await self.modify_party(current)
        refreshed = await self.resolve_party(party_id)
        if not isinstance(refreshed, PartyRecord):  # pragma: no cover - defensive
            raise EIDRProtocolError(f"set_party_roles {party_id}: re-resolve did not return one.")
        return refreshed

    async def system_status(self) -> SystemStatus:
        """The registry's own health report.

        GETs ``/system/view``. Superparty-only (an ordinary caller gets
        ``Code 5``). Carries the registry's status and action codes, the
        newest transaction number — which a pull mirror compares against
        to measure its lag — any exceptions, and the operator contact
        addresses.

        Returns:
            A :class:`~eidr.client.SystemStatus`;
            :attr:`~eidr.client.SystemStatus.healthy` is the one-line
            answer.
        """
        self._check_superparty_gate("system_status")
        body = await self._transport.get("/system/view")
        parsed = parse_response(body, operation="system_status")
        return SystemStatus.from_response(parsed)

    async def system_sql(self, sql: str) -> str:
        """Run a read-only query against the registry database, returning CSV.

        GETs ``/system/sql/{query}`` with the statement URL-encoded into
        the path. Superparty-only. The answer is CSV text with a header
        row, not XML, so it is returned verbatim rather than parsed.

        The statement must use the registry database's own SQL dialect.

        .. warning::
            A rejected statement comes back as **HTTP 500**, not a
            registry status envelope, so it surfaces as
            :class:`~eidr.errors.EIDRHTTPStatusError`. Being a GET, it
            is also retried
            first, so a syntax error costs the full retry budget before
            it is reported. Check statements before sending them.

        Args:
            sql: The statement. Passed through verbatim (URL-encoded);
                the SDK neither parses nor restricts it, and the
                registry is what decides it is read-only.

        Returns:
            The CSV body as text.
        """
        self._check_superparty_gate("system_sql")
        if not sql or not sql.strip():
            raise ValueError("sql must be a non-empty statement")
        quoted = quote(sql.strip(), safe="")
        return await self._transport.get(f"/system/sql/{quoted}")

    # ─── system controls (see Client for the verification record) ───────

    async def system_reset(self) -> SystemStatus:
        """Async mirror of :meth:`Client.system_reset`."""
        self._check_superparty_gate("system_reset")
        body = await self._transport.post("/system/reset", "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_reset"))
        return confirm_system_state(status, operation="system_reset", read_only=False)

    async def system_mirror(self, *, on: bool) -> SystemStatus:
        """Async mirror of :meth:`Client.system_mirror`."""
        self._check_superparty_gate("system_mirror")
        body = await self._transport.post(system_control_path("mirror", on), "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_mirror"))
        return confirm_system_state(status, operation="system_mirror", mirroring=bool(on))

    async def system_readonly(self, *, on: bool) -> SystemStatus:
        """Async mirror of :meth:`Client.system_readonly`."""
        self._check_superparty_gate("system_readonly")
        body = await self._transport.post(system_control_path("readonly", on), "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_readonly"))
        return confirm_system_state(status, operation="system_readonly", read_only=bool(on))

    async def force_token_status(
        self, token: str | AsyncToken, status: str = "rejected"
    ) -> PendingAcknowledgement:
        """Async mirror of :meth:`Client.force_token_status`.

        The answer is an acknowledgement, not the outcome: re-read the
        token afterwards.
        """
        self._check_superparty_gate("force_token_status")
        value, wanted, xml = pending_request_xml(token, status)
        body = await self._transport.put("/admin/pending", xml)
        return pending_acknowledgement_from(body, token=value, status=wanted)

    # ─── Virtual fields retrieval ───────────────────────────────────────

    async def virtual_fields(self, asset_id: str) -> VirtualFields:
        """Retrieve a record's virtual fields. See :meth:`Client.virtual_fields`."""
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        body = await self._transport.get(
            f"/virtual/object/{asset_id}",
        )
        from eidr.codecs import xml as xml_codec
        from eidr.models.virtual import VirtualFields

        parsed = parse_response(body, operation=f"virtual_fields {asset_id}")
        if not parsed.raw_body:
            raise EIDRProtocolError(f"virtual_fields {asset_id}: response had no XML body")
        codec = xml_codec.to_codec_dict(parsed.raw_body.encode("utf-8"))
        response_body = next(iter(codec.values())) if codec else {}
        vf_dict = response_body.get("VirtualFields") if isinstance(response_body, dict) else None
        if isinstance(vf_dict, list):
            vf_dict = vf_dict[0] if vf_dict else None
        if not isinstance(vf_dict, dict):
            raise EIDRProtocolError(
                f"virtual_fields {asset_id}: response did not contain a <VirtualFields> element"
            )
        try:
            return VirtualFields.from_codec_dict(vf_dict)
        except ValueError as exc:
            # The model raises a bare ValueError for a missing or
            # non-scalar <ID>; at this layer that is a malformed
            # response, reported like the shape checks above.
            raise EIDRProtocolError(
                f"virtual_fields {asset_id}: malformed <VirtualFields> element: {exc}"
            ) from exc

    # ─── internal: party / service admin submit helper ──────────────────

    async def _submit_admin(
        self,
        *,
        resource_path: str,
        body_xml: str,
        wait_timeout: float | None,
        operation_desc: str,
        record_kind: str,
    ) -> ServiceRecord | PartyRecord | AsyncToken | None:
        """Async mirror of :meth:`Client._submit_admin`."""
        body = await self._transport.post(resource_path, body_xml, immediate=True)
        parsed = parse_response(body, operation=operation_desc)

        # Look for an inline record body in either response shape
        # (bare root or envelope-wrapped). See sync _submit_admin
        # for the full rationale.
        expected_root = "Service" if record_kind == "service" else "Party"
        record_xml = extract_inline_record_xml(parsed, expected_root)
        if record_xml is not None:
            if record_kind == "service":
                from eidr.models.service import ServiceRecord

                return ServiceRecord.from_codec_dict(xml_to_record_codec_dict(record_xml))
            from eidr.models.party import PartyRecord

            return PartyRecord.from_codec_dict(xml_to_record_codec_dict(record_xml))

        # ID-in-Details success shape — see sync _submit_admin for
        # the rationale and the live-sandbox verification.
        new_id = extract_status_details(parsed)
        if new_id is not None and new_id.startswith("10."):
            from eidr.models.party import PartyRecord
            from eidr.models.service import ServiceRecord

            resolved = await self.resolve(new_id)
            if record_kind == "service" and isinstance(resolved, ServiceRecord):
                return resolved
            if record_kind == "party" and isinstance(resolved, PartyRecord):
                return resolved
            if record_kind == "service":
                return ServiceRecord.from_codec_dict({"Service": {"ID": new_id}})
            return PartyRecord.from_codec_dict({"Party": {"ID": new_id}})

        token_value = extract_token(parsed)
        if token_value is None:
            return None

        tok = AsyncToken(value=token_value, _client=self)
        tok.last_response = parsed

        if wait_timeout is None:
            return tok

        await tok.wait(timeout=wait_timeout)
        return tok

    # ─── internal: submit, optionally poll ──────────────────────────────

    async def _submit_write(
        self,
        *,
        resource_path: str,
        operations_xml: list[str],
        immediate: bool,
        dedupe_modes: list[DedupeMode | None] | None,
        wait_timeout: float | None,
        operation_desc: str,
        request_token: str | None = None,
        operation_token: str | None = None,
        record_on_success: bool = False,
    ) -> AsyncToken | ContentRecord | None:
        """Common write-submit path shared by all write methods.

        Async mirror of :meth:`Client._submit_write`. Same return
        conventions: :class:`ContentRecord` for inline record
        results, :class:`AsyncToken` for pending/async, ``None``
        for bare success envelopes (delete/promote/alias-class).
        """
        if request_token is not None:
            validate_user_token(request_token, param_name="request_token")
        if operation_token is not None:
            validate_user_token(operation_token, param_name="operation_token")
        envelope = build_request_envelope(
            operations_xml,
            request_user_token=request_token,
            operation_user_tokens=[operation_token] * len(operations_xml)
            if operation_token is not None
            else None,
            dedupe_modes=dedupe_modes,
        )
        body = await self._transport.post(
            resource_path,
            envelope,
            immediate=immediate,
        )
        parsed = parse_response(body, operation=operation_desc)

        if parsed.kind == "record":
            return record_from_parsed(parsed)  # type: ignore[return-value]

        # Operation-level error check — see sync _submit_write.
        raise_for_operation_status(parsed, operation=operation_desc)

        # Match-result fast path — see sync _submit_write for the
        # full rationale and the verified live-sandbox response shape.
        duplicate_id = extract_duplicate_id(parsed)
        if duplicate_id is not None and duplicate_id.startswith("10."):
            from eidr.models.content import ContentRecord

            resolved = await self.resolve(duplicate_id)
            if isinstance(resolved, ContentRecord):
                return resolved

        token_value = extract_token(parsed)
        if token_value is not None:
            tok = AsyncToken(value=token_value, _client=self)
            tok.last_response = parsed

            if wait_timeout is None:
                return tok

            try:
                status = await tok.wait(timeout=wait_timeout)
            except EIDRTimeoutError:
                return tok

            if status is TokenStatus.SUCCESS and record_on_success:
                # A status lookup answers a <Response> envelope, never a
                # record body, so the record is fetched by the ID the
                # operation reports. Anything else (FAILURE, a duplicate
                # verdict, no ID) comes back as the now-terminal token.
                from eidr.models.content import ContentRecord

                new_id = tok.result_id()
                if new_id is not None:
                    resolved = await self.resolve(new_id)
                    if isinstance(resolved, ContentRecord):
                        return resolved
            return tok

        # ID-in-Details success shape — see sync _submit_write for
        # the rationale and the live-sandbox verification.
        new_id = extract_status_details(parsed)
        if new_id is not None and new_id.startswith("10."):
            from eidr.models.content import ContentRecord

            resolved = await self.resolve(new_id)
            if isinstance(resolved, ContentRecord):
                return resolved

        return None


# ─── helpers ────────────────────────────────────────────────────────────
#
# Shared client-internal helpers (e.g., :func:`resolve_resource_path`)
# live in :mod:`eidr.client._shared`. This module imports them above
# and uses them directly.
