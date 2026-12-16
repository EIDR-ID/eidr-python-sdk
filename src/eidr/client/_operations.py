"""Inner operation-XML builders for EIDR write operations.

Each EIDR write operation has its own inner-XML shape that gets
wrapped in the outer ``<Request>/<Operation>`` envelope (see
:mod:`eidr.client._envelope`). This module produces those inner
fragments.

Operation shapes
----------------

* **Create** (Register / Match):

  .. code-block:: xml

     <Create type="CreateBasic">
       <Basic>
         <BaseObjectData>...</BaseObjectData>
       </Basic>
     </Create>

  The ``type`` attribute is ``Create`` + the CreationType value
  (``CreateBasic``, ``CreateSeries``, etc.); the inner element name
  matches the CreationType (``<Basic>``, ``<Series>``, ``<Season>``,
  etc.). Per the EIDR schemas (``api.xsd``, ``createType``;
  ``eidr-base.xsd``, ``createBasicDataType`` / ``createSeriesDataType``
  / etc.), the inner element wraps ``<BaseObjectData>`` and, for
  non-Basic records, ``<ExtraObjectMetadata>`` — the same structure
  that appears inside ``<FullMetadata>`` in a resolve response. So
  converting a resolve-shaped record to create-shaped XML is just a
  rename of the outer element (``FullMetadata`` → ``Basic`` /
  ``Series`` / etc.).

* **Modify:**

  .. code-block:: xml

     <Modify type="CreateBasic">
       <ID>10.5240/...</ID>
       <Basic>
         <BaseObjectData>...</BaseObjectData>
       </Basic>
     </Modify>

  Same pattern as Create, with a leading ``<ID>`` identifying the
  record to modify.

* **Delete / Promote:**

  .. code-block:: xml

     <Delete><ID>10.5240/...</ID></Delete>
     <Promote><ID>10.5240/...</ID></Promote>

* **Alias:**

  .. code-block:: xml

     <Alias>
       <ID>10.5240/...source...</ID>
       <TargetID>10.5240/...target...</TargetID>
     </Alias>

* **AddRelationship / RemoveRelationship / ReplaceRelationship:**

  .. code-block:: xml

     <AddRelationship type="PromotionalRelationship">
       <ID>10.5240/...source...</ID>
       <PromotionInfo>...</PromotionInfo>
     </AddRelationship>

  ``type`` is the relationship type (one of five lightweight
  relationships). The inner info element's name depends on the
  relationship type.

The builders in this module work at the XML-string level rather than
via a structured AST. The payloads are small, the output is
straightforward to read, and the approach avoids a second XML tree
traversal for operations where the record object is already the
source of truth.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from enum import StrEnum
from typing import Literal

from lxml import etree

from eidr.errors import EIDRClientError
from eidr.models.enums import CreationType

# Intra-package surface: what the other eidr.client modules import from
# here. The public API is eidr.client.__all__ (STABILITY.md).
__all__ = [
    "AclType",
    "GraphTraversalType",
    "RelationshipType",
    "ResolutionType",
    "build_add_relationship",
    "build_alias",
    "build_create",
    "build_create_party_body",
    "build_create_service_body",
    "build_create_user_body",
    "build_delete",
    "build_find_parties",
    "build_find_parties_by_name",
    "build_find_parties_from_catalog",
    "build_find_services",
    "build_find_services_by_name",
    "build_find_services_from_catalog",
    "build_graph_traversal",
    "build_modify",
    "build_modify_party_body",
    "build_modify_service_body",
    "build_modify_user_body",
    "build_promote",
    "build_query",
    "build_remove_relationship",
    "build_replace_relationship",
    "build_status_request",
    "build_token_cancellation_request",
]


class GraphTraversalType(StrEnum):
    """Sub-operations supported by the graph-traversal endpoint.

    Per ``api.xsd``, a graph-traversal ``<Operation>`` contains one of
    the nine elements below. Values are the XML element names the
    registry expects on the wire. Each has its own required/optional
    children (filters, pagination, etc.); the Python wrapper exposes
    a simple per-operation shape via ``Client.graph_traversal()``.

    * :attr:`FIND_ANCESTORS` / :attr:`FIND_DESCENDANTS`: Recursive
      ancestor/descendant lookup, filterable by referent type,
      structural type, and/or relationship type.
    * :attr:`GET_PARENT` / :attr:`GET_CHILDREN`: Single-hop lookup.
    * :attr:`GET_DEPENDENTS`: Records whose existence depends on
      the target (e.g., episodes of a season).
    * :attr:`GET_SERIES_ANCESTRY`: Walk the Series → Season →
      Episode chain for a given record.
    * :attr:`GET_REMOTEST_ANCESTOR`: The root of an object's
      inheritance chain.
    * :attr:`GET_LEAF_DESCENDANTS`: The leaves of a subtree.
    * :attr:`GET_LIGHTWEIGHT_RELATIONSHIPS`: Non-structural
      relationships attached to the target.
    """

    FIND_ANCESTORS = "FindAncestors"
    FIND_DESCENDANTS = "FindDescendants"
    GET_DEPENDENTS = "GetDependents"
    GET_SERIES_ANCESTRY = "GetSeriesAncestry"
    GET_LIGHTWEIGHT_RELATIONSHIPS = "GetLightweightRelationships"
    GET_REMOTEST_ANCESTOR = "GetRemotestAncestor"
    GET_LEAF_DESCENDANTS = "GetLeafDescendants"
    GET_PARENT = "GetParent"
    GET_CHILDREN = "GetChildren"


#: The traversal operations whose schema types declare the
#: ``extendedFamily`` attribute (``api.xsd``: ``findDescendantsType``,
#: ``getLeafDescendantsType``, ``getChildrenType``). The registry
#: answers Code 9 for the attribute on any other operation, verified
#: on sandbox2 2026-09-12 for ``FindAncestors`` and ``GetParent``.
EXTENDED_FAMILY_OPERATIONS = frozenset(
    {
        GraphTraversalType.FIND_DESCENDANTS,
        GraphTraversalType.GET_LEAF_DESCENDANTS,
        GraphTraversalType.GET_CHILDREN,
    }
)


class ResolutionType(StrEnum):
    """Resolution views supported by ``Client.resolve()`` / ``resolve_xml()``.

    Per the EIDR REST API §2.1.3, ``/object/{id}`` accepts a
    ``?type=...`` query parameter selecting the response shape. The
    enum values are the literal strings the registry accepts on the
    wire — every one verified against ``resolve.eidr.org`` on
    2026-09-09 (the two it rejects, ``Self`` and ``SimpleMetadata``,
    were the 1.0–1.1 values of :attr:`SELF` and :attr:`SIMPLE`).

    ============================ ==================== ==============================
    member                       ``type=``            response root
    ============================ ==================== ==============================
    :attr:`FULL`                 ``Full``             ``<FullMetadata>``
    :attr:`SELF`                 ``SelfDefined``      ``<SelfDefinedMetadata>``
    :attr:`PROVENANCE`           ``Provenance``       ``<ProvenanceMetadata>``
    :attr:`INHERITED`            ``Inherited``        ``<InheritedMetadata>``
    :attr:`SIMPLE`               ``Simple``           ``<SimpleMetadata>``
    :attr:`DOI_KERNEL`           ``DOIKernel``        ``<kernelMetadata>`` (DOI namespace)
    :attr:`ALTERNATE_IDS`        ``AlternateIDs``     ``<AlternateIDs>``
    :attr:`LINKED_ALTERNATE_IDS` ``LinkedAlternateIDs`` ``<LinkedAlternateIDs>``
    ============================ ==================== ==============================

    :attr:`ALTERNATE_IDS` lists the record's Alternate IDs;
    :attr:`LINKED_ALTERNATE_IDS` lists them with resolvable URLs.
    They are different views with different roots — the legacy
    ResolveTool ``-t altids`` means the plain one.

    :attr:`SIMPLE_METADATA` is a deprecated alias of :attr:`SIMPLE`
    (same member; kept so the name keeps working).

    Every view has a typed result in ``resolve()`` since 1.3.0:
    :attr:`FULL`, :attr:`SELF`, :attr:`PROVENANCE`, :attr:`INHERITED`,
    and :attr:`SIMPLE` return a record model; :attr:`ALTERNATE_IDS`
    returns :class:`~eidr.models.AlternateIDList`,
    :attr:`LINKED_ALTERNATE_IDS` returns
    :class:`~eidr.models.LinkedAlternateIDList`, and :attr:`DOI_KERNEL`
    returns :class:`~eidr.models.KernelMetadata` (that view is
    temporarily refused; see :meth:`~eidr.Client.resolve`).
    ``resolve_xml`` returns any view as bytes.

    Party (``10.5237``) and Video Service (``10.5239``) IDs use a
    different ``type`` vocabulary (``full`` / ``doi``); the client
    translates :attr:`FULL` and :attr:`DOI_KERNEL` for those and
    rejects the content-only views.

    :attr:`DOI_KERNEL` is temporarily unavailable: ``resolve()`` and
    ``resolve_xml()`` refuse it with
    :class:`~eidr.errors.EIDRSDKPolicyError` (policy
    ``"doi_kernel_unavailable"``) while the registry replaces its DOI
    resolution format. The member and its shorthands stay, so code
    that names it keeps importing, and
    :class:`~eidr.models.KernelMetadata` still parses kernel XML you
    already hold.

    The :meth:`parse` classmethod accepts case-insensitive shorthand
    (``"full"``, ``"f"``, ``"self"``, ``"altids"``, etc.) for use in
    command-line tools and configuration files.
    """

    FULL = "Full"
    SELF = "SelfDefined"
    PROVENANCE = "Provenance"
    INHERITED = "Inherited"
    SIMPLE = "Simple"
    SIMPLE_METADATA = "Simple"  # deprecated alias of SIMPLE
    DOI_KERNEL = "DOIKernel"
    ALTERNATE_IDS = "AlternateIDs"
    LINKED_ALTERNATE_IDS = "LinkedAlternateIDs"

    @property
    def response_root(self) -> str:
        """Local name of the root element the registry returns for this view."""
        return _RESOLUTION_ROOTS[self]

    @property
    def has_typed_model(self) -> bool:
        """``True`` when ``Client.resolve()`` can return a typed record for this view."""
        return self in _TYPED_VIEWS

    @classmethod
    def parse(cls, value: str | ResolutionType) -> ResolutionType:
        """Coerce a user-supplied value to a :class:`ResolutionType`.

        Accepts:

        - An existing :class:`ResolutionType` (returned unchanged).
        - A case-insensitive shorthand or full name: ``"full"``,
          ``"f"``, ``"self"``, ``"s"``, ``"selfdefined"``,
          ``"provenance"``, ``"prov"``, ``"p"``, ``"inherited"``,
          ``"i"``, ``"simple"``, ``"simplemetadata"``, ``"sm"``,
          ``"doikernel"``, ``"doi"``, ``"kernel"``, ``"dk"``,
          ``"alternateids"``, ``"altids"``, ``"altid"``,
          ``"linkedalternateids"``, ``"linkedaltids"``, ``"linked"``,
          ``"lai"``.
        - The exact wire string (``"Full"``, ``"SelfDefined"``, etc.),
          and the pre-1.2.0 spellings ``"Self"`` and
          ``"SimpleMetadata"`` (mapped to the members the registry
          accepts).

        ``"altids"`` maps to :attr:`ALTERNATE_IDS` (the plain view);
        before 1.2.0 it mapped to :attr:`LINKED_ALTERNATE_IDS`.

        Designed for command-line tools and configuration files
        where users type abbreviated forms.

        Raises:
            ValueError: If the value doesn't match any known form.
        """
        if isinstance(value, cls):
            return value
        if not isinstance(value, str):
            raise TypeError(
                f"ResolutionType.parse() expected str or ResolutionType, got {type(value).__name__}"
            )

        # Normalize: lowercase, strip whitespace, drop separators.
        key = value.strip().lower().replace("_", "").replace("-", "").replace(" ", "")

        aliases: dict[str, ResolutionType] = {
            # Full
            "full": cls.FULL,
            "f": cls.FULL,
            "fullmetadata": cls.FULL,
            # SelfDefined
            "self": cls.SELF,
            "s": cls.SELF,
            "selfdefined": cls.SELF,
            "selfdefinedmetadata": cls.SELF,
            # Provenance
            "provenance": cls.PROVENANCE,
            "prov": cls.PROVENANCE,
            "p": cls.PROVENANCE,
            "provenancemetadata": cls.PROVENANCE,
            # Inherited
            "inherited": cls.INHERITED,
            "i": cls.INHERITED,
            "inheritedmetadata": cls.INHERITED,
            # Simple
            "simple": cls.SIMPLE,
            "simplemetadata": cls.SIMPLE,
            "sm": cls.SIMPLE,
            # DOIKernel
            "doikernel": cls.DOI_KERNEL,
            "doi": cls.DOI_KERNEL,
            "kernel": cls.DOI_KERNEL,
            "kernelmetadata": cls.DOI_KERNEL,
            "dk": cls.DOI_KERNEL,
            # AlternateIDs (plain)
            "alternateids": cls.ALTERNATE_IDS,
            "alternateid": cls.ALTERNATE_IDS,
            "altids": cls.ALTERNATE_IDS,
            "altid": cls.ALTERNATE_IDS,
            "aid": cls.ALTERNATE_IDS,
            # LinkedAlternateIDs
            "linkedalternateids": cls.LINKED_ALTERNATE_IDS,
            "linkedalternateid": cls.LINKED_ALTERNATE_IDS,
            "linkedaltids": cls.LINKED_ALTERNATE_IDS,
            "linkedaltid": cls.LINKED_ALTERNATE_IDS,
            "linked": cls.LINKED_ALTERNATE_IDS,
            "lai": cls.LINKED_ALTERNATE_IDS,
        }

        if key in aliases:
            return aliases[key]

        valid = ", ".join(sorted({m.value for m in cls}))
        raise ValueError(
            f"Unknown resolution type {value!r}. "
            f"Expected one of {valid} (or a documented shorthand: "
            f"'full', 'self', 'altids', etc.)."
        )


#: Root element (local name) the registry returns for each view.
#: ``kernelMetadata`` lives in the DOI namespace
#: (``http://www.doi.org/2010/DOISchema``), not the EIDR one.
_RESOLUTION_ROOTS: dict[ResolutionType, str] = {
    ResolutionType.FULL: "FullMetadata",
    ResolutionType.SELF: "SelfDefinedMetadata",
    ResolutionType.PROVENANCE: "ProvenanceMetadata",
    ResolutionType.INHERITED: "InheritedMetadata",
    ResolutionType.SIMPLE: "SimpleMetadata",
    ResolutionType.DOI_KERNEL: "kernelMetadata",
    ResolutionType.ALTERNATE_IDS: "AlternateIDs",
    ResolutionType.LINKED_ALTERNATE_IDS: "LinkedAlternateIDs",
}

#: Views that ``eidr.parse()`` maps to a typed model. All eight since
#: 1.3.0 — the last three gained models in that release, and
#: ``resolve()`` used to refuse them with "no typed model for this
#: view; use resolve_xml()".
_TYPED_VIEWS: frozenset[ResolutionType] = frozenset(ResolutionType)

# ``resolution_type`` arguments that select ``resolve()``'s typed result,
# for the overloads on Client.resolve / AsyncClient.resolve (operator ruling
# D24, 2026-12-04: annotations that match the runtime are typing fixes).
# Each lists the enum member, its wire string, and the common lowercase
# shorthand; any other string is accepted at runtime and typed as the
# union of every view's result.
RecordViewArg = Literal[
    ResolutionType.FULL,
    ResolutionType.SELF,
    ResolutionType.PROVENANCE,
    ResolutionType.INHERITED,
    ResolutionType.SIMPLE,
    "Full",
    "full",
    "SelfDefined",
    "self",
    "Provenance",
    "provenance",
    "Inherited",
    "inherited",
    "Simple",
    "simple",
]
AltIdsViewArg = Literal[ResolutionType.ALTERNATE_IDS, "AlternateIDs", "altids"]
LinkedAltIdsViewArg = Literal[
    ResolutionType.LINKED_ALTERNATE_IDS, "LinkedAlternateIDs", "linkedaltids"
]
DoiKernelViewArg = Literal[ResolutionType.DOI_KERNEL, "DOIKernel", "doi"]


class AclType(StrEnum):
    """The seven access-control lists a Content record carries.

    Each names a permission a Party can be granted on one record;
    ``/permissions/{read,add,remove,clear}/{id}?aclType=`` takes the
    value on the wire. Verified against sandbox2 on 2026-09-07: all
    seven are accepted and every one answers with a ``<PartyIDList>``.

    The three write operations are Superparty-only, so the SDK gates them;
    :meth:`~eidr.client.Client.acl_read` is not gated.
    """

    MODIFY = "Modify"
    """May modify the record."""

    DELETE = "Delete"
    """May delete (tombstone) the record."""

    READ_ACL = "ReadACL"
    """May read the record's access-control lists."""

    WRITE_ACL = "WriteACL"
    """May change the record's access-control lists."""

    READ_PROVENANCE = "ReadProvenance"
    """May read the record's provenance metadata."""

    PROMOTE = "Promote"
    """May promote the record from in-development to valid."""

    VIEW = "View"
    """May view the record at all (restricted records)."""


