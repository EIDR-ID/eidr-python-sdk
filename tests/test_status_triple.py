"""The shared status readers keep each branch's behavior (FCR AM-02 (a)).

``parse_response``'s ``<Response>`` and ``<AdminResponse>`` branches now
read their Code/Type/Details triple through one helper, and
``OperationStatusEntry.from_element`` and credential validation use the
same ``_child_text`` / ``_child_int``. These pin what each path answered
before the change, including the two default success types ("Success"
for ``<Response>``, "success" for ``<AdminResponse>``) and the two
wordings of the non-integer-code error.
"""

from __future__ import annotations

import pytest
from lxml import etree

from eidr.client._response import (
    OperationStatusEntry,
    _child_int,
    _child_text,
    parse_response,
)
from eidr.errors import EIDRProtocolError, EIDRValidationError

XNS = 'xmlns="http://www.eidr.org/schema"'


def _el(xml: str) -> etree._Element:
    return etree.fromstring(xml.encode())


class TestChildHelpers:
    @pytest.mark.parametrize(
        ("xml", "text", "number"),
        [
            (f"<S {XNS}><Code> 4 </Code></S>", "4", 4),
            (f"<S {XNS}><Code></Code></S>", None, None),
            (f"<S {XNS}><Code>  </Code></S>", "", None),
            (f"<S {XNS}><Code>x</Code></S>", "x", None),
            (f"<S {XNS}/>", None, None),
        ],
    )
    def test_text_and_int(self, xml: str, text: str | None, number: int | None) -> None:
        el = _el(xml)
        assert _child_text(el, "Code") == text
        assert _child_int(el, "Code") == number

    def test_none_element(self) -> None:
        assert _child_text(None, "Code") is None
        assert _child_int(None, "Code") is None


class TestParseResponseBranches:
    def test_response_success_without_type_defaults_to_capital_success(self) -> None:
        parsed = parse_response(
            f"<Response {XNS}><Status><Code>0</Code></Status></Response>", operation="op"
        )
        assert parsed.status_type == "Success"

    def test_admin_response_success_without_type_defaults_to_lower_success(self) -> None:
        parsed = parse_response(
            f"<AdminResponse {XNS}><Code>0</Code></AdminResponse>", operation="op"
        )
        assert parsed.status_type == "success"

    def test_response_non_integer_code_wording(self) -> None:
        with pytest.raises(
            EIDRProtocolError, match="Response from op has non-integer status code 'x'"
        ):
            parse_response(
                f"<Response {XNS}><Status><Code>x</Code></Status></Response>", operation="op"
            )

    def test_admin_response_non_integer_code_wording(self) -> None:
        with pytest.raises(
            EIDRProtocolError, match="AdminResponse from op has non-integer code ''"
        ):
            parse_response(f"<AdminResponse {XNS}><Type>t</Type></AdminResponse>", operation="op")

    @pytest.mark.parametrize(
        "body",
        [
            f"<Response {XNS}><Status><Code>4</Code><Type>validation error</Type>"
            "<Details>bad</Details></Status></Response>",
            f"<AdminResponse {XNS}><Code>4</Code><Type>validation error</Type>"
            "<Details>bad</Details></AdminResponse>",
        ],
        ids=["Response", "AdminResponse"],
    )
    def test_non_zero_raises_with_details(self, body: str) -> None:
        with pytest.raises(EIDRValidationError, match="details='bad'"):
            parse_response(body, operation="op")


def test_operation_status_entry_fields() -> None:
    entry = OperationStatusEntry.from_element(
        _el(
            f"<OperationStatus {XNS}><Token> 17 </Token><Status><Code>4</Code>"
            "<Type> validation error </Type><DetailsCode>x</DetailsCode>"
            "<Details>  </Details></Status></OperationStatus>"
        )
    )
    assert entry.token == "17"
    assert entry.status_code == 4
    assert entry.status_type == "validation error"
    assert entry.details_code is None
    assert entry.details == ""
