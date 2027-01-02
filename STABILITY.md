# EIDR Python SDK — API Stability Contract

This document defines what counts as the public API, what's
internal, and what stability guarantees the SDK provides.

This contract has been in effect since **`1.0.0`**. Earlier beta
releases (`0.1.0b1` through `0.1.0b3`) broke parts of this surface;
that timeline is retained below as an audit trail.

Breaking changes to anything documented here require a major-version
bump (2.0.0). Additive, backward-compatible surface (such as the
`eidr.mirror` module added in `1.1.0`) ships in minor versions.

## Breaking changes by version (beta and RC)

If you've been tracking pre-`1.0.0` releases, this is the audit
trail. If you're starting fresh from `0.1.0rc1`, you can skip
this section.

**`0.1.0b2`:**

- `find_parties_by_name`, `find_parties_from_catalog`,
  `find_services_by_name`, `find_services_from_catalog` and their
  async mirrors now return typed `PartyQueryResults` /
  `ServiceQueryResults` instead of raw `ParsedResponse`.
- `creation_type` is now a required keyword argument to
  `modification_base()`. Use `modification_base_auto(asset_id)`
  for resolve-then-infer when the type isn't known statically.

**`0.1.0b3`:**

- `include_alt_names` removed from `Client.find_services_by_name`
  and its async mirror. Per `service.xsd`, services don't have
  alternate-name search — the kwarg never worked correctly
  (registry rejected it with `Code 9 syntax error`).

**`0.1.0rc1`:**

- Default `active_filter` changed from `"all"` to `"active"`
  across all four query helpers. Pass `active_filter="all"`
  explicitly to opt into the previous behavior. Matches Java SDK
  default behavior.
- `Client.service_children` and `AsyncClient.service_children`
  now return `ServiceChildrenResults` instead of `ParsedResponse`.
  Callers who relied on `result.status_code == 0` should now
  check `result.raw_response.status_code == 0`.

## Changes by version (1.0.0 and later)

These releases are backward-compatible. No breaking changes; the
entries record additive surface and corrected behavior. The one
exception is `1.3.1`, recorded under its entry: an operator-ruled
withdrawal of the DOI kernel view.

**`1.0.1`:**

- Republish of `1.0.0` with corrected build artifact (the `1.0.0`
  wheel was built from stale source). No API differences from the
  intended `1.0.0`.

**`1.1.0`:**

- **Added:** the `eidr.mirror` module — read-only pull-mirror
  integration (`parse_txns`, `iter_dump_records`, `MirrorClient`,
  `AsyncMirrorClient`, and their supporting types). Additive; no
  change to existing surface.
- **Fixed (wire-format, transparent to callers):** content `Modify`
  posts to `/register/` (was `/modify/`); token status lookup uses
  `/status/token/{token}` with pagination; the request envelope's
  `doi:` namespace URI corrected; the XML declaration is prepended
  to POST payloads; service create/modify multipart field names
  corrected. These align the SDK with the registry's documented
  contract and do not change any Python signature or return type.
- **Note:** `set_service_parent` was documented as unverified
  against a live registry (the operation is absent from the
  Administrative API Reference). Verified absent on 2026-09-12 and
  deprecated in 1.2.0 (see below).

**`1.2.0`:**

- **Changed (behavior):** the user-ID suffix accepted by `EIDRID` is
  schema 2.7.0 `userDOIType` — 3–32 characters of `[0-9a-zA-Z_#.\-()]`.
  Names of 1–2 or 33–64 characters that the old pattern accepted are now
  refused (the registry refused them anyway); `#`, `(`, `)` are now
  accepted. Unreleased at the time of the change, so no deprecation
  period applies.
- **Added:** batch writes (`register_batch`, `modify_batch`,
  `delete_batch`, `promote_batch`, `alias_batch`,
  `add_relationship_batch`, `remove_relationship_batch`,
  `replace_relationship_batch`, `submit_batch`) returning `BatchToken`
  / `AsyncBatchToken`, with `BatchPoll`, `BatchStatus`,
  `DuplicateCandidate`, and `CancellationResult`; `cancel_tokens`;
  `request_token` / `operation_token` keywords on the single-operation
  writes; `resolve_party` / `resolve_service` (documented since 1.0,
  now present); `find_parties` / `find_services`;
  `ResolutionType.ALTERNATE_IDS` and `ResolutionType.SIMPLE`;
  `Client(registry=None, credentials=...)` honouring
  `Credentials.base_url`; `registries.by_url`;
  `remove_relationship(target_id=)`; new fields on
  `OperationStatusEntry` and `OperationResult`. All additive.
