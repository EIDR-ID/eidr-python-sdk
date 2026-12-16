"""Public model layer for the EIDR SDK.

The public names are the ones in :data:`__all__`, grouped there by theme:
IDs (:class:`~eidr.models.ids.EIDRID`), the record wrappers
(:class:`~eidr.models.content.ContentRecord`, ``PartyRecord``,
``ServiceRecord``, ``UserRecord``, ``VirtualFields``), the identifier
views, the :func:`parse` dispatcher, the CreationType block views, value
objects, enums, validation types, and the empty-tag and whitespace
utilities. That list is the one kept up to date; this docstring does not
repeat it.

The auto-generated typed Digital sub-model lives at
:mod:`eidr.models.digital`, accessed via
:meth:`ManifestationInfo.digital_typed` and
:meth:`ManifestationInfo.set_digital`. It requires the ``[digital]``
install extra.
"""

from __future__ import annotations

from eidr.models._empty_tags import find_empty_tags, strip_empty_tags
from eidr.models._normalize import normalize_whitespace
from eidr.models._parse import ParsedRecord, parse, parse_codec_dict
from eidr.models._validation import ValidationError, ValidationReport
from eidr.models._value_objects import (
    AliasContinuation,
    AlternateID,
    AlternateResourceName,
    AssociatedOrg,
    ContactInfo,
    Credit,
    OrgName,
    Parent,
    Phone,
)
from eidr.models.altids import (
    AlternateIDList,
    LinkedAlternateID,
    LinkedAlternateIDList,
    LinkedURL,
)
from eidr.models.content import (
    ClipInfo,
    CompilationInfo,
    CompositeInfo,
    ContentRecord,
    EditInfo,
    EpisodeInfo,
    ManifestationInfo,
    SeasonInfo,
    SeriesInfo,
)
from eidr.models.enums import (
    CreationType,
    Mode,
    ReferentType,
    Status,
    StructuralType,
)
from eidr.models.ids import EIDRID, IDCategory
from eidr.models.kernel import (
    KernelAgent,
    KernelIdentifier,
    KernelLinkedCreation,
    KernelMetadata,
    KernelName,
    KernelReferentCreation,
    KernelReferentParty,
    KernelURI,
)
from eidr.models.party import PartyRecord
from eidr.models.service import ServiceRecord
from eidr.models.user import UserRecord
from eidr.models.virtual import VirtualFields

__all__ = [  # noqa: RUF022 — grouped by theme, not alphabetically, for readability
    # IDs
    "EIDRID",
    "IDCategory",
    # Records
    "ContentRecord",
    "PartyRecord",
    "ServiceRecord",
    "UserRecord",
    "VirtualFields",
    # Identifier views (resolution types that are not records)
    "AlternateIDList",
    "KernelMetadata",
    "LinkedAlternateIDList",
    "LinkedAlternateID",
    "LinkedURL",
    "KernelAgent",
    "KernelIdentifier",
    "KernelLinkedCreation",
    "KernelName",
    "KernelReferentCreation",
    "KernelReferentParty",
    "KernelURI",
    # Dispatcher
    "parse",
    "parse_codec_dict",
    "ParsedRecord",
    # CreationType-specific block views
    "SeriesInfo",
    "SeasonInfo",
    "EpisodeInfo",
    "EditInfo",
    "ClipInfo",
    "ManifestationInfo",
    "CompilationInfo",
    "CompositeInfo",
    # Value objects
    "AliasContinuation",
    "AlternateID",
    "AlternateResourceName",
    "AssociatedOrg",
    "ContactInfo",
    "Credit",
    "OrgName",
    "Parent",
    "Phone",
    # Enums
    "CreationType",
    "ReferentType",
    "StructuralType",
    "Mode",
    "Status",
    # Validation
    "ValidationError",
    "ValidationReport",
    # Empty-tag and whitespace utilities
    "find_empty_tags",
    "normalize_whitespace",
    "strip_empty_tags",
]
