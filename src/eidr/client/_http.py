"""HTTP transport layer for the EIDR client.

Thin wrapper around :class:`httpx.Client` with EIDR-specific behaviors:

* **Multipart body framing.** EIDR POSTs use ``multipart/form-data`` with
  a fixed boundary (``314159``) and a single form field whose name varies
  by resource. Matches Java SDK's ``Post.preparePayload`` exactly.
* **EIDR sync/async flag.** The ``Immediate-Response`` HTTP header
  controls registry-side synchronous vs. async processing (not to be
  confused with Python's ``async/await``, which is a programming model
  distinction at the call site; the EIDR flag is an HTTP-level request
  parameter).
* **Retry semantics.** Automatic retry with exponential backoff for
  idempotent reads (GET). Writes (POST) are retried only for connection
  failures BEFORE the body is transmitted (httpx's ``ConnectError``,
  ``ConnectTimeout``, and ``PoolTimeout``); once bytes may have gone to
  the wire (``ReadTimeout``, ``WriteTimeout``, any other transport
  error) we raise :class:`EIDRUncertainWriteError` and let the caller
  decide what to do, because the registry may or may not have processed
  the request.
* **HTTP 200 always.** The registry returns 200 for virtually all
  application-level responses — success, failure, validation errors,
  auth errors, everything. The real status is inside the XML body.
  This layer returns the raw response text and the caller-supplied
  parser (see :mod:`eidr.client._response`) extracts the outcome.
* **Non-200 still means transport failure.** Gateway errors, timeouts,
  protocol-level malformations, etc. are mapped to the appropriate
  :class:`EIDRError` subclass.
"""

from __future__ import annotations

import logging
import os
import ssl
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, NoReturn
from urllib.parse import urlencode

import httpx

from eidr import __version__ as _sdk_version
from eidr.auth import make_auth_header
from eidr.client._tracing import TraceSink, make_trace_record
from eidr.errors import (
    EIDRAuthenticationError,
    EIDRHTTPStatusError,
    EIDRRateLimitError,
    EIDRReadOnlyRegistryError,
    EIDRTimeoutError,
    EIDRTransportError,
    EIDRUncertainWriteError,
)

if TYPE_CHECKING:
    from eidr.credentials import Credentials
    from eidr.registries import Registry


_logger = logging.getLogger("eidr.client")

#: httpx failures that happen before any request byte is sent, so a POST
#: that hit one is safe to retry. ``ConnectTimeout`` and ``PoolTimeout``
#: are listed explicitly because httpx derives them from
#: ``TimeoutException``, not ``ConnectError``: without them a connect
#: that timed out was reported as an uncertain write (FCR AR-01).
_PRE_SEND_ERRORS: tuple[type[httpx.TransportError], ...] = (
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)

#: EIDR's fixed multipart boundary. Yes, really fixed — both the Java
#: SDK and the registry itself are hard-coded to this value.
_MULTIPART_BOUNDARY = "314159"

#: The EIDR API version this client self-identifies as. Sent as the
#: ``EIDR-Version`` header on every request. Matches what the Java
#: SDK declares.
_EIDR_API_VERSION = "2.7.1"

#: Sent as ``User-Agent`` on every request. It names the SDK release so
#: registry-side logs can tell SDK versions apart; until FCR AA-04 it
#: carried only the API version, identical for every release. The
#: version comes from ``eidr.__version__`` rather than
#: ``importlib.metadata``, which can report a stale installed
#: distribution instead of the code actually running.
_USER_AGENT = f"eidr-python-sdk/{_sdk_version} (EIDR-API {_EIDR_API_VERSION})"

#: Multipart form-field name per resource URL-path. Mirrors the Java
#: SDK's ``Literals.getFileHeader(resource)`` map. Most resources use
#: ``"batch"``; a handful have specialized names.
_FORM_FIELD_NAME: dict[str, str] = {
    # Mirror of Java SDK's ``conf/Literals.java::lithash``. Only the
    # endpoints Java explicitly registers appear here; everything
    # else falls through to the ``"batch"`` default. We've
    # deliberately resisted adding inferred entries (e.g., a
    # ``"serviceCreate"`` for ``/service/create/``) — until verified
    # against a live registry, parity with Java is the safest
    # default. See the M9 reviewer feedback that flagged the
    # earlier inference as a parity-bug candidate.
    "/register/": "batch",
    "/match/": "batch",
    "/query/": "query",
    "/object/graph/": "graphrequest",
    "/status/": "statusrequest",
    "/party/query/": "partyQuery",
    "/party/create/": "party",
    "/party/modify/": "party",
    "/service/query/": "serviceQuery",
    # Administrative API Reference v2.1 (§CreateService/§ModifyService):
    # the POST parameter is named ``service`` for both. Java's lithash
    # said ``serviceModify`` and had no create entry, but Java never
    # implemented service admin — its entries were dead code. The
    # spec is authoritative here. DeleteService is URL-only (empty
    # body), so it needs no field name.
    "/service/create/": "service",
    "/service/modify/": "service",
    "/user/create/": "user",
    # Verified on sandbox2 2026-09-07: /user/modify/ accepts the same
    # field name as /user/create/ (the probe used the "batch" default
    # and the registry took it, so "user" is the safe, consistent choice).
    "/user/modify/": "user",
}


