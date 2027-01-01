"""Batch (multi-operation) writes — the 1.2.0 surface for the command-line tools.

Test cases T1–T13 of the batch proposal (2026-09-08). Wire facts come
from ``api.xsd`` and the sandbox2 probe of 2026-09-07; every response
body below is either captured verbatim or assembled from captured
fragments with the ``<Token>`` every real ``<OperationStatus>`` carries.
Nothing here touches the network.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from eidr.client import (
    AsyncBatchToken,
    AsyncClient,
    BatchPoll,
    BatchStatus,
    BatchToken,
    Client,
    DedupeMode,
    RelationshipType,
    TokenStatus,
)
from eidr.client._envelope import MAX_BATCH_OPERATIONS
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import (
    EIDRError,
    EIDRProtocolError,
    EIDRSDKPolicyError,
    EIDRTimeoutError,
)
from eidr.models.content import ContentRecord
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/FFDA-9947", password="p")
SUPER = Credentials(user_id="10.5238/su", party_id="10.5237/superparty", password="p")
NS = 'xmlns="http://www.eidr.org/schema" xmlns:md="http://www.movielabs.com/schema/md/v2.8/md"'
XNS = 'xmlns="http://www.eidr.org/schema" version="2.7.1"'

BATCH_TOKEN = "1788808825910002744"
ID_A = "10.5240/0000-02ED-1DCE-6AAF-99F7-M"
ID_B = "10.5240/7791-8534-2C23-9030-8610-5"
ID_C = "10.5240/C093-2E28-D96C-96D6-2D3D-2"

Handler = Callable[[httpx.Request], httpx.Response]


def make_client(handler: Handler, *, creds: Credentials = CREDS, gate: bool = True) -> Client:
    return Client(
        REGISTRY,
        creds,
        enforce_superparty_gate=gate,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def make_async_client(handler: Handler) -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


def _record(name: str = "Test Movie") -> ContentRecord:
    return ContentRecord.from_xml(
        (
            f"<FullMetadata {NS}><BaseObjectData>"
            "<StructuralType>Abstraction</StructuralType><Mode>AudioVisual</Mode>"
            f"<ReferentType>Movie</ReferentType><ResourceName>{name}</ResourceName>"
            "<OriginalLanguage>en</OriginalLanguage><Status>valid</Status>"
            "<Administrators><Registrant>10.5237/FFDA-9947</Registrant></Administrators>"
            "</BaseObjectData></FullMetadata>"
        ).encode()
    )


# ── captured / assembled bodies ─────────────────────────────────────────────

# Submission response of an async write (sandbox2, 2026-09-07): batch received.
BATCH_RECEIVED = (
    f"<Response {XNS}>"
    "<Status><Code>0</Code><Type>success</Type></Status>"
    f"<RequestStatus><Token>{BATCH_TOKEN}</Token></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<BatchStatus><Code>1</Code><Type>batch received</Type></BatchStatus>"
    "</RequestStatusResults></Response>"
)


def _op(token: str, code: int, op_type: str, *extra: str) -> str:
    return (
        f"<OperationStatus><Token>{token}</Token>"
        f"<Status><Code>{code}</Code><Type>{op_type}</Type></Status>{''.join(extra)}"
        "</OperationStatus>"
    )


def _batch_lookup(
    batch_code: int, batch_type: str, ops: list[str], *, total: int | None = None
) -> str:
    n = len(ops) if total is None else total
    return (
        f"<Response {XNS}>"
        "<Status><Code>0</Code><Type>success</Type></Status>"
        f"<RequestStatus><Token>{BATCH_TOKEN}</Token>"
        "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
        f"<RequestStatusResults><CurrentSize>{len(ops)}</CurrentSize><TotalMatches>{n}</TotalMatches>"
        f"<BatchStatus><Code>{batch_code}</Code><Type>{batch_type}</Type></BatchStatus>"
        f"{''.join(ops)}"
        "</RequestStatusResults></Response>"
    )


def _op_lookup(token: str, code: int, op_type: str, *extra: str) -> str:
    """Status lookup of ONE operation token: full details."""
    return (
        f"<Response {XNS}>"
        "<Status><Code>0</Code><Type>success</Type></Status>"
        f"<RequestStatus><Token>{token}</Token>"
        "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
        "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
        f"{_op(token, code, op_type, *extra)}"
        "</RequestStatusResults></Response>"
    )


INVALID_REQUEST = (
    f"<Response {XNS}><Status><Code>3</Code><Type>invalid request</Type></Status></Response>"
)


class FakeRegistry:
    """A scripted fake registry: routes by URL, records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.submit_body = BATCH_RECEIVED
        self.batch_pages: list[str] = [BATCH_RECEIVED]  # successive batch lookups
        self.batch_extra_pages: dict[int, str] = {}  # pageNumber -> body
        self.op_bodies: dict[str, str] = {}
        self.cancel_body = (
            f"<Response {XNS}><Status><Code>0</Code><Type>success</Type></Status>"
            "<TokenCancellationResults><CancelledTokenCount>1</CancelledTokenCount>"
            f"<CancelledToken>{BATCH_TOKEN}</CancelledToken></TokenCancellationResults></Response>"
        )
        self._batch_calls = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.endswith("/register/"):
            return httpx.Response(200, text=self.submit_body)
        if "/status/token/" in url:
            token = url.split("/status/token/")[1].split("?")[0]
            page = int(url.split("pageNumber=")[1].split("&")[0])
            if token == BATCH_TOKEN:
                if page > 1:
                    return httpx.Response(200, text=self.batch_extra_pages[page])
                body = self.batch_pages[min(self._batch_calls, len(self.batch_pages) - 1)]
                self._batch_calls += 1
                return httpx.Response(200, text=body)
            return httpx.Response(200, text=self.op_bodies[token])
        if url.endswith("/status/"):
            return httpx.Response(200, text=self.cancel_body)
        raise AssertionError(f"unexpected request {request.method} {url}")

    @property
    def submit_request(self) -> httpx.Request:
        return next(r for r in self.requests if str(r.url).endswith("/register/"))


