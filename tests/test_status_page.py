"""``StatusPage`` — the typed view of a status-lookup response (item 4.3).

Every fixture here is a response body captured from sandbox2 on
2026-09-12, committed under ``tests/fixtures/status_*.xml``. The one
exception is the batch case, assembled from the shape captured on
2026-09-07 and already used by ``test_batch.py`` — sandbox2 had no
live batch token to read on the day this was written, and that is
said out loud rather than papered over.

The registrant listing is the valuable one: in five operations it
happens to carry a duplicate verdict with two candidate IDs, a pending
operation, and three successes. Four of the states the terminal-state
table distinguishes, in one real body.
"""

from __future__ import annotations

import pathlib

import pytest

from eidr.client import BatchStatus, RequestEcho, StatusPage, parse_response, parse_status_page
from eidr.errors import EIDRProtocolError

FIXTURES = pathlib.Path(__file__).parent / "fixtures"
NS = 'xmlns="http://www.eidr.org/schema"'


def _page(name: str) -> StatusPage:
    body = (FIXTURES / name).read_text(encoding="utf-8")
    return parse_status_page(parse_response(body, operation="status"))


class TestSingleTokenLookup:
    def test_shape(self) -> None:
        page = _page("status_by_token.xml")
        assert page.code == 0
        assert page.status_type == "success"
        assert len(page) == 1
        assert page.current_size == 1
        assert page.total_matches == 1
        assert page.batch_status is None

    def test_echoes_the_token_it_was_asked_about(self) -> None:
        page = _page("status_by_token.xml")
        assert page.request == RequestEcho(token="1788808823320002740", page_number=1, page_size=25)

    def test_the_entry_carries_the_resulting_id(self) -> None:
        entry = _page("status_by_token.xml").entries[0]
        assert entry.token == "1788808823320002740"
        assert entry.status_code == 0
        assert entry.status_type == "success"
        assert entry.resulting_id == "10.5240/755B-D67E-60E5-98A1-86F7-C"
        assert entry.terminal

    def test_one_page_means_no_more_pages(self) -> None:
        assert _page("status_by_token.xml").has_more_pages is False


class TestUserListing:
    def test_echoes_the_user_not_a_token(self) -> None:
        echo = _page("status_by_user.xml").request
        assert echo is not None
        assert echo.user_id == "10.5238/example-user"
        assert echo.token is None
        assert echo.registrant is None

    def test_more_pages_from_the_echoed_page_size(self) -> None:
        # 5 of 31 on page 1. Computed from page_number * page_size so
        # a short last page does not read as "more to come".
        page = _page("status_by_user.xml")
        assert page.total_matches == 31
        assert page.has_more_pages is True

    def test_page_two_is_still_not_the_last(self) -> None:
        page = _page("status_by_user_page2.xml")
        echo = page.request
        assert echo is not None and echo.page_number == 2 and echo.page_size == 2
        assert page.has_more_pages is True  # 2 * 2 < 31

    def test_the_last_partial_page_is_not_more_pages(self) -> None:
        """The heuristic this deliberately does not use.

        A last page is short by definition, so ``current_size <
        total_matches`` is true there and would send a caller round
        for a page that does not exist. Page 2 of 25 with 31 matches:
        6 returned, 50 already covered, nothing left. This is the same
        trap ``QueryResults.has_more_pages`` was written to avoid.
        """
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatus><UserID>10.5238/example-user</UserID>"
            "<PageNumber>2</PageNumber><PageSize>25</PageSize></RequestStatus>"
            "<RequestStatusResults><CurrentSize>6</CurrentSize>"
            "<TotalMatches>31</TotalMatches></RequestStatusResults></Response>"
        )
        page = parse_status_page(parse_response(body, operation="status"))
        assert page.current_size < page.total_matches
        assert page.has_more_pages is False

    def test_iterating_the_page_iterates_its_entries(self) -> None:
        page = _page("status_by_user.xml")
        assert [entry.token for entry in page] == [entry.token for entry in page.entries]
        assert len(page) == 5


class TestRegistrantListing:
    """Four operation states in one captured body."""

    def test_echoes_the_registrant(self) -> None:
        echo = _page("status_by_registrant.xml").request
        assert echo is not None
        assert echo.registrant == "10.5237/superparty"
        assert echo.user_id is None

    def test_the_four_states(self) -> None:
        page = _page("status_by_registrant.xml")
        assert [entry.status_type for entry in page] == [
            "duplicate",
            "pending",
            "success",
            "success",
            "success",
        ]

    def test_duplicate_candidates_are_typed(self) -> None:
        dup_entry = _page("status_by_registrant.xml").entries[0]
        assert dup_entry.status_code == 1
        assert [candidate.id for candidate in dup_entry.duplicates] == [
            "10.5240/FE40-1C93-32FC-76AE-6B45-2",
            "10.5240/0005-D5A9-4E87-D614-D45F-1",
        ]
        # The superparty feed lists duplicate IDs without scores.
        assert all(candidate.score is None for candidate in dup_entry.duplicates)

    def test_a_duplicate_verdict_is_terminal_and_pending_is_not(self) -> None:
        entries = _page("status_by_registrant.xml").entries
        assert entries[0].terminal, "duplicate is a verdict, not a wait"
        assert not entries[1].terminal

    def test_the_page_reports_what_is_still_running(self) -> None:
        page = _page("status_by_registrant.xml")
        assert page.all_terminal is False
        assert [entry.token for entry in page.pending] == ["1785221153477000004"]

    def test_a_page_of_finished_work_is_all_terminal(self) -> None:
        assert _page("status_by_user.xml").all_terminal is True


