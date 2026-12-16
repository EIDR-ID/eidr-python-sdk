"""Tests for :mod:`eidr.client._http`.

Uses :class:`httpx.MockTransport` to drive the transport without
actually hitting the network. Each test wires its own mock handler.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eidr.client import Client, ListSink
from eidr.client._http import (
    TransportConfig,
    _build_multipart_body,
    _form_field_name,
    _Transport,
)
from eidr.credentials import Credentials
from eidr.errors import (
    EIDRAuthenticationError,
    EIDRHTTPStatusError,
    EIDRReadOnlyRegistryError,
    EIDRRegistryError,
    EIDRTimeoutError,
    EIDRTransportError,
    EIDRUncertainWriteError,
)
from eidr.registries import Registry

# ─────────────────────────────────────────────────────────────────────────────
# Fixtures — registries and credentials for tests
# ─────────────────────────────────────────────────────────────────────────────


REGISTRY = Registry(
    name="TEST",
    url="https://test.example/EIDR",
    writable=True,
    description="Test registry",
)

READONLY_REGISTRY = Registry(
    name="TEST_RO",
    url="https://test-ro.example/EIDR",
    writable=False,
    description="Read-only test registry",
)

CREDS = Credentials(
    user_id="10.5238/testuser",
    party_id="10.5237/FFDA-9947",
    password="testpw",
)


def make_transport(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    registry: Registry = REGISTRY,
    credentials: Credentials | None = CREDS,
    max_retries: int = 2,
    retry_backoff_base: float = 0.001,  # Minimize test runtime
) -> _Transport:
    """Spin up a _Transport wired to a MockTransport handler."""
    config = TransportConfig(
        max_retries=max_retries,
        retry_backoff_base=retry_backoff_base,
        retry_backoff_max=0.01,
        httpx_transport=httpx.MockTransport(handler),
    )
    return _Transport(
        registry=registry,
        credentials=credentials,
        config=config,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Multipart framing
# ─────────────────────────────────────────────────────────────────────────────


class TestMultipartBody:
    def test_basic_shape(self) -> None:
        body = _build_multipart_body("batch", "<Request/>")
        text = body.decode("utf-8")
        assert text.startswith("--314159\r\n")
        assert text.endswith("--314159")
        assert "Content-Disposition: form-data; name=batch" in text
        assert "Content-Transfer-Encoding: binary" in text
        assert "<Request/>" in text

    def test_payload_appears_after_blank_line(self) -> None:
        body = _build_multipart_body("query", "<Q/>")
        text = body.decode("utf-8")
        # Blank line separates headers from content; the XML
        # declaration is prepended (Java preparePayload parity).
        assert 'binary\r\n\r\n<?xml version="1.0" encoding="UTF-8"?>\r\n<Q/>' in text

    def test_declaration_not_duplicated(self) -> None:
        body = _build_multipart_body("batch", '<?xml version="1.0" encoding="UTF-8"?>\r\n<Q/>')
        assert body.decode("utf-8").count("<?xml") == 1

    def test_bytes_encoding_is_utf8(self) -> None:
        body = _build_multipart_body("batch", "<X>café</X>")
        # UTF-8 encoded non-ASCII passes through
        assert "café".encode() in body


class TestFormFieldNames:
    def test_register_maps_to_batch(self) -> None:
        assert _form_field_name("/register/") == "batch"
        assert _form_field_name("/register/some-id") == "batch"

    def test_query_maps_to_query(self) -> None:
        assert _form_field_name("/query/") == "query"

    def test_status_maps_to_statusrequest(self) -> None:
        assert _form_field_name("/status/") == "statusrequest"
        assert _form_field_name("/status/abc-123") == "statusrequest"

    def test_party_create_maps_to_party(self) -> None:
        assert _form_field_name("/party/create/") == "party"

    def test_service_query_maps_to_serviceQuery(self) -> None:
        assert _form_field_name("/service/query/") == "serviceQuery"

    def test_service_create_and_modify_map_to_service(self) -> None:
        # Administrative API Reference v2.1: the POST parameter for
        # both CreateService and ModifyService is named ``service``.
        assert _form_field_name("/service/create/") == "service"
        assert _form_field_name("/service/modify/") == "service"

    def test_unknown_resource_defaults_to_batch(self) -> None:
        assert _form_field_name("/something/weird/") == "batch"

    def test_query_string_stripped_before_lookup(self) -> None:
        assert _form_field_name("/query/?type=full") == "query"


# ─────────────────────────────────────────────────────────────────────────────
# GET — read path
# ─────────────────────────────────────────────────────────────────────────────


class TestGetHappy:
    def test_200_returns_body(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "GET"
            assert request.url.path == "/EIDR/object/10.5240/foo"
            return httpx.Response(200, text="<FullMetadata/>")

        t = make_transport(handler)
        body = t.get("/object/10.5240/foo")
        assert body == "<FullMetadata/>"
        t.close()

    def test_eidr_version_header_sent(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["eidr_version"] = request.headers.get("EIDR-Version")
            captured["user_agent"] = request.headers.get("User-Agent")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/object/x")
        assert captured["eidr_version"] == "2.7.1"
        assert "eidr-python-sdk" in captured["user_agent"]

    def test_user_agent_names_the_sdk_release(self) -> None:
        """FCR AA-04: the SDK version, not only the EIDR API version."""
        import eidr

        captured: dict[str, str | None] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["user_agent"] = request.headers.get("User-Agent")
            return httpx.Response(200, text="<ok/>")

        t = make_transport(handler)
        t.get("/x")
        assert captured["user_agent"] == f"eidr-python-sdk/{eidr.__version__} (EIDR-API 2.7.1)"
        t.close()
        t.close()

    def test_authorization_header_included_when_creds_present(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/object/x")
        assert captured["auth"] is not None
        assert captured["auth"].startswith("Eidr 10.5238/testuser:10.5237/FFDA-9947:")
        t.close()

    def test_authorization_built_once_per_transport(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """FCR AP-06: the header is hashed once, and every request carries
        the identical value; each request still gets its own headers dict."""
        import eidr.client._http as http_mod

        calls = [0]
        real = http_mod.make_auth_header

        def counting(**kwargs: str) -> str:
            calls[0] += 1
            return real(**kwargs)

        monkeypatch.setattr(http_mod, "make_auth_header", counting)
        seen: list[str | None] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.headers.get("Authorization"))
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/a")
        t.post("/register/", "<Request/>", immediate=False)
        t.get("/b")
        assert calls[0] == 1
        assert len(set(seen)) == 1 and seen[0]
        assert t._base_headers() is not t._base_headers()
        t.close()

    def test_no_authorization_header_when_no_creds(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["auth"] = request.headers.get("Authorization")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler, credentials=None)
        t.get("/object/x")
        assert captured["auth"] is None
        t.close()

    def test_accept_header_is_text_xml(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["accept"] = request.headers.get("Accept")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/object/x")
        assert captured["accept"] == "text/xml"
        t.close()


class TestGetRetry:
    def test_5xx_retried(self) -> None:
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            if attempts[0] < 3:
                return httpx.Response(503, text="<Busy/>")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        body = t.get("/object/x")
        assert body == "<Ok/>"
        assert attempts[0] == 3
        t.close()

    def test_5xx_exhausted_raises_http_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(503, text="<Busy/>")

        t = make_transport(handler, max_retries=1)
        with pytest.raises(EIDRHTTPStatusError) as exc_info:
            t.get("/object/x")
        assert exc_info.value.status_code == 503
        t.close()

    def test_4xx_not_retried(self) -> None:
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            return httpx.Response(404, text="<NotFound/>")

        t = make_transport(handler)
        with pytest.raises(EIDRHTTPStatusError) as exc_info:
            t.get("/object/x")
        assert exc_info.value.status_code == 404
        assert attempts[0] == 1  # No retries on 4xx
        t.close()

    def test_401_raises_auth_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(401, text="<Auth/>")

        t = make_transport(handler)
        with pytest.raises(EIDRAuthenticationError):
            t.get("/object/x")
        t.close()

    def test_403_raises_auth_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(403, text="<Auth/>")

        t = make_transport(handler)
        with pytest.raises(EIDRAuthenticationError):
            t.get("/object/x")
        t.close()

    def test_connection_error_retried(self) -> None:
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            if attempts[0] < 2:
                raise httpx.ConnectError("connection refused")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        body = t.get("/object/x")
        assert body == "<Ok/>"
        t.close()

    def test_timeout_retried_then_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = make_transport(handler, max_retries=1)
        with pytest.raises(EIDRTimeoutError):
            t.get("/object/x")
        t.close()


# ─────────────────────────────────────────────────────────────────────────────
# POST — write path
# ─────────────────────────────────────────────────────────────────────────────


class TestPostHappy:
    def test_200_returns_body(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.method == "POST"
            assert request.headers["Content-Type"].startswith(
                "multipart/form-data; boundary=314159"
            )
            assert request.headers["Immediate-Response"] == "false"
            return httpx.Response(200, text="<Response><Status><Code>0</Code></Status></Response>")

        t = make_transport(handler)
        body = t.post("/register/", "<Request/>", immediate=False)
        assert "<Code>0</Code>" in body
        t.close()

    def test_immediate_header_true(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["immediate"] = request.headers.get("Immediate-Response")
            return httpx.Response(200, text="<Response><Status><Code>0</Code></Status></Response>")

        t = make_transport(handler)
        t.post("/register/", "<Request/>", immediate=True)
        assert captured["immediate"] == "true"
        t.close()

    def test_multipart_body_content(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["body"] = request.content.decode("utf-8")
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.post("/register/", "<Request>X</Request>", immediate=False)
        assert captured["body"].startswith("--314159")
        assert "name=batch" in captured["body"]
        assert "<Request>X</Request>" in captured["body"]
        t.close()

    def test_read_only_registry_refuses_post(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise AssertionError("Transport should not have been called")

        t = make_transport(handler, registry=READONLY_REGISTRY)
        with pytest.raises(EIDRReadOnlyRegistryError) as exc_info:
            t.post("/register/", "<Request/>", immediate=False)
        assert exc_info.value.registry_name == "TEST_RO"
        t.close()


class TestPostUncertainWrite:
    """Once the body is on the wire, we surface uncertainty rather than retry."""

    def test_timeout_during_post_raises_uncertain(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = make_transport(handler)
        with pytest.raises(EIDRUncertainWriteError) as exc_info:
            t.post("/register/", "<Request/>", immediate=False)
        assert "may or may not have processed" in str(exc_info.value)
        t.close()

    def test_generic_transport_error_raises_uncertain(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadError("broken")

        t = make_transport(handler)
        with pytest.raises(EIDRUncertainWriteError):
            t.post("/register/", "<Request/>", immediate=False)
        t.close()

    def test_connection_error_retried(self) -> None:
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            if attempts[0] < 2:
                raise httpx.ConnectError("cant connect")
            return httpx.Response(200, text="<Response><Status><Code>0</Code></Status></Response>")

        t = make_transport(handler)
        body = t.post("/register/", "<Request/>", immediate=False)
        assert "<Code>0</Code>" in body
        t.close()

    def test_connect_error_exhausts_to_transport_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("nope")

        t = make_transport(handler, max_retries=1)
        with pytest.raises(EIDRTransportError):
            t.post("/register/", "<Request/>", immediate=False)
        t.close()

    @pytest.mark.parametrize("exc_class", [httpx.ConnectTimeout, httpx.PoolTimeout])
    def test_pre_send_timeout_retried(self, exc_class: type[httpx.TimeoutException]) -> None:
        """FCR AR-01: httpx derives ConnectTimeout and PoolTimeout from
        TimeoutException, not ConnectError, but both happen before any
        byte is sent, so the POST is safe to retry."""
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            if attempts[0] < 2:
                raise exc_class("slow connect")
            return httpx.Response(200, text="<Response><Status><Code>0</Code></Status></Response>")

        sink = ListSink()
        t = _Transport(
            REGISTRY,
            CREDS,
            TransportConfig(
                max_retries=2,
                retry_backoff_base=0.001,
                retry_backoff_max=0.01,
                httpx_transport=httpx.MockTransport(handler),
            ),
            trace_sink=sink,
        )
        body = t.post("/register/", "<Request/>", immediate=False)
        assert "<Code>0</Code>" in body
        assert [r.attempt for r in sink.records] == [0, 1]
        assert sink.records[0].exception is not None
        assert exc_class.__name__ in sink.records[0].exception
        t.close()

    @pytest.mark.parametrize("exc_class", [httpx.ConnectTimeout, httpx.PoolTimeout])
    def test_pre_send_timeout_exhausts_to_transport_error(
        self, exc_class: type[httpx.TimeoutException]
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc_class("slow connect")

        t = make_transport(handler, max_retries=1)
        with pytest.raises(EIDRTransportError) as exc_info:
            t.post("/register/", "<Request/>", immediate=False)
        assert not isinstance(exc_info.value, EIDRUncertainWriteError)
        t.close()

    def test_5xx_raises_uncertain_write_no_retry(self) -> None:
        """A 5xx after the body has been transmitted must NOT be
        retried — the registry may have processed the request before
        failing. The transport raises :class:`EIDRUncertainWriteError`
        and lets the caller decide how to reconcile.

        Matches Java SDK semantics: ``Post.java`` flips
        ``safetoretry = false`` the moment body transmission begins.
        """
        from eidr.errors import EIDRUncertainWriteError

        attempts: list[int] = []

        def handler(request: httpx.Request) -> httpx.Response:
            attempts.append(1)
            return httpx.Response(503, text="<Busy/>")

        # Even with max_retries=2 (which would have allowed retries
        # before this fix), there should still be exactly one attempt.
        t = make_transport(handler, max_retries=2)
        with pytest.raises(EIDRUncertainWriteError) as exc_info:
            t.post("/register/", "<Request/>", immediate=False)
        assert "503" in str(exc_info.value)
        assert len(attempts) == 1, (
            f"expected exactly 1 POST attempt (no retry), got {len(attempts)}"
        )
        t.close()


# ─────────────────────────────────────────────────────────────────────────────
# URL construction
# ─────────────────────────────────────────────────────────────────────────────


class TestURLConstruction:
    def test_resource_path_appended_to_base(self) -> None:
        captured = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/object/10.5240/abc")
        assert captured["url"] == "https://test.example/EIDR/object/10.5240/abc"
        t.close()

    def test_leading_slash_tolerated(self) -> None:
        """Both '/object/x' and 'object/x' should work."""
        captured = []

        def handler(request: httpx.Request) -> httpx.Response:
            captured.append(str(request.url))
            return httpx.Response(200, text="<Ok/>")

        t = make_transport(handler)
        t.get("/object/x")
        t.get("object/x")
        assert captured[0] == captured[1]
        t.close()


class TestSharedAcrossThreads:
    def test_one_client_shared_by_eight_threads(self) -> None:
        """FCR AP-10: httpx documents a Client as shareable between
        threads, and the SDK's transport keeps no per-request state on
        itself, so one Client serves concurrent calls and each gets its
        own response."""
        import threading

        from eidr.client import Client

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=f"<Echo>{request.url.path}</Echo>")

        config = TransportConfig(
            max_retries=0,
            httpx_transport=httpx.MockTransport(handler),
        )
        results: dict[int, str] = {}
        errors: list[BaseException] = []
        with Client(REGISTRY, CREDS, transport_config=config) as client:

            def worker(n: int) -> None:
                try:
                    for i in range(25):
                        body = client._transport.get(f"/thread/{n}/{i}")
                        assert body == f"<Echo>/EIDR/thread/{n}/{i}</Echo>"
                    results[n] = "ok"
                except BaseException as exc:  # noqa: BLE001 - any thread failure, surfaced below
                    errors.append(exc)

            threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        assert errors == []
        assert len(results) == 8


class TestGetTraceShowsQuery:
    """The GET trace line carries params."""

    def test_params_in_trace_url(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert request.url.params["aclType"] == "read"
            return httpx.Response(200, text="<Ok/>")

        sink = ListSink()
        t = _Transport(
            REGISTRY,
            CREDS,
            TransportConfig(max_retries=0, httpx_transport=httpx.MockTransport(handler)),
            trace_sink=sink,
        )
        t.get("/acl/10.5240/X", params={"aclType": "read"})
        assert sink.records[0].url == "https://test.example/EIDR/acl/10.5240/X?aclType=read"
        assert "?aclType=read (attempt 1) ===" in sink.records[0].format_plain()
        t.close()

    def test_failed_attempt_trace_also_carries_params(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("down")

        sink = ListSink()
        t = _Transport(
            REGISTRY,
            CREDS,
            TransportConfig(max_retries=0, httpx_transport=httpx.MockTransport(handler)),
            trace_sink=sink,
        )
        with pytest.raises(EIDRTransportError):
            t.get("/acl/X", params={"aclType": "write"})
        assert sink.records[0].url.endswith("/acl/X?aclType=write")
        t.close()

    def test_no_params_leaves_url_alone(self) -> None:
        sink = ListSink()
        t = _Transport(
            REGISTRY,
            CREDS,
            TransportConfig(
                max_retries=0,
                httpx_transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<Ok/>")),
            ),
            trace_sink=sink,
        )
        t.get("/object/X")
        assert sink.records[0].url == "https://test.example/EIDR/object/X"
        t.close()


_FIXTURES = Path(__file__).parent / "fixtures"


class TestStatusTokenEncoding:
    """FCR AR-03 (AR-15 (d)): a user token's reserved characters are
    percent-encoded in /status/token/{token}. Bodies are the sandbox2
    captures of 2026-12-03: the registry decodes the escapes, and an
    unknown token answers Code 6 whether or not it was escaped."""

    def _client(self, handler: Callable[[httpx.Request], httpx.Response]) -> Client:
        config = TransportConfig(max_retries=0, httpx_transport=httpx.MockTransport(handler))
        return Client(REGISTRY, CREDS, transport_config=config)

    def test_reserved_characters_encoded(self) -> None:
        body = (_FIXTURES / "status_token_encoded_slash_unknown.xml").read_bytes()
        seen: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.raw_path)
            return httpx.Response(200, content=body)

        with self._client(handler) as client, pytest.raises(EIDRRegistryError) as exc_info:
            client.status_lookup("a/b?c#d%e f")
        assert exc_info.value.code == 6
        assert seen == [b"/EIDR/status/token/a%2Fb%3Fc%23d%25e%20f?pageNumber=1&pageSize=25"]

    def test_plain_token_unchanged(self) -> None:
        body = (_FIXTURES / "status_token_percent_escaped_known.xml").read_bytes()
        seen: list[bytes] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request.url.raw_path)
            return httpx.Response(200, content=body)

        with self._client(handler) as client:
            parsed = client.status_lookup("1795386945561004019")
        assert seen == [b"/EIDR/status/token/1795386945561004019?pageNumber=1&pageSize=25"]
        assert parsed.status_code == 0

    def test_batch_pager_path_encoded(self) -> None:
        from eidr.client._batch import _page_path

        assert _page_path("a/b#c", 2).startswith("/status/token/a%2Fb%23c?pageNumber=2&")


class TestPutPreSendErrors:
    """PUT reports a failure before any byte left as a transport
    error, not an uncertain write, as POST does since FCR AR-01."""

    @pytest.mark.parametrize(
        "exc_class", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
    )
    def test_pre_send_is_transport_error(self, exc_class: type[httpx.TransportError]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc_class("no connection")

        t = make_transport(handler)
        with pytest.raises(EIDRTransportError) as exc_info:
            t.put("/system/control", "<Request/>")
        assert not isinstance(exc_info.value, EIDRUncertainWriteError)
        t.close()

    def test_read_timeout_stays_uncertain(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = make_transport(handler)
        with pytest.raises(EIDRUncertainWriteError):
            t.put("/system/control", "<Request/>")
        t.close()
