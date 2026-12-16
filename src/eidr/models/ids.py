"""The :class:`EIDRID` value type.

Parse, validate, and convert between representations of EIDR identifiers
per the *EIDR ID Format* specification (v1.51).

Summary of EIDR ID structure
----------------------------

An EIDR ID is a DOI of the form::

    10.<sub-prefix>/<suffix>

where the ``sub-prefix`` categorizes the ID:

==========  ==========  ================================================
Sub-prefix  Category    Description
==========  ==========  ================================================
``5240``    Content     Audiovisual works and related assets
``5237``    Party       Organizations (used in Content and Service records)
``5239``    Service     Audiovisual content delivery services / channels
``5238``    User        Client accounts (used by access control)
==========  ==========  ================================================

Content ID suffix format: ``XXXX-XXXX-XXXX-XXXX-XXXX-C``
    Five groups of 4 hexadecimal digits plus a Mod 37,36 check character.

Party / Service / User ID suffix format: ``XXXX-XXXX``
    Two groups of 4 hexadecimal digits.

This module supports:

* Strict format validation on construction.
* Case-insensitive equality; normalization to uppercase canonical form.
* Detection of sub-prefix category.
* Lossless conversion to/from alternate representations: canonical-no-hyphens,
  filename form (hyphens only), URN (``urn:eidr:``), DOI URN (``urn:doi:``),
  DOI proxy URL, compact-binary (12 bytes), and base64url of compact-binary.

.. note::

   Content ID check-character validation (ISO 7064 Mod 37,36) is enabled by
   default. It can be disabled per-call via ``verify_check=False`` on
   :meth:`EIDRID.parse` when working with potentially-malformed inputs that
   still need to be routed (e.g., during data-cleanup pipelines). The
   registry performs check-character validation on every submission, so it
   is always the authoritative arbiter.
"""

from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from enum import Enum
from typing import Final

from eidr._core.ids import CONTENT_ID_SUFFIX as _CONTENT_ID_SUFFIX
from eidr._core.ids import PARTY_ID_SUFFIX as _PARTY_ID_SUFFIX
from eidr._core.ids import SERVICE_ID_SUFFIX as _SERVICE_ID_SUFFIX
from eidr._core.ids import USER_ID_SUFFIX as _USER_ID_SUFFIX
from eidr.errors import EIDRIDFormatError
from eidr.models._checkchar import (
    compute_check_char,
)
from eidr.models._checkchar import (
    verify_check_char as _verify_check_char,
)

__all__ = ["EIDRID", "SUPERPARTY_SUFFIX", "IDCategory"]


class IDCategory(Enum):
    """The four EIDR ID categories, keyed by sub-prefix."""

    CONTENT = "5240"
    PARTY = "5237"
    SERVICE = "5239"
    USER = "5238"

    @classmethod
    def from_subprefix(cls, subprefix: str) -> IDCategory:
        """Return the category for a sub-prefix string.

        Raises:
            ValueError: If the sub-prefix is not recognized.
        """
        for member in cls:
            if member.value == subprefix:
                return member
        raise ValueError(f"Unknown EIDR sub-prefix: {subprefix!r}")


# ─── ID syntax: every rule below is eidr-core's, vendored ──────────────────
#
# eidr_core.ids is the portfolio's one implementation of EIDR ID syntax,
# vendored as eidr._core.ids at the pin in vendor.toml. Until 2026-10-02
# this module also kept its own Content, Party and Service suffix patterns
# beside the vendored ones, composing only the User rule from upstream.
# Behaviour was identical -- this module normalizes case BEFORE it
# validates, so its upper-case-only patterns and the vendored
# either-case ones accepted the same set -- but a second copy of a shared
# rule is a second chance to drift. eidr-core's dictionary audit flagged
# it, and all four now compose from upstream. Content matched the anchored
# full-ID pattern against a rebuilt ID until eidr-core 0.47.0 exported
# ``CONTENT_ID_SUFFIX`` (2026-10-02), and now composes like the others.
#
# What this module adds on top is NORMALIZATION, not syntax: hex suffixes
# are upper-cased, User suffixes keep their case, and any spelling of the
# superparty suffix becomes the literal lower-case ``superparty``. That
# last one is the single place the SDK and ``eidr_core.ids`` answer
# differently, and both are right, because they answer different
# questions -- see ``SUPERPARTY_SUFFIX``.

