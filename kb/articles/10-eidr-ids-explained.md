# EIDR IDs Explained

> **Path:** both   **Audience:** Anyone who needs to read, validate, or construct EIDR identifiers.

Every EIDR identifier is a DOI with a registry-specific prefix and a
structured suffix. Understanding the shape lets you recognize which
registry an ID belongs to and catch typos before you ever make a call.

## The structure

{include: inc-id-format}

## The check character

The final character of a Content ID is not data — it's an ISO 7064
Mod 37,36 **check character** computed over the 20 hex digits of the suffix (the
prefix, the `/`, and the hyphens are not included). Its
job is to catch transcription errors: change one digit and the check
character no longer matches.

The SDK validates the check character when you parse an `EIDRID`, so a
mistyped Content ID is rejected locally before any network call:

```python
from eidr import EIDRID
from eidr.errors import EIDRIDFormatError

good = EIDRID.parse("10.5240/7791-8534-2C23-9030-8610-5")   # ok
try:
    bad = EIDRID.parse("10.5240/7791-8534-2C23-9030-8610-0")  # wrong check char
except EIDRIDFormatError as exc:
    print("rejected:", exc)
```

SDK methods accept a plain string and pass it to the registry without
checking it. Use `EIDRID.parse()` to catch a mistyped ID, such as a
wrong check character, before the request. `EIDRID.parse(s,
verify_check=False)` checks only the shape, `EIDRID.from_any()` also accepts
the filename and URN forms, and a parsed ID's `.category` (an `IDCategory`:
`CONTENT`, `PARTY`, `SERVICE`, or `USER`) and `.is_content` tell you
which registry it belongs to.

## The three registries' shapes

- **Content** (`10.5240`): a 20-hex-character suffix in five
  four-character groups, plus the check character. This is the
  longest ID because it identifies works down to specific versions.
- **Party** (`10.5237`): an 8-hex-character suffix in two groups. No
  check character.
- **Video Service** (`10.5239`): an 8-hex-character suffix in two
  groups. No check character.

A `10.5238` prefix appears only in **User IDs**, which are used for
credentials, never for registry records. See
[Credentials and Authentication](credentials-and-auth).

## Aliases and permanence

EIDR IDs are permanent — once issued, they never change or disappear.
When two records turn out to describe the same thing, one is *aliased*
to the other: the aliased ID still resolves, but it points you to the
surviving record. By default the SDK follows aliases automatically
when you resolve. See [Resolving Records](resolving-records) and
[Promoting, Deleting, and Aliasing](promote-delete-alias).

## Prerequisites

- [What Is EIDR?](what-is-eidr)

## Next steps

- [The EIDR Data Model](the-data-model)

## Related

- [Resolving Records](resolving-records)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