def _form_field_name(resource_path: str) -> str:
    """Return the multipart form-field name for a resource path.

    Falls back to ``"batch"`` for unknown resources (matches the Java
    SDK's default).
    """
    # Strip trailing ID (for resources like "/object/{id}") and query
    # string before lookup.
    base = resource_path.split("?", 1)[0]
    if base in _FORM_FIELD_NAME:
        return _FORM_FIELD_NAME[base]
    # Try progressively shorter prefixes — ``/register/{id}`` → ``/register/``
    parts = base.rstrip("/").split("/")
    while parts:
        candidate = "/".join(parts) + "/"
        if candidate in _FORM_FIELD_NAME:
            return _FORM_FIELD_NAME[candidate]
        parts.pop()
    return "batch"


@dataclass(frozen=True, slots=True)
class TransportConfig:
    """Tunables for :class:`_Transport`.

    Defaults are conservative: 2 retries (3 total attempts) for reads
    with 1s/2s/4s backoff; 30-second read timeout; no proxy. Tracing
    knobs default to capturing full bodies up to a generous limit —
    see ``trace_max_body_chars`` and ``trace_redact_bodies`` if
    producing traces for external distribution.
    """

    connect_timeout: float = 10.0
    read_timeout: float = 30.0
    max_retries: int = 2  # Total attempts = max_retries + 1
    retry_backoff_base: float = 1.0  # First retry waits base; each subsequent doubles
    retry_backoff_max: float = 16.0
    verify_tls: bool = True
    """Verify the server's TLS certificate. Turning this off disables
    certificate checking entirely and is never the right fix for a
    certificate error against eidr.org — see :attr:`trust`."""

    trust: Literal["auto", "certifi", "system"] = "auto"
    """Which trust store verifies the server certificate.

    ``"auto"`` (the default) uses system trust when the ``truststore``
    package is installed, which the ``trust`` extra does
    (``pip install 'eidr[trust]'``), and certifi otherwise. A program
    that installs the extra gets system trust without configuring
    anything; one that does not behaves exactly as before.

    ``"certifi"`` always uses the CA bundle httpx ships, which is what
    every HTTP library in Python does by default. Pass it to opt out of
    system trust when truststore is installed.

    ``"system"`` always uses the operating system's trust store.
    **This is what you want behind TLS inspection** — antivirus HTTPS
    scanning or a corporate proxy that re-signs each connection with a
    root installed in the OS store. certifi cannot contain that root,
    so a certifi client fails with ``CERTIFICATE_VERIFY_FAILED: unable
    to get local issuer certificate`` against every host, EIDR's
    included. The registry itself serves a complete public chain that
    certifi verifies (measured 2026-09-20 from an uninspected path).
    With truststore installed this delegates to the platform's own
    verifier (schannel on Windows, Security framework on macOS), what a
    browser on the same machine does. Without it, the setting falls
    back to :func:`ssl.create_default_context`, loaded from the OS root
    store, and logs that once.

    For other HTTPS in the same program, use :mod:`eidr.trust`
    (``ssl_context()`` or ``inject()``), the portfolio's single
    injection point, rather than calling truststore directly.
    """

    ca_bundle: str | os.PathLike[str] | None = None
    """Path to a PEM CA bundle file, or a directory of them, to verify
    against instead of certifi or the system store.

    For a private registry behind a corporate CA. Mutually exclusive
    with ``trust="system"``. The path is checked when the config is
    constructed, so a typo fails immediately rather than at the first
    request; a directory is read as OpenSSL's hashed-directory form
    and a file as a PEM bundle."""

    httpx_transport: httpx.BaseTransport | None = None
    """Test hook: inject a custom **sync** httpx transport.

    Used by :class:`~eidr.client._http._Transport` (the sync
    transport powering :class:`~eidr.client.Client`). Must implement
    the sync :class:`httpx.BaseTransport` protocol. When ``None``
    (default), the sync client uses its normal network transport.

    For :class:`~eidr.client.AsyncClient`, set
    :attr:`async_httpx_transport` instead. A single
    :class:`httpx.MockTransport` instance can be assigned to both
    fields when sharing a mock between sync and async tests, since
    ``MockTransport`` inherits from both protocols."""

    async_httpx_transport: httpx.AsyncBaseTransport | None = None
    """Test hook: inject a custom **async** httpx transport.

    Used by :class:`~eidr.client._async_http._AsyncTransport` (the
    async transport powering :class:`~eidr.client.AsyncClient`).
    Must implement the async :class:`httpx.AsyncBaseTransport`
    protocol. When ``None`` (default), the async client uses its
    normal network transport.

    Splitting sync and async transports into separate fields gives
    ``mypy --strict`` enough information to flag a misconfiguration
    at type-check time rather than at runtime: passing a sync-only
    transport to :class:`AsyncClient` (or vice versa) is a static
    type error now, not a runtime ``TypeError`` produced by the
    transport's validator."""

    trace_max_body_chars: int | None = 100_000
    """Truncate request/response bodies in trace records to this many
    characters. ``None`` disables truncation. Default 100,000 is large
    enough for any single EIDR record but bounds the worst case (e.g.,
    an unexpectedly large bulk response). Ignored when
    ``trace_redact_bodies`` is ``True``."""

    trace_redact_bodies: bool = False
    """When ``True``, replace request/response bodies in trace records
    with a ``[REDACTED N chars]`` marker. Headers and status are still
    captured normally. Intended for "safe support bundle" mode when
    sharing traces with parties who should not see unpublished record
    content."""

    def __post_init__(self) -> None:
        """Reject contradictory TLS settings at construction.

        Each of these combinations means the caller believes something
        about verification that is not true, and a TLS misconfiguration
        that fails quietly is the worst kind.
        """
        if self.trust not in ("auto", "certifi", "system"):
            raise ValueError(f"trust must be 'auto', 'certifi' or 'system', got {self.trust!r}")
        if self.ca_bundle is not None and self.trust == "system":
            raise ValueError(
                "ca_bundle and trust='system' are mutually exclusive: pass a bundle "
                "to verify against it, or trust='system' to use the OS store"
            )
        if not self.verify_tls and (self.ca_bundle is not None or self.trust == "system"):
            raise ValueError(
                "verify_tls=False disables certificate checking entirely, so ca_bundle "
                "and trust have no effect; set verify_tls=True or drop the other setting"
            )
        if self.ca_bundle is not None and not Path(self.ca_bundle).exists():
            raise ValueError(f"ca_bundle path does not exist: {self.ca_bundle}")