- **Changed (behavior, same signatures):** token verdicts follow the
  registry's operation `Type` table — `rejected` (including a
  canceled write) and `duplicate` are terminal (FAILURE and SUCCESS
  respectively) where they previously stayed PENDING until timeout.
  `ResolutionType.parse("altids")` means the plain `AlternateIDs`
  view. Party / Service IDs accept only the `Full` and `DOIKernel`
  views.
- **Fixed (wire values):** `ResolutionType.SELF` → `SelfDefined`,
  `ResolutionType.SIMPLE` (alias `SIMPLE_METADATA`) → `Simple`; the
  registry rejected the 1.0–1.1 values. `resolve_xml` accepts the
  `<kernelMetadata>` root. The member *names* `SELF` and
  `SIMPLE_METADATA` are unchanged; only the wire strings moved.
  `RelationshipType` now matches the schema's five-value
  `targetRelationshipType`: `SUPPLEMENTAL` (`SupplementalRelationship`)
  added, `ADJUNCT` kept as its alias, `LANGUAGE` removed — the removed
  member and the old `ADJUNCT` value were rejected by the registry, so
  no working code depended on them. A successful `<AdminResponse>`
  no longer raises.
- **Changed (behavior):** `delete_party`, `alias_party`,
  `activate_party`, `deactivate_party`, `change_party_password`,
  `delete_service`, `alias_service`, and `set_service_parent` now raise
  the typed registry exception when the registry refuses the write;
  they returned `None` regardless before. `service_parent` returns
  `None` on `Code 18 no parent` and `service_children` an empty result
  on `Code 19 no children` instead of raising. `ContactInfo.to_codec`
  emits `md:`-prefixed keys (the wire form); `from_codec` reads both.
  `EIDRID` accepts the `superparty` party suffix.
- **Deprecated:** `set_service_parent` (sync and async). Verified on
  sandbox2 (2026-09-12) that `POST /service/parent/{id}?parent=` answers
  `Code 3 invalid request`: the registry has no reparent-service
  operation. The method still sends the request and raises the
  rejection, emits `DeprecationWarning`, and is removed in 2.0. Set the
  service record's `Parent` and call `modify_service`.
- **Added:** `parse_response` and `ParsedResponse` are exported from
  `eidr.client` (the `resolve_xml` docstring and README already named
  `eidr.client.parse_response`; it was importable only from a private
  module).
- **Note:** user and ACL administration (`/user/*`, `/permissions/*`)
  and the system endpoints remain out of the public surface; they are
  proposed for a later release.

**Between 1.2.0 and 1.3.0:**

- **No public API change.** `CreationType` keeps its nine members.
  `Composite` and `Interactive` were briefly added on a report that the
  enum did not cover `bulk.xsd`, then removed: the ReferentTypes for
  `Composite` and `Interactive Material` are defined in the schema but
  not active in the registry (operator ruling, 2026-09-22), so both are
  out of scope. The enum tracks what the registry implements. The
  omission is now documented in the docstring and pinned by tests so it
  is not re-added.
- **Not changed:** `CreationType.Alias`, which the schema does not list
  among the creation types. It is kept because `build_create` refuses it
  by name; removing it would drop a guard, not tidy an enum.

**`1.3.0`:**

- **Added:** the administrative surface — users (`resolve_user`,
  `list_users`, `create_user`, `modify_user`, `reparent_user`,
  `activate_user`, `deactivate_user`, `change_user_password`,
  `validate_credentials`), ACLs (`acl_read`, `acl_add`, `acl_remove`,
  `acl_clear`, `AclType`), `set_party_roles`, and the two verified
  system reads (`system_status`, `system_sql`); the `UserRecord` model
  and `eidr.parse()` dispatch for a `<User>` root; the
  `CredentialValidation` and `SystemStatus` result types. All additive.