def build_create_user_body(record_xml: bytes | str, password: str) -> str:
    """Build the ``<CreateUser>`` body for ``POST /user/create/``.

    Schema 2.7.0 ``userCreationType`` is the ``userGroup`` sequence
    (``ParentParty``, ``ContactInfo``, ``Active``, ``Username``)
    followed by ``Password`` — and no ``ID``, which the registry
    assigns as ``10.5238/<Username>``. This renames the caller's
    ``<User>`` (or ``<CreateUser>``) wrapper, drops any ``<ID>`` it
    carried, and appends the password last so the element order matches
    the schema's sequence.

    Args:
        record_xml: The user record as XML (a ``<User>`` body).
        password: The new account's password, 6 to 32 characters
            (schema ``simplePasswordType``).

    Returns:
        The ``<CreateUser>...</CreateUser>`` XML as text.

    Raises:
        EIDRClientError: The XML is malformed or has an unexpected root.
        ValueError: The password is outside the schema's length bounds.
    """
    return _build_user_body(record_xml, wrapper="CreateUser", password=password)


def build_modify_user_body(record_xml: bytes | str) -> str:
    """Build the ``<User>`` body for ``POST /user/modify/``.

    Schema 2.7.0 ``userResolutionType``: ``ID`` then the ``userGroup``
    sequence. The ID identifies the account being modified and must be
    present; the registry replaces the whole record, so every field the
    caller wants to keep has to be in the body — resolve first, edit,
    submit, exactly as for Party and Service modify.
    """
    return _build_user_body(record_xml, wrapper="User", password=None)


