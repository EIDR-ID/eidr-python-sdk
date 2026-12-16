"""Resolve a single content record anonymously against the public RESOLVE registry.

The simplest possible end-to-end interaction with the SDK. No
credentials needed; uses the RESOLVE registry which is open for
anonymous resolution.

Run with::

    python -m examples.resolve_basic
"""

from __future__ import annotations

from eidr import Client, registries
from eidr.errors import EIDRNotFoundError

# The Great Train Robbery (1903) — a canonical EIDR test record,
# documented in the registry's reference materials. Stable since
# the registry's earliest days.
GREAT_TRAIN_ROBBERY = "10.5240/7791-8534-2C23-9030-8610-5"


def main() -> None:
    # Anonymous client — no credentials needed for public resolves.
    # Use the RESOLVE registry, which is the public read-only mirror.
    with Client(registries.RESOLVE) as client:
        try:
            record = client.resolve(GREAT_TRAIN_ROBBERY)
        except EIDRNotFoundError:
            print(f"Record {GREAT_TRAIN_ROBBERY} not found.")
            return

    # ContentRecord exposes typed accessors over the codec dict.
    print(f"ID:                {record.id}")
    print(f"Resource name:     {record.resource_name}")
    print(f"Release date:      {record.release_date}")
    print(f"Country of origin: {record.country_of_origin}")
    print(f"Original languages: {record.original_languages}")
    print(f"Structural type:   {record.structural_type}")
    print(f"Mode:              {record.mode}")
    print(f"Referent type:     {record.referent_type}")

    # The codec dict is also accessible for advanced inspection.
    print(f"\nCodec-dict top-level keys: {list(record.data.keys())}")


if __name__ == "__main__":
    main()
