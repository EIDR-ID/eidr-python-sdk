# Finding Parties and Services

> **Path:** both   **Audience:** Anyone searching for Party (company) or Video Service records.

Parties and Video Services have their own search surface. The SDK gives
you typed helpers for the common case (search by name) and raw query
escape hatches for everything else.

## Finding parties by name

```python
from eidr import Client, Credentials

with Client("sandbox2", Credentials.load()) as client:   # searches need credentials
    results = client.find_parties_by_name("Paramount", full=True)
    for party in results.party_records:
        print(party.id, party.party_name.display_name if party.party_name else None)
```

`find_parties_by_name()` returns a `PartyQueryResults`: `total_matches`,
`party_ids` (the default, ID-only), `party_records` (with `full=True`),
and `continuation_token`. Useful keywords:

- `include_alt_names=True` (default) — also match alternate names.
- `role_filter` — restrict to parties with a given role.
- `active_filter="active"` (default) — active parties only; other
  values broaden this.
- `page_number` / `page_size` / `continuation_token` — paging.
- `full=True` — return full records rather than IDs only.

## Finding video services by name

```python
results = client.find_services_by_name("BBC")
for svc in results.service_records:
    print(svc.id, svc.service_name.display_name if svc.service_name else None)
```

`find_services_by_name()` returns a `ServiceQueryResults` with the same
paging and `active_filter` keywords. Service results are always full
records (`service_records`); `full=` is accepted but has no effect,
because the registry ignores an ID-only request for services. An empty name is allowed and means the whole namespace
(the legacy ServiceTool default).

## Query expressions

When a name search is not enough, `find_parties()` and
`find_services()` (SDK 1.2.0) take a registry query expression:

```python
parties = client.find_parties("(/Party/PartyName/DisplayName MovieLabs)")
services = client.find_services("(/Service/ServiceName/DisplayName tv)", page_size=50)
```

The grammar is the registry's own (see the Registry Technical
Overview); the SDK passes the expression through verbatim.

## How service searches match

Measured on sandbox2 in December 2026:

- `find_services_by_name()` matches **any** word of the name, and
  matches alternate names too: "BBC One" returned 73 services, most of
  them other BBC channels. To find one service, check the names in the
  results.
- `find_services_from_catalog()` behaves as a phrase or prefix match:
  the same "BBC One" returned 23.
- In an expression, write an attribute test with no slash before the
  `@`: `/Service/AlternateID@domain` works, and
  `/Service/AlternateID/@domain` is refused (status code 7). The
  registry also refuses `/Service/ServiceName/AlternateName` and
  `/Service/ServiceName/@abbreviation` with code 7.
- `(/Service/PrimaryAudioLanguage en-GB)` is a loose match (11,710
  services on sandbox2), so check each result's language yourself.

## Catalog lookups

`find_parties_from_catalog()` and `find_services_from_catalog()` search
EIDR's curated catalog of well-known organizations rather than the open
namespace. They take one name and the same paging keywords as the name
searches.

## The raw query escape hatches

For criteria the typed helpers don't cover, `party_query(query_xml)`
and `service_query(query_xml)` post a complete query element you build
yourself and return the parsed response envelope. For query
expressions, use `find_parties()` / `find_services()` above.

```python
response = client.party_query(
    '<FindPartiesByName xmlns="http://www.eidr.org/schema" includeAlternateNames="true">'
    "<PartyName>Paramount</PartyName><ActiveFilter>active</ActiveFilter>"
    "<PageNumber>1</PageNumber><PageSize>20</PageSize></FindPartiesByName>"
)
```

Reach for these only when the typed helpers can't express what you
need; they trade convenience for flexibility.

## Parties vs the companies on a record

A Party record identifies a company as an entity. When a Content
record names its registrant or an associated organization, it does so
with a Party ID. So finding a party by name, then querying content by
that party ID, is a common two-step: "who is this company, and what
did they register?"

## Prerequisites

- [Resolving Records](resolving-records)

## Next steps

- [Navigating the Video Service Graph](service-graph)

## Related

- [Querying Content](querying-content)
- [Party and Video Service Writes](party-and-service-writes)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
