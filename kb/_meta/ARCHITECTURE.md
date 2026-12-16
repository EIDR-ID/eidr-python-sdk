# EIDR Python SDK Knowledge Base — Architecture

This document defines the structure of the EIDR Python SDK knowledge
base: the article inventory, how articles link to one another, which
reusable fragments are maintained once and included everywhere, the
two reader paths, and how the whole set deploys to Confluence. Read
this first. It is the map; the articles are the territory.

## Design goals (from the brief)

1. **Topic-specific, searchable articles** — not monolithic
   documents. Each article answers a bounded set of questions a
   reader would actually type into search.
2. **Two reader paths** — a guided track for readers new to both
   EIDR and Python, and a fast track for experienced Python
   developers who need only the EIDR-specific parts.
3. **Cross-linking** — every article links to the related articles
   that complete the picture, so a reader can assemble a full
   implementation without being told to "go read the other manual."
4. **Include fragments** — reusable sections maintained in one place
   and transcluded wherever needed, so a fact (an auth-header
   formula, an ID-format rule, an install command) lives in exactly
   one source of truth.

## The two reader paths

Both paths draw from the same article pool. The difference is the
entry point and the suggested reading order, expressed through two
landing pages and a `path` label on each article.

- **Guided path** (`path: guided`) — starts at *Start Here: New to
  EIDR and Python*. Assumes no prior EIDR knowledge and only basic
  Python. Walks through concepts before code, with complete runnable
  examples and heavy cross-linking to concept articles. Every
  how-to article in this path opens with a one-line "what you need
  first" prerequisite box.
- **Fast path** (`path: fast`) — starts at *Quick Start for Python
  Developers*. Assumes fluent Python. Leads with a single
  copy-paste example that resolves a record, then indexes directly
  into the task and reference articles. Concept articles are linked,
  not inlined.

Articles that serve both paths (most reference material) carry
`path: both`. The path label drives the landing-page menus and lets
a reader filter search.

## Article inventory

Articles are grouped into six categories. Each has a stable slug
(the file name without extension), used as the Confluence page title
anchor and the link target. Cross-references use the slug.

### 00 — Landing and orientation

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `start-here-new-to-eidr` | Start Here: New to EIDR and Python | guided | Guided-path landing page and reading order. |
| `quick-start-python-dev` | Quick Start for Python Developers | fast | Fast-path landing page; one copy-paste win, then an index. |
| `documentation-map` | Documentation Map | both | The whole KB at a glance; links every article; explains the two paths. |

### 10 — Concepts (what EIDR is)

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `what-is-eidr` | What Is EIDR? | both | The registry, the three ID types, why identifiers matter. |
| `eidr-ids-explained` | EIDR IDs Explained | both | DOI structure, prefixes, check digits, the three registries' ID shapes. |
| `the-data-model` | The EIDR Data Model | both | Content vs Party vs Video Service; FullMetadata / SelfDefined / Provenance. |
| `records-and-metadata-blocks` | Records and Metadata Blocks | both | The metadata blocks a resolve returns and what each is for. |
| `registries-and-environments` | Registries and Environments | both | Production, sandbox1, sandbox2, resolve; when to use which. |
| `read-only-vs-write` | Read-Only vs Write Access | both | What's public/anonymous vs what needs credentials and ACLs. |

### 20 — Getting started (setup)

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `install-the-sdk` | Installing the SDK | both | pip, extras, Python version, verifying the install. |
| `your-first-resolve` | Your First Resolve | guided | Hand-held first successful API call, no credentials. |
| `credentials-and-auth` | Credentials and Authentication | both | The auth header, the four credential sources, security. |
| `access-modes-xml-json-objects` | Access Modes: XML, JSON, and Python Objects | both | The SDK's three record representations and when to use each. |

### 30 — Reading data (read paths)

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `resolving-records` | Resolving Records | both | resolve / resolve_xml / resolve_altid; resolution types. |
| `querying-content` | Querying Content | both | query / iter_query; XPath-style expressions; paging. |
| `finding-parties-and-services` | Finding Parties and Services | both | Typed find_* helpers and the query escape hatches. |
| `service-graph` | Navigating the Video Service Graph | both | parent / children / graph traversal. |
| `virtual-fields` | Virtual Fields | both | The search-index views and when to use them. |

