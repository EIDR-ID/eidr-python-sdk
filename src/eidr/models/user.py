r"""The :class:`UserRecord` wrapper for EIDR User-ID records.

An EIDR User (``10.5238/…``) is a login belonging to exactly one Party.
Users authenticate registry calls; the Party they belong to is what the
registry authorizes against. A User record carries the account's
contact details, so it is **personal data**: handle it accordingly.

The shape is fixed by schema 2.7.0 ``userResolutionType``: ``ID``
followed by the ``userGroup`` sequence (``ParentParty``,
``ContactInfo``, ``Active``, ``Username``). Creation
(``userCreationType``) is the same group without the ``ID`` the
registry assigns, plus a ``Password``. The username doubles as the ID
suffix, so ``Username`` and the suffix of ``ID`` are the same string
and obey the same rule (3 to 32 characters of
``[0-9a-zA-Z_#.\\-()]``).

Like :class:`~eidr.models.party.PartyRecord` this is flat, small, and a
typed façade over the same :data:`CodecDict` representation as every
other record.
"""

from __future__ import annotations

from typing import Any

from eidr.codecs import json as _json_codec
from eidr.codecs import xml as _xml_codec
from eidr.codecs._rules import CodecDict
from eidr.codecs.json import WrapperMode
from eidr.errors import EIDRClientError, EIDRIDFormatError
from eidr.models._roots import require_known_root
from eidr.models._shape import root_value
from eidr.models._shape import scalar_text as _scalar_text
from eidr.models._validation import SubmissionMode, ValidationReport
from eidr.models._value_objects import ContactInfo
from eidr.models.ids import EIDRID

__all__ = ["UserRecord"]


#: ``<CreateUser>`` is the write wrapper; the model reads both.
_READABLE_ROOTS: frozenset[str] = frozenset(
    {
        "User",
        "CreateUser",
    }
)


#: Wrapper roots the codec dict may arrive in; ``__init__`` unwraps them.
_WRAPPER_ROOTS: frozenset[str] = frozenset({"User", "CreateUser"})