# ── T1: golden envelope ──────────────────────────────────────────────────────


class TestEnvelope:
    def test_two_creates_with_tokens_and_dedupe_mode(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client:
            tok = client.register_batch(
                [_record("A"), _record("B")],
                dedupe_mode=DedupeMode.MANUAL,
                request_token="RT0",
                operation_tokens=["OT0", "OT1"],
            )
        req = reg.submit_request
        assert req.headers["Immediate-Response"] == "false"
        body = req.content.decode("utf-8")
        assert 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" userToken="RT0">' in body
        assert body.count("<Operation ") == 2
        assert (
            '<Operation userToken="OT0" dedupMode="manual"><Create type="CreateBasic"><Basic'
            in body
        )
        assert (
            '<Operation userToken="OT1" dedupMode="manual"><Create type="CreateBasic"><Basic'
            in body
        )
        assert "<ResourceName>A</ResourceName>" in body and "<ResourceName>B</ResourceName>" in body
        assert isinstance(tok, BatchToken)
        assert tok.value == BATCH_TOKEN
        assert tok.request_token == "RT0"
        assert tok.operation_tokens_user == ["OT0", "OT1"]
        assert tok.operation_count == 2
        assert tok.status is TokenStatus.PENDING

    def test_per_operation_dedupe_modes(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client:
            client.register_batch([_record(), _record()], dedupe_mode=[None, DedupeMode.MANUAL])
        body = reg.submit_request.content.decode("utf-8")
        assert "<Operation><Create" in body
        assert '<Operation dedupMode="manual"><Create' in body

    def test_delete_promote_alias_relationship_shapes(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client:
            client.delete_batch([ID_A, ID_B])
            client.promote_batch([ID_A])
            client.alias_batch([(ID_A, ID_B)])
            client.add_relationship_batch(
                [(ID_A, RelationshipType.PROMOTIONAL, "<PromotionInfo/>")]
            )
            client.remove_relationship_batch(
                [(ID_A, RelationshipType.PROMOTIONAL), (ID_B, RelationshipType.PACKAGING, ID_C)]
            )
            client.replace_relationship_batch(
                [(ID_A, RelationshipType.PROMOTIONAL, "<PromotionInfo/>")]
            )
        bodies = [r.content.decode("utf-8") for r in reg.requests]
        assert f"<Operation><Delete><ID>{ID_A}</ID></Delete></Operation>" in bodies[0]
        assert f"<Operation><Delete><ID>{ID_B}</ID></Delete></Operation>" in bodies[0]
        assert f"<Promote><ID>{ID_A}</ID></Promote>" in bodies[1]
        assert f"<Alias><ID>{ID_A}</ID><TargetID>{ID_B}</TargetID></Alias>" in bodies[2]
        assert (
            f'<AddRelationship type="PromotionalRelationship"><ID>{ID_A}</ID><PromotionInfo/>'
            in bodies[3]
        )
        assert (
            f'<RemoveRelationship type="PromotionalRelationship"><ID>{ID_A}</ID></Remove'
            in bodies[4]
        )
        assert (
            f'<RemoveRelationship type="PackagingRelationship"><ID>{ID_B}</ID>'
            f"<TargetID>{ID_C}</TargetID></RemoveRelationship>" in bodies[4]
        )
        assert '<ReplaceRelationship type="PromotionalRelationship">' in bodies[5]
        assert all(r.headers["Immediate-Response"] == "false" for r in reg.requests)

    def test_submit_batch_escape_hatch(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client:
            client.submit_batch(
                [f"<Delete><ID>{ID_A}</ID></Delete>", f"<Delete><ID>{ID_B}</ID></Delete>"],
                dedupe_modes=[None, DedupeMode.MANUAL],
                request_token="RT1",
            )
        body = reg.submit_request.content.decode("utf-8")
        assert 'userToken="RT1">' in body
        assert f'<Operation dedupMode="manual"><Delete><ID>{ID_B}</ID>' in body

    def test_modify_batch_requires_ids(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client, pytest.raises(ValueError, match="no id"):
            client.modify_batch([_record()])
        assert reg.requests == []


# ── T2–T4: client-side rules ─────────────────────────────────────────────────


class TestClientSideRules:
    def test_over_100_operations_refused_before_any_request(self) -> None:  # T2
        reg = FakeRegistry()
        with make_client(reg) as client:
            with pytest.raises(ValueError, match=str(MAX_BATCH_OPERATIONS)):
                client.delete_batch([ID_A] * 101)
            with pytest.raises(ValueError, match="at least one operation"):
                client.delete_batch([])
        assert reg.requests == []

    @pytest.mark.parametrize(
        ("tokens", "message"),
        [
            (["1788808825910002744", "b"], "must not be 19 characters"),
            (["has space", "b"], "must not contain whitespace"),
            (["dup", "dup"], "Duplicate user token"),
            (["only-one"], "one entry per operation"),
        ],
        ids=["19-chars", "whitespace", "duplicate", "length"],
    )
    def test_bad_operation_tokens_refused(self, tokens: list[str], message: str) -> None:  # T3
        reg = FakeRegistry()
        with make_client(reg) as client, pytest.raises(ValueError, match=message):
            client.delete_batch([ID_A, ID_B], operation_tokens=tokens)
        assert reg.requests == []

    def test_request_token_equal_to_an_operation_token_refused(self) -> None:
        reg = FakeRegistry()
        with make_client(reg) as client, pytest.raises(ValueError, match="Duplicate"):
            client.delete_batch([ID_A], request_token="same", operation_tokens=["same"])

    def test_accept_needs_superparty(self) -> None:  # T4
        reg = FakeRegistry()
        with make_client(reg) as client, pytest.raises(EIDRSDKPolicyError) as ei:
            client.register_batch([_record()], dedupe_mode=DedupeMode.ACCEPT)
        assert ei.value.policy == "superparty_required"
        assert reg.requests == []

        with make_client(reg, creds=SUPER) as client:
            client.register_batch([_record()], dedupe_mode=DedupeMode.REVIEW)
        assert 'dedupMode="review"' in reg.submit_request.content.decode("utf-8")

    def test_gate_bypass_sends_accept(self) -> None:
        reg = FakeRegistry()
        with make_client(reg, gate=False) as client:
            client.register_batch([_record()], dedupe_mode=DedupeMode.ACCEPT)
        assert 'dedupMode="accept"' in reg.submit_request.content.decode("utf-8")

    def test_registry_rejection_of_the_whole_batch(self) -> None:  # T5
        reg = FakeRegistry()
        reg.submit_body = INVALID_REQUEST
        with make_client(reg) as client, pytest.raises(EIDRProtocolError) as ei:
            client.submit_batch(
                [f"<Delete><ID>{ID_A}</ID></Delete>", f"<Promote><ID>{ID_B}</ID></Promote>"]
            )
        assert "invalid request" in str(ei.value)


# ── T6–T10: polling ──────────────────────────────────────────────────────────

OPS_PENDING = [
    _op("1788808825910002745", 2, "pending"),
    _op("1788808825910002746", 2, "pending"),
    _op("1788808825910002747", 0, "success", f"<ID>{ID_C}</ID>"),
]
OPS_DONE = [
    _op("1788808825910002745", 0, "success", f"<ID>{ID_A}</ID>"),
    _op(
        "1788808825910002746",
        1,
        "duplicate",
        f'<Duplicate score="100" lowThreshold="55" highThreshold="85"><ID>{ID_B}</ID></Duplicate>',
    ),
    _op("1788808825910002747", 4, "validation error"),
]


# One operation already refused while two are still pending: what the
# registry listed on sandbox2 early in a 100-operation batch (2027-01-01).
OPS_REFUSED_AND_PENDING = [
    _op("1788808825910002745", 2, "pending"),
    _op("1788808825910002746", 2, "pending"),
    _op("1788808825910002747", 4, "validation error"),
]


class TestPolling:
    def test_one_refusal_among_pending_keeps_the_batch_pending(self) -> None:
        # Until 1.5.0 the first refusal made the batch FAILURE, terminal,
        # so wait() returned with operations still pending.
        reg = FakeRegistry()
        reg.batch_pages = [
            _batch_lookup(2, "batch queued", OPS_REFUSED_AND_PENDING),
            _batch_lookup(2, "batch queued", OPS_REFUSED_AND_PENDING),
            _batch_lookup(2, "batch queued", OPS_DONE),
        ]
        with make_client(reg) as client:
            tok = client.register_batch([_record(), _record(), _record()])
            poll = tok.batch_poll()
            assert poll.status is TokenStatus.PENDING
            assert not poll.terminal
            assert len(poll.pending) == 2
            assert tok.wait(timeout=5, initial_delay=0.001, max_delay=0.002) is TokenStatus.FAILURE
        batch = tok.last_batch
        assert batch is not None and batch.pending == []
        lookups = [r for r in reg.requests if "/status/token/" in str(r.url)]
        assert len(lookups) == 3

    def test_async_one_refusal_among_pending_keeps_the_batch_pending(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [
            _batch_lookup(2, "batch queued", OPS_REFUSED_AND_PENDING),
            _batch_lookup(2, "batch queued", OPS_DONE),
        ]

        async def run() -> tuple[TokenStatus, int]:
            async with make_async_client(reg) as client:
                tok = await client.register_batch([_record(), _record(), _record()])
                status = await tok.wait(timeout=5, initial_delay=0.001, max_delay=0.002)
                assert tok.last_batch is not None
                return status, len(tok.last_batch.pending)

        assert asyncio.run(run()) == (TokenStatus.FAILURE, 0)

    def test_batch_is_pending_until_every_submitted_operation_is_listed(self) -> None:
        # Never seen on the wire; a precaution matching _absorb(), which
        # caches the operation tokens only once every operation is listed.
        reg = FakeRegistry()
        reg.batch_pages = [
            _batch_lookup(2, "batch queued", OPS_DONE[:2]),
            _batch_lookup(2, "batch queued", OPS_DONE),
        ]
        with make_client(reg) as client:
            tok = client.register_batch([_record(), _record(), _record()])
            assert tok.poll() is TokenStatus.PENDING
            assert tok.poll() is TokenStatus.FAILURE

    def test_rebuilt_token_goes_by_the_listed_operations(self) -> None:
        # A token rebuilt from its string does not know how many operations
        # were sent, so the listed ones are all it can go by.
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE[:2])]
        with make_client(reg) as client:
            tok = BatchToken(value=BATCH_TOKEN)
            tok.attach(client)
            assert tok.operation_count == 0
            assert tok.poll() is TokenStatus.SUCCESS

    def test_received_batch_polls_pending_with_no_operations(self) -> None:  # T6
        reg = FakeRegistry()
        with make_client(reg) as client:
            tok = client.register_batch([_record()])
            assert tok.value == BATCH_TOKEN
            assert tok.poll() is TokenStatus.PENDING
            assert tok.last_batch is not None
            assert tok.last_batch.batch_status is BatchStatus.RECEIVED
            assert tok.last_batch.operations == []
            assert tok.operation_statuses() == []
            with pytest.raises(EIDRTimeoutError):
                tok.wait(timeout=0)

    def test_wait_keeps_polling_and_operation_tokens_are_in_order(self) -> None:  # T7
        reg = FakeRegistry()
        reg.batch_pages = [
            _batch_lookup(2, "batch queued", OPS_PENDING),
            _batch_lookup(2, "batch queued", OPS_PENDING),
            _batch_lookup(2, "batch queued", OPS_DONE),
        ]
        with make_client(reg) as client:
            tok = client.register_batch([_record(), _record(), _record()])
            assert tok.wait(timeout=5, initial_delay=0.001, max_delay=0.002) is TokenStatus.FAILURE
        assert tok.operation_tokens() == [
            "1788808825910002745",
            "1788808825910002746",
            "1788808825910002747",
        ]
        lookups = [r for r in reg.requests if "/status/token/" in str(r.url)]
        assert len(lookups) == 3
        batch = tok.last_batch
        assert batch is not None and batch.batch_status is BatchStatus.QUEUED
        assert [op.terminal for op in batch.operations] == [True, True, True]

    def test_operation_results_carry_details_and_duplicates(self) -> None:  # T8
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE)]
        reg.op_bodies = {
            "1788808825910002745": _op_lookup(
                "1788808825910002745", 0, "success", f"<ID>{ID_A}</ID>"
            ),
            "1788808825910002746": _op_lookup(
                "1788808825910002746",
                1,
                "duplicate",
                f'<Duplicate score="100" lowThreshold="55" highThreshold="85"><ID>{ID_B}</ID>'
                "</Duplicate>",
            ),
            "1788808825910002747": _op_lookup(
                "1788808825910002747",
                4,
                "validation error",
                "<Details>Referent Type must be one of TV, Movie, Short, Web</Details>",
            ).replace(
                "<Type>validation error</Type>",
                "<Type>validation error</Type><DetailsCode>7</DetailsCode>"
                "<Details>Referent Type must be one of TV, Movie, Short, Web</Details>",
            ),
        }
        with make_client(reg) as client:
            tok = client.register_batch(
                [_record(), _record(), _record()], operation_tokens=["a", "b", "c"]
            )
            results = tok.operation_results(timeout=1)
        assert [r.status for r in results] == [
            TokenStatus.SUCCESS,
            TokenStatus.SUCCESS,
            TokenStatus.FAILURE,
        ]
        assert results[0].id == ID_A
        assert results[0].user_token == "a"
        (dup,) = results[1].duplicates
        assert (dup.id, dup.score, dup.low_threshold, dup.high_threshold) == (ID_B, 100, 55, 85)
        assert results[2].details_code == 7
        assert results[2].details is not None and "Referent Type" in results[2].details
        assert results[2].user_token == "c"
        assert all(r.terminal for r in results)

    def test_cancelled_operation_is_terminal_for_the_batch(self) -> None:  # T9
        reg = FakeRegistry()
        reg.batch_pages = [
            _batch_lookup(
                2,
                "batch queued",
                [_op("1788808825910002745", 6, "rejected", "<Details>cancelled</Details>")],
            )
        ]
        with make_client(reg) as client:
            tok = client.register_batch([_record()])
            assert tok.wait(timeout=0) is TokenStatus.FAILURE

    def test_invalid_batch_fails_every_operation(self) -> None:  # T10
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(3, "invalid batch", OPS_PENDING)]
        with make_client(reg) as client:
            tok = client.register_batch([_record(), _record(), _record()])
            assert tok.wait(timeout=0) is TokenStatus.FAILURE
            assert tok.last_batch is not None
            assert tok.last_batch.batch_status is BatchStatus.INVALID
            results = tok.operation_results(timeout=0)
        assert [r.status for r in results] == [TokenStatus.FAILURE] * 3
        # No per-operation lookups were made: the batch never ran.
        assert not any("/status/token/1788808825910002745" in str(r.url) for r in reg.requests)

    def test_invalid_batch_without_operations_yields_one_failure(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(3, "invalid batch", [])]
        with make_client(reg) as client:
            tok = client.register_batch([_record()])
            results = tok.operation_results(timeout=0)
        assert len(results) == 1 and results[0].status is TokenStatus.FAILURE

    def test_batch_poll_returns_the_full_poll(self) -> None:
        """batch_poll() is what python-tools reads (writes.py); FCR AM-11."""
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE)]
        with make_client(reg) as client:
            tok = client.register_batch([_record()] * 3)
            poll = tok.batch_poll()
        assert isinstance(poll, BatchPoll)
        assert poll is tok.last_batch
        assert poll.batch_status is BatchStatus.QUEUED
        assert poll.status is TokenStatus.FAILURE  # one operation failed
        assert poll.terminal and poll.pending == []
        assert len(poll.operation_tokens) == 3

    def test_async_batch_poll_returns_the_full_poll(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_PENDING)]

        async def run() -> BatchPoll:
            async with make_async_client(reg) as client:
                tok = await client.register_batch([_record()] * 3)
                return await tok.batch_poll()

        poll = asyncio.run(run())
        assert poll.status is TokenStatus.PENDING
        assert not poll.terminal
        assert len(poll.pending) == 2 and len(poll.operations) == 3

    def test_full_batch_is_one_get_per_poll(self) -> None:
        """A 100-operation batch is read in one page (FCR AP-03).

        The registry honors pageSize=100 on status lookups (sandbox2
        probe 2026-12-03); at the single-token 25 this cost four GETs on
        every poll of the wait loop.
        """
        reg = FakeRegistry()
        ops = [_op(f"17888088259100{i:05d}", 0, "success") for i in range(100)]
        reg.batch_pages = [_batch_lookup(2, "batch queued", ops)]
        with make_client(reg) as client:
            tok = client.delete_batch([ID_A] * 100)
            assert tok.poll() is TokenStatus.SUCCESS
        urls = [str(r.url) for r in reg.requests if "/status/token/" in str(r.url)]
        assert len(urls) == 1
        assert "pageNumber=1&pageSize=100" in urls[0]
        assert len(tok.operation_tokens()) == 100

    def test_large_batch_pages_through_status_lookups(self) -> None:
        """A registry that caps the page lower is still read to the end.

        Page 1 answers 25 of 30 operations although 100 were asked for;
        TotalMatches says there are more, so poll() fetches page 2.
        """
        reg = FakeRegistry()
        page1 = [_op(f"17888088259100{i:05d}", 0, "success") for i in range(25)]
        page2 = [_op(f"17888088259100{i:05d}", 0, "success") for i in range(25, 30)]
        reg.batch_pages = [_batch_lookup(2, "batch queued", page1, total=30)]
        reg.batch_extra_pages[2] = _batch_lookup(2, "batch queued", page2, total=30).replace(
            "<PageNumber>1</PageNumber>", "<PageNumber>2</PageNumber>"
        )
        with make_client(reg) as client:
            tok = client.delete_batch([ID_A] * 30)
            assert tok.poll() is TokenStatus.SUCCESS
        assert len(tok.operation_tokens()) == 30
        assert tok.operation_tokens()[29] == "1788808825910000029"
        urls = [str(r.url) for r in reg.requests if "/status/token/" in str(r.url)]
        assert any("pageNumber=2&pageSize=100" in u for u in urls)

    def test_empty_page_ends_the_walk_despite_total_matches(self) -> None:
        """An over-reported TotalMatches cannot make poll() loop."""
        reg = FakeRegistry()
        page1 = [_op(f"17888088259100{i:05d}", 0, "success") for i in range(3)]
        reg.batch_pages = [_batch_lookup(2, "batch queued", page1, total=50)]
        reg.batch_extra_pages[2] = _batch_lookup(2, "batch queued", [], total=50)
        with make_client(reg) as client:
            tok = client.delete_batch([ID_A] * 3)
            assert tok.poll() is TokenStatus.SUCCESS
        urls = [str(r.url) for r in reg.requests if "/status/token/" in str(r.url)]
        assert len(urls) == 2

    def test_cancel_posts_the_batch_token(self) -> None:  # T12 (batch side)
        reg = FakeRegistry()
        with make_client(reg) as client:
            tok = client.register_batch([_record()])
            result = tok.cancel()
        assert result.cancelled == [BATCH_TOKEN]
        cancel_req = next(r for r in reg.requests if str(r.url).endswith("/status/"))
        assert (
            f"<TokenCancellationRequest><Token>{BATCH_TOKEN}</Token>" in cancel_req.content.decode()
        )

    def test_to_async_keeps_batch_state(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE)]
        with make_client(reg) as client:
            tok = client.register_batch([_record()] * 3, operation_tokens=["a", "b", "c"])
            tok.poll()

        async def run() -> AsyncBatchToken:
            async with make_async_client(reg) as aclient:
                atok = tok.to_async(aclient)
                assert isinstance(atok, AsyncBatchToken)
                assert atok.operation_tokens_user == ["a", "b", "c"]
                assert await atok.operation_tokens() == tok.operation_tokens()
                return atok

        atok = asyncio.run(run())
        assert atok.status is TokenStatus.FAILURE


