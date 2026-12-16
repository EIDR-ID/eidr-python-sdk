"""Find parties using the M11-B typed query helpers.

Demonstrates two query paths against the EIDR Party registry:

1. ``find_parties_by_name`` — searches the open party namespace,
   matching display names and (optionally) alternate names.
2. ``find_parties_from_catalog`` — searches EIDR's curated catalog
   of well-known organizations.

Plus ``find_parties`` (SDK 1.2.0) for a registry query expression.
All three build the wire XML internally and post it to
``/party/query/``; they are typed convenience layered on top of the
``party_query()`` escape hatch. Results are ``PartyQueryResults``:
``total_matches``, ``party_ids`` (ID-only, the default) or
``party_records`` (``full=True``), and ``continuation_token``.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    python -m examples.find_parties
"""

from __future__ import annotations

import os

from eidr import Client, Credentials, registries
from eidr.errors import EIDRAuthorizationError


def _credentials() -> Credentials:
    """Build credentials from environment, or fail fast with a clear message."""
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

    with Client(registries.SANDBOX2, creds) as client:
        # 1. Search the open party namespace by name (ID-only results).
        #    include_alt_names=True (default) matches alternate names too.
        try:
            results = client.find_parties_by_name("MovieLabs", page_size=10)
        except EIDRAuthorizationError:
            print(
                "Not authorized for party query. Some sandbox lanes "
                "restrict who can run /party/query/. Check your "
                "credentials' party-service permissions."
            )
            return

        print("=== find_parties_by_name ===")
        print(f"{results.total_matches} match(es); this page: {results.party_ids}")

        # 2. Search the curated catalog. The catalog already normalizes
        #    alternate names, so there is no include_alt_names here.
        catalog = client.find_parties_from_catalog("MovieLabs", page_size=5)
        print("\n=== find_parties_from_catalog ===")
        print(f"{catalog.total_matches} match(es); this page: {catalog.party_ids}")

        # 3. Filter by role. role_filter="registrant" restricts results to
        #    parties registered as record registrants.
        registrants = client.find_parties_by_name(
            "Universal", role_filter="registrant", page_size=5
        )
        print("\n=== find_parties_by_name (registrant only) ===")
        print(f"{registrants.total_matches} match(es); this page: {registrants.party_ids}")

        # 4. Full record bodies rather than IDs: full=True (Java's bFull,
        #    ?type=full on the URL). party_records parses them lazily.
        full = client.find_parties_by_name("MovieLabs", page_size=3, full=True)
        print("\n=== find_parties_by_name (full records) ===")
        for party in full.party_records:
            name = party.party_name.display_name if party.party_name else "?"
            print(f"  {party.id}  {name}  active={party.active}")

        # 5. A registry query expression, when the by-name search is not
        #    enough (SDK 1.2.0).
        by_expr = client.find_parties("(/Party/PartyName/DisplayName MovieLabs)", page_size=5)
        print("\n=== find_parties (expression) ===")
        print(f"{by_expr.total_matches} match(es); this page: {by_expr.party_ids}")


if __name__ == "__main__":
    main()
