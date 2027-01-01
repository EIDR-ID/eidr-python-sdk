# Stability and Versioning

> **Path:** both   **Audience:** Anyone depending on the SDK who needs to know what's stable and how upgrades work.

The SDK follows semantic versioning and publishes a written stability
contract. This article explains what that means for your code and how
to read the version history.

## Semantic versioning

The SDK uses semver (`MAJOR.MINOR.PATCH`):

- **PATCH** (e.g. 1.1.0 → 1.1.1) — bug fixes, no new public surface,
  no breaking changes. Safe to take.
- **MINOR** (e.g. 1.0.x → 1.1.0) — additive, backward-compatible new
  surface (like the `eidr.mirror` module added in 1.1.0). Existing
  code keeps working.
- **MAJOR** (e.g. 1.x → 2.0) — may break the public contract. Read the
  upgrade notes before taking one.

The public API stability policy has been in effect since **1.0.0**.

## The stability contract

`STABILITY.md` in the SDK defines exactly what counts as public — the
symbols and behaviors covered by the semver promise — and what's
internal (and may change without notice). As a rule: documented client
methods, the record types and their documented accessors, the typed
error hierarchy, the mirror surface, and the codec entry points are
public. Anything prefixed with an underscore, or not documented, is
internal.

Catching a base exception class stays forward-compatible: the SDK may
raise a *more specific* subclass in a future version without that being
a breaking change. See [Error Handling](error-handling).

## Reading the version history

`CHANGELOG.md` records every release. Recent history:

- **1.5.0** — the first release from the public repository. Strict
  MovieLabs MDDF JSON: `to_mddf_json()`, `to_mddf_dict()`, and
  `from_mddf_json()` on the records, and `eidr.codecs.mddf` (see
  [Access Modes](access-modes-xml-json-objects)). `validate()` reports a
  missing `SeriesClass`, `SequenceNumber`, or `EditClass` in
  `report.warnings` instead of as an error, because the schema makes them
  optional. Fixes: Compilation records validate and `compilation_class`
  reads the registry's `md:CompilationClass`; `service_children()` fills
  `child_ids`.
- **1.4.0** — the `trust` extra: with it installed, the SDK verifies TLS
  with the operating system's trust store by default (`trust="certifi"`
  opts out), and `eidr.trust` covers a program's other HTTPS.
  `resolve()` is typed by view, so a type checker knows the alternate-ID
  views return `AlternateIDList`; `digital_typed()` is typed
  `DigitalTracks`. `RemoteSchemaSource` reads from
  `https://schema.eidr.org/`. `Credentials.from_json()` accepts a file
  saved with a byte-order mark. Many fixes from a full code review: XML
  with a DOCTYPE is refused, a registry URL without `:443` keeps its
  read-only guard, a misspelled `validate(mode=...)` raises instead of
  switching a check off, and more (see `CHANGELOG.md`). Behavior change,
  an operator-ruled exception recorded in `STABILITY.md`: the deprecated
  `set_service_parent()` raises `EIDRSDKPolicyError` without sending.
- **1.3.1** — the DOI kernel view is **temporarily unavailable**:
  `resolve()` and `resolve_xml()` refuse `ResolutionType.DOI_KERNEL`
  with `EIDRSDKPolicyError` until the registry's replacement DOI format
  ships (see [Resolving Records](resolving-records)). Fixes
  `BatchToken.operation_statuses()` raising `TypeError` on Python 3.11
  and 3.12 before the first poll. The `docs` install extra is removed;
  pip warns about it and installs the SDK anyway. Withdrawing the DOI
  kernel view in a patch release is an operator-ruled exception to the
  patch policy, recorded in `STABILITY.md`.
- **1.3.0** — rooted queries (`root_id=`), `extended_family=`, and
  traversal generation distances (`GraphResults`, `GraphRow`,
  `SeriesAncestry`); typed results for the alternate-ID, linked
  alternate-ID, and DOI kernel views; raw-XML read variants (`query_xml`,
  `graph_traversal_xml`, `modification_base_xml`); a typed status page
  (`parse_status_page`, `StatusPage`); `raise_for_status`;
  `TransportConfig(trust="system")` for networks that inspect TLS; your
  own account and ACL reads (`change_user_password`,
  `validate_credentials`, `resolve_user`, `acl_read`). Fixes:
  `graph_traversal()` now works against the live registry, and its
  filters filter. Behavior change: `from_xml()` raises
  `EIDRClientError` for an unreadable root instead of returning an
  empty record.
- **1.2.0** — batch writes (`register_batch` and friends, `BatchToken`),
  `cancel_tokens`, caller-defined user tokens on every content write,
  `resolve_party` / `resolve_service`, `find_parties` /
  `find_services`, and `Client(credentials=...)` using
  `Credentials.base_url`. Fixes: `ResolutionType.SELF` and `SIMPLE`
  now send the values the registry accepts (`SelfDefined`, `Simple`);
  the DOI-kernel view no longer raises; `rejected` (including
  canceled) and `duplicate` operations are terminal instead of
  pending until timeout; `parse("altids")` means the plain
  `AlternateIDs` view. See
  [Deferred Operations and Status Polling](deferred-operations-and-status).
- **1.1.2** — bug fix: a registry-rejected write (inner
  `OperationStatus` Code 4) was reported by `Token.poll()` /
  `operation_result()` as `PENDING` rather than `FAILURE`, hiding the
  rejection until the caller timed out. Terminal failures now resolve
  to `FAILURE`; see
  [Deferred Operations and Status Polling](deferred-operations-and-status).
- **1.1.1** — bug fixes, including an `AlternateID` codec round-trip
  fix (a resolve → modify → submit cycle could otherwise corrupt an
  Alt ID's `xsi:type`; see [Working with Alternate IDs](working-with-alt-ids)),
  canonical XSI attribute handling, and a docstring correction.
- **1.1.0** — added the read-only pull-mirror integration
  (`eidr.mirror`) plus wire-format conformance fixes transparent to
  callers.
- **1.0.1 / 1.0.0** — the first stable release (1.0.1 corrected a
  build artifact).

## Checking your version

```python
import eidr
print(eidr.__version__)
```

Pin a minimum in your dependencies when you rely on a feature added in
a specific release — for example, require `eidr>=1.1.0` if you use the
mirror, `eidr>=1.1.1` to be sure of the Alt ID round-trip fix, or
`eidr>=1.1.2` if your code must distinguish a rejected write from a
pending one, or `eidr>=1.2.0` for batch writes, token cancellation,
and the corrected resolution views, `eidr>=1.3.0` for rooted queries,
the raw-XML reads, or system trust, `eidr>=1.3.1` on Python 3.11
or 3.12 if you call `BatchToken.operation_statuses()` before polling,
`eidr>=1.4.0` for the `trust` extra and `eidr.trust`, or `eidr>=1.5.0`
for strict MDDF JSON and validation warnings.

## Related

- [Working with Alternate IDs](working-with-alt-ids)
- [Error Handling](error-handling)

## Reference

- [Client Method Reference](client-method-reference)
- [Documentation Map](documentation-map)

{include: inc-support-footer}