- **Note:** these are administrative and mostly Superparty-only. They
  sit behind `enforce_superparty_gate` exactly as the Party writes do,
  and the gate remains a usability check rather than a security
  boundary — the registry decides. Which methods are gated is listed in
  `CHANGELOG.md` and asserted by a test.
- **Not added:** `system_reset`, `system_mirror`, `system_readonly`,
  `force_token_status` — unverified and state-changing; see the
  changelog.
- **Added:** query and traversal arguments — `root_id=` and
  `extended_family=` on `query`, `iter_query`, `iter_query_ids`;
  `extended_family=` and `id_only=` on `graph_traversal`. All keyword
  with defaults that preserve the previous behavior.
- **Changed, non-breaking:** `graph_traversal` returns `GraphResults`
  instead of `QueryResults`. `GraphResults` **is a** `QueryResults`, so
  `records`, `ids`, `current_size` and `total_matches` behave as
  before; it adds `rows` (per-result generation distances) and
  `series_ancestry`. Callers annotating the return as `QueryResults`
  remain correct.
- **Fixed, behavior-changing in the caller's favor:**
  `graph_traversal` previously raised `EIDRProtocolError` on every
  traversal that returned a record, because it looked for a
  `<QueryResults>` wrapper the registry does not send; and its three
  filter arguments emitted element names the registry rejects with
  Code 9. Both are corrected. Nothing that worked before stops
  working — these paths could not succeed.
- **Added:** `QueryResults.raw_response`.
- **Added:** raw-XML read variants `query_xml`, `graph_traversal_xml`,
  `modification_base_xml`. Each checks the status envelope before
  returning bytes. `modification_base_xml` is **not** interchangeable
  with `modification_base`: the parsed form injects the `<ID>` the
  registry omits, the bytes do not carry one.
- **Added:** `StatusPage`, `RequestEcho`, `parse_status_page()`. A
  parser function rather than a changed return type — `status_lookup`
  and its three siblings still return `ParsedResponse`, because
  changing a public return type needs a major version.
- **Added:** `raise_for_status()` — `parse_response`'s status check
  without its root-element check, for a caller holding a response the
  SDK has no typed method for.
- **Added:** typed models for the last three bytes-only resolutions —
  `AlternateIDList`, `LinkedAlternateIDList`, `KernelMetadata`, with
  their component types. Every `ResolutionType` member now has a
  model, so `resolve()` accepts all eight and `eidr.parse()` dispatches
  their roots. `resolve_xml()` is unaffected.
- **Added:** `TransportConfig.trust` (`"certifi"` default, or
  `"system"`) and `TransportConfig.ca_bundle`. The default is
  unchanged, so existing configurations behave exactly as before.
  Contradictory combinations now raise `ValueError` at construction.
- **Changed, and the one place a working call can now fail:**
  `ContentRecord.from_xml()` and the Party, Service and User
  equivalents refuse a root the model cannot read, instead of
  returning a record whose every accessor answers `None`. Code that
  passed a request or response **envelope** and read empty fields from
  the result now raises `EIDRClientError`. That code was not working,
  but it was not failing either, so the change is called out here
  rather than filed under "fixed". Pass the record element from inside
  the envelope. The readable root set is deliberately wider than the
  writable one.

**`1.3.1`:**

- **Withdrawn, temporarily, and an exception to the version policy:**
  the DOI kernel view. `resolve()` and `resolve_xml()` refuse
  `ResolutionType.DOI_KERNEL` for every record kind with
  `EIDRSDKPolicyError` (`policy="doi_kernel_unavailable"`) before any
  request is sent. By the version policy below this is a behavioral
  change that can break a caller, which needs a major version. The
  operator ruled on 2026-11-24 to ship it in a patch: the registry is
  replacing its DOI resolution format, and the view returns when the
  SDK supports the new one. No public symbol is removed:
  `ResolutionType.DOI_KERNEL`, its shorthands, and `KernelMetadata`
  with its component types all remain, and `KernelMetadata` still
  parses kernel XML a caller holds.
- **Fixed:** `BatchToken.operation_statuses()` before the first poll
  raised `TypeError` on Python 3.11 and 3.12.
- **Changed, non-breaking:** an invalid User ID suffix's error message
  names the schema's `userDOIType` set. Messages are not part of the
  contract; recorded because it is visible.
