"""Typed views of the two Alternate-ID resolutions.

``/object/{id}?type=AlternateIDs`` and ``?type=LinkedAlternateIDs`` are
different views with different roots, and neither is a
:class:`~eidr.models.content.ContentRecord`. Until 1.3.0 the SDK had no
model for either, so ``resolve()`` refused them and callers had to use
``resolve_xml()`` and parse the bytes themselves.

Both shapes come from ``common.xsd`` (``alternateIDsType`` and
``linkedAlternateIDsType``) and were captured from sandbox2 on
2026-09-13::

    <AlternateIDs xmlns="http://www.eidr.org/schema"
                  xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
      <ID>10.5240/F6C3-8904-A094-7EBC-9B5B-N</ID>
      <AlternateID relation="IsSameAs" xsi:type="IMDB">tt1545214</AlternateID>
      <AlternateID domain="wikidata.org" relation="IsSameAs"
                   xsi:type="Proprietary">Q94428</AlternateID>
    </AlternateIDs>

    <LinkedAlternateIDs ...>
      <ID>10.5240/F6C3-8904-A094-7EBC-9B5B-N</ID>
      <LinkedAlternateID>
        <AlternateID relation="IsSameAs" xsi:type="IMDB">tt1545214</AlternateID>
        <URL type="text/html">https://www.imdb.com/title/tt1545214</URL>
      </LinkedAlternateID>
    </LinkedAlternateIDs>

The linked view is the same identifiers with resolvable URLs
attached: one ``<LinkedAlternateID>`` per Alternate ID, each with zero
or more URLs. An identifier the registry has no URL pattern for still
gets an entry, just an empty one — measured on one series, 18
identifiers produced 18 entries, of which 13 carried an HTML URL and
5 carried none. So the two views agree on length, and
:attr:`LinkedAlternateID.urls` is the thing to check for emptiness,
not the entry.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field

from eidr.codecs._rules import CodecDict
from eidr.models._mddf import MddfMixin
from eidr.models._shape import as_list_copy as _as_list
from eidr.models._shape import stripped_text as _text
from eidr.models._value_objects import AlternateID

__all__ = [
    "AlternateIDList",
    "LinkedAlternateID",
    "LinkedAlternateIDList",
    "LinkedURL",
]


def _root(data: CodecDict, wrapper: str) -> CodecDict:
    """Unwrap ``{wrapper: {...}}``, accepting an already-unwrapped dict."""
    inner = data.get(wrapper)
    if isinstance(inner, dict):
        return inner
    return data


@dataclass(frozen=True, slots=True)
class LinkedURL:
    """One ``<URL>`` attached to an Alternate ID in the linked view.

    Attributes:
        value: The URL itself.
        type: The ``@type`` attribute, a media type such as
            ``text/html`` or ``application/json``. The registry uses it
            to distinguish a human-readable page from a machine
            endpoint for the same identifier, so a caller choosing one
            URL from several should choose on this.
    """

    value: str
    type: str | None = None


@dataclass(frozen=True, slots=True)
class LinkedAlternateID:
    """One Alternate ID together with the URLs that resolve it.

    Attributes:
        alternate_id: The identifier, as the same
            :class:`~eidr.models.AlternateID` the plain view and a
            ``ContentRecord`` use.
        urls: Zero or more :class:`LinkedURL`. A Wikidata identifier
            came back with five on sandbox2 (HTML, JSON, RDF, Turtle,
            and a content-negotiating entry point); a proprietary
            identifier with no published URL pattern comes back with
            none.
    """

    alternate_id: AlternateID
    urls: list[LinkedURL] = field(default_factory=list)

    @property
    def value(self) -> str:
        """The identifier value, for reading without going through :attr:`alternate_id`."""
        return self.alternate_id.value

    def url_for(self, media_type: str) -> str | None:
        """The first URL whose ``type`` matches, or ``None``.

        Args:
            media_type: The media type to match, case-insensitively —
                ``"text/html"`` for a page a person can open.
        """
        wanted = media_type.strip().lower()
        for url in self.urls:
            if url.type and url.type.strip().lower() == wanted:
                return url.value
        return None


class _AltIDListBase(MddfMixin):
    """Shared construction for the two list views."""

    __slots__ = ("_data",)

    def __init__(self, data: CodecDict) -> None:
        from eidr.errors import EIDRClientError

        if not isinstance(data, dict):
            raise EIDRClientError(
                f"{type(self).__name__} requires a dict, got {type(data).__name__}"
            )
        self._data: CodecDict = data

    @property
    def data(self) -> CodecDict:
        """The underlying codec dict (live view; mutations propagate)."""
        return self._data

    def to_xml(self, *, pretty_print: bool = False, xml_declaration: bool = True) -> bytes:
        """Serialize back to XML bytes (infoset round trip)."""
        from eidr.codecs import xml as _xml_codec

        return _xml_codec.to_xml(
            self._data,
            pretty_print=pretty_print,
            xml_declaration=xml_declaration,
        )

    def to_json(self, *, indent: int | None = None) -> str:
        """Serialize to JSON in the SDK codec's encoding (see :mod:`eidr.codecs`)."""
        from eidr.codecs import json as _json_codec

        return _json_codec.to_json(self._data, indent=indent)


