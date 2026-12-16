"""Batch status paging, pinned from bodies captured on sandbox2 (2026-12-04).

Operator ruling D21 authorized one batch of 30 harmless operations: each
registered a copy of The Great Train Robbery (``10.5240/7791-8534-2C23-
9030-8610-5``) with the registrant rewritten, after a match confirmed the
registry calls it a duplicate. All 30 came back ``duplicate``; no record
was created. The same batch token was then read twice:

* ``pageSize=100``: ``CurrentSize`` 30, ``TotalMatches`` 30, 30
  ``<OperationStatus>`` elements. The registry honors 100 on
  ``/status/token/{batch}`` (FCR AP-03), so a batch poll is one GET.
* ``pageSize=25``: ``CurrentSize`` 25 of ``TotalMatches`` 30, the control.

Also on the wire: ``<BatchStatus>`` still said ``2 batch queued`` with every
operation decided, so the batch verdict comes from the operations.
"""

from __future__ import annotations

from pathlib import Path

import httpx

from eidr.client import Client, TokenStatus
from eidr.client._batch import BatchToken
from eidr.client._http import TransportConfig
from eidr.client._response import parse_response
from eidr.credentials import Credentials
from eidr.registries import Registry

FIXTURES = Path(__file__).parent / "fixtures"
PS100 = (FIXTURES / "batch_status_30_duplicates_page_size_100.xml").read_text(encoding="utf-8")
PS25 = (FIXTURES / "batch_status_30_duplicates_page_size_25.xml").read_text(encoding="utf-8")
TOKEN = "1796427716778000879"
SOURCE = "10.5240/7791-8534-2C23-9030-8610-5"

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
CREDS = Credentials(user_id="10.5238/u", party_id="10.5237/FFDA-9947", password="p")


def test_page_size_100_returns_the_whole_batch() -> None:
    page = parse_response(PS100, operation="status_lookup")
    assert len(page.operation_status_elements()) == 30


def test_page_size_25_is_capped_at_25() -> None:
    page = parse_response(PS25, operation="status_lookup")
    assert len(page.operation_status_elements()) == 25


def test_a_30_operation_batch_poll_is_one_get() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        assert request.url.params["pageSize"] == "100"
        return httpx.Response(200, text=PS100)

    with Client(
        REGISTRY,
        CREDS,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    ) as client:
        tok = BatchToken(value=TOKEN, operation_count=30, _client=client)
        assert tok.poll() is TokenStatus.SUCCESS
        statuses = tok.operation_statuses()
    assert len(seen) == 1
    assert len(statuses) == 30
    assert {s.status_type for s in statuses} == {"duplicate"}