def resolve_verify(config: TransportConfig) -> ssl.SSLContext | str | bool:
    """Turn the config's TLS settings into an httpx ``verify=`` value.

    Shared by the sync and async transports so the two cannot drift.

    Returns ``False`` for no verification, ``True`` for certifi, and an
    :class:`ssl.SSLContext` for a CA bundle or system trust. ``"auto"``
    is system trust when truststore is installed and certifi otherwise;
    a ``ca_bundle`` takes precedence over it.
    ``ca_bundle`` becomes a context rather than the path string httpx
    also accepts, because httpx has deprecated the string form.
    """
    if not config.verify_tls:
        return False
    if config.ca_bundle is not None:
        return _bundle_context(config.ca_bundle)
    if config.trust == "system":
        return _system_trust_context()
    if config.trust == "auto":
        from eidr import trust

        if trust.is_available():
            return trust.ssl_context()
    return True


def _bundle_context(ca_bundle: str | os.PathLike[str]) -> ssl.SSLContext:
    """An SSL context verifying against one PEM file or hashed directory."""
    path = Path(ca_bundle)
    if path.is_dir():
        return ssl.create_default_context(capath=str(path))
    return ssl.create_default_context(cafile=str(path))


def _system_trust_context() -> ssl.SSLContext:
    """An SSL context backed by the operating system's trust store.

    Delegates to :func:`eidr.trust.ssl_context`, so the SDK's clients and
    a program's other HTTPS use the same system trust.
    """
    from eidr import trust

    return trust.ssl_context()


