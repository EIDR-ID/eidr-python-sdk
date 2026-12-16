"""XML/JSON codec layer — file-based mode for the EIDR SDK.

This package converts between EIDR-native XML, a simple Python structure
(the "codec dict"), and JSON. The codec dict mirrors the XML infoset
without importing any EIDR-specific schema knowledge; the typed model
layer in :mod:`eidr.models` composes on top of it.

**What the JSON is, and is not.** It is an infoset-faithful round-trip
encoding that borrows the MovieLabs MDDF JSON Encoding's conventions (the
``_`` attribute prefix and the ``value`` text key) and adds the SDK's own
key and cardinality rules. It is **not** guaranteed to conform to the
MovieLabs MDDF JSON Encoding Best Practice: element keys keep their
namespace prefix (``md:DisplayName``), repeatable elements are decided
from a name-based union over all bundled XSDs (so an element that one
schema repeats is a list everywhere), and ``xsi:nil`` stays an attribute
entry. Use it to move EIDR XML through JSON and back; do not present its
output as practice-conformant MDDF JSON. For that, use
:mod:`eidr.codecs.mddf` (and the records' ``to_mddf_json()``), which
follows the practice.

Two codecs, one data shape
--------------------------

The codec's intermediate representation is a recursively-nested Python
``dict`` with these rules:

* Element tag names are preserved as dict keys.
* Attributes are prefixed with ``_`` (e.g. ``_lang``).
* XML namespace declarations are preserved as ``_xmlns:<prefix>``.
* Element text content with *no* attributes is stored as the scalar value.
* Element text content with attributes is stored under the ``value`` subkey.
* Repeatable elements are stored as lists; see cardinality rules below.

Round-trip guarantees
---------------------

Two distinct output contracts:

* :func:`xml.to_xml` / :func:`json.to_xml` — **infoset-level** round trip.
  Preserves element order, text content, attributes, and namespace
  declarations, but does *not* guarantee byte-for-byte identity across
  re-serialization (whitespace, attribute order, empty-element form may
  differ between round trips). Text is whitespace-trimmed on parse.
* :func:`xml.to_xml_canonical` / :func:`json.to_canonical_string` —
  **byte-stable canonical** output. Uses W3C Canonical XML 2.0 for XML
  and RFC 8785 JCS for JSON. Required for signature workflows
  (XAdES-B-T, JAdES-B-T).

Normal user code uses the infoset-level path. Only call the canonical
variants when preparing a document for cryptographic signing or when
comparing documents for equality across implementations.

Parsing policy
--------------

Every XML document the SDK parses from bytes or text (codec input,
record ``from_xml``, mirror feed bodies, registry-dump files) goes through
one pinned lxml parser: no network access, no huge-tree mode, no DTD
loading or entity expansion, and a document that carries a DOCTYPE is
refused with :class:`~eidr.errors.EIDRCodecError` (``from_xml`` re-raises
it as :class:`~eidr.errors.EIDRClientError`). Registry documents never
carry a DOCTYPE; refusing one is what keeps an entity's text from being
dropped silently.

Cardinality handling
--------------------

Elements with ``maxOccurs > 1`` in the XSD are emitted as lists even when
only one is present. Because this codec is schema-agnostic, cardinality
comes from these sources:

1. **Explicit map** (preferred): pass ``multi_elements=<set>`` of fully
   qualified element names (e.g. ``"{http://www.eidr.org/schema}AltID"``)
   or local names.
2. **Bundled maps**: :data:`eidr.codecs.EIDR_MULTI_QUALIFIED` (keyed by
   namespace and local name) and :data:`eidr.codecs.EIDR_MULTI_LOCAL`
   (local names; :data:`~eidr.codecs.EIDR_MULTI_ELEMENTS` is its older
   alias), harvested from the bundled XSDs. Consulted together with any
   explicit map unless ``use_bundled_hints=False``.
3. **Observed cardinality** (fallback): if neither of the above applies,
   elements that appear ≥2 times at the same level are arrays;
   singletons are scalars, so an *optional-repeatable* element that
   happens to appear once in a given document is emitted as a scalar.
   Emits a :class:`~eidr.codecs.CardinalityHeuristicWarning` to flag this.

Public entry points
-------------------

* :mod:`eidr.codecs.xml` — XML ↔ codec-dict
* :mod:`eidr.codecs.json` — codec-dict ↔ JSON string / JSON dict
* The low-level names (``ATTR_PREFIX``, ``TEXT_KEY``,
  ``observed_cardinality``, the cardinality maps) are re-exported from
  :mod:`eidr.codecs` itself.
"""

from __future__ import annotations

from eidr.codecs._rules import (
    ATTR_PREFIX,
    TEXT_KEY,
    CardinalityHeuristicWarning,
    CardinalityMap,
    CodecDict,
    CodecValue,
    observed_cardinality,
)
from eidr.codecs._schema_hints import (
    EIDR_MULTI_ELEMENTS,
    EIDR_MULTI_LOCAL,
    EIDR_MULTI_QUALIFIED,
)

__all__ = [
    "ATTR_PREFIX",
    "EIDR_MULTI_ELEMENTS",
    "EIDR_MULTI_LOCAL",
    "EIDR_MULTI_QUALIFIED",
    "TEXT_KEY",
    "CardinalityHeuristicWarning",
    "CardinalityMap",
    "CodecDict",
    "CodecValue",
    "observed_cardinality",
]
