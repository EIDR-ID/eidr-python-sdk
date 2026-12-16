"""Tests for :mod:`eidr.client._token`."""

from __future__ import annotations

from collections.abc import Callable
from unittest.mock import MagicMock

import httpx
import pytest

from eidr.client import Client, Token, TokenStatus
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRProtocolError, EIDRTimeoutError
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


NS = ' xmlns="http://www.eidr.org/schema"'


def make_client(
    handler: Callable[[httpx.Request], httpx.Response],
) -> Client:
    config = TransportConfig(
        max_retries=0,
        retry_backoff_base=0.001,
        retry_backoff_max=0.01,
        httpx_transport=httpx.MockTransport(handler),
    )
    return Client(REGISTRY, CREDS, transport_config=config)


def _status_response(
    op_code: int,
    *,
    with_sub_token: bool = False,
    with_id: str = "",
    op_type: str = "",
) -> str:
    """Build a status-lookup envelope response with a single <OperationStatus>.

    ``op_type`` populates <Type>, which is what decides pending-vs-failure
    for a non-zero code. Real responses always carry it; a fixture that
    omits it is exercising an edge case, not a realistic registry reply.
    """
    type_elem = f"<Type>{op_type}</Type>" if op_type else ""
    inner = f"<Status><Code>{op_code}</Code>{type_elem}</Status>"
    if with_sub_token:
        inner = "<Token>sub-token-123</Token>" + inner
    if with_id:
        inner += f"<ID>{with_id}</ID>"
    return (
        f"<Response{NS}>"
        "<Status><Code>0</Code><Type>Success</Type></Status>"
        "<RequestStatusResults>"
        f"<OperationStatus>{inner}</OperationStatus>"
        "</RequestStatusResults>"
        "</Response>"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Construction
# ─────────────────────────────────────────────────────────────────────────────


class TestTokenConstruction:
    def test_valid_string(self) -> None:
        t = Token(value="abc-123")
        assert t.value == "abc-123"
        assert t.status is TokenStatus.PENDING
        assert t.last_response is None

    def test_empty_string_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-empty string"):
            Token(value="")

    def test_non_string_rejected(self) -> None:
        with pytest.raises(ValueError, match="non-empty string"):
            Token(value=123)  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────────────
# poll
# ─────────────────────────────────────────────────────────────────────────────


class TestPoll:
    def test_poll_without_client_raises(self) -> None:
        t = Token(value="x")
        with pytest.raises(EIDRProtocolError, match="no associated Client"):
            t.poll()

    def test_poll_success_updates_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(0, with_id="10.5240/abc"))

        with make_client(handler) as client:
            t = Token(value="tok-1", _client=client)
            status = t.poll()
        assert status is TokenStatus.SUCCESS
        assert t.status is TokenStatus.SUCCESS
        assert t.last_response is not None

    def test_poll_pending_keeps_status_pending(self) -> None:
        # Code != 0 with a sub-token = still pending (awaiting review)
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(100, with_sub_token=True),
            )

        with make_client(handler) as client:
            t = Token(value="tok-2", _client=client)
            status = t.poll()
        assert status is TokenStatus.PENDING

    def test_poll_failure(self) -> None:
        # An error <Type> = terminal failure. The sub-token is PRESENT,
        # as it is in every real response — this used to be the signal
        # that (wrongly) forced PENDING, so its presence here is the
        # point of the test.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(4, with_sub_token=True, op_type="validation error"),
            )

        with make_client(handler) as client:
            t = Token(value="tok-3", _client=client)
            status = t.poll()
        assert status is TokenStatus.FAILURE


# ─────────────────────────────────────────────────────────────────────────────
# wait
# ─────────────────────────────────────────────────────────────────────────────


class TestWait:
    def test_wait_returns_immediately_on_success(self) -> None:
        calls = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            calls[0] += 1
            return httpx.Response(200, text=_status_response(0, with_id="10.5240/x"))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            status = t.wait(timeout=10.0)
        assert status is TokenStatus.SUCCESS
        assert calls[0] == 1  # No retry needed

    def test_wait_polls_until_resolved(self) -> None:
        calls = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            calls[0] += 1
            if calls[0] < 3:
                return httpx.Response(200, text=_status_response(100, with_sub_token=True))
            return httpx.Response(200, text=_status_response(0, with_id="10.5240/x"))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            status = t.wait(timeout=5.0, initial_delay=0.001, max_delay=0.01)
        assert status is TokenStatus.SUCCESS
        assert calls[0] == 3

    def test_wait_times_out_on_persistent_pending(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(100, with_sub_token=True))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            with pytest.raises(EIDRTimeoutError, match="still pending after"):
                t.wait(timeout=0.1, initial_delay=0.01, max_delay=0.01)
        # Token status still pending; can poll again later
        assert t.status is TokenStatus.PENDING

    def test_wait_timeout_zero_is_single_poll(self) -> None:
        calls = [0]

        def handler(request: httpx.Request) -> httpx.Response:
            calls[0] += 1
            return httpx.Response(200, text=_status_response(0))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.wait(timeout=0.0)
        assert calls[0] == 1

    def test_wait_timeout_zero_raises_if_pending(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(100, with_sub_token=True))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            with pytest.raises(EIDRTimeoutError, match="single poll"):
                t.wait(timeout=0.0)

    def test_wait_negative_timeout_rejected(self) -> None:
        t = Token(value="x", _client=MagicMock())
        with pytest.raises(ValueError, match="timeout must be >= 0"):
            t.wait(timeout=-1.0)


