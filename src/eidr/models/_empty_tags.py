"""Empty-tag helpers for pre-submission record manipulation.

The EIDR registry rejects empty tags outright — an element with no
text, no attributes, and no children is a schema validation error,
regardless of whether that element was required. The canonical
behavior for a caller building a record is therefore:

1. Omit fields you don't have values for. A missing tag is fine; the
   registry will fill it via inheritance or business rules (system-
   generated titles, default flags, etc.) before validating.
2. Never emit a present-but-empty tag. If you accumulate a field
   optionally and end up with no value, remove the tag entirely.

This module provides two tools:

* :func:`strip_empty_tags` — recursively removes empty tags from a
  codec dict in place. Intended as a pre-submission normalization
  step. Recursive: stripping a child may leave the parent empty,
  which is then also stripped.
* :func:`find_empty_tags` — reports the XPath-like paths of every
  empty tag in a codec dict. Used by the validators to produce
  actionable error messages when the caller has submitted a record
  they should have stripped first.

An element is considered empty when:

* Its content is ``None`` (from ``<X/>`` or ``<X></X>``), *or*
* Its content is a string that is empty or whitespace-only, *or*
* Its content is an empty list, *or*
* Its content is a dict that contains no real data — i.e., after
  namespace-declaration keys (``_xmlns``, ``_xmlns:...``) are
  ignored, no non-empty children remain and no attribute keys are
  present. A dict with only attribute keys (``_lang``, ``_type``,
  etc.) is NOT empty — the attribute carries content.

Namespace declarations (``_xmlns`` and ``_xmlns:<prefix>`` keys) are
preserved as-is on any non-empty element; they are not themselves
content that keeps an element alive.

One element is exempt (1.5.1): an empty ``md:InternalTrackReference``.
A container ``Track`` with no track reference must carry a single empty
one; the registry says so when refusing anything else ("or else there
must be a single empty InternalTrackReference"), while it refuses other
empty elements ("Empty tag ... not permitted"). Both answers were
measured with ``match()`` on sandbox2, 2027-01-01. Neither function
touches it: removing it would leave the ``Track``, and then the
``Container``, incomplete, which the schema refuses.
"""

from __future__ import annotations

from typing import Any

from eidr.codecs._rules import ATTR_PREFIX, TEXT_KEY, CodecDict, CodecValue

__all__ = ["find_empty_tags", "strip_empty_tags"]


# Sentinel returned internally from _strip_one to signal "this element
# was empty and should be removed from its parent." Private: nothing
# outside this module compares against it.
class _Empty:
    pass


_EMPTY = _Empty()

# Element keys that may be empty; see the module docstring. The element
# occurs only in md:ContainerTrackMetadata-type, so its key alone is enough.
_EMPTY_ALLOWED = frozenset({"md:InternalTrackReference"})


def _is_namespace_key(key: str) -> bool:
    """True for ``_xmlns`` and ``_xmlns:<prefix>`` keys (namespace decls)."""
    return key == f"{ATTR_PREFIX}xmlns" or key.startswith(f"{ATTR_PREFIX}xmlns:")


def _is_attr_key(key: str) -> bool:
    """True for any attribute key (``_<name>``) including namespace decls."""
    return key.startswith(ATTR_PREFIX)


def _is_empty_scalar(value: Any) -> bool:
    """A string is empty if it is blank or whitespace-only."""
    return isinstance(value, str) and not value.strip()


def strip_empty_tags(codec_dict: CodecDict) -> CodecDict:
    """Recursively strip empty tags from a codec dict, in place.

    Returns the same dict for call-chaining convenience. Use before
    submitting a record you built programmatically — once stripped,
    the remaining tags are guaranteed to have real content.

    "Empty" is defined as: no text, no non-namespace attributes, and
    no non-empty children (after recursive stripping). Whitespace-only
    text is treated as empty. Namespace declarations alone do not
    count as content. An empty ``md:InternalTrackReference`` is kept:
    the registry requires it on a container track with no reference.

    Args:
        codec_dict: The codec dict to modify. Modified in place.

    Returns:
        The same codec dict.
    """
    _strip_dict(codec_dict)
    return codec_dict