### 40 — Writing data (write paths)

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `registering-content` | Registering Content Records | both | register(); immediate vs deferred; dedupe. |
| `modifying-records` | Modifying Records | both | modification_base → edit → modify; the round-trip. |
| `working-with-alt-ids` | Working with Alternate IDs | both | Alt ID types incl. ShortDOI; the correct submission pattern. |
| `promote-delete-alias` | Promoting, Deleting, and Aliasing | both | Lifecycle operations and their semantics. |
| `relationships` | Content Relationships | both | add / replace / remove relationship. |
| `deferred-operations-and-status` | Deferred Operations and Status Polling | both | Tokens, status lookup, the sync-under-load fallback. |
| `party-and-service-writes` | Party and Video Service Writes | both | Party and service writes (Superparty-only today, planned to open to Parties with suitable roles). |
| `video-service-best-practices` | Video Service Registration Best Practices | both | Naming, delivery model, affiliations — from the BP doc. |

### 50 — Pull mirror

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `pull-mirror-overview` | Pull Mirror: Overview | both | What a pull mirror is; the two data sources. |
| `mirror-transaction-feed` | Consuming the Transaction Feed | both | MirrorClient; latest/fetch/iter; resume cursors. |
| `mirror-registry-dump` | Reading a Registry Dump | both | iter_dump_records; the dump layout; access modes. |

### 60 — Reference and operations

| Slug | Title | Path | Purpose |
|------|-------|------|---------|
| `client-method-reference` | Client Method Reference | both | Every public method, one-line summary, link to its how-to. |
| `error-handling` | Error Handling | both | The typed exception hierarchy; status codes; retry. |
| `tracing-and-support` | Tracing and Support Diagnostics | both | TraceSink; safe support bundles; redaction. |
| `async-usage` | Async Usage | both | AsyncClient parity; async iterators. |
| `stability-and-versioning` | Stability and Versioning | both | The stability contract; semver; upgrade notes. |
| `troubleshooting` | Troubleshooting | both | Symptom → cause → fix; the common install/shadowing traps. |

That's 35 articles (the three 00-landing pages plus the six topic
categories). The set is deliberately fine-grained: a reader
searching "how do I change a ShortDOI" lands on
`working-with-alt-ids`, not a 60-page manual.

## Include fragments (single source of truth)

These are maintained once and transcluded. Each is a standalone
snippet with no title of its own (the including article supplies
context). In Confluence these become excerpts (see deployment).

| Slug | Content | Included by |
|------|---------|-------------|
| `inc-install-commands` | The pip install commands and extras table. | install-the-sdk, quick-start, your-first-resolve, all mirror articles |
| `inc-auth-header-formula` | The `Eidr <user>:<party>:<shadow>` formula and the Base64(SHA-256(password)) rule with the verification vector. | credentials-and-auth, registering-content, party-and-service-writes, mirror-transaction-feed |
| `inc-credential-sources` | The four credential sources and precedence. | credentials-and-auth, quick-start, troubleshooting |
| `inc-id-format` | DOI prefixes (10.5240/10.5237/10.5239), suffix shapes, check digit. | eidr-ids-explained, resolving-records, the-data-model |
| `inc-registry-endpoints` | The registry names, hostnames, and which is writable. | registries-and-environments, install-the-sdk, credentials-and-auth |
| `inc-access-modes` | The XML / JSON / typed-object table. | access-modes, resolving-records, mirror-transaction-feed, mirror-registry-dump |
| `inc-alt-id-rules` | The Alt ID submission rules (xsi:type mandatory, ShortDOI valid, preserve verbatim, namespace context). | working-with-alt-ids, modifying-records |
| `inc-dedupe-modes` | The dedupe mode values and meanings. | registering-content, modifying-records, promote-delete-alias |
| `inc-language-codes` | BCP 47 language tags, LMT best practices, and the lang.eidr.org validation service. | the-data-model, registering-content, video-service-best-practices |
| `inc-prereq-box-guided` | The "what you need first" prerequisite box template for guided-path how-tos. | every guided-path how-to |
| `inc-support-footer` | Standard footer: links to troubleshooting, error-handling, and how to file a support bundle. | every article |

Eleven includes. The rule of thumb: if a fact appears verbatim in three
or more articles, or if getting it wrong is costly (auth, IDs, Alt
IDs, language tags), it becomes an include.

## Link topology