# ── T13: async mirror ────────────────────────────────────────────────────────


class TestAsyncBatch:
    def test_async_register_batch_and_results(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE)]
        reg.op_bodies = {
            "1788808825910002745": _op_lookup(
                "1788808825910002745", 0, "success", f"<ID>{ID_A}</ID>"
            ),
            "1788808825910002746": _op_lookup("1788808825910002746", 1, "duplicate"),
            "1788808825910002747": _op_lookup("1788808825910002747", 4, "validation error"),
        }

        async def run() -> list[Any]:
            async with make_async_client(reg) as client:
                tok = await client.register_batch([_record()] * 3, request_token="RT-async")
                assert isinstance(tok, AsyncBatchToken)
                results = await tok.operation_results(timeout=1)
                cancelled = await tok.cancel()
                return [results, cancelled]

        results, cancelled = asyncio.run(run())
        assert [r.status for r in results] == [
            TokenStatus.SUCCESS,
            TokenStatus.SUCCESS,
            TokenStatus.FAILURE,
        ]
        assert results[0].id == ID_A
        assert cancelled.cancelled == [BATCH_TOKEN]
        assert 'userToken="RT-async">' in reg.submit_request.content.decode("utf-8")

    def test_async_operation_results_times_out_like_sync(self) -> None:
        """The removed no-op try/except changed nothing: the timeout still
        propagates (FCR AR-07, AM-08 (1))."""
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_PENDING)]

        async def run() -> None:
            async with make_async_client(reg) as client:
                tok = await client.register_batch([_record()] * 3)
                await tok.operation_results(timeout=0)

        with pytest.raises(EIDRTimeoutError):
            asyncio.run(run())

    def test_sync_and_async_results_agree(self) -> None:
        """Both tokens assemble results through the one shared helper."""

        def registry() -> FakeRegistry:
            reg = FakeRegistry()
            reg.batch_pages = [_batch_lookup(2, "batch queued", OPS_DONE)]
            reg.op_bodies = {
                "1788808825910002745": _op_lookup(
                    "1788808825910002745", 0, "success", f"<ID>{ID_A}</ID>"
                ),
                "1788808825910002746": _op_lookup("1788808825910002746", 1, "duplicate"),
                "1788808825910002747": _op_lookup("1788808825910002747", 4, "validation error"),
            }
            return reg

        sync_reg = registry()
        with make_client(sync_reg) as client:
            tok = client.register_batch([_record()] * 3, operation_tokens=["a", "b", "c"])
            sync_results = tok.operation_results(timeout=1)

        async_reg = registry()

        async def run() -> list[Any]:
            async with make_async_client(async_reg) as aclient:
                atok = await aclient.register_batch(
                    [_record()] * 3, operation_tokens=["a", "b", "c"]
                )
                return await atok.operation_results(timeout=1)

        async_results = asyncio.run(run())
        key = [(r.status, r.id, r.user_token) for r in sync_results]
        assert key == [(r.status, r.id, r.user_token) for r in async_results]
        assert [str(r.url) for r in sync_reg.requests] == [str(r.url) for r in async_reg.requests]

    def test_async_invalid_batch(self) -> None:
        reg = FakeRegistry()
        reg.batch_pages = [_batch_lookup(3, "invalid batch", [])]

        async def run() -> TokenStatus:
            async with make_async_client(reg) as client:
                tok = await client.delete_batch([ID_A])
                return await tok.wait(timeout=0)

        assert asyncio.run(run()) is TokenStatus.FAILURE