#: Element order of schema 2.7.0 ``userGroup``. The registry validates
#: against the sequence, so a body assembled in another order is
#: rejected with a ``cvc-complex-type`` syntax error rather than being
#: reordered for us.
_USER_GROUP_ORDER: tuple[str, ...] = ("ParentParty", "ContactInfo", "Active", "Username")

#: Schema ``simplePasswordType`` bounds.
_PASSWORD_MIN, _PASSWORD_MAX = 6, 32


def _build_user_body(
    record_xml: bytes | str,
    *,
    wrapper: str,
    password: str | None,
) -> str:
    """Re-wrap a user record as ``<User>`` or ``<CreateUser>``, in schema order.

    Assembled as a tree rather than by string concatenation so the two
    namespaces are declared once on the wrapper: serializing detached
    children individually re-declares the inherited namespaces on every
    one of them, which is valid but triples the body.
    """
    if password is not None and not (_PASSWORD_MIN <= len(password) <= _PASSWORD_MAX):
        raise ValueError(
            f"password must be {_PASSWORD_MIN} to {_PASSWORD_MAX} characters "
            f"(schema simplePasswordType); got {len(password)}"
        )

    source = record_xml.encode("utf-8") if isinstance(record_xml, str) else record_xml
    try:
        root = etree.fromstring(source)
    except etree.XMLSyntaxError as exc:
        raise EIDRClientError(f"User record XML is malformed: {exc}") from exc

    local = etree.QName(root).localname
    if local not in ("User", "CreateUser"):
        raise EIDRClientError(
            f"Expected a <User> or <CreateUser> record, got <{local}>. "
            f"Build one with UserRecord.to_xml()."
        )

    by_name: dict[str, list[etree._Element]] = {}
    for child in root:
        by_name.setdefault(etree.QName(child).localname, []).append(child)

    out = etree.Element(
        f"{{{_EIDR_SCHEMA_NS}}}{wrapper}",
        nsmap={None: _EIDR_SCHEMA_NS, "md": _MD_SCHEMA_NS},
    )
    ordered = _USER_GROUP_ORDER if wrapper == "CreateUser" else ("ID", *_USER_GROUP_ORDER)
    for name in ordered:
        for element in by_name.get(name, []):
            copied = etree.fromstring(etree.tostring(element))
            copied.tail = None
            out.append(copied)
    if password is not None:
        etree.SubElement(out, f"{{{_EIDR_SCHEMA_NS}}}Password").text = password

    return str(etree.tostring(out, encoding="unicode"))


#: The two namespaces a user body carries: EIDR for the record's own
#: elements, MovieLabs for the ``ContactInfo`` children.
_EIDR_SCHEMA_NS = "http://www.eidr.org/schema"
_MD_SCHEMA_NS = "http://www.movielabs.com/schema/md/v2.8/md"


class RelationshipType(StrEnum):
    """Lightweight-relationship types supported by Add/Remove/Replace-Relationship.

    Structural relationships (``IsSeasonOf``, ``IsEpisodeOf``, etc.)
    are NOT managed through these operations — they're determined by
    the record's CreationType and modified via Create/Modify. Only
    the five lightweight types below can be added, removed, or
    replaced independently.

    Values are exactly the ``targetRelationshipType`` enumeration of
    the bundled ``eidr-base.xsd`` — the strings the registry expects as
    the ``type`` attribute on ``<AddRelationship>`` /
    ``<RemoveRelationship>`` / ``<ReplaceRelationship>``. Each pairs
    with one info element (``api.xsd`` ``addRelationshipType``):

    ========================= ============================== ===============================
    member                    ``type=``                      info element
    ========================= ============================== ===============================
    :attr:`COMPOSITE`         ``CompositeRelationship``      ``<CompositeInfo>``
    :attr:`PACKAGING`         ``PackagingRelationship``      ``<PackagingInfo>``
    :attr:`SUPPLEMENTAL`      ``SupplementalRelationship``   ``<SupplementalContentInfo>``
    :attr:`PROMOTIONAL`       ``PromotionalRelationship``    ``<PromotionInfo>``
    :attr:`ALTERNATE_CONTENT` ``AlternateContentRelationship`` ``<AlternateContentInfo>``
    ========================= ============================== ===============================

    :attr:`ADJUNCT` is a deprecated alias of :attr:`SUPPLEMENTAL` (the
    Java SDK's and older documentation's name for it). Before 1.2.0
    ``ADJUNCT`` sent ``AdjunctRelationship`` and there was a
    ``LANGUAGE`` member sending ``LanguageRelationship``; the registry
    rejects both with code 9 ``syntax error`` (verified on sandbox2,
    2026-09-10), and neither exists in the schema, so ``LANGUAGE`` is
    gone. Supplemental relationships — interviews, featurettes,
    making-of material, outtakes, deleted scenes — are the common case
    the SDK could not write until 1.2.0.
    """

    COMPOSITE = "CompositeRelationship"
    PACKAGING = "PackagingRelationship"
    SUPPLEMENTAL = "SupplementalRelationship"
    ADJUNCT = "SupplementalRelationship"  # deprecated alias of SUPPLEMENTAL
    PROMOTIONAL = "PromotionalRelationship"
    ALTERNATE_CONTENT = "AlternateContentRelationship"


#: Map from :class:`RelationshipType` to the expected inner info-element
#: name (the XML tag that holds the relationship's data), per the
#: ``<xs:choice>`` in ``api.xsd`` ``addRelationshipType``.
_INFO_TAG_FOR_TYPE: dict[RelationshipType, str] = {
    RelationshipType.COMPOSITE: "CompositeInfo",
    RelationshipType.PACKAGING: "PackagingInfo",
    RelationshipType.SUPPLEMENTAL: "SupplementalContentInfo",
    RelationshipType.PROMOTIONAL: "PromotionInfo",
    RelationshipType.ALTERNATE_CONTENT: "AlternateContentInfo",
}


# ─── record-to-fragment helpers ─────────────────────────────────────────────


