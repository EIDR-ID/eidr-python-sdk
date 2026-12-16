"""Typed view of the DOI Kernel resolution.

``/object/{id}?type=DOIKernel`` answers with ``<kernelMetadata>`` in the
DOI namespace (``http://www.doi.org/2010/DOISchema``) rather than
anything in the EIDR namespace. It is the DOI Foundation's own
declaration format, and it is the one resolution view whose schema the
EIDR schemas merely reference — ``doi.xsd`` in
``eidr/schemas/bundled/``.

Until 1.3.0 the SDK had no model for it, so ``resolve()`` refused the
view and callers used ``resolve_xml()``.

**What this models, and what it does not.** ``doi.xsd``'s
``kernelMetadata`` is large and mostly optional, and the registry sends
a consistent subset of it. These classes type that subset, checked
against a body captured from sandbox2 on 2026-09-13 (a television
series, 157 elements). Anything the registry sends that is not modelled
is still reachable through :attr:`KernelMetadata.data`, the codec dict,
which is lossless. If you find a field the registry sends often and
this does not surface, that is worth adding rather than working around.

**Why resolve the kernel at all**, when ``FullMetadata`` holds more?
Because :attr:`KernelReferentCreation.identifiers` is the cross-reference
table with **resolvable URLs and their media types**, which
``AlternateIDs`` gives you without the URLs and ``LinkedAlternateIDs``
gives you without the DOI-side typing. A Wikidata identifier came back
with five URLs on one record: HTML, JSON, RDF, Turtle, and a
content-negotiating entry point.

The wire shape, abbreviated::

    <kernelMetadata xmlns="http://www.doi.org/2010/DOISchema">
      <referentDoiName>10.5240/F6C3-8904-A094-7EBC-9B5B-N</referentDoiName>
      <primaryReferentType>Creation</primaryReferentType>
      <registrationAgencyDoiName>10.1000/ra-5</registrationAgencyDoiName>
      <issueDate>2025-05-10</issueDate>
      <issueNumber>29</issueNumber>
      <referentCreation>
        <name primaryLanguage="en">
          <value>Kung Fu Panda: Legends of Awesomeness</value>
          <type>Title</type>
        </name>
        <identifier>
          <nonUriValue>tt1545214</nonUriValue>
          <uri returnType="text/html">https://www.imdb.com/title/tt1545214</uri>
          <type>IMDbID</type>
        </identifier>
        <structuralType>Abstraction</structuralType>
        <mode>Audio</mode><mode>Visual</mode>
        <type>Series</type>
        <principalAgent>
          <name><value>Nickelodeon Animation Studios</value><type>Name</type></name>
          <identifier><value>10.5237/89C3-1B75</value><type>EIDRPartyID</type></identifier>
          <role>CorporateCreator</role>
        </principalAgent>
        <linkedCreation>
          <identifier>
            <nonUriValue>10.5240/8003-C30A-E81F-5461-AE68-G</nonUriValue>
            <type>EidrContentID</type>
          </identifier>
          <linkedCreationRole>Season</linkedCreationRole>
        </linkedCreation>
      </referentCreation>
    </kernelMetadata>

``<referentCreation>`` and ``<referentParty>`` are a schema choice, so
exactly one is present and :attr:`KernelMetadata.primary_referent_type`
says which to expect.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from eidr.codecs._rules import CodecDict, CodecValue
from eidr.models._shape import as_list_copy as _as_list
from eidr.models._shape import stripped_text as _text
from eidr.models._shape import unwrap_one as _one

__all__ = [
    "KernelAgent",
    "KernelIdentifier",
    "KernelLinkedCreation",
    "KernelMetadata",
    "KernelName",
    "KernelReferentCreation",
    "KernelReferentParty",
    "KernelURI",
]

#: The wrapper element, lower-cased in the DOI schema unlike EIDR's.
_WRAPPER = "kernelMetadata"


def _attr(value: CodecValue, name: str) -> str | None:
    """One attribute of a codec value, or ``None``."""
    value = _one(value)
    if not isinstance(value, dict):
        return None
    raw = value.get(f"_{name}")
    return raw.strip() or None if isinstance(raw, str) else None


def _texts(value: CodecValue) -> list[str]:
    """Every non-empty text among a repeated element's values."""
    return [t for t in (_text(v) for v in _as_list(value)) if t is not None]


