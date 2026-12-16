# Party and Video Service Writes

> **Path:** both   **Audience:** Anyone creating or maintaining Party or Video Service records.

Party and Video Service records have their own administrative write
surface, distinct from Content operations. This article covers creating
and modifying them and the operations specific to each.

**Who can do this today:** Party writes are Superparty-only. For any
other Party the SDK refuses them with `EIDRSDKPolicyError` before
sending anything, and the registry would refuse them too. EIDR plans to
open them to Parties that hold suitable Party Roles. Video Service
writes are not restricted by the SDK; the registry decides by Party
Role (`ServiceAdmin`).

## Party writes

Create a party (a password is required at creation):

```python
from eidr import Client, Credentials
from eidr.models import PartyRecord

with Client("sandbox2", Credentials.load()) as client:
    party = PartyRecord.from_xml(open("party.xml", "rb").read())
    result = client.create_party(party, "initial-password")
```

### What the body must contain

Measured against sandbox2 on 2026-09-22, the registry requires
`PartyName`, `ContactInfo` and `Active`. Leave out any one of them and
the create is refused with `Code 9 syntax error` before anything is
written. `AllowedRoles` is optional, and a party created without it
comes back with an empty role list, which means it can do nothing until
EIDR operations set its roles. Setting a Party's roles is not part of
the public write surface.

This is the smallest body the registry accepted:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<Party xmlns="http://www.eidr.org/schema"
       xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <PartyName><md:DisplayName>Example Organization</md:DisplayName></PartyName>
  <ContactInfo>
    <md:Name>Records Administrator</md:Name>
    <md:PrimaryEmail>admin@example.com</md:PrimaryEmail>
  </ContactInfo>
  <Active>true</Active>
  <AllowedRoles>Reader</AllowedRoles>
</Party>
```

The registry assigns the ID; do not send one. `create_party` returns the
record it created, so read the ID from the result rather than
constructing it. Under load it can return a `Token` instead; pass
`wait_timeout=` to wait for the record.

Modify and manage:

```python
client.modify_party(party)
client.change_party_password("10.5237/C5C0-F4BC", "new-password")
client.activate_party("10.5237/C5C0-F4BC")
client.deactivate_party("10.5237/C5C0-F4BC")
client.delete_party("10.5237/C5C0-F4BC")
client.alias_party("10.5237/source", "10.5237/target")
```

## Video Service writes

Create, modify, and manage services:

```python
from eidr.models import ServiceRecord

service = ServiceRecord.from_xml(open("service.xml", "rb").read())
result = client.create_service(service)
client.modify_service(service)
client.delete_service("10.5239/FE99-4529")
client.alias_service("10.5239/source", "10.5239/target")
```

For registration best practices on Video Service naming, delivery
model, and affiliations, see
[Video Service Registration Best Practices](video-service-best-practices).

## The administrative API is single-operation

Unlike some content operations, the party and service admin endpoints
each take one record at a time — there's no batch wrapper. Submit them
individually.

## Setting a service's parent

A service's parent is the `Parent` field of its record: resolve the
service, set `Parent`, and submit the full record with
`modify_service()`. There is no reparent endpoint —
`set_service_parent()` is **deprecated** (SDK 1.2.0; verified on
sandbox2 that the registry answers `invalid request`) and emits a
`DeprecationWarning`. Since SDK 1.4.0 it sends nothing and raises
`EIDRSDKPolicyError` (`policy="service_reparent_unsupported"`). To *read* a service's parent and children, use
`service_parent()` and `service_children()` (see
[Navigating the Video Service Graph](service-graph)).

## Verify admin payloads against a sandbox

The exact body shape for party and service create/modify submissions
follows the EIDR Administrative API Reference. Because these endpoints
are exercised less often than content operations, build and test your
party/service write payloads against a sandbox before running them
against production.

## Prerequisites

- [Credentials and Authentication](credentials-and-auth)
- [The EIDR Data Model](the-data-model)

## Next steps

- [Video Service Registration Best Practices](video-service-best-practices)

## Related

- [Finding Parties and Services](finding-parties-and-services)
- [Navigating the Video Service Graph](service-graph)

## Reference

- [Client Method Reference](client-method-reference)
- [Error Handling](error-handling)

{include: inc-support-footer}