class UserRecord:
    """Wrapper over an EIDR User-ID record.

    Construct via :meth:`from_xml`, :meth:`from_json`, or
    :meth:`from_codec_dict`. The underlying codec dict remains the
    source of truth and is exposed via :attr:`data`.

    Read accessors are non-validating — the wrapper trusts whatever the
    registry returned.

    A resolved user never carries its password: the registry does not
    return one, and :meth:`~eidr.client.Client.change_user_password` is
    the only way to set one after creation.

    Equality compares the underlying codec dicts, but the hash is the
    object's identity (the codec dict is mutable and cannot be hashed),
    so two equal records hash differently and a ``set`` or ``dict`` key
    keeps both. To deduplicate, key on something hashable: the ID
    (``{r.id: r for r in records}``) or the canonical form
    (``r.to_json_canonical()``). Making records unhashable, which is
    what the eq/hash contract implies for a live mutable view, is a
    2.0 change.
    """

    __slots__ = ("_data", "_root")

    def __init__(self, data: CodecDict) -> None:
        if not isinstance(data, dict):
            raise EIDRClientError(f"UserRecord requires a dict, got {type(data).__name__}")
        self._data: CodecDict = data
        self._root: CodecDict = root_value(data, _WRAPPER_ROOTS)

    # ─── construction ──────────────────────────────────────────────────────

    @classmethod
    def from_codec_dict(cls, data: CodecDict) -> UserRecord:
        """Wrap an existing codec dict."""
        return cls(data)

    @classmethod
    def from_xml(cls, source: bytes | str) -> UserRecord:
        """Parse an EIDR User record from XML bytes or text."""
        # Parse once: the guard's root goes straight to the codec.
        root = require_known_root(source, model=cls.__name__, accepted=_READABLE_ROOTS)
        return cls(_xml_codec.to_codec_dict(root))

    @classmethod
    def from_json(
        cls,
        source: str | bytes | dict[str, Any],
        *,
        wrapper_key: str | None = None,
    ) -> UserRecord:
        """Parse an EIDR User record from JSON text, bytes, or dict."""
        return cls(_json_codec.from_json(source, wrapper_key=wrapper_key))

    # ─── output ────────────────────────────────────────────────────────────

    def to_codec_dict(self) -> CodecDict:
        """Return the underlying codec dict (live view)."""
        return self._data

    def to_xml(self, *, pretty_print: bool = False, xml_declaration: bool = True) -> bytes:
        """Serialize to XML bytes (infoset round trip)."""
        return _xml_codec.to_xml(
            self._data, pretty_print=pretty_print, xml_declaration=xml_declaration
        )

    def to_xml_canonical(self, *, method: str = "c14n2") -> bytes:
        """Serialize to byte-stable canonical XML (signing-ready)."""
        return _xml_codec.to_xml_canonical(self._data, method=method)

    def to_json(self, *, wrapper: WrapperMode = "retain", indent: int | None = 2) -> str:
        """Serialize to JSON text in the SDK codec's encoding (see :mod:`eidr.codecs`)."""
        return _json_codec.to_json(self._data, wrapper=wrapper, indent=indent)

    def to_json_canonical(self, *, wrapper: WrapperMode = "retain") -> str:
        """Serialize to RFC 8785 JCS canonical JSON (signing-ready)."""
        return _json_codec.to_canonical_string(self._data, wrapper=wrapper)

    # ─── data access ───────────────────────────────────────────────────────

    @property
    def data(self) -> CodecDict:
        """The underlying codec dict (source of truth)."""
        return self._data

    @property
    def id(self) -> EIDRID | None:
        """The record's EIDR User ID (``10.5238/…``), parsed and validated."""
        text = _scalar_text(self._root.get("ID"))
        if not text:
            return None
        try:
            return EIDRID.parse(text)
        except EIDRIDFormatError:
            # The one documented failure; anything else is a bug to surface.
            return None

    @property
    def parent_party(self) -> EIDRID | None:
        """The Party this user belongs to — what the registry authorizes against."""
        text = _scalar_text(self._root.get("ParentParty"))
        if not text:
            return None
        try:
            return EIDRID.parse(text)
        except EIDRIDFormatError:
            # The one documented failure; anything else is a bug to surface.
            return None

    @property
    def contact_info(self) -> ContactInfo | None:
        """The user's contact record (personal data)."""
        return ContactInfo.from_codec(self._root.get("ContactInfo"))

    @property
    def active(self) -> bool | None:
        """Whether the account may authenticate.

        There is no user-delete operation in the registry;
        deactivation is how an account is retired.
        """
        raw = _scalar_text(self._root.get("Active"))
        if raw is None:
            return None
        if raw in ("true", "1"):
            return True
        if raw in ("false", "0"):
            return False
        return None

    @property
    def username(self) -> str | None:
        """The login name, which is also the suffix of :attr:`id`."""
        return _scalar_text(self._root.get("Username"))

    # ─── validation ────────────────────────────────────────────────────────

    def validate(self, *, mode: SubmissionMode = None, max_errors: int = 50) -> ValidationReport:
        """Run pre-submission validation over this User record.

        Checks the required fields of schema 2.7.0 ``userGroup``
        (``ParentParty``, ``ContactInfo`` with ``Name`` and
        ``PrimaryEmail``, ``Active``, ``Username``), the username
        pattern, ``xs:boolean`` well-formedness, and the empty-tag rule.

        Args:
            mode: Submission mode. ``"create"`` rejects a present ID
                (the registry assigns it from the username);
                ``"modify"`` requires one. ``None`` validates the ID
                format only when present.
            max_errors: Cap on collected errors (default ``50``).

        Raises:
            ValueError: If ``mode`` is not ``"create"``, ``"modify"``, or None.
        """
        # Deferred: the validator module refers back to the record classes,
        # so loading it on first use keeps import-time dependencies one-way.
        from eidr.models._validate_party_service import validate_user_record

        return validate_user_record(self, mode=mode, max_errors=max_errors)

    def validate_strict(self, *, mode: SubmissionMode = None, max_errors: int = 50) -> None:
        """Run validation and raise on any error.

        Raises:
            EIDRValidationError: When validation reports any error.
        """
        self.validate(mode=mode, max_errors=max_errors).raise_if_errors()

    # ─── dunder methods ────────────────────────────────────────────────────

    def __eq__(self, other: object) -> bool:
        if isinstance(other, UserRecord):
            return self._data == other._data
        return NotImplemented

    def __hash__(self) -> int:
        # Identity, not value: the codec dict is mutable and unhashable.
        # This breaks eq/hash agreement (documented on the class); making
        # records unhashable instead is planned for 2.0 (FCR BA-01, operator D26).
        return id(self)

    def __repr__(self) -> str:
        return f"UserRecord(id={self.id!s}, username={self.username!r})"