def _child(value: CodecValue, name: str) -> CodecValue:
    """One named child of a codec value."""
    value = _one(value)
    return value.get(name) if isinstance(value, dict) else None


@dataclass(frozen=True, slots=True)
class KernelURI:
    """One ``<uri>`` under a DOI kernel identifier.

    Attributes:
        value: The URL.
        return_type: The ``@returnType`` media type, when the URL
            serves one representation. Choose between several URLs on
            this.
        does_content_negotiation: ``True`` when the URL is marked
            ``@doesContentNegotiation`` — it serves whatever the
            ``Accept`` header asks for, so it has no single
            ``return_type``.
    """

    value: str
    return_type: str | None = None
    does_content_negotiation: bool = False

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelURI | None:
        """Wrap one ``<uri>``; ``None`` if it has no text."""
        text = _text(value)
        if text is None:
            return None
        negotiates = (_attr(value, "doesContentNegotiation") or "").lower() == "true"
        return cls(
            value=text,
            return_type=_attr(value, "returnType"),
            does_content_negotiation=negotiates,
        )


@dataclass(frozen=True, slots=True)
class KernelName:
    """A ``<name>`` on a creation or an agent.

    Attributes:
        value: The name or title text.
        type: The ``<type>`` child, and it varies by where the name
            sits: ``Title`` on a creation, ``Name`` on an agent,
            ``PrincipalName`` on a party.
        primary_language: The ``@primaryLanguage`` attribute, when the
            registry declares one.
    """

    value: str
    type: str | None = None
    primary_language: str | None = None

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelName | None:
        """Wrap one ``<name>``; ``None`` if it carries no value."""
        text = _text(_child(value, "value"))
        if text is None:
            return None
        return cls(
            value=text,
            type=_text(_child(value, "type")),
            primary_language=_attr(value, "primaryLanguage"),
        )


@dataclass(frozen=True, slots=True)
class KernelIdentifier:
    """An ``<identifier>``: a foreign ID, its type, and its URLs.

    Attributes:
        value: The identifier itself. Read from ``<nonUriValue>``, or
            from the deprecated ``<value>`` element that the DOI schema
            keeps only so older documents stay valid — agent
            identifiers still use it.
        type: The ``<type>`` child, using the DOI vocabulary rather
            than EIDR's: ``EidrContentID``, ``IMDbID``,
            ``ProprietaryIdentifier``, ``EIDRPartyID``.
        valid_namespace: The ``@validNamespace`` on ``<type>``. This is
            how a ``ProprietaryIdentifier`` says who issued it
            (``wikidata.org``, ``thetvdb.com/series``), so it is the
            DOI-side equivalent of an EIDR Alternate ID's ``@domain``
            and the field to filter on.
        uris: Zero or more :class:`KernelURI`.
    """

    value: str
    type: str | None = None
    valid_namespace: str | None = None
    uris: list[KernelURI] = field(default_factory=list)

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelIdentifier | None:
        """Wrap one ``<identifier>``; ``None`` if it carries no value."""
        text = _text(_child(value, "nonUriValue")) or _text(_child(value, "value"))
        if text is None:
            return None
        type_node = _child(value, "type")
        uris = [u for u in (KernelURI.from_codec(v) for v in _as_list(_child(value, "uri"))) if u]
        return cls(
            value=text,
            type=_text(type_node),
            valid_namespace=_attr(type_node, "validNamespace"),
            uris=uris,
        )

    def uri_for(self, media_type: str) -> str | None:
        """The first URL whose ``return_type`` matches, or ``None``."""
        wanted = media_type.strip().lower()
        for uri in self.uris:
            if uri.return_type and uri.return_type.strip().lower() == wanted:
                return uri.value
        return None


