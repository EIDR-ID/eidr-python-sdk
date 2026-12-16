"""Tests for :class:`eidr.client._async_http._AsyncTransport`.

The async transport mirrors the sync one; these tests pin the places
where the two must agree, at the transport level rather than through a
whole :class:`~eidr.client.AsyncClient` call.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

import httpx
import pytest

from eidr.client import ListSink, TraceRecord
from eidr.client._async_http import _AsyncTransport
from eidr.client._http import (
    TransportConfig,
    _build_base_headers,
    _full_url,
    _raise_for_http_status,
    _Transport,
)
from eidr.client._tracing import TraceSink
from eidr.credentials import Credentials
from eidr.errors import EIDRTransportError, EIDRUncertainWriteError
from eidr.registries import Registry

REGISTRY = Registry(
    name="TEST",
    url="https://test.example/EIDR",
    writable=True,
    description="Test registry",
)

CREDS = Credentials(
    user_id="10.5238/testuser",
    party_id="10.5237/FFDA-9947",
    password="testpw",
)

OK_BODY = "<Response><Status><Code>0</Code></Status></Response>"


def make_async_transport(
    handler: Callable[[httpx.Request], httpx.Response],
    *,
    max_retries: int = 2,
    trace_sink: TraceSink | None = None,
) -> _AsyncTransport:
    """An _AsyncTransport wired to a MockTransport handler."""
    config = TransportConfig(
        max_retries=max_retries,
        retry_backoff_base=0.001,
        retry_backoff_max=0.01,
        async_httpx_transport=httpx.MockTransport(handler),
    )
    return _AsyncTransport(REGISTRY, CREDS, config, trace_sink=trace_sink)


class TestSharedHelpers:
    """FCR AA-03: one implementation of each helper, not two copies."""

    def test_raise_for_status_is_the_shared_function(self) -> None:
        assert _AsyncTransport._raise_for_status is _raise_for_http_status
        assert _Transport._raise_for_status is _raise_for_http_status

    def test_headers_and_url_agree(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=OK_BODY)

        t = make_async_transport(handler)
        assert t._base_headers() == _build_base_headers(CREDS)
        assert t._full_url("status/x") == _full_url(REGISTRY, "/status/x")

    async def test_429_retry_after_parsed(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, headers={"Retry-After": "7"}, text="slow down")

        from eidr.errors import EIDRRateLimitError

        t = make_async_transport(handler, max_retries=0)
        with pytest.raises(EIDRRateLimitError) as exc_info:
            await t.get("/object/x")
        assert exc_info.value.retry_after == 7.0
        await t.aclose()


class TestBrokenSink:
    async def test_failure_logged_at_debug_and_request_succeeds(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """FCR AM-07, async side: the same DEBUG record as the sync transport."""

        class BrokenSink:
            def write(self, record: TraceRecord) -> None:
                raise RuntimeError("sink exploded")

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=OK_BODY)

        caplog.set_level(logging.DEBUG, logger="eidr.client")
        t = make_async_transport(handler, trace_sink=BrokenSink())
        assert await t.get("/object/x") == OK_BODY
        await t.aclose()
        dropped = [r for r in caplog.records if "trace sink" in r.getMessage()]
        assert len(dropped) == 1
        assert dropped[0].exc_info is not None


class TestPostPreSendTimeouts:
    """FCR AR-01, async side: pre-send timeouts are retried like ConnectError."""

    @pytest.mark.parametrize("exc_class", [httpx.ConnectTimeout, httpx.PoolTimeout])
    async def test_retried(self, exc_class: type[httpx.TimeoutException]) -> None:
        attempts = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            attempts[0] += 1
            if attempts[0] < 2:
                raise exc_class("slow connect")
            return httpx.Response(200, text=OK_BODY)

        sink = ListSink()
        t = make_async_transport(handler, trace_sink=sink)
        assert await t.post("/register/", "<Request/>", immediate=False) == OK_BODY
        assert [r.attempt for r in sink.records] == [0, 1]
        assert sink.records[0].exception is not None
        await t.aclose()

    @pytest.mark.parametrize("exc_class", [httpx.ConnectTimeout, httpx.PoolTimeout])
    async def test_exhausted_is_transport_error(
        self, exc_class: type[httpx.TimeoutException]
    ) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc_class("slow connect")

        t = make_async_transport(handler, max_retries=1)
        with pytest.raises(EIDRTransportError) as exc_info:
            await t.post("/register/", "<Request/>", immediate=False)
        assert not isinstance(exc_info.value, EIDRUncertainWriteError)
        await t.aclose()

    async def test_read_timeout_still_uncertain(self) -> None:
        """A timeout after the body may have left stays an uncertain write."""

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = make_async_transport(handler)
        with pytest.raises(EIDRUncertainWriteError):
            await t.post("/register/", "<Request/>", immediate=False)
        await t.aclose()


async def test_authorization_built_once_per_async_transport(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """FCR AP-06, async side."""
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
        return httpx.Response(200, text=OK_BODY)

    t = make_async_transport(handler)
    await t.get("/a")
    await t.post("/register/", "<Request/>", immediate=False)
    assert calls[0] == 1
    assert len(set(seen)) == 1 and seen[0]
    await t.aclose()


async def test_async_get_trace_shows_query() -> None:
    """GET trace parameters, async side."""
    sink = ListSink()
    t = make_async_transport(lambda r: httpx.Response(200, text=OK_BODY), trace_sink=sink)
    await t.get("/acl/X", params={"aclType": "read"})
    assert sink.records[0].url == "https://test.example/EIDR/acl/X?aclType=read"
    await t.aclose()


async def test_async_status_token_encoded() -> None:
    """FCR AR-03, async side, from the sandbox2 capture."""
    from pathlib import Path

    from eidr.client import AsyncClient
    from eidr.errors import EIDRRegistryError

    body = (
        Path(__file__).parent / "fixtures" / "status_token_encoded_slash_unknown.xml"
    ).read_bytes()
    seen: list[bytes] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path)
        return httpx.Response(200, content=body)

    config = TransportConfig(max_retries=0, async_httpx_transport=httpx.MockTransport(handler))
    async with AsyncClient(REGISTRY, CREDS, transport_config=config) as client:
        with pytest.raises(EIDRRegistryError):
            await client.status_lookup("a/b?c#d%e")
    assert seen == [b"/EIDR/status/token/a%2Fb%3Fc%23d%25e?pageNumber=1&pageSize=25"]


class TestPutPreSendErrors:
    """Pre-send PUT failures, async side: see the sync test of the same name."""

    @pytest.mark.parametrize(
        "exc_class", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout]
    )
    async def test_pre_send_is_transport_error(self, exc_class: type[httpx.TransportError]) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise exc_class("no connection")

        t = make_async_transport(handler)
        with pytest.raises(EIDRTransportError) as exc_info:
            await t.put("/system/control", "<Request/>")
        assert not isinstance(exc_info.value, EIDRUncertainWriteError)
        await t.aclose()

    async def test_read_timeout_stays_uncertain(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow")

        t = make_async_transport(handler)
        with pytest.raises(EIDRUncertainWriteError):
            await t.put("/system/control", "<Request/>")
        await t.aclose()
