"""Find video services by name, from the catalog, and by query expression.

The Video Service registry (``10.5239/…`` IDs) has three typed query
helpers:

1. ``find_services_by_name`` — substring search over the open service
   namespace. An empty name is allowed and means "everything that
   passes the active filter" (the legacy ServiceTool default).
2. ``find_services_from_catalog`` — the same search over EIDR's
   curated catalog.
3. ``find_services`` — a registry query expression, for example
   ``(/Service/ServiceName/DisplayName tv)``.

Service query results are always full ``ServiceRecord`` bodies; the
registry ignores an ID-only request for services.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    python -m examples.find_services
"""

from __future__ import annotations

import os

from eidr import Client, Credentials, registries
from eidr.models.service import ServiceRecord


def _name(svc: ServiceRecord) -> str:
    return svc.service_name.display_name if svc.service_name else "?"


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
        # 1. By name. active_filter is "active" by default; "all" widens it.
        by_name = client.find_services_by_name("BBC", active_filter="all", page_size=5)
        print(f"=== by name: {by_name.total_matches} match(es) ===")
        for svc in by_name.service_records:
            print(f"  {svc.id}  {_name(svc)}")

        # 2. From the curated catalog.
        catalog = client.find_services_from_catalog("BBC", page_size=5)
        print(f"\n=== from catalog: {catalog.total_matches} match(es) ===")
        for svc in catalog.service_records:
            print(f"  {svc.id}  {_name(svc)}")

        # 3. By expression. The grammar is the registry's own.
        by_expr = client.find_services("(/Service/ServiceName/DisplayName tv)", page_size=5)
        print(f"\n=== by expression: {by_expr.total_matches} match(es) ===")
        for svc in by_expr.service_records:
            print(f"  {svc.id}  {_name(svc)}")


if __name__ == "__main__":
    main()