class TestBatchStatus:
    """Assembled from the 2026-09-07 capture also used by test_batch.py."""

    @staticmethod
    def _batch_body(code: int, type_: str, details: str = "") -> str:
        detail_el = f"<Details>{details}</Details>" if details else ""
        return (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatus><Token>1777250952014000067</Token>"
            "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
            "<RequestStatusResults><CurrentSize>0</CurrentSize><TotalMatches>0</TotalMatches>"
            f"<BatchStatus><Code>{code}</Code><Type>{type_}</Type>{detail_el}</BatchStatus>"
            "</RequestStatusResults></Response>"
        )

    def _parse(self, body: str) -> StatusPage:
        return parse_status_page(parse_response(body, operation="status"))

    def test_batch_received(self) -> None:
        page = self._parse(self._batch_body(1, "batch received"))
        assert page.batch_status is BatchStatus.RECEIVED
        assert page.batch_code == 1

    def test_invalid_batch_carries_its_details(self) -> None:
        page = self._parse(self._batch_body(3, "invalid batch", "mixed operation types"))
        assert page.batch_status is BatchStatus.INVALID
        assert page.batch_details == "mixed operation types"

    def test_an_unknown_type_falls_back_to_the_code(self) -> None:
        # The code is the more reliable half: a <Type> string this SDK
        # does not know still has a code it can map.
        page = self._parse(self._batch_body(2, "some future wording"))
        assert page.batch_status is BatchStatus.QUEUED
        assert page.batch_code == 2

    def test_an_unknown_code_and_type_leaves_the_raw_code(self) -> None:
        page = self._parse(self._batch_body(99, "wat"))
        assert page.batch_status is None
        assert page.batch_code == 99

    def test_no_batch_status_on_an_ordinary_lookup(self) -> None:
        page = _page("status_by_token.xml")
        assert page.batch_status is None
        assert page.batch_code is None


class TestEdges:
    def test_an_empty_page_is_not_an_error(self) -> None:
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatus><UserID>10.5238/nobody</UserID>"
            "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
            "<RequestStatusResults><CurrentSize>0</CurrentSize>"
            "<TotalMatches>0</TotalMatches></RequestStatusResults></Response>"
        )
        page = parse_status_page(parse_response(body, operation="status"))
        assert len(page) == 0
        assert page.total_matches == 0
        assert page.has_more_pages is False
        # Vacuously true, and documented as such.
        assert page.all_terminal is True

    def test_a_missing_results_element_raises(self) -> None:
        body = f"<Response {NS}><Status><Code>0</Code><Type>success</Type></Status></Response>"
        with pytest.raises(EIDRProtocolError, match="RequestStatusResults"):
            parse_status_page(parse_response(body, operation="status"))

    def test_a_continuation_token_is_carried(self) -> None:
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatusResults><CurrentSize>0</CurrentSize><TotalMatches>0</TotalMatches>"
            "<ContinuationToken>cont-abc-123</ContinuationToken>"
            "</RequestStatusResults></Response>"
        )
        page = parse_status_page(parse_response(body, operation="status"))
        assert page.continuation_token == "cont-abc-123"
        # No <RequestStatus> to echo, and that is not an error.
        assert page.request is None
        assert page.has_more_pages is False

    def test_the_raw_response_is_carried(self) -> None:
        body = (FIXTURES / "status_by_token.xml").read_text(encoding="utf-8")
        parsed = parse_response(body, operation="status")
        assert parse_status_page(parsed).raw_response is parsed

    def test_date_filters_come_back_in_the_echo(self) -> None:
        body = (
            f"<Response {NS}>"
            "<Status><Code>0</Code><Type>success</Type></Status>"
            "<RequestStatus><UserID>10.5238/x</UserID><Status>completed</Status>"
            "<From>2026-09-01T00:00:00Z</From><To>2026-09-12T00:00:00Z</To>"
            "<PageNumber>1</PageNumber><PageSize>25</PageSize></RequestStatus>"
            "<RequestStatusResults><CurrentSize>0</CurrentSize>"
            "<TotalMatches>0</TotalMatches></RequestStatusResults></Response>"
        )
        echo = parse_status_page(parse_response(body, operation="status")).request
        assert echo is not None
        assert echo.status_filter == "completed"
        assert echo.from_ == "2026-09-01T00:00:00Z"
        assert echo.to == "2026-09-12T00:00:00Z"
        assert echo.after is None


class TestItReplacesTheConsumerParser:
    def test_every_field_the_command_line_tools_extract_is_available(self) -> None:
        """The acceptance test for item 4.3.

        The EIDR command-line suite carries a 349-line status parser.
        These are the fields it pulls out; if one of them is not
        reachable here, the parser cannot be deleted.
        """
        page = _page("status_by_registrant.xml")
        assert page.code is not None
        assert page.status_type is not None
        assert page.request is not None
        assert page.current_size and page.total_matches
        # continuation token, batch status and details are optional on
        # this body but must exist as attributes.
        assert page.continuation_token is None
        assert page.batch_code is None
        for entry in page:
            assert hasattr(entry, "token")
            assert hasattr(entry, "status_code")
            assert hasattr(entry, "status_type")
            assert hasattr(entry, "details_code")
            assert hasattr(entry, "details")
            assert hasattr(entry, "resulting_id")
            assert hasattr(entry, "duplicates")
        for candidate in page.entries[0].duplicates:
            assert hasattr(candidate, "score")
            assert hasattr(candidate, "low_threshold")
            assert hasattr(candidate, "high_threshold")
            assert hasattr(candidate, "details")

    def test_exported_from_the_top_level_package(self) -> None:
        import eidr

        assert eidr.StatusPage is StatusPage
        assert eidr.RequestEcho is RequestEcho