class TestAcceptanceEnvelopeKeepsTheToken:
    """A token in the acceptance envelope wins over an operation-level error.

    Raised from a code read by python-tools on 2026-09-20: `_submit_batch`
    called `raise_for_operation_status()` before `extract_token()`, so an
    operation-level error at submission reached the caller as one
    exception with no token and no access to the other operations'
    statuses. For a batch of a hundred where operation 1 is rejected, a
    command-line tool must still print the other ninety-nine.

    **The triggering shape is synthesized, and that is declared here
    rather than implied.** Measured against sandbox2 on 2026-09-20, a
    batch acceptance envelope carries `<BatchStatus>` and NO
    `<OperationStatus>`: a bad operation is reported later, on the poll,
    as `Code 4 validation error, ID must be an identifier of a valid
    asset`. So the registry does not produce this today and it could not
    be captured.

    The ordering is still worth fixing, because `api.xsd`
    `requestStatusResultsType` permits `BatchStatus` and
    `OperationStatus` **together** in one `<RequestStatusResults>`. The
    shape is schema-legal, and a registry that starts sending it must not
    cost the caller the verdicts it already has.

    And the reordering cannot be worse in any reachable case: a token
    with every operation's status on it is strictly more than one
    exception, so fixing a path nothing reaches today costs nothing.
    """

    @staticmethod
    def _acceptance_with_op_error(token: str) -> str:
        """Acceptance: a batch token, plus one operation already rejected."""
        return (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            f"<RequestStatus><Token>{token}</Token></RequestStatus>"
            "<RequestStatusResults><CurrentSize>2</CurrentSize><TotalMatches>2</TotalMatches>"
            "<BatchStatus><Code>1</Code><Type>batch received</Type></BatchStatus>"
            f"<OperationStatus><Token>{token}0001</Token>"
            "<Status><Code>4</Code><Type>validation error</Type>"
            "<Details>Registrant must match the Party ID</Details></Status>"
            "</OperationStatus>"
            f"<OperationStatus><Token>{token}0002</Token>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "</OperationStatus>"
            "</RequestStatusResults></Response>"
        )

    def test_a_token_is_returned_rather_than_raising(self) -> None:
        token = "1789944023253000001"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=self._acceptance_with_op_error(token))

        with make_client(handler) as client:
            batch = client.delete_batch(["10.5240/0000-0000-0000-0000-0000-C"])
        assert batch.value == token

    def test_every_operation_status_survives_on_the_returned_token(self) -> None:
        token = "1789944023253000001"

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=self._acceptance_with_op_error(token))

        with make_client(handler) as client:
            batch = client.delete_batch(["10.5240/0000-0000-0000-0000-0000-C"])
        entries = batch.operation_statuses()
        assert [e.status_code for e in entries] == [4, 0]
        assert entries[0].details == "Registrant must match the Party ID"
        assert batch.last_response is not None

    def test_no_token_still_raises_the_specific_reason(self) -> None:
        """With nothing to return, the operation-level error is the answer.

        The fallback must not degrade to the generic "returned no batch
        token" complaint when the envelope says exactly what went wrong.
        """
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
            "<OperationStatus><Token>x</Token>"
            "<Status><Code>4</Code><Type>validation error</Type>"
            "<Details>Registrant must match the Party ID</Details></Status>"
            "</OperationStatus></RequestStatusResults></Response>"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=body)

        with make_client(handler) as client, pytest.raises(EIDRError) as excinfo:
            client.delete_batch(["10.5240/0000-0000-0000-0000-0000-C"])
        assert "Registrant must match the Party ID" in str(excinfo.value)

    def test_a_request_level_error_still_raises(self) -> None:
        """Nothing was queued, so there is nothing to report per operation.

        Measured on sandbox2 2026-09-20: a malformed or mixed-type batch
        is refused whole, with Code 9 at the request level.
        """
        body = (
            f"<Response {NS}><Status><Code>9</Code><Type>syntax error</Type>"
            "<Details>cvc-complex-type.2.4.a: Invalid content was found "
            "starting with element 'Operation'.</Details></Status></Response>"
        )

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=body)

        with make_client(handler) as client, pytest.raises(EIDRError, match="syntax error"):
            client.delete_batch(["10.5240/0000-0000-0000-0000-0000-C"])
