"""Client and AsyncClient reach the same verdict on the same response (FCR AA-01 b).

The write-verdict branching (operation-level status, duplicate, token,
ID-in-Details, bare acknowledgement) is written twice, once per client.
A per-client test cannot catch the two drifting apart; only running both
through the same scripted registry and comparing can. Every response
shape below is one the existing write tests already use, each traced to
a sandbox2 observation in those tests' docstrings.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from eidr.client import AsyncClient, AsyncToken, Client, Token
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRError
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
XNS = 'xmlns="http://www.eidr.org/schema"'
MATCHED = "10.5240/7791-8534-2C23-9030-8610-5"
RECORD_ID = "10.5240/0000-02ED-1DCE-6AAF-99F7-M"
RECORD = (
    f"<FullMetadata {XNS}><BaseObjectData><ID>{RECORD_ID}</ID>"
    "<StructuralType>Abstraction</StructuralType><Mode>AudioVisual</Mode>"
    "<ReferentType>Movie</ReferentType><ResourceName>Test Movie</ResourceName>"
    "<OriginalLanguage>en</OriginalLanguage><Status>valid</Status>"
    "<Administrators><Registrant>10.5237/FFDA-9947</Registrant></Administrators>"
    "</BaseObjectData></FullMetadata>"
)
OK = "<Status><Code>0</Code><Type>success</Type></Status>"

#: POST bodies, one per verdict branch of _submit_write.
POST_BODIES = {
    "token": (
        f"<Response {XNS}>{OK}<RequestStatus><Token>1788808823320002740</Token>"
        "</RequestStatus></Response>"
    ),
    "details_id": (
        f"<Response {XNS}><Status><Code>0</Code><Type>success</Type>"
        f"<Details>{MATCHED}</Details></Status></Response>"
    ),
    "details_id_nested": (
        f"<Response {XNS}><OperationResult><Status><Code>0</Code><Type>success</Type>"
        f"<Details>{MATCHED}</Details></Status></OperationResult></Response>"
    ),
    "duplicate_inline": (
        f"<Response {XNS}>{OK}<RequestStatus><Token>1777250952014000067</Token>"
        "</RequestStatus><RequestStatusResults><CurrentSize>1</CurrentSize>"
        "<TotalMatches>1</TotalMatches><OperationStatus><Token>1777250952014000067</Token>"
        f'{OK}<Duplicate score="95" lowThreshold="60" highThreshold="90">'
        f"<ID>{MATCHED}</ID></Duplicate></OperationStatus></RequestStatusResults></Response>"
    ),
    "operation_rejected": (
        f"<Response {XNS}>{OK}<RequestStatus><Token>1777249423649000061</Token>"
        "</RequestStatus><RequestStatusResults><CurrentSize>1</CurrentSize>"
        "<TotalMatches>1</TotalMatches><OperationStatus><Token>1777249423649000061</Token>"
        "<Status><Code>4</Code><Type>validation error</Type>"
        "<Details>Registrant must match the Party ID</Details></Status>"
        "</OperationStatus></RequestStatusResults></Response>"
    ),
    "request_rejected": (
        f"<Response {XNS}><Status><Code>3</Code><Type>invalid request</Type></Status></Response>"
    ),
    "bare_success": f"<Response {XNS}>{OK}</Response>",
    "inline_record": RECORD,
}
STATUS_BODY = (FIXTURES / "status_by_token.xml").read_text(encoding="utf-8")


def _handler(post_body: str, log: list[str]) -> Callable[[httpx.Request], httpx.Response]:
    def handle(request: httpx.Request) -> httpx.Response:
        log.append(f"{request.method} {request.url.path}")
        if request.method == "POST":
            return httpx.Response(200, text=post_body)
        if "/status/token/" in str(request.url):
            return httpx.Response(200, text=STATUS_BODY)
        return httpx.Response(200, text=RECORD)

    return handle


def _record() -> ContentRecord:
    return ContentRecord.from_xml(RECORD.encode())


def _outcome(result: object) -> tuple[object, ...]:
    """A comparable summary of what a write returned."""
    if isinstance(result, ContentRecord):
        return ("record", str(result.id))
    if isinstance(result, (Token, AsyncToken)):
        return ("token", result.value, result.status)
    return ("value", result)


CALLS = ["register", "register_wait", "register_immediate", "match", "modify", "delete", "promote"]


def _sync_call(client: Client, call: str) -> object:
    if call == "register":
        return client.register(_record())
    if call == "register_wait":
        return client.register(_record(), wait_timeout=1)
    if call == "register_immediate":
        return client.register(_record(), immediate=True)
    if call == "match":
        return client.match(_record())
    if call == "modify":
        return client.modify(_record())
    if call == "delete":
        return client.delete(RECORD_ID)
    return client.promote(RECORD_ID)


async def _async_call(client: AsyncClient, call: str) -> object:
    if call == "register":
        return await client.register(_record())
    if call == "register_wait":
        return await client.register(_record(), wait_timeout=1)
    if call == "register_immediate":
        return await client.register(_record(), immediate=True)
    if call == "match":
        return await client.match(_record())
    if call == "modify":
        return await client.modify(_record())
    if call == "delete":
        return await client.delete(RECORD_ID)
    return await client.promote(RECORD_ID)


def _run_sync(post_body: str, call: str) -> tuple[tuple[object, ...], list[str]]:
    log: list[str] = []
    config = TransportConfig(
        max_retries=0, httpx_transport=httpx.MockTransport(_handler(post_body, log))
    )
    try:
        with Client(REGISTRY, CREDS, transport_config=config) as client:
            outcome = _outcome(_sync_call(client, call))
    except EIDRError as exc:
        # The exception type is the verdict; the two clients word some
        # messages differently, which no caller should branch on.
        outcome = ("raise", type(exc).__name__)
    return outcome, log


def _run_async(post_body: str, call: str) -> tuple[tuple[object, ...], list[str]]:
    log: list[str] = []
    config = TransportConfig(
        max_retries=0, async_httpx_transport=httpx.MockTransport(_handler(post_body, log))
    )

    async def go() -> tuple[object, ...]:
        async with AsyncClient(REGISTRY, CREDS, transport_config=config) as client:
            return _outcome(await _async_call(client, call))

    try:
        outcome = asyncio.run(go())
    except EIDRError as exc:
        outcome = ("raise", type(exc).__name__)
    return outcome, log


@pytest.mark.parametrize("call", CALLS)
@pytest.mark.parametrize("shape", sorted(POST_BODIES))
def test_same_response_same_verdict(shape: str, call: str) -> None:
    sync_outcome, sync_requests = _run_sync(POST_BODIES[shape], call)
    async_outcome, async_requests = _run_async(POST_BODIES[shape], call)
    assert sync_outcome == async_outcome
    assert sync_requests == async_requests


def test_the_table_reaches_every_branch() -> None:
    """Guard the guard: the shapes really produce distinct verdicts."""
    seen = {_run_sync(POST_BODIES[shape], "register")[0][0] for shape in POST_BODIES}
    assert seen == {"record", "token", "raise"}
