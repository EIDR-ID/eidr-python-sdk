# Client Method Reference

> **Path:** both   **Audience:** Developers who want the whole surface at a glance, each method linked to its how-to.

Every public method on `Client` (and its exact `AsyncClient` mirror)
is listed here with a one-line summary and a link to the article that
shows it in use. For the method's full signature and options, see the
linked how-to or the SDK's own docstrings (`help(Client.method)`).

Superparty-only administration (user accounts, ACL changes, Party
roles, and the system controls) is not listed here. The Party writes
below are also Superparty-only today; see
[Party and Service Writes](party-and-service-writes).

`AsyncClient` has the same methods as coroutines; the auto-paging
iterators return async iterators. See [Async Usage](async-usage).

## Reading

| Method | Does | See |
|--------|------|-----|
| `resolve` | Fetch a Content record as a typed object | [Resolving Records](resolving-records) |
| `resolve_xml` | Fetch any resolution view as XML bytes | [Resolving Records](resolving-records) |
| `resolve_party` / `resolve_service` | Typed Party / Video Service lookup | [Resolving Records](resolving-records) |
| `resolve_altid` | Resolve by an Alternate ID | [Resolving Records](resolving-records) |
| `resolve_altid_xml` | Resolve by Alternate ID, XML bytes | [Resolving Records](resolving-records) |
| `query` | Content query, one page (`root_id=`, `extended_family=`) | [Querying Content](querying-content) |
| `iter_query` | Content query, auto-paging typed records | [Querying Content](querying-content) |
| `iter_query_ids` | Content query, auto-paging ID strings | [Querying Content](querying-content) |
| `find_parties_by_name` | Typed party search | [Finding Parties and Services](finding-parties-and-services) |
| `find_parties_from_catalog` | Party lookup from a catalog | [Finding Parties and Services](finding-parties-and-services) |
| `find_services_by_name` | Typed video-service search | [Finding Parties and Services](finding-parties-and-services) |
| `find_services_from_catalog` | Service lookup from a catalog | [Finding Parties and Services](finding-parties-and-services) |
| `find_parties` / `find_services` | Query-expression search | [Finding Parties and Services](finding-parties-and-services) |
| `party_query` | Raw party query (escape hatch) | [Finding Parties and Services](finding-parties-and-services) |
| `service_query` | Raw service query (escape hatch) | [Finding Parties and Services](finding-parties-and-services) |
| `graph_traversal` | Walk the graph; rows carry the generation distance | [Video Service Graph](service-graph) |
| `query_xml` / `graph_traversal_xml` | The same reads as verbatim registry bytes | [Querying Content](querying-content) |
| `service_parent` | A video service's parent | [Video Service Graph](service-graph) |
| `service_children` | A video service's children | [Video Service Graph](service-graph) |
| `virtual_fields` | Search-index field views | [Virtual Fields](virtual-fields) |
| `match` | Find candidate duplicate records | [Registering Content Records](registering-content) |

## Writing (content)

| Method | Does | See |
|--------|------|-----|
| `register` | Register a new Content record | [Registering Content Records](registering-content) |
| `modify` | Modify an existing Content record | [Modifying Records](modifying-records) |
| `modification_base` | Fetch a record body to edit (type known) | [Modifying Records](modifying-records) |
| `modification_base_xml` | The same request, verbatim bytes. **Not interchangeable:** the parsed form injects the `<ID>` the registry omits; the bytes do not carry one | [Modifying Records](modifying-records) |
| `modification_base_auto` | Fetch a record body to edit (type inferred) | [Modifying Records](modifying-records) |
| `promote` | Promote in-development → valid | [Promote / Delete / Alias](promote-delete-alias) |
| `delete` | Delete a record | [Promote / Delete / Alias](promote-delete-alias) |
| `alias` | Alias one record to another | [Promote / Delete / Alias](promote-delete-alias) |
| `add_relationship` | Add a content relationship | [Content Relationships](relationships) |
| `replace_relationship` | Replace a content relationship | [Content Relationships](relationships) |
| `remove_relationship` | Remove a content relationship | [Content Relationships](relationships) |
| `register_batch` / `modify_batch` / `delete_batch` / `promote_batch` / `alias_batch` | Up to 100 operations in one request | [Deferred Operations and Status](deferred-operations-and-status) |
| `add_relationship_batch` / `remove_relationship_batch` / `replace_relationship_batch` | Relationship batches | [Deferred Operations and Status](deferred-operations-and-status) |
| `submit_batch` | Batch of pre-built operation XML (escape hatch) | [Deferred Operations and Status](deferred-operations-and-status) |

## Writing (party and video service)

