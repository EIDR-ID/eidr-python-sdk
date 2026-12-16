<!-- INCLUDE FRAGMENT: inc-language-codes
     Single source of truth for EIDR language code guidance.
     Included by: the-data-model, registering-content,
     video-service-best-practices, and any article that sets a
     language-typed field. -->

EIDR language fields (a record's original language, a video service's
primary audio language, and similar) use **IETF BCP 47** language
tags, following the **Language Metadata Table (LMT)** best practices.
A BCP 47 tag combines a language subtag with optional script and
region subtags — for example `en`, `en-US`, `es-419`, `zh-Hant`.

Validate and look up codes at **lang.eidr.org**, EIDR's public,
read-only Language Registry API. It covers the DOI native scheme plus
mappings to more than a dozen external standards (BCP 47, ISO 639-1/2/
3/5, DCP, EIDR, CLDR, and others), and offers:

- **Resolve or translate a code** — `GET /resolve/{code}` returns a
  code's metadata (name, mode, group, cross-scheme codes), or
  translates it from one scheme to another.
- **Search** — `GET /search/{text}` does free-text search by language
  name, description, code, group, or scheme name.
- **List schemes and groups** — `GET /schemes`, `GET /groups`.
- **Audio/visual mode filtering** and **BCP 47 fallback** for valid
  tags not explicitly in the registry.

Responses are available as JSON, XML, or TSV. Interactive
documentation is at lang.eidr.org/docs.

A few practical rules:

- Use the most specific tag that is *accurate*, not the most specific
  tag possible. Add a region or script subtag only when it genuinely
  distinguishes the content.
- Region matching in queries is exact on the region subtag: a query
  tag that includes a region only matches records with that same
  region.
- When in doubt, resolve or search at lang.eidr.org rather than
  guessing — a malformed tag is rejected on submission.
