"""Register several records in one batch request, then read each verdict.

A batch is 1–100 same-type operations in one ``<Request>``; every
batch is asynchronous. ``register_batch`` returns a ``BatchToken``
whose ``wait`` completes when every operation has a verdict and whose
``operation_results`` looks each operation up for its ID, details, and
duplicate candidates. Caller-defined ``operation_tokens`` let you
correlate results with your own identifiers (and look them up later
with ``status_lookup`` or cancel them with ``cancel_tokens``).

This example registers two throwaway in-development Shorts on
SANDBOX2, waits for the verdicts, and deletes them again in a second
batch. Splitting larger inputs into batches of at most
``MAX_BATCH_OPERATIONS`` (100) is the caller's job — the SDK does not
split.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    EXAMPLE_ENABLE_WRITES=1 \\
    python -m examples.batch_register
"""

from __future__ import annotations

import os
import time

from eidr import Client, Credentials, registries
from eidr.client import TokenStatus
from eidr.errors import EIDRTimeoutError
from eidr.models.content import ContentRecord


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


def _short(party_id: str, name: str) -> ContentRecord:
    return ContentRecord.from_xml(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<FullMetadata xmlns="http://www.eidr.org/schema"
              xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <BaseObjectData>
    <StructuralType>Abstraction</StructuralType>
    <Mode>AudioVisual</Mode>
    <ReferentType>Short</ReferentType>
    <ResourceName lang="en" titleClass="release">{name}</ResourceName>
    <OriginalLanguage mode="Audio" type="primary">en</OriginalLanguage>
    <AssociatedOrg idType="EIDRPartyID" organizationID="{party_id}" role="producer"/>
    <ReleaseDate>2026</ReleaseDate>
    <CountryOfOrigin>US</CountryOfOrigin>
    <Status>in development</Status>
    <ApproximateLength>PT1M</ApproximateLength>
    <Administrators><Registrant>{party_id}</Registrant></Administrators>
  </BaseObjectData>
</FullMetadata>""".encode()
    )


def main() -> None:
    _check_writes_enabled()
    creds = _credentials()
    stamp = time.strftime("%Y%m%d%H%M%S")

    with Client(registries.SANDBOX2, creds) as client:
        records = [_short(creds.party_id, f"ZZ SDK Batch {stamp} {i}") for i in range(2)]
        batch = client.register_batch(
            records,
            request_token=f"zz-sdk-{stamp}",
            operation_tokens=[f"zz-sdk-{stamp}-{i}" for i in range(2)],
        )
        print(f"Batch token: {batch.value}")

        try:
            batch.wait(timeout=120)
        except EIDRTimeoutError:
            print("Still pending after 120s; save batch.value and poll later.")
            return

        print(f"Operation tokens (submission order): {batch.operation_tokens()}")
        created: list[str] = []
        for result in batch.operation_results():
            label = result.user_token or "?"
            if result.status is TokenStatus.SUCCESS and result.id:
                print(f"  {label}: registered {result.id}")
                created.append(result.id)
            elif result.status is TokenStatus.SUCCESS:
                dups = ", ".join(d.id for d in result.duplicates) or "none listed"
                print(f"  {label}: duplicate of {dups}")
            else:
                print(f"  {label}: FAILED — {result.details}")

        if created:
            cleanup = client.delete_batch(created)
            cleanup.wait(timeout=120)
            statuses = [op.status_type for op in cleanup.operation_statuses()]
            print(f"Cleanup deletes: {statuses}")


if __name__ == "__main__":
    main()