#: The one Party ID whose suffix is not hex: the registry operator's own
#: party, ``10.5237/superparty``.
#:
#: **Any spelling parses; the canonical form is lower-case.** Schema 2.7.0
#: ``partyDOIType`` writes the literal lower-case, and XSD patterns are
#: case-sensitive, so ``eidr_core.ids.is_valid_party_id("10.5237/SUPERPARTY")``
#: answers ``False`` -- correctly, for its question, which is whether a
#: string is schema-valid AS WRITTEN. This parser answers a different
#: question, which party a string identifies, and the registry answers it
#: the same way: measured 2026-10-02 on sandbox2 and resolve.eidr.org,
#: ``/party/resolve/`` accepts ``superparty``, ``SUPERPARTY`` and
#: ``SuperParty`` alike and returns ``<ID>10.5237/superparty</ID>`` for all
#: three. DOI names are case-insensitive. So ``EIDRID.parse`` accepts any
#: case and always emits the schema-valid spelling; what it emits passes
#: ``is_valid_party_id``.
SUPERPARTY_SUFFIX = "superparty"

#: The bare-suffix rules, anchored, composed from the vendored source strings
#: rather than parsed out of the anchored patterns' spelling, which a named
#: group or flag upstream would break silently.
_CONTENT_SUFFIX_PATTERN: Final = re.compile("^" + _CONTENT_ID_SUFFIX + "$")
_PARTY_SUFFIX_PATTERN: Final = re.compile("^" + _PARTY_ID_SUFFIX + "$")
_SERVICE_SUFFIX_PATTERN: Final = re.compile("^" + _SERVICE_ID_SUFFIX + "$")

#: User ID suffix: schema 2.7.0 ``userDOIType``, 3 to 32 characters from
#: ``[0-9a-zA-Z_#.-()]``. Until 2026-09-11 this SDK used the ID Format
#: document's general character set (``[A-Za-z0-9._-]{1,64}``), which
#: accepted 2- and 33-64-character names the schema refuses and refused
#: ``#``, ``(``, ``)`` which it allows. The schema is the authority
#: (eidr-core ruling 2026-09-10).
_USER_SUFFIX_PATTERN: Final = re.compile("^" + _USER_ID_SUFFIX + "$")

# Prefix is always "10." followed by a 4-digit sub-prefix.
_PREFIX_PATTERN: Final = re.compile(r"^10\.(\d{4})/(.+)$")

# from_any's filename and base64url probes, compiled once like the rest:
# from_any is what a bulk clean-up loop over a column of IDs calls.
_FILENAME_PATTERN: Final = re.compile(r"^10-(\d{4})-(.+)$", re.IGNORECASE)
_BASE64URL_PATTERN: Final = re.compile(r"^[A-Za-z0-9_\-]+$")