- **Removed:** the `docs` optional-dependency extra (it installed only
  Sphinx). pip warns about a missing extra and installs without it.

**`1.4.0`:**

- **Changed, typing only (operator ruling D24, 2026-12-04):** annotations
  corrected to match what the code already returns. `resolve()` (sync and
  async) gains overloads: the record views are typed `ContentRecord |
  PartyRecord | ServiceRecord | AliasContinuation`, the alternate-ID views
  `AlternateIDList` or `LinkedAlternateIDList`, the DOI kernel view
  `KernelMetadata` (each with `AliasContinuation`), and any other string
  the union of all of them. `ManifestationInfo.digital_typed()` is typed
  `DigitalTracks | None` instead of `object | None`. No runtime return
  changes. The operator ruled that such corrections are typing fixes,
  allowed in a minor release; a strictly typed caller may need an
  `isinstance` check the runtime always needed.
- **Changed, an exception to the version policy:** `set_service_parent()`
  (sync and async) refuses with `EIDRSDKPolicyError`
  (`policy="service_reparent_unsupported"`) before any request is sent.
  Until now it sent `POST /service/parent/{id}` and raised the registry's
  `Code 3 invalid request` as `EIDRValidationError`. A changed exception
  type is a behavioral change that needs a major version by the policy
  below; the operator ruled on 2026-12-04 (D25) to ship it in a minor. The
  method has been deprecated since 1.2.0, the registry has no such
  operation, so no call could ever succeed, and no portfolio program calls
  it. It still emits `DeprecationWarning` and is removed in 2.0.
- **Added:** the `trust` extra and the public module `eidr.trust`
  (`ssl_context`, `inject`, `is_available`, `is_injected`). Additive.
- **Changed:** `TransportConfig.trust` gains the value `"auto"` and
  defaults to it (operator ruling 2026-12-02). Without `truststore`
  installed, `"auto"` is certifi, so nothing changes for an install
  without the extra. With it, the default verifier becomes the operating
  system's trust store; `trust="certifi"` restores the previous behavior.
- **Added:** the system controls `system_reset`, `system_mirror`,
  `system_readonly`, and `force_token_status`, on both clients, behind
  the Superparty gate; the `PendingAcknowledgement` result type; and
  `SystemStatus.is_read_only` and `SystemStatus.is_mirroring`. All
  additive. `is_mirroring` is a new dataclass field with a default,
  placed last, so existing keyword or positional construction of
  `SystemStatus` is unaffected.
- **Fixed:** `SystemStatus.exceptions` now counts an `<Exception>` that
  has child elements and no text of its own, so `healthy` no longer
  reads `True` for a registry reporting one.

**`1.5.0`:**

- **Added:** `eidr.codecs.mddf` and the records' `to_mddf_dict`,
  `to_mddf_json`, and `from_mddf_json`. Additive. Their output follows a
  draft specification and may change with it (see "Codec layer").
- **Added:** `ValidationReport.warnings` and
  `ValidationReport.add_warning()`. `warnings` is a new dataclass field
  with a default, placed last, so existing keyword or positional
  construction is unaffected. Iteration, `len()`, truthiness, and
  `raise_if_errors()` still see errors only.
- **Changed (operator ruling, 2026-12-31):** `validate()` reports a
  missing `SeriesClass`, `SequenceNumber`, or `EditClass` as a warning
  (`content.optional_field.missing`) instead of a
  `content.required_field.missing` error. The schema makes all three
  optional, and registered records lack them. A report can only get
  shorter: no record that passed before fails now.
- **Fixed:** a batch token's `wait()` and `operation_results()` no longer
  return at the first refused operation while others are pending.
  `BatchPoll.status` stays PENDING until every operation the token
  submitted is listed with a verdict, as `BatchPoll.terminal` and
  `BatchToken` always documented. A caller that polled a batch by hand
  and stopped at the first FAILURE now sees PENDING until the batch is
  done; `BatchPoll.operations` still shows each refusal as it happens.
- **Fixed:** `ServiceChildrenResults.child_ids` holds each child's ID when
  the registry sends full records, as its docstring always said. It was
  empty against the live registry. Extraction from this endpoint remains
  heuristic (see "Heuristic-based behavior").
- **Fixed:** `CompilationInfo.compilation_class` and
  `has_other_inclusions` read `md:CompilationClass`, and `validate()`
  finds it; both had missed every Compilation the registry returned.
