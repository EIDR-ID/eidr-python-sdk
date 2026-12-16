"""The four state-changing system endpoints.

Every body under ``tests/fixtures/system_*.xml`` and
``tests/fixtures/admin_pending_*.xml`` was captured from sandbox2 on
2026-11-25, with the registry's state restored after each change. What
was measured:

* ``/system/mirror/{on,off}``, ``/system/readonly/{on,off}`` and
  ``/system/reset`` answer HTTP 200 with the registry's
  ``<SystemStatus>`` after the change.
* Read-only mode is ``<Action code="1">Read-only</Action>``; mirroring
  off is ``<LatestTransaction mirror="false">``, the attribute absent
  while mirroring is on.
* ``PUT /admin/pending`` answers HTTP 200 with a bare
  ``<Message><Acknowledgement>``: ``invalid`` for an unknown token and
  for a finished one, ``success`` for a token still queued.

The two "the change did not take effect" bodies below are assembled
from the captured ones (one attribute changed), because a registry that
refuses to change state could not be provoked on purpose. So is the
structured ``<Exception>`` body, from the Administrators Handbook 6.1:
no exception has been captured.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eidr.client import AsyncClient, Client, PendingAcknowledgement, SystemStatus, Token
from eidr.client._http import TransportConfig
from eidr.client._response import parse_response
from eidr.credentials import Credentials
from eidr.errors import (
    EIDRAuthorizationError,
    EIDRProtocolError,
    EIDRReadOnlyRegistryError,
    EIDRRegistryError,
    EIDRTransportError,
    EIDRUncertainWriteError,
)
from eidr.registries import Registry

FIXTURES = Path(__file__).parent / "fixtures"
REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
SUPER = Credentials(user_id="10.5238/su", party_id="10.5237/superparty", password="p")
TOKEN = "1795650099061000138"

Handler = Callable[[httpx.Request], httpx.Response]


def body(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def status_of(name: str) -> SystemStatus:
    return SystemStatus.from_response(parse_response(body(name), operation="t"))


def answering(text: str, status: int = 200) -> tuple[Handler, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, text=text)

    return handler, seen


def client(handler: Handler, *, retries: int = 0, writable: bool = True) -> Client:
    registry = (
        REGISTRY
        if writable
        else Registry(name="RO", url="https://t.example/EIDR", writable=False, description="t")
    )
    return Client(
        registry,
        SUPER,
        transport_config=TransportConfig(
            max_retries=retries, retry_backoff_base=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def async_client(handler: Handler) -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        SUPER,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


# ── SystemStatus reads the two new states ──────────────────────────────────


class TestSystemStatusState:
    @pytest.mark.parametrize(
        ("fixture", "read_only", "mirroring"),
        [
            ("system_reset.xml", False, True),
            ("system_mirror_off.xml", False, False),
            ("system_mirror_on.xml", False, True),
            ("system_readonly_on.xml", True, True),
            ("system_readonly_off.xml", False, True),
        ],
    )
    def test_captured_bodies(self, fixture: str, read_only: bool, mirroring: bool) -> None:
        status = status_of(fixture)
        assert status.is_read_only is read_only
        assert status.is_mirroring is mirroring
        assert status.latest_transaction in (34058042, 34058044)

    def test_read_only_is_unhealthy_and_mirroring_off_is_not(self) -> None:
        ro = SystemStatus.from_response(
            parse_response(body("system_readonly_on.xml"), operation="t")
        )
        off = SystemStatus.from_response(
            parse_response(body("system_mirror_off.xml"), operation="t")
        )
        assert not ro.healthy
        assert off.healthy

    def test_a_structured_exception_counts(self) -> None:
        # Assembled from the Handbook's description (6.1). Before
        # 2026-11-25 an <Exception> with child elements and no text of
        # its own was dropped, and the registry read as healthy.
        text = body("system_reset.xml").replace(
            "<Exceptions></Exceptions>",
            "<Exceptions><Exception><Code>1</Code><Type>Dedup Problem</Type>"
            "<Details>dedup unreachable</Details><Date>2026-11-25</Date>"
            "<Trace><TraceElement>x</TraceElement></Trace></Exception></Exceptions>",
        )
        status = SystemStatus.from_response(parse_response(text, operation="t"))
        assert status.exceptions == ["1 | Dedup Problem | dedup unreachable | 2026-11-25"]
        assert not status.healthy


# ── the three POST controls ────────────────────────────────────────────────


class TestControls:
    @pytest.mark.parametrize(
        ("call", "path", "fixture"),
        [
            (lambda c: c.system_reset(), "/EIDR/system/reset", "system_reset.xml"),
            (
                lambda c: c.system_mirror(on=False),
                "/EIDR/system/mirror/off",
                "system_mirror_off.xml",
            ),
            (lambda c: c.system_mirror(on=True), "/EIDR/system/mirror/on", "system_mirror_on.xml"),
            (
                lambda c: c.system_readonly(on=True),
                "/EIDR/system/readonly/on",
                "system_readonly_on.xml",
            ),
            (
                lambda c: c.system_readonly(on=False),
                "/EIDR/system/readonly/off",
                "system_readonly_off.xml",
            ),
        ],
    )
    def test_each_posts_an_empty_body_and_returns_the_status(
        self, call: Callable[[Client], SystemStatus], path: str, fixture: str
    ) -> None:
        handler, seen = answering(body(fixture))
        with client(handler) as c:
            status = call(c)
        assert isinstance(status, SystemStatus)
        assert status.raw_response is not None
        assert len(seen) == 1
        assert seen[0].method == "POST"
        assert seen[0].url.path == path
        assert seen[0].content == b""

    def test_readonly_on_answered_with_writes_still_on_raises(self) -> None:
        handler, _ = answering(body("system_readonly_off.xml"))
        with client(handler) as c, pytest.raises(EIDRRegistryError, match="did not take effect"):
            c.system_readonly(on=True)

    def test_readonly_off_answered_still_read_only_raises_and_points_at_reset(self) -> None:
        handler, _ = answering(body("system_readonly_on.xml"))
        with client(handler) as c, pytest.raises(EIDRRegistryError) as ei:
            c.system_readonly(on=False)
        assert "read-only mode is on" in str(ei.value)
        assert ei.value.response and "Read-only" in ei.value.response

    def test_reset_that_leaves_read_only_raises(self) -> None:
        handler, _ = answering(body("system_readonly_on.xml"))
        with client(handler) as c, pytest.raises(EIDRRegistryError):
            c.system_reset()

    def test_mirror_off_answered_still_mirroring_raises(self) -> None:
        handler, _ = answering(body("system_mirror_on.xml"))
        with client(handler) as c, pytest.raises(EIDRRegistryError, match="mirroring is on"):
            c.system_mirror(on=False)

    def test_an_error_envelope_raises_the_typed_error(self) -> None:
        envelope = (
            '<Response xmlns="http://www.eidr.org/schema"><Status><Code>5</Code>'
            "<Type>authorization error</Type></Status></Response>"
        )
        handler, _ = answering(envelope)
        with client(handler) as c, pytest.raises(EIDRAuthorizationError):
            c.system_readonly(on=True)

    def test_a_5xx_is_uncertain_and_not_retried(self) -> None:
        handler, seen = answering("boom", status=503)
        with client(handler, retries=3) as c, pytest.raises(EIDRUncertainWriteError):
            c.system_reset()
        assert len(seen) == 1

    def test_refused_against_a_registry_configured_read_only(self) -> None:
        handler, seen = answering(body("system_reset.xml"))
        with client(handler, writable=False) as c, pytest.raises(EIDRReadOnlyRegistryError):
            c.system_mirror(on=True)
        assert seen == []


# ── PUT /admin/pending ─────────────────────────────────────────────────────


class TestForceTokenStatus:
    def test_sends_one_text_xml_put_and_returns_the_acknowledgement(self) -> None:
        handler, seen = answering(body("admin_pending_success.xml"))
        with client(handler) as c:
            ack = c.force_token_status(f" {TOKEN} ")
        assert isinstance(ack, PendingAcknowledgement)
        assert (ack.token, ack.status, ack.acknowledgement) == (TOKEN, "rejected", "success")
        assert ack.raw_body == body("admin_pending_success.xml")
        assert len(seen) == 1
        req = seen[0]
        assert req.method == "PUT"
        assert req.url.path == "/EIDR/admin/pending"
        assert req.headers["Content-Type"] == "text/xml"
        assert req.headers["Authorization"].startswith("Eidr ")
        assert req.content == (
            b'<Message xmlns="http://www.eidr.org/schema">'
            b"<Token>" + TOKEN.encode() + b"</Token><Status>rejected</Status></Message>"
        )

    def test_accepts_a_token_object_and_any_case_of_rejected(self) -> None:
        handler, seen = answering(body("admin_pending_success.xml"))
        with client(handler) as c:
            ack = c.force_token_status(Token(TOKEN), "Rejected")
        assert ack.token == TOKEN and ack.status == "rejected"
        assert b"<Status>rejected</Status>" in seen[0].content

    def test_invalid_raises(self) -> None:
        handler, _ = answering(body("admin_pending_invalid.xml"))
        with client(handler) as c, pytest.raises(EIDRRegistryError) as ei:
            c.force_token_status(TOKEN)
        assert ei.value.type == "invalid"
        assert "already finished" in str(ei.value)

    @pytest.mark.parametrize("status", ["success", "pending", "", "rejected; drop"])
    def test_other_statuses_are_refused_before_sending(self, status: str) -> None:
        handler, seen = answering(body("admin_pending_success.xml"))
        with client(handler) as c, pytest.raises(ValueError, match="allowed: rejected"):
            c.force_token_status(TOKEN, status)
        assert seen == []

    @pytest.mark.parametrize(
        ("token", "message"),
        [
            ("", "must be non-empty"),
            ("  ", "must be non-empty"),
            ("12a4", "digits only"),
            ("1</Token><Token>2", "digits only"),
        ],
    )
    def test_a_token_that_is_not_digits_is_refused_before_sending(
        self, token: str, message: str
    ) -> None:
        handler, seen = answering(body("admin_pending_success.xml"))
        with client(handler) as c, pytest.raises(ValueError, match=message):
            c.force_token_status(token)
        assert seen == []

    def test_an_error_envelope_raises_the_typed_error(self) -> None:
        envelope = (
            '<Response xmlns="http://www.eidr.org/schema"><Status><Code>5</Code>'
            "<Type>authorization error</Type></Status></Response>"
        )
        handler, _ = answering(envelope)
        with client(handler) as c, pytest.raises(EIDRAuthorizationError):
            c.force_token_status(TOKEN)

    def test_an_unexpected_body_is_a_protocol_error(self) -> None:
        handler, _ = answering('<Other xmlns="http://www.eidr.org/schema"/>')
        with client(handler) as c, pytest.raises(EIDRProtocolError, match="Acknowledgement"):
            c.force_token_status(TOKEN)

    def test_never_retried(self) -> None:
        handler, seen = answering("boom", status=502)
        with client(handler, retries=3) as c, pytest.raises(EIDRUncertainWriteError):
            c.force_token_status(TOKEN)
        assert len(seen) == 1

    def test_a_failed_connection_is_not_uncertain_and_not_retried(self) -> None:
        calls: list[int] = []

        def refuse(request: httpx.Request) -> httpx.Response:
            calls.append(1)
            raise httpx.ConnectError("refused", request=request)

        with client(refuse, retries=3) as c, pytest.raises(EIDRTransportError) as ei:
            c.force_token_status(TOKEN)
        assert not isinstance(ei.value, EIDRUncertainWriteError)
        assert len(calls) == 1

    def test_a_timeout_is_uncertain(self) -> None:
        def slow(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        with client(slow) as c, pytest.raises(EIDRUncertainWriteError):
            c.force_token_status(TOKEN)

    def test_refused_against_a_registry_configured_read_only(self) -> None:
        handler, seen = answering(body("admin_pending_success.xml"))
        with client(handler, writable=False) as c, pytest.raises(EIDRReadOnlyRegistryError):
            c.force_token_status(TOKEN)
        assert seen == []


# ── async parity ───────────────────────────────────────────────────────────


class TestAsync:
    def test_the_four_calls(self) -> None:
        bodies = {
            "/EIDR/system/reset": body("system_reset.xml"),
            "/EIDR/system/mirror/off": body("system_mirror_off.xml"),
            "/EIDR/system/readonly/on": body("system_readonly_on.xml"),
            "/EIDR/admin/pending": body("admin_pending_success.xml"),
        }
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, text=bodies[request.url.path])

        async def run() -> tuple[SystemStatus, SystemStatus, SystemStatus, PendingAcknowledgement]:
            async with async_client(handler) as c:
                return (
                    await c.system_reset(),
                    await c.system_mirror(on=False),
                    await c.system_readonly(on=True),
                    await c.force_token_status(TOKEN),
                )

        reset, mirror, readonly, ack = asyncio.run(run())
        assert reset.healthy
        assert not mirror.is_mirroring
        assert readonly.is_read_only
        assert ack.acknowledgement == "success"
        assert [r.method for r in seen] == ["POST", "POST", "POST", "PUT"]
        assert seen[3].headers["Content-Type"] == "text/xml"

    def test_async_invalid_raises(self) -> None:
        handler, _ = answering(body("admin_pending_invalid.xml"))

        async def run() -> None:
            async with async_client(handler) as c:
                await c.force_token_status(TOKEN)

        with pytest.raises(EIDRRegistryError):
            asyncio.run(run())

    def test_async_state_mismatch_raises(self) -> None:
        handler, _ = answering(body("system_readonly_on.xml"))

        async def run() -> None:
            async with async_client(handler) as c:
                await c.system_readonly(on=False)

        with pytest.raises(EIDRRegistryError):
            asyncio.run(run())
