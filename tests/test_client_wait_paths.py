"""What a write's ``wait_timeout`` and ``Token.wait`` return, in both clients.

FCR AR-02: the resolved-wait branch of ``_submit_write`` looked for a
record body in the status lookup, which is always a ``<Response>``
envelope, so ``register(..., wait_timeout=...)`` never returned the
documented record. Now a SUCCESS inside the window resolves the
operation's ``<ID>``. The resolved status body is the sandbox2 capture
``tests/fixtures/status_by_token.xml``.

FCR AR-12: ``wait`` now polls once more at the deadline instead of
spending the last interval asleep.

FCR AR-06: ``AsyncToken.result_id`` requires SUCCESS, as ``Token.result_id``
always did.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eidr.client import AsyncClient, AsyncToken, Client, Token, TokenStatus
from eidr.client._http import TransportConfig
from eidr.client._response import parse_response
from eidr.credentials import Credentials
from eidr.models.content import ContentRecord
from eidr.registries import Registry

FIXTURES = Path(__file__).parent / "fixtures"
REGISTRY = Registry(
    name="TEST",
    url="https://test.example/EIDR",
    writable=True,
    description="Test registry",
)
CREDS = Credentials(user_id="10.5238/testuser", party_id="10.5237/FFDA-9947", password="testpw")
NS = 'xmlns="http://www.eidr.org/schema"'

# The captured resolved status lookup: token 1788808823320002740, ID below.
RESOLVED_STATUS = (FIXTURES / "status_by_token.xml").read_text(encoding="utf-8")
TOKEN = "1788808823320002740"
NEW_ID = "10.5240/755B-D67E-60E5-98A1-86F7-C"
SUBMITTED = (
    f"<Response {NS}><Status><Code>0</Code><Type>success</Type></Status>"
    f"<RequestStatus><Token>{TOKEN}</Token></RequestStatus></Response>"
)
# The same capture with the operation's verdict changed to rejected.
REJECTED_STATUS = RESOLVED_STATUS.replace(
    "<OperationStatus><Token>1788808823320002740</Token>"
    "<Status><Code>0</Code><Type>success</Type></Status>",
    "<OperationStatus><Token>1788808823320002740</Token>"
    "<Status><Code>6</Code><Type>rejected</Type></Status>",
)
PENDING_STATUS = RESOLVED_STATUS.replace(
    "<Status><Code>0</Code><Type>success</Type></Status><ID>",
    "<Status><Code>2</Code><Type>pending</Type></Status><ID>",
)
RECORD = (
    f"<FullMetadata {NS}><BaseObjectData><ID>{NEW_ID}</ID>"
    "<StructuralType>Abstraction</StructuralType><Mode>AudioVisual</Mode>"
    "<ReferentType>Movie</ReferentType><ResourceName>Test Movie</ResourceName>"
    "<OriginalLanguage>en</OriginalLanguage><Status>valid</Status>"
    "<Administrators><Registrant>10.5237/FFDA-9947</Registrant></Administrators>"
    "</BaseObjectData></FullMetadata>"
)

Handler = Callable[[httpx.Request], httpx.Response]


def _record() -> ContentRecord:
    return ContentRecord.from_xml(RECORD.replace(f"<ID>{NEW_ID}</ID>", "").encode())


class FakeRegistry:
    """Scripted registry: POST submits, status lookups answer ``status``."""

    def __init__(self, status: str, *later: str) -> None:
        # Status lookups answer ``status`` first, then each of ``later``
        # in turn, repeating the last.
        self.statuses = [status, *later]
        self.urls: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.urls.append(f"{request.method} {url}")
        if url.endswith("/register/"):
            return httpx.Response(200, text=SUBMITTED)
        if "/status/token/" in url:
            text = self.statuses[0] if len(self.statuses) == 1 else self.statuses.pop(0)
            return httpx.Response(200, text=text)
        if "/object/" in url:
            return httpx.Response(200, text=RECORD)
        raise AssertionError(f"unexpected request {request.method} {url}")


def _sync(handler: Handler) -> Client:
    return Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _async(handler: Handler) -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _run_sync(reg: FakeRegistry, method: str) -> object:
    with _sync(reg) as client:
        if method == "register":
            return client.register(_record(), immediate=False, wait_timeout=5)
        if method == "modify":
            return client.modify(
                ContentRecord.from_xml(RECORD.encode()), immediate=False, wait_timeout=5
            )
        return client.delete(NEW_ID, wait_timeout=5)


def _run_async(reg: FakeRegistry, method: str) -> object:
    async def go() -> object:
        async with _async(reg) as client:
            if method == "register":
                return await client.register(_record(), immediate=False, wait_timeout=5)
            if method == "modify":
                return await client.modify(
                    ContentRecord.from_xml(RECORD.encode()), immediate=False, wait_timeout=5
                )
            return await client.delete(NEW_ID, wait_timeout=5)

    return asyncio.run(go())


RUNNERS = [pytest.param(_run_sync, id="sync"), pytest.param(_run_async, id="async")]


class TestResolvedWait:
    @pytest.mark.parametrize("run", RUNNERS)
    @pytest.mark.parametrize("method", ["register", "modify"])
    def test_success_in_window_returns_the_record(
        self, run: Callable[[FakeRegistry, str], object], method: str
    ) -> None:
        reg = FakeRegistry(RESOLVED_STATUS)
        result = run(reg, method)
        assert isinstance(result, ContentRecord)
        assert str(result.id) == NEW_ID
        assert any("/object/" in u for u in reg.urls)

    @pytest.mark.parametrize("run", RUNNERS)
    def test_failure_in_window_returns_a_terminal_token(
        self, run: Callable[[FakeRegistry, str], object]
    ) -> None:
        reg = FakeRegistry(REJECTED_STATUS)
        result = run(reg, "register")
        assert isinstance(result, (Token, AsyncToken))
        assert result.status is TokenStatus.FAILURE
        assert not any("/object/" in u for u in reg.urls)

    @pytest.mark.parametrize("run", RUNNERS)
    def test_delete_keeps_its_token(self, run: Callable[[FakeRegistry, str], object]) -> None:
        """Only register/modify promise a record; delete does not resolve."""
        reg = FakeRegistry(RESOLVED_STATUS)
        result = run(reg, "delete")
        assert isinstance(result, (Token, AsyncToken))
        assert result.status is TokenStatus.SUCCESS
        assert not any("/object/" in u for u in reg.urls)


class TestResultIdNeedsSuccess:
    """Token and AsyncToken agree on result_id for every verdict."""

    @pytest.mark.parametrize(
        ("status", "body", "expected"),
        [
            (TokenStatus.SUCCESS, RESOLVED_STATUS, NEW_ID),
            (TokenStatus.FAILURE, RESOLVED_STATUS, None),
            (TokenStatus.PENDING, RESOLVED_STATUS, None),
        ],
    )
    def test_sync_and_async_agree(
        self, status: TokenStatus, body: str, expected: str | None
    ) -> None:
        parsed = parse_response(body, operation="status_lookup")
        sync_tok = Token(value=TOKEN, status=status, last_response=parsed)
        async_tok = AsyncToken(value=TOKEN, status=status, last_response=parsed)
        assert sync_tok.result_id() == expected
        assert async_tok.result_id() == expected


class TestWaitPollsAtTheDeadline:
    """A timeout shorter than the backoff still buys a second poll."""

    def test_sync(self) -> None:
        reg = FakeRegistry(PENDING_STATUS)
        with _sync(reg) as client:
            tok = Token(value=TOKEN, _client=client)
            with pytest.raises(Exception, match="still pending"):
                tok.wait(timeout=0.05, initial_delay=0.5)
        assert sum("/status/token/" in u for u in reg.urls) == 2

    def test_async(self) -> None:
        reg = FakeRegistry(PENDING_STATUS)

        async def go() -> None:
            async with _async(reg) as client:
                tok = AsyncToken(value=TOKEN, _client=client)
                with pytest.raises(Exception, match="still pending"):
                    await tok.wait(timeout=0.05, initial_delay=0.5)

        asyncio.run(go())
        assert sum("/status/token/" in u for u in reg.urls) == 2

    def test_resolution_at_the_deadline_is_returned(self) -> None:
        """The deadline poll's verdict counts, not a timeout."""
        reg = FakeRegistry(PENDING_STATUS, RESOLVED_STATUS)
        with _sync(reg) as client:
            tok = Token(value=TOKEN, _client=client)
            assert tok.wait(timeout=0.05, initial_delay=0.5) is TokenStatus.SUCCESS

    def test_sync_early_waking_sleep_still_polls_twice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A sleep that returns before the deadline (a coarse clock, as on
        Windows) must not buy a third poll: the deadline poll is the last.
        CI caught this on Windows 3.11 and 3.12, 2026-12-04."""
        import eidr.client._token as token_mod

        monkeypatch.setattr(token_mod.time, "sleep", lambda _s: None)
        reg = FakeRegistry(PENDING_STATUS)
        with _sync(reg) as client:
            tok = Token(value=TOKEN, _client=client)
            with pytest.raises(Exception, match="still pending"):
                tok.wait(timeout=5.0, initial_delay=10.0)
        assert sum("/status/token/" in u for u in reg.urls) == 2

    def test_async_early_waking_sleep_still_polls_twice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import eidr.client._async_token as async_token_mod

        async def no_sleep(_s: float) -> None:
            return None

        monkeypatch.setattr(async_token_mod.asyncio, "sleep", no_sleep)
        reg = FakeRegistry(PENDING_STATUS)

        async def go() -> None:
            async with _async(reg) as client:
                tok = AsyncToken(value=TOKEN, _client=client)
                with pytest.raises(Exception, match="still pending"):
                    await tok.wait(timeout=5.0, initial_delay=10.0)

        asyncio.run(go())
        assert sum("/status/token/" in u for u in reg.urls) == 2
