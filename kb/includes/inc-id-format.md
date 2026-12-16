<!-- INCLUDE FRAGMENT: inc-id-format
     Single source of truth for EIDR ID structure.
     Included by: eidr-ids-explained, resolving-records, the-data-model. -->

Every EIDR identifier is a DOI: a registrant prefix, a slash, and a
suffix. The prefix tells you which registry the ID belongs to:

| Prefix | Registry | Suffix shape | Example |
|--------|----------|--------------|---------|
| `10.5240` | Content | 20 hex chars in five groups + check char | `10.5240/7791-8534-2C23-9030-8610-5` |
| `10.5237` | Party | 8 hex chars in two groups | `10.5237/D7DC-E2D3` |
| `10.5239` | Video Service | 8 hex chars in two groups | `10.5239/B196-EC56` |

The final character of a **Content ID** is an ISO 7064 Mod 37,36 check
character, computed over the 20 hex digits of the suffix (the prefix,
the `/`, and the hyphens are not included). `EIDRID.parse()` checks it,
so parsing an ID before you use it catches transcription errors before
any network call. Client methods that take a string ID do not check it.

Content IDs identify audiovisual works and all their versions
(abstractions, edits, manifestations, clips). Party IDs identify
companies (registrants, distributors, and so on). Video Service IDs
identify delivery channels (broadcast, cable, OTT).

There is also a **User ID** prefix (`10.5238`) for user accounts. Its
suffix is the username, not hex.
