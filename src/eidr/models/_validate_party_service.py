"""Pre-submission validation for Party, Service, and User records.

Validates :class:`PartyRecord`, :class:`ServiceRecord`, and
:class:`UserRecord` before a register/modify submission.

Party and Service records are flat — no inheritance, no parent/child
hierarchy, no business-rule field population at submission time.
Every schema-required field must be supplied directly. The validators
here enforce the EIDR submission profile for these record types:

- **Party:** ``PartyName``, ``ContactInfo``, and ``Active`` required
  (per schema). ``ContactInfo`` must carry its own schema-required
  sub-fields (``Name``, ``PrimaryEmail``). ``AllowedRoles`` values are
  validated against the schema's ``administratorTypeType``.
- **Service:** ``ServiceName``, ``Active`` required. ``DeliveryModel``
  values validated against {Linear, VOD, Other}. Cardinality bounds
  enforced per the schema.
- **User:** the schema 2.7.0 ``userGroup`` sequence — ``ParentParty``,
  ``ContactInfo`` (with ``Name`` and ``PrimaryEmail``), ``Active``, and
  ``Username`` — all required, with ``Username`` matching
  ``usernameType`` (3 to 32 characters of ``[0-9a-zA-Z_#.-()]``, the
  same rule as the ID suffix).
- **ID presence** depends on submission mode: ``"create"`` → ID
  must NOT be present (registry assigns it); ``"modify"`` → ID
  MUST be present; ``None`` → validate format if present, otherwise
  don't enforce. See :data:`SubmissionMode`.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from eidr._core.ids import USER_ID_SUFFIX
from eidr.errors import EIDRIDFormatError
from eidr.models._empty_tags import find_empty_tags

# None of these imports a validator, so they sit at module level; only the
# record classes (which import the validators lazily) stay under
# TYPE_CHECKING.
from eidr.models._shape import has_meaningful_content as _has_meaningful_content
from eidr.models._shape import is_structurally_present as _is_structurally_present
from eidr.models._shape import scalar_text as _scalar

# SubmissionMode lives in _validation so the content validator shares it;
# it stays importable (and in __all__) here, where it was first defined.
from eidr.models._validation import SubmissionMode, ValidationReport, require_submission_mode
from eidr.models.ids import EIDRID

if TYPE_CHECKING:
    from eidr.codecs._rules import CodecDict
    from eidr.models.party import PartyRecord
    from eidr.models.service import ServiceRecord
    from eidr.models.user import UserRecord

__all__ = [
    "SubmissionMode",
    "validate_party_record",
    "validate_service_record",
    "validate_user_record",
]


_DELIVERY_MODELS: frozenset[str] = frozenset({"Linear", "VOD", "Other"})

_ALLOWED_ROLES: frozenset[str] = frozenset(
    {
        "AssociatedOrg",
        "Registrant",
        "MetadataAuthority",
        "EncodingAgent",
        "Writer",
        "Reader",
        "ServiceAdmin",
        "AltIDWriter",
    }
)


def _check_boolean(
    container: CodecDict, field_name: str, path: str, report: ValidationReport
) -> None:
    """An xs:boolean field must be true/false/1/0 when present."""
    raw = _scalar(container.get(field_name))
    if raw is None:
        return
    if raw not in ("true", "false", "1", "0"):
        report.add(
            code="record.vocabulary.invalid",
            message=(
                f"{field_name}={raw!r} is not a valid xs:boolean (expected true, false, 1, or 0)"
            ),
            path=path,
            value=raw,
        )


def _check_contact_info(root: CodecDict, report: ValidationReport, *, record_kind: str) -> None:
    """``ContactInfo`` is required, with its own required ``Name`` and ``PrimaryEmail``.

    Shared by Party and User, whose blocks were identical but for the
    code prefix and path. The wire spelling is ``md:Name`` /
    ``md:PrimaryEmail`` (MovieLabs namespace); bare names are accepted
    for hand-built records.
    """
    lower = record_kind.lower()
    if not _is_structurally_present(root, "ContactInfo"):
        report.add(
            code=f"{lower}.required_field.missing",
            message="ContactInfo is required",
            path=f"{record_kind}/ContactInfo",
        )
        return
    ci = root.get("ContactInfo")
    if not isinstance(ci, dict):
        return
    if not (_has_meaningful_content(ci, "md:Name") or _has_meaningful_content(ci, "Name")):
        report.add(
            code=f"{lower}.required_field.missing",
            message="ContactInfo/Name is required",
            path=f"{record_kind}/ContactInfo/Name",
        )
    if not (
        _has_meaningful_content(ci, "md:PrimaryEmail")
        or _has_meaningful_content(ci, "PrimaryEmail")
    ):
        report.add(
            code=f"{lower}.required_field.missing",
            message="ContactInfo/PrimaryEmail is required",
            path=f"{record_kind}/ContactInfo/PrimaryEmail",
        )


def _check_active(root: CodecDict, report: ValidationReport, *, record_kind: str) -> None:
    """``Active`` is required and must be an ``xs:boolean`` (all three record types)."""
    if not _is_structurally_present(root, "Active"):
        report.add(
            code=f"{record_kind.lower()}.required_field.missing",
            message="Active is required",
            path=f"{record_kind}/Active",
        )
    else:
        _check_boolean(root, "Active", f"{record_kind}/Active", report)


def _check_id_for_mode(
    root: CodecDict,
    report: ValidationReport,
    *,
    record_kind: str,
    mode: SubmissionMode,
) -> None:
    """ID-mode check: create rejects present ID; modify requires it.

    "Present" means structurally present (an ``<ID>`` element is there,
    even with no text); the Content validator applies the same rule.
    """
    id_present = _is_structurally_present(root, "ID")
    lower = record_kind.lower()

    if mode == "create" and id_present:
        report.add(
            code=f"{lower}.id.unexpected",
            message=(
                f"ID must NOT be present on {record_kind} create payloads; "
                "the registry assigns the ID."
            ),
            path=f"{record_kind}/ID",
            value=_scalar(root.get("ID")),
        )
        return

    if mode == "modify" and not id_present:
        report.add(
            code=f"{lower}.required_field.missing",
            message=f"ID is required on {record_kind} modify payloads",
            path=f"{record_kind}/ID",
        )
        return

    if not id_present:
        return

    raw = _scalar(root.get("ID"))
    try:
        EIDRID.parse(raw or "")
    except EIDRIDFormatError as exc:
        report.add(
            code=f"{lower}.id.invalid",
            message=f"ID is not a valid EIDR identifier: {exc}",
            path=f"{record_kind}/ID",
            value=raw,
        )


def _check_empty_tags(codec_dict: CodecDict, report: ValidationReport, *, code_prefix: str) -> None:
    """The registry rejects any empty tag outright."""
    for path in find_empty_tags(codec_dict):
        report.add(
            code=f"{code_prefix}.empty_tag.forbidden",
            message=(
                "Empty tags are not permitted in EIDR submissions; "
                "remove this element or supply content. "
                "Consider calling strip_empty_tags() before validation."
            ),
            path=path,
        )


def validate_party_record(
    record: PartyRecord,
    *,
    mode: SubmissionMode = None,
    max_errors: int = 50,
) -> ValidationReport:
    """Run pre-submission validation over a PartyRecord.

    Args:
        record: The record to validate.
        mode: Submission mode — ``"create"`` (ID absent), ``"modify"``
            (ID required), or ``None`` (validate format only).
        max_errors: Cap on collected errors.
    """
    require_submission_mode(mode)
    report = ValidationReport(max_errors=max_errors)
    root = record._root

    _check_id_for_mode(root, report, record_kind="Party", mode=mode)

    # PartyName — required, must contain md:DisplayName
    if not _is_structurally_present(root, "PartyName"):
        report.add(
            code="party.required_field.missing",
            message="PartyName is required",
            path="Party/PartyName",
        )
    else:
        pn = root.get("PartyName")
        if isinstance(pn, dict) and not _has_meaningful_content(pn, "md:DisplayName"):
            report.add(
                code="party.required_field.missing",
                message="PartyName/md:DisplayName is required",
                path="Party/PartyName/md:DisplayName",
            )

    # ContactInfo — required, with schema-required sub-fields (Name,
    # PrimaryEmail). Despite operational reality that many Parties
    # represent long-defunct organizations with no real contact,
    # the schema requires this and the library matches the schema.
    # (A future schema revision may relax this.)
    _check_contact_info(root, report, record_kind="Party")

    # Active — required xs:boolean
    _check_active(root, report, record_kind="Party")

    # AllowedRoles — controlled vocabulary (administratorTypeType)
    roles = root.get("AllowedRoles")
    if roles is not None:
        role_list = roles if isinstance(roles, list) else [roles]
        for i, entry in enumerate(role_list):
            val = _scalar(entry)
            if val is not None and val not in _ALLOWED_ROLES:
                report.add(
                    code="party.vocabulary.invalid",
                    message=(
                        f"AllowedRoles={val!r} is not one of {', '.join(sorted(_ALLOWED_ROLES))}"
                    ),
                    path=(
                        f"Party/AllowedRoles[{i}]"
                        if isinstance(roles, list)
                        else "Party/AllowedRoles"
                    ),
                    value=val,
                )

    # AlternatePartyName — schema cardinality cap
    alt = root.get("AlternatePartyName")
    if isinstance(alt, list) and len(alt) > 20:
        report.add(
            code="party.cardinality.exceeded",
            message=(f"AlternatePartyName is bounded at 20 entries; got {len(alt)}"),
            path="Party/AlternatePartyName",
            value=len(alt),
        )

    _check_empty_tags(record._data, report, code_prefix="party")

    return report


def validate_service_record(
    record: ServiceRecord,
    *,
    mode: SubmissionMode = None,
    max_errors: int = 50,
) -> ValidationReport:
    """Run pre-submission validation over a ServiceRecord.

    Args:
        record: The record to validate.
        mode: Submission mode — ``"create"`` (ID absent), ``"modify"``
            (ID required), or ``None`` (validate format only).
        max_errors: Cap on collected errors.
    """
    require_submission_mode(mode)
    report = ValidationReport(max_errors=max_errors)
    root = record._root

    _check_id_for_mode(root, report, record_kind="Service", mode=mode)

    # ServiceName — required, with md:DisplayName
    if not _is_structurally_present(root, "ServiceName"):
        report.add(
            code="service.required_field.missing",
            message="ServiceName is required",
            path="Service/ServiceName",
        )
    else:
        sn = root.get("ServiceName")
        if isinstance(sn, dict) and not _has_meaningful_content(sn, "md:DisplayName"):
            report.add(
                code="service.required_field.missing",
                message="ServiceName/md:DisplayName is required",
                path="Service/ServiceName/md:DisplayName",
            )

    # Active — required xs:boolean
    _check_active(root, report, record_kind="Service")

    # DeliveryModel — controlled vocabulary when present
    dms = root.get("DeliveryModel")
    if dms is not None:
        raw_list = dms if isinstance(dms, list) else [dms]
        for i, entry in enumerate(raw_list):
            val = _scalar(entry)
            if val is not None and val not in _DELIVERY_MODELS:
                report.add(
                    code="service.vocabulary.invalid",
                    message=(
                        f"DeliveryModel={val!r} is not one of {', '.join(sorted(_DELIVERY_MODELS))}"
                    ),
                    path=(
                        f"Service/DeliveryModel[{i}]"
                        if isinstance(dms, list)
                        else "Service/DeliveryModel"
                    ),
                    value=val,
                )

    # Cardinality bounds per the schema
    for field_name, cap in (
        ("AlternateServiceName", 10),
        ("AlternateID", 10),
        ("OtherAffiliation", 10),
        ("DeliveryModel", 4),
    ):
        raw_val = root.get(field_name)
        if isinstance(raw_val, list) and len(raw_val) > cap:
            report.add(
                code="service.cardinality.exceeded",
                message=(f"{field_name} is bounded at {cap} entries; got {len(raw_val)}"),
                path=f"Service/{field_name}",
                value=len(raw_val),
            )

    # Parent — when present, must be a valid EIDR ID (syntax only).
    if _is_structurally_present(root, "Parent"):
        raw = _scalar(root.get("Parent"))
        try:
            EIDRID.parse(raw or "")
        except EIDRIDFormatError as exc:
            report.add(
                code="service.parent.invalid",
                message=f"Parent is not a valid EIDR identifier: {exc}",
                path="Service/Parent",
                value=raw,
            )

    _check_empty_tags(record._data, report, code_prefix="service")

    return report


def validate_user_record(
    record: UserRecord,
    *,
    mode: SubmissionMode = None,
    max_errors: int = 50,
) -> ValidationReport:
    """Run pre-submission validation over a UserRecord.

    Every field of schema 2.7.0 ``userGroup`` is required, so this is
    mostly presence checking. The one content rule is the username
    pattern, which is worth checking locally because the registry
    derives the user's ID suffix from it: a username the schema
    refuses produces an ID that cannot exist.

    Args:
        record: The record to validate.
        mode: Submission mode — ``"create"`` (ID absent; the registry
            assigns ``10.5238/<username>``), ``"modify"`` (ID
            required), or ``None`` (validate format only).
        max_errors: Cap on collected errors.
    """
    require_submission_mode(mode)
    report = ValidationReport(max_errors=max_errors)
    root = record._root

    _check_id_for_mode(root, report, record_kind="User", mode=mode)

    # ParentParty — required; the Party the registry authorizes against.
    if not _has_meaningful_content(root, "ParentParty"):
        report.add(
            code="user.required_field.missing",
            message="ParentParty is required",
            path="User/ParentParty",
        )
    else:
        raw = _scalar(root.get("ParentParty"))
        try:
            parsed = EIDRID.parse(raw or "")
        except EIDRIDFormatError as exc:
            report.add(
                code="user.parent_party.invalid",
                message=f"ParentParty is not a valid EIDR identifier: {exc}",
                path="User/ParentParty",
                value=raw,
            )
        else:
            if not parsed.is_party:
                report.add(
                    code="user.parent_party.invalid",
                    message=f"ParentParty must be a Party ID (10.5237/...), got {raw!r}",
                    path="User/ParentParty",
                    value=raw,
                )

    # ContactInfo — required, with its own schema-required sub-fields.
    # The wire spelling is the MovieLabs namespace; bare names are
    # accepted for hand-built records, as for Party.
    _check_contact_info(root, report, record_kind="User")

    # Active — required xs:boolean.
    _check_active(root, report, record_kind="User")

    # Username — required, and must match usernameType. The registry
    # builds the user's ID from it, so a bad one is not recoverable
    # after creation: there is no rename and no user delete.
    if not _has_meaningful_content(root, "Username"):
        report.add(
            code="user.required_field.missing",
            message="Username is required",
            path="User/Username",
        )
    else:
        username = _scalar(root.get("Username")) or ""
        if not re.fullmatch(USER_ID_SUFFIX, username):
            report.add(
                code="user.username.invalid",
                message=(
                    "Username must be 3 to 32 characters from "
                    "[0-9a-zA-Z_#.-()] (schema usernameType); "
                    f"got {username!r}"
                ),
                path="User/Username",
                value=username,
            )

    _check_empty_tags(record._data, report, code_prefix="user")

    return report
