"""Adapter between codec-dict ``Digital`` block and the typed model.

The SDK's source of truth for record content is the
:class:`~eidr.codecs.codec_dict.CodecDict` shape — the
hand-written :class:`~eidr.models.content.ContentRecord` and
friends wrap that dict. M8's typed Digital sub-model
(:mod:`eidr.models.digital`) is a transient view over the same
underlying data: each :meth:`ManifestationInfo.digital_typed`
call materializes a fresh pydantic instance from the dict;
:meth:`ManifestationInfo.set_digital` does the reverse.

This module owns those two conversions. They go through
xsdata-pydantic's own parsers/serializers, so the adapter does
not mirror the schema by hand. Whatever xsdata generated, xsdata
parses; whatever xsdata serializes, xsdata round-trips.

Wire shape recap
----------------

The ``<Digital>`` element appears at
``record.data → ManifestationInfo → Digital``. It belongs to the
EIDR namespace (``http://www.eidr.org/schema``). Its body is a
flat sequence of ``<Track>`` and ``<Container>`` children — the
schema type is ``digitalTracksType`` (generated as
:class:`DigitalTracksType`). Each ``<Track>`` is a
``DigitalAssetMetadata-type`` choice wrapping exactly one of
audio/video/subtitle/interactive; each ``<Container>`` is a
``ContainerMetadata-type``.

Why XML-as-intermediate rather than dict-walking
------------------------------------------------

Two paths are possible:

1. **Direct dict → pydantic.** Walk the codec dict, instantiate
   pydantic models field-by-field. Fast (no XML serialization
   step) but requires hand-coded mapping logic that tracks every
   name transformation xsdata applied (snake_case fields,
   ``Type`` suffixes, choice-element flattening, attribute
   renaming). Drift risk is high.

2. **Dict → XML → pydantic via xsdata parser.** Round-trip
   through the wire format. Slower (one extra XML parse) but the
   SDK's existing XML codec layer already knows how to turn a
   :class:`CodecDict` into XML, and xsdata-pydantic's parser
   already knows how to turn that XML into typed instances. No
   hand-coded mapping; both directions stay in sync with the
   generated module by construction.

We use option 2. The performance cost is one short XML parse per
:meth:`digital_typed` call — measured against the cost of a
typical EIDR network round-trip, this is rounding error.
"""

from __future__ import annotations

import functools
import re
from typing import TYPE_CHECKING, Any, TypeVar

from eidr.errors import EIDRClientError

if TYPE_CHECKING:
    from eidr.codecs._rules import CodecDict

#: The typed class the caller passes in (DigitalTracks), returned as itself.
_T = TypeVar("_T")

_EIDR_NAMESPACE = "http://www.eidr.org/schema"
_MD_NAMESPACE = "http://www.movielabs.com/schema/md/v2.8/md"

#: What each namespace's prefix becomes in the normalized dict: the EIDR
#: namespace is the default at the Digital block's scope, MovieLabs MD is
#: ``md:`` as in a resolved record.
_PREFIX_FOR_URI: dict[str, str] = {_EIDR_NAMESPACE: "", _MD_NAMESPACE: "md"}

#: The prefixes xsdata's serializer invents (``ns0``, ``ns1``, ...).
_XSDATA_PREFIX = re.compile(r"ns\d+")


def codec_dict_to_digital_tracks(digital_dict: CodecDict, digital_tracks_class: type[_T]) -> _T:
    """Build a typed :class:`DigitalTracks` from a Digital codec dict.

    Goes through XML as the intermediate form — see the module
    docstring for rationale.

    Args:
        digital_dict: The codec dict at
            ``record.data["ManifestationInfo"]["Digital"]``.
        digital_tracks_class: The :class:`DigitalTracksType` class.
            Passed in rather than imported here to keep this
            adapter free of pydantic imports for callers using
            only the codec layer.

    Returns:
        A :class:`DigitalTracks` instance.
    """
    from eidr.codecs import xml as xml_codec

    # Wrap the Digital dict's contents in a top-level ``<Digital>``
    # element matching the wire shape. Inject the EIDR and MD
    # namespace declarations on the wrapper so any ``md:`` (or
    # ``ns1:`` etc.) prefixes inside the dict — inherited from the
    # parent record's namespace scope — can resolve. Without these
    # declarations, an EIDR-shaped dict with a bare ``md:Audio``
    # key would fail at ``etree.Element`` construction with
    # ``Invalid tag name``.
    wrapper_dict: CodecDict = {
        "Digital": {
            "_xmlns": _EIDR_NAMESPACE,
            "_xmlns:md": _MD_NAMESPACE,
            **digital_dict,
        }
    }
    xml_bytes = xml_codec.to_xml(wrapper_dict, xml_declaration=False)

    parser = _xsdata_parser()
    result: _T = parser.from_bytes(xml_bytes, digital_tracks_class)
    return result


