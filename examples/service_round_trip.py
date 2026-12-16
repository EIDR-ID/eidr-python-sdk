"""Create, modify, resolve, and delete a Video Service record.

Video Service writes are synchronous single-record operations (there is
no batch form) and are administrative: the registry decides per call
whether the caller's party and role are authorized. This example
creates a throwaway service on SANDBOX2, changes its display name,
resolves it with the typed ``resolve_service`` wrapper, and deletes it
in a ``finally`` block so nothing is left behind.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    EXAMPLE_ENABLE_WRITES=1 \\
    python -m examples.service_round_trip
"""

from __future__ import annotations

import os
import time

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


def _check_writes_enabled() -> None:
    if os.environ.get("EXAMPLE_ENABLE_WRITES") != "1":
        raise SystemExit("This example writes to SANDBOX2. Set EXAMPLE_ENABLE_WRITES=1 to run it.")


def _service(name: str, service_id: str | None = None) -> ServiceRecord:
    id_elem = f"<ID>{service_id}</ID>" if service_id else ""
    return ServiceRecord.from_xml(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<Service xmlns="http://www.eidr.org/schema"
         xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  {id_elem}
  <ServiceName><md:DisplayName>{name}</md:DisplayName></ServiceName>
  <Active>true</Active>
  <PrimaryAudioLanguage>en</PrimaryAudioLanguage>
  <DeliveryModel>Linear</DeliveryModel>
</Service>""".encode()
    )


def main() -> None:
    _check_writes_enabled()
    creds = _credentials()
    stamp = time.strftime("%Y%m%d%H%M%S")

    with Client(registries.SANDBOX2, creds) as client:
        created = client.create_service(_service(f"ZZ SDK Service {stamp}"))
        if not isinstance(created, ServiceRecord) or created.id is None:
            raise SystemExit(f"create_service returned {created!r}; expected a ServiceRecord.")
        service_id = str(created.id)
        print(f"Created {service_id}: {_name(created)}")

        try:
            # Modify: resolve the current body, change it, submit it back.
            current = client.resolve_service(service_id)
            if not isinstance(current, ServiceRecord):
                raise SystemExit(f"{service_id} resolved to {current!r}, not a ServiceRecord.")
            renamed = _service(f"ZZ SDK Service {stamp} (renamed)", service_id)
            client.modify_service(renamed)
            after = client.resolve_service(service_id)
            if isinstance(after, ServiceRecord):
                print(f"After modify: {_name(after)}")
        finally:
            client.delete_service(service_id)
            print(f"Deleted {service_id}")


if __name__ == "__main__":
    main()
