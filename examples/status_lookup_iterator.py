"""Auto-paging status-lookup iterator (M11-A).

Demonstrates the ``iter_status_by_user`` auto-paging iterator. The
SDK handles page-tracking internally; the caller just iterates over
``OperationStatusEntry`` objects.

Compare with ``status_lookup_by_user(...)`` (the underlying single-page
method, where the caller manages ``page_number`` manually). The
iterator pattern is much cleaner for any workflow that walks more than
one page of results.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    python -m examples.status_lookup_iterator
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

from eidr import Client, Credentials, registries


def _credentials() -> Credentials:
    user = os.environ.get("EIDR_USER_ID")
    party = os.environ.get("EIDR_PARTY_ID")
    pw = os.environ.get("EIDR_PASSWORD")
    if not (user and party and pw):
        raise SystemExit(
            "Set EIDR_USER_ID, EIDR_PARTY_ID, EIDR_PASSWORD environment "
            "variables before running this example."
        )
    return Credentials(user_id=user, party_id=party, password=pw)


def main() -> None:
    creds = _credentials()

    # Look at operations the user submitted in the last 30 days.
    # A date filter is recommended in production — without one,
    # the registry could return every operation ever submitted by
    # this user, which can be thousands of rows.
    now = datetime.now(UTC)
    thirty_days_ago = now - timedelta(days=30)

    with Client(registries.SANDBOX2, creds) as client:
        print(f"Recent operations for {creds.user_id} (last 30 days)")
        print("=" * 70)

        seen = 0
        # Auto-paging iterator. page_size sets the per-call response
        # size (default 20); max_results caps total iteration to
        # avoid runaway pagination on very active accounts.
        for entry in client.iter_status_by_user(
            creds.user_id,
            after=thirty_days_ago,
            before=now,
            page_size=50,
            max_results=200,
        ):
            seen += 1
            # OperationStatusEntry exposes the four common fields:
            # token (per-operation), status_code, status_type, details.
            # The .element attribute is the lxml element for advanced
            # access (XPath, custom field extraction).
            print(
                f"{seen:3d}. "
                f"token={entry.token or '(none)'} "
                f"code={entry.status_code} "
                f"type={entry.status_type} "
                f"details={entry.details or '(none)'}"
            )

        print("=" * 70)
        print(f"Total: {seen} operations")

        # If you only need a single page (no auto-paging), use the
        # underlying status_lookup_by_user method directly:
        single_page = client.status_lookup_by_user(creds.user_id, page_number=1, page_size=10)
        print(
            f"\nSingle-page form: status_code={single_page.status_code}, "
            f"type={single_page.status_type}, "
            f"first-page operations={len(single_page.operation_status_elements())}"
        )


if __name__ == "__main__":
    main()
