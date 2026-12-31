"""Sync HTTP client for the EIDR REST API.

:class:`Client` is the main entry point for SDK users who want to
talk to an EIDR registry. It wraps the transport and response layers
and exposes per-operation methods for each registry service.

Design notes
------------

* **One class, many methods.** The Java SDK uses class-per-operation
  (Registration, Resolution, Query, ...) for inheritance reasons;
  Python is happier with methods on a single client. Method names
  mirror the Java class names in lowercase-with-underscores style.

* **EIDR sync/async is a parameter, not a class distinction.** Every
  write method takes ``immediate: bool``. See :mod:`eidr.client._token`
  for how async operations return a Token that callers poll.

* **Python sync/async is a class distinction.** The sync
  :class:`Client` in this module and the async
  :class:`~eidr.client.AsyncClient` share the same public API
  shape; see :class:`AsyncClient` for the async counterpart. The
  sync/async split is confined to the transport and client-façade
  layers — everything below (envelope builder, operation builders,
  response parser, query-results parser, OperationResult, codec
  layer, record models) is shared verbatim.

* **Resource management.** :class:`Client` supports the context-manager
  protocol; prefer ``with Client(...) as client:`` over manual
  :meth:`close`. The underlying ``httpx.Client`` holds a connection
  pool that leaks sockets if not closed.
"""

from __future__ import annotations

import warnings
from collections.abc import Iterator, Sequence
from datetime import datetime
from types import TracebackType
from typing import TYPE_CHECKING, cast, overload
from urllib.parse import quote

from eidr.client._batch import BatchToken, build_batch_operations, prepare_batch
from eidr.client._envelope import DedupeMode, build_request_envelope, validate_user_token
from eidr.client._http import TransportConfig, _Transport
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
from eidr.client._token import Token, TokenStatus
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
__all__ = ["Client"]


