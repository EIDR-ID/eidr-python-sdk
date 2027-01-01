"""Official Python SDK for the Entertainment Identifier Registry (EIDR).

A stable, typed Python interface to EIDR's Content, Party, and Video
Service registries over the native XML REST API. The public API
contract is governed by ``STABILITY.md`` and has been in effect since
``1.0.0``.

Implemented surface
-------------------

* :class:`~eidr.models.ids.EIDRID`, :class:`~eidr.models.ids.IDCategory`
  — the value type for EIDR identifiers, with ISO 7064 Mod 37,36
  check-character validation and lossless form conversions.
* :class:`~eidr.credentials.Credentials` — unified credential loader
  over four sources (environment variables, EIDR XML config, JSON, AWS
  Secrets Manager) with hard ambiguity detection, plus direct
  construction.
* :func:`~eidr.auth.make_auth_header` — REST ``Authorization`` header
  construction (``Eidr <user>:<party>:Base64(SHA-256(password))``).
* :mod:`eidr.registries` — named registry endpoints (Production,
  Sandbox 1, Sandbox 2, Sandbox 2 Mirror, Resolve) with writable flags.
* :mod:`eidr.errors` — exception hierarchy rooted at
  :class:`~eidr.errors.EIDRError`. Registry-side exceptions carry
  structured ``code`` / ``type`` / ``details`` / ``response`` fields.
* :mod:`eidr.codecs` — XML ↔ intermediate dict ↔ JSON conversion, an
  infoset-faithful round trip after the MovieLabs MDDF JSON conventions
  (not guaranteed to conform to the MDDF JSON Best Practice). Two output
  paths:
  infoset-level round trip (for normal use) and canonical output
  (RFC 8785 JCS for JSON, W3C Canonical XML 2.0 for XML — for
  signing workflows).
* :mod:`eidr.models` — typed wrappers over the codec dict:
  :class:`~eidr.models.content.ContentRecord` (uniformly handles
  ``FullMetadata``, ``SelfDefinedMetadata``, ``ProvenanceMetadata``,
  ``InheritedMetadata``, and ``SimpleMetadata`` shapes),
  :class:`~eidr.models.party.PartyRecord`, and
  :class:`~eidr.models.service.ServiceRecord`. Pre-submission
  validation per the EIDR submission profile.
  :func:`eidr.parse` is a root-element-driven dispatcher that returns
  the appropriate record type when the caller doesn't know in advance.
* :class:`~eidr.client.Client` — sync HTTP client. Requires the
  ``[client]`` install extra (lazily imported — base-SDK users
  who don't need HTTP won't pull in ``httpx``). Operations:

  * **Reads:** ``resolve``, ``query``, ``graph_traversal``,
    ``party_query``, ``service_query``, ``status_lookup``.
  * **Writes:** ``register``, ``match``, ``modify``, ``delete``,
    ``promote``, ``alias``, ``add_relationship``,
    ``remove_relationship``, ``replace_relationship``. Each supports
    ``immediate=`` (sync), Token-based async, and optional
    ``wait_timeout=`` polling.

* :class:`~eidr.client.AsyncClient` — async counterpart to
  :class:`Client` with identical method signatures (all ``async
  def``). Built on :class:`httpx.AsyncClient`; use with
  ``async with``. Reads and writes both supported; the
  sync-under-load fallback case (REST API §2.1.1 — an
  ``immediate=True`` Create/Modify deflected to async by the
  registry) is handled transparently.

* :class:`~eidr.client.Token` and
  :class:`~eidr.client.AsyncToken` — handles for in-flight async
  writes, differing only in whether poll/wait are coroutines.
  :meth:`Token.to_async` bridges a sync-under-load-fallback Token
  into an async workflow without re-issuing the write; the reverse
  conversion is deliberately not offered.
* :class:`~eidr.client.OperationResult` — uniform structured view
  of a completed (or partially-completed) async write. Returned by
  :meth:`Token.operation_result` and :meth:`AsyncToken.operation_result`
  so caller code that consumes the result doesn't need to distinguish
  sync from async.
* :class:`~eidr.client.QueryResults` — paginated query result
  container with ``records`` / ``ids`` / ``total_matches`` /
  ``page_number`` / ``page_size`` / ``has_more_pages``.
* :mod:`eidr.mirror` — integrated pull-mirror services (read-only):
  transaction-feed parsing (``parse_txns``, ``MirrorTransaction``),
  registry-dump reading (``iter_dump_records``, ``DumpRecord``), and
  feed clients (``MirrorClient`` / ``AsyncMirrorClient``, requiring
  the ``[client]`` extra). Both sources surface records through the
  same XML / JSON / typed-object access modes as the rest of the SDK.
* **Tracing facility** — :class:`~eidr.client.TraceSink` protocol
  with built-in :class:`~eidr.client.LoggerSink`,
  :class:`~eidr.client.FileSink`, and :class:`~eidr.client.ListSink`.
  Sensitive headers redacted at capture time. Body-size limits and
  body-redaction modes via :class:`~eidr.TransportConfig`.

Implementation status
---------------------

The SDK provides **functional and ergonomic parity with the Java SDK
on the core public registry-operation surface**, plus read-only
pull-mirror integration (:mod:`eidr.mirror`) with no Java equivalent,
and batch writes. UserOverride/impersonation is listed under "Out of
scope" below.
The public API contract is documented in ``STABILITY.md``.

High-level surfaces:

* **Read paths:** :meth:`Client.resolve`,
  :meth:`Client.resolve_party`, :meth:`Client.resolve_service`,
  :meth:`Client.query` (page-by-page),
  :meth:`Client.iter_query`, :meth:`Client.iter_query_ids`
  (auto-paging),
  :meth:`Client.find_parties_by_name`,
  :meth:`Client.find_parties_from_catalog`,
  :meth:`Client.find_services_by_name`,
  :meth:`Client.find_services_from_catalog`,
  :meth:`Client.find_parties`, :meth:`Client.find_services`,
  :meth:`Client.party_query` and :meth:`Client.service_query`
  (escape hatch), :meth:`Client.graph_traversal`,
  :meth:`Client.service_parent`,
  :meth:`Client.service_children`,
  :meth:`Client.modification_base`,
  :meth:`Client.modification_base_auto`,
  :meth:`Client.iter_status_by_user`,
  :meth:`Client.iter_status_by_registrant`,
  :meth:`Client.iter_status_superparty`,
  :meth:`Client.iter_status_by_token`,
  :meth:`Client.virtual_fields`.
* **Write paths:** :meth:`Client.register`,
  :meth:`Client.modify`, :meth:`Client.delete`,
  :meth:`Client.alias`, :meth:`Client.promote`,
  :meth:`Client.add_relationship`,
  :meth:`Client.replace_relationship`,
  :meth:`Client.remove_relationship`,
  :meth:`Client.create_party`, :meth:`Client.modify_party`,
  :meth:`Client.change_party_password`,
  :meth:`Client.create_service`, :meth:`Client.modify_service`,
  :meth:`Client.delete_service`, :meth:`Client.cancel_tokens`.
* **Administration** (Superparty-gated, as the Party writes are):
  :meth:`Client.resolve_user`, :meth:`Client.list_users`,
  :meth:`Client.create_user`, :meth:`Client.modify_user`,
  :meth:`Client.reparent_user`, :meth:`Client.activate_user`,
  :meth:`Client.deactivate_user`,
  :meth:`Client.change_user_password`,
  :meth:`Client.validate_credentials`; :meth:`Client.acl_read`,
  :meth:`Client.acl_add`, :meth:`Client.acl_remove`,
  :meth:`Client.acl_clear`; :meth:`Client.set_party_roles`;
  :meth:`Client.system_status`, :meth:`Client.system_sql`; and, since
  1.4.0, the registry-wide controls
  :meth:`Client.system_readonly`, :meth:`Client.system_mirror`,
  :meth:`Client.system_reset`, and :meth:`Client.force_token_status`.
* **Batch writes:** :meth:`Client.register_batch`,
  :meth:`Client.modify_batch`, :meth:`Client.delete_batch`,
  :meth:`Client.promote_batch`, :meth:`Client.alias_batch`,
  :meth:`Client.add_relationship_batch`,
  :meth:`Client.remove_relationship_batch`,
  :meth:`Client.replace_relationship_batch`, and
  :meth:`Client.submit_batch`, returning :class:`BatchToken`.
* **Async:** every method has an exact mirror on
  :class:`AsyncClient`. Auto-paging iterators return
  :class:`AsyncIterator` for use with ``async for``.
* **Pull mirror (read-only):** :func:`eidr.mirror.parse_txns` and
  :func:`eidr.mirror.iter_dump_records` for the transaction feed and
  registry-dump inputs; :class:`eidr.mirror.MirrorClient` /
  :class:`eidr.mirror.AsyncMirrorClient` for feed polling. Records
  from either source surface through the same XML / JSON / typed
  access modes as the rest of the SDK.
* **Schemas:** :mod:`eidr.schemas` reads the bundled XSDs through
  :class:`~eidr.schemas.SchemaSource` and
  :class:`~eidr.schemas.BundledSchemaSource`.

Out of scope
------------

* **Impersonation / UserOverride** — Superparty-only feature,
  deferred pending a clean public surface design. Targeted
  post-1.0.

Roadmap
-------

* **Schema validation expansion** — ``SchemaSource`` to a full
  lxml URI resolver.

Example:
-------
File-based codec workflows::

    >>> from eidr.models import ContentRecord
    >>> rec = ContentRecord.from_xml(  # doctest: +SKIP
    ...     open("record.xml", "rb").read()
    ... )
    >>> rec.resource_name  # doctest: +SKIP
    'The Great Train Robbery'

Network workflows (requires the ``[client]`` install extra)::

    >>> from eidr import Client, registries, Credentials
    >>> with Client(registries.SANDBOX2, Credentials.load()) as client:  # doctest: +SKIP
    ...     rec = client.resolve("10.5240/7791-8534-2C23-9030-8610-5")
    ...     created = client.register(new_record, immediate=True)
    ...     for r in client.query("/FullMetadata/...").records:
    ...         print(r.id)
"""

