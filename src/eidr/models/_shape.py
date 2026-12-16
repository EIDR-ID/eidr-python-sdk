"""Codec-dict shape helpers shared by the model modules.

Each of these was copied into several modules (``_scalar_text`` seven
times) and the copies had begun to drift. They live here once; the
modules import them under their old private names so call sites read as
before.

Every function is a pure reader of the codec shape described in
:mod:`eidr.codecs`: leaf text as a ``str``, text-plus-attributes as a
dict with the text under ``"value"``, and repeatable elements as lists
(including singleton lists where the name-based cardinality hints mark
an element repeatable that a given context makes singular).
"""

from __future__ import annotations

from typing import Any

from eidr.codecs._rules import ATTR_PREFIX, TEXT_KEY, CodecDict, CodecValue

__all__ = [
    "as_list_copy",
    "ensure_list",
    "has_meaningful_content",
    "is_structurally_present",
    "root_value",
    "scalar_text",
    "stripped_text",
    "unwrap_one",
    "value_has_content",
]


def root_value(data: CodecDict, wrappers: frozenset[str]) -> CodecDict:
    """Return the inner dict of a single-key wrapper, else ``data`` itself.

    A record's codec dict may arrive wrapped (``{"Party": {...}}``) or
    already unwrapped; the models accept both. ``wrappers`` names the
    root elements a model unwraps.
    """
    if not data:
        return {}
    if len(data) == 1:
        only_key = next(iter(data))
        if only_key in wrappers:
            inner = data[only_key]
            if isinstance(inner, dict):
                return inner
    return data


def ensure_list(value: CodecValue) -> list[Any]:
    """Coerce an optional CodecValue to a list. ``None`` → ``[]``, scalar → ``[scalar]``.

    A list comes back as the same object, not a copy.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def scalar_text(value: CodecValue) -> str | None:
    """Extract a leaf text value, supporting all shapes the codec emits.

    * ``"text"`` → ``"text"``
    * ``{"value": "text", ...}`` → ``"text"`` (text plus attributes)
    * ``["text"]`` or ``[{"value": "text", ...}]`` → ``"text"`` (a
      singleton list, emitted when the raw schema declares an element
      repeatable but the EIDR profile constrains it to one value in this
      context, for example ``md:DisplayName`` inside a Director credit)
    * ``None`` and anything else → ``None``

    Deliberately permissive: the wrapper layer trusts whatever the codec
    emits. Whitespace is kept as is.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        text = value.get(TEXT_KEY)
        return text if isinstance(text, str) else None
    if isinstance(value, list) and len(value) == 1:
        return scalar_text(value[0])
    return None


def unwrap_one(value: CodecValue) -> CodecValue:
    """Unwrap a single-element list; anything else comes back unchanged.

    The codec decides between a scalar and a list from its cardinality
    hints, which are keyed on element NAME and know nothing about the
    DOI namespace. ``<type>`` is repeatable somewhere in the EIDR
    schemas, so a DOI kernel's ``<type>`` arrives as a one-element list
    even though the DOI schema makes it singular. Accepting both shapes
    here is the same accommodation
    :meth:`~eidr.models.AlternateID.from_codec` already makes.
    """
    if isinstance(value, list) and len(value) == 1:
        unwrapped: CodecValue = value[0]
        return unwrapped
    return value


def stripped_text(value: CodecValue) -> str | None:
    """The stripped text of a scalar, singleton list, or attributed dict.

    Unlike :func:`scalar_text`, surrounding whitespace is removed and an
    empty result is ``None``: the identifier views read IDs and URLs,
    where whitespace is never meaningful.
    """
    value = unwrap_one(value)
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, dict):
        inner = value.get(TEXT_KEY)
        if isinstance(inner, str):
            return inner.strip() or None
    return None


def as_list_copy(value: CodecValue) -> list[CodecValue]:
    """Coerce an optional, possibly-scalar codec value to a NEW list."""
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    return [value]


def is_structurally_present(container: CodecDict | None, key: str) -> bool:
    """True iff ``container`` has ``key`` bound to a non-empty value.

    Attribute-only elements (dicts with only attribute keys, like
    ``<AssociatedOrg organizationID="..."/>``) qualify as present
    here: the registry may apply business rules to populate their
    content from the attribute, so requiring a text payload would
    reject records that are valid on the wire.

    Use for checks of the form "is this element *there at all*?":
    parent containers, references that may be populated by business
    rules, and similar.
    """
    if container is None or not isinstance(container, dict):
        return False
    val = container.get(key)
    if val is None:
        return False
    return not (isinstance(val, (list, dict, str)) and len(val) == 0)


def has_meaningful_content(container: CodecDict | None, key: str) -> bool:
    """True iff ``container``'s ``key`` has real text/child content.

    Stricter than :func:`is_structurally_present`: an element with only
    attributes (and no text, no children) does NOT count as having
    meaningful content. Use for leaf-like required fields where the
    registry expects an actual value (``ResourceName``, ``Registrant``),
    not a reference-by-attribute.
    """
    if container is None or not isinstance(container, dict):
        return False
    val = container.get(key)
    if val is None:
        return False
    if isinstance(val, str):
        return bool(val)
    if isinstance(val, list):
        return any(value_has_content(item) for item in val)
    if isinstance(val, dict):
        return value_has_content(val)
    return True  # type: ignore[unreachable]  # pragma: no cover


def value_has_content(value: CodecValue) -> bool:
    """Does a value carry text or child elements (as opposed to only attributes)?"""
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value)
    if isinstance(value, list):
        return any(value_has_content(v) for v in value)
    if isinstance(value, dict):
        # A dict has content iff any non-attribute key is present with a
        # non-empty value.
        for k, v in value.items():
            if k.startswith(ATTR_PREFIX):
                continue
            if k == TEXT_KEY:
                if isinstance(v, str) and v:
                    return True
                continue
            if v is not None:
                if isinstance(v, (list, dict, str)):
                    if len(v) > 0:
                        return True
                else:
                    return True  # type: ignore[unreachable]  # pragma: no cover
        return False
    return True  # type: ignore[unreachable]  # pragma: no cover