# ─────────────────────────────────────────────────────────────────────────────
# result
# ─────────────────────────────────────────────────────────────────────────────


class TestResult:
    def test_result_returns_response_on_success(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(0, with_id="10.5240/x"))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            parsed = t.result(timeout=1.0)
        assert parsed.status_code == 0

    def test_result_raises_on_failure(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(4, with_sub_token=True, op_type="validation error"),
            )

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            with pytest.raises(EIDRProtocolError, match="resolved to FAILURE"):
                t.result(timeout=1.0)

    def test_result_timeout_raises(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(100, with_sub_token=True))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            with pytest.raises(EIDRTimeoutError):
                t.result(timeout=0.1)


# ─────────────────────────────────────────────────────────────────────────────
# result_id
# ─────────────────────────────────────────────────────────────────────────────


class TestResultId:
    def test_extracts_id_from_operation_status(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(0, with_id="10.5240/abc-def"),
            )

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.poll()
        assert t.result_id() == "10.5240/abc-def"

    def test_none_when_never_polled(self) -> None:
        t = Token(value="tok")
        assert t.result_id() is None

    def test_none_when_still_pending(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(100, with_sub_token=True),
            )

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.poll()
        assert t.result_id() is None

    def test_none_when_no_id_in_response(self) -> None:
        # Successful op with no ID (e.g., match-only or something exotic)
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(0))

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.poll()
        assert t.result_id() is None


# ─────────────────────────────────────────────────────────────────────────────
# attach
# ─────────────────────────────────────────────────────────────────────────────


class TestAttach:
    def test_attach_enables_polling(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_status_response(0))

        t = Token(value="tok")
        # Can't poll without a client
        with pytest.raises(EIDRProtocolError):
            t.poll()
        # Attach and retry
        with make_client(handler) as client:
            t.attach(client)
            t.poll()
        assert t.status is TokenStatus.SUCCESS


# ─────────────────────────────────────────────────────────────────────────────
# Regression: a REJECTED write must not report as PENDING (2026-08-09)
# ─────────────────────────────────────────────────────────────────────────────


# Captured verbatim from the production registry, token 1786308010989200992.
# Note the shape that broke us: the ENVELOPE says Code 0 / success while the
# OPERATION says Code 4 / validation error, and the operation carries its own
# <Token> -- which the old classifier read as "still in flight".
_PRODUCTION_REJECTION = (
    f'<Response{NS} version="2.7.1">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<RequestStatus><Token>1786308010989200992</Token>"
    "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<OperationStatus>"
    "<Token>1786308010989200992</Token>"
    "<Status><Code>4</Code><Type>validation error</Type>"
    "<Details>Duplicate Alternate ID: Proprietary, 6406358491388851112, comcast.com"
    "</Details></Status>"
    "</OperationStatus>"
    "</RequestStatusResults></Response>"
)


class TestRejectedWriteIsNotPending:
    """An EIDR remediation logged 62 of 152,639 records as timeouts because
    this returned PENDING. The registry had reported the reason all along."""

    def test_production_rejection_resolves_to_failure(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_PRODUCTION_REJECTION)

        with make_client(handler) as client:
            t = Token(value="1786308010989200992", _client=client)
            assert t.poll() is TokenStatus.FAILURE

    def test_envelope_success_does_not_mask_the_operation(self) -> None:
        # The envelope's Code 0 must never be mistaken for the verdict.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_PRODUCTION_REJECTION)

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.poll()
            assert t.last_response is not None
            assert t.last_response.status_code == 0  # envelope really does say 0
            assert t.status is TokenStatus.FAILURE  # ...and the verdict is not

    def test_operation_statuses_expose_the_reason(self) -> None:
        # FAILURE alone is not actionable; Details names WHICH Alt ID collided.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_PRODUCTION_REJECTION)

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            t.poll()
            ops = t.operation_statuses()

        assert len(ops) == 1
        assert ops[0].status_code == 4
        assert ops[0].status_type == "validation error"
        assert ops[0].details is not None
        assert "6406358491388851112" in ops[0].details
        assert "comcast.com" in ops[0].details
        # The operation's own token — identity, not liveness. Its presence
        # is exactly what used to force this response to read as PENDING.
        assert ops[0].token == "1786308010989200992"

    def test_operation_statuses_empty_before_polling(self) -> None:
        assert Token(value="tok").operation_statuses() == []

    def test_pending_is_still_pending(self) -> None:
        # The other half of the contract: a genuine in-flight operation
        # (code 2 / "pending") must NOT be swept into FAILURE. Collapsing
        # unknown into failure would merely invert the original bug.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(2, with_sub_token=True, op_type="pending"),
            )

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            assert t.poll() is TokenStatus.PENDING

    def test_unknown_nonzero_code_stays_pending(self) -> None:
        # Conservative default: an unrecognized state is polled again,
        # never reported as a rejection.
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                text=_status_response(101, with_sub_token=True, op_type="manual review"),
            )

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            assert t.poll() is TokenStatus.PENDING