@dataclass(frozen=True, slots=True)
class KernelAgent:
    """A ``<principalAgent>``: a person or organization and its roles.

    Attributes:
        names: The agent's names.
        identifiers: The agent's identifiers. An organization EIDR
            knows carries an ``EIDRPartyID``; an actor usually carries
            none.
        roles: The ``<role>`` values — ``CorporateCreator``,
            ``Actor``, ``Director``.
    """

    names: list[KernelName] = field(default_factory=list)
    identifiers: list[KernelIdentifier] = field(default_factory=list)
    roles: list[str] = field(default_factory=list)

    @property
    def name(self) -> str | None:
        """The first name's text, for the common single-name case."""
        return self.names[0].value if self.names else None

    @property
    def eidr_party_id(self) -> str | None:
        """The agent's EIDR Party ID, when the kernel declares one."""
        for identifier in self.identifiers:
            if identifier.type == "EIDRPartyID":
                return identifier.value
        return None

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelAgent:
        """Wrap one ``<principalAgent>``."""
        return cls(
            names=[
                n for n in (KernelName.from_codec(v) for v in _as_list(_child(value, "name"))) if n
            ],
            identifiers=[
                i
                for i in (
                    KernelIdentifier.from_codec(v) for v in _as_list(_child(value, "identifier"))
                )
                if i
            ],
            roles=_texts(_child(value, "role")),
        )


@dataclass(frozen=True, slots=True)
class KernelLinkedCreation:
    """A ``<linkedCreation>``: a related creation and how it relates.

    Attributes:
        identifiers: The related creation's identifiers, normally one
            ``EidrContentID``.
        role: The ``<linkedCreationRole>`` — ``Season``, ``Episode``,
            and so on.
    """

    identifiers: list[KernelIdentifier] = field(default_factory=list)
    role: str | None = None

    @property
    def eidr_id(self) -> str | None:
        """The related creation's EIDR Content ID, when present."""
        for identifier in self.identifiers:
            if identifier.type == "EidrContentID":
                return identifier.value
        return None

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelLinkedCreation:
        """Wrap one ``<linkedCreation>``."""
        return cls(
            identifiers=[
                i
                for i in (
                    KernelIdentifier.from_codec(v) for v in _as_list(_child(value, "identifier"))
                )
                if i
            ],
            role=_text(_child(value, "linkedCreationRole")),
        )


@dataclass(frozen=True, slots=True)
class KernelReferentCreation:
    """The ``<referentCreation>``: what a Content DOI identifies.

    Attributes:
        names: Titles.
        identifiers: The cross-reference table, with URLs.
        structural_type: ``Abstraction``, ``Performance``, and so on,
            in the DOI vocabulary.
        modes: ``<mode>`` values — ``Audio``, ``Visual``.
        characters: ``<character>`` values — ``Language``, ``Image``.
        type: The creation type: ``Series``, ``Movie``.
        principal_agents: Cast and companies.
        linked_creations: Structurally related records.
    """

    names: list[KernelName] = field(default_factory=list)
    identifiers: list[KernelIdentifier] = field(default_factory=list)
    structural_type: str | None = None
    modes: list[str] = field(default_factory=list)
    characters: list[str] = field(default_factory=list)
    type: str | None = None
    principal_agents: list[KernelAgent] = field(default_factory=list)
    linked_creations: list[KernelLinkedCreation] = field(default_factory=list)

    @property
    def title(self) -> str | None:
        """The first name's text."""
        return self.names[0].value if self.names else None

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelReferentCreation:
        """Wrap one ``<referentCreation>``."""
        return cls(
            names=[
                n for n in (KernelName.from_codec(v) for v in _as_list(_child(value, "name"))) if n
            ],
            identifiers=[
                i
                for i in (
                    KernelIdentifier.from_codec(v) for v in _as_list(_child(value, "identifier"))
                )
                if i
            ],
            structural_type=_text(_child(value, "structuralType")),
            modes=_texts(_child(value, "mode")),
            characters=_texts(_child(value, "character")),
            type=_text(_child(value, "type")),
            principal_agents=[
                KernelAgent.from_codec(v) for v in _as_list(_child(value, "principalAgent"))
            ],
            linked_creations=[
                KernelLinkedCreation.from_codec(v)
                for v in _as_list(_child(value, "linkedCreation"))
            ],
        )


