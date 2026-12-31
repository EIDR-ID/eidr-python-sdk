"""``raise_for_status`` — the status check without the shape check (item 4.4).

The registry answers **HTTP 200 even when reporting a failure**, so a
caller holding a raw response has to read the status itself. The SDK
already did that inside :func:`parse_response`, but only alongside a
root-element check that raises ``EIDRProtocolError`` for any root it
does not recognize — which is not what a caller with a caller-built
write envelope wants.

That coupling had a cost. The EIDR command-line suite wrote its own
``raise_for_error_envelope``, and its comment records why: it
"deliberately does not validate success roots" because the SDK's root
table was missing entries. Those entries were added in 1.2.0, but the
general shape of the problem stands, so the check is now available on
its own.

**Fixture provenance (audited 2026-09-22).** The
envelopes here are **assembled minimal inputs** for this module's own
branching, not claims about what the registry sends. The status codes
and type strings they use are the vocabulary captured on sandbox2 (see
``tests/fixtures/status_*.xml``); the surrounding envelope is only
scaffolding to reach the code under test.
"""

from __future__ import annotations

import pytest

from eidr.client import raise_for_status
from eidr.errors import (
    EIDRAuthenticationError,
    EIDRDuplicateError,
    EIDRNotFoundError,
    EIDRProtocolError,
    EIDRValidationError,
)

NS = 'xmlns="http://www.eidr.org/schema"'


def _response(code: int, type_: str, details: str = "") -> str:
    detail_el = f"<Details>{details}</Details>" if details else ""
    return (
        f"<Response {NS}><Status><Code>{code}</Code>"
        f"<Type>{type_}</Type>{detail_el}</Status></Response>"
    )


class TestSuccessIsQuiet:
    def test_code_zero_returns_none(self) -> None:
        assert raise_for_status(_response(0, "success")) is None

    def test_accepts_bytes_as_well_as_text(self) -> None:
        assert raise_for_status(_response(0, "success").encode("utf-8")) is None


class TestFailuresRaiseTheSameTypesParseResponseWould:
    @pytest.mark.parametrize(
        ("code", "type_", "expected"),
        [
            (9, "syntax error", EIDRValidationError),
            (2, "authentication error", EIDRAuthenticationError),
            (8, "bad id error", EIDRNotFoundError),
            (1, "duplicate", EIDRDuplicateError),
        ],
    )
    def test_mapping(self, code: int, type_: str, expected: type[Exception]) -> None:
        with pytest.raises(expected):
            raise_for_status(_response(code, type_), operation="a write")

    def test_the_operation_name_reaches_the_message(self) -> None:
        with pytest.raises(EIDRValidationError, match="submit batch 7"):
            raise_for_status(_response(9, "syntax error"), operation="submit batch 7")

    def test_details_reach_the_message(self) -> None:
        with pytest.raises(EIDRValidationError, match="ReferentType must be one of"):
            raise_for_status(_response(9, "syntax error", "ReferentType must be one of ..."))

    def test_the_admin_response_shape(self) -> None:
        # Party and user administrative endpoints answer with Code and
        # Type directly on the root, not nested in <Status>.
        body = f"<AdminResponse {NS}><Code>9</Code><Type>syntax error</Type></AdminResponse>"
        with pytest.raises(EIDRValidationError):
            raise_for_status(body)

    def test_an_admin_success_is_quiet(self) -> None:
        body = (
            f"<AdminResponse {NS}><Code>0</Code><Type>success</Type>"
            "<Details>10.5237/805A-BE88</Details></AdminResponse>"
        )
        assert raise_for_status(body) is None


class TestItDoesNotPoliceTheShape:
    """The difference from ``parse_response``, and the reason it exists."""

    def test_a_record_root_is_left_alone(self) -> None:
        assert raise_for_status(f"<FullMetadata {NS}><BaseObjectData/></FullMetadata>") is None

    def test_an_unrecognised_root_is_left_alone(self) -> None:
        # parse_response raises EIDRProtocolError here. This does not:
        # it has no opinion about shapes, only about status codes.
        assert raise_for_status(f"<SomeFutureElement {NS}/>") is None

    def test_parse_response_would_have_raised_on_that_same_body(self) -> None:
        from eidr.client import parse_response

        with pytest.raises(EIDRProtocolError, match="Unexpected root element"):
            parse_response(f"<SomeFutureElement {NS}/>", operation="x")

    def test_a_failure_under_an_unrecognised_root_still_raises(self) -> None:
        # Not policing the shape must not mean ignoring the status.
        body = (
            f"<SomeFutureElement {NS}><Status><Code>9</Code>"
            "<Type>syntax error</Type></Status></SomeFutureElement>"
        )
        with pytest.raises(EIDRValidationError):
            raise_for_status(body)


class TestMalformedInput:
    def test_broken_xml_raises_protocol_error(self) -> None:
        with pytest.raises(EIDRProtocolError, match="Malformed XML"):
            raise_for_status("<Response><Status>", operation="x")

    def test_a_non_integer_code_raises_protocol_error(self) -> None:
        body = f"<Response {NS}><Status><Code>oops</Code><Type>?</Type></Status></Response>"
        with pytest.raises(EIDRProtocolError, match="non-integer status code"):
            raise_for_status(body, operation="x")

    def test_an_empty_status_element_is_quiet(self) -> None:
        # Nothing to check is not the same as a failure.
        assert raise_for_status(f"<Response {NS}><Status/></Response>") is None