def _record_to_creation_inner(
    record_xml: bytes | str,
    creation_type: CreationType,
) -> str:
    """Rename a record's outer element to the Create inner element name.

    Per ``api.xsd``/``eidr-base.xsd``, the content of ``<Basic>``,
    ``<Series>``, etc. in a Create payload is the same structure as
    the content of ``<FullMetadata>`` in a resolve response: it
    wraps ``<BaseObjectData>`` and, for non-Basic records,
    ``<ExtraObjectMetadata>``. So the conversion is a simple outer-
    element rename.

    Accepts record XML with a ``<FullMetadata>``,
    ``<SelfDefinedMetadata>``, or ``<ProvenanceMetadata>`` root.
    Match operations may produce self-defined bodies; provenance is
    accepted for completeness though unusual as a Create/Modify
    source.

    Strips ``<ID>`` from any inner ``<BaseObjectData>``: the
    Create payload's schema (``creationFullInfo`` /
    ``creationSelfDefinedInfo``) does not include ``<ID>`` because
    the registry assigns the ID on Create. The schema annotation
    is explicit: *"the groups rather than the resolution types
    because no ID is present in a creation"*. Resubmitting a
    resolved record without stripping the ID was rejected by the
    sandbox in the M9 review pass with::

        cvc-complex-type.2.4.a: Invalid content was found starting
        with element 'ID'. One of '{...}:StructuralType' is expected.
    """
    if creation_type == CreationType.Alias:
        raise EIDRClientError(
            "Cannot build a Create operation for a CreationType.Alias "
            "record — aliases use the Alias operation, not Create."
        )

    if isinstance(record_xml, str):
        record_xml = record_xml.encode("utf-8")
    try:
        root = etree.fromstring(record_xml)
    except etree.XMLSyntaxError as exc:
        raise EIDRClientError(f"Record XML is not well-formed: {exc}") from exc

    root_local = etree.QName(root).localname

    # Three accepted root shapes:
    #
    # - <FullMetadata> / <SelfDefinedMetadata> / <ProvenanceMetadata>:
    #   resolve-style envelopes. Strip the outer wrapper and use
    #   the inner content (BaseObjectData [+ ExtraObjectMetadata]).
    #
    # - <BaseObjectData>: the modification-base shape returned by
    #   /object/modificationbase/ after _extract_first_non_status_child
    #   unwraps the registry's <Basic>/<Series>/etc. wrapper. For
    #   Basic creation type this is the entire record content; we
    #   just wrap it in the creation-type element. For non-Basic,
    #   the synthesized <FullMetadata> path through M11-C handles
    #   <ExtraObjectMetadata> as a sibling — that path takes the
    #   <FullMetadata> branch above, not this branch.
    #
    # Pre-built <Basic>/<Series>/etc. inner-creation forms are NOT
    # accepted as input — passing one would trip the "unexpected
    # root" check below. If a caller somehow has a creation-inner
    # body in hand, they should send it directly via the wire-level
    # build_register / build_modify entry points, bypassing this
    # helper. (No real-world user paths do this; the M11-C non-Basic
    # round-trip uses the synthesized FullMetadata.)
    if root_local == "BaseObjectData":
        # Wrap in the creation-type element.
        inner_tag = creation_type.value
        ns = etree.QName(root).namespace
        tag = f"{{{ns}}}{inner_tag}" if ns else inner_tag
        new_root = etree.Element(tag, nsmap=root.nsmap)
        # Move the BaseObjectData wholesale into the inner element.
        new_root.append(root)
        # Strip <ID> from <BaseObjectData> per the schema rule
        # (creationFullInfo / creationSelfDefinedInfo do not include <ID>).
        id_tag = f"{{{ns}}}ID" if ns else "ID"
        id_el = root.find(id_tag)
        if id_el is not None:
            root.remove(id_el)
        result = etree.tostring(new_root, encoding="unicode")
        assert isinstance(result, str)
        return result

    if root_local not in (
        "FullMetadata",
        "SelfDefinedMetadata",
        "ProvenanceMetadata",
    ):
        raise EIDRClientError(
            f"Expected record XML to have root <FullMetadata>, "
            f"<SelfDefinedMetadata>, <ProvenanceMetadata>, or "
            f"<BaseObjectData>; got <{root_local}>. Pass the output "
            f"of ContentRecord.to_xml() (from resolve) or "
            f"Client.modification_base()."
        )

    # The wire-format inner element's name is the CreationType value
    # (Basic / Series / Season / Episode / Edit / Clip / Manifestation /
    # Compilation). We keep the same namespace as the source root.
    inner_tag = creation_type.value

    ns = etree.QName(root).namespace
    tag = f"{{{ns}}}{inner_tag}" if ns else inner_tag
    new_root = etree.Element(tag, attrib=dict(root.attrib), nsmap=root.nsmap)
    # Move children. lxml's assignment semantics reparent them.
    for child in list(root):
        new_root.append(child)

    # Strip <ID> from <BaseObjectData> — see the docstring above for
    # the schema rationale.
    base_obj_tag = f"{{{ns}}}BaseObjectData" if ns else "BaseObjectData"
    id_tag = f"{{{ns}}}ID" if ns else "ID"
    base_obj = new_root.find(base_obj_tag)
    if base_obj is not None:
        id_el = base_obj.find(id_tag)
        if id_el is not None:
            base_obj.remove(id_el)

    result = etree.tostring(new_root, encoding="unicode")
    # lxml's types for tostring are bytes|str based on encoding; unicode
    # yields str but the type stub returns Any.
    assert isinstance(result, str)
    return result


def _creation_type_attr(creation_type: CreationType) -> str:
    """Return the ``type`` attribute value for a Create/Modify envelope."""
    return f"Create{creation_type.value}"


# ─── operation builders ─────────────────────────────────────────────────────


def build_create(
    record_xml: bytes | str,
    creation_type: CreationType,
) -> str:
    """Build the inner XML for a Create (Register / Match) operation.

    Args:
        record_xml: Full record XML (as returned by
            :meth:`ContentRecord.to_xml`). The outer ``<FullMetadata>``
            (or ``<SelfDefinedMetadata>``) element is renamed to the
            CreationType-specific wire-format name (``<Basic>``,
            ``<Series>``, etc.); all children are preserved.
        creation_type: The record's CreationType, determining both
            the ``type`` attribute value and the inner element name.

    Returns:
        The ``<Create type="...">...</Create>`` fragment as a string.

    Raises:
        EIDRClientError: If ``creation_type`` is
            :attr:`CreationType.Alias` or if ``record_xml`` doesn't
            parse or lacks the expected outer root element.
    """
    inner_xml = _record_to_creation_inner(record_xml, creation_type)
    return f'<Create type="{_creation_type_attr(creation_type)}">{inner_xml}</Create>'


def build_modify(
    record_xml: bytes | str,
    eidr_id: str,
    creation_type: CreationType,
) -> str:
    """Build the inner XML for a Modify operation.

    Args:
        record_xml: Full record XML of the modified record.
        eidr_id: The EIDR ID of the record being modified. Required;
            Modify operations can't rely on the ID being embedded in
            the record body alone.
        creation_type: The record's CreationType.

    Returns:
        The ``<Modify type="...">...</Modify>`` fragment.
    """
    inner_xml = _record_to_creation_inner(record_xml, creation_type)
    eidr_id_escaped = _escape_text(eidr_id)
    type_attr = _creation_type_attr(creation_type)
    return f'<Modify type="{type_attr}"><ID>{eidr_id_escaped}</ID>{inner_xml}</Modify>'


def build_delete(eidr_id: str) -> str:
    """Build the inner XML for a Delete operation."""
    return f"<Delete><ID>{_escape_text(eidr_id)}</ID></Delete>"


def build_promote(eidr_id: str) -> str:
    """Build the inner XML for a Promote operation.

    Promotes a record from ``InDev`` status to ``valid``, triggering
    deduplication review. The operation takes only the ID — the rest
    of the semantics live registry-side.
    """
    return f"<Promote><ID>{_escape_text(eidr_id)}</ID></Promote>"


def build_alias(source_id: str, target_id: str) -> str:
    """Build the inner XML for an Alias operation.

    Args:
        source_id: The EIDR ID of the record being aliased (will
            become the alias).
        target_id: The EIDR ID of the record that ``source_id`` will
            alias to (will become the target/destination).

    Returns:
        The ``<Alias>...</Alias>`` fragment.
    """
    return (
        f"<Alias>"
        f"<ID>{_escape_text(source_id)}</ID>"
        f"<TargetID>{_escape_text(target_id)}</TargetID>"
        f"</Alias>"
    )