def _strip_dict(d: CodecDict) -> None:
    """Strip empty children from a dict in place."""
    # Iterate over a list of keys since we may delete during iteration
    for key in list(d.keys()):
        if _is_attr_key(key):
            continue  # Attributes are preserved — handled by parent emptiness check
        if key == TEXT_KEY:
            # Text content: remove iff empty/whitespace
            if _is_empty_scalar(d[key]):
                del d[key]
            continue
        value = d[key]
        stripped = _strip_value(value)
        if stripped is _EMPTY:
            if key not in _EMPTY_ALLOWED:
                del d[key]
        else:
            d[key] = stripped


def _strip_value(value: CodecValue) -> Any:
    """Strip an element value. Returns :data:`_EMPTY` iff empty."""
    if value is None:
        return _EMPTY

    if isinstance(value, str):
        if _is_empty_scalar(value):
            return _EMPTY
        return value

    if isinstance(value, list):
        # Strip each item; drop items that become empty
        new_list = []
        for item in value:
            stripped = _strip_value(item)
            if stripped is not _EMPTY:
                new_list.append(stripped)
        if not new_list:
            return _EMPTY
        return new_list

    if isinstance(value, dict):
        _strip_dict(value)
        # After stripping, is the dict effectively empty?
        if _dict_has_no_direct_content(value):
            return _EMPTY
        return value

    # Per the CodecValue type, None | str | list | dict covers every
    # case; if we reach here the value was of an unexpected type, and
    # returning it unchanged is the safest fallback.
    return value  # type: ignore[unreachable]  # pragma: no cover


def find_empty_tags(codec_dict: CodecDict, *, path: str = "") -> list[str]:
    """Return a list of XPath-like paths for every empty tag.

    Used by validators to report offending locations. Does NOT modify
    the input. Paths use local element names separated by ``/`` with
    list indices in brackets, e.g. ``"BaseObjectData/AlternateID[2]"``.

    Args:
        codec_dict: The codec dict to inspect.
        path: The path prefix for recursive calls; callers should
            usually leave as default.

    Returns:
        A list of XPath-like paths; empty iff the record has no
        empty tags. An empty ``md:InternalTrackReference`` is not
        reported: the registry requires it on a container track with no
        reference.
    """
    results: list[str] = []
    _walk_empty_dict(codec_dict, path, results)
    return results


def _walk_empty_dict(d: CodecDict, path: str, results: list[str]) -> None:
    for key, value in d.items():
        if _is_attr_key(key) or key == TEXT_KEY or key in _EMPTY_ALLOWED:
            continue
        child_path = f"{path}/{key}" if path else key
        _walk_empty_value(value, child_path, results)


def _walk_empty_value(value: CodecValue, path: str, results: list[str]) -> None:
    if value is None:
        results.append(path)
        return
    if isinstance(value, str):
        if _is_empty_scalar(value):
            results.append(path)
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _walk_empty_value(item, f"{path}[{i}]", results)
        return
    if isinstance(value, dict):
        # Check whether this dict is effectively empty
        if _dict_has_no_direct_content(value):
            results.append(path)
            return
        _walk_empty_dict(value, path, results)


def _dict_has_no_direct_content(d: CodecDict) -> bool:
    """True if a dict has no content-bearing keys of its own.

    Namespace-declaration keys (``_xmlns``, ``_xmlns:...``) are ignored;
    a non-namespace attribute or non-blank text is content. Any child
    element counts as content at this level, for both callers:

    * :func:`_strip_value` calls this after stripping the children, so
      any child still present is non-empty by construction (an empty one
      came back as the sentinel and was deleted).
    * :func:`_walk_empty_value` (for :func:`find_empty_tags`, which does
      not mutate) reports empty children at their own paths, so a parent
      is empty only if it has no non-empty *direct* content. The registry
      rejects those children before reaching the parent, so reporting
      them is more useful than masking them with a parent complaint.
    """
    for key, value in d.items():
        if _is_namespace_key(key):
            continue
        if _is_attr_key(key):
            return False
        if key == TEXT_KEY:
            if not _is_empty_scalar(value):
                return False
            continue
        return False
    return True
