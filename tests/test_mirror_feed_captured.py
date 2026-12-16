"""What the live feed does with ``count``, from bodies captured on sandbox2.

Captured 2026-12-03 from ``sandbox2-mirror.eidr.org`` (read-only GETs;
Full Code Review row sdk-CR-11). The question was whether ``count`` is an
id window (``start .. start+count-1``) or a cap on the transactions
returned. Starting inside a gap of 36 missing ids with ``count=5``
returned five transactions from beyond the gap: ``count`` is a cap, so an
empty batch means the feed is caught up, not that a gap was hit.
"""

from __future__ import annotations

from pathlib import Path

from eidr.mirror import parse_txns

FIXTURES = Path(__file__).parent / "fixtures"


def test_count_zero_returns_only_the_head() -> None:
    batch = parse_txns((FIXTURES / "mirror_txns_latest.xml").read_bytes())
    assert not batch.transactions
    assert batch.last == 34058116


def test_count_caps_transactions_rather_than_bounding_an_id_window() -> None:
    batch = parse_txns((FIXTURES / "mirror_txns_start_in_gap_count5.xml").read_bytes())
    assert (batch.start, batch.count) == (34056130, 5)
    ids = [t.txn_id for t in batch.transactions]
    assert len(ids) == 5
    # Every id lies past the window start..start+count-1: the registry
    # skipped the gap and still returned `count` transactions.
    assert min(ids) > batch.start + batch.count - 1
    assert batch.has_more


def test_ids_within_a_batch_can_skip() -> None:
    batch = parse_txns((FIXTURES / "mirror_txns_count10.xml").read_bytes())
    ids = [t.txn_id for t in batch.transactions]
    assert len(ids) == 10
    assert ids == sorted(ids)
    assert ids[-1] - ids[0] + 1 > len(ids)  # non-public ids are omitted