#: XML declaration prepended to payloads that lack one, matching
#: Java's ``PayloadTemplates.XML_FILE_HEADER`` (and the sample POST
#: in REST API Reference v2.3 §2.3.3). Java's ``preparePayload``
#: guards on the payload not already containing a declaration; we
#: mirror that guard.
_XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>'


def _build_multipart_body(form_field_name: str, xml_payload: str) -> bytes:
    """Construct the EIDR-shaped multipart/form-data body.

    Mirrors Java's ``PayloadTemplates.PAYLOAD_HEADER_FOOTER`` exactly:
    two boundary lines sandwiching one form part whose name matches
    the resource URL and whose content is the XML payload. Like
    Java's ``preparePayload``, the XML declaration is prepended when
    the payload doesn't already carry one.
    """
    if not xml_payload.lstrip().startswith("<?xml"):
        xml_payload = _XML_DECLARATION + "\r\n" + xml_payload
    lines = [
        f"--{_MULTIPART_BOUNDARY}",
        f"Content-Disposition: form-data; name={form_field_name}",
        "Content-Transfer-Encoding: binary",
        "",
        xml_payload,
        f"--{_MULTIPART_BOUNDARY}",
    ]
    return "\r\n".join(lines).encode("utf-8")


# ─── helpers shared by the sync and async transports ────────────────────────
#
# None of these touches the httpx client or awaits anything, so
# _async_http imports them rather than keeping its own copies, which had
# already started to drift in their comments (FCR AA-03).


def _build_base_headers(credentials: Credentials | None) -> dict[str, str]:
    """Headers common to all requests: auth and SDK identification."""
    headers = {
        "EIDR-Version": _EIDR_API_VERSION,
        "User-Agent": _USER_AGENT,
    }
    if credentials is not None:
        headers["Authorization"] = make_auth_header(
            user_id=credentials.user_id,
            party_id=credentials.party_id,
            password=credentials.password,
        )
    return headers


def _full_url(registry: Registry, resource_path: str) -> str:
    """Combine the registry base URL with a resource path."""
    base = registry.url.rstrip("/")
    # Resource paths in the Java SDK start with ``/``; tolerate
    # either form on our side.
    path = resource_path if resource_path.startswith("/") else "/" + resource_path
    return base + path


def _raise_for_http_status(response: httpx.Response, *, method: str, url: str) -> NoReturn:
    """Map a non-200 response to the right :class:`EIDRError` subclass."""
    code = response.status_code
    body_snippet = (response.text or "")[:500]

    if code in (401, 403):
        raise EIDRAuthenticationError(
            f"{method} {url} returned HTTP {code}. "
            f"Check credentials and party role. Body: {body_snippet!r}"
        )
    if code == 429:
        # Parse Retry-After header per RFC 7231: a number (seconds)
        # or an HTTP-date. We only honor the seconds form here.
        retry_after_hdr = response.headers.get("Retry-After")
        retry_after: float | None = None
        if retry_after_hdr:
            try:
                retry_after = float(retry_after_hdr)
            except ValueError:
                retry_after = None
        raise EIDRRateLimitError(
            f"{method} {url} returned HTTP 429 (rate limited). Body: {body_snippet!r}",
            retry_after=retry_after,
        )
    raise EIDRHTTPStatusError(
        f"{method} {url} returned HTTP {code}. Body: {body_snippet!r}",
        status_code=code,
    )


def _trace_url(url: str, params: dict[str, str] | None) -> str:
    """The URL a trace record shows: the request URL with its query string.

    httpx adds ``params`` to the URL it sends, so a trace built from the
    bare ``url`` left them out. A GET's ``?aclType=`` then did not appear
    in the ``=== GET ... ===`` line although it was sent, and a reader of
    the trace went looking for an SDK defect that was not there.
    Sensitive values (``password``) are redacted later by the trace
    builder's :func:`~eidr.client._tracing.redact_url_query`.
    """
    if not params:
        return url
    return url + ("&" if "?" in url else "?") + urlencode(params)