def digital_tracks_to_codec_dict(digital_tracks: Any) -> CodecDict:
    """Serialize a typed :class:`DigitalTracks` back to a codec dict.

    Inverse of :func:`codec_dict_to_digital_tracks`. xsdata-pydantic
    serializes to XML; the SDK's codec layer parses XML to dict.
    Returns the dict that should be assigned at
    ``record.data["ManifestationInfo"]["Digital"]`` — i.e., the
    body of the ``<Digital>`` element, not the wrapper itself.

    Output is **prefix-normalized** so the resulting dict matches
    the shape produced by a fresh :meth:`Client.resolve` of a
    Manifestation: default namespace for EIDR types (``Track``,
    ``Container``, …), ``md:`` prefix for MovieLabs MD-v2.8 types
    (``md:Audio``, ``md:Video``, …). xsdata's auto-generated
    ``ns0:`` / ``ns1:`` prefixes are not exposed to callers — see
    :func:`_normalize_xsdata_prefixes` for the rationale.
    """
    from eidr.codecs import xml as xml_codec

    serializer = _xsdata_serializer()
    xml_text = serializer.render(digital_tracks)
    xml_bytes = xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text

    # Parse back into a codec dict. ``to_codec_dict`` returns a
    # dict keyed on the root element (``Digital``); we strip one
    # level so the result drops cleanly into the
    # ``ManifestationInfo[Digital]`` slot.
    parsed = xml_codec.to_codec_dict(xml_bytes)
    if len(parsed) == 1:
        only_key = next(iter(parsed))
        body = parsed[only_key]
        if isinstance(body, dict):
            return _normalize_xsdata_prefixes(body)
    return _normalize_xsdata_prefixes(parsed)


# ─── prefix normalization ──────────────────────────────────────────────────


def _normalize_xsdata_prefixes(obj: CodecDict) -> CodecDict:
    """Rewrite xsdata's ``nsN:`` prefixes to the EIDR-record-resolve style.

    xsdata-pydantic's serializer auto-generates ``ns0:``, ``ns1:``
    prefixes (one per namespace it encounters) and re-declares the
    namespace at the first element that uses each prefix. The codec
    dict produced by parsing that XML preserves these prefixes
    verbatim — fine for round-tripping back through xsdata, but
    inconsistent with the dict shape produced by a fresh
    :meth:`Client.resolve`. After ``set_digital()``, a developer
    inspecting ``manifest.data["…"]["Digital"]`` would see ``ns0:Track``
    where they'd see ``Track`` after a resolve — same data, different
    "dialect."

    The rewrite is keyed on the namespace URI each ``nsN`` prefix is
    declared for, not on the order xsdata happened to number them:

    * a prefix bound to the EIDR namespace is dropped (``ns0:Foo`` →
      ``Foo``; EIDR is the default namespace at this scope);
    * a prefix bound to MovieLabs MD-v2.8 becomes ``md:`` (``ns1:Foo``
      → ``md:Foo``);
    * the ``_xmlns:nsN`` declarations of those two are dropped (the wire
      shape declares each namespace once, at the wrapper).

    Any other namespace xsdata declares raises
    :class:`~eidr.errors.EIDRClientError` naming its URI: the record's
    root declares only EIDR and MD, so writing that prefix would
    produce XML whose prefix nothing declares. A loud failure is better
    than that malformed write.

    Recurses through nested dicts and lists. Does not modify the
    input — returns a fresh dict.
    """
    return _rewrite_dict(obj, _xsdata_prefix_map(obj))


