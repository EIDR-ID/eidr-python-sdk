"""Submit an asynchronous write, then poll its token to completion.

Most writes are asynchronous by default: the registry accepts the
submission and hands back a ``Token``. This example shows the three
ways to reach the outcome — ``wait`` (blocking with backoff), ``poll``
(one round-trip), and the raw ``status_lookup`` primitive — and how to
read the verdict. The verdict is three-way: ``SUCCESS``, ``FAILURE``
(the registry rejected the operation; ``operation_statuses()`` says
why), or ``PENDING`` (no verdict yet, poll again later). A
``duplicate`` verdict is terminal SUCCESS with the candidate records
listed; a cancelled operation is terminal FAILURE (``rejected``).

The write is a registration of a throwaway in-development record on
SANDBOX2, cancelled straight away so nothing is left behind — the
cancellation itself is the terminal verdict we poll for.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    EXAMPLE_ENABLE_WRITES=1 \\
    python -m examples.token_polling
"""

from __future__ import annotations

import os
import time

from eidr import Client, Credentials, registries
from eidr.client import Token, TokenStatus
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


def _throwaway_record(party_id: str) -> ContentRecord:
    stamp = time.strftime("%Y%m%d%H%M%S")
    return ContentRecord.from_xml(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<FullMetadata xmlns="http://www.eidr.org/schema"
              xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <BaseObjectData>
    <StructuralType>Abstraction</StructuralType>
    <Mode>AudioVisual</Mode>
    <ReferentType>Short</ReferentType>
    <ResourceName lang="en" titleClass="release">ZZ SDK token polling {stamp}</ResourceName>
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

    with Client(registries.SANDBOX2, creds) as client:
        # An async write returns a Token immediately (BatchStatus "batch received").
        token = client.register(_throwaway_record(creds.party_id), immediate=False)
        if not isinstance(token, Token):
            raise SystemExit("Expected a Token from an immediate=False register().")
        print(f"Submitted; token = {token.value}")

        # Cancel it before it reaches de-duplication so the example
        # leaves nothing behind. The registry then reports the
        # operation as "rejected" / "cancelled" — a terminal verdict.
        cancelled = client.cancel_tokens([token.value])
        print(f"Cancelled: {cancelled.cancelled or 'nothing (already past de-duplication)'}")

        # 1. One non-blocking poll.
        print(f"poll() -> {token.poll()}")

        # 2. Block with exponential backoff, up to a deadline.
        try:
            status = token.wait(timeout=60)
        except EIDRTimeoutError:
            print("Still pending after 60s; save token.value and poll later.")
            return
        print(f"wait() -> {status}")

        # 3. Read the verdict and the reason.
        for op in token.operation_statuses():
            print(
                f"  operation {op.token}: code={op.status_code} "
                f"type={op.status_type!r} details={op.details!r}"
            )
            for dup in op.duplicates:
                print(f"    duplicate candidate {dup.id} score={dup.score}")

        if status is TokenStatus.SUCCESS:
            print(f"Registered as {token.result_id()}")
        elif status is TokenStatus.FAILURE:
            print("Terminal failure (expected here: the write was cancelled).")

        # 4. The raw primitive underneath poll()/wait(): the parsed envelope.
        envelope = client.status_lookup(token.value)
        print(f"status_lookup envelope code={envelope.status_code} type={envelope.status_type!r}")


if __name__ == "__main__":
    main()