from __future__ import annotations

import importlib.util
from typing import TYPE_CHECKING

from eidr import errors, registries  # re-exported as sub-modules
from eidr.auth import make_auth_header
from eidr.credentials import Credentials
from eidr.errors import (
    EIDRAnonymousWarning,
    EIDRAuthenticationError,
    EIDRAuthorizationError,
    EIDRClientError,
    EIDRCodecError,
    EIDRCredentialAmbiguityError,
    EIDRCredentialsNotFoundError,
    EIDRDuplicateError,
    EIDRError,
    EIDRHTTPStatusError,
    EIDRIDFormatError,
    EIDRNotFoundError,
    EIDRProtocolError,
    EIDRRateLimitError,
    EIDRReadOnlyRegistryError,
    EIDRRegistryError,
    EIDRSDKPolicyError,
    EIDRTimeoutError,
    EIDRTransportError,
    EIDRUncertainWriteError,
    EIDRUnknownRegistryError,
    EIDRValidationError,
)
from eidr.models import (
    AlternateIDList,
    ContentRecord,
    KernelMetadata,
    LinkedAlternateIDList,
    PartyRecord,
    ServiceRecord,
    UserRecord,
    parse,
)
from eidr.models.ids import EIDRID, IDCategory

__version__ = "1.5.0"