def _emit_trace(
    sink: TraceSink | None,
    config: TransportConfig,
    *,
    method: str,
    url: str,
    request_headers: dict[str, str],
    request_body: str | bytes | None,
    response: httpx.Response | None,
    start_time: float,
    exception: BaseException | None,
    attempt: int,
) -> None:
    """Record one round trip to ``sink``, if there is one.

    Called by both transports from every request path, once per
    attempt. No-ops when ``sink`` is ``None``. Never raises: a broken
    sink must not impede the request it describes. A failure (in the
    caller's sink or in the SDK's own record builder) is logged at
    DEBUG on ``eidr.client`` with its traceback, so it can be
    diagnosed without making the request path noisy (FCR AM-07).
    Sink writes are synchronous in both transports; in-process sinks
    (logger, file, list) are the expected case.
    """
    if sink is None:
        return
    try:
        response_status = response.status_code if response is not None else None
        response_headers = dict(response.headers) if response is not None else None
        response_body = response.text if response is not None else None
        record = make_trace_record(
            method=method,
            url=url,
            request_headers=request_headers,
            request_body=request_body,
            response_status=response_status,
            response_headers=response_headers,
            response_body=response_body,
            start_time=start_time,
            exception=exception,
            attempt=attempt,
            max_body_chars=config.trace_max_body_chars,
            redact_bodies=config.trace_redact_bodies,
        )
        sink.write(record)
    except Exception:
        _logger.debug("trace sink %r raised; record dropped", sink, exc_info=True)