class AlternateIDList(_AltIDListBase):
    """The ``<AlternateIDs>`` view: a record's Alternate IDs, no URLs.

    Iterating the list iterates its :class:`~eidr.models.AlternateID`
    values, so the common case reads directly::

        alts = client.resolve(asset_id, resolution_type="altids")
        for alt in alts:
            print(alt.type, alt.value, alt.domain)
    """

    __slots__ = ()

    #: The wrapper element this view arrives in.
    WRAPPER = "AlternateIDs"
    _MDDF_ROOT = "AlternateIDs"

    @classmethod
    def from_xml(cls, source: bytes | str) -> AlternateIDList:
        """Parse from XML bytes or text."""
        from eidr.codecs import xml as _xml_codec

        return cls(_xml_codec.to_codec_dict(source, multi_elements={"AlternateID"}))

    @classmethod
    def from_codec_dict(cls, data: CodecDict) -> AlternateIDList:
        """Wrap an existing codec dict."""
        return cls(data)

    @property
    def id(self) -> str | None:
        """The EIDR ID these Alternate IDs belong to."""
        return _text(_root(self._data, self.WRAPPER).get("ID"))

    @property
    def alternate_ids(self) -> list[AlternateID]:
        """Every ``<AlternateID>``, in the order the registry sent them."""
        raw = _as_list(_root(self._data, self.WRAPPER).get("AlternateID"))
        out: list[AlternateID] = []
        for item in raw:
            alt = AlternateID.from_codec(item)
            if alt is not None:
                out.append(alt)
        return out

    def __iter__(self) -> Iterator[AlternateID]:
        """Iterate :attr:`alternate_ids`."""
        return iter(self.alternate_ids)

    def __len__(self) -> int:
        """The number of Alternate IDs."""
        return len(self.alternate_ids)

    def of_type(self, type_: str) -> list[AlternateID]:
        """Every Alternate ID whose ``xsi:type`` matches, case-insensitively.

        ``"Proprietary"`` is much the commonest type and says nothing
        on its own about the issuer — use :meth:`in_domain` for that.
        """
        wanted = type_.strip().lower()
        return [a for a in self.alternate_ids if a.type and a.type.strip().lower() == wanted]

    def in_domain(self, domain: str) -> list[AlternateID]:
        """Every Alternate ID whose ``@domain`` matches, case-insensitively.

        The domain is how a Proprietary identifier says who issued it
        (``wikidata.org``, ``tivo.com``, ``commonsense.org/nid``), so
        this is usually the useful filter.
        """
        wanted = domain.strip().lower()
        return [a for a in self.alternate_ids if a.domain and a.domain.strip().lower() == wanted]


class LinkedAlternateIDList(_AltIDListBase):
    """The ``<LinkedAlternateIDs>`` view: Alternate IDs with resolvable URLs.

    Iterating yields :class:`LinkedAlternateID` entries::

        linked = client.resolve(asset_id, resolution_type="linkedaltids")
        for entry in linked:
            print(entry.alternate_id.value, entry.url_for("text/html"))
    """

    __slots__ = ()

    #: The wrapper element this view arrives in.
    WRAPPER = "LinkedAlternateIDs"
    _MDDF_ROOT = "LinkedAlternateIDs"

    @classmethod
    def from_xml(cls, source: bytes | str) -> LinkedAlternateIDList:
        """Parse from XML bytes or text."""
        from eidr.codecs import xml as _xml_codec

        return cls(_xml_codec.to_codec_dict(source, multi_elements={"LinkedAlternateID", "URL"}))

    @classmethod
    def from_codec_dict(cls, data: CodecDict) -> LinkedAlternateIDList:
        """Wrap an existing codec dict."""
        return cls(data)

    @property
    def id(self) -> str | None:
        """The EIDR ID these Alternate IDs belong to."""
        return _text(_root(self._data, self.WRAPPER).get("ID"))

    @property
    def entries(self) -> list[LinkedAlternateID]:
        """Every ``<LinkedAlternateID>``, in registry order."""
        out: list[LinkedAlternateID] = []
        for item in _as_list(_root(self._data, self.WRAPPER).get("LinkedAlternateID")):
            if not isinstance(item, dict):
                continue
            alt = AlternateID.from_codec(item.get("AlternateID"))
            if alt is None:
                continue
            urls: list[LinkedURL] = []
            for raw_url in _as_list(item.get("URL")):
                value = _text(raw_url)
                if value is None:
                    continue
                url_type = raw_url.get("_type") if isinstance(raw_url, dict) else None
                urls.append(
                    LinkedURL(value=value, type=url_type if isinstance(url_type, str) else None)
                )
            out.append(LinkedAlternateID(alternate_id=alt, urls=urls))
        return out

    def __iter__(self) -> Iterator[LinkedAlternateID]:
        """Iterate :attr:`entries`."""
        return iter(self.entries)

    def __len__(self) -> int:
        """The number of linked Alternate IDs."""
        return len(self.entries)

    @property
    def alternate_ids(self) -> list[AlternateID]:
        """Just the identifiers, so this view can stand in for the plain one."""
        return [entry.alternate_id for entry in self.entries]

    def urls_for_type(self, media_type: str) -> dict[str, str]:
        """Map identifier value to its URL of that media type, where one exists.

        Args:
            media_type: The media type to match, such as
                ``"text/html"``.

        Returns:
            A dict keyed by Alternate ID value. Identifiers with no URL
            of that type are absent rather than present with ``None``,
            so the result is safe to iterate directly.
        """
        out: dict[str, str] = {}
        for entry in self.entries:
            url = entry.url_for(media_type)
            if url is not None:
                out[entry.alternate_id.value] = url
        return out
