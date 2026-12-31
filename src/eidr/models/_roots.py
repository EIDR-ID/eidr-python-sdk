"""The root-element guard shared by the four record models' ``from_xml``.

Without it, a document whose root a model does not recognize parses
into a record whose every accessor answers ``None``. The codec keeps
the document faithfully; the model wrapper simply never finds its
fields, because it is looking for them under a wrapper that is not
there.

BMR-Review hit this on 2026-09-13, routed through eidr-core. They
passed their submission envelope,
``<Message><Operation><FullMetadata>…</Message>``, to
``ContentRecord.from_xml()``. It returned a ``ContentRecord``. Every
field on it was ``None``. Their unit tests against a stub registry
passed, and the failure surfaced only on the wire, where the write path
re-serialized the original ``<Message>`` root and refused it:

    Expected record XML to have root <FullMetadata>,
    <SelfDefinedMetadata>, <ProvenanceMetadata>, or <BaseObjectData>;
    got <Message>

So the SDK was lenient where it should have been strict, and the cost
of the leniency was a silent wrong answer rather than a loud one. All
four record models had the same hole.

**Why refuse rather than unwrap.** BMR-Review offered both: either
``from_xml`` finds the record inside the envelope, or it refuses the
envelope where the write path does. Refusing is the safe half of that
choice, because unwrapping has no single right answer. A batch
submission envelope carries up to 100 ``<Operation>`` elements, so
"find the record inside" would have to pick one silently — replacing a
silent empty record with a silent wrong record, which is worse. A
caller who holds an envelope knows which operation they mean; the SDK
does not.

**Why the check lives in ``from_xml``** and not in ``__init__`` or
``from_codec_dict``: only ``from_xml`` knows the root element name it
just read. A codec dict can legitimately arrive already unwrapped —
that is what the models' ``_root_value`` tolerance is for — and a dict
carries no record of what wrapper it came from.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from lxml import etree

__all__ = ["require_known_root"]


def require_known_root(
    source: bytes | str,
    *,
    model: str,
    accepted: frozenset[str],
) -> etree._Element:
    """Raise unless the document's root is a shape ``model`` can read.

    Returns the parsed root so ``from_xml`` hands it to the codec instead
    of parsing the same bytes a second time. The root has no parent, so
    the codec sees exactly the namespace declarations the bytes carry.

    Args:
        source: The XML about to be parsed.
        model: The model's class name, for the message.
        accepted: The root local names this model can read.

    Returns:
        The document's root element.

    Raises:
        EIDRClientError: For a root this model cannot read, for XML
            that does not parse at all, and for a document carrying a
            DOCTYPE (refused by the SDK's parser policy; re-raised here
            as EIDRClientError so ``from_xml`` keeps one error type).
            The message names the root it got, lists what it accepts,
            and says what to do about an envelope, because that is the
            case that brought this here.
    """
    from lxml import etree

    from eidr.codecs._parser import parse_untrusted
    from eidr.errors import EIDRClientError, EIDRCodecError

    raw = source.encode("utf-8") if isinstance(source, str) else source
    try:
        root = parse_untrusted(raw)
    except etree.XMLSyntaxError as exc:
        raise EIDRClientError(f"{model}.from_xml() received malformed XML: {exc}") from exc
    except EIDRCodecError as exc:
        raise EIDRClientError(f"{model}.from_xml() refused the document: {exc}") from exc

    local = etree.QName(root).localname
    if local in accepted:
        return root
    raise EIDRClientError(
        f"{model}.from_xml() cannot read a <{local}> document. It accepts: "
        f"{', '.join(sorted(accepted))}. If <{local}> is a request or "
        f"response envelope, pass the record element from inside it rather "
        f"than the envelope itself — an envelope is not unwrapped for you, "
        f"because one can carry many records and the SDK cannot know which "
        f"you mean."
    )