@dataclass(frozen=True)
class EIDRID:
    """A parsed, validated EIDR identifier.

    :class:`EIDRID` is an immutable value object. Construct via the class
    directly or via the :meth:`parse` / :meth:`from_any` / :meth:`from_urn`
    / :meth:`from_base64url` class methods, which also accept alternate
    representations.

    Equality and hashing are case-insensitive (two IDs that differ only in
    case compare equal and hash to the same value).

    An :class:`EIDRID` also compares equal to a string that parses to the
    same ID (``eid == "10.5240/..."``), but that equality is not
    hash-consistent: the ID's hash is never the string's hash, so
    ``eid in {"10.5240/..."}`` is False and ``{eid: 1}.get("10.5240/...")``
    finds nothing. Keep one type in a set or as dict keys: either
    :class:`EIDRID` objects or ``str(eid)`` strings.

    Attributes:
        prefix: The DOI prefix, always ``"10.<subprefix>"``.
        suffix: The canonical-form suffix (uppercase, hyphens preserved).
        category: The :class:`IDCategory` indicated by the sub-prefix.

    Example:
        >>> eid = EIDRID.parse("10.5240/7791-8534-2C23-9030-8610-5")
        >>> eid.category
        <IDCategory.CONTENT: '5240'>
        >>> str(eid)
        '10.5240/7791-8534-2C23-9030-8610-5'
        >>> eid.to_filename()
        '10-5240-7791-8534-2C23-9030-8610-5'
        >>> eid == EIDRID.parse("10.5240/7791-8534-2c23-9030-8610-5")  # case-insens.
        True
    """

    prefix: str
    suffix: str
    category: IDCategory

    def __post_init__(self) -> None:
        # Runtime guard for the (intentionally permissive) constructor:
        # callers can use EIDRID(prefix, suffix, category) directly, but we
        # still validate the final shape and (for Content IDs) the check char.
        object.__setattr__(self, "prefix", self.prefix.strip())
        raw = self.suffix.strip()
        # Same normalisation as parse(): hex suffixes upper-case; user IDs
        # keep their case; the one non-hex party keeps its lower-case
        # literal. Until 2026-09-11 this upper-cased unconditionally, so
        # EIDRID(prefix="10.5237", suffix="superparty", category=PARTY),
        # dataclasses.replace() and from_base64url() all REJECTED the one
        # party record the registry operator owns -- only parse() worked,
        # because it bypasses this method.
        if self.category is IDCategory.USER:
            normalized = raw
        elif self.category is IDCategory.PARTY and raw.lower() == SUPERPARTY_SUFFIX:
            normalized = SUPERPARTY_SUFFIX
        else:
            normalized = raw.upper()
        object.__setattr__(self, "suffix", normalized)
        # Validate that prefix matches the category.
        expected_prefix = f"10.{self.category.value}"
        if self.prefix != expected_prefix:
            raise EIDRIDFormatError(
                f"Prefix {self.prefix!r} does not match category "
                f"{self.category.name} (expected {expected_prefix!r})",
                value=self.canonical(),
            )
        # Validate suffix shape per category.
        self._validate_suffix(self.suffix, self.category)
        # Validate Content ID check character. Direct constructor always verifies;
        # use EIDRID.parse(value, verify_check=False) to accept unverified IDs.
        if self.category is IDCategory.CONTENT:
            self._verify_check_char_or_raise()

    # ─── construction from various representations ────────────────────────

    @classmethod
    def parse(cls, value: str, *, verify_check: bool = True) -> EIDRID:
        """Parse an EIDR ID in canonical DOI form.

        Accepts the canonical form ``10.<subprefix>/<suffix>``, in either
        case. Whitespace is stripped.

        Args:
            value: The ID string.
            verify_check: When True (default), Content IDs must have a valid
                ISO 7064 Mod 37,36 check character. When False, any character
                in the check position is accepted. This opt-out is useful
                when processing potentially-malformed data in cleanup
                pipelines — but note that the registry will always validate
                check characters on submission.

        Returns:
            A validated :class:`EIDRID` instance.

        Raises:
            EIDRIDFormatError: If the string is not a valid EIDR ID, or if
                ``verify_check=True`` and the Content ID check character is
                incorrect.
        """
        if not isinstance(value, str):
            raise EIDRIDFormatError(
                f"EIDR ID must be a string, got {type(value).__name__}",
                value=None,
            )
        stripped = value.strip()
        if not stripped:
            raise EIDRIDFormatError("EIDR ID is empty", value=value)

        match = _PREFIX_PATTERN.match(stripped)
        if match is None:
            raise EIDRIDFormatError(
                f"EIDR ID {value!r} does not match canonical DOI form '10.<subprefix>/<suffix>'",
                value=value,
            )
        subprefix, suffix = match.group(1), match.group(2)

        try:
            category = IDCategory.from_subprefix(subprefix)
        except ValueError as exc:
            raise EIDRIDFormatError(
                f"EIDR ID {value!r} has unknown sub-prefix {subprefix!r}",
                value=value,
            ) from exc

        # Normalize suffix case: upper for hex, preserve case for user IDs.
        # Hex suffixes are upper-cased; user IDs keep their case; the one
        # non-hex party, ``10.5237/superparty``, keeps its literal spelling
        # (schema 2.7.0 partyDOIType; also eidr_core.ids 0.28.0).
        if category is IDCategory.USER or (
            category is IDCategory.PARTY and suffix.lower() == SUPERPARTY_SUFFIX
        ):
            normalized_suffix = suffix if category is IDCategory.USER else SUPERPARTY_SUFFIX
        else:
            normalized_suffix = suffix.upper()
        cls._validate_suffix(normalized_suffix, category)

        instance = cls.__new__(cls)
        # Bypass __post_init__ so we can control check-char verification.
        object.__setattr__(instance, "prefix", f"10.{subprefix}")
        object.__setattr__(instance, "suffix", normalized_suffix)
        object.__setattr__(instance, "category", category)
        if verify_check and category is IDCategory.CONTENT:
            instance._verify_check_char_or_raise()
        return instance

    @classmethod
    def from_any(cls, value: str, *, verify_check: bool = True) -> EIDRID:
        """Parse an EIDR ID from any recognized representation.

        Tries the following formats, in order:

        1. Canonical DOI form (``10.5240/...``)
        2. Filename form (``10-5240-...``)
        3. EIDR-F filename form (``EIDR-F-...``) — Content IDs only
        4. URN form (``urn:eidr:10.5240:...``)
        5. DOI URN form (``urn:doi:10.5240:...``)
        6. DOI proxy URL (``https://doi.org/10.5240/...``) — accepts any
           recognized DOI proxy (``doi.org``, ``dx.doi.org``) and any scheme.
        7. Base64URL of compact binary (exactly 16 characters).

        The canonical form with its hyphens removed is deliberately not
        accepted (see the comment in the body);
        :meth:`canonical_no_hyphens` produces it as an output only.

        Args:
            value: The ID string in any supported representation.
            verify_check: As for :meth:`parse`: pass False to skip the
                Content check-character test, for clean-up pipelines that
                must read malformed IDs. The base64url form recomputes the
                check character, so it is unaffected.

        Returns:
            A validated :class:`EIDRID` instance.

        Raises:
            EIDRIDFormatError: If no recognized form matches.
        """
        if not isinstance(value, str):
            raise EIDRIDFormatError(
                f"EIDR ID must be a string, got {type(value).__name__}",
                value=None,
            )
        s = value.strip()
        if not s:
            raise EIDRIDFormatError("EIDR ID is empty", value=value)

        # 1. Canonical form (fast path).
        if s.startswith("10.") and "/" in s:
            return cls.parse(s, verify_check=verify_check)

        # 6. DOI proxy URL — strip the proxy prefix and recurse.
        lower = s.lower()
        for proxy in (
            "https://doi.org/",
            "http://doi.org/",
            "https://dx.doi.org/",
            "http://dx.doi.org/",
            "doi.org/",
            "dx.doi.org/",
        ):
            if lower.startswith(proxy):
                # Preserve case of the suffix by slicing the original, not the lowercased copy.
                remainder = s[len(proxy) :]
                # The proxy accepts URN forms too; recurse to handle them.
                return cls.from_any(remainder, verify_check=verify_check)

        # 4. URN form: urn:eidr:10.5240:suffix
        if lower.startswith("urn:eidr:"):
            body = s[len("urn:eidr:") :]
            # Expected form: 10.NNNN:<suffix>  (colon, not slash)
            if ":" in body:
                pfx_part, suf_part = body.split(":", 1)
                return cls.parse(f"{pfx_part}/{suf_part}", verify_check=verify_check)

        # 5. DOI URN form: urn:doi:10.NNNN:suffix
        if lower.startswith("urn:doi:"):
            body = s[len("urn:doi:") :]
            if ":" in body:
                pfx_part, suf_part = body.split(":", 1)
                return cls.parse(f"{pfx_part}/{suf_part}", verify_check=verify_check)

        # 2./3. Filename forms (Content IDs have a -5240- segment).
        if s.upper().startswith("EIDR-F-"):
            # EIDR-F implies 10.5240 prefix per EIDR ID Format v1.51 §4.2.1
            suf = s[len("EIDR-F-") :].upper()
            return cls.parse(f"10.5240/{suf}", verify_check=verify_check)

        # 2. Generic filename form: 10-NNNN-<suffix-with-hyphens>
        # (both separators became hyphens). Be lenient on case.
        filename_match = _FILENAME_PATTERN.match(s)
        if filename_match:
            subprefix = filename_match.group(1)
            suf = filename_match.group(2)
            return cls.parse(f"10.{subprefix}/{suf}", verify_check=verify_check)

        # Not attempted: canonical with hyphens removed (10.5240/NNNN...).
        # (We don't attempt to recover this without an explicit opt-in — it
        # is syntactically indistinguishable from a malformed canonical
        # when the slash is present but hyphens are not, and we don't want
        # to paper over user errors silently.)

        # 7. Base64URL of compact binary (16 chars, no padding for 96-bit).
        if len(s) == 16 and _BASE64URL_PATTERN.match(s):
            try:
                return cls.from_base64url(s)
            except EIDRIDFormatError:
                pass

        raise EIDRIDFormatError(
            f"Could not parse EIDR ID from {value!r} (no recognized form matched)",
            value=value,
        )

    @classmethod
    def from_urn(cls, value: str, *, verify_check: bool = True) -> EIDRID:
        """Parse an EIDR ID from its URN representation.

        Accepts both ``urn:eidr:10.NNNN:suffix`` (RFC 7972) and the
        DOI URN form ``urn:doi:10.NNNN:suffix``. ``verify_check`` is as
        for :meth:`parse`.

        Raises:
            EIDRIDFormatError: If ``value`` is not a supported URN.
        """
        lower = value.strip().lower()
        if not lower.startswith(("urn:eidr:", "urn:doi:")):
            raise EIDRIDFormatError(
                f"Not an EIDR URN: {value!r}. Expected 'urn:eidr:...' or 'urn:doi:...'",
                value=value,
            )
        return cls.from_any(value, verify_check=verify_check)

    @classmethod
    def from_base64url(cls, value: str) -> EIDRID:
        """Parse an EIDR ID from its base64url-of-compact-binary representation.

        The compact binary form is always 12 bytes (96 bits); its base64url
        encoding is always exactly 16 characters with no padding.

        For Content IDs, this form is **lossless**: the check character is
        not part of the compact binary representation, but it is
        recomputed on reconstruction (the check character is a deterministic
        function of the suffix, so no information is actually lost).

        Args:
            value: A 16-character base64url string.

        Returns:
            A validated :class:`EIDRID` instance.

        Raises:
            EIDRIDFormatError: If the input is not a valid base64url-96-bit string.
        """
        s = value.strip()
        if len(s) != 16:
            raise EIDRIDFormatError(
                f"Compact-binary base64url must be exactly 16 characters, got {len(s)}",
                value=value,
            )
        # base64url to bytes (12 bytes)
        try:
            raw = base64.urlsafe_b64decode(s + "==")  # pad defensively
        # binascii.Error is a ValueError subclass, so one clause covers both.
        except ValueError as exc:
            raise EIDRIDFormatError(f"Invalid base64url input: {value!r}", value=value) from exc
        if len(raw) != 12:
            raise EIDRIDFormatError(
                f"Compact-binary input must decode to 12 bytes, got {len(raw)}",
                value=value,
            )

        # First 16 bits: sub-prefix as integer
        subprefix_int = (raw[0] << 8) | raw[1]
        subprefix = str(subprefix_int)
        try:
            category = IDCategory.from_subprefix(subprefix)
        except ValueError as exc:
            raise EIDRIDFormatError(
                f"Compact-binary sub-prefix {subprefix!r} is not a recognized EIDR sub-prefix",
                value=value,
            ) from exc

        if category is IDCategory.CONTENT:
            # 80 bits of suffix; compute check char deterministically.
            suffix_hex = raw[2:].hex().upper()  # 20 hex digits
            check = compute_check_char(suffix_hex)
            formatted = (
                f"{suffix_hex[0:4]}-{suffix_hex[4:8]}-{suffix_hex[8:12]}-"
                f"{suffix_hex[12:16]}-{suffix_hex[16:20]}-{check}"
            )
            return cls(
                prefix=f"10.{subprefix}",
                suffix=formatted,
                category=category,
            )

        # Party/Service: next 32 bits are the 8-hex-digit suffix; remaining 48
        # bits are zero-padding. See EIDR ID Format v1.51 §3.1.1.
        suffix_bytes = raw[2:6]
        hex_suffix = suffix_bytes.hex().upper()
        formatted = f"{hex_suffix[:4]}-{hex_suffix[4:]}"
        return cls(
            prefix=f"10.{subprefix}",
            suffix=formatted,
            category=category,
        )

    # ─── output / conversion ──────────────────────────────────────────────

    def canonical(self) -> str:
        """Return the canonical DOI form: ``10.<subprefix>/<suffix>``."""
        return f"{self.prefix}/{self.suffix}"

    def canonical_no_hyphens(self) -> str:
        """Return the canonical form with hyphens removed from the suffix."""
        return f"{self.prefix}/{self.suffix.replace('-', '')}"

    def to_filename(self) -> str:
        """Return the filename form: ``10-NNNN-...`` (slash and dot replaced with hyphens).

        Per EIDR ID Format v1.51 §3.7.1.
        """
        return self.canonical().replace("/", "-").replace(".", "-")

    def to_urn(self) -> str:
        """Return the RFC 7972 URN form: ``urn:eidr:10.NNNN:suffix``.

        Officially defined only for Content IDs, but syntactically valid for
        any EIDR ID.
        """
        return f"urn:eidr:{self.prefix}:{self.suffix}"

    def to_doi_urn(self) -> str:
        """Return the DOI URN form: ``urn:doi:10.NNNN:suffix``."""
        return f"urn:doi:{self.prefix}:{self.suffix}"

    def to_proxy_url(self, scheme: str = "https") -> str:
        """Return the DOI proxy URL: ``https://doi.org/10.NNNN/suffix``.

        Args:
            scheme: ``"https"`` (preferred per EIDR ID Format v1.51) or ``"http"``.
        """
        if scheme not in ("https", "http"):
            raise ValueError(f"scheme must be 'https' or 'http', got {scheme!r}")
        return f"{scheme}://doi.org/{self.canonical()}"

    def to_compact_binary(self) -> bytes:
        """Return the 12-byte compact-binary representation.

        For Content IDs, the output is the 16-bit sub-prefix followed by
        the 80-bit suffix (hex digits of the 5 quads, check character omitted).

        For Party and Service IDs, the output is the 16-bit sub-prefix,
        the 32-bit suffix (8 hex digits), and 48 bits of zero padding.

        User IDs have no compact-binary form here: every User ID raises,
        whatever its suffix. (:meth:`from_base64url` still reads sub-prefix
        5238, pending a check of the ID Format specification, so a User ID
        built that way cannot be re-encoded.)

        Returns:
            A 12-byte ``bytes`` object.

        Raises:
            NotImplementedError: For every User ID.
            EIDRIDFormatError: For a Content, Party, or Service suffix with
                the wrong number of hex digits.
        """
        subprefix_int = int(self.category.value)
        prefix_bytes = subprefix_int.to_bytes(2, byteorder="big")

        hex_only = self.suffix.replace("-", "")

        if self.category is IDCategory.CONTENT:
            # 20 hex digits = 80 bits = 10 bytes; drop check char (last char).
            suffix_hex = hex_only[:-1]
            if len(suffix_hex) != 20:
                raise EIDRIDFormatError(
                    f"Content ID suffix {self.suffix!r} does not have 20 hex digits "
                    f"before the check character",
                    value=self.canonical(),
                )
            return prefix_bytes + bytes.fromhex(suffix_hex)

        if self.category in (IDCategory.PARTY, IDCategory.SERVICE):
            # 8 hex digits = 32 bits = 4 bytes; pad to 10 bytes with zeros.
            # (The literal superparty suffix has no binary form.)
            if len(hex_only) != 8:
                raise EIDRIDFormatError(
                    f"{self.category.name} ID suffix {self.suffix!r} does not have 8 hex digits",
                    value=self.canonical(),
                )
            return prefix_bytes + bytes.fromhex(hex_only) + bytes(6)

        # User
        raise NotImplementedError("Compact-binary form is not defined for User IDs.")

    def to_base64url(self) -> str:
        """Return the base64url encoding of the compact-binary form.

        Always exactly 16 characters (96 bits input, no padding emitted).
        """
        raw = self.to_compact_binary()
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    # ─── dunder methods ───────────────────────────────────────────────────

    def __str__(self) -> str:
        return self.canonical()

    def __eq__(self, other: object) -> bool:
        # Case-insensitive equality per EIDR ID Format v1.51 §2.2.
        if isinstance(other, EIDRID):
            return (
                self.prefix.lower() == other.prefix.lower()
                and self.suffix.lower() == other.suffix.lower()
            )
        if isinstance(other, str):
            try:
                return self == EIDRID.parse(other)
            except EIDRIDFormatError:
                return False
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self.prefix.lower(), self.suffix.lower()))

    # ─── category convenience ─────────────────────────────────────────────

    @property
    def is_content(self) -> bool:
        """True if this is a Content ID (sub-prefix 5240)."""
        return self.category is IDCategory.CONTENT

    @property
    def is_party(self) -> bool:
        """True if this is a Party ID (sub-prefix 5237)."""
        return self.category is IDCategory.PARTY

    @property
    def is_service(self) -> bool:
        """True if this is a Service ID (sub-prefix 5239)."""
        return self.category is IDCategory.SERVICE

    @property
    def is_user(self) -> bool:
        """True if this is a User ID (sub-prefix 5238)."""
        return self.category is IDCategory.USER

    # ─── internal validation ──────────────────────────────────────────────

    @staticmethod
    def _validate_suffix(suffix: str, category: IDCategory) -> None:
        """Validate that ``suffix`` conforms to the shape required by ``category``.

        Raises :class:`EIDRIDFormatError` on any mismatch.
        """
        if category is IDCategory.CONTENT:
            if not _CONTENT_SUFFIX_PATTERN.match(suffix):
                raise EIDRIDFormatError(
                    f"Content ID suffix {suffix!r} does not match "
                    f"'XXXX-XXXX-XXXX-XXXX-XXXX-C' pattern",
                    value=f"10.5240/{suffix}",
                )
        elif category is IDCategory.PARTY:
            # The vendored rule includes the literal ``superparty``, which
            # parse() has already normalized to lower case.
            if not _PARTY_SUFFIX_PATTERN.match(suffix):
                raise EIDRIDFormatError(
                    f"PARTY ID suffix {suffix!r} does not match 'XXXX-XXXX' pattern",
                    value=f"10.5237/{suffix}",
                )
        elif category is IDCategory.SERVICE:
            if not _SERVICE_SUFFIX_PATTERN.match(suffix):
                raise EIDRIDFormatError(
                    f"SERVICE ID suffix {suffix!r} does not match 'XXXX-XXXX' pattern",
                    value=f"10.5239/{suffix}",
                )
        # A hex-quad user name (``ABCD-1234``) needs no separate branch:
        # nine characters, all in the userDOIType set, so the vendored rule
        # accepts it.
        elif category is IDCategory.USER and not _USER_SUFFIX_PATTERN.match(suffix):
            raise EIDRIDFormatError(
                f"User ID suffix {suffix!r} must be 3 to 32 characters from "
                f"the schema's userDOIType set (letters, digits, and _ # . - ( ))",
                value=f"10.5238/{suffix}",
            )

    # ─── check-character support ──────────────────────────────────────────

    def verify_check_char(self) -> bool:
        """Return True if this Content ID's check character is valid.

        For Party, Service, and User IDs (which have no check character),
        always returns ``True``.

        Example:
            >>> EIDRID.parse("10.5240/7791-8534-2C23-9030-8610-5").verify_check_char()
            True
            >>> EIDRID.parse(
            ...     "10.5240/7791-8534-2C23-9030-8610-X",
            ...     verify_check=False,
            ... ).verify_check_char()
            False
        """
        if self.category is not IDCategory.CONTENT:
            return True
        hex_only = self.suffix.replace("-", "")
        return _verify_check_char(hex_only[:-1], hex_only[-1])

    def _verify_check_char_or_raise(self) -> None:
        """Validate the Content ID check character, raising on mismatch.

        No-op for non-Content categories. Internal helper used by
        ``__post_init__`` and :meth:`parse` (when ``verify_check=True``).
        """
        if self.category is not IDCategory.CONTENT:
            return
        hex_only = self.suffix.replace("-", "")
        suffix_hex = hex_only[:-1]
        actual_check = hex_only[-1]
        expected_check = compute_check_char(suffix_hex)
        if expected_check != actual_check:
            raise EIDRIDFormatError(
                f"Content ID check character is invalid: {self.canonical()!r} "
                f"has check {actual_check!r} but should be {expected_check!r}",
                value=self.canonical(),
            )