class _Transport:
    """Sync HTTP transport for the EIDR REST API.

    Wraps an :class:`httpx.Client`. One Transport per :class:`Client`
    instance; both share lifecycle (close on exit).

    When a :class:`TraceSink` is provided, every HTTP round-trip —
    including retries and failures — emits a :class:`TraceRecord` to
    the sink. This is the support-diagnostics path: without a complete
    trace of what went over the wire, many user-reported issues are
    effectively impossible to debug remotely.
    """

    def __init__(
        self,
        registry: Registry,
        credentials: Credentials | None,
        config: TransportConfig | None = None,
        *,
        trace_sink: TraceSink | None = None,
    ) -> None:
        self._registry = registry
        self._credentials = credentials
        self._config = config or TransportConfig()
        self._trace_sink = trace_sink
        # Built once: the Authorization value is a deterministic hash of
        # frozen credentials (eidr.auth says it is safe to cache for the
        # process lifetime), so recomputing it per request bought nothing
        # (FCR AP-06). Each request gets a copy, which it then extends.
        # It stays out of traces (redacted by make_trace_record) and out
        # of any repr (the transport defines none).
        self._static_headers = _build_base_headers(credentials)

        # Validate the injected transport (if any) is sync-compatible
        # before constructing httpx.Client. Belt-and-suspenders: the
        # field's declared type is sync-only, so static type checkers
        # already prevent the wrong assignment at the call site.
        _validate_sync_transport(self._config.httpx_transport)

        self._httpx = httpx.Client(
            timeout=httpx.Timeout(
                connect=self._config.connect_timeout,
                read=self._config.read_timeout,
                write=self._config.read_timeout,
                pool=self._config.connect_timeout,
            ),
            verify=resolve_verify(self._config),
            transport=self._config.httpx_transport,
        )

    def close(self) -> None:
        self._httpx.close()

    def _emit_trace(
        self,
        *,
        method: str,
        url: str,
        request_headers: dict[str, str],
        request_body: str | bytes | None,
        response: httpx.Response | None,
        start_time: float,
        exception: BaseException | None,
        attempt: int,
    ) -> None:
        """Record one round trip to the trace sink (see :func:`_emit_trace`)."""
        _emit_trace(
            self._trace_sink,
            self._config,
            method=method,
            url=url,
            request_headers=request_headers,
            request_body=request_body,
            response=response,
            start_time=start_time,
            exception=exception,
            attempt=attempt,
        )

    # ─── request shape ──────────────────────────────────────────────────

    def _base_headers(self) -> dict[str, str]:
        """A fresh copy of the headers common to all requests."""
        return dict(self._static_headers)

    def _full_url(self, resource_path: str) -> str:
        """Combine the registry base URL with a resource path."""
        return _full_url(self._registry, resource_path)

    # ─── read path (GET) ────────────────────────────────────────────────

    def get(
        self,
        resource_path: str,
        *,
        params: dict[str, str] | None = None,
    ) -> str:
        """Issue a GET request and return the response body as text.

        Retries idempotent failures (connection resets, 5xx) with
        exponential backoff up to :attr:`TransportConfig.max_retries`.
        Non-idempotent errors (4xx) are mapped immediately without
        retry. Every attempt — success, failure, or retry — emits one
        :class:`TraceRecord` to the configured sink.

        Args:
            resource_path: URL path component appended to the registry
                base URL.
            params: Optional query-string parameters. Passed to
                ``httpx.get(params=...)`` so values are URL-encoded
                correctly. Use this rather than embedding ``?key=value``
                in ``resource_path`` — the latter doesn't escape values
                that contain reserved characters.
        """
        url = self._full_url(resource_path)
        trace_url = _trace_url(url, params)
        headers = self._base_headers()
        headers["Accept"] = "text/xml"

        last_exc: Exception | None = None
        for attempt in range(self._config.max_retries + 1):
            start_time = time.monotonic()
            try:
                response = self._httpx.get(url, headers=headers, params=params)
            except httpx.TimeoutException as exc:
                self._emit_trace(
                    method="GET",
                    url=trace_url,
                    request_headers=headers,
                    request_body=None,
                    response=None,
                    start_time=start_time,
                    exception=exc,
                    attempt=attempt,
                )
                last_exc = exc
                _logger.debug("GET %s timeout (attempt %d)", url, attempt + 1)
                if attempt < self._config.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                raise EIDRTimeoutError(
                    f"Timed out after {attempt + 1} attempts: GET {url}"
                ) from exc
            except httpx.TransportError as exc:
                self._emit_trace(
                    method="GET",
                    url=trace_url,
                    request_headers=headers,
                    request_body=None,
                    response=None,
                    start_time=start_time,
                    exception=exc,
                    attempt=attempt,
                )
                last_exc = exc
                _logger.debug("GET %s transport error (attempt %d): %s", url, attempt + 1, exc)
                if attempt < self._config.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                raise EIDRTransportError(
                    f"Transport error after {attempt + 1} attempts: GET {url}: {exc}"
                ) from exc

            # Got a response — emit trace before any further branching.
            self._emit_trace(
                method="GET",
                url=trace_url,
                request_headers=headers,
                request_body=None,
                response=response,
                start_time=start_time,
                exception=None,
                attempt=attempt,
            )

            if response.status_code == 200:
                return response.text

            # Non-200: map to typed exception. 5xx is retryable; 4xx is not.
            if 500 <= response.status_code < 600 and attempt < self._config.max_retries:
                _logger.debug(
                    "GET %s returned %d (attempt %d); retrying",
                    url,
                    response.status_code,
                    attempt + 1,
                )
                self._sleep_backoff(attempt)
                continue
            self._raise_for_status(response, method="GET", url=url)

        # Should be unreachable — loop either returns or raises.
        raise EIDRTransportError(f"Exhausted retries: GET {url} — last error: {last_exc}")

    # ─── write path (POST) ──────────────────────────────────────────────

    def post(
        self,
        resource_path: str,
        xml_payload: str,
        *,
        immediate: bool,
        requires_writable: bool = True,
        params: dict[str, str] | None = None,
    ) -> str:
        """Issue a POST request with an EIDR-shaped multipart body.

        Pre-send connection failures are retried like GETs. Once the
        request body is on the wire, failures become
        :class:`EIDRUncertainWriteError` — the registry may or may not
        have processed the request, and the caller needs to decide how
        to reconcile (usually by querying for the resulting token or
        resource).

        Args:
            resource_path: URL path component appended to the registry
                base URL. e.g. ``"/register/"``, ``"/status/"``.
            xml_payload: The ``<Request>...</Request>`` XML body to
                wrap in the multipart envelope.
            immediate: Value of the ``Immediate-Response`` header,
                controlling the registry's sync/async behavior.
            requires_writable: When ``True`` (default), the call is
                refused against a read-only registry. Query-style
                POSTs (content query, graph traversal, party query,
                service query) pass ``False`` because they are
                semantic reads that happen to use the POST method.
            params: Optional query-string parameters. Use this rather
                than embedding ``?key=value`` in ``resource_path`` —
                the latter doesn't escape values that contain reserved
                characters and bypasses the trace's URL-redaction for
                sensitive parameter names like ``password``.

        Raises:
            EIDRReadOnlyRegistryError: When ``requires_writable`` is
                ``True`` and the registry is read-only.
            EIDRUncertainWriteError: When a transport error occurred
                after the body was transmitted.
            EIDRAuthenticationError, EIDRHTTPStatusError, etc.: For
                other HTTP-level failures.
        """
        if requires_writable and not self._registry.writable:
            raise EIDRReadOnlyRegistryError(
                f"Registry {self._registry.name!r} is read-only; POST to {resource_path} refused.",
                registry_name=self._registry.name,
                operation=resource_path,
            )

        url = self._full_url(resource_path)
        # Empty payload → send literal empty body (no multipart
        # wrapper). This matches Java's Post.java semantics: when
        # ``data == ""``, Java skips its ``preparePayload`` call and
        # transmits zero bytes (even though Content-Type still says
        # multipart). The URL-only operations (delete, alias,
        # activate, deactivate, set-parent, change-password) all
        # take their parameters in path/query and don't carry a
        # payload. Wrapping their empty body in multipart boundaries
        # is a wire-shape divergence from Java reported by M9
        # reviewers.
        if not xml_payload or not xml_payload.strip():
            body: bytes = b""
        else:
            body = _build_multipart_body(_form_field_name(resource_path), xml_payload)

        # The URL we capture in traces should match what would
        # actually be sent on the wire, query parameters included;
        # computed once and used by every _emit_trace call below.
        trace_url = _trace_url(url, params)

        headers = self._base_headers()
        headers["Content-Type"] = f"multipart/form-data; boundary={_MULTIPART_BOUNDARY}"
        headers["Content-Length"] = str(len(body))
        headers["Immediate-Response"] = "true" if immediate else "false"

        last_exc: Exception | None = None
        for attempt in range(self._config.max_retries + 1):
            start_time = time.monotonic()
            try:
                response = self._httpx.post(url, headers=headers, content=body, params=params)
            except _PRE_SEND_ERRORS as exc:
                # Connection failed before we sent anything — safe to retry.
                self._emit_trace(
                    method="POST",
                    url=trace_url,
                    request_headers=headers,
                    request_body=body,
                    response=None,
                    start_time=start_time,
                    exception=exc,
                    attempt=attempt,
                )
                last_exc = exc
                _logger.debug("POST %s connect error (attempt %d): %s", url, attempt + 1, exc)
                if attempt < self._config.max_retries:
                    self._sleep_backoff(attempt)
                    continue
                raise EIDRTransportError(
                    f"Could not connect after {attempt + 1} attempts: POST {url}: {exc}"
                ) from exc
            except httpx.TimeoutException as exc:
                # Timeout during write-or-read (the pre-send timeouts were
                # caught above). Mid-send or after-send
                # failure: we don't know if the registry saw the request.
                self._emit_trace(
                    method="POST",
                    url=trace_url,
                    request_headers=headers,
                    request_body=body,
                    response=None,
                    start_time=start_time,
                    exception=exc,
                    attempt=attempt,
                )
                raise EIDRUncertainWriteError(
                    f"Timeout during POST {url}; the registry may or may "
                    f"not have processed the request. Check the registry "
                    f"state before retrying."
                ) from exc
            except httpx.TransportError as exc:
                # Generic transport failure. Could be mid-send (uncertain)
                # or pre-send (retryable). httpx doesn't distinguish, so
                # we assume mid-send to be safe — aborting an in-flight
                # write and retrying is worse than surfacing uncertainty.
                self._emit_trace(
                    method="POST",
                    url=trace_url,
                    request_headers=headers,
                    request_body=body,
                    response=None,
                    start_time=start_time,
                    exception=exc,
                    attempt=attempt,
                )
                raise EIDRUncertainWriteError(
                    f"Transport error during POST {url}; the registry "
                    f"may or may not have processed the request: {exc}"
                ) from exc

            # Got a response — emit trace before any further branching.
            self._emit_trace(
                method="POST",
                url=trace_url,
                request_headers=headers,
                request_body=body,
                response=response,
                start_time=start_time,
                exception=None,
                attempt=attempt,
            )

            if response.status_code == 200:
                return response.text

            # No POST 5xx auto-retry. Once the request body has been
            # transmitted (which happened above this branch for any
            # response we're now handling), a 5xx may indicate the
            # registry processed the request before failing — auto-
            # retrying could duplicate the operation. Java's
            # ``Post.java`` flips ``safetoretry = false`` the moment
            # body transmission begins; we adopt the same semantics.
            #
            # If the caller wants reconciliation guidance for "I got
            # a 5xx but don't know if the write took", the
            # :class:`EIDRUncertainWriteError` raised below is the
            # designated signal.
            if 500 <= response.status_code < 600:
                raise EIDRUncertainWriteError(
                    f"POST {url} returned {response.status_code}; "
                    f"the registry may or may not have processed "
                    f"the write. Body snippet: "
                    f"{(response.text or '')[:300]!r}"
                )
            self._raise_for_status(response, method="POST", url=url)

        raise EIDRTransportError(f"Exhausted retries: POST {url} — last error: {last_exc}")

    # ─── write path (PUT) ───────────────────────────────────────────────

    def put(self, resource_path: str, xml_body: str) -> str:  # noqa: RET503 - ends in a NoReturn raise helper
        """Issue one PUT with a bare ``text/xml`` body; never retried.

        The registry's only PUT is ``/admin/pending``, which forces a
        token terminal. Its body is the XML document itself, not the
        multipart envelope POSTs use (Administrators Handbook 7.12,
        and confirmed on sandbox2 2026-11-25).

        It is attempted exactly once. A connection that failed before
        anything was sent raises :class:`EIDRTransportError`; any later
        failure, and any 5xx, raises :class:`EIDRUncertainWriteError`,
        because the registry may have acted on it.

        Raises:
            EIDRReadOnlyRegistryError: The registry is configured
                read-only.
        """
        if not self._registry.writable:
            raise EIDRReadOnlyRegistryError(
                f"Registry {self._registry.name!r} is read-only; PUT to {resource_path} refused.",
                registry_name=self._registry.name,
                operation=resource_path,
            )
        url = self._full_url(resource_path)
        body = xml_body.encode("utf-8")
        headers = self._base_headers()
        headers["Content-Type"] = "text/xml"
        headers["Content-Length"] = str(len(body))
        start_time = time.monotonic()
        try:
            response = self._httpx.put(url, headers=headers, content=body)
        except httpx.TransportError as exc:
            self._emit_trace(
                method="PUT",
                url=url,
                request_headers=headers,
                request_body=body,
                response=None,
                start_time=start_time,
                exception=exc,
                attempt=0,
            )
            # Nothing was sent (_PRE_SEND_ERRORS includes the connect and
            # pool timeouts, which httpx does not derive from ConnectError).
            if isinstance(exc, _PRE_SEND_ERRORS):
                raise EIDRTransportError(f"Could not connect: PUT {url}: {exc}") from exc
            raise EIDRUncertainWriteError(
                f"Transport error during PUT {url}; the registry may or may "
                f"not have processed the request: {exc}"
            ) from exc
        self._emit_trace(
            method="PUT",
            url=url,
            request_headers=headers,
            request_body=body,
            response=response,
            start_time=start_time,
            exception=None,
            attempt=0,
        )
        if response.status_code == 200:
            return response.text
        if 500 <= response.status_code < 600:
            raise EIDRUncertainWriteError(
                f"PUT {url} returned {response.status_code}; the registry may "
                f"or may not have processed it. Body snippet: "
                f"{(response.text or '')[:300]!r}"
            )
        self._raise_for_status(response, method="PUT", url=url)

    # ─── error mapping & backoff ────────────────────────────────────────

    _raise_for_status = staticmethod(_raise_for_http_status)

    def _sleep_backoff(self, attempt: int) -> None:
        """Exponential backoff with a cap. ``attempt`` is 0-indexed."""
        delay = min(
            self._config.retry_backoff_base * (2**attempt),
            self._config.retry_backoff_max,
        )
        time.sleep(delay)