- **Removed:** four unpublished schema files from the bundled set (see the
  CHANGELOG); `BundledSchemaSource().read()` on one of their names raises
  `FileNotFoundError`.

**Unreleased (after 1.5.0):**

- **Fixed:** `find_empty_tags()` and `strip_empty_tags()` leave an empty
  `md:InternalTrackReference` alone, so `validate()` no longer flags it and
  stripping no longer removes it. The registry requires a single empty one
  on a container track with no reference. Fewer findings, never more.

## Public API surface

These are the symbols and behaviors that callers can rely on
remaining stable across 1.0.x patch releases. Any breaking change
to anything in this section requires a major-version bump (2.0.0).

### Top-level package

Everything reachable via `from eidr import …`:

- **Clients:** `Client`, `AsyncClient`. Their constructor signatures
  and the named methods enumerated below.
- **Credentials:** `Credentials`, `from_aws_secret`, `from_env`.
- **Registry constants:** `registries.SANDBOX1`, `registries.SANDBOX2`,
  `registries.RESOLVE`, `registries.PRODUCTION`. The
  `registries.Registry` dataclass.
- **Tokens:** `Token`, `AsyncToken`, `TokenStatus`.
- **Models:** `ContentRecord`, `PartyRecord`, `ServiceRecord`. Their
  documented accessor properties (`.id`, `.resource_name`, etc.) and
  `from_xml` / `to_xml` round-trip methods.
- **Enums:** `CreationType`, `ReferentType`, `Mode`, `Status`,
  `StructuralType`. Their member values are stable.
- **Errors:** the typed exception hierarchy rooted at `EIDRError`.
  Code paths may newly raise a *more specific* subclass; callers
  should always catch the most specific class they want to handle.
- **Result wrappers:** `QueryResults`, `PartyQueryResults`,
  `ServiceQueryResults`, `ServiceChildrenResults`,
  `OperationStatusEntry`, `DuplicateCandidate`, `OperationResult`,
  `BatchPoll`, `BatchStatus`, `CancellationResult`,
  `CredentialValidation`, `SystemStatus`, `PendingAcknowledgement`.
  Their documented
  fields and the `from_response` / `from_element` constructors.

### Client methods

All `Client` and `AsyncClient` methods documented in the README's
"Implementation status" section are stable. The async surface is an
exact mirror of sync; stability guarantees apply equally to both.

**Read paths:** `resolve`, `resolve_xml`, `resolve_party`,
`resolve_service`, `resolve_altid`, `resolve_altid_xml`, `query`,
`iter_query`, `iter_query_ids`, `find_parties`,
`find_parties_by_name`, `find_parties_from_catalog`, `find_services`,
`find_services_by_name`, `find_services_from_catalog`, `party_query`,
`service_query` (escape hatch), `graph_traversal`, `service_parent`,
`service_children`, `modification_base`, `modification_base_auto`,
`status_lookup`, `status_lookup_by_user`,
`status_lookup_by_registrant`, `status_lookup_superparty`,
`iter_status_by_user`, `iter_status_by_registrant`,
`iter_status_superparty`, `iter_status_by_token`, `virtual_fields`,
`query_xml`, `graph_traversal_xml`, `modification_base_xml`.

**Write paths:** `register`, `match`, `modify`, `delete`, `alias`,
`promote`, `add_relationship`, `remove_relationship`,
`replace_relationship`, `cancel_tokens`, `create_party`,
`modify_party`, `delete_party`, `alias_party`, `activate_party`,
`deactivate_party`, `change_party_password`, `create_service`,
`modify_service`, `delete_service`, `alias_service`.

**Administrative paths (Superparty-gated except where the registry
allows otherwise):** `resolve_user`, `list_users`, `create_user`,
`modify_user`, `reparent_user`, `activate_user`, `deactivate_user`,
`change_user_password`, `validate_credentials`, `acl_read`, `acl_add`,
`acl_remove`, `acl_clear`, `set_party_roles`, `system_status`,
`system_sql`, `system_reset`, `system_mirror`, `system_readonly`,
`force_token_status`.