if TYPE_CHECKING:
    # The static view of the lazy names below (FCR CM-01). Without it a
    # type checker sees only ``__getattr__ -> object``, so ``from eidr
    # import Client`` typed as ``object`` for every consumer running mypy.
    # Never executed, so ``import eidr`` still does not pull httpx.
    # tests/test_package_exports.py keeps this list equal to
    # _LAZY_CLIENT_NAMES.
    from eidr.client import (
        AclType,
        AsyncBatchToken,
        AsyncClient,
        AsyncToken,
        BatchPoll,
        BatchStatus,
        BatchToken,
        CancellationResult,
        Client,
        CredentialValidation,
        DedupeMode,
        DuplicateCandidate,
        FileSink,
        GraphResults,
        GraphRow,
        GraphTraversalType,
        ListSink,
        LoggerSink,
        OperationResult,
        OperationStatusEntry,
        PartyQueryResults,
        PendingAcknowledgement,
        QueryResults,
        RelationshipType,
        RequestEcho,
        ResolutionType,
        SeriesAncestry,
        ServiceChildrenResults,
        ServiceQueryResults,
        StatusPage,
        SystemStatus,
        Token,
        TokenStatus,
        TraceRecord,
        TraceSink,
        TransportConfig,
    )


# Lazy-import the HTTP client so callers who only need file-based
# codec workflows don't pull httpx. PEP 562 __getattr__ fires only
# on access to names not already set in the module namespace, so
# the normal imports above are unaffected.
_LAZY_CLIENT_NAMES = frozenset(
    {
        # Sync
        "Client",
        "Token",
        "TokenStatus",
        # Async (requires [client] extra and an asyncio runtime)
        "AsyncClient",
        "AsyncToken",
        "AsyncBatchToken",
        # Batch
        "BatchToken",
        "BatchPoll",
        "BatchStatus",
        "CancellationResult",
        "CredentialValidation",
        "DuplicateCandidate",
        "PendingAcknowledgement",
        "SystemStatus",
        # Value types / enums
        "AclType",
        "DedupeMode",
        "GraphTraversalType",
        "RelationshipType",
        "ResolutionType",
        # Result types
        "OperationResult",
        "GraphResults",
        "GraphRow",
        "OperationStatusEntry",
        "PartyQueryResults",
        "QueryResults",
        "RequestEcho",
        "SeriesAncestry",
        "StatusPage",
        "ServiceChildrenResults",
        "ServiceQueryResults",
        # Tracing
        "TraceRecord",
        "TraceSink",
        "LoggerSink",
        "FileSink",
        "ListSink",
        # Transport configuration
        "TransportConfig",
    }
)