# ─────────────────────────────────────────────────────────────────────────────
# Terminal-state table (1.2.0): the verdict is the operation <Type>
# ─────────────────────────────────────────────────────────────────────────────


# Captured verbatim from sandbox2 (probe run 2026-09-07 12:20, token
# 1788808825910002744): an async registration that was cancelled via
# TokenCancellationRequest before it reached de-duplication. The type is
# "rejected" -- no "error" substring -- so the 1.1.x classifier read this
# as PENDING and Token.wait spun until the caller's timeout.
_CANCELLED_OPERATION = (
    f'<Response{NS} version="2.7.1">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<RequestStatus><Token>1788808825910002744</Token>"
    "<PageNumber>1</PageNumber><PageSize>5</PageSize></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<OperationStatus>"
    "<Token>1788808825910002744</Token>"
    "<Status><Code>6</Code><Type>rejected</Type><Details>cancelled</Details></Status>"
    "</OperationStatus>"
    "</RequestStatusResults></Response>"
)

# Captured from the sandbox2 superparty status feed (same probe run,
# first entry, truncated to three duplicates): a de-duplication verdict
# of "duplicate" listing the candidate records. Terminal, not an error.
_DUPLICATE_OPERATION = (
    f'<Response{NS} version="2.7.1">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<RequestStatus><PageNumber>1</PageNumber><PageSize>3</PageSize></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<OperationStatus><Token>1787485094426000011</Token>"
    "<Status><Code>1</Code><Type>duplicate</Type></Status>"
    "<Duplicate><ID>10.5240/3A9E-42CD-D0C2-F2B5-BE14-P</ID></Duplicate>"
    "<Duplicate><ID>10.5240/421C-2804-3D34-5791-50FE-H</ID></Duplicate>"
    "<Duplicate><ID>10.5240/BDF5-7A26-B1C5-F3E6-759C-V</ID></Duplicate>"
    "</OperationStatus>"
    "</RequestStatusResults></Response>"
)

# The submission response of an async write (sandbox2, same probe run):
# a batch token with BatchStatus 1 and no OperationStatus yet.
_BATCH_RECEIVED = (
    f'<Response{NS} version="2.7.1">'
    "<Status><Code>0</Code><Type>success</Type></Status>"
    "<RequestStatus><Token>1788808825910002744</Token></RequestStatus>"
    "<RequestStatusResults><CurrentSize>1</CurrentSize><TotalMatches>1</TotalMatches>"
    "<BatchStatus><Code>1</Code><Type>batch received</Type></BatchStatus>"
    "</RequestStatusResults></Response>"
)


def _op_response(code: int, op_type: str | None, *extra: str) -> str:
    """One <OperationStatus> WITH its token, as every real response has."""
    type_xml = f"<Type>{op_type}</Type>" if op_type is not None else ""
    extra_xml = "".join(extra)
    return (
        f"<Response{NS}>"
        "<Status><Code>0</Code><Type>success</Type></Status>"
        "<RequestStatusResults>"
        "<OperationStatus><Token>1</Token>"
        f"<Status><Code>{code}</Code>{type_xml}</Status>{extra_xml}"
        "</OperationStatus>"
        "</RequestStatusResults></Response>"
    )


def _poll(body: str) -> Token:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    with make_client(handler) as client:
        t = Token(value="tok", _client=client)
        t.poll()
        return t