| Method | Does | See |
|--------|------|-----|
| `create_party` / `modify_party` | Create / modify a Party | [Party and Service Writes](party-and-service-writes) |
| `delete_party` / `alias_party` | Delete / alias a Party | [Party and Service Writes](party-and-service-writes) |
| `activate_party` / `deactivate_party` | Toggle Party active state | [Party and Service Writes](party-and-service-writes) |
| `change_party_password` | Change a Party's password | [Party and Service Writes](party-and-service-writes) |
| `create_service` / `modify_service` | Create / modify a Video Service | [Party and Service Writes](party-and-service-writes) |
| `delete_service` / `alias_service` | Delete / alias a Video Service | [Party and Service Writes](party-and-service-writes) |
| `set_service_parent` | Deprecated (no such registry operation); since 1.4.0 it raises `EIDRSDKPolicyError` without sending. Set `Parent` via `modify_service` | [Party and Service Writes](party-and-service-writes) |

## Your account and record access

| Method | Does | See |
|--------|------|-----|
| `change_user_password` | Change your own password | [Credentials and Authentication](credentials-and-auth) |
| `validate_credentials` | Check a party/user/password triple; answers rather than raising | [Credentials and Authentication](credentials-and-auth) |
| `resolve_user` | Fetch your User record | [Credentials and Authentication](credentials-and-auth) |
| `acl_read` | Read who holds a permission on a record, by `AclType` | [Read-Only vs Write Access](read-only-vs-write) |

## Status and lifecycle

| Method | Does | See |
|--------|------|-----|
| `status_lookup` | Look up an operation by token | [Deferred Operations and Status](deferred-operations-and-status) |
| `cancel_tokens` | Cancel pending operations by token | [Deferred Operations and Status](deferred-operations-and-status) |
| `status_lookup_by_user` / `_by_registrant` | Status by scope | [Deferred Operations and Status](deferred-operations-and-status) |
| `iter_status_by_token` / `_by_user` / `_by_registrant` | Auto-paging status iterators | [Deferred Operations and Status](deferred-operations-and-status) |

## Lifecycle

| Method | Does |
|--------|------|
| `close` | Release the client's HTTP resources (or use `with`); `AsyncClient` uses `aclose()` |
| `registry` | The `Registry` the client talks to (a property) |

## Result types worth knowing

| Type | Returned by | Carries |
|------|-------------|---------|
| `QueryResults` | `query` | Page counters, `records` or `ids`, `raw_response` |
| `PartyQueryResults` / `ServiceQueryResults` | The party and service searches | `parties` / `party_ids` or `services`, and counters |
| `GraphResults` | `graph_traversal` | A `QueryResults`, plus `rows` and `series_ancestry` |
| `GraphRow` | `GraphResults.rows` | One result and its generation `distance` from the anchor |
| `SeriesAncestry` | `GraphResults.series_ancestry` | The origin record and its episode / season / series chain |
| `AlternateIDList` | `resolve(..., resolution_type="altids")` | A record's Alternate IDs, filterable by type and domain |
| `LinkedAlternateIDList` | `resolve(..., resolution_type="linkedaltids")` | The same identifiers with resolvable URLs |
| `KernelMetadata` | `resolve(..., resolution_type="doi")` | The DOI kernel: cross-references with URLs and media types. **Temporarily unavailable since 1.3.1** (raises `EIDRSDKPolicyError`) |
| `StatusPage` | `parse_status_page(...)` | A status-lookup page: request echo, counters, entries |
| `Token` | Every deferred write | The operation's status and eventual verdict |
| `OperationResult` | `Token.operation_result()` | One operation's outcome and new ID |
| `BatchToken` / `AsyncBatchToken` | Every `*_batch` method and `submit_batch` | `operation_statuses()`, `operation_results()`, and `batch_poll()` |
| `BatchStatus` | `BatchToken.batch_poll().batch_status` | The batch's own state: `batch received`, `batch queued`, or `invalid batch` |
| `DuplicateCandidate` | `OperationStatusEntry.duplicates` | A possible duplicate's `id`, `score`, and the thresholds |
| `RequestEcho` | `StatusPage.request` | The status request the registry says it answered |
| `CancellationResult` | `cancel_tokens` | Which tokens were cancelled |
| `UserRecord`, `CredentialValidation` | `resolve_user`, `validate_credentials` | See the table above |

## Pull mirror

The mirror surface lives in `eidr.mirror`, not on `Client`. See
[Pull Mirror: Overview](pull-mirror-overview).

## Related

- [Async Usage](async-usage)
- [Error Handling](error-handling)
- [Stability and Versioning](stability-and-versioning)

{include: inc-support-footer}
