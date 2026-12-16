"""Register a content record, then modify it via modification_base.

Demonstrates the M10 v2 workflow:

1. Register a new record (creates one in the sandbox, gets an ID).
2. Fetch its modification base (the registry's pre-filled record body
   suitable for use as a starting point in a subsequent modify).
3. Mutate the modification base locally.
4. Submit the modify operation.

Then deletes the test record at the end so we don't pollute the
sandbox with throwaway data.

**This example is destructive** — it creates and deletes a record.
Set ``EXAMPLE_ENABLE_WRITES=1`` to run; otherwise the example exits
without doing anything.

Run with::

    EIDR_USER_ID=10.5238/myuser \\
    EIDR_PARTY_ID=10.5237/AAAA-BBBB \\
    EIDR_PASSWORD=<pw> \\
    EXAMPLE_ENABLE_WRITES=1 \\
    python -m examples.register_and_modify
"""

from __future__ import annotations

import os

from eidr import Client, Credentials, registries
from eidr.models.content import ContentRecord
from eidr.models.enums import CreationType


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
        raise SystemExit(
            "This example creates and deletes a content record. Set EXAMPLE_ENABLE_WRITES=1 to run."
        )


def _build_test_record(party_id: str) -> ContentRecord:
    """Build a minimal Basic content record for the round-trip test."""
    xml = (
        '<FullMetadata xmlns="http://www.eidr.org/schema" '
        'xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">'
        "<BaseObjectData>"
        "<StructuralType>Performance</StructuralType>"
        "<Mode>AudioVisual</Mode>"
        "<ResourceName>SDK Test Movie (delete me)</ResourceName>"
        "<OriginalLanguage>en</OriginalLanguage>"
        f'<AssociatedOrg idType="eidrPartyID" '
        f'organizationID="{party_id}" role="registrant"/>'
        "<ReleaseDate>2026</ReleaseDate>"
        "<CountryOfOrigin>US</CountryOfOrigin>"
        "<Status>valid</Status>"
        "<ReferentType>CreateBasic</ReferentType>"
        "</BaseObjectData>"
        "</FullMetadata>"
    )
    return ContentRecord.from_xml(xml.encode())


def main() -> None:
    _check_writes_enabled()
    creds = _credentials()

    with Client(registries.SANDBOX2, creds) as client:
        # Step 1: Register a new record.
        print("Step 1: registering test record...")
        record = _build_test_record(creds.party_id)
        registered = client.register(record, immediate=True)
        if registered is None or hasattr(registered, "value"):
            raise SystemExit(
                "Registration returned None or a Token (async write); "
                "this example expects an immediate ContentRecord response."
            )
        asset_id = str(registered.id)
        print(f"  Registered as: {asset_id}")

        try:
            # Step 2: Fetch the modification base. The registry returns
            # the record body in a shape suitable for use as a Modify
            # starting point.
            print(f"\nStep 2: fetching modification base for {asset_id}...")
            base = client.modification_base(asset_id, creation_type=CreationType.Basic)
            print(f"  Modification base: id={base.id}, name={base.resource_name}")

            # Step 3: Mutate locally. This is a placeholder — in real
            # usage you'd update specific fields via the codec dict.
            # Here we just confirm the round-trip works.
            print(
                "\nStep 3: round-tripping through modify "
                "(no actual field changes — just exercising the workflow)..."
            )

            # Step 4: Submit. The SDK routes the BaseObjectData-rooted
            # record through _record_to_creation_inner correctly
            # (M10 v2 fix).
            modified = client.modify(base, immediate=True)
            print(f"  Modify acknowledged: {modified}")

        finally:
            # Always clean up — even if the modify path raises.
            print(f"\nCleanup: deleting test record {asset_id}...")
            client.delete(asset_id)
            print("  Deleted.")


if __name__ == "__main__":
    main()
