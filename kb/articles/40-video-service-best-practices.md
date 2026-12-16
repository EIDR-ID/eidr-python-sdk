# Video Service Registration Best Practices

> **Path:** both   **Audience:** Anyone registering or maintaining Video Service records.

Video Service records aid search, discovery, and de-duplication, and a
few naming and structural conventions keep them clean. This article
summarizes EIDR's best practices for Video Service data; it complements
the mechanics in [Party and Video Service Writes](party-and-service-writes).

## Keep the structure flat

- Prefer a **flat structure** — avoid a parent unless a genuine
  master/feed hierarchy exists.
- **Don't use Parent to encode network affiliation**, which changes
  over time. Use Other Affiliation for that, and treat it as
  informative, not identifying.
- Parent/child is one-to-many: a parent may have many child services,
  a child has exactly one parent.

## Service names

The Service Name is what de-duplication keys off, so choose it with
care:

- Use the primary, official, or most common name. Full Unicode is
  supported, so enter it in its original form.
- **Over-the-air services** are identified by call sign or
  call-sign-identified channel. Where a bare call sign is ambiguous
  (the same sign used across regions or license types), add a
  clarifying suffix (`-TV`, `-FM`, `-DT`, and so on).
- **Streaming/VOD services** use the official name of their
  originator; nicknames and abbreviations go in Alternate Service
  Names.
- Each Service Name can be used only once per Delivery Model across
  active records.

## Alternate service names

Record every name a service is commonly known by — nicknames,
abbreviations, listing-guide names, obsolete names, and
transliterations — up to ten. Alternate names must be unique within a
record and must not repeat the primary Service Name, though the same
alternate name may appear in more than one record.

## Capitalization, diacritics, and ligatures

EIDR text matching is case-insensitive and treats accented and
un-accented characters as equivalent (`à` = `a`, `ß` = `ss`). So:

- Don't create multiple names that differ only in case, punctuation,
  diacritics, or ligatures — they collide as duplicates.
- When you have a choice, store the accented/ligatured form; the
  registry matches it to the plain form automatically.

## Alternate IDs

Record up to ten alternate identifiers per service, each with a
required domain attribute identifying the issuing organization (for
example `fcc.gov/facilityID`, `nielsen.com`). The Alt ID mechanics are
the same as for content — see
[Working with Alternate IDs](working-with-alt-ids).

## Delivery model

Delivery Model can repeat up to four times. Prefer the content-delivery
distinction (Linear vs VOD) over transport mechanism:

- **Linear** covers traditional broadcast/satellite/cable and
  Internet/OTT linear streaming.
- **VOD** covers all "born as *VOD" services (TVOD, SVOD, AVOD).

The current schema (2.7.0) has no `Format` field and no `Internet`
delivery value: `DeliveryModel` is `Linear`, `VOD`, or `Other`.

## Language and time zone

Primary Audio Language uses standard language tags:

{include: inc-language-codes}

Primary Time Zone records the earliest time zone in the service's area
of *original* delivery — not its re-distribution footprint.

## Prerequisites

- [Party and Video Service Writes](party-and-service-writes)

## Next steps

- [Navigating the Video Service Graph](service-graph)

## Related

- [Finding Parties and Services](finding-parties-and-services)
- [Working with Alternate IDs](working-with-alt-ids)

## Reference

- [Client Method Reference](client-method-reference)

{include: inc-support-footer}