def build_add_relationship(
    source_id: str,
    relationship_type: RelationshipType,
    info_xml: str,
) -> str:
    """Build the inner XML for an AddRelationship operation.

    Args:
        source_id: The EIDR ID of the record to which the relationship
            is being added.
        relationship_type: One of the five lightweight relationship
            types (see :class:`RelationshipType`).
        info_xml: Pre-formed XML for the relationship info element.
            Must match the expected info-element name for the
            relationship type (e.g., ``<PromotionInfo>...</PromotionInfo>``
            for :attr:`RelationshipType.PROMOTIONAL`). The caller is
            responsible for building this fragment correctly.

    Returns:
        The ``<AddRelationship type="...">...</AddRelationship>`` fragment.

    Raises:
        EIDRClientError: If ``info_xml`` is malformed, has the wrong
            root element for the given relationship type, or is in
            an unexpected namespace. The caller's fragment is parsed
            and re-serialized before being embedded in the envelope
            — trailing content, XML declarations, or stray
            processing instructions in the caller's string are
            dropped, not passed through.
    """
    reserialized = _validate_and_reserialize_info(relationship_type, info_xml)
    return (
        f'<AddRelationship type="{relationship_type.value}">'
        f"<ID>{_escape_text(source_id)}</ID>"
        f"{reserialized}"
        f"</AddRelationship>"
    )


def build_remove_relationship(
    source_id: str,
    relationship_type: RelationshipType,
    *,
    target_id: str | None = None,
) -> str:
    """Build the inner XML for a RemoveRelationship operation.

    Without ``target_id``, removes every lightweight relationship of
    the given type attached to the source record. With ``target_id``,
    removes only the relationship of that type pointing at that
    record (``api.xsd`` ``removeRelationshipType`` allows an optional
    ``<TargetID>``).

    Args:
        source_id: The EIDR ID of the record from which to remove
            relationships.
        relationship_type: The relationship type to remove.
        target_id: Optional EIDR ID of the related record, to remove
            one relationship rather than all of the type.

    Returns:
        The ``<RemoveRelationship type="...">...</RemoveRelationship>``
        fragment.
    """
    target = f"<TargetID>{_escape_text(target_id)}</TargetID>" if target_id else ""
    return (
        f'<RemoveRelationship type="{relationship_type.value}">'
        f"<ID>{_escape_text(source_id)}</ID>{target}"
        f"</RemoveRelationship>"
    )


def build_replace_relationship(
    source_id: str,
    relationship_type: RelationshipType,
    info_xml: str,
) -> str:
    """Build the inner XML for a ReplaceRelationship operation.

    Atomically removes all existing relationships of the given type
    and adds the one provided. For relationships that can exist
    multiply (e.g., multiple Packaging relationships), this replaces
    the entire set.

    Args:
        source_id: The EIDR ID of the source record.
        relationship_type: The relationship type to replace.
        info_xml: Pre-formed XML for the replacement info element.

    Returns:
        The ``<ReplaceRelationship type="...">...</ReplaceRelationship>``
        fragment.

    Raises:
        EIDRClientError: See :func:`build_add_relationship` for the
            validation contract — the caller's fragment is parsed
            and re-serialized; trailing content is dropped.
    """
    reserialized = _validate_and_reserialize_info(relationship_type, info_xml)
    return (
        f'<ReplaceRelationship type="{relationship_type.value}">'
        f"<ID>{_escape_text(source_id)}</ID>"
        f"{reserialized}"
        f"</ReplaceRelationship>"
    )


# ─── helpers ────────────────────────────────────────────────────────────────


def _validate_and_reserialize_info(relationship_type: RelationshipType, info_xml: str) -> str:
    """Parse, validate, and re-serialize the relationship info fragment.

    Returns the re-serialized fragment rather than returning ``None``
    and trusting the caller to embed the original. That matters:
    callers can pass XML that is well-formed *as a fragment* but has
    trailing content, declarations, comments, or processing
    instructions after the root element. A naive "parse to validate,
    then concatenate the original string" pattern lets that trailing
    content slip into the request envelope unchecked. Re-serializing
    the parsed root element produces exactly one XML element with no
    surprises.

    Checks:

    1. The fragment is well-formed XML.
    2. The root element's local name matches the expected info name
       for the given relationship type (e.g., ``<PromotionInfo>`` for
       :attr:`RelationshipType.PROMOTIONAL`).
    3. The root is in the EIDR namespace or no namespace (both are
       accepted; the registry is lenient on namespace prefixes).

    Args:
        relationship_type: The expected relationship type.
        info_xml: Caller-supplied XML fragment.

    Returns:
        The re-serialized fragment — bytes decoded to UTF-8, no XML
        declaration, no trailing whitespace. Safe to embed verbatim
        in a request envelope.

    Raises:
        EIDRClientError: If the fragment is malformed, has a
            mismatched root element, or is in an unexpected namespace.
    """
    expected = _INFO_TAG_FOR_TYPE[relationship_type]

    if not info_xml or not info_xml.strip():
        raise EIDRClientError(
            f"info_xml for {relationship_type.name} is empty; expected <{expected}> element."
        )

    try:
        root = etree.fromstring(info_xml.encode("utf-8") if isinstance(info_xml, str) else info_xml)
    except etree.XMLSyntaxError as exc:
        raise EIDRClientError(
            f"info_xml for {relationship_type.name} is not well-formed XML: "
            f"{exc}. Fragment start: {info_xml[:120]!r}"
        ) from exc

    qname = etree.QName(root)
    actual_local = qname.localname
    actual_ns = qname.namespace

    if actual_local != expected:
        raise EIDRClientError(
            f"info_xml for {relationship_type.name} has root "
            f"<{actual_local}>; expected <{expected}>. Ensure the "
            f"relationship_type matches the info element type."
        )

    # Namespace check: accept no-namespace or the EIDR namespace.
    # Other namespaces are almost certainly a mistake.
    if actual_ns is not None and actual_ns != "http://www.eidr.org/schema":
        raise EIDRClientError(
            f"info_xml for {relationship_type.name} is in namespace "
            f"{actual_ns!r}; expected the EIDR namespace "
            f"'http://www.eidr.org/schema' or no namespace."
        )

    # Re-serialize ONLY the validated root element (no XML
    # declaration; no trailing content from the caller's original
    # string). ``etree.tostring`` on an element-tree Element emits
    # just that element's serialization.
    reserialized: bytes = etree.tostring(root, encoding="UTF-8", xml_declaration=False)
    decoded: str = reserialized.decode("utf-8")
    return decoded