@dataclass(frozen=True, slots=True)
class KernelReferentParty:
    """The ``<referentParty>``: what a Party DOI identifies.

    Field names follow ``doi.xsd``'s ``referentParty``, which does not
    match ``referentCreation``: a party's kind is in
    ``<structuralType>`` and it has ``<associatedRole>`` rather than
    ``<type>``. Captured from sandbox2 on 2026-09-13, the superparty's
    kernel is exactly ``name`` / ``structuralType`` /
    ``associatedRole``.

    Attributes:
        names: The party's names. The ``<type>`` on each is
            ``PrincipalName`` rather than the ``Name`` an agent uses.
        identifiers: The party's identifiers, when it has any.
        structural_type: ``Organization`` or ``Person``.
        associated_roles: The roles the party is associated with —
            ``CorporateCreator`` and the rest of
            ``doiavs:associatedPartyRole``.
        date_of_birth_or_formation: When the schema supplies it.
        date_of_death_or_dissolution: When the schema supplies it.
    """

    names: list[KernelName] = field(default_factory=list)
    identifiers: list[KernelIdentifier] = field(default_factory=list)
    structural_type: str | None = None
    associated_roles: list[str] = field(default_factory=list)
    date_of_birth_or_formation: str | None = None
    date_of_death_or_dissolution: str | None = None

    @property
    def name(self) -> str | None:
        """The first name's text."""
        return self.names[0].value if self.names else None

    @classmethod
    def from_codec(cls, value: CodecValue) -> KernelReferentParty:
        """Wrap one ``<referentParty>``."""
        return cls(
            names=[
                n for n in (KernelName.from_codec(v) for v in _as_list(_child(value, "name"))) if n
            ],
            identifiers=[
                i
                for i in (
                    KernelIdentifier.from_codec(v) for v in _as_list(_child(value, "identifier"))
                )
                if i
            ],
            structural_type=_text(_child(value, "structuralType")),
            associated_roles=_texts(_child(value, "associatedRole")),
            date_of_birth_or_formation=_text(_child(value, "dateOfBirthOrFormation")),
            date_of_death_or_dissolution=_text(_child(value, "dateOfDeathOrDissolution")),
        )


#: Elements the registry repeats inside a kernel. Passed to the codec so
#: a single occurrence still parses as a list, which is what keeps the
#: accessors below from having to handle both shapes.
_MULTI = frozenset(
    {
        "name",
        "identifier",
        "uri",
        "mode",
        "character",
        "role",
        "associatedRole",
        "principalAgent",
        "linkedCreation",
    }
)


