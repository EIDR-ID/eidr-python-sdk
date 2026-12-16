"""The SDK's one XML parser policy for documents it did not write.

Registry responses, pull-mirror feed bodies, registry-dump files and
caller-supplied record XML all reach lxml through :func:`parse_untrusted`,
so the policy is stated once instead of being whatever the installed
lxml's defaults happen to be.

The policy:

* ``no_network=True`` and ``huge_tree=False``: lxml's current defaults,
  pinned so a future default cannot change them under us.
* ``load_dtd=False`` and ``resolve_entities=False``: nothing in a DTD is
  fetched or expanded while parsing.
* **Any document that carries a DOCTYPE is refused** with
  :class:`~eidr.errors.EIDRCodecError`. ``resolve_entities=False`` alone is
  not enough: lxml does not raise on an entity reference it was told not
  to resolve, it keeps it as an entity node that the codec then skips, so
  the entity's text would vanish without a word. Refusing the DTD closes
  that, because an entity can only be declared inside one. No registry
  response, feed body or dump file carries a DOCTYPE, so nothing the SDK
  legitimately reads is refused.

Why one parser per thread: an ``lxml.etree.XMLParser`` instance must not
be used by two threads at once, and a :class:`~eidr.client.Client` may be
shared across threads, so a single module-level parser would be a race.
"""

from __future__ import annotations

import threading

from lxml import etree

from eidr.errors import EIDRCodecError

__all__ = ["parse_untrusted"]

_local = threading.local()


def _parser() -> etree.XMLParser:
    """This thread's pinned parser, created on first use."""
    parser: etree.XMLParser | None = getattr(_local, "parser", None)
    if parser is None:
        parser = etree.XMLParser(
            no_network=True,
            huge_tree=False,
            load_dtd=False,
            resolve_entities=False,
        )
        _local.parser = parser
    return parser


def parse_untrusted(raw: bytes) -> etree._Element:
    """Parse ``raw`` under the SDK's pinned policy and return the root.

    Args:
        raw: The XML document as bytes.

    Returns:
        The root element.

    Raises:
        lxml.etree.XMLSyntaxError: If ``raw`` is not well-formed. It is
            left to each caller to wrap, so every call site keeps its
            own message (feed, dump file, record) and exception type.
        EIDRCodecError: If the document carries a DOCTYPE (see the
            module docstring for why that is refused).
    """
    root = etree.fromstring(raw, _parser())
    if root.getroottree().docinfo.doctype:
        raise EIDRCodecError(
            "XML documents with a DOCTYPE are refused: the SDK does not "
            "expand DTD entities, and dropping their text silently would "
            "be worse than refusing the document.",
            format="xml",
        )
    return root