def _validate_sync_transport(
    transport: httpx.BaseTransport | None,
) -> None:
    """Reject an async-only transport passed to a sync client.

    The :attr:`TransportConfig.httpx_transport` field is typed
    sync-only, so static type checkers catch wrong assignments at
    the call site. This runtime check is belt-and-suspenders for
    callers using untyped code (e.g., loading a transport
    dynamically from a plugin) — it raises a precise
    :class:`TypeError` rather than failing deep inside httpx on
    first request.

    ``httpx.MockTransport`` and ``None`` both pass.
    """
    if transport is None:
        return
    if not isinstance(transport, httpx.BaseTransport):
        raise TypeError(
            f"Client was passed a transport of type "
            f"{type(transport).__name__!r}, which does not implement "
            f"httpx.BaseTransport. If this transport is async-only, "
            f"set TransportConfig.async_httpx_transport instead and "
            f"use AsyncClient. (MockTransport works for both.)"
        )


def _validate_async_transport(
    transport: httpx.AsyncBaseTransport | None,
) -> None:
    """Reject a sync-only transport passed to an async client.

    Mirror of :func:`_validate_sync_transport`. The
    :attr:`TransportConfig.async_httpx_transport` field is typed
    async-only, so static type checkers already catch wrong
    assignments at the call site. This runtime check is the
    belt-and-suspenders backstop for untyped code paths.
    """
    if transport is None:
        return
    if not isinstance(transport, httpx.AsyncBaseTransport):
        raise TypeError(
            f"AsyncClient was passed a transport of type "
            f"{type(transport).__name__!r}, which does not implement "
            f"httpx.AsyncBaseTransport. If this transport is sync-only, "
            f"set TransportConfig.httpx_transport instead and use Client. "
            f"(MockTransport works for both.)"
        )