class Client:
    """Sync HTTP client for the EIDR REST API.

    Talks to a single :class:`~eidr.registries.Registry`. One Client
    may be shared across threads: httpx documents ``httpx.Client`` as
    shareable between threads, the transport keeps no per-request state
    on itself, and each call is one round trip on the shared connection
    pool, so threads reuse its connections and TLS sessions instead of
    opening their own. The built-in trace sinks are safe to share too
    (:class:`~eidr.client.FileSink` serializes its writes with a lock); a
    custom sink shared this way must handle concurrent ``write`` calls
    itself.

    Args:
        registry: The :class:`~eidr.registries.Registry` endpoint to
            talk to (e.g., :data:`eidr.registries.PRODUCTION` or
            :data:`~eidr.registries.SANDBOX2`).
        credentials: Optional :class:`~eidr.credentials.Credentials`.
            When absent, only anonymous reads against read-only
            endpoints will succeed; writes will be refused locally.
        transport_config: Low-level transport tuning (timeouts,
            retries, TLS verification). Defaults are conservative.
        tracing: Enable request/response tracing. When set, every
            HTTP round-trip — including retries and failures —
            emits a :class:`~eidr.client.TraceRecord` to the
            configured sink.

            * ``None`` / ``False`` (default): no tracing.
            * ``True``: log to the default logger
              (``"eidr.client.trace"``) at INFO level.
            * A :class:`~eidr.client.TraceSink` instance (e.g.,
              :class:`~eidr.client.FileSink`,
              :class:`~eidr.client.ListSink`, or a custom sink):
              records are delivered there.

            Tracing is the primary support-diagnostic path: when
            users report issues against a live registry, a trace of
            the full HTTP conversation is usually required to
            diagnose root cause. Credential values in request
            headers (``Authorization`` etc.) are redacted at
            capture time before reaching any sink.

    Example::

        from eidr import Client, Credentials, registries
        from eidr.client import FileSink

        creds = Credentials.from_env()
        with Client(
            registries.SANDBOX2, creds,
            tracing=FileSink("/tmp/eidr-trace.log"),
        ) as client:
            record = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
            print(record.title)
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
        """Initialize a synchronous EIDR client.

        Args:
            registry: A :class:`Registry` instance, a registry name
                accepted by :func:`registries.by_name` (e.g.,
                ``"production"``, ...), a raw URL string, or ``None``
                (the default) to use ``credentials.base_url`` — the
                ``<url>`` of an ``eidr-config.xml``, the ``base_url``
                of a secrets file, or ``EIDR_BASE_URL``. With neither,
                :class:`~eidr.errors.EIDRClientError` is raised. A URL
                matching a named registry becomes that registry (so
                its read-only flag applies). Registry names accepted:
                ``"production"``, ``"prod"``, ``"sandbox1"``, ``"sb1"``,
                ``"sandbox2"``, ``"sb2"``, ``"resolve"``), or a raw
                URL string starting with ``http://`` or ``https://``
                (which is wrapped in a synthetic ``CUSTOM`` registry).
                Strings are coerced eagerly; invalid registry names
                raise :class:`~eidr.errors.EIDRUnknownRegistryError`
                (also a :class:`KeyError`) immediately rather than at
                first network use.
            credentials: Optional :class:`Credentials` for
                authenticated operations. Required for any write
                operation; resolve / query can run anonymously
                (with the loss of Alt-ID-bearing fields).
            transport_config: Optional HTTP transport tuning.
            tracing: Optional :class:`TraceSink` for capturing
                request/response wire bytes.
            superparty_id: The Party ID that the Superparty gate
                will require. Defaults to
                :data:`eidr.client.DEFAULT_SUPERPARTY_ID`
                (``"10.5237/superparty"``, the same on every EIDR
                registry). The keyword exists for a non-standard test
                deployment; it is not a rotation mechanism. Read the
                default from the exported constant, not from this
                signature.
            enforce_superparty_gate: If true (the default), the
                Superparty-only methods (the Party writes, and the
                User, ACL, Party-role, and system administration
                methods that are Superparty-only) check that the
                configured credentials' Party ID matches
                ``superparty_id`` before doing any wire work;
                mismatches raise
                :class:`~eidr.errors.EIDRSDKPolicyError`. Read
                operations (``resolve_party``, ``party_query``)
                are never gated. Set to ``False`` only when
                testing the SDK itself or in the unusual case
                where the caller is the Superparty under a
                non-default ID.
        """
        registry = coerce_registry(registry, credentials)
        self._registry = registry
        self._credentials = credentials
        self._superparty_id = superparty_id
        self._enforce_superparty_gate = enforce_superparty_gate
        self._trace_sink = resolve_tracing_arg(tracing)
        self._transport = _Transport(
            registry=registry,
            credentials=credentials,
            config=transport_config,
            trace_sink=self._trace_sink,
        )

    # ─── lifecycle ──────────────────────────────────────────────────────

    def close(self) -> None:
        """Close the underlying HTTP connection pool.

        Safe to call more than once; subsequent calls are no-ops.
        Prefer the context-manager protocol (``with Client(...) as c:``)
        which calls this automatically.
        """
        self._transport.close()

    def __enter__(self) -> Client:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    @property
    def registry(self) -> Registry:
        """The :class:`~eidr.registries.Registry` this client is bound to."""
        return self._registry

    def _check_superparty_gate(self, operation: str) -> None:
        """Internal helper: invoke the Party-write Superparty gate.

        Called at the entry point of each gated Party-administration
        method, before any wire work. If the gate is disabled
        (``enforce_superparty_gate=False`` at construction) this is
        a fast no-op. If the gate is enabled and the configured
        credentials' Party ID matches the configured Superparty ID
        this is also a no-op. Otherwise raises
        :class:`~eidr.errors.EIDRSDKPolicyError`.

        The gate requires credentials to be present. If credentials
        are absent (anonymous client), a gated operation would fail
        server-side with an authentication error anyway; we surface
        a clearer client-side error here.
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
    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: RecordViewArg = ...,
        follow_alias: bool = ...,
    ) -> ContentRecord | PartyRecord | ServiceRecord | AliasContinuation: ...

    @overload
    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: AltIdsViewArg,
        follow_alias: bool = ...,
    ) -> AlternateIDList | AliasContinuation: ...

    @overload
    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: LinkedAltIdsViewArg,
        follow_alias: bool = ...,
    ) -> LinkedAlternateIDList | AliasContinuation: ...

    @overload
    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: DoiKernelViewArg,
        follow_alias: bool = ...,
    ) -> KernelMetadata | AliasContinuation: ...

    @overload
    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str,
        follow_alias: bool = ...,
    ) -> ResolveResult: ...

    def resolve(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str = "Full",
        follow_alias: bool = True,
    ) -> ResolveResult:
        """Resolve an EIDR ID to its current record.

        Performs a single GET against the registry's ``/object/{id}``
        endpoint (or the Party/Service equivalent, selected by ID
        prefix). Idempotent reads are retried on transport failures
        per :class:`~eidr.client._http.TransportConfig`.

        Args:
            eidr_id: The EIDR ID to resolve. Supports Content
                (``10.5240/...``), Party (``10.5237/...``), and
                Service (``10.5239/...``) IDs.
            resolution_type: A :class:`ResolutionType` enum value, or
                a string accepted by :meth:`ResolutionType.parse`
                (case-insensitive shorthand: ``"full"``, ``"self"``,
                ``"altids"``, etc.). Controls which view of the
                record the registry returns. Defaults to
                :attr:`ResolutionType.FULL`, which includes inherited
                values. Invalid values raise :class:`ValueError`
                before any network round-trip.
            follow_alias: If ``True`` (default), the registry follows
                alias chains transparently and returns the final
                destination record. If ``False``, the registry returns
                the raw alias entry itself. Chains deeper than 5 levels
                return an :class:`~eidr.models.AliasContinuation`
                regardless.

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
            EIDRSDKPolicyError: ``resolution_type`` is the DOI kernel
                view, which is temporarily unavailable (policy
                ``"doi_kernel_unavailable"``); no request is sent.
            EIDRNotFoundError: The ID does not exist in the registry.
            EIDRAuthenticationError: Credentials missing or invalid
                (for protected records).
            EIDRTransportError: Network-level failure after retries.
        """
        from eidr.client._operations import ResolutionType

        rt = ResolutionType.parse(resolution_type)

        # Resource path uses the ID verbatim (registry URLs preserve
        # the DOI separator). We don't validate the ID locally — the
        # registry produces a clearer not-found error than any
        # client-side check, and accepting unknown ID formats lets
        # callers explore the registry without fighting the SDK.
        if not rt.has_typed_model:
            raise EIDRClientError(
                f"resolve() has no typed model for the {rt.value!r} view "
                f"(<{rt.response_root}>); use resolve_xml() to fetch it as bytes."
            )
        resource_path = resolve_resource_path(eidr_id)
        params = resolve_query_params(eidr_id, rt, follow_alias=follow_alias)

        body = self._transport.get(resource_path, params=params)
        parsed = parse_response(body, operation=f"resolve {eidr_id}")
        if parsed.kind != "record":
            raise EIDRProtocolError(
                f"Expected a record response from resolve {eidr_id}, "
                f"got envelope kind={parsed.kind!r} "
                f"(status_code={parsed.status_code}, status_type="
                f"{parsed.status_type!r})."
            )
        return record_from_parsed(parsed)  # type: ignore[return-value]

    def resolve_party(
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
        record = self.resolve(party_id, follow_alias=follow_alias)
        from eidr.models import AliasContinuation as _AliasContinuation
        from eidr.models.party import PartyRecord as _PartyRecord

        if not isinstance(record, (_PartyRecord, _AliasContinuation)):
            raise EIDRProtocolError(
                f"resolve_party {party_id}: expected a Party record, got {type(record).__name__}."
            )
        return record

    def resolve_service(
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
        record = self.resolve(service_id, follow_alias=follow_alias)
        from eidr.models import AliasContinuation as _AliasContinuation
        from eidr.models.service import ServiceRecord as _ServiceRecord

        if not isinstance(record, (_ServiceRecord, _AliasContinuation)):
            raise EIDRProtocolError(
                f"resolve_service {service_id}: expected a Service record, "
                f"got {type(record).__name__}."
            )
        return record

    def resolve_xml(
        self,
        eidr_id: str,
        *,
        resolution_type: ResolutionType | str = "Full",
        follow_alias: bool = True,
    ) -> bytes:
        """Resolve an EIDR ID and return the raw registry response.

        Like :meth:`resolve`, but returns the verbatim bytes of the
        registry's response body rather than a parsed record. Useful
        for tools whose primary purpose is to reproduce registry
        output (XML in, XML out, optionally converted to JSON
        downstream) and for callers who need to defer or skip
        parsing.

        The bytes are exactly what the registry returned: the
        ``<Response>`` envelope including ``<Status>``. Use
        :func:`eidr.client.parse_response` if you later want to
        inspect status, or pass the bytes through the codec layer
        for XML→JSON conversion.

        Args:
            eidr_id: The EIDR ID to resolve.
            resolution_type: A :class:`ResolutionType` enum value
                or a string accepted by :meth:`ResolutionType.parse`.
            follow_alias: If ``False``, the registry returns the
                raw alias entry rather than following the chain.

        Returns:
            The verbatim response body as ``bytes``.

        Raises:
            ValueError: ``resolution_type`` not a recognized value.
            EIDRSDKPolicyError: ``resolution_type`` is the DOI kernel
                view, which is temporarily unavailable (policy
                ``"doi_kernel_unavailable"``); no request is sent.
            EIDRNotFoundError: The ID does not exist.
            EIDRAuthenticationError: Credentials missing or invalid.
            EIDRTransportError: Network-level failure after retries.
        """
        from eidr.client._operations import ResolutionType

        rt = ResolutionType.parse(resolution_type)

        resource_path = resolve_resource_path(eidr_id)
        params = resolve_query_params(
            eidr_id, rt, follow_alias=follow_alias, operation="resolve_xml"
        )

        body = self._transport.get(resource_path, params=params)
        # Validate status before returning bytes — callers expecting
        # raw XML still want clean exceptions on 404 / auth errors.
        parse_response(body, operation=f"resolve_xml {eidr_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    def resolve_altid(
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

        Alternate-ID resolution is implemented at the registry as a
        ``/query/`` POST with an AlternateID filter; this helper
        hides that detail and returns the matching records directly.
        Multiple matches are common (deprecated IDs, sources used
        by more than one record), so the return type is always a
        list. An empty list means no matches.

        Args:
            value: The alternate ID value to search for.
            alt_type: Optional alternate-ID type (e.g.,
                ``"Proprietary"``, ``"IMDB"``). When supplied, only
                IDs with this type are returned. Match is exact.
            domain: Optional alternate-ID domain (e.g.,
                ``"imdb.com"``). When supplied, only IDs with this
                domain are returned. Match is exact.
            relation: Optional alternate-ID relation (e.g.,
                ``"IsIdenticalTo"``, ``"IsSimilarTo"``). When
                supplied, only IDs with this relation are returned.
            resolution_type: Validated but not applied: an invalid
                value raises ``ValueError``, but the records returned
                are always the query service's ``SimpleMetadata`` view,
                whatever is passed. For another view, use
                :meth:`resolve_altid_xml`, which re-resolves each match,
                or :meth:`resolve` per ID.
            page_size: Page size for the underlying query. Default
                25. AltID matches rarely exceed a single page; if
                you expect more, call repeatedly with an
                expression-based :meth:`query` instead.

        Returns:
            A list of :class:`ContentRecord` instances for matching
            records. Empty if no matches.

        Raises:
            ValueError: ``resolution_type`` not a recognized value.
            EIDRAuthenticationError: For protected records.
        """
        from eidr.client._operations import ResolutionType

        ResolutionType.parse(resolution_type)  # validate, errors early

        expr = build_altid_query(value, alt_type=alt_type, domain=domain, relation=relation)
        results = self.query(expr, page_size=page_size)
        return list(results.records)

    def resolve_altid_xml(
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

        Like :meth:`resolve_altid`, but returns a list of raw record
        XML payloads rather than parsed records. Each element is the
        body :meth:`resolve_xml` returns for one matching ID at
        ``resolution_type`` (``Full`` by default), following aliases;
        it is not the ``<SimpleMetadata>`` the query itself returns,
        which the registry truncates.

        Cost: it walks every page of the query for the matching IDs
        first, then issues one ``GET`` per match, sequentially, so a
        query matching ``n`` records costs ``n`` resolves on top of the
        query pages.

        See :meth:`resolve_altid` for the full argument semantics.

        Returns:
            A list of ``bytes``, one per matching record. Empty if
            no matches.

        Raises:
            ValueError: ``resolution_type`` not a recognized value.
            EIDRAuthenticationError: For protected records.
        """
        from eidr.client._operations import ResolutionType

        ResolutionType.parse(resolution_type)  # validate, errors early

        expr = build_altid_query(value, alt_type=alt_type, domain=domain, relation=relation)
        # iter_query exposes the parsed records; for raw XML we need
        # to re-serialize. Going through resolve_xml on each ID is
        # the most reliable path — the registry's query response
        # truncates SimpleMetadata, and we want full Full-resolution
        # XML when callers ask for raw bytes.
        ids = list(self.iter_query_ids(expr, page_size=page_size))
        return [
            self.resolve_xml(
                eidr_id,
                resolution_type=resolution_type,
                follow_alias=True,
            )
            for eidr_id in ids
        ]

    def status_lookup(
        self,
        token: str,
        *,
        page_number: int | None = None,
        page_size: int | None = None,
    ) -> ParsedResponse:
        """Look up the status of a pending async operation.

        This is a low-level primitive used by :class:`Token.poll` and
        :class:`Token.wait`; most callers should work with
        :class:`Token` directly rather than calling this. The method
        returns the parsed response envelope so callers can inspect
        per-operation status details.

        Two wire paths:

        - **No pagination** (default — both ``page_number`` and
          ``page_size`` left as ``None``): GETs
          ``/status/token/{token}?pageNumber=1&pageSize=25`` (the
          registry requires the ``token/`` path segment and the
          pagination parameters; REST API Reference v2.3 §2.3.4).
          This is the path used by ``Token.poll/wait`` for typical
          single-token poll loops.
        - **Paginated** (either ``page_number`` or ``page_size``
          set): POSTs to ``/status/`` with a ``<Token>`` element in
          the request body. Mirrors the Java SDK's
          ``statusLookupViaToken(..., pageNumber, pageSize)`` and is
          useful for batch-token responses where the registry
          returns many sub-operations across multiple pages.

        Args:
            token: The token string returned by a previous async
                write operation.
            page_number: Page number (1-indexed). If set, the method
                uses the paginated POST path. Default ``None``
                (use simple GET).
            page_size: Page size. If set, the method uses the
                paginated POST path. Default ``None``.

        Returns:
            The parsed response envelope. The envelope's
            ``operation_status_elements()`` iterate over per-operation
            sub-results; :func:`iter_sub_tokens` extracts any
            sub-tokens for batch drill-down.

        Raises:
            EIDRNotFoundError: The token is unknown to the registry
                (too old, wrong registry, or never issued).
            EIDRTransportError: Network failure after retries.
        """
        if not token or not isinstance(token, str):
            raise ValueError(f"token must be a non-empty string, got {token!r}")

        # No pagination: simple GET, preserves Token.poll/wait
        # backwards compatibility.
        if page_number is None and page_size is None:
            # /status/token/{token} with an explicit pageNumber/pageSize —
            # fixed 2026-07-14. The bare "/status/{token}" GET form is
            # rejected by the registry with code=3 "invalid request";
            # per REST API Reference v2.3 §2.3.4 the token-lookup URL is
            # /EIDR/status/token/<token> and pageNumber is REQUIRED.
            # Verified empirically on sandbox2 (bare form fails, this
            # form returns Code 0 with RequestStatusResults). The builder
            # also percent-encodes the token (FCR AR-03).
            body = self._transport.get(status_token_path(token))
            return parse_response(body, operation=f"status_lookup {token}")

        # Paginated: POST path. Java parity for
        # statusLookupViaToken(..., pageNumber, pageSize).
        body_xml = build_status_request(
            token=token,
            page_number=page_number if page_number is not None else 1,
            page_size=page_size if page_size is not None else 20,
        )
        body = self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup {token}")

    def cancel_tokens(self, tokens: Sequence[str]) -> CancellationResult:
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
        body = self._transport.post("/status/", body_xml, immediate=True)
        parsed = parse_response(body, operation="cancel_tokens")
        return CancellationResult.from_response(parsed, requested=requested)

    def status_lookup_by_user(
        self,
        user_id: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """List recent operations submitted by a specific user.

        POSTs ``<Request><Operation><StatusRequest>...</StatusRequest></Operation></Request>``
        to ``/status/`` with the user ID in a ``<UserID>`` element.
        Mirrors Java's ``StatusLookup.statusLookupViaUser``.

        Note: the Java SDK has a registry-bug workaround that
        forces all per-tag lookups through the POST path (rather
        than ``GET /status/user/{user_id}``) because the GET path
        corrupts user IDs that contain ``/`` — and EIDR user IDs
        always do (e.g. ``10.5238/example-user``). The Python SDK
        matches that behavior unconditionally.

        Args:
            user_id: User ID (e.g. ``10.5238/example-user``).
            page_number: Page number (1-indexed). Default 1.
            page_size: Page size. Default 20.
            status: Optional status filter (e.g. ``"completed"``).
            after: Optional start of date range. Used alone for
                "operations after this datetime"; paired with
                ``before`` for an explicit range. Naïve datetimes
                are interpreted as UTC.
            before: Optional end of date range. Must be paired
                with ``after``.

        Returns:
            The parsed response envelope. Iterate
            ``parsed.operation_status_elements()`` to walk the
            per-operation results.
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
        body = self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup_by_user {user_id}")

    def status_lookup_by_registrant(
        self,
        registrant: str,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """List recent operations submitted by a specific registrant party.

        POSTs to ``/status/`` with the party ID in a
        ``<Registrant>`` element. Mirrors
        ``StatusLookup.statusLookupViaRegistrant``. Same
        always-POST workaround as :meth:`status_lookup_by_user`.

        Args:
            registrant: Party ID (e.g. ``10.5237/FFDA-9947``).
            page_number: Page number (1-indexed). Default 1.
            page_size: Page size. Default 20.
            status: Optional status filter (e.g. ``"completed"``).
            after: Optional start of date range. See
                :meth:`status_lookup_by_user`.
            before: Optional end of date range. Must be paired with
                ``after``.

        Returns:
            The parsed response envelope.
        """
        registrant = coerce_id_to_str(registrant, param_name="registrant")
        body_xml = build_status_request(
            registrant=registrant,
            page_number=page_number,
            page_size=page_size,
            status=status,
            after=after,
            before=before,
        )
        body = self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation=f"status_lookup_by_registrant {registrant}")

    def status_lookup_superparty(
        self,
        *,
        page_number: int = 1,
        page_size: int = 20,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> ParsedResponse:
        """List recent operations across all child parties (Superparty-only).

        POSTs to ``/status/`` with no tag element — the registry
        uses the auth credentials' Superparty status to authorize
        the wider lookup. Non-Superparty callers will receive an
        ``EIDRAuthorizationError`` from the registry. Mirrors
        ``StatusLookup.statusLookupSuperparty``.

        Note: this method is **not** gated by the SDK's Superparty
        gate (see :class:`Client.__init__`'s
        ``enforce_superparty_gate`` kwarg). The gate is for
        *destructive* Party-administration operations; status
        lookups are read-only and the registry handles the
        authorization. Callers who use this method without
        Superparty credentials will see a server-side
        ``EIDRAuthorizationError`` rather than a client-side
        ``EIDRSDKPolicyError``.

        Args:
            page_number: Page number (1-indexed). Default 1.
            page_size: Page size. Default 20.
            status: Optional status filter.
            after: Optional start of date range. See
                :meth:`status_lookup_by_user`.
            before: Optional end of date range.

        Returns:
            The parsed response envelope.
        """
        body_xml = build_status_request(
            superparty=True,
            page_number=page_number,
            page_size=page_size,
            status=status,
            after=after,
            before=before,
        )
        body = self._transport.post(
            "/status/",
            body_xml,
            immediate=True,
            requires_writable=False,
        )
        return parse_response(body, operation="status_lookup_superparty")

    def iter_status_by_user(
        self,
        user_id: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> Iterator[OperationStatusEntry]:
        """Iterate status-lookup entries for a user, auto-paging across pages.

        Yields one :class:`OperationStatusEntry` per ``<OperationStatus>``
        element across all pages, stopping when the registry returns a
        page with fewer than ``page_size`` entries (the
        last-page signal) or when ``max_results`` is reached.

        Removes the page-tracking boilerplate from the caller. The
        underlying wire path is the same POST to ``/status/`` used by
        :meth:`status_lookup_by_user`; this method just loops.

        Args:
            user_id: User ID to list operations for.
            page_size: Page size for each underlying call. Default 20.
                Larger values reduce the number of round-trips but
                increase the per-call response size.
            max_results: Optional cap on the total number of entries
                yielded across all pages. ``None`` (default) means
                unlimited — recommended for known-bounded queries
                (date range, status filter); set explicitly for
                queries against very active users to avoid surprise
                pagination cost.
            status: Optional status filter; passed through to each
                underlying call.
            after: Optional date filter; passed through.
            before: Optional date filter; passed through.

        Yields:
            One :class:`OperationStatusEntry` per operation, in
            registry order.

        Example::

            for entry in client.iter_status_by_user(
                "10.5238/example-user",
                status="completed",
                max_results=200,
            ):
                print(entry.token, entry.status_type, entry.details)
        """
        yielded = 0
        page_number = 1
        while True:
            response = self.status_lookup_by_user(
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

    def iter_status_by_registrant(
        self,
        registrant: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> Iterator[OperationStatusEntry]:
        """Iterate status-lookup entries for a registrant, auto-paging.

        See :meth:`iter_status_by_user` for argument semantics. Same
        contract, scoped to a registrant party rather than a user.
        """
        yielded = 0
        page_number = 1
        while True:
            response = self.status_lookup_by_registrant(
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

    def iter_status_superparty(
        self,
        *,
        page_size: int = 20,
        max_results: int | None = None,
        status: str | None = None,
        after: datetime | None = None,
        before: datetime | None = None,
    ) -> Iterator[OperationStatusEntry]:
        """Superparty-only iterator over recent operations across all parties.

        See :meth:`iter_status_by_user` for argument semantics.
        Requires Superparty credentials; non-Superparty callers will
        receive ``EIDRAuthorizationError`` on the first underlying
        call (the iterator yields nothing in that case — the
        exception propagates).
        """
        yielded = 0
        page_number = 1
        while True:
            response = self.status_lookup_superparty(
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

    def iter_status_by_token(
        self,
        token: str,
        *,
        page_size: int = 20,
        max_results: int | None = None,
    ) -> Iterator[OperationStatusEntry]:
        """Iterate operation-status entries for a single token, auto-paging.

        Useful for batch-token responses where the registry returns
        many sub-operation status entries across multiple pages. The
        underlying wire path is :meth:`status_lookup` with the
        paginated POST mode (M10 v2 added pagination kwargs to
        ``status_lookup(token)``); this method just loops.

        For single-token poll loops (``Token.poll`` / ``Token.wait``),
        you don't need this — those already issue one GET per poll
        iteration. Use this method when you have a token whose
        underlying response carries many ``<OperationStatus>``
        children and you want to walk them all without managing
        pagination yourself.

        Args:
            token: The token string returned by a previous async
                write operation.
            page_size: Page size for each underlying call. Default 20.
            max_results: Optional cap on the total number of entries
                yielded across all pages. ``None`` (default) means
                unlimited.

        Yields:
            One :class:`OperationStatusEntry` per ``<OperationStatus>``
            element, in registry order.

        Example::

            for entry in client.iter_status_by_token(batch_token):
                if entry.status_code == 0:
                    print(f"Sub-op completed: {entry.resulting_id or entry.token}")
                else:
                    print(f"Sub-op failed: {entry.status_type} — {entry.details}")
        """
        if not token or not isinstance(token, str):
            raise ValueError(f"token must be a non-empty string, got {token!r}")

        yielded = 0
        page_number = 1
        while True:
            response = self.status_lookup(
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

    def modification_base(
        self,
        asset_id: str,
        *,
        creation_type: CreationType,
    ) -> ContentRecord:
        """Fetch a modification-base record for a Content asset.

        GETs ``/object/modificationbase/{asset_id}?type=Create{CreationType}``.

        Returns a :class:`ContentRecord` carrying the registry's
        pre-filled record body suitable for use as a starting point
        in a subsequent :meth:`modify` call. Workflow::

            base = client.modification_base(
                asset_id, creation_type=CreationType.Basic
            )
            # ...mutate base in place via codec dict...
            client.modify(base)

        If you don't know the asset's creation type at call time,
        use :meth:`modification_base_auto` (which does a
        :meth:`resolve` first to infer it):

        .. code-block:: python

            base = client.modification_base_auto(asset_id)
            # ...mutate...
            client.modify(base)

        Mirrors the Java SDK's ``ModificationBase.getModificationBase``.

        The registry returns the modification-base body in a
        ``<Response>`` envelope wrapping a ``<BaseObjectData>``
        record (Basic creation type). The SDK transparently handles
        both the envelope-wrapped shape and the bare-record shape;
        the returned :class:`ContentRecord` round-trips cleanly
        through :meth:`modify` regardless of which wrapper the
        registry used.

        Args:
            asset_id: The Content ID (``10.5240/...``) to fetch.
            creation_type: The :class:`CreationType` of the record
                (Basic / Series / Season / Episode / Edit / Clip /
                Manifestation / Compilation). **Required** —
                previously defaulted to ``CreationType.Basic``,
                but the default was a footgun: passing the wrong
                creation type returns a wrong-shape record body
                that may parse silently and produce a malformed
                :meth:`modify` payload. The caller must know which
                creation type they're modifying. Use
                :meth:`modification_base_auto` if the creation
                type is not known up front.

        Returns:
            A :class:`ContentRecord` parsed from the registry's
            response body.

        Raises:
            EIDRNotFoundError: The asset doesn't exist.
            EIDRValidationError: The ``creation_type`` doesn't match
                the asset's actual creation type.
            EIDRAuthenticationError / EIDRAuthorizationError: As usual.
            EIDRProtocolError: The response is a Code-0 envelope
                with no record content (would indicate a registry
                shape change).
        """
        from eidr.models.content import ContentRecord

        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        type_param = f"Create{creation_type.value}"
        body = self._transport.get(
            f"/object/modificationbase/{asset_id}",
            params={"type": type_param},
        )

        # The registry has two possible response shapes here, both
        # of which we must handle:
        #
        # 1. Bare record body (e.g. <BaseObjectData>, <FullMetadata>).
        #    parse_response classifies this as kind="record".
        #
        # 2. <Response> envelope with the record nested inside
        #    alongside <Status> (this is what the M10 v1 live test
        #    actually surfaced — Code 0 with the record as a
        #    sibling of <Status>). parse_response classifies this
        #    as kind="envelope" and raises typed exceptions for
        #    any non-zero status.
        parsed = parse_response(body, operation=f"modification_base {asset_id}")

        if parsed.kind == "record":
            return ContentRecord.from_xml(body)

        # kind == "envelope" with Code 0. Find the first non-Status
        # child element — that's the record body.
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

        # The registry's modification_base response intentionally
        # omits the <ID> element from <BaseObjectData> — the asset ID
        # is in the request URL, not the response body. Inject it so
        # the returned record round-trips through modify() without
        # the caller having to re-stamp it.
        if record.base.get("ID") is None:
            record.base["ID"] = asset_id
        return record

    # ─── write operations ───────────────────────────────────────────────

    def register(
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
    ) -> Token | ContentRecord:
        """Register a new Content record.

        Submits a Create operation. The registry runs deduplication;
        if the record is clearly unique, registration succeeds and an
        ID is assigned. If deduplication identifies a potential
        match, the operation is held for manual review (unless the
        caller has set ``dedupe_mode`` to override).

        **Pre-submission pipeline (opt-in).** Three keyword flags
        control optional pre-submission processing of the record
        before the XML is built:

        * ``normalize`` → :func:`eidr.models.normalize_whitespace`
          normalizes leading/trailing/interior whitespace in text
          content per the EIDR submission profile.
        * ``strip_empty`` → :func:`eidr.models.strip_empty_tags`
          removes elements whose content is empty after
          normalization (the registry rejects empty elements).
        * ``validate`` → :meth:`ContentRecord.validate_strict` runs
          the full submission-profile validator and raises
          :class:`~eidr.errors.EIDRValidationError` on any error.

        All three default to ``False`` to avoid silent mutation of
        caller data. The recommended pipeline for most callers is::

            client.register(
                record,
                immediate=True,
                normalize=True,
                strip_empty=True,
                validate=True,
            )

        Callers who want finer control should apply
        :func:`eidr.models.normalize_whitespace`,
        :func:`eidr.models.strip_empty_tags`, and
        :meth:`ContentRecord.validate` themselves before calling
        this method and leave all three flags at ``False``.

        Args:
            record: The :class:`ContentRecord` to register. Its
                CreationType determines the Create type
                (``CreateBasic``, ``CreateSeries``, etc.).
            immediate: When ``True``, the registry processes
                synchronously and returns the final outcome in the
                response. Required for single-record registrations
                that need an inline result. Incompatible with
                non-``NORMAL`` ``dedupe_mode`` — the registry will
                reject that combination.
            dedupe_mode: De-duplication handling. ``None`` (default)
                → ``normal`` dedupe. :attr:`DedupeMode.MANUAL` forces
                manual review; :attr:`DedupeMode.ACCEPT` /
                :attr:`DedupeMode.REVIEW` accept or force review and
                are Superparty-restricted. All override modes are
                incompatible with ``immediate=True``.
            wait_timeout: When non-``None`` on an async
                (``immediate=False``) registration, poll the returned
                token for up to ``wait_timeout`` seconds. If it
                resolves to SUCCESS with an assigned ID in that
                window, that ID is resolved and the
                :class:`ContentRecord` returned. Otherwise the
                :class:`Token` comes back, and it **may already be
                terminal**: still pending at the deadline, FAILURE
                (rejected), or SUCCESS without a record (a duplicate
                verdict). Check ``token.status``, not only
                ``isinstance``. Callers who want purely async
                behavior pass ``None`` (or omit).
            validate: When ``True``, run
                :meth:`ContentRecord.validate_strict` against the
                record (in ``"create"`` mode) before submission.
                Raises :class:`~eidr.errors.EIDRValidationError` on
                any error. Default ``False``. See the
                "Pre-submission pipeline" section above.
            normalize: When ``True``, apply
                :func:`eidr.models.normalize_whitespace` to the
                record before submission. Default ``False``.
            strip_empty: When ``True``, apply
                :func:`eidr.models.strip_empty_tags` to remove
                empty elements (which the registry rejects).
                Default ``False``.
            request_token: Optional caller-defined correlation
                token for the request (``userToken`` on
                ``<Request>``). Must be non-empty, whitespace-free,
                not 19 characters long, and unique within your
                party; the registry accepts it in place of the
                system token on status lookup and cancellation.
            operation_token: Optional caller-defined token for the
                operation (``userToken`` on ``<Operation>``), same
                rules. Both are accepted in immediate mode too.

        Returns:
            * For ``immediate=True``: **usually** the
              :class:`ContentRecord` the registry registered, with
              the newly-assigned ID populated. **However**, per EIDR
              REST API §2.1.1, when the registry is under load and
              cannot complete dedupe within the immediate-response
              window, it will fall back to async processing and
              return a :class:`Token` instead. Callers invoking
              ``immediate=True`` must therefore handle both return
              types — either check ``isinstance(result, Token)`` or
              call :meth:`Token.operation_result` unconditionally
              via a small helper. The sync-under-load case does not
              affect :meth:`match`; Match always resolves
              synchronously or returns an error.
            * For ``immediate=False`` with ``wait_timeout=None``: a
              :class:`Token` the caller polls.
            * For ``immediate=False`` with a numeric ``wait_timeout``:
              either a :class:`ContentRecord` (if polling resolved to
              SUCCESS with an ID before the timeout) or a
              :class:`Token`, whose ``status`` says whether it is
              still pending or already resolved to FAILURE (or to a
              SUCCESS without a record, such as a duplicate).

        Raises:
            EIDRDuplicateError: When dedupe identified a duplicate
                and the operation wasn't forced through.
            EIDRValidationError: When the registry rejected the
                record's structure or content.
            EIDRReadOnlyRegistryError: When targeting a read-only
                registry.
        """
        return self._create_or_match(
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

    def match(
        self,
        record: ContentRecord,
        *,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> ContentRecord | Token:
        """Dry-run dedupe check against a Content record.

        POSTs to ``/match/``. The registry evaluates the record
        against existing entries as if it were a registration but
        does not commit; the response reflects the dedupe outcome
        (typically the closest matching record).

        Match is always immediate — the Java SDK's Match operation
        implicitly uses immediate mode, and EIDR Operations confirms
        non-immediate Match is unsupported.

        Args:
            record: The :class:`ContentRecord` to test. No ID needs
                to be set.
            validate: Run :meth:`ContentRecord.validate_strict` before
                submission. See :meth:`register` for rationale;
                same opt-in default.
            normalize: Apply :func:`eidr.models.normalize_whitespace`
                before submission.
            strip_empty: Apply :func:`eidr.models.strip_empty_tags`
                before submission.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            The registry's dedupe response, typically a
            :class:`ContentRecord` representing the closest match.
            **The returned record is not the caller's submission** —
            it's whatever existing record the registry deemed the
            closest dedupe candidate. Callers that want to treat a
            match result like a resolved record should be careful
            about that distinction; the :attr:`ContentRecord.id`
            field on a match response is the matched record's ID,
            not the caller's proposed ID (the match operation never
            assigns an ID).

            A :class:`Token` is returned only in the unusual case
            that the registry defers the match (rare but possible on
            a busy sandbox); Match does not participate in the
            sync-under-load fallback the way Create/Modify do.
        """
        return self._create_or_match(
            record,
            resource_path="/match/",
            op_name="match",
            immediate=True,  # Match is always immediate
            dedupe_mode=None,  # dedupe_mode doesn't apply to Match
            wait_timeout=None,
            validate=validate,
            normalize=normalize,
            strip_empty=strip_empty,
            submission_mode=None,  # Match doesn't enforce ID presence/absence
            request_token=request_token,
            operation_token=operation_token,
        )

    def _create_or_match(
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
    ) -> Token | ContentRecord:
        """Shared submit path for :meth:`register` and :meth:`match`.

        Both operations build the same :samp:`<Create type="...">`
        inner XML; they only differ in which endpoint receives it.

        Applies the optional pre-submission pipeline
        (``normalize`` → ``strip_empty`` → ``validate``) to a copy
        of the record when any flag is set. The order matters:
        normalization first (so trimmed whitespace doesn't leave
        whitespace-only elements), then empty-tag stripping (now
        that normalization revealed which tags are really empty),
        then validation (over the cleaned version the registry
        will actually see).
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

        result = self._submit_write(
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
            # Create/Match without an inline record or a token is an
            # unexpected registry response — bare success envelopes
            # should only appear for delete/promote/alias-class writes.
            raise EIDRProtocolError(
                f"{op_name} succeeded but the registry returned "
                f"neither a record nor a token. This is unexpected; "
                f"consider enabling tracing to see the exact response."
            )
        return result

    def modification_base_auto(self, asset_id: str) -> ContentRecord:
        """Resolve first to infer ``creation_type``, then fetch the modification base.

        Convenience wrapper. Workflow::

            base = client.modification_base_auto(asset_id)
            # ...mutate base in place via codec dict...
            client.modify(base)

        For callers who already know the creation type, prefer the
        single-round-trip :meth:`modification_base` instead — this
        helper does an extra resolve to infer it.

        Resolves the asset, reads its :attr:`ContentRecord.creation_type`
        (derived from which ``ExtraObjectMetadata`` block is present),
        then calls :meth:`modification_base` with the inferred type.

        Args:
            asset_id: The Content ID (``10.5240/...``) to fetch.

        Returns:
            A :class:`ContentRecord` parsed from the modification-base
            response. The returned record's effective creation type
            matches the resolved record's.

        Raises:
            EIDRNotFoundError: The asset doesn't exist.
            EIDRClientError: The resolved record carries an
                ``<AliasContinuation>`` (alias records are not
                modifiable — aliases are handled by the Alias
                operation, not Modify).
        """
        from eidr.models.content import ContentRecord

        record = self.resolve(asset_id)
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
        return self.modification_base(asset_id, creation_type=record.creation_type)

    def modify(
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
    ) -> Token | ContentRecord:
        """Modify an existing Content record.

        The record must carry its EIDR ID (set on the record's
        :attr:`~ContentRecord.id` field) — Modify operations require
        the ID to target the existing record. The registry applies
        the change and may re-run dedupe depending on which fields
        were touched.

        Args:
            record: The :class:`ContentRecord` with the intended
                modifications. Must have an ID.
            immediate: See :meth:`register`.
            dedupe_mode: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            validate: See :meth:`register`. Same opt-in semantics;
                validation runs in ``"modify"`` mode (ID-must-be-present).
            normalize: See :meth:`register`.
            strip_empty: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            Either a :class:`ContentRecord` (immediate or polled to
            completion) or a :class:`Token` (still pending, or —
            per EIDR REST API §2.1.1 — returned from an
            ``immediate=True`` call when the registry falls back to
            async processing under load). Callers invoking
            ``immediate=True`` should handle both return types as
            documented on :meth:`register`.

        Raises:
            ValueError: When the record has no ID set.
            EIDRValidationError: When the local validator (if
                ``validate=True``) or the registry rejected the
                modification.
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
        result = self._submit_write(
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

    def delete(
        self,
        eidr_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Delete (alias-to-tombstone) a Content record.

        The registry doesn't physically remove records — Delete is
        implemented as an alias to the EIDR tombstone record
        (``10.5240/0000-0000-0000-0000-0000-X``). The record's ID
        continues to resolve but the resolution follows the alias
        chain to the tombstone.

        Args:
            eidr_id: The ID of the record to delete.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on successful immediate completion; otherwise a
            :class:`Token` for polling.
        """
        inner = build_delete(eidr_id)
        result = self._submit_write(
            resource_path="/register/",  # Delete uses the register endpoint
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"delete {eidr_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        # Delete doesn't return a record — normalize to None on success
        if isinstance(result, Token):
            return result
        return None

    def promote(
        self,
        eidr_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Promote an InDev record to Valid status.

        Promote triggers deduplication review on a record that was
        registered with ``Status=InDev``. If dedupe passes, the
        record becomes active; if dedupe finds a match, the
        operation is held for manual review.

        Args:
            eidr_id: The ID of the record to promote.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on immediate success; otherwise a :class:`Token`.
        """
        inner = build_promote(eidr_id)
        result = self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"promote {eidr_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, Token):
            return result
        return None

    def alias(
        self,
        source_id: str,
        target_id: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Alias one record to another.

        Aliasing makes ``source_id`` resolve to the record
        identified by ``target_id``. Alias chains can be followed
        transparently during resolution (see the ``follow_alias``
        parameter on :meth:`resolve`).

        Args:
            source_id: The record that will become the alias.
            target_id: The record that the alias will point to.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on immediate success; otherwise a :class:`Token`.
        """
        inner = build_alias(source_id, target_id)
        result = self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"alias {source_id} -> {target_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, Token):
            return result
        return None

    def add_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        info_xml: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Add a lightweight relationship to a record.

        Only the five lightweight relationship types (Composite,
        Packaging, Supplemental, Promotional, AlternateContent)
        can be managed through this operation. Structural
        relationships (IsSeasonOf, IsEpisodeOf) are determined by
        the record's CreationType and modified via
        :meth:`register`/:meth:`modify`.

        Args:
            source_id: The EIDR ID of the record to which the
                relationship is being added.
            relationship_type: One of the five lightweight types.
            info_xml: Pre-formed XML for the relationship info
                element (e.g., ``<PromotionInfo>...</PromotionInfo>``
                for :attr:`RelationshipType.PROMOTIONAL`). The caller
                is responsible for constructing this; the codec
                layer produces it naturally from the corresponding
                ContentRecord fields if needed.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on immediate success; otherwise a :class:`Token`.
        """
        inner = build_add_relationship(source_id, relationship_type, info_xml)
        result = self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"add_relationship {relationship_type.value} on {source_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, Token):
            return result
        return None

    def remove_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        *,
        target_id: str | None = None,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Remove lightweight relationships of a given type.

        Without ``target_id``, removes every relationship of the given
        type attached to the source record. With ``target_id``, removes
        only the relationship of that type pointing at that record.

        Args:
            source_id: The record whose relationships to remove.
            relationship_type: The relationship type to remove.
            target_id: Optional related record; when given, only that
                relationship is removed.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on immediate success; otherwise a :class:`Token`.
        """
        inner = build_remove_relationship(source_id, relationship_type, target_id=target_id)
        result = self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"remove_relationship {relationship_type.value} on {source_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, Token):
            return result
        return None

    def replace_relationship(
        self,
        source_id: str,
        relationship_type: RelationshipType,
        info_xml: str,
        *,
        immediate: bool = False,
        wait_timeout: float | None = None,
        request_token: str | None = None,
        operation_token: str | None = None,
    ) -> Token | None:
        """Atomically replace all relationships of a given type.

        Removes existing relationships of the given type and adds
        the one provided, as a single atomic operation. For
        relationships that can exist multiply, this replaces the
        entire set.

        Args:
            source_id: The record whose relationships to replace.
            relationship_type: The relationship type.
            info_xml: The replacement info element.
            immediate: See :meth:`register`.
            wait_timeout: See :meth:`register`.
            request_token: See :meth:`register`.
            operation_token: See :meth:`register`.

        Returns:
            ``None`` on immediate success; otherwise a :class:`Token`.
        """
        inner = build_replace_relationship(source_id, relationship_type, info_xml)
        result = self._submit_write(
            resource_path="/register/",
            operations_xml=[inner],
            immediate=immediate,
            dedupe_modes=None,
            wait_timeout=wait_timeout,
            operation_desc=f"replace_relationship {relationship_type.value} on {source_id}",
            request_token=request_token,
            operation_token=operation_token,
        )
        if isinstance(result, Token):
            return result
        return None

    # ─── query operations ───────────────────────────────────────────────

    # ─── batch (multi-operation) writes ─────────────────────────────────

    def register_batch(
        self,
        records: Sequence[ContentRecord],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
    ) -> BatchToken:
        """Register up to 100 Content records in one request.

        Every record becomes one ``<Create>`` operation; the registry
        runs de-duplication on each independently and issues one
        operation token per record, in submission order. Always
        asynchronous (multi-operation requests cannot be immediate).

        Args:
            records: The :class:`ContentRecord` instances to register,
                1–100 of them. The SDK does not split larger inputs.
            dedupe_mode: One :class:`DedupeMode` applied to every
                operation, or one entry per record (``None`` entries
                omit the attribute). ``ACCEPT`` and ``REVIEW`` are
                superparty-only and refused by the SDK's superparty
                gate unless the configured party is the superparty
                (``enforce_superparty_gate=False`` bypasses the check).
            request_token: Optional caller-defined ``userToken`` for
                the ``<Request>``; see :meth:`register`.
            operation_tokens: Optional per-record ``userToken`` values
                (one per record; entries may be ``None``); each must
                satisfy the user-token rules and be unique within the
                call.
            validate: See :meth:`register`; applied per record.
            normalize: See :meth:`register`; applied per record.
            strip_empty: See :meth:`register`; applied per record.

        Returns:
            A :class:`BatchToken`. ``wait`` on it, then
            :meth:`BatchToken.operation_results` for per-record IDs,
            details, and duplicate candidates.

        Raises:
            ValueError: Empty or over-sized input, or invalid user
                tokens.
            EIDRSDKPolicyError: ``accept`` / ``review`` from a
                non-superparty caller.
            EIDRRegistryError: The registry rejected the request as a
                whole (code 3 ``invalid request``).
        """
        operations = build_batch_operations(
            "create", records, validate=validate, normalize=normalize, strip_empty=strip_empty
        )
        return self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="register_batch",
        )

    def modify_batch(
        self,
        records: Sequence[ContentRecord],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
        validate: bool = False,
        normalize: bool = False,
        strip_empty: bool = False,
    ) -> BatchToken:
        """Modify up to 100 Content records in one request.

        Every record (which must carry its ID) becomes one ``<Modify>``
        operation. Arguments and return value as
        :meth:`register_batch`.
        """
        operations = build_batch_operations(
            "modify", records, validate=validate, normalize=normalize, strip_empty=strip_empty
        )
        return self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="modify_batch",
        )

    def delete_batch(
        self,
        ids: Sequence[str],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Delete (alias-to-tombstone) up to 100 records in one request.

        Args:
            ids: The EIDR IDs to delete, 1–100.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("delete", ids)
        return self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="delete_batch",
        )

    def promote_batch(
        self,
        ids: Sequence[str],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Promote up to 100 InDev records in one request.

        Args:
            ids: The EIDR IDs to promote, 1–100.
            dedupe_mode: As :meth:`register_batch`.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("promote", ids)
        return self._submit_batch(
            operations,
            dedupe_mode=dedupe_mode,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="promote_batch",
        )

    def alias_batch(
        self,
        pairs: Sequence[tuple[str, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Alias up to 100 records in one request.

        Args:
            pairs: ``(source_id, target_id)`` tuples, 1–100.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("alias", pairs)
        return self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="alias_batch",
        )

    def add_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Add up to 100 lightweight relationships in one request.

        Args:
            items: ``(source_id, relationship_type, info_xml)`` tuples,
                1–100; see :meth:`add_relationship` for ``info_xml``.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("add_relationship", items)
        return self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="add_relationship_batch",
        )

    def remove_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType] | tuple[str, RelationshipType, str | None]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Remove up to 100 lightweight relationships in one request.

        Args:
            items: ``(source_id, relationship_type)`` tuples to remove
                every relationship of that type, or
                ``(source_id, relationship_type, target_id)`` to remove
                only the one pointing at ``target_id``; 1–100.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("remove_relationship", items)
        return self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="remove_relationship_batch",
        )

    def replace_relationship_batch(
        self,
        items: Sequence[tuple[str, RelationshipType, str]],
        *,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Replace up to 100 lightweight relationships in one request.

        Args:
            items: ``(source_id, relationship_type, info_xml)`` tuples,
                1–100; see :meth:`replace_relationship`.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        operations = build_batch_operations("replace_relationship", items)
        return self._submit_batch(
            operations,
            dedupe_mode=None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="replace_relationship_batch",
        )

    def submit_batch(
        self,
        operations_xml: Sequence[str],
        *,
        dedupe_modes: Sequence[DedupeMode | None] | None = None,
        request_token: str | None = None,
        operation_tokens: Sequence[str | None] | None = None,
    ) -> BatchToken:
        """Submit pre-built operation XML as one batch (escape hatch).

        ``operations_xml`` are inner operation fragments exactly as the
        builders in :mod:`eidr.client._operations` produce them
        (``<Create type="CreateBasic">…</Create>``, ``<Delete>…``,
        etc.). The SDK does not validate them, and it cannot detect
        mixed operation types — the registry rejects a mixed batch
        with code 3 ``invalid request``, which surfaces as
        :class:`~eidr.errors.EIDRRegistryError`.

        Args:
            operations_xml: 1–100 inner operation fragments.
            dedupe_modes: Optional per-operation :class:`DedupeMode`
                entries (``None`` to omit), one per fragment.
            request_token: As :meth:`register_batch`.
            operation_tokens: As :meth:`register_batch`.

        Returns:
            A :class:`BatchToken`.
        """
        return self._submit_batch(
            list(operations_xml),
            dedupe_mode=list(dedupe_modes) if dedupe_modes is not None else None,
            request_token=request_token,
            operation_tokens=operation_tokens,
            operation_desc="submit_batch",
        )

    def _submit_batch(
        self,
        operations_xml: Sequence[str],
        *,
        dedupe_mode: DedupeMode | Sequence[DedupeMode | None] | None,
        request_token: str | None,
        operation_tokens: Sequence[str | None] | None,
        operation_desc: str,
    ) -> BatchToken:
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
        body = self._transport.post("/register/", envelope, immediate=False)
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
        tok = BatchToken(
            value=token_value,
            _client=self,
            request_token=prepared.request_token,
            operation_tokens_user=list(user_tokens),
            operation_count=len(prepared.operations_xml),
        )
        tok.last_response = parsed
        return tok

    def query(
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

        POSTs to ``/query/`` (or ``/query/?type=ID`` for
        ``id_only=True``). The registry paginates responses; use
        :attr:`QueryResults.has_more_pages` or compare
        :attr:`~QueryResults.total_matches` against the cumulative
        item count to decide whether to request another page.

        Args:
            expression: EIDR query expression. See the EIDR Registry
                Technical Overview for the grammar; common forms
                include XPath-style field navigation plus operators
                ``=``, ``HAS``, ``EXISTS``, and parenthesised boolean
                combinators (e.g.,
                ``"/FullMetadata/BaseObjectData/ReferentType IS Movie"``).
            root_id: Restrict the query to this record's family. The
                registry applies it as the ``<ID>`` of the query, and
                it narrows hard: a ``ReferentType IS Season``
                expression matched 96,213 records unrooted on
                sandbox2 and 3 rooted at one series (2026-09-12).
            page_number: 1-indexed page number.
            page_size: Records per page. The registry enforces an
                upper limit; exceeding it returns a
                ``result too long`` status code.
            id_only: When ``True``, fetch only EIDR IDs rather than
                full SimpleMetadata. Faster and lighter for callers
                that just need the ID list. Returns IDs in
                :attr:`QueryResults.ids`.
            extended_family: Widen the search to the extended family.
                Sent as the ``extendedFamily`` attribute of
                ``<Query>``; the registry ignores the URL parameter of
                the same name without saying so.

        Returns:
            A :class:`QueryResults` with pagination metadata and
            either :attr:`~QueryResults.records` (full-metadata) or
            :attr:`~QueryResults.ids` (ID-only) populated.

        Raises:
            EIDRValidationError: For malformed query expressions.
            EIDRAuthenticationError / EIDRAuthorizationError: If the
                caller isn't authorized to query.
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
        body = self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parsed = parse_response(body, operation="query")
        return parse_query_results(parsed, page_number=page_number, page_size=page_size)

    def iter_query(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_size: int = 25,
        max_results: int | None = None,
        extended_family: bool = False,
    ) -> Iterator[ContentRecord]:
        """Iterate full-metadata query results, auto-paging.

        R2#1 (0.1.0b2): ergonomic parity with the status-lookup
        iterators. Removes the page-tracking boilerplate from
        callers walking long query result sets.

        Yields one :class:`ContentRecord` per match across all
        pages. Stops when the underlying :meth:`query` reports no
        more pages (via :attr:`QueryResults.has_more_pages`) or
        when ``max_results`` is reached.

        For ID-only iteration, use :meth:`iter_query_ids` (yields
        strings, much lighter wire payload).

        Args:
            expression: EIDR query expression. See :meth:`query`.
            root_id: Restrict to one record's family. See
                :meth:`query`.
            page_size: Records per underlying call. Default 25.
                Larger values reduce the number of round-trips but
                increase per-call response size.
            max_results: Optional cap on the total number of records
                yielded across all pages. ``None`` (default) means
                unlimited — recommended for known-bounded queries
                only; set explicitly for broad queries.
            extended_family: Widen to the extended family. See
                :meth:`query`.

        Yields:
            One :class:`ContentRecord` per match, in registry order.

        Example::

            for record in client.iter_query(
                "/FullMetadata/BaseObjectData/ReferentType IS Movie",
                max_results=500,
            ):
                print(record.id, record.resource_name)
        """
        yielded = 0
        page_number = 1
        while True:
            results = self.query(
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

    def iter_query_ids(
        self,
        expression: str,
        *,
        root_id: str | None = None,
        page_size: int = 25,
        max_results: int | None = None,
        extended_family: bool = False,
    ) -> Iterator[str]:
        """Iterate ID-only query results, auto-paging.

        Like :meth:`iter_query` but yields EIDR ID strings instead
        of full :class:`ContentRecord` instances. Significantly
        faster and lighter for bulk-ID workflows (e.g., walking a
        large result set to feed a downstream batch process).

        Args:
            expression: EIDR query expression. See :meth:`query`.
            root_id: Restrict to one record's family. See
                :meth:`query`.
            page_size: Records per underlying call. Default 25.
            max_results: Optional cap on the total number of IDs
                yielded across all pages.
            extended_family: Widen to the extended family. See
                :meth:`query`.

        Yields:
            EIDR ID strings.
        """
        yielded = 0
        page_number = 1
        while True:
            results = self.query(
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

    def graph_traversal(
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

        POSTs to ``/object/graph/``. Supports the nine traversal
        operations enumerated in :class:`GraphTraversalType`: full
        ancestor/descendant walks with optional filters, single-hop
        parent/child lookups, and specialized series/leaf queries.

        Each result comes back as a :class:`GraphRow` carrying the
        ``<GenerationsAbove>`` / ``<GenerationsBelow>`` distance the
        registry reported for it, which is what a tree view needs and
        what a bare record cannot express.

        Args:
            operation: Which traversal to invoke (see
                :class:`GraphTraversalType`).
            eidr_id: The EIDR ID anchoring the traversal.
            referent_type_filter: Optional filter on the target
                records' ``ReferentType`` (``Movie``, ``TV``, etc.).
                Only meaningful for ancestor/descendant variants.
            structural_type_filter: Optional filter on
                ``StructuralType`` (``Abstraction``, ``Performance``,
                ``Digital``, ``Interactive``).
            relationship_type_filter: Optional filter on the
                structural relationship (``isSeasonOf``, etc.).
            extended_family: Widen the walk to the extended family.
                Available only for ``FIND_DESCENDANTS``,
                ``GET_LEAF_DESCENDANTS`` and ``GET_CHILDREN`` — the
                registry rejects the attribute elsewhere, so asking
                for it raises :class:`ValueError` without a
                round-trip.
            id_only: Request IDs instead of full records
                (``?type=ID``). The distances still come back, so an
                ID-only walk is the cheap way to build a tree: on
                sandbox2 a 156-record ``FindDescendants`` was 73 KB
                with metadata and 13 KB without.

        Returns:
            A :class:`GraphResults`. It is a :class:`QueryResults`, so
            :attr:`~QueryResults.records` and
            :attr:`~QueryResults.ids` work as before;
            :attr:`~GraphResults.rows` pairs each result with its
            distance, and ``GET_SERIES_ANCESTRY`` fills
            :attr:`~GraphResults.series_ancestry` instead.

        Raises:
            EIDRNotFoundError: The anchor ID doesn't exist.
            EIDRValidationError: For unsupported filter values.
            ValueError: For ``extended_family`` on an operation that
                does not accept it.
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
        body = self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parsed = parse_response(body, operation=f"graph_traversal {operation.value} {eidr_id}")
        return parse_graph_results(parsed)

    def query_xml(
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

        Like :meth:`query`, but hands back the raw ``<Response>``
        envelope rather than a parsed :class:`QueryResults`. For
        tools whose job is to reproduce registry output byte for
        byte, and for callers who want to defer or skip parsing.

        The status envelope is still checked, so a rejected query
        raises the same typed exception it would through
        :meth:`query`. That is the whole reason to use this rather
        than reaching for the transport: a caller who does the latter
        has to re-implement the error mapping, and a registry that
        answers HTTP 200 with a failure status makes that easy to get
        wrong.

        Args:
            expression: EIDR query expression. See :meth:`query`.
            root_id: Restrict to one record's family. See :meth:`query`.
            page_number: 1-indexed page number.
            page_size: Records per page.
            id_only: Request IDs rather than full records.
            extended_family: Widen to the extended family.

        Returns:
            The verbatim response body as ``bytes``.

        Raises:
            EIDRValidationError: For malformed query expressions.
            EIDRAuthenticationError / EIDRAuthorizationError: If the
                caller isn't authorized to query.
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
        body = self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parse_response(body, operation="query_xml")
        return body.encode("utf-8") if isinstance(body, str) else body

    def graph_traversal_xml(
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
        """Walk the graph and return the registry's verbatim response bytes.

        Like :meth:`graph_traversal`, but hands back the raw
        ``<Response>`` envelope. The generation distances are in
        those bytes as ``<GenerationsAbove>`` / ``<GenerationsBelow>``
        siblings of each record — though if that is all you want,
        :meth:`graph_traversal` parses them into
        :attr:`GraphRow.distance` for you.

        The status envelope is checked before the bytes are returned,
        so a traversal the registry rejects raises rather than
        handing back an error document.

        Args:
            operation: Which traversal to invoke.
            eidr_id: The EIDR ID anchoring the traversal.
            referent_type_filter: Optional ``ReferentType`` filter.
            structural_type_filter: Optional ``StructuralType`` filter.
            relationship_type_filter: Optional ``RelationshipType`` filter.
            extended_family: Widen the walk. See :meth:`graph_traversal`
                for which operations accept it.
            id_only: Request IDs rather than full records.

        Returns:
            The verbatim response body as ``bytes``.

        Raises:
            EIDRNotFoundError: The anchor ID doesn't exist.
            EIDRRegistryError: ``GetParent`` on a root (Code 18) and
                ``GetChildren`` on a leaf (Code 19) are registry
                errors, not empty results.
            ValueError: For ``extended_family`` on an operation that
                does not accept it.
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
        body = self._transport.post(
            resource_path, envelope, immediate=True, requires_writable=False
        )
        parse_response(body, operation=f"graph_traversal_xml {operation.value} {eidr_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    def modification_base_xml(
        self,
        asset_id: str,
        *,
        creation_type: CreationType,
    ) -> bytes:
        """Fetch a modification base and return the verbatim response bytes.

        Like :meth:`modification_base`, but hands back exactly what
        the registry sent instead of a :class:`ContentRecord`.

        Use this when the bytes themselves matter. :meth:`modification_base`
        parses the body and re-serializes it through
        :class:`~eidr.models.content.ContentRecord`, which is
        infoset-faithful but chooses its own namespace prefixes — so a
        tool writing the base to a file for a human to edit gets a
        document that differs cosmetically from the registry's. This
        method does not touch the bytes.

        Note that :meth:`modification_base` also injects the ``<ID>``
        the registry omits from the response body, so that its result
        round-trips through :meth:`modify`. These bytes carry no
        ``<ID>``; a caller editing them must add one before
        submitting.

        Args:
            asset_id: The Content ID to fetch a base for.
            creation_type: The record's :class:`CreationType`.
                Required, and getting it wrong returns a wrong-shape
                body — see :meth:`modification_base`.

        Returns:
            The verbatim response body as ``bytes``.

        Raises:
            EIDRNotFoundError: The asset doesn't exist.
            EIDRValidationError: ``creation_type`` doesn't match the
                asset's actual creation type.
        """
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        body = self._transport.get(
            f"/object/modificationbase/{asset_id}",
            params={"type": f"Create{creation_type.value}"},
        )
        parse_response(body, operation=f"modification_base_xml {asset_id}")
        return body.encode("utf-8") if isinstance(body, str) else body

    def party_query(
        self,
        query_xml: str,
        *,
        full: bool = False,
    ) -> ParsedResponse:
        """Query the Party registry with a caller-supplied query body.

        Unlike the content ``query`` service, the Party query
        endpoint takes the query element **directly** as the POST
        body (no ``<Request><Operation>`` wrapper, per the EIDR 2.6
        REST API Reference §2.3.15). Typical bodies are
        ``<FindPartiesByName>`` or ``<FindPartiesFromCatalog>``; the
        full grammar is documented in ``party-query.xsd``.

        This iteration exposes the low-level escape-hatch API — the
        caller builds the query XML and receives the parsed response
        envelope. The typed convenience helpers
        :meth:`find_parties_by_name` and
        :meth:`find_parties_from_catalog` build on top of this
        method.

        Args:
            query_xml: The complete ``<FindPartiesByName>`` (or
                similar) XML body, well-formed and with the EIDR
                namespace declared.
            full: If ``True``, request full Party records in the
                response (``?type=full`` query parameter). If
                ``False`` (default), return ID-only matches.
                Mirrors Java's ``bFull`` parameter.

        Returns:
            The :class:`ParsedResponse` envelope. Callers can extract
            per-party results from
            :attr:`ParsedResponse.root` via namespace-qualified XPath
            against the registry's party-query response schema.

        Raises:
            EIDRAuthenticationError / EIDRAuthorizationError: If the
                caller isn't authorized for the Party service.
        """
        if not query_xml or not query_xml.strip():
            raise ValueError("query_xml must not be empty")
        params = {"type": "full"} if full else None
        body = self._transport.post(
            "/party/query/",
            query_xml,
            immediate=True,
            requires_writable=False,
            params=params,
        )
        return parse_response(body, operation="party_query")

    def service_query(
        self,
        query_xml: str,
        *,
        full: bool = False,
    ) -> ParsedResponse:
        """Query the Video Service registry with a caller-supplied query body.

        Same escape-hatch pattern as :meth:`party_query`: the caller
        provides the full XML body and receives the parsed envelope.
        POSTs to ``/service/query/`` per the EIDR 2.6 REST API
        Reference.

        Args:
            query_xml: The complete query-element XML body.
            full: If ``True``, request full Service records via the
                ``?type=full`` query parameter. **Note:** the Java
                reference SDK's literals map has the service-side
                full path commented out, suggesting it may not be
                supported by all registry versions. If the registry
                rejects ``?type=full``, the rejection propagates as
                a typed exception (typically
                :class:`EIDRValidationError` for ``Code 9 syntax
                error``) — there's no automatic fallback. Live
                integration verifies that ``find_services_from_catalog``
                without ``full=True`` works against sandbox2; the
                ``full=True`` path is best-effort.

        Returns:
            The :class:`ParsedResponse` envelope.
        """
        if not query_xml or not query_xml.strip():
            raise ValueError("query_xml must not be empty")
        params = {"type": "full"} if full else None
        body = self._transport.post(
            "/service/query/",
            query_xml,
            immediate=True,
            requires_writable=False,
            params=params,
        )
        return parse_response(body, operation="service_query")

    # ─── Typed query helpers (M11-B) ─────────────────────────────────────

    def find_parties(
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
        response = self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    def find_parties_by_name(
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
        """Find Parties matching a name string.

        Typed convenience wrapper over :meth:`party_query`. Builds a
        ``<FindPartiesByName>`` body with the given parameters and
        posts it. Mirrors Java's
        ``PartyQuery.findPartiesByName(request, includeAltNames, bFull)``.

        Args:
            party_name: Name (or substring) to match.
            include_alt_names: If true, also match alternate names.
                Default true.
            role_filter: Optional role filter (e.g. ``"registrant"``,
                ``"editor"``).
            active_filter: ``"active"``, ``"inactive"``, or ``"all"``.
                Default ``"active"`` to match Java SDK behavior. Pass
                ``"all"`` to include both active and inactive records.
            page_number: 1-indexed page number. Default 1.
            page_size: Page size. Default 20.
            continuation_token: Optional continuation token for
                stateful paging across very large result sets.
            full: If true, request full Party records in the
                response. Default false (ID-only).

        Returns:
            A :class:`PartyQueryResults` exposing
            :attr:`~PartyQueryResults.total_matches`,
            :attr:`~PartyQueryResults.party_ids` (when ``full=False``),
            :attr:`~PartyQueryResults.parties` (when ``full=True``),
            and :attr:`~PartyQueryResults.continuation_token` for
            paging. The underlying :class:`ParsedResponse` is
            available via :attr:`~PartyQueryResults.raw_response`.
        """
        body_xml = build_find_parties_by_name(
            party_name=party_name,
            include_alt_names=include_alt_names,
            role_filter=role_filter,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    def find_parties_from_catalog(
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
        """Find Parties in EIDR's curated catalog matching a name.

        Searches against EIDR's curated catalog rather than the open
        party namespace. Useful for finding well-known organizations
        (studios, distributors) by canonical name. Mirrors Java's
        ``PartyQuery.findPartiesFromCatalog``.

        Same parameters as :meth:`find_parties_by_name` except no
        ``include_alt_names`` (the catalog already normalizes
        alternate names).

        Returns:
            A :class:`PartyQueryResults`.
        """
        body_xml = build_find_parties_from_catalog(
            party_name=party_name,
            role_filter=role_filter,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = self.party_query(body_xml, full=full)
        return PartyQueryResults.from_response(response)

    def find_services(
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
        response = self.service_query(body_xml)
        return ServiceQueryResults.from_response(response)

    def find_services_by_name(
        self,
        service_name: str,
        *,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> ServiceQueryResults:
        """Find Video Services matching a name string.

        Mirrors Java's ``ServiceQuery.findServicesByName``. No
        ``role_filter`` (services don't have roles) and no
        ``include_alt_names`` (services don't have alternate-name
        search per ``service.xsd``'s ``serviceQueryType``).

        Returns:
            A :class:`ServiceQueryResults`.
        """
        body_xml = build_find_services_by_name(
            service_name=service_name,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = self.service_query(body_xml, full=full)
        return ServiceQueryResults.from_response(response)

    def find_services_from_catalog(
        self,
        service_name: str,
        *,
        active_filter: str = "active",
        page_number: int = 1,
        page_size: int = 20,
        continuation_token: str | None = None,
        full: bool = False,
    ) -> ServiceQueryResults:
        """Find Video Services in EIDR's curated catalog matching a name.

        Mirrors Java's ``ServiceQuery.findServicesFromCatalog``.

        Returns:
            A :class:`ServiceQueryResults`.
        """
        body_xml = build_find_services_from_catalog(
            service_name=service_name,
            active_filter=active_filter,
            page_number=page_number,
            page_size=page_size,
            continuation_token=continuation_token,
        )
        response = self.service_query(body_xml, full=full)
        return ServiceQueryResults.from_response(response)

    # ─── Party / Video Service write operations ─────────────────────────
    #
    # Wire-shape note: Unlike Content writes (which wrap each
    # operation in ``<Operation><Create>...</Create></Operation>``
    # inside a ``<Request>`` envelope), Party and Service writes
    # POST the bare wrapper element (``<CreateParty>``, ``<Party>``,
    # ``<CreateService>``, ``<Service>``) directly as the request
    # body. Reference: Java SDK ``PartyAdmin.java`` and
    # ``ServiceAdmin.java``. The envelope builders for these live in
    # :mod:`eidr.client._operations`.
    #
    # Earlier milestone notes said Party writes were not planned —
    # that was based on a strict reading of REST API §1.1.3 which
    # listed only Resolution and Query as public Party services.
    # The Java reference SDK ships full Party admin operations, and
    # in practice these endpoints are exposed for parties that hold
    # appropriate credentials. Shipping them parallel to Service
    # writes per maintainer direction.
    #
    # Authorization caveat: All Party write operations
    # (``create_party``, ``modify_party``, ``delete_party``,
    # ``alias_party``, ``activate_party``, ``deactivate_party``,
    # ``change_party_password``) and most Service write
    # operations are administrative. The registry decides per-
    # call whether the caller's party + role + credentials
    # authorize the operation. A failure surfaces as
    # :class:`~eidr.errors.EIDRAuthorizationError` (HTTP 403 with
    # registry-side ``AccessDenied`` / ``RoleNotAuthorized``
    # status). Callers should not assume these methods will
    # always succeed for any authenticated party — Operations-
    # role-only operations like ``activate_party`` will refuse
    # for ordinary registrants.

    def create_service(
        self,
        record: ServiceRecord,
        *,
        wait_timeout: float | None = None,
    ) -> ServiceRecord | Token | None:
        """Create a new Video Service record.

        POSTs the service body wrapped in ``<CreateService>`` to
        ``/service/create/``. The registry assigns an ID
        (``10.5239/...``) and returns the created service inline.

        .. note::

            Service-administration submissions are always sent with
            ``immediate=true``. The ``wait_timeout`` parameter only
            affects what the SDK does if the registry nevertheless
            returns a :class:`Token` (typical under load — REST API
            §2.1.1). There is no opt-in for asynchronous Service
            administration submission.

        The registry may, under load, return a :class:`Token` instead
        of an inline record (the operation deferred to async). The
        SDK handles both shapes; callers pattern-match on the return
        type the same way as for :meth:`register`.

        Args:
            record: A :class:`ServiceRecord` carrying the service
                body. Per the schema (``serviceCreationType``), the
                body's ``<ID>`` element should be omitted — the
                registry assigns the ID. ``ServiceName`` and
                ``Active`` are required; everything else is optional.
            wait_timeout: If a :class:`Token` is returned and this
                is non-``None``, poll up to this many seconds before
                returning. See :meth:`register` for details.

        Returns:
            * :class:`ServiceRecord`: created service body echoed
              back inline.
            * :class:`Token`: registry deferred; caller polls (or
              this is auto-polled if ``wait_timeout`` is set).
            * ``None``: registry acknowledged success without
              echoing a body or token (rare for create).
        """
        body_xml = build_create_service_body(record.to_xml())
        return cast(
            "ServiceRecord | Token | None",
            self._submit_admin(
                resource_path="/service/create/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"create_service {record.id or '<new>'}",
                record_kind="service",
            ),
        )

    def modify_service(
        self,
        record: ServiceRecord,
        *,
        wait_timeout: float | None = None,
    ) -> ServiceRecord | Token | None:
        """Modify an existing Video Service record.

        POSTs the service body wrapped in ``<Service>`` to
        ``/service/modify/``. The body must include the service's
        ``<ID>`` (otherwise the registry has nothing to target).

        Args:
            record: A :class:`ServiceRecord` with the current full
                state of the service. Per the wire contract, modify
                replaces the entire record content — partial updates
                are not supported at the registry level.
            wait_timeout: See :meth:`create_service`.

        Returns:
            Same shape as :meth:`create_service`.
        """
        if not record.id:
            raise ValueError(
                "modify_service requires record.id to be set; "
                "the registry needs to know which service to modify."
            )
        body_xml = build_modify_service_body(record.to_xml())
        return cast(
            "ServiceRecord | Token | None",
            self._submit_admin(
                resource_path="/service/modify/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"modify_service {record.id}",
                record_kind="service",
            ),
        )

    def delete_service(self, service_id: str) -> None:
        """Delete a Video Service record.

        POSTs (with empty body) to ``/service/delete/{service_id}``.
        Like content delete, the registry doesn't physically remove
        the record — it aliases the ID to a tombstone.

        Args:
            service_id: The service ID to delete (``10.5239/...``).
        """
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = self._transport.post(
            f"/service/delete/{service_id}",
            "",
            immediate=True,
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"delete_service {service_id}")

    def alias_service(self, source_id: str, target_id: str) -> None:
        """Alias one service ID to another.

        POSTs (with empty body) to
        ``/service/alias/{source_id}?target={target_id}``. After
        the operation, ``source_id`` resolves to the same service as
        ``target_id``.
        """
        source_id = coerce_id_to_str(source_id, param_name="source_id")
        target_id = coerce_id_to_str(target_id, param_name="target_id")
        body = self._transport.post(
            f"/service/alias/{source_id}",
            "",
            immediate=True,
            params={"target": target_id},
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"alias_service {source_id} -> {target_id}")

    def set_service_parent(self, service_id: str, parent_id: str) -> None:
        """DEPRECATED: the registry has no reparent-service operation.

        Verified on sandbox2 on 2026-09-12: ``POST
        /service/parent/{service_id}?parent={parent_id}`` (with two
        freshly created services) answers ``Code 3 invalid request``.
        The Administrative API Reference defines ``/service/parent/{id}``
        as a GET only (:meth:`service_parent`), and the Java SDK never
        had a reparent call. A service's parent is the ``Parent`` field
        of its record: set it with :meth:`modify_service` on the full
        record, which is what the command-line tools do.

        Since 1.4 this method sends nothing: it emits
        :class:`DeprecationWarning` and raises
        :class:`~eidr.errors.EIDRSDKPolicyError` (policy
        ``"service_reparent_unsupported"``). Until 1.4 it sent the request
        and raised the registry's ``Code 3`` rejection. It will be removed
        in 2.0.

        Raises:
            EIDRSDKPolicyError: Always, before any request is sent.
        """
        warnings.warn(
            "Client.set_service_parent() is deprecated: the registry has no "
            "reparent-service operation (POST /service/parent/ answers code 3 "
            "invalid request; verified 2026-09-12). Set the Parent field of the "
            "service record and call modify_service() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        parent_id = coerce_id_to_str(parent_id, param_name="parent_id")
        refuse_service_reparent(service_id, parent_id, operation="set_service_parent")

    def service_children(
        self,
        service_id: str,
        *,
        include_inactive: bool = False,
    ) -> ServiceChildrenResults:
        """List the immediate children of a Video Service.

        GETs ``/service/children/{service_id}?all={true|false}``.
        Returns a typed :class:`ServiceChildrenResults` exposing
        the children as a list of IDs and (when the registry returns
        full bodies) a list of XML strings parseable into
        :class:`~eidr.models.service.ServiceRecord` instances. The
        underlying :class:`ParsedResponse` is retained as an escape
        hatch via :attr:`ServiceChildrenResults.raw_response`.

        Not paginated at the registry level — the response contains
        all children at once. For most service hierarchies this is
        a small list (a few to a few dozen). Service trees with
        thousands of children would produce large responses; the
        SDK does not page.

        Args:
            service_id: The Service ID whose children to list.
            include_inactive: If true, include children whose
                ``Active`` flag is false. Default is false (active
                children only). Mirrors the Java SDK's
                ``includeInactive`` parameter on
                ``ServiceGraph.getServiceChildren``.

        Returns:
            A :class:`ServiceChildrenResults` with the parent
            ``service_id`` echoed back, plus
            :attr:`~ServiceChildrenResults.child_ids` and/or
            :attr:`~ServiceChildrenResults.children` populated
            depending on the registry's response shape.
        """
        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = self._transport.get(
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

    def service_parent(self, service_id: str) -> ServiceRecord | None:
        """Return the parent of a Video Service, or ``None`` if at the root.

        GETs ``/service/parent/{service_id}``. A root-level service
        answers ``Code 18 no parent`` (returned here as ``None``);
        older registries answered ``Code 4 not found``, which is
        disambiguated by its Details text. The registry returns
        the parent's full Service body if one exists. If the service
        has no parent, the registry returns a ``Code 4 not found``
        envelope whose ``<Details>`` text refers to the parent (e.g.
        ``"No parent service"``); this method translates that to
        ``None``.

        If the *queried* service ID itself doesn't exist, the
        registry also returns ``Code 4 not found``, but with
        ``<Details>`` referring to the queried ID. This method
        re-raises :class:`EIDRNotFoundError` in that case so the
        caller can distinguish "service exists, no parent" from
        "service doesn't exist".

        Other registry errors (auth, validation, etc.) propagate as
        their normal typed exceptions.

        Mirrors the Java SDK's ``ServiceGraph.getServiceParent``.
        Counterpart to :meth:`set_service_parent`.

        Args:
            service_id: The Service ID whose parent to fetch.

        Returns:
            A :class:`~eidr.models.service.ServiceRecord` for the
            parent service, or ``None`` if the service is at the
            root of its hierarchy.

        Raises:
            EIDRNotFoundError: If the queried ``service_id`` itself
                doesn't exist in the registry. (Distinct from "the
                service exists but has no parent", which returns
                ``None``.)
        """
        from eidr.models.service import ServiceRecord

        service_id = coerce_id_to_str(service_id, param_name="service_id")
        body = self._transport.get(f"/service/parent/{service_id}")

        # The registry can respond in two shapes here:
        #   1. A bare <Service> body — the parent's full record.
        #   2. A <Response> envelope — typically Code 4 not-found
        #      either when the service is at the root, or when the
        #      queried service ID itself doesn't exist.
        # parse_response classifies into "record" / "envelope" and
        # raises typed exceptions for any non-zero status.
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
            # Disambiguate "service is at root" from "service doesn't
            # exist" via the <Details> text. The "no parent" case
            # mentions parent; the "not found" case mentions the
            # queried ID. If unsure, re-raise — the caller can decide
            # how to handle the ambiguity.
            details = (getattr(exc, "details", None) or "").lower()
            if not details or "parent" in details:
                # "No parent service" / similar → genuine root case.
                # Empty details we treat conservatively as root —
                # the registry's typical "ID not found" responses do
                # populate Details with the queried ID.
                return None
            if service_id.lower() in details:
                # Details mentions the queried ID — service itself
                # doesn't exist. Surface to caller.
                raise
            # Ambiguous Details — re-raise so the caller can inspect
            # the exception and decide. Better to surface than to
            # silently swallow.
            raise

        if parsed.kind == "record":
            return ServiceRecord.from_xml(body)

        # Envelope with Code 0 — unusual for /service/parent/, but if
        # it happens (e.g. registry returns "no parent" with Code 0
        # and an empty payload rather than Code 4), treat it as None.
        return None

    def create_party(
        self,
        record: PartyRecord,
        password: str,
        *,
        wait_timeout: float | None = None,
    ) -> PartyRecord | Token | None:
        """Create a new Party record.

        POSTs the party body (with embedded password) wrapped in
        ``<CreateParty>`` to ``/party/create/``. The registry
        assigns an ID (``10.5237/XXXX-XXXX``) and returns the
        created party inline.

        The password is bundled into the request body per the
        schema's ``partyCreationType`` — this is the only operation
        in the SDK where a password traverses the wire (other than
        :meth:`change_party_password`). Treat the password argument
        as a sensitive value: avoid logging, prefer environment-
        variable injection over hardcoding.

        Args:
            record: A :class:`PartyRecord` carrying the party body.
                Like service create, the ID should be unset — the
                registry assigns it. The body's ``<Password>``
                element, if present, is overwritten by the
                ``password`` argument.
            password: The new party's password. Required.
            wait_timeout: See :meth:`create_service`.

        Returns:
            Same shape as :meth:`create_service`, but with
            :class:`PartyRecord` instead of :class:`ServiceRecord`.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate is enforced
                (the default) and the configured caller's Party ID
                does not match the configured Superparty ID. See
                :meth:`__init__` for the
                ``enforce_superparty_gate`` and ``superparty_id``
                kwargs.
        """
        self._check_superparty_gate("create_party")
        if not password:
            raise ValueError("password must be non-empty")
        body_xml = embed_party_password(record.to_xml(), password)
        body_xml = build_create_party_body(body_xml)
        return cast(
            "PartyRecord | Token | None",
            self._submit_admin(
                resource_path="/party/create/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"create_party {record.id or '<new>'}",
                record_kind="party",
            ),
        )

    def modify_party(
        self,
        record: PartyRecord,
        *,
        wait_timeout: float | None = None,
    ) -> PartyRecord | Token | None:
        """Modify an existing Party record.

        POSTs the party body wrapped in ``<Party>`` to
        ``/party/modify/``. Per the schema, modify uses
        ``partyResolutionType`` (NOT ``partyCreationType``) — no
        password element appears in the body. Use
        :meth:`change_party_password` to update a password.

        Args:
            record: A :class:`PartyRecord` with the current full
                state of the party. Modification replaces the entire
                record content — partial updates are not supported
                at the registry level.
            wait_timeout: See :meth:`create_service`.

        Returns:
            Same shape as :meth:`create_service`.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("modify_party")
        if not record.id:
            raise ValueError(
                "modify_party requires record.id to be set; "
                "the registry needs to know which party to modify."
            )
        body_xml = build_modify_party_body(record.to_xml())
        return cast(
            "PartyRecord | Token | None",
            self._submit_admin(
                resource_path="/party/modify/",
                body_xml=body_xml,
                wait_timeout=wait_timeout,
                operation_desc=f"modify_party {record.id}",
                record_kind="party",
            ),
        )

    def delete_party(self, party_id: str) -> None:
        """Delete a Party record (alias to tombstone).

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("delete_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = self._transport.post(
            f"/party/delete/{party_id}",
            "",
            immediate=True,
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"delete_party {party_id}")

    def alias_party(self, source_id: str, target_id: str) -> None:
        """Alias one party ID to another.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("alias_party")
        source_id = coerce_id_to_str(source_id, param_name="source_id")
        target_id = coerce_id_to_str(target_id, param_name="target_id")
        body = self._transport.post(
            f"/party/alias/{source_id}",
            "",
            immediate=True,
            params={"target": target_id},
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"alias_party {source_id} -> {target_id}")

    def activate_party(self, party_id: str) -> None:
        """Mark a Party as active.

        POSTs (empty body) to ``/party/activate/{party_id}``.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("activate_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = self._transport.post(
            f"/party/activate/{party_id}",
            "",
            immediate=True,
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"activate_party {party_id}")

    def deactivate_party(self, party_id: str) -> None:
        """Mark a Party as inactive.

        POSTs (empty body) to ``/party/deactivate/{party_id}``.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("deactivate_party")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = self._transport.post(
            f"/party/deactivate/{party_id}",
            "",
            immediate=True,
        )
        # A registry-level rejection arrives as HTTP 200 with a non-zero
        # <Code>; parse_response raises the typed exception for it. Until
        # 1.2.0 the body was discarded and the write read as success.
        parse_response(body, operation=f"deactivate_party {party_id}")

    def change_party_password(self, party_id: str, new_password: str) -> None:
        """Change a Party's password.

        POSTs (empty body) to
        ``/party/password/{party_id}?password={new_password}``.

        Like :meth:`create_party`, this is one of the rare operations
        where a password traverses the wire. The password sits in
        the URL query string; the SDK URL-encodes the value
        (so a password containing ``&``, ``+``, ``%``, ``=``, or a
        space won't corrupt the request) and **redacts the
        ``password=`` parameter from any trace records** so the
        password doesn't appear in trace logs.

        Raises:
            EIDRSDKPolicyError: If the Superparty gate refuses
                the operation. See :meth:`create_party`.
        """
        self._check_superparty_gate("change_party_password")
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        if not new_password:
            raise ValueError("new_password must be non-empty")
        body = self._transport.post(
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

    def resolve_user(self, user_id: str) -> UserRecord:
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
        body = self._transport.get(f"/user/resolve/{user_id}", params={"type": "full"})
        parsed = parse_response(body, operation=f"resolve_user {user_id}")
        return user_record_from(parsed, user_id)

    def list_users(self, party_id: str) -> list[str]:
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
        body = self._transport.get("/user/get/", params={"partyID": party_id})
        parsed = parse_response(body, operation=f"list_users {party_id}")
        return id_list_from(parsed, "UserID")

    def create_user(self, record: UserRecord, password: str) -> UserRecord:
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
        body = self._transport.post("/user/create/", body_xml, immediate=True)
        parsed = parse_response(body, operation="create_user")
        new_id = extract_status_details(parsed)
        if not new_id or not new_id.startswith("10.5238/"):
            raise EIDRProtocolError(
                "create_user succeeded but the registry returned no new user ID "
                f"in <Details> (got {new_id!r}). Enable tracing for details."
            )
        return self.resolve_user(new_id)

    def modify_user(self, record: UserRecord) -> None:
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
        body = self._transport.post("/user/modify/", body_xml, immediate=True)
        parse_response(body, operation=f"modify_user {record.id}")

    def reparent_user(self, user_id: str, party_id: str) -> None:
        """Move a User to another Party.

        POSTs an empty body to ``/user/reparent/{id}?partyID=``. The
        Party a user belongs to is what the registry authorizes its
        calls against, so this changes what the account can do.
        """
        self._check_superparty_gate("reparent_user")
        user_id = require_user_id(user_id)
        party_id = coerce_id_to_str(party_id, param_name="party_id")
        body = self._transport.post(
            f"/user/reparent/{user_id}", "", immediate=True, params={"partyID": party_id}
        )
        parse_response(body, operation=f"reparent_user {user_id} -> {party_id}")

    def activate_user(self, user_id: str) -> None:
        """Allow a User account to authenticate again."""
        self._check_superparty_gate("activate_user")
        user_id = require_user_id(user_id)
        body = self._transport.post(f"/user/activate/{user_id}", "", immediate=True)
        parse_response(body, operation=f"activate_user {user_id}")

    def deactivate_user(self, user_id: str) -> None:
        """Stop a User account from authenticating.

        This is how a user is retired: the registry has no user-delete
        operation, so a deactivated account stays resolvable with
        ``Active`` false.
        """
        self._check_superparty_gate("deactivate_user")
        user_id = require_user_id(user_id)
        body = self._transport.post(f"/user/deactivate/{user_id}", "", immediate=True)
        parse_response(body, operation=f"deactivate_user {user_id}")

    def change_user_password(self, user_id: str, new_password: str) -> None:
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
        body = self._transport.post(
            f"/user/password/{user_id}", "", immediate=True, params={"password": new_password}
        )
        parse_response(body, operation=f"change_user_password {user_id}")

    def validate_credentials(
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
        body = self._transport.get(
            "/credentials/validate/",
            params={"partyID": party_id, "userID": user_id, "password": password},
        )
        return credential_validation_from(body, user_id)

    def acl_read(self, asset_id: str, acl_type: AclType | str) -> list[str]:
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
        body = self._transport.get(f"/permissions/read/{asset_id}", params={"aclType": acl.value})
        parsed = parse_response(body, operation=f"acl_read {acl.value} on {asset_id}")
        return id_list_from(parsed, "PartyID")

    def acl_add(self, asset_id: str, acl_type: AclType | str, party_id: str) -> None:
        """Grant a Party a permission on a record.

        POSTs an empty body to
        ``/permissions/add/{id}?aclType=&partyID=``. Adding a party
        already on the list appends a duplicate entry rather than
        failing; :meth:`acl_read` de-duplicates what it returns.
        """
        self._check_superparty_gate("acl_add")
        self._acl_write("add", asset_id, acl_type, party_id=party_id)

    def acl_remove(self, asset_id: str, acl_type: AclType | str, party_id: str) -> None:
        """Revoke a Party's permission on a record."""
        self._check_superparty_gate("acl_remove")
        self._acl_write("remove", asset_id, acl_type, party_id=party_id)

    def acl_clear(self, asset_id: str, acl_type: AclType | str) -> None:
        """Empty one of a record's access-control lists.

        The Superparty remains on the list afterwards (probed
        2026-09-07): the registry keeps its own access.
        """
        self._check_superparty_gate("acl_clear")
        self._acl_write("clear", asset_id, acl_type, party_id=None)

    def _acl_write(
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
        body = self._transport.post(
            f"/permissions/{operation}/{asset_id}", "", immediate=True, params=params
        )
        parse_response(body, operation=f"acl_{operation} {acl.value} on {asset_id}")

    def set_party_roles(self, party_id: str, roles: Sequence[str]) -> PartyRecord:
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
        current = self.resolve_party(party_id)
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
        self.modify_party(current)
        refreshed = self.resolve_party(party_id)
        if not isinstance(refreshed, PartyRecord):  # pragma: no cover - defensive
            raise EIDRProtocolError(f"set_party_roles {party_id}: re-resolve did not return one.")
        return refreshed

    def system_status(self) -> SystemStatus:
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
        body = self._transport.get("/system/view")
        parsed = parse_response(body, operation="system_status")
        return SystemStatus.from_response(parsed)

    def system_sql(self, sql: str) -> str:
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
        return self._transport.get(f"/system/sql/{quoted}")

    # ─── system controls ────────────────────────────────────────────────
    #
    # The four state-changing system endpoints (Administrators Handbook
    # 6.3-6.9 and 7.12). All Superparty-only, all gated. Each was run on
    # sandbox2 on 2026-11-25 and the state restored afterwards; the
    # bodies are in tests/fixtures/system_*.xml. A transport retry
    # happens only for a connection that failed before anything was
    # sent, which cannot apply a change twice; the PUT is never retried.

    def system_reset(self) -> SystemStatus:
        """Clear the registry's exception list and any involuntary read-only state.

        POSTs ``/system/reset`` (Handbook 6.3). Superparty-only. The
        Handbook advises doing it after the problem that raised the
        exceptions has been dealt with: the exceptions are evidence,
        and reset discards them, so read :meth:`system_status` first.

        Returns:
            The :class:`~eidr.client.SystemStatus` the registry answers
            with, after the reset.

        Raises:
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRRegistryError: The answer still shows read-only mode.
        """
        self._check_superparty_gate("system_reset")
        body = self._transport.post("/system/reset", "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_reset"))
        return confirm_system_state(status, operation="system_reset", read_only=False)

    def system_mirror(self, *, on: bool) -> SystemStatus:
        """Switch replication to the mirror registries on or off.

        POSTs ``/system/mirror/on`` or ``/system/mirror/off``
        (Handbook 6.4-6.6). Superparty-only. While mirroring is off the
        registry keeps working; the mirrors fall behind until it is
        switched back on.

        Args:
            on: ``True`` to switch mirroring on, ``False`` to switch it off.
                Keyword-only, so a call reads ``system_mirror(on=False)``.

        Returns:
            The registry's :class:`~eidr.client.SystemStatus` after the
            change; :attr:`~eidr.client.SystemStatus.is_mirroring`
            shows the result.

        Raises:
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRRegistryError: The answer does not show the requested state.
        """
        self._check_superparty_gate("system_mirror")
        body = self._transport.post(system_control_path("mirror", on), "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_mirror"))
        return confirm_system_state(status, operation="system_mirror", mirroring=bool(on))

    def system_readonly(self, *, on: bool) -> SystemStatus:
        """Switch the registry's read-only (maintenance) mode on or off.

        POSTs ``/system/readonly/on`` or ``/system/readonly/off``
        (Handbook 6.7-6.9). Superparty-only. While it is on, every
        write fails with request code 2, ``registry in read-only
        error`` (:class:`~eidr.errors.EIDRRegistryError`), for every
        caller; reads carry on. Verified on sandbox2, 2026-11-25.

        Args:
            on: ``True`` to refuse writes, ``False`` to accept them again.
                Keyword-only, so a call reads ``system_readonly(on=True)``.

        Returns:
            The registry's :class:`~eidr.client.SystemStatus` after the
            change; :attr:`~eidr.client.SystemStatus.is_read_only`
            shows the result.

        Raises:
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRRegistryError: The answer does not show the requested
                state. A registry that went read-only by itself after a
                problem may need :meth:`system_reset` instead.
        """
        self._check_superparty_gate("system_readonly")
        body = self._transport.post(system_control_path("readonly", on), "", immediate=True)
        status = SystemStatus.from_response(parse_response(body, operation="system_readonly"))
        return confirm_system_state(status, operation="system_readonly", read_only=bool(on))

    def force_token_status(
        self, token: str | Token, status: str = "rejected"
    ) -> PendingAcknowledgement:
        """Ask the registry to force a pending token to a terminal status.

        PUTs ``<Message><Token>…</Token><Status>rejected</Status></Message>``
        to ``/admin/pending`` (Handbook 7.12), as ``text/xml``. Sent
        once, never retried. Superparty-only. The documented use is
        rejecting a submission stuck in manual de-duplication review.

        .. warning::
            **The answer is an acknowledgement, not the outcome.** The
            registry answered ``success`` on sandbox2 for a token still
            queued for processing, and that token then completed as a
            successful registration anyway. Re-read the token afterwards
            (:meth:`Token.poll <eidr.client.Token.poll>`, or
            :meth:`system_sql` against the ``status`` table) to learn
            what happened. The effect on a token in manual review could
            not be checked: sandbox2 had none to try it on.

        Args:
            token: The token, as a string or a :class:`~eidr.client.Token`.
            status: The status to force. Only ``"rejected"`` is
                accepted, the one value the Handbook documents.

        Returns:
            A :class:`~eidr.client.PendingAcknowledgement`, whose
            acknowledgement is always ``"success"``.

        Raises:
            ValueError: The token is not digits, or the status is not
                ``"rejected"``. Nothing is sent.
            EIDRSDKPolicyError: The Superparty gate refused.
            EIDRRegistryError: The registry answered ``invalid``: it
                does not know the token, or the token has finished.
        """
        self._check_superparty_gate("force_token_status")
        value, wanted, xml = pending_request_xml(token, status)
        body = self._transport.put("/admin/pending", xml)
        return pending_acknowledgement_from(body, token=value, status=wanted)

    # ─── Virtual fields retrieval ───────────────────────────────────────

    def virtual_fields(self, asset_id: str) -> VirtualFields:
        """Retrieve a record's virtual fields.

        GETs ``/virtual/object/{asset_id}``. Returns the
        :class:`VirtualFields` value object with the record's
        rendered views (``full``, ``self_defined``, ``alias``) — any
        subset may be present depending on what the registry
        computed for the record.

        Args:
            asset_id: The EIDR asset ID (``10.5240/...``).

        Returns:
            A :class:`VirtualFields` instance.
        """
        asset_id = coerce_id_to_str(asset_id, param_name="asset_id")
        body = self._transport.get(
            f"/virtual/object/{asset_id}",
        )
        # Parse the response envelope, extract the VirtualFields element.
        from eidr.codecs import xml as xml_codec
        from eidr.models.virtual import VirtualFields

        parsed = parse_response(body, operation=f"virtual_fields {asset_id}")

        # Find the <VirtualFields> child of the response payload.
        # The response envelope places VirtualFields directly as a
        # child of <Response> alongside <Status>.
        if not parsed.raw_body:
            raise EIDRProtocolError(f"virtual_fields {asset_id}: response had no XML body")
        codec = xml_codec.to_codec_dict(parsed.raw_body.encode("utf-8"))
        # Walk into Response → VirtualFields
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

    def _submit_admin(
        self,
        *,
        resource_path: str,
        body_xml: str,
        wait_timeout: float | None,
        operation_desc: str,
        record_kind: str,
    ) -> ServiceRecord | PartyRecord | Token | None:
        """Submit a Party/Service admin write and parse the response.

        Companion to :meth:`_submit_write` (which handles Content
        writes and their ``<Operations>`` envelope). This helper
        posts the body directly, parses the response, and dispatches
        on whether a record body, token, or bare ack came back.

        ``record_kind`` is ``"party"`` or ``"service"`` and selects
        which model class to instantiate when an inline record body
        is returned.
        """
        body = self._transport.post(
            resource_path,
            body_xml,
            immediate=True,
        )
        parsed = parse_response(body, operation=operation_desc)

        # Look for an inline record body in either response shape:
        # bare record root, or envelope-wrapped record. The registry
        # may return either depending on operation and load.
        expected_root = "Service" if record_kind == "service" else "Party"
        record_xml = extract_inline_record_xml(parsed, expected_root)
        if record_xml is not None:
            if record_kind == "service":
                from eidr.models.service import ServiceRecord

                return ServiceRecord.from_codec_dict(xml_to_record_codec_dict(record_xml))
            from eidr.models.party import PartyRecord

            return PartyRecord.from_codec_dict(xml_to_record_codec_dict(record_xml))

        # No inline record — check for the registry's ID-in-Details
        # success shape. Verified against the live sandbox during the
        # M9 live-test pass: a successful create_service returns::
        #
        #   <Response><Status>
        #     <Code>0</Code><Type>success</Type>
        #     <Details>10.5239/52C0-0B32</Details>
        #   </Status></Response>
        #
        # The new record's ID is in <Details>. We resolve that ID
        # and return the full record. Resolving avoids returning
        # a partial stub that would surprise callers with empty
        # fields like ServiceName.
        new_id = extract_status_details(parsed)
        if new_id is not None and new_id.startswith("10."):
            from eidr.models.party import PartyRecord
            from eidr.models.service import ServiceRecord

            resolved = self.resolve(new_id)
            if record_kind == "service" and isinstance(resolved, ServiceRecord):
                return resolved
            if record_kind == "party" and isinstance(resolved, PartyRecord):
                return resolved
            # Resolve returned an unexpected type (could be a
            # ContentRecord if the ID prefix lands wrong) — fall
            # through to a stub. The registry already confirmed
            # the operation succeeded, so the caller deserves a
            # usable return value, even if minimal.
            if record_kind == "service":
                return ServiceRecord.from_codec_dict({"Service": {"ID": new_id}})
            return PartyRecord.from_codec_dict({"Party": {"ID": new_id}})

        # No inline record, no <Details> ID — look for a Token
        # (deferred async path).
        token_value = extract_token(parsed)
        if token_value is None:
            return None

        tok = Token(value=token_value, _client=self)
        tok.last_response = parsed

        if wait_timeout is None:
            return tok

        # Caller asked us to poll. Reuse the same logic as
        # _submit_write — we don't have a typed read for
        # party/service tokens, so we just wait for terminal status
        # and return the token.
        tok.wait(timeout=wait_timeout)
        return tok

    # ─── internal: submit, optionally poll ──────────────────────────────

    def _submit_write(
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
    ) -> Token | ContentRecord | None:
        """Common write-submit path shared by register/modify/delete/etc.

        Builds the request envelope, POSTs it, parses the response,
        and (for async operations with a ``wait_timeout``) polls the
        returned token up to the given timeout.

        Return values are operation-dependent; callers pattern-match
        what they got:

        * :class:`ContentRecord`: The registry returned a record body
          inline (typical for ``immediate=True`` register/modify where
          the registered/modified record is echoed back).
        * :class:`Token`: The registry returned a token the caller
          should poll. Returned for ``immediate=False`` registrations
          (unless ``wait_timeout`` polling resolved to SUCCESS with an
          ID and ``record_on_success`` asked for the record) and after
          a ``wait_timeout`` window; that token may be terminal.

        ``record_on_success`` is set by the record-returning writes
        (register and modify): a SUCCESS inside the window then
        resolves the operation's ``<ID>`` and returns the record. The
        other writes keep the token, because their status ID is not a
        record they promise to return.
        * ``None``: The registry returned a success envelope without
          a token or inline record. Typical for
          ``immediate=True`` ``delete``/``promote``/``alias``/
          relationship operations, where the write has no natural
          body to echo.

        On transport failure, any of the usual :class:`EIDRError`
        subclasses may raise.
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
        body = self._transport.post(
            resource_path,
            envelope,
            immediate=immediate,
        )
        parsed = parse_response(body, operation=operation_desc)

        # Immediate success with an inline record result?
        if parsed.kind == "record":
            return record_from_parsed(parsed)  # type: ignore[return-value]

        # Operation-level error check. The registry can return
        # ``Code 0 success`` at the request level while reporting an
        # operation-level failure (e.g. ``Code 4 validation error:
        # Registrant must match the Party ID`` from match against a
        # record whose <Administrators> point to a different party).
        # Without this check, we'd fall through the inline-record /
        # token / details paths and surface a generic
        # EIDRProtocolError, hiding the actionable diagnostic.
        raise_for_operation_status(parsed, operation=operation_desc)

        # Match-result fast path: when the registry's match operation
        # finds a duplicate above the high-threshold, the response
        # carries the matched record's ID inline in
        # <OperationStatus>/<Duplicate>/<ID> *and* a request-level
        # token at <RequestStatus>/<Token>. The token would let the
        # caller poll status_lookup for a deferred result, but the
        # answer is already in the body — resolving the ID directly
        # is much friendlier than returning a Token the caller has
        # to poll. Verified against the live sandbox2 registry (M9
        # round 5): a match against The Great Train Robbery
        # returned::
        #
        #   <OperationStatus>
        #     <Token>...</Token>
        #     <Status><Code>0</Code><Type>success</Type></Status>
        #     <Duplicate score="95" lowThreshold="60"
        #                highThreshold="90">
        #       <ID>10.5240/...</ID>
        #     </Duplicate>
        #   </OperationStatus>
        #
        # Score interpretation: > highThreshold means "definite
        # match"; < lowThreshold means "no match"; in between is the
        # ambiguous range. We surface the ID regardless of score —
        # callers who need the score can inspect parsed.raw_body
        # via the Token.last_response field if they want.
        duplicate_id = extract_duplicate_id(parsed)
        if duplicate_id is not None and duplicate_id.startswith("10."):
            from eidr.models.content import ContentRecord

            resolved = self.resolve(duplicate_id)
            if isinstance(resolved, ContentRecord):
                return resolved
            # Fall through if resolve didn't return a ContentRecord
            # (e.g. the ID was for a Service or Party — shouldn't
            # happen for a Content match but we guard anyway).

        # Envelope response — look for a Token (async path).
        token_value = extract_token(parsed)
        if token_value is not None:
            tok = Token(value=token_value, _client=self)
            tok.last_response = parsed

            if wait_timeout is None:
                return tok

            # Caller wants us to poll. Wait up to wait_timeout; if it
            # resolves to SUCCESS with a record body, surface the
            # record; otherwise return the Token (either resolved to a
            # non-record outcome, or still pending).
            try:
                status = tok.wait(timeout=wait_timeout)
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
                    resolved = self.resolve(new_id)
                    if isinstance(resolved, ContentRecord):
                        return resolved
            return tok

        # No token — check for the registry's ID-in-Details success
        # shape. Verified against the live sandbox (M9 live-test
        # pass): a successful write returns::
        #
        #   <Response><Status>
        #     <Code>0</Code><Type>success</Type>
        #     <Details>10.5240/...</Details>
        #   </Status></Response>
        #
        # The affected record's ID is in <Details>. For Content
        # writes (register/modify/match), we resolve that ID and
        # return the full record. Avoids returning None from match()
        # against a record the registry already has, which used to
        # raise EIDRProtocolError.
        new_id = extract_status_details(parsed)
        if new_id is not None and new_id.startswith("10."):
            from eidr.models.content import ContentRecord

            resolved = self.resolve(new_id)
            if isinstance(resolved, ContentRecord):
                return resolved
            # Resolve returned something unexpected (Token, None) —
            # fall through to the bare-ack handling below.

        # No token, no inline record, no <Details> ID. Bare success
        # acknowledgement — common for delete/promote/alias and
        # relationship operations where the write has no body to
        # echo back.
        return None