Links are directional and typed by intent. Four link roles appear at
the foot of each article under standard headings:

- **Prerequisites** — what to read/do first (guided path leans on
  these). E.g., `modifying-records` → prerequisite `resolving-records`.
- **Next steps** — the natural following article. E.g.,
  `your-first-resolve` → next `resolving-records`.
- **Related** — same-topic siblings. E.g., `working-with-alt-ids` ↔
  `modifying-records`.
- **Reference** — the deep reference for a task article. E.g.,
  `registering-content` → reference `client-method-reference`,
  `error-handling`.

The two landing pages plus `documentation-map` are the hubs; every
article links back to at least one hub. No article is an orphan.

### Key link chains

- **Guided spine:** start-here-new-to-eidr → what-is-eidr →
  eidr-ids-explained → the-data-model → install-the-sdk →
  your-first-resolve → resolving-records → (branch to read or write).
- **Fast spine:** quick-start-python-dev → (jump table to any 30/40/50
  article) → client-method-reference for the full surface.
- **Write workflow:** registering-content → deferred-operations-and-status
  → modifying-records → working-with-alt-ids → promote-delete-alias.
- **Mirror workflow:** pull-mirror-overview → {mirror-transaction-feed,
  mirror-registry-dump} → access-modes → error-handling.

## Article template

Every article follows one shape so readers build muscle memory and so
includes slot in predictably:

```
# <Title>

> **Path:** guided | fast | both   **Audience:** …one line…

<!-- guided how-tos only: -->
{include: inc-prereq-box-guided}

## <the article body, task- or concept-focused>

…prose, code, tables…

## Prerequisites
- [<Article>](<slug>)

## Next steps
- [<Article>](<slug>)

## Related
- [<Article>](<slug>)

## Reference
- [<Article>](<slug>)

{include: inc-support-footer}
```

The `{include: <slug>}` marker is the portable include directive used
in these source files. The deployment step converts it to Confluence's
native include mechanism (see below).

## What is left out: Superparty administration

Operations only the EIDR Superparty can perform are **not** in this KB
(operator ruling, 2026-11-30): user and ACL writes, Party roles, the
system reads and controls, Superparty status lookups, and the forced
de-duplication modes (`accept`, `review`). They are documented
separately, for EIDR operations. Party and Video Service writes stay here: they are
Superparty-only today but planned to open to Parties with suitable
roles. Calls ordinary users may make on their own account
(`change_user_password`, `validate_credentials`, `resolve_user`) and
`acl_read` also stay here.

Anything this KB lists that is not in a released SDK version is marked
**not yet released** where it appears.

## What goes in vs what stays in the source documents

The KB does not reproduce the EIDR specifications wholesale. It
extracts the *implementer-relevant* facts and shows them through the
SDK, linking to the authoritative spec for exhaustive detail. Mapping:

- **REST API Reference v2.3** → auth (inc-auth-header-formula),
  status codes (error-handling), endpoint semantics (woven into read/
  write articles). The KB shows the SDK call; the spec remains the
  wire-level authority.
- **Programmer's Guide v2.2a** → operation semantics, error catalog.
- **Registry Technical Overview v1.0a** → data model (the-data-model,
  records-and-metadata-blocks), publication status (promote),
  registry concepts and workflow. This document is the current
  authority; it replaced the former *Registry User's Guide*, which is
  retired. Do not cite the User's Guide.
- **Introduction to the Data Model v1.0b** → the-data-model,
  eidr-ids-explained.
- **Administrative API Reference v2.1** → party-and-service-writes.
- **Video Services Best Practices v1.1** → video-service-best-practices,
  service-graph.
- **Manifest/JSON practices (draft)** → access-modes JSON section,
  noted as draft.
- **Language codes** → BCP 47 tags with LMT (Language Metadata Table)
  best practices, validated at **lang.eidr.org**. Captured in the
  `inc-language-codes` fragment. This replaced the former *Language
  Code Best Practice* document, which is retired. Do not cite it; link
  to lang.eidr.org and reference LMT instead.
- **The SDK itself** (docstrings, README, STABILITY) → the how-to and
  reference articles, and the canonical source for every code example.

## Deployment to Confluence

In short:
Confluence imports Markdown, the `{include:}` markers map to the
Include Page / Excerpt macros, the `path` labels map to Confluence
labels for filtered search, and the category numbers drive the page
tree order.