def _escape_text(s: str) -> str:
    """Escape text content for inclusion in XML (& and < only; > is optional)."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ─── query / graph-traversal builders ───────────────────────────────────────


def build_query(
    expression: str,
    *,
    root_id: str | None = None,
    page_number: int = 1,
    page_size: int = 25,
    extended_family: bool = False,
) -> str:
    """Build the inner XML for a content-registry query operation.

    Wire shape (from ``api.xsd`` ``queryType``):

    .. code-block:: xml

        <Query extendedFamily="true">
          <ID>10.5240/F6C3-8904-A094-7EBC-9B5B-N</ID>
          <Expression>/FullMetadata/BaseObjectData/Status valid</Expression>
          <PageNumber>1</PageNumber>
          <PageSize>25</PageSize>
        </Query>

    Both the ``<ID>`` and the ``extendedFamily`` attribute are
    optional; the ``<ID>`` **precedes** ``<Expression>`` because
    ``queryType`` declares a sequence, and the registry rejects the
    other order.

    Args:
        expression: EIDR query expression. The registry's query
            grammar is documented in the EIDR Registry Technical
            Overview (section "Query Expressions"); common forms use
            XPath-style field navigation plus operators like ``=``,
            ``HAS``, ``EXISTS``, and parenthesised boolean combinators.
            The caller supplies the expression text verbatim; this
            function only XML-escapes it so embedded ``&`` / ``<``
            characters survive the round-trip. Parentheses used for
            grouping are preserved.
        root_id: When given, restrict the query to that record's
            family. Measured on sandbox2 2026-09-12, a
            ``ReferentType IS Season`` expression matched 96,213
            records unrooted and 3 rooted at one series.
        page_number: 1-indexed page number for paginated result sets.
        page_size: Records per page. Registry-side maximum is
            enforced (see EIDR docs for the current value); exceeding
            it produces a ``result too long`` status code.
        extended_family: Widen the search to the extended family.
            Emitted as the ``extendedFamily`` ATTRIBUTE the schema
            declares on ``queryType`` — see
            :func:`build_graph_traversal` for why the distinction
            between the attribute and a URL parameter matters.

    Returns:
        The ``<Query>...</Query>`` inner fragment.

    Raises:
        ValueError: For non-positive ``page_number`` or ``page_size``.
    """
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")
    expr_escaped = _escape_text(expression)
    attr = ' extendedFamily="true"' if extended_family else ""
    root = f"<ID>{_escape_text(root_id)}</ID>" if root_id else ""
    return (
        f"<Query{attr}>"
        f"{root}"
        f"<Expression>{expr_escaped}</Expression>"
        f"<PageNumber>{page_number}</PageNumber>"
        f"<PageSize>{page_size}</PageSize>"
        "</Query>"
    )


def build_graph_traversal(
    operation: GraphTraversalType,
    eidr_id: str,
    *,
    referent_type_filter: str | None = None,
    structural_type_filter: str | None = None,
    relationship_type_filter: str | None = None,
    extended_family: bool = False,
) -> str:
    """Build the inner XML for a graph-traversal operation.

    Wire shape (from ``api.xsd`` ``findDescendantsType``):

    .. code-block:: xml

        <FindDescendants extendedFamily="true">
          <ID>10.5240/...</ID>
          <ReferentType>Movie</ReferentType>
          <StructuralType>Performance</StructuralType>
          <RelationshipType>isPackagingOf</RelationshipType>
        </FindDescendants>

    The filter elements are omitted when ``None``. Element order
    matches the schema's ``<sequence>`` definition.

    .. warning::
        The filter elements are named ``<ReferentType>`` /
        ``<StructuralType>`` / ``<RelationshipType>`` — **without** a
        ``Filter`` suffix. Through v1.2.0 this function appended one,
        and the registry answered every filtered traversal with
        ``Code 9, syntax error``: "Invalid content was found starting
        with element 'ReferentTypeFilter'". Fixed 2026-09-12 and
        verified live; a filtered ``FindDescendants`` that returned
        nothing usable now returns 3 of 156 descendants.

    .. important::
        ``extended_family`` is the ``extendedFamily`` ATTRIBUTE, not a
        URL query parameter. The registry accepts
        ``?extendedFamily=true`` on the URL and **silently ignores
        it**. Measured on sandbox2 2026-09-12, ``FindDescendants``
        from one series: 156 records with no setting, 156 with the URL
        parameter (the identical ID set), 157 with the attribute. A
        caller who sets it the wrong way gets a plausible answer that
        is quietly missing records, so the SDK only ever emits the
        attribute.

    Only three operations declare the attribute —
    ``FindDescendants``, ``GetLeafDescendants`` and ``GetChildren``.
    The registry rejects it on the rest ("Attribute 'extendedFamily'
    is not allowed to appear in element 'FindAncestors'"), so asking
    for it elsewhere raises :class:`ValueError` rather than making the
    round-trip.

    Args:
        operation: Which graph-traversal variant to invoke.
        eidr_id: The EIDR ID anchoring the traversal.
        referent_type_filter: Optional filter on the records' referent
            type (``Movie``, ``TV``, ``Short``, ``Web``,
            ``Manifestation``, etc.).
        structural_type_filter: Optional filter on structural type
            (``Abstraction``, ``Performance``, ``Digital``,
            ``Interactive``).
        relationship_type_filter: Optional filter on the structural
            relationship connecting records (``isSeasonOf``,
            ``isManifestationOf``, etc.).
        extended_family: Emit ``extendedFamily="true"``. Valid only
            for the three operations in
            :data:`EXTENDED_FAMILY_OPERATIONS`.

    Returns:
        The ``<FindAncestors>...</FindAncestors>`` (or similar) inner
        fragment.

    Raises:
        ValueError: When ``extended_family`` is requested for an
            operation whose schema type does not declare the
            attribute.
    """
    tag = operation.value
    if extended_family and operation not in EXTENDED_FAMILY_OPERATIONS:
        supported = ", ".join(sorted(op.value for op in EXTENDED_FAMILY_OPERATIONS))
        raise ValueError(
            f"extended_family is not available for {tag}; the schema declares "
            f"the extendedFamily attribute only on {supported}, and the registry "
            f"answers Code 9 (syntax error) for the rest"
        )
    attr = ' extendedFamily="true"' if extended_family else ""
    parts = [f"<{tag}{attr}>", f"<ID>{_escape_text(eidr_id)}</ID>"]
    if referent_type_filter is not None:
        parts.append(f"<ReferentType>{_escape_text(referent_type_filter)}</ReferentType>")
    if structural_type_filter is not None:
        parts.append(f"<StructuralType>{_escape_text(structural_type_filter)}</StructuralType>")
    if relationship_type_filter is not None:
        parts.append(
            f"<RelationshipType>{_escape_text(relationship_type_filter)}</RelationshipType>"
        )
    parts.append(f"</{tag}>")
    return "".join(parts)


# ─── Party / Service / Virtual-fields envelopes ─────────────────────────────
#
# Wire-shape note: Party and Service write operations use a wholly
# different envelope from Content writes. Where a Content write
# wraps one or more ``<Operation><Create>...</Create></Operation>``
# entries inside a ``<Request xmlns="...">``, a Party or Service
# write posts the bare wrapper element (``<CreateParty>``, ``<Party>``,
# ``<CreateService>``, ``<Service>``) directly as the request body.
# No outer ``<Request>``, no ``<Operation>``, no batching — these
# endpoints accept a single payload at a time.
#
# Reference: Java SDK ``src/org/eidr/sdk/party/PartyAdmin.java``
# and ``src/org/eidr/sdk/service/ServiceAdmin.java``. The Java
# implementation is the canonical wire-format reference for
# operations not yet sandbox-verified by this SDK.


def build_create_party_body(party_xml: bytes | str) -> str:
    """Wrap a party body in the ``<CreateParty>`` element.

    The body must conform to ``partyCreationType`` (``common.xsd``).
    The :class:`PartyRecord.to_xml` output uses ``<Party>`` as its
    root; this helper renames that root to ``<CreateParty>`` and
    adds the EIDR namespace declaration if absent.

    Args:
        party_xml: Party body XML, either a ``<Party>`` element
            (typical from :meth:`PartyRecord.to_xml`) or already a
            ``<CreateParty>`` element (passed through unchanged).

    Returns:
        The serialized XML payload, ready to POST to
        ``/party/create/`` as the entire request body.
    """
    return _rename_root(party_xml, "CreateParty", _ALLOWED_PARTY_ROOTS)


def build_modify_party_body(party_xml: bytes | str) -> str:
    """Wrap a party body for modification.

    Modification posts use the ``<Party>`` root element directly
    (carrying ``partyResolutionType``, NOT ``partyCreationType`` —
    modifications never include a password). The
    :meth:`PartyRecord.to_xml` output already uses ``<Party>``, so
    this helper is mostly an identity wrapper that asserts the
    expected root and returns the bytes unchanged.

    The asymmetry between create (``<CreateParty>``) and modify
    (``<Party>``) wrappers matches the Java reference SDK — the
    EIDR registry expects exactly these element names at these
    paths. See ``PartyAdmin.modifyPartyFromObj`` in the Java SDK.
    """
    return _rename_root(party_xml, "Party", _ALLOWED_PARTY_ROOTS)


def build_create_service_body(service_xml: bytes | str) -> str:
    """Wrap a service body in the ``<CreateService>`` element.

    The body must conform to ``serviceCreationType``
    (``service.xsd``). Like ``build_create_party_body``, this
    renames the :meth:`ServiceRecord.to_xml` output's root to
    match the wire-format wrapper the registry expects at
    ``/service/create/``.
    """
    return _rename_root(service_xml, "CreateService", _ALLOWED_SERVICE_ROOTS)


def build_modify_service_body(service_xml: bytes | str) -> str:
    """Wrap a service body for modification.

    POSTs to ``/service/modify/`` use ``<Service>`` as the root,
    carrying ``serviceResolutionType``. Symmetry with the Party
    asymmetry described in :func:`build_modify_party_body`.
    """
    return _rename_root(service_xml, "Service", _ALLOWED_SERVICE_ROOTS)


_ALLOWED_PARTY_ROOTS = ("Party", "CreateParty")
_ALLOWED_SERVICE_ROOTS = ("Service", "CreateService")


def _rename_root(
    body_xml: bytes | str,
    target_root: str,
    allowed_existing_roots: tuple[str, ...],
) -> str:
    """Rename the root element of a record body to ``target_root``.

    Used by the four party/service body builders above. Validates
    that the input root is one of the expected names — catches
    the common "passed a ContentRecord by mistake" case at the
    builder boundary instead of at submission time.

    The original namespace and attribute set are preserved;
    children are reparented to the new root element. If the
    input root is already the target name, the body is returned
    unchanged (after a parse-and-reserialize round-trip for
    well-formedness validation).
    """
    if isinstance(body_xml, str):
        body_xml = body_xml.encode("utf-8")
    try:
        root = etree.fromstring(body_xml)
    except etree.XMLSyntaxError as exc:
        raise EIDRClientError(f"Body XML is not well-formed: {exc}") from exc

    root_local = etree.QName(root).localname
    if root_local not in allowed_existing_roots:
        allowed_disp = " / ".join(f"<{n}>" for n in allowed_existing_roots)
        raise EIDRClientError(
            f"Expected body XML root to be one of {allowed_disp}; "
            f"got <{root_local}>. Did you pass the wrong record type?"
        )

    if root_local == target_root:
        # Already in the desired shape; round-trip via tostring for
        # consistent encoding output.
        result_bytes = etree.tostring(root, encoding="unicode")
        assert isinstance(result_bytes, str)
        return result_bytes

    ns = etree.QName(root).namespace
    tag = f"{{{ns}}}{target_root}" if ns else target_root
    new_root = etree.Element(tag, attrib=dict(root.attrib), nsmap=root.nsmap)
    for child in list(root):
        new_root.append(child)

    result = etree.tostring(new_root, encoding="unicode")
    assert isinstance(result, str)
    return result


# ── Status-lookup request builder ────────────────────────────────────────────


def build_status_request(
    *,
    token: str | None = None,
    user_id: str | None = None,
    registrant: str | None = None,
    superparty: bool = False,
    status: str | None = None,
    after: datetime | None = None,
    before: datetime | None = None,
    page_number: int = 1,
    page_size: int = 20,
) -> str:
    """Build the ``<Request>`` body for a status-lookup POST.

    Produces a ``<Request><Operation><StatusRequest>...</StatusRequest></Operation></Request>``
    body. Mirrors the Java SDK's ``StatusLookup.statusLookup`` private
    helper, used by ``statusLookupViaToken``, ``statusLookupViaUser``,
    ``statusLookupViaRegistrant``, and ``statusLookupSuperparty``.
    The returned XML is suitable for posting to ``/status/`` with
    multipart form-field name ``statusrequest``.

    Tag-element-name rules (from Java's ``posttag`` logic):

    - ``token`` → ``<Token>`` (capitalize first letter)
    - ``user_id`` → ``<UserID>`` (special case, NOT ``<User>``)
    - ``registrant`` → ``<Registrant>`` (capitalize first letter)
    - ``superparty=True`` → no inner element (just StatusRequest
      wrapping the page parameters and any filters)

    Date filtering rules:

    - ``after`` alone → ``<After>{after}</After>``
    - ``after`` + ``before`` → ``<From>{after}</From><To>{before}</To>``
    - Neither → no date elements

    Args:
        token: Operation token returned by a previous async write.
            If set, emits ``<Token>...</Token>``.
        user_id: User ID (e.g. ``10.5238/example-user``). If set,
            emits ``<UserID>...</UserID>``.
        registrant: Party ID (e.g. ``10.5237/FFDA-9947``). If set,
            emits ``<Registrant>...</Registrant>``.
        superparty: If true, omits the tag element entirely (the
            registry uses the auth credentials' Superparty status
            to authorize the wider lookup).
        status: Optional status filter — emitted as
            ``<Status>{status}</Status>`` if set.
        after: Optional start of date range. Used alone for an
            "after this date" filter; paired with ``before`` for a
            range.
        before: Optional end of date range. Must be paired with
            ``after`` (a ``before`` without ``after`` is ignored,
            matching Java).
        page_number: Page number (1-indexed). Required.
        page_size: Page size. Required.

    Raises:
        ValueError: If exactly one of ``token`` / ``user_id`` /
            ``registrant`` / ``superparty=True`` is not specified,
            or if ``page_number`` / ``page_size`` are non-positive.
    """
    selectors_set = sum(
        [
            token is not None,
            user_id is not None,
            registrant is not None,
            bool(superparty),
        ]
    )
    if selectors_set != 1:
        raise ValueError(
            "build_status_request requires exactly one of "
            "token / user_id / registrant / superparty=True; got "
            f"token={token!r}, user_id={user_id!r}, "
            f"registrant={registrant!r}, superparty={superparty}"
        )
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")

    parts: list[str] = []
    parts.append(
        '<Request xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    )
    parts.append("<Operation><StatusRequest>")
    if token is not None:
        parts.append(f"<Token>{_xml_escape(token.strip())}</Token>")
    elif user_id is not None:
        parts.append(f"<UserID>{_xml_escape(user_id.strip())}</UserID>")
    elif registrant is not None:
        parts.append(f"<Registrant>{_xml_escape(registrant.strip())}</Registrant>")
    # superparty: no tag element

    if status is not None:
        parts.append(f"<Status>{_xml_escape(status)}</Status>")

    if after is not None:
        if before is None:
            parts.append(f"<After>{_format_dt(after)}</After>")
        else:
            parts.append(f"<From>{_format_dt(after)}</From>")
            parts.append(f"<To>{_format_dt(before)}</To>")

    parts.append(f"<PageNumber>{page_number}</PageNumber>")
    parts.append(f"<PageSize>{page_size}</PageSize>")
    parts.append("</StatusRequest></Operation></Request>")
    return "".join(parts)


def _xml_escape(text: str) -> str:
    """Minimal XML text escape — &, <, > only."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _format_dt(dt: datetime) -> str:
    """Format a datetime as XML Schema ``dateTime``.

    Matches Java's ``XMLGregorianCalendar.normalize().toString()``
    output: ISO 8601 with microseconds and a timezone offset.
    A naïve datetime (no tzinfo) is treated as UTC.
    """
    if dt.tzinfo is None:
        # Naïve → treat as UTC. Java's normalize() produces a
        # 'Z'-suffixed UTC time when the zone is unspecified.
        return dt.isoformat() + "Z"
    # tzinfo present → isoformat handles the offset (e.g. +00:00 or Z-equivalent)
    return dt.isoformat()


# ── Party / Service query builders ───────────────────────────────────────────


def build_find_parties_by_name(
    *,
    party_name: str,
    include_alt_names: bool = True,
    role_filter: str | None = None,
    active_filter: str = "active",
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindPartiesByName>`` XML body.

    Mirrors Java's ``PartyQuery.findPartiesByName`` wire shape. The
    body is suitable for posting to ``/party/query/`` via
    :meth:`Client.party_query`.

    Args:
        party_name: The name (or substring) to match. Required.
        include_alt_names: If true, match alternate names as well as
            display names. Default true (the Java SDK's typical
            usage). Wire format: ``includeAlternateNames="true"`` as
            an XSD attribute on the root ``<FindPartiesByName>``
            element (per ``api.xsd``; the 0.1.0b3 wire-shape fix
            corrected this from the earlier child-element form
            that the registry rejected).
        role_filter: Optional role filter (e.g. ``"registrant"``,
            ``"editor"``). If set, emits ``<RoleFilter>`` element.
        active_filter: ``"active"``, ``"inactive"``, or ``"all"``.
            Default ``"active"`` to match Java SDK behavior (Java
            ``PartyQuery``/``ServiceQuery`` default to ``active`` when
            unset). Pass ``"all"`` to include both active and inactive
            records.
        page_number: 1-indexed page number. Default 1.
        page_size: Page size. Default 20.
        continuation_token: Optional continuation token for stateful
            paging across very large result sets. Mutually exclusive
            with ``page_number`` semantically (the registry uses one
            or the other depending on result-set size).

    Returns:
        Well-formed ``<FindPartiesByName>`` XML string with the EIDR
        namespace declared.
    """
    if not party_name or not party_name.strip():
        raise ValueError("party_name must not be empty")
    if active_filter not in ("active", "inactive", "all"):
        raise ValueError(
            f"active_filter must be 'active', 'inactive', or 'all'; got {active_filter!r}"
        )
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")

    # Per api.xsd: ``includeAlternateNames`` is an XML *attribute* on
    # <FindPartiesByName> (lowercase camelCase), not a child element.
    # 0.1.0b1/b2 emitted it as a child element which the registry
    # rejected with a Code 9 syntax error.
    parts: list[str] = []
    parts.append(
        '<FindPartiesByName xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        f'includeAlternateNames="{"true" if include_alt_names else "false"}">'
    )
    parts.append(f"<PartyName>{_xml_escape(party_name)}</PartyName>")
    if role_filter is not None:
        parts.append(f"<RoleFilter>{_xml_escape(role_filter)}</RoleFilter>")
    parts.append(f"<ActiveFilter>{active_filter}</ActiveFilter>")
    parts.append(f"<PageNumber>{page_number}</PageNumber>")
    parts.append(f"<PageSize>{page_size}</PageSize>")
    if continuation_token is not None:
        parts.append(f"<ContinuationToken>{_xml_escape(continuation_token)}</ContinuationToken>")
    parts.append("</FindPartiesByName>")
    return "".join(parts)


def build_find_parties_from_catalog(
    *,
    party_name: str,
    role_filter: str | None = None,
    active_filter: str = "active",
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindPartiesFromCatalog>`` XML body.

    Mirrors Java's ``PartyQuery.findPartiesFromCatalog``. The catalog
    variant searches against EIDR's curated party catalog rather than
    the open party namespace; useful for finding well-known
    organizations (studios, distributors) by canonical name.

    Same fields as :func:`build_find_parties_by_name` except no
    ``include_alt_names`` (the catalog already normalizes alternate
    names). An EMPTY ``party_name`` means the whole catalogue, exactly as
    :func:`build_find_services_from_catalog` documents and the registry
    accepts (python-tools measured both against sandbox2, 2026-09-10);
    the guard that used to raise here made the two catalog builders
    disagree for no reason.
    """
    if active_filter not in ("active", "inactive", "all"):
        raise ValueError(
            f"active_filter must be 'active', 'inactive', or 'all'; got {active_filter!r}"
        )
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")

    parts: list[str] = []
    parts.append(
        '<FindPartiesFromCatalog xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    )
    parts.append(f"<PartyName>{_xml_escape(party_name)}</PartyName>")
    if role_filter is not None:
        parts.append(f"<RoleFilter>{_xml_escape(role_filter)}</RoleFilter>")
    parts.append(f"<ActiveFilter>{active_filter}</ActiveFilter>")
    parts.append(f"<PageNumber>{page_number}</PageNumber>")
    parts.append(f"<PageSize>{page_size}</PageSize>")
    if continuation_token is not None:
        parts.append(f"<ContinuationToken>{_xml_escape(continuation_token)}</ContinuationToken>")
    parts.append("</FindPartiesFromCatalog>")
    return "".join(parts)


def build_find_parties(
    *,
    expression: str,
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindParties>`` expression-query body.

    Wire shape (``api.xsd`` ``expressionPartyQueryType``)::

        <FindParties xmlns="http://www.eidr.org/schema">
          <Expression>(/Party/PartyName/DisplayName MovieLabs)</Expression>
          <PageNumber>1</PageNumber>
          <PageSize>20</PageSize>
        </FindParties>

    Verified on sandbox2 (2026-09-07): the response is a
    ``<PartyQueryResults>`` root listing ``<PartyID>`` elements (or
    ``<Party>`` records with ``?type=full``).
    """
    return _build_expression_query(
        "FindParties",
        expression=expression,
        page_number=page_number,
        page_size=page_size,
        continuation_token=continuation_token,
    )


def build_find_services(
    *,
    expression: str,
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindServices>`` expression-query body.

    Wire shape (``api.xsd`` ``expressionServiceQueryType``) mirrors
    :func:`build_find_parties`. Verified on sandbox2 (2026-09-07):
    ``(/Service/ServiceName/DisplayName tv)`` returned 2,746 matches
    as a ``<ServiceQueryResults>`` root of full ``<Service>`` records.
    """
    return _build_expression_query(
        "FindServices",
        expression=expression,
        page_number=page_number,
        page_size=page_size,
        continuation_token=continuation_token,
    )


def _build_expression_query(
    root: str,
    *,
    expression: str,
    page_number: int,
    page_size: int,
    continuation_token: str | None,
) -> str:
    if not expression or not expression.strip():
        raise ValueError("expression must not be empty")
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")
    parts = [
        f'<{root} xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">',
        f"<Expression>{_xml_escape(expression)}</Expression>",
        f"<PageNumber>{page_number}</PageNumber>",
        f"<PageSize>{page_size}</PageSize>",
    ]
    if continuation_token is not None:
        parts.append(f"<ContinuationToken>{_xml_escape(continuation_token)}</ContinuationToken>")
    parts.append(f"</{root}>")
    return "".join(parts)


def build_token_cancellation_request(tokens: Sequence[str]) -> str:
    """Build the ``/status/`` body that cancels one or more tokens.

    Wire shape (``api.xsd`` ``tokenCancellationRequestType``; the
    ``<Request><Operation>`` wrapper is required — a bare
    ``<TokenCancellationRequest>`` is rejected, verified on sandbox2
    2026-09-07)::

        <Request xmlns="http://www.eidr.org/schema">
          <Operation>
            <TokenCancellationRequest>
              <Token>1788808825910002744</Token>
            </TokenCancellationRequest>
          </Operation>
        </Request>

    Operation, batch, and user tokens may all be named.

    Raises:
        ValueError: When ``tokens`` is empty or contains an empty token.
    """
    cleaned = [t.strip() for t in tokens]
    if not cleaned or any(not t for t in cleaned):
        raise ValueError(
            f"tokens must be a non-empty sequence of non-empty strings, got {tokens!r}"
        )
    parts = [
        '<Request xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">',
        "<Operation><TokenCancellationRequest>",
    ]
    parts.extend(f"<Token>{_xml_escape(t)}</Token>" for t in cleaned)
    parts.append("</TokenCancellationRequest></Operation></Request>")
    return "".join(parts)


def build_find_services_by_name(
    *,
    service_name: str,
    active_filter: str = "active",
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindServicesByName>`` XML body.

    Mirrors Java's ``ServiceQuery.findServicesByName``. Per
    ``service.xsd``'s ``serviceQueryType``, services don't have a
    role filter or an include-alternate-names attribute (alternate
    names aren't a concept for services — the registry rejects
    ``includeAlternateNames`` on this element with a schema error),
    so this is a leaner shape than the parties variant.
    ``ActiveFilter`` values are lower-case on the wire.

    An empty ``service_name`` is allowed: the registry accepts it and
    returns the whole (filtered) namespace, which is the legacy
    ServiceTool default.
    """
    if active_filter not in ("active", "inactive", "all"):
        raise ValueError(
            f"active_filter must be 'active', 'inactive', or 'all'; got {active_filter!r}"
        )
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")

    parts: list[str] = []
    parts.append(
        '<FindServicesByName xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    )
    parts.append(f"<ServiceName>{_xml_escape(service_name)}</ServiceName>")
    parts.append(f"<ActiveFilter>{active_filter}</ActiveFilter>")
    parts.append(f"<PageNumber>{page_number}</PageNumber>")
    parts.append(f"<PageSize>{page_size}</PageSize>")
    if continuation_token is not None:
        parts.append(f"<ContinuationToken>{_xml_escape(continuation_token)}</ContinuationToken>")
    parts.append("</FindServicesByName>")
    return "".join(parts)


def build_find_services_from_catalog(
    *,
    service_name: str,
    active_filter: str = "active",
    page_number: int = 1,
    page_size: int = 20,
    continuation_token: str | None = None,
) -> str:
    """Build a ``<FindServicesFromCatalog>`` XML body.

    Mirrors Java's ``ServiceQuery.findServicesFromCatalog``. An empty
    ``service_name`` is allowed and means the whole catalog (the
    legacy ServiceTool default; the registry accepts it).
    """
    if active_filter not in ("active", "inactive", "all"):
        raise ValueError(
            f"active_filter must be 'active', 'inactive', or 'all'; got {active_filter!r}"
        )
    if page_number < 1:
        raise ValueError(f"page_number must be >= 1, got {page_number}")
    if page_size < 1:
        raise ValueError(f"page_size must be >= 1, got {page_size}")

    parts: list[str] = []
    parts.append(
        '<FindServicesFromCatalog xmlns="http://www.eidr.org/schema" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    )
    parts.append(f"<ServiceName>{_xml_escape(service_name)}</ServiceName>")
    parts.append(f"<ActiveFilter>{active_filter}</ActiveFilter>")
    parts.append(f"<PageNumber>{page_number}</PageNumber>")
    parts.append(f"<PageSize>{page_size}</PageSize>")
    if continuation_token is not None:
        parts.append(f"<ContinuationToken>{_xml_escape(continuation_token)}</ContinuationToken>")
    parts.append("</FindServicesFromCatalog>")
    return "".join(parts)