**Batch write paths:** `register_batch`, `modify_batch`,
`delete_batch`, `promote_batch`, `alias_batch`,
`add_relationship_batch`, `remove_relationship_batch`,
`replace_relationship_batch`, `submit_batch`, and the `BatchToken` /
`AsyncBatchToken` methods `poll`, `batch_poll`, `wait`,
`operation_tokens`, `operation_statuses`, `operation_results`,
`cancel`, `to_async`. The batch size limit (100) and the rule that a
batch is never split are part of the contract.

### Tracing and configuration

- `TransportConfig`, `TraceSink` interface, the `FileSink` /
  `ListSink` / `LoggerSink` implementations, and `TraceRecord`'s
  documented fields.
- The keyword arguments to `Client.__init__` (`registry` — optional
  since 1.2.0 when `credentials.base_url` is set — `credentials`,
  `transport_config`, `tracing`, `superparty_id`,
  `enforce_superparty_gate`).
- The constant `eidr.client.DEFAULT_SUPERPARTY_ID`, the
  `superparty_id` default (since 1.4.0).

### Result and view types

- `QueryResults` and its documented fields, including
  `raw_response` (1.3.0).
- `GraphResults` (a `QueryResults`), `GraphRow` and `SeriesAncestry`,
  with their documented fields and `GraphRow.distance` (1.3.0).
- `StatusPage`, `RequestEcho` and the `parse_status_page()` function,
  with `has_more_pages`, `all_terminal` and `pending` (1.3.0).
- `AlternateIDList`, `LinkedAlternateIDList`, `LinkedAlternateID`,
  `LinkedURL`, `KernelMetadata` and its component types
  (`KernelIdentifier`, `KernelURI`, `KernelName`, `KernelAgent`,
  `KernelLinkedCreation`, `KernelReferentCreation`,
  `KernelReferentParty`), with their documented accessors (1.3.0).
  `KernelMetadata` types the subset of `doi.xsd` the registry sends;
  anything beyond it stays reachable through `.data` and is
  explicitly *not* guaranteed field-by-field.
  Since 1.3.1 the SDK does not request the DOI kernel view (see the
  `1.3.1` entry); the parser and its accessors remain.
- `raise_for_status()` (1.3.0).
- `OperationResult`, `OperationStatusEntry`, `DuplicateCandidate`,
  `BatchStatus`, `CancellationResult`, `CredentialValidation`,
  `SystemStatus`, `PendingAcknowledgement`, `PartyQueryResults`,
  `ServiceQueryResults`, `ServiceChildrenResults`.

### Pull mirror (read-only)

- `eidr.mirror`: `parse_txns`, `iter_dump_records`, and the
  `MirrorClient` / `AsyncMirrorClient` constructors and their
  documented methods (`latest`, `fetch`, `iter_transactions`).
- The record types `MirrorTransaction`, `MirrorBatch`,
  `MirrorPartySummary`, `MirrorServiceSummary`, `DumpRecord`, and
  the `MirrorStream` / `MirrorAction` / `DumpKind` enums, with their
  documented fields and access-mode methods (`xml`, `json`,
  `record`, and the typed accessors).

### Codec layer

- `eidr.codecs.xml`: `parse_xml` / `to_xml` / `to_xml_canonical` /
  `to_codec_dict` / `from_codec_dict`, plus `CodecDict` /
  `CodecValue` type aliases.
- `eidr.codecs.json`: `to_json` / `from_json` / `to_json_dict` /
  `to_canonical_string` / `to_canonical_bytes`.
- The codec-dict shape itself: nested dicts/lists/strings; scalar
  values lifted from single-occurrence elements; lists for
  multi-occurrence; `_xmlns` for namespace metadata.
- `eidr.codecs.EIDR_MULTI_LOCAL` and `EIDR_MULTI_QUALIFIED`, the
  bundled cardinality maps. `EIDR_MULTI_ELEMENTS` is the same object as
  `EIDR_MULTI_LOCAL` under its older name: importable through 1.x and
  slated for removal in 2.0. The deprecated `method="c14n11"` alias of
  `to_xml_canonical` (it has always produced C14N 2.0 bytes) emits a
  `DeprecationWarning` and is likewise slated for removal in 2.0.
