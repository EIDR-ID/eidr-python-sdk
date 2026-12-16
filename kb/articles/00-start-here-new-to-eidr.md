# Start Here: New to EIDR and Python

> **Path:** guided   **Audience:** Readers new to EIDR, new to the SDK, or both. Assumes only basic Python.

Welcome. This is the guided path through the EIDR Python SDK. It
explains concepts before code, links each step to the next, and gives
you complete, runnable examples. If you are already a fluent Python
developer and just want the EIDR specifics, use the
[Quick Start for Python Developers](quick-start-python-dev) instead —
it covers the same ground faster.

## What you'll be able to do

By the end of this path you will be able to look up ("resolve") an
EIDR record, search the registry, and — once you have credentials —
register and modify records. You'll also understand the pull mirror,
which lets you keep a local copy of the registry in sync.

## The reading order

Follow these in sequence. Each links to the next, so you can just keep
clicking "Next steps" at the foot of each article.

1. [What Is EIDR?](what-is-eidr) — the registry and why identifiers
   matter.
2. [EIDR IDs Explained](eidr-ids-explained) — how the IDs are built.
3. [The EIDR Data Model](the-data-model) — Content, Party, and Video
   Service records, and the metadata blocks each carries.
4. [Installing the SDK](install-the-sdk) — get set up.
5. [Your First Resolve](your-first-resolve) — your first successful
   API call, no credentials needed.
6. [Resolving Records](resolving-records) — the full lookup surface.

From there the path branches by what you want to do:

- **Read data:** [Querying Content](querying-content),
  [Finding Parties and Services](finding-parties-and-services).
- **Write data:** [Credentials and Authentication](credentials-and-auth)
  first, then [Registering Content Records](registering-content) and
  [Modifying Records](modifying-records).
- **Mirror the registry:** [Pull Mirror: Overview](pull-mirror-overview).

## A note on where to test

EIDR runs sandbox environments precisely so you can experiment without
touching production data. The guided path uses the public read-only
`resolve` service (no credentials) for reads, and a sandbox for any
writes. See [Registries and Environments](registries-and-environments).

## Next steps

- [What Is EIDR?](what-is-eidr)

## Related

- [Quick Start for Python Developers](quick-start-python-dev) — the fast path
- [Documentation Map](documentation-map) — everything at a glance

{include: inc-support-footer}
