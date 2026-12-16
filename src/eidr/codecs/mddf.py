"""Strict MovieLabs MDDF JSON: XML in, JSON out, and back.

This module writes and reads JSON that follows the MovieLabs *MDDF JSON
Encoding Best Practice* as eidr-core's ``specs/mddf-json.md`` states it, at
the version in :data:`SPEC_VERSION` (1.1.0: the practice's v1.0 DRAFT 3 of
2026-11-30, "v9"). The SDK's own JSON encoding, :mod:`eidr.codecs.json` and
the records' ``to_json()``, is a different shape and does not change
(operator, 2026-12-05). Pick this module when a consumer asks for MDDF JSON.

The pivot is **XML**, not the SDK codec dict: :func:`xml_to_mddf_dict` and
:func:`xml_to_mddf_json` translate one XML document, and
:func:`mddf_json_to_xml` writes XML back. The records wrap them as
``to_mddf_dict()``, ``to_mddf_json()``, and ``from_mddf_json()`` on
:class:`~eidr.models.ContentRecord`, :class:`~eidr.models.PartyRecord`,
:class:`~eidr.models.ServiceRecord`, :class:`~eidr.models.AlternateIDList`,
and :class:`~eidr.models.LinkedAlternateIDList`.

The practice has two forms, chosen with ``profile``:

* ``"standalone"`` (the default): the root element is the one top-level key
  and namespace declarations stay as ``_xmlns`` keys.
* ``"api"``: the practice's API profile. The root is removed (its attributes
  kept), declarations are omitted, ``xsi:type`` becomes ``_type``, and an
  empty element is left out. ``embed`` may name elements to carry as XML
  strings. Reading it back needs ``root``.

Cardinality comes from EIDR's published schemas (EIDR 2.7.0 with EIDR's
``md-v28-eidr.xsd``), so, for example, a name's ``SortName`` is a single
value here while ``to_json()`` writes it as an array.

The converter is eidr-core's ``mddf_json``, vendored as ``eidr._core``
(``vendor.toml``); the SDK never imports eidr-core. Caller XML is first
parsed under the SDK's own policy (:mod:`eidr.codecs._parser`: a DOCTYPE is
refused), and the converter refuses a DOCTYPE or an entity declaration
itself as well.

**The practice is a draft.** When eidr-core's specification moves to a new
version, this output may change with it in a minor SDK release, with the
new :data:`SPEC_VERSION` and a CHANGELOG entry (``STABILITY.md``). Store
:data:`SPEC_VERSION` with any strict JSON you keep.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from typing import Any, Literal

from eidr._core import mddf_json as _engine
from eidr.codecs.xml import parse_xml
from eidr.errors import EIDRCodecError

__all__ = [
    "SPEC_VERSION",
    "MddfProfile",
    "mddf_json_to_xml",
    "xml_to_mddf_dict",
    "xml_to_mddf_json",
]

#: The ``specs/mddf-json.md`` version this output follows.
SPEC_VERSION: str = _engine.SPEC_VERSION

#: The practice's two forms.
MddfProfile = Literal["standalone", "api"]

_EIDR_NS = "http://www.eidr.org/schema"


def _qualify(name: str) -> str:
    """``"FullMetadata"`` -> ``"{http://www.eidr.org/schema}FullMetadata"``.

    A name already in ``"{namespace}Local"`` form is returned unchanged.
    """
    return name if name.startswith("{") else f"{{{_EIDR_NS}}}{name}"


def _checked_input(xml: bytes | str) -> bytes | str:
    """Run caller XML through the SDK's parser policy; return it unchanged.

    The converter receives the caller's own text, so its output is exactly
    the converter's, but only after the SDK's pinned parser accepted it
    (well-formed, no DOCTYPE). Malformed input raises ``EIDRCodecError``
    here rather than the standard library's ``ParseError`` later.
    """
    parse_xml(xml)
    return xml


def _engine_call_to_json(
    xml: bytes | str,
    *,
    profile: MddfProfile,
    embed: Collection[str],
    strict: bool,
) -> dict[str, Any]:
    try:
        return _engine.xml_to_json(
            xml, profile=profile, embed=[_qualify(n) for n in embed], strict=strict
        )
    except _engine.MddfJsonError as exc:
        raise EIDRCodecError(f"MDDF JSON: {exc}", format="json", original=exc) from exc


def xml_to_mddf_dict(
    xml: bytes | str,
    *,
    profile: MddfProfile = "standalone",
    embed: Collection[str] = (),
    strict: bool = False,
) -> dict[str, Any]:
    """Translate one XML document to MDDF JSON as a ``dict``.

    Args:
        xml: The XML document, bytes or text.
        profile: ``"standalone"`` (default) or ``"api"``.
        embed: API profile only: elements to write as XML strings, as
            ``"{namespace}Local"`` or a bare local name in the EIDR
            namespace.
        strict: ``False`` (default): an element the schema does not allow
            where it occurs is translated by observation with an
            ``MddfJsonWarning``, because the registry can serve a newer
            schema than the newest published one. ``True`` raises instead.

    Returns:
        A JSON-ready ``dict``.

    Raises:
        EIDRCodecError: The XML is malformed or carries a DOCTYPE; it has
            mixed content; ``embed`` was given with ``"standalone"``; it is
            signed (XML-DSig); or, with ``strict=True``, an element is not
            in the schema.
    """
    return _engine_call_to_json(_checked_input(xml), profile=profile, embed=embed, strict=strict)


def xml_to_mddf_json(
    xml: bytes | str,
    *,
    profile: MddfProfile = "standalone",
    embed: Collection[str] = (),
    strict: bool = False,
    indent: int | None = 2,
    ensure_ascii: bool = False,
) -> str:
    """Translate one XML document to MDDF JSON text.

    The arguments and errors are those of :func:`xml_to_mddf_dict`;
    ``indent`` and ``ensure_ascii`` are as for :func:`json.dumps` (``None``
    gives compact output). Keys keep the converter's order.
    """
    obj = xml_to_mddf_dict(xml, profile=profile, embed=embed, strict=strict)
    return json.dumps(obj, indent=indent, ensure_ascii=ensure_ascii)


def mddf_json_to_xml(
    source: str | bytes | dict[str, Any],
    *,
    profile: MddfProfile = "standalone",
    root: str | None = None,
    namespaces: dict[str, str] | None = None,
    embedded: Collection[str] = (),
    xml_declaration: bool = True,
) -> bytes:
    """Write MDDF JSON back as XML (UTF-8 bytes).

    Children come out in schema order and an empty value as ``<X/>``: the
    XML has the same content as the original, not the same bytes.

    Args:
        source: MDDF JSON text, UTF-8 bytes, or a parsed ``dict``.
        profile: The form ``source`` is in.
        root: Required for ``"api"``, which has no root key: the root
            element, ``"FullMetadata"`` or ``"{namespace}Local"``.
        namespaces: Prefix-to-URI declarations for an API-profile document
            whose root is not in the EIDR namespace, or whose wildcard keys
            use prefixes. EIDR roots default to EIDR plus ``md``.
        embedded: Elements whose JSON value is an XML string (the
            ``embed`` names used to write it).
        xml_declaration: Whether to start with an XML declaration.

    Returns:
        The XML document as UTF-8 bytes, checked by the SDK's parser.

    Raises:
        EIDRCodecError: The JSON is not valid, or the converter refuses it
            (for example, ``"api"`` without ``root``).
    """
    if isinstance(source, dict):
        obj = source
    else:
        try:
            obj = json.loads(source)
        except json.JSONDecodeError as exc:
            raise EIDRCodecError(
                f"MDDF JSON is not valid JSON: {exc}", format="json", original=exc
            ) from exc
    if not isinstance(obj, dict):
        raise EIDRCodecError(
            f"MDDF JSON must be an object, got {type(obj).__name__}", format="json"
        )
    try:
        text = _engine.json_to_xml(
            obj,
            profile=profile,
            root=_qualify(root) if root is not None else None,
            namespaces=namespaces,
            embedded=[_qualify(n) for n in embedded],
            xml_declaration=xml_declaration,
        )
    except _engine.MddfJsonError as exc:
        raise EIDRCodecError(f"MDDF JSON: {exc}", format="json", original=exc) from exc
    data = text.encode("utf-8")
    parse_xml(data)  # the converter's output passes the SDK's parser too
    return data
