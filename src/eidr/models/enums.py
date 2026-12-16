"""Enums for the EIDR Content schema discriminator fields.

These are string enums carrying the controlled vocabularies used in
EIDR Content records. Using enums (rather than bare strings) gives:

* IDE autocomplete and typo protection
* Iteration over allowed values
* Clear documentation of the controlled vocabulary

All enums are :class:`str` subclasses, so they compare equal to their
string values and serialize transparently. ``CreationType.Basic == "Basic"``
is ``True``.

When a record carries a value not in the controlled vocabulary, the
codec preserves the raw string. The wrapper layer accepts both enum
members and raw strings on the way in.
"""

from __future__ import annotations

from enum import StrEnum

__all__ = [
    "CreationType",
    "Mode",
    "ReferentType",
    "Status",
    "StructuralType",
]


class CreationType(StrEnum):
    """The type of EIDR Content record.

    The member values are the suffixes of the ``Create*`` elements the
    registry implements, so ``f"Create{creation_type.value}"`` is always
    the wire form — which is how
    :meth:`~eidr.client.Client.modification_base` builds its ``?type=``
    parameter.

    CreationTypes are mutually exclusive — a record has exactly one — and
    correspond one-to-one with the presence of a matching
    ``ExtraObjectMetadata`` block (``Series`` ↔ ``SeriesInfo``).
    ``Basic`` indicates no CreationType-specific block is present.

    **This enum tracks what the registry implements, not everything the
    schema declares** (operator ruling, 2026-09-22). ``bulk.xsd``
    enumerates two further types, ``CreateComposite`` and
    ``CreateInteractive``, whose corresponding ReferentTypes —
    ``Composite`` and ``Interactive Material`` — are **defined in the
    schema but not active in the registry, and therefore out of scope.**
    They are deliberately absent, and :class:`ReferentType` omits the
    matching values for the same reason.

    The evidence behind the ruling, recorded so the absence is not read
    as an oversight and "fixed" by a future reader:

    * ``CreateInteractive`` is refused outright. Measured on sandbox2
      2026-09-22, ``/object/modificationbase/`` answers ``Code 3 invalid
      request`` for it on every record tried — including one whose
      ReferentType is ``Interactive Material`` — while ``CreateBasic``
      and ``CreateManifestation`` succeed on that same record.
    * ``Interactive Material`` exists on only three records, on both
      sandbox2 and production, named "First Display", "Second Display"
      and "Third Display" and registered by the superparty. Those are
      test records, not content.
    * ``CompositeInfo`` co-occurs with a Basic or Episode record rather
      than replacing it (``common.xsd`` ``createCompositeDataType``), so
      a composite is not a distinct record shape to begin with: one
      resolves carrying **both** ``CompositeInfo`` and ``EpisodeInfo``
      and infers as ``Episode``. Read
      :attr:`~eidr.models.content.ContentRecord.composite_info` to see
      whether the block is present.

    ``Alias`` is the one member the schema does not list as a creation
    type. It is kept because it is load-bearing: records that point at
    another record (a non-null ``target_id``) are lightweight pointers,
    not record shapes, and :func:`~eidr.client._operations.build_create`
    refuses it explicitly rather than building a Create operation that
    cannot exist. Aliasing is a Modify-family operation; see
    :meth:`~eidr.client.Client.alias`.
    """

    Basic = "Basic"
    Series = "Series"
    Season = "Season"
    Episode = "Episode"
    Edit = "Edit"
    Clip = "Clip"
    Manifestation = "Manifestation"
    Compilation = "Compilation"
    Alias = "Alias"


class ReferentType(StrEnum):
    """The kind of audiovisual work a Content record describes.

    Distinct from :class:`CreationType` (which describes the structural
    role) — ReferentType describes what the work *is* (Movie, TV episode,
    short, etc.). A record's ReferentType and CreationType are largely
    independent: a Movie can be a Basic, an Edit, a Manifestation, etc.
    """

    Movie = "Movie"
    TV = "TV"
    Web = "Web"
    Short = "Short"
    Series = "Series"
    Season = "Season"
    Compilation = "Compilation"
    Supplemental = "Supplemental"


class StructuralType(StrEnum):
    """How the record fits into the EIDR work-edit-manifestation hierarchy.

    **Tracks what the registry uses, not everything the schema declares**,
    as for :class:`CreationType`. The bundled schema's
    ``creationStructuralType`` (``doiavs.xsd``) also lists ``Physical``,
    which this enum omits because no registry record uses it: measured
    on sandbox2 2026-12-03, zero records against Abstraction 2,692,273,
    Performance 961,097, Digital 30,935, and Restricted 1. Whether the
    registry would accept it on a write is unmeasured.
    """

    Abstraction = "Abstraction"
    """The conceptual work — the highest level (e.g., the movie idea)."""

    Performance = "Performance"
    """A specific Edit derived from the Abstraction (e.g., theatrical cut)."""

    Digital = "Digital"
    """A specific Manifestation — concrete digital encoding."""

    Restricted = "Restricted"
    """A record with restricted-access fields."""


class Mode(StrEnum):
    """The sensory mode of the audiovisual work."""

    AudioVisual = "AudioVisual"
    Audio = "Audio"
    Visual = "Visual"


class Status(StrEnum):
    """Lifecycle status of an EIDR record."""

    valid = "valid"
    invalid = "invalid"
    tombstoned = "tombstoned"