def __getattr__(name: str) -> object:
    if name in _LAZY_CLIENT_NAMES:
        from eidr import client as _client_mod  # local import, not eager

        obj = getattr(_client_mod, name)
        # Cache on the module so future accesses skip __getattr__.
        globals()[name] = obj
        return obj
    raise AttributeError(f"module 'eidr' has no attribute {name!r}")


__all__ = [  # noqa: RUF022 — grouped by theme for readability
    # Version
    "__version__",
    # Public types — IDs
    "EIDRID",
    "IDCategory",
    # Public types — records
    "ContentRecord",
    "PartyRecord",
    "ServiceRecord",
    "UserRecord",
    # Public types — the identifier views, which are not records
    "AlternateIDList",
    "KernelMetadata",
    "LinkedAlternateIDList",
    # Top-level dispatcher
    "parse",
    # HTTP clients — sync (lazy; requires [client] extra)
    "Client",
    "Token",
    "TokenStatus",
    # HTTP clients — async (lazy; requires [client] extra)
    "AsyncClient",
    "AsyncToken",
    # Batch writes (lazy)
    "AsyncBatchToken",
    "BatchToken",
    "BatchPoll",
    "BatchStatus",
    "CancellationResult",
    "CredentialValidation",
    "DuplicateCandidate",
    "PendingAcknowledgement",
    "SystemStatus",
    # Client value types / enums (lazy)
    "AclType",
    "DedupeMode",
    "GraphTraversalType",
    "RelationshipType",
    "ResolutionType",
    # Client result types (lazy)
    "OperationResult",
    "GraphResults",
    "GraphRow",
    "OperationStatusEntry",
    "PartyQueryResults",
    "QueryResults",
    "RequestEcho",
    "SeriesAncestry",
    "StatusPage",
    "ServiceChildrenResults",
    "ServiceQueryResults",
    # Tracing (lazy)
    "TraceRecord",
    "TraceSink",
    "LoggerSink",
    "FileSink",
    "ListSink",
    # Transport configuration (lazy)
    "TransportConfig",
    # Credentials & auth
    "Credentials",
    "make_auth_header",
    # Sub-packages re-exported
    "errors",
    "registries",
    # Exceptions (re-exported for convenience; also available via eidr.errors)
    "EIDRError",
    "EIDRAnonymousWarning",
    "EIDRAuthenticationError",
    "EIDRAuthorizationError",
    "EIDRClientError",
    "EIDRCodecError",
    "EIDRCredentialAmbiguityError",
    "EIDRCredentialsNotFoundError",
    "EIDRDuplicateError",
    "EIDRHTTPStatusError",
    "EIDRIDFormatError",
    "EIDRNotFoundError",
    "EIDRProtocolError",
    "EIDRReadOnlyRegistryError",
    "EIDRRateLimitError",
    "EIDRRegistryError",
    "EIDRSDKPolicyError",
    "EIDRTimeoutError",
    "EIDRTransportError",
    "EIDRUncertainWriteError",
    "EIDRUnknownRegistryError",
    "EIDRValidationError",
]

# ``from eidr import *`` resolves every __all__ entry through __getattr__,
# and on a base install (no [client] extra) the lazy client names raise
# ModuleNotFoundError there, so the star import failed outright (FCR
# CR-26). The literal list above stays complete so static tooling and
# help() still see every name; it is narrowed only at runtime, and only
# when httpx is missing.
if importlib.util.find_spec("httpx") is None:  # pragma: no cover - base install only
    __all__ = [name for name in __all__ if name not in _LAZY_CLIENT_NAMES]
