"""Fetch the virtual-fields view of a record.

Virtual fields are the search-index strings the registry maintains for
each record: a flattened "full" view (with inherited values) and a
"self-defined" view (only what the registrant supplied). They are what
the registry's own search matches against, so they are useful when you
want to see a record the way a query does.

Requires authentication (the endpoint is not open to anonymous callers).

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    python -m examples.virtual_fields_demo
"""

from __future__ import annotations

import os

from eidr import Client, Credentials, registries

GREAT_TRAIN_ROBBERY = "10.5240/7791-8534-2C23-9030-8610-5"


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
    with Client(registries.SANDBOX2, _credentials()) as client:
        vf = client.virtual_fields(GREAT_TRAIN_ROBBERY)

    # ``id`` is always present; the three views are each ``str | None``.
    print(f"ID:           {vf.id}")
    print(f"Full:         {vf.full}")
    print(f"Self-defined: {vf.self_defined}")
    print(f"Alias:        {vf.alias}")


if __name__ == "__main__":
    main()
