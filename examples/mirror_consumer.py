"""Pull-mirror consumer skeleton: bulk pre-populate, then stay fresh.

Demonstrates the two mirror data sources converging on the same SDK
record types, following the standard pull-mirror consumer pattern:

1. Pre-populate a local store from an EIDR registry dump on disk.
2. Poll the mirror transaction feed to stay current, persisting a
   resume cursor between runs.

The "store" here is a stand-in — replace ``handle_*`` with writes to
your own mirror database. The mirror is read-only; nothing here
writes to the registry.

Run the dump phase against a registry dump directory::

    python mirror_consumer.py --dump /data/eidr-dump

Run one feed drain from a persisted cursor (requires credentials;
see eidr.credentials for the supported sources)::

    python mirror_consumer.py --feed --start 7709819
"""

from __future__ import annotations

import argparse

from eidr import Credentials
from eidr.mirror import (
    DumpKind,
    DumpRecord,
    MirrorClient,
    MirrorStream,
    MirrorTransaction,
    iter_dump_records,
)


def handle_content(record_id: str, full_xml: bytes | None, full_json: str | None) -> None:
    """Replace with your database write."""
    print(f"content {record_id}: xml={len(full_xml or b'')}B json={len(full_json or '')}B")


def handle_alias(record_id: str, target_id: str) -> None:
    """Replace with your database write."""
    print(f"alias   {record_id} -> {target_id}")


# ─── phase 1: dump pre-population ───────────────────────────────────────


def ingest_dump(root: str) -> None:
    """Walk a registry dump and dispatch every record."""
    for rec in iter_dump_records(root):
        dispatch_dump_record(rec)


def dispatch_dump_record(rec: DumpRecord) -> None:
    if rec.is_alias:
        cont = rec.alias_continuation
        if cont is not None:
            handle_alias(rec.record_id, cont.target_of_last_aliased)
        return
    if rec.kind is DumpKind.CONTENT:
        # All three access modes are available; use what your store needs.
        handle_content(rec.record_id, rec.xml("Full.xml"), rec.json("Full.xml"))
        # Typed access: rec.full_metadata / rec.self_defined / rec.provenance
    elif rec.kind is DumpKind.PARTY:
        party = rec.party  # PartyRecord | None
        print(f"party   {rec.record_id}: {party.id if party else '?'}")
    else:
        service = rec.service  # ServiceRecord | None
        print(f"service {rec.record_id}: {service.id if service else '?'}")


# ─── phase 2: feed freshness ────────────────────────────────────────────


def drain_feed(start: int) -> int:
    """Drain the mirror feed from ``start``; return the next cursor.

    Persist the returned cursor and call again after your polling
    interval. Gaps in transaction ids are normal (non-public
    transactions are omitted from the feed).
    """
    cursor = start
    with MirrorClient("resolve", Credentials.load()) as mc:
        for txn in mc.iter_transactions(start=start):
            dispatch_txn(txn)
            cursor = txn.txn_id + 1
    return cursor


def dispatch_txn(txn: MirrorTransaction) -> None:
    if txn.is_alias:
        handle_alias(txn.object_id, txn.alias_target or "?")
        return
    if txn.stream is MirrorStream.ASSET:
        handle_content(txn.object_id, txn.xml("FullMetadata"), txn.json("FullMetadata"))
        # Typed access: txn.full_metadata / txn.self_defined / txn.provenance
    elif txn.stream is MirrorStream.PARTY:
        summary = txn.party_summary()
        print(f"party   {summary.party_id}: {summary.display_name}")
    else:
        summary = txn.service_summary()
        print(f"service {summary.service_id}: {summary.display_name}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dump", metavar="DIR", help="registry dump root to ingest")
    ap.add_argument("--feed", action="store_true", help="drain the mirror feed")
    ap.add_argument("--start", type=int, default=0, help="feed resume cursor")
    args = ap.parse_args()

    if args.dump:
        ingest_dump(args.dump)
    if args.feed:
        next_cursor = drain_feed(args.start)
        print(f"next cursor: {next_cursor}")


if __name__ == "__main__":
    main()