- `eidr.codecs.mddf` (`xml_to_mddf_dict`, `xml_to_mddf_json`,
  `mddf_json_to_xml`, `SPEC_VERSION`, `MddfProfile`) and the records'
  `to_mddf_dict` / `to_mddf_json` / `from_mddf_json` (1.5.0). Their
  **signatures** are stable. Their **output** follows the MovieLabs MDDF
  JSON Encoding Best Practice as eidr-core's `specs/mddf-json.md` states
  it, at the version in `eidr.codecs.mddf.SPEC_VERSION`. When that version
  changes, the output may change in a minor release, with the new
  `SPEC_VERSION` and a CHANGELOG entry; this is not a breaking change.
  Store `SPEC_VERSION` with any strict JSON you keep. Until MovieLabs
  publishes v1.0 final, the practice is a draft. The round trip is
  promised at the JSON level: XML to JSON to XML to JSON is a fixed point
  (as parsed JSON; in the API profile, within three round trips when an
  element ends up empty). The XML comes back with the same content, not
  the same bytes: children in schema order, `<X/>` for an empty value,
  edge white space trimmed. Equality of a record after a round trip is
  not promised (it holds for every registry record the test suite
  carries, from the standalone form).

### Out-of-scope (stable-but-not-guaranteed)

These behaviors *will* keep working, but the SDK doesn't formally
promise byte-for-byte equivalence with prior releases:

- Specific XML serialization byte ordering (we promise
  infoset-equivalent round-trips, not byte-identical).
- Specific error message wording (we promise exception *types*).
- Specific log/trace formatting (we promise the structured fields).

### Heuristic-based behavior

The following surfaces depend on registry response *shapes* that
aren't pinned by the published XSDs and may evolve. We make best
efforts to keep them working but they're not part of the formal
stability contract:

- **`Client.service_parent` root-vs-missing disambiguation.** The
  registry returns `Code 4 not found` both when a queried Service
  ID has no parent (it's at the root of its hierarchy) and when
  the queried Service ID itself doesn't exist. The SDK
  distinguishes the two by inspecting `EIDRNotFoundError.details`:
  Details mentioning "parent" → root case (returns `None`); Details
  mentioning the queried ID → missing case (re-raises). If the
  registry's Details text changes wording, the heuristic may revert
  to re-raising in the root case until the SDK is updated to
  recognize the new wording. Callers can always inspect the
  exception themselves and decide.
- **`ServiceChildrenResults` extraction.** The wire shape of
  `/service/children/` isn't pinned by the published XSD; the SDK
  extracts child IDs and full Service bodies defensively from
  whichever container the registry uses. If the response shape
  evolves, `raw_response` is the escape hatch.

## Internal surfaces — do NOT depend on

* **`eidr._core`** — GENERATED, read-only: modules vendored from eidr-core at
  the commit pinned in `vendor.toml` (currently `ids`: the EIDR ID rules and
  the ISO 7064 check character). Not public API; its content is eidr-core's
  and changes only when the pin moves. `python -m eidr_core.vendor check`
  guards it in CI (eidr-core `specs/vendoring.md`).

Anything in these locations is internal and can change in any
patch release without warning:

- **Modules with leading underscore in their name:**
  `eidr.client._client`, `eidr.client._async_client`,
  `eidr.client._http`, `eidr.client._operations`,
  `eidr.client._response`, `eidr.client._results`,
  `eidr.client._envelope`, `eidr.client._tracing`,
  `eidr.models._parse`, `eidr.models._value_objects`,
  `eidr.models._validation`, `eidr.models._normalize`,
  `eidr.models._roots`, `eidr.models._digital_codec`,
  `eidr.codecs._rules`, `eidr.codecs._parser`, etc.
- **Functions and classes whose name begins with `_`** (e.g.
  `_extract_first_non_status_child`, `_record_to_creation_inner`,
  `_root_value`, `_scalar_text`).
- **The `build_*` helpers** in `eidr.client._operations`. They're
  the right tool for advanced wire-protocol experimentation, but
  not part of the public API. Use the typed methods on `Client`
  instead.

If you need to depend on something currently internal, file an
issue; we'd rather promote it cleanly than have downstream code
reach into module internals.

## Escape hatches

These return raw `ParsedResponse` envelopes (lxml-rooted) and are
intentionally low-level. They exist for cases where the typed
methods don't expose a particular registry feature:

- `Client.party_query(query_xml: str) -> ParsedResponse`
- `Client.service_query(query_xml: str) -> ParsedResponse`
- `Client.status_lookup(token: str, ...) -> ParsedResponse`

`ParsedResponse` itself has documented attributes (`status_code`,
`status_type`, `kind`, `root`, `raw_body`) that are stable.

The typed convenience methods (`find_parties_by_name`, etc.) layer
on top of these escape hatches; if a registry returns something
the typed wrapper doesn't surface, drop down via the wrapper's
`.raw_response` attribute.

## Version policy

Following [PEP 440](https://peps.python.org/pep-0440/) and
[Semantic Versioning](https://semver.org/):

- **`X.Y.Z` patch:** bug fixes, performance improvements,
  documentation, additive private internals.
- **`X.Y+1.0` minor:** new methods, new optional parameters
  (always with defaults), new modules, new error subclasses
  (existing handlers continue to work). New typed wrappers and
  result objects.
- **`X+1.0.0` major:** removal or rename of public symbols,
  required-parameter additions, return-type changes for public
  methods, behavioral changes that could break existing callers.

Beta releases (`0.1.0bN`) are explicit signals that the surface is
near-stable but may shift. The reviewer-driven hardening pass that
landed in `0.1.0b2` (typed `PartyQueryResults` / `ServiceQueryResults`
return types replacing raw `ParsedResponse`, required `creation_type`
on `modification_base`) is the kind of breaking change that beta
allows; once 1.0.0 ships, equivalents would require 2.0.0.

## Schema-validation behavior

The SDK currently uses a "soft" schema validation mode by default
— XML round-trips through the codec but isn't validated against
XSD on every call. This is documented behavior, not a contract;
1.1 is targeted to add a full lxml URI resolver and stricter
validation modes. The default mode at 1.0 will be preserved
through the 1.x series for compatibility.

## Typed Digital sub-model

The `[digital]` extra brings in pydantic and `xsdata-pydantic`
for typed access to the Digital/Manifestation block. **Performance
characteristic** (Reviewer 2 #2): the typed accessors round-trip
through XML serialization, which adds ~5-15ms per access depending
on document size. For high-frequency manifestation processing,
prefer the codec-dict accessors (`record.data`,
`record.manifestation_info`) which are pure dict access. The typed
view is a correctness-first ergonomic; the codec-dict is the
performance-first interface.

What is documented at 1.0, and won't change without a major-version
bump, is the design: the typed view converts through XML and the
codec-dict accessors stay the fast path. The cost above is an estimate,
not a contract; a speedup inside the conversion (after 1.3.1 the
binding metadata is cached once per process) is not a contract change.
After 1.3.1 the conversion also refuses a namespace other than
EIDR and MovieLabs MD with `EIDRClientError` rather than write a prefix
the record does not declare.

## Planned for 2.0

Decided changes that wait for the next major version, because each would
break a 1.x caller:

- **Records become unhashable** (operator ruling D26, 2026-12-04).
  `ContentRecord`, `PartyRecord`, `ServiceRecord`, and `UserRecord`
  compare by value but hash by identity in 1.x, so equal records are both
  kept in a set. In 2.0 they set `__hash__ = None`, as the eq/hash
  contract implies for a mutable view. To be ready, key sets and dicts on
  the ID or on `to_json_canonical()`.
- **Removals already announced:** `set_service_parent()` (sync and
  async); the `EIDR_MULTI_ELEMENTS` name (use `EIDR_MULTI_LOCAL`); the
  `method="c14n11"` alias of `to_xml_canonical`.

## Promise summary

What 1.0 promises:

- Public API symbols above won't disappear or rename without a 2.0.
- Documented method signatures (parameter names, defaults,
  required/optional) won't change without a 2.0.
- Documented exception types raised by each public method won't
  narrow without a 2.0 (we may add new subclasses).
- Documented data-class fields won't disappear without a 2.0.
- The codec-dict shape is stable.

What 1.0 does *not* promise:

- Byte-identical XML serialization across versions.
- Specific error message wording.
- Internal module layout (move `_foo.py` to `_bar.py` is fine).
- Performance characteristics beyond what's documented above.

If you find a behavior you depend on that isn't covered here,
file an issue; we'll either codify it in this doc or document it
as out-of-scope.