class KernelMetadata:
    """The DOI Kernel declaration for an EIDR ID.

    Attributes are read lazily from the underlying codec dict, so this
    is cheap to construct and lossless to round-trip.
    """

    __slots__ = ("_data", "_root")

    def __init__(self, data: CodecDict) -> None:
        """Wrap an existing codec dict."""
        from eidr.errors import EIDRClientError

        if not isinstance(data, dict):
            raise EIDRClientError(f"KernelMetadata requires a dict, got {type(data).__name__}")
        self._data: CodecDict = data
        inner = data.get(_WRAPPER)
        self._root: CodecDict = inner if isinstance(inner, dict) else data

    @classmethod
    def from_xml(cls, source: bytes | str) -> KernelMetadata:
        """Parse from XML bytes or text."""
        from eidr.codecs import xml as _xml_codec

        return cls(_xml_codec.to_codec_dict(source, multi_elements=set(_MULTI)))

    @classmethod
    def from_codec_dict(cls, data: CodecDict) -> KernelMetadata:
        """Wrap an existing codec dict."""
        return cls(data)

    @property
    def data(self) -> CodecDict:
        """The underlying codec dict (live view; mutations propagate).

        The escape hatch for anything ``doi.xsd`` allows that these
        accessors do not surface.
        """
        return self._data

    def to_xml(self, *, pretty_print: bool = False, xml_declaration: bool = True) -> bytes:
        """Serialize back to XML bytes (infoset round trip)."""
        from eidr.codecs import xml as _xml_codec

        return _xml_codec.to_xml(
            self._data, pretty_print=pretty_print, xml_declaration=xml_declaration
        )

    def to_json(self, *, indent: int | None = None) -> str:
        """Serialize to JSON in the SDK codec's encoding (see :mod:`eidr.codecs`)."""
        from eidr.codecs import json as _json_codec

        return _json_codec.to_json(self._data, indent=indent)

    # ─── top-level declaration fields ──────────────────────────────────

    @property
    def referent_doi_name(self) -> str | None:
        """The DOI this declaration is about — the EIDR ID you resolved."""
        return _text(self._root.get("referentDoiName"))

    @property
    def primary_referent_type(self) -> str | None:
        """``Creation`` or ``Party``. Says which referent is populated."""
        return _text(self._root.get("primaryReferentType"))

    @property
    def registration_agency_doi_name(self) -> str | None:
        """The DOI of the registration agency that issued this. EIDR is ``10.1000/ra-5``."""
        return _text(self._root.get("registrationAgencyDoiName"))

    @property
    def issue_date(self) -> str | None:
        """The date this declaration was issued, as the registry's ``YYYY-MM-DD`` text."""
        return _text(self._root.get("issueDate"))

    @property
    def issue_number(self) -> int | None:
        """How many times this declaration has been issued.

        Increments on each re-issue, so it tracks how often the
        record's kernel-visible metadata has changed. ``None`` when the
        registry sends something non-numeric.
        """
        text = _text(self._root.get("issueNumber"))
        if text is None:
            return None
        try:
            return int(text)
        except ValueError:
            return None

    # ─── the referent ──────────────────────────────────────────────────

    @property
    def creation(self) -> KernelReferentCreation | None:
        """The ``<referentCreation>``, for a Content DOI."""
        node = self._root.get("referentCreation")
        if node is None:
            return None
        return KernelReferentCreation.from_codec(node)

    @property
    def party(self) -> KernelReferentParty | None:
        """The ``<referentParty>``, for a Party DOI."""
        node = self._root.get("referentParty")
        if node is None:
            return None
        return KernelReferentParty.from_codec(node)

    # ─── conveniences ──────────────────────────────────────────────────

    @property
    def identifiers(self) -> list[KernelIdentifier]:
        """The referent's identifiers, whichever kind of referent it is.

        The usual reason to resolve a kernel, so it is reachable
        without first asking which referent is present.
        """
        creation = self.creation
        if creation is not None:
            return creation.identifiers
        party = self.party
        return party.identifiers if party is not None else []

    @property
    def title(self) -> str | None:
        """The referent's first name, whichever kind of referent it is."""
        creation = self.creation
        if creation is not None:
            return creation.title
        party = self.party
        return party.name if party is not None else None

    def identifiers_in_namespace(self, namespace: str) -> list[KernelIdentifier]:
        """Every identifier whose ``valid_namespace`` matches, case-insensitively.

        The DOI-side equivalent of filtering EIDR Alternate IDs by
        ``@domain``, and the way to pick out one source's identifier
        from the dozen a well-populated record carries.
        """
        wanted = namespace.strip().lower()
        return [
            i
            for i in self.identifiers
            if i.valid_namespace and i.valid_namespace.strip().lower() == wanted
        ]

    def identifier_of_type(self, type_: str) -> KernelIdentifier | None:
        """The first identifier of a DOI type, or ``None``.

        Args:
            type_: A DOI-vocabulary type such as ``"IMDbID"`` or
                ``"EidrContentID"``, matched case-insensitively.
        """
        wanted = type_.strip().lower()
        for identifier in self.identifiers:
            if identifier.type and identifier.type.strip().lower() == wanted:
                return identifier
        return None

    def __repr__(self) -> str:
        """Identify the declaration by its DOI and issue number."""
        return (
            f"KernelMetadata(referent_doi_name={self.referent_doi_name!r}, "
            f"primary_referent_type={self.primary_referent_type!r}, "
            f"issue_number={self.issue_number!r})"
        )