def _xsdata_prefix_map(obj: CodecDict) -> dict[str, str]:
    """Map each ``nsN`` prefix declared anywhere in ``obj`` to its EIDR-style prefix.

    Raises:
        EIDRClientError: For a namespace other than EIDR and MD, or for
            one ``nsN`` prefix bound to two different URIs.
    """
    declared: dict[str, str] = {}

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                prefix = key[len("_xmlns:") :] if key.startswith("_xmlns:") else None
                if prefix is not None and _XSDATA_PREFIX.fullmatch(prefix):
                    if declared.setdefault(prefix, child) != child:
                        raise EIDRClientError(
                            f"xsdata bound the prefix {prefix!r} to two namespaces "
                            f"({declared[prefix]!r} and {child!r}); cannot normalize it."
                        )
                else:
                    walk(child)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    walk(obj)
    mapping: dict[str, str] = {}
    for prefix, uri in declared.items():
        if uri not in _PREFIX_FOR_URI:
            raise EIDRClientError(
                f"The typed Digital model serialized an element in the namespace "
                f"{uri!r} (prefix {prefix!r}), which an EIDR record does not "
                "declare; refusing to write it with an undeclared prefix."
            )
        mapping[prefix] = _PREFIX_FOR_URI[uri]
    return mapping


def _rewrite_dict(obj: CodecDict, mapping: dict[str, str]) -> CodecDict:
    """Apply ``mapping`` to every key in ``obj``, recursively."""
    out: CodecDict = {}
    for key, value in obj.items():
        # Drop the inline declarations of the prefixes being rewritten.
        if key.startswith("_xmlns:") and key[len("_xmlns:") :] in mapping:
            continue
        out[_rewrite_prefix(key, mapping)] = _rewrite_value(value, mapping)
    return out


def _rewrite_value(value: Any, mapping: dict[str, str]) -> Any:
    """Recurse the rewrite through dict-or-list values."""
    if isinstance(value, dict):
        return _rewrite_dict(value, mapping)
    if isinstance(value, list):
        return [_rewrite_value(v, mapping) for v in value]
    return value


def _rewrite_prefix(key: str, mapping: dict[str, str]) -> str:
    """Rewrite a single dict key's ``nsN:`` prefix per ``mapping``."""
    prefix, sep, local = key.partition(":")
    if not sep or prefix not in mapping:
        return key
    target = mapping[prefix]
    return f"{target}:{local}" if target else local


# ─── xsdata machinery, lazily constructed ─────────────────────────────────


@functools.cache
def _xsdata_context() -> Any:
    """The process-wide xsdata binding context.

    The context holds xsdata's per-class metadata cache. A parser or
    serializer built without one makes its own, empty, so every
    ``digital_typed()`` / ``set_digital()`` call re-reflected every
    generated class the document touches. Sharing one context pays that
    once per process. The parser and serializer themselves stay per call:
    a parser carries a mutable per-instance namespace map that must not
    accumulate across calls or be shared between threads. The context's
    cache is only ever filled with the same metadata for the same class,
    so sharing it across threads is safe.
    """
    # xsdata_pydantic's subclass, not the plain xsdata one: it knows how
    # to read the pydantic models the generated module defines.
    from xsdata_pydantic.bindings import XmlContext

    return XmlContext()


def _xsdata_parser() -> Any:
    """Return a fresh xsdata-pydantic XML parser on the shared context.

    Constructed lazily so the import path of any caller not using
    the typed Digital surface stays clean of pydantic / xsdata.
    """
    from xsdata_pydantic.bindings import XmlParser

    return XmlParser(context=_xsdata_context())


def _xsdata_serializer() -> Any:
    """Return a fresh xsdata-pydantic XML serializer on the shared context.

    Same lazy-construction story as :func:`_xsdata_parser`.
    """
    from xsdata.formats.dataclass.serializers.config import SerializerConfig
    from xsdata_pydantic.bindings import XmlSerializer

    config = SerializerConfig(xml_declaration=False, indent="")
    return XmlSerializer(config=config, context=_xsdata_context())
