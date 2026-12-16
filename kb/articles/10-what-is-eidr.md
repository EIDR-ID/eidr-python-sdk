# What Is EIDR?

> **Path:** both   **Audience:** Anyone new to EIDR. The starting concept for the guided path.

EIDR — the Entertainment Identifier Registry — is a global registry of
unique identifiers for audiovisual content and the entities around it.
If you've seen an identifier like `10.5240/7791-8534-2C23-9030-8610-5`,
that's an EIDR ID. This article explains what the registry is and why
you'd use it.

## The problem EIDR solves

The same movie, episode, or clip is referred to by countless different
names, catalog numbers, and house IDs across studios, distributors,
broadcasters, and platforms. That ambiguity makes it hard to say, with
certainty, that *this* record and *that* record describe the same
thing. EIDR fixes that by issuing one permanent, unique identifier per
work — and per version of that work — that everyone can share.

An EIDR ID is a [DOI](https://www.doi.org) (the same identifier system
used for academic papers), so it is open, standardized, and permanent.
Once issued, an EIDR ID never changes and never disappears.

## Three registries, three kinds of thing

EIDR is really three registries, each identifying a different kind of
entity:

- **Content** — audiovisual works and all their versions.
- **Party** — companies involved in creating, distributing, or
  presenting content.
- **Video Service** — delivery channels (broadcast, cable, OTT).

[The EIDR Data Model](the-data-model) covers how these relate. For the
ID shapes themselves, see [EIDR IDs Explained](eidr-ids-explained).

## What you can do with the registry

- **Resolve** an ID to get the full metadata record for that work.
- **Query** the registry to find records matching criteria.
- **Register** new records and **modify** existing ones (with
  credentials and the right permissions).
- **Mirror** the registry — keep a local, continuously-updated copy.

Resolving is **free**: anyone can resolve an ID without credentials
or cost. Queries and other reads need an account. Writing requires an EIDR membership
account. See [Read-Only vs Write Access](read-only-vs-write).

## Where the Python SDK fits

The EIDR Python SDK is the official Python interface to all of this.
It gives you typed Python objects for records, handles the XML REST
protocol and authentication for you, and exposes every registry
operation as a method call. The rest of this knowledge base shows you
how.

## Next steps

- [EIDR IDs Explained](eidr-ids-explained)
- [The EIDR Data Model](the-data-model)

## Related

- [Read-Only vs Write Access](read-only-vs-write)
- [Registries and Environments](registries-and-environments)

## Reference

- [Documentation Map](documentation-map)

{include: inc-support-footer}
