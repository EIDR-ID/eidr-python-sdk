"""Pre-submission validation for :class:`ContentRecord`.

The EIDR submission profile
---------------------------

This validator enforces the **EIDR submission profile** — the union
of schema-required fields and EIDR's documented business rules that
can be checked before a record leaves the client. It is not a pure
"structural shape" check; it encodes EIDR-specific policy:

* Credit cardinality bounds (≤2 Directors, ≤4 Actors), enforced by the
  EIDR schema itself (``maxOccurs="2"`` / ``maxOccurs="4"`` on
  ``Credits/Director`` and ``Credits/Actor``).
* Unconditional-on-root-records required fields (Basic, Series,
  Compilation), paired with conditional-for-child-records required
  fields (Episode, Season, Edit, Clip, Manifestation) per the
  schema's inheritance model.
* Controlled-vocabulary checks for ``ReferentType``, ``Mode``,
  ``Status``, ``StructuralType``.

Inheritance and system-generation (per `common.xsd`)
----------------------------------------------------

The schema's ``inheritedBaseObjectInfoGroup`` defines which
BaseObjectData fields may be inherited from a parent record. For
some record kinds, additional fields may be filled by the registry's
**system-generation** business rules (Season and Episode
ResourceName, for instance — which are not technically inherited
but are generated at the registry from parent-record context plus
the submitted record's own fields).

From the library's perspective the distinction between inheritance
and system-generation is academic: in both cases the registry *may*
populate the field from outside the submitted record, and the
library lacks the context (parent record in hand, full modeling of
business rules) to predict whether it *will*. The uniform library
rule is:

* **Root records** (Basic, Series, Compilation): every
  required BaseObjectData field must be supplied directly. These
  records have no parent, and system-generation likewise doesn't
  apply to fields on root records (which become the reference point
  for their descendants rather than consumers of inherited data).
* **Child records** (Season, Episode, Edit, Clip, Manifestation):
  any field in ``inheritedBaseObjectInfoGroup`` may be omitted.
  The registry will either fill it from the parent (inheritance)
  or generate it (business rules), or — if it cannot — return a
  validation error to the caller.

Callers who want stricter pre-submission checks than this (e.g.,
"never let me submit a Season without ResourceName") can inspect
the record themselves; the library keeps a uniformly-permissive
policy to avoid false-positive rejections on records the registry
would have accepted.

Fields that are explicitly not inheritable per the schema, and are
therefore required on all record kinds regardless of Creation Type:

* ``ID`` (always unique to the record; handled separately)
* ``Administrators`` (carries the Registrant; unique per record)
* ``AlternateID`` (not inherited; must be set directly)
* ``RegistrantExtra`` (not inherited)
* ``Description`` (not inherited)

``ExtraObjectMetadata`` blocks are never inherited — if a
CreationType-bearing block is present, its required fields must
be supplied directly.

What validation does NOT do
---------------------------

* Does not resolve ID references against the registry (Parent,
  Registrant, MetadataAuthority). Network-dependent checks remain
  the registry's job.
* Does not model the registry's business rules for inheritance,
  system-generated titles, or default values. If a field is in the
  schema's inheritable set and the record is a child kind, we allow
  it to be missing; we do not attempt to predict what the registry
  will populate.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from eidr.errors import EIDRIDFormatError
from eidr.models._empty_tags import find_empty_tags

# None of these imports a validator, so they sit at module level; only the
# record classes (which import the validators lazily) stay under
# TYPE_CHECKING.
from eidr.models._shape import has_meaningful_content as _has_meaningful_content
from eidr.models._shape import is_structurally_present as _is_structurally_present
from eidr.models._shape import scalar_text as _scalar
from eidr.models._validation import SubmissionMode, ValidationReport, require_submission_mode
from eidr.models.enums import CreationType, Mode, ReferentType, Status, StructuralType
from eidr.models.ids import EIDRID

if TYPE_CHECKING:
    from eidr.codecs._rules import CodecDict, CodecValue
    from eidr.models.content import ContentRecord

__all__ = ["validate_content_record"]


# The seven mutually-exclusive CreationType-bearing blocks.
_CREATION_BLOCKS: dict[str, CreationType] = {
    "SeriesInfo": CreationType.Series,
    "SeasonInfo": CreationType.Season,
    "EpisodeInfo": CreationType.Episode,
    "EditInfo": CreationType.Edit,
    "ClipInfo": CreationType.Clip,
    "ManifestationInfo": CreationType.Manifestation,
    "CompilationInfo": CreationType.Compilation,
}

# Root CreationTypes — no parent, no inheritance, must supply every required
# BaseObjectData field directly. Basic is the implicit default (no block).
_ROOT_CREATION_TYPES: frozenset[CreationType] = frozenset(
    {
        CreationType.Basic,
        CreationType.Series,
        CreationType.Compilation,
    }
)

# Fields under BaseObjectData that the schema's inheritedBaseObjectInfoGroup
# marks as inheritable. Child records may omit these; root records must
# supply them directly. Source: common.xsd, inheritedBaseObjectInfoGroup.
_INHERITABLE_BASE_FIELDS: frozenset[str] = frozenset(
    {
        "StructuralType",
        "Mode",
        "ReferentType",
        "ResourceName",
        "AlternateResourceName",
        "OriginalLanguage",
        "VersionLanguage",
        "AssociatedOrg",
        "ReleaseDate",
        "CountryOfOrigin",
        "Status",
        "ApproximateLength",
        "Credits",
    }
)

# Required BaseObjectData fields per the EIDR submission profile.
# Everything listed here MUST be present directly on a root record.
# Child records may omit those in _INHERITABLE_BASE_FIELDS.
_BASE_REQUIRED_FIELDS: tuple[str, ...] = (
    "StructuralType",
    "Mode",
    "ReferentType",
    "ResourceName",
    "OriginalLanguage",
    "Status",
    "Administrators",
)

# Per-CreationType schema carve-outs from the inheritable set.
#
# Per common.xsd: "ResourceName and AlternateResourceName are never
# inherited for Seasons or Episodes." For these record kinds the
# registry uses a business-rule **system-generation** path rather
# than inheritance. From the library's perspective, though,
# inheritance and system-generation are indistinguishable: in both
# cases the registry *may* populate the field from outside the
# submitted record, and the library lacks the context (parent record,
# business-rule state) to verify whether it *will*.
#
# The library's rule is therefore uniform for child records: any
# field the schema marks as potentially fillable-from-outside
# (via either mechanism) may be omitted at submission time. If the
# registry can't satisfy the requirement from inheritance or
# business-rule, it returns a validation error — that's on the
# registry, not the library.
#
# AlternateResourceName is always optional at the schema level
# (``minOccurs=0`` in every context), so it's never in the
# required-fields set and no carve-out is needed regardless of
# inheritance semantics.
#
# This dict is retained (empty) as documentation. If the operational
# semantics ever change — e.g., EIDR decides that some fill-in
# mechanism is too unreliable for the library to trust — per-type
# carve-outs can be reintroduced here.
_NON_INHERITABLE_FOR: dict[CreationType, frozenset[str]] = {}

# CreationTypes and the block-level required fields specific to each.
# Reported as paths relative to the block itself (e.g., "SeriesInfo/SeriesClass").
# ExtraObjectMetadata is NEVER inherited — these are always required directly.
# CompilationInfo is md:CompObj-type, so its children are MovieLabs elements
# and the codec key is "md:CompilationClass". Until 1.5.0 the bare name was
# looked up, and every real Compilation failed validation.
_BLOCK_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "SeasonInfo": ("Parent",),
    "EpisodeInfo": ("Parent",),
    "EditInfo": ("Parent", "EditUse"),
    "ClipInfo": ("Parent",),
    "ManifestationInfo": ("Parent", "ManifestationClass"),
    "CompilationInfo": ("md:CompilationClass",),
}

# Block fields the schema makes optional (minOccurs="0" in common.xsd) that
# releases before 1.5.0 required. A missing one is a warning, not an error:
# registered records lack them (12 of 14 Series, 13 Edits, and a Season in
# the captured corpus), and on sandbox2 a Series with no SeriesClass
# registered (2026-12-31). Operator ruling, 2026-12-31.
_BLOCK_RECOMMENDATIONS: dict[str, tuple[str, ...]] = {
    "SeriesInfo": ("SeriesClass",),
    "SeasonInfo": ("SequenceNumber",),
    "EditInfo": ("EditClass",),
}

# Schema cardinality (common.xsd maxOccurs on Credits/Director and Actor)
_MAX_DIRECTORS = 2
_MAX_ACTORS = 4


def _determine_creation_type(extra: CodecValue) -> CreationType:
    """Determine the record's CreationType from its ExtraObjectMetadata blocks.

    If no CreationType-bearing block is present, the record is Basic.
    If exactly one is present, the record's CreationType matches. If
    multiple are present, we return Basic here — the multi-block
    error is reported separately by
    :func:`_check_creation_type_consistency`.
    """
    if not isinstance(extra, dict):
        return CreationType.Basic
    present = [name for name in _CREATION_BLOCKS if name in extra]
    if len(present) == 1:
        return _CREATION_BLOCKS[present[0]]
    return CreationType.Basic


def validate_content_record(
    record: ContentRecord,
    *,
    mode: SubmissionMode = None,
    max_errors: int = 50,
) -> ValidationReport:
    """Run pre-submission validation over a ContentRecord.

    Applies the EIDR submission profile: schema-required fields
    conditional on CreationType (a child record may omit any field in
    the schema's ``inheritedBaseObjectInfoGroup``; the registry fills it
    by inheritance or system generation, or rejects the record),
    controlled-vocabulary checks, EIDR-profile
    credit caps, CreationType-block consistency, CompositeInfo
    placement, and the empty-tag rule.

    Args:
        record: The record to validate.
        mode: Submission mode. ``"create"`` — ID must NOT be
            present (the registry assigns it). ``"modify"`` — ID
            MUST be present and well-formed. ``None`` (default) —
            only validate ID format if present; don't enforce
            presence or absence.
        max_errors: Cap on collected errors.

    Returns:
        A :class:`ValidationReport`. Empty iff the record passes all
        checks. Non-empty reports are iterable and carry one
        :class:`ValidationError` per finding, bounded at
        ``max_errors``.
    """
    require_submission_mode(mode)
    report = ValidationReport(max_errors=max_errors)
    root = record._root
    base = root.get("BaseObjectData") if isinstance(root, dict) else None
    extra = root.get("ExtraObjectMetadata") if isinstance(root, dict) else None

    if not isinstance(base, dict):
        report.add(
            code="content.required_field.missing",
            message="BaseObjectData is required",
            path="BaseObjectData",
        )
        return report

    creation_type = _determine_creation_type(extra)

    _check_id(base, report, mode=mode)
    _check_base_required_fields(base, creation_type, report)
    _check_controlled_vocabularies(base, report)
    _check_credits_bounds(base, report)
    _check_creation_type_consistency(extra, report)
    _check_block_required_fields(extra, report)
    _check_composite_info_placement(extra, report)
    _check_empty_tags(record, report)

    return report


def _check_id(
    base: CodecDict,
    report: ValidationReport,
    *,
    mode: SubmissionMode,
) -> None:
    """ID-mode check for Content.

    ``"create"`` — ID must be absent (registry assigns it).
    ``"modify"`` — ID required, must parse.
    ``None`` — validate format only when present.

    "Present" means an ``<ID>`` element is there at all
    (:func:`~eidr.models._shape.is_structurally_present`), the same rule
    the Party, Service, and User validators apply. It used to be "has
    text" here, so an attribute-only ``<ID>`` counted as absent for
    Content and present for the other three. Now it is present for all
    four: refused on create, and on modify reported as an invalid ID.
    """
    raw = _scalar(base.get("ID"))
    id_present = _is_structurally_present(base, "ID")

    if mode == "create" and id_present:
        report.add(
            code="content.id.unexpected",
            message=(
                "ID must NOT be present on Content create payloads; the registry assigns the ID."
            ),
            path="BaseObjectData/ID",
            value=raw,
        )
        return

    if mode == "modify" and not id_present:
        report.add(
            code="content.required_field.missing",
            message="ID is required on Content modify payloads",
            path="BaseObjectData/ID",
        )
        return

    if not id_present:
        return

    try:
        EIDRID.parse(raw or "")
    except EIDRIDFormatError as exc:
        report.add(
            code="content.id.invalid",
            message=f"ID is not a valid EIDR identifier: {exc}",
            path="BaseObjectData/ID",
            value=raw,
        )


def _check_base_required_fields(
    base: CodecDict, creation_type: CreationType, report: ValidationReport
) -> None:
    """Enforce BaseObjectData required-field rules per the EIDR submission profile.

    Root records (Basic, Series, Compilation) must supply every
    required field directly. Child records (Season, Episode, Edit,
    Clip, Manifestation) may omit any field that the schema marks as
    inheritable via ``inheritedBaseObjectInfoGroup``; the registry fills
    it by inheritance or system generation, or rejects the record. No
    CreationType is exempted from that today (``_NON_INHERITABLE_FOR`` is
    empty; the comment above it explains why).
    """
    is_root = creation_type in _ROOT_CREATION_TYPES
    non_inheritable_overrides = _NON_INHERITABLE_FOR.get(creation_type, frozenset())

    for name in _BASE_REQUIRED_FIELDS:
        # Can this field be inherited for this CreationType?
        can_inherit = (
            not is_root
            and name in _INHERITABLE_BASE_FIELDS
            and name not in non_inheritable_overrides
        )
        if can_inherit:
            continue
        # The registry needs a real value here; attribute-only shells
        # are not meaningful content for these leaf fields.
        # Exception: Administrators is a container whose required
        # substructure (Registrant) is checked separately below.
        presence_check = (
            _is_structurally_present if name == "Administrators" else _has_meaningful_content
        )
        if not presence_check(base, name):
            report.add(
                code="content.required_field.missing",
                message=f"{name} is required",
                path=f"BaseObjectData/{name}",
            )

    # Administrators/Registrant is a leaf reference — must resolve to a
    # real EIDR Party ID, not just an attribute hull. However, Registrant
    # itself is never inherited (Administrators isn't in the inheritable
    # group), so this check applies uniformly to root and child records.
    admin = base.get("Administrators")
    if isinstance(admin, dict) and not _has_meaningful_content(admin, "Registrant"):
        report.add(
            code="content.required_field.missing",
            message="Administrators/Registrant is required",
            path="BaseObjectData/Administrators/Registrant",
        )


def _check_controlled_vocabularies(base: CodecDict, report: ValidationReport) -> None:
    """ReferentType, Mode, Status, StructuralType must be in their enums."""
    for field_name, enum_cls in (
        ("ReferentType", ReferentType),
        ("Mode", Mode),
        ("Status", Status),
        ("StructuralType", StructuralType),
    ):
        raw = _scalar(base.get(field_name))
        if raw is None:
            continue  # Missing is a separate error, reported elsewhere
        try:
            enum_cls(raw)
        except ValueError:
            valid = [m.value for m in enum_cls]
            report.add(
                code="content.vocabulary.invalid",
                message=(f"{field_name}={raw!r} is not one of {', '.join(valid)}"),
                path=f"BaseObjectData/{field_name}",
                value=raw,
            )


def _check_credits_bounds(base: CodecDict, report: ValidationReport) -> None:
    """Schema cardinality: ≤2 Directors, ≤4 Actors (maxOccurs in eidr-base)."""
    credits_block = base.get("Credits")
    if not isinstance(credits_block, dict):
        return

    for role, cap, code in (
        ("Director", _MAX_DIRECTORS, "content.credits.too_many_directors"),
        ("Actor", _MAX_ACTORS, "content.credits.too_many_actors"),
    ):
        entries = credits_block.get(role)
        if entries is None:
            continue
        count = len(entries) if isinstance(entries, list) else 1
        if count > cap:
            report.add(
                code=code,
                message=(
                    f"EIDR profile allows at most {cap} "
                    f"{role}{'s' if cap != 1 else ''} per record; got {count}"
                ),
                path=f"BaseObjectData/Credits/{role}",
                value=count,
            )


def _check_creation_type_consistency(extra: CodecValue, report: ValidationReport) -> None:
    """At most one CreationType-bearing block may be present."""
    if not isinstance(extra, dict):
        return  # No ExtraObjectMetadata at all → implicitly Basic; fine
    present = [name for name in _CREATION_BLOCKS if name in extra]
    if len(present) > 1:
        report.add(
            code="content.creation_type.multiple_blocks",
            message=(
                "At most one CreationType-bearing block may appear per "
                f"record; found {', '.join(present)}"
            ),
            path="ExtraObjectMetadata",
            value=present,
        )


def _check_block_required_fields(extra: CodecValue, report: ValidationReport) -> None:
    """Each CreationType-bearing block has its own required fields.

    Empty blocks (e.g., ``<SeriesInfo/>``) are not special-cased here
    — they are caught by the dedicated empty-tag check, which reports
    them as schema-violating regardless of what their required fields
    would have been.

    A field listed with its ``md:`` prefix is also found under its bare
    name, for hand-built records, and is reported by its bare name.

    The optional fields in ``_BLOCK_RECOMMENDATIONS`` are reported as
    warnings (``content.optional_field.missing``) when absent.
    """
    if not isinstance(extra, dict):
        return
    for block_name, required in _BLOCK_REQUIREMENTS.items():
        block = extra.get(block_name)
        if not isinstance(block, dict):
            continue
        for req in required:
            name = req.removeprefix("md:")
            if not (_is_structurally_present(block, req) or _is_structurally_present(block, name)):
                report.add(
                    code="content.required_field.missing",
                    message=f"{block_name}/{name} is required",
                    path=f"ExtraObjectMetadata/{block_name}/{name}",
                )
    for block_name, recommended in _BLOCK_RECOMMENDATIONS.items():
        block = extra.get(block_name)
        if not isinstance(block, dict):
            continue
        for name in recommended:
            if not _is_structurally_present(block, name):
                report.add_warning(
                    code="content.optional_field.missing",
                    message=f"{block_name}/{name} is absent; the schema makes it optional",
                    path=f"ExtraObjectMetadata/{block_name}/{name}",
                )


def _check_composite_info_placement(extra: CodecValue, report: ValidationReport) -> None:
    """CompositeInfo may only co-occur with a Basic or Episode record."""
    if not isinstance(extra, dict):
        return
    if "CompositeInfo" not in extra:
        return
    # Find which CreationType block (if any) is present
    creation_blocks_present = [name for name in _CREATION_BLOCKS if name in extra]
    if not creation_blocks_present:
        return  # Basic — CompositeInfo is allowed
    if creation_blocks_present == ["EpisodeInfo"]:
        return  # Episode + CompositeInfo is allowed
    report.add(
        code="content.composite_info.misplaced",
        message=(
            "CompositeInfo may only appear on Basic or Episode records; "
            f"found alongside {', '.join(creation_blocks_present)}"
        ),
        path="ExtraObjectMetadata/CompositeInfo",
    )


def _check_empty_tags(record: ContentRecord, report: ValidationReport) -> None:
    """The registry rejects any empty tag outright.

    An element with no text, no attributes, and no children is a
    schema-validation error. Users who built records programmatically
    should call :func:`~eidr.models.strip_empty_tags` before
    submission to remove them. The one exception, an empty
    ``md:InternalTrackReference``, is left out by
    :func:`~eidr.models.find_empty_tags` (1.5.1).
    """
    paths = find_empty_tags(record._data)
    for path in paths:
        report.add(
            code="content.empty_tag.forbidden",
            message=(
                "Empty tags are not permitted in EIDR submissions; "
                "remove this element or supply content. "
                "Consider calling strip_empty_tags() before validation."
            ),
            path=path,
        )