class TestTerminalStateTable:
    def test_cancelled_operation_is_terminal_failure(self) -> None:
        # Regression for the sandbox2 probe finding: "rejected" carries
        # no "error" substring and used to spin until timeout.
        t = _poll(_CANCELLED_OPERATION)
        assert t.status is TokenStatus.FAILURE
        (op,) = t.operation_statuses()
        assert op.status_type == "rejected"
        assert op.details == "cancelled"
        assert op.terminal is True

    def test_wait_returns_at_once_on_rejected(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_CANCELLED_OPERATION)

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            # timeout=0 is a single poll; it must NOT raise EIDRTimeoutError.
            assert t.wait(timeout=0) is TokenStatus.FAILURE

    def test_duplicate_is_terminal_success_with_candidates(self) -> None:
        t = _poll(_DUPLICATE_OPERATION)
        assert t.status is TokenStatus.SUCCESS
        (op,) = t.operation_statuses()
        assert op.status_type == "duplicate"
        assert op.terminal is True
        assert [d.id for d in op.duplicates] == [
            "10.5240/3A9E-42CD-D0C2-F2B5-BE14-P",
            "10.5240/421C-2804-3D34-5791-50FE-H",
            "10.5240/BDF5-7A26-B1C5-F3E6-759C-V",
        ]
        # The feed lists candidates without scores; that must not break parsing.
        assert op.duplicates[0].score is None

    def test_duplicate_scores_and_thresholds_are_parsed(self) -> None:
        t = _poll(
            _op_response(
                1,
                "duplicate",
                '<Duplicate score="100" lowThreshold="55" highThreshold="85">'
                "<ID>10.5240/AAAA-0000-0000-0000-0000-1</ID><Details>same title</Details>"
                "</Duplicate>",
            )
        )
        (op,) = t.operation_statuses()
        (dup,) = op.duplicates
        assert (dup.id, dup.score, dup.low_threshold, dup.high_threshold, dup.details) == (
            "10.5240/AAAA-0000-0000-0000-0000-1",
            100,
            55,
            85,
            "same title",
        )

    @pytest.mark.parametrize(
        ("code", "op_type"),
        [(3, "authorization error"), (4, "validation error"), (5, "other error"), (6, "rejected")],
    )
    def test_every_schema_error_type_is_failure(self, code: int, op_type: str) -> None:
        assert _poll(_op_response(code, op_type)).status is TokenStatus.FAILURE

    def test_pending_type_is_pending(self) -> None:
        assert _poll(_op_response(2, "pending")).status is TokenStatus.PENDING

    def test_missing_type_falls_back_to_code(self) -> None:
        assert _poll(_op_response(6, None)).status is TokenStatus.FAILURE
        assert _poll(_op_response(2, None)).status is TokenStatus.PENDING
        assert _poll(_op_response(1, None)).status is TokenStatus.SUCCESS

    def test_unknown_type_is_pending_and_warns_once(self, caplog: pytest.LogCaptureFixture) -> None:
        from eidr.client import _token as token_mod

        token_mod._warned_unknown_types.discard("held for moderation")
        with caplog.at_level("WARNING", logger="eidr.client"):
            assert _poll(_op_response(101, "held for moderation")).status is TokenStatus.PENDING
            assert _poll(_op_response(101, "held for moderation")).status is TokenStatus.PENDING
        warnings = [r for r in caplog.records if "held for moderation" in r.getMessage()]
        assert len(warnings) == 1

    def test_details_code_is_parsed(self) -> None:
        body = _op_response(4, "validation error").replace(
            "<Type>validation error</Type>",
            "<Type>validation error</Type><DetailsCode>42</DetailsCode>",
        )
        (op,) = _poll(body).operation_statuses()
        assert op.details_code == 42

    def test_batch_received_without_operations_is_pending(self) -> None:
        # The envelope says Code 0; that is NOT a verdict on the write.
        assert _poll(_BATCH_RECEIVED).status is TokenStatus.PENDING

    def test_invalid_batch_is_failure(self) -> None:
        body = _BATCH_RECEIVED.replace(
            "<Code>1</Code><Type>batch received</Type>", "<Code>3</Code><Type>invalid batch</Type>"
        )
        assert _poll(body).status is TokenStatus.FAILURE

    def test_invalid_batch_fails_even_with_pending_operations(self) -> None:
        body = _BATCH_RECEIVED.replace(
            "<Code>1</Code><Type>batch received</Type></BatchStatus>",
            "<Code>3</Code><Type>invalid batch</Type></BatchStatus>"
            "<OperationStatus><Token>2</Token>"
            "<Status><Code>2</Code><Type>pending</Type></Status></OperationStatus>",
        )
        assert _poll(body).status is TokenStatus.FAILURE

    def test_operation_result_carries_details_and_duplicates(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_CANCELLED_OPERATION)

        with make_client(handler) as client:
            t = Token(value="tok", _client=client)
            result = t.operation_result(timeout=0)
        assert result.status is TokenStatus.FAILURE
        assert result.terminal is True
        assert result.details == "cancelled"
        assert result.duplicates == []

        def handler2(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=_DUPLICATE_OPERATION)

        with make_client(handler2) as client:
            t = Token(value="tok", _client=client)
            result = t.operation_result(timeout=0)
        assert result.status is TokenStatus.SUCCESS
        assert len(result.duplicates) == 3
