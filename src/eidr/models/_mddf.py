"""Strict MDDF JSON on the record models (see :mod:`eidr.codecs.mddf`).

One mixin gives ``to_mddf_dict``, ``to_mddf_json`` and ``from_mddf_json`` to
the five models whose XML is MDDF: ContentRecord, PartyRecord, ServiceRecord,
AlternateIDList and LinkedAlternateIDList. Not to KernelMetadata (the DOI
Foundation's schema) or UserRecord (not MDDF). The record's own ``to_xml()``
is the input, so its codec dict and its ``to_json()`` shape are untouched.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import TYPE_CHECKING, Any, Self

if TYPE_CHECKING:
    from eidr.codecs.mddf import MddfProfile


class MddfMixin:
    """``to_mddf_dict`` / ``to_mddf_json`` / ``from_mddf_json`` for a model.

    A class sets ``_MDDF_ROOT`` to its one root element's local name, or
    leaves it ``None`` when it has several (ContentRecord: FullMetadata,
    SelfDefinedMetadata, ...), in which case reading the API profile back
    needs ``root=``.
    """

    __slots__ = ()

    _MDDF_ROOT: str | None = None

    def to_xml(self, *, pretty_print: bool = False, xml_declaration: bool = True) -> bytes:
        raise NotImplementedError  # every model defines it

    @classmethod
    def from_xml(cls, source: bytes | str) -> Self:
        raise NotImplementedError  # every model defines it

    def to_mddf_dict(
        self,
        *,
        profile: MddfProfile = "standalone",
        embed: Collection[str] = (),
        strict: bool = False,
    ) -> dict[str, Any]:
        """This record as strict MDDF JSON, a ``dict``.

        Follows the MovieLabs MDDF JSON Encoding Best Practice at
        :data:`eidr.codecs.mddf.SPEC_VERSION`. ``to_json()`` is unchanged
        and is a different shape. Arguments and errors as for
        :func:`eidr.codecs.mddf.xml_to_mddf_dict`.
        """
        from eidr.codecs import mddf

        return mddf.xml_to_mddf_dict(self.to_xml(), profile=profile, embed=embed, strict=strict)

    def to_mddf_json(
        self,
        *,
        profile: MddfProfile = "standalone",
        embed: Collection[str] = (),
        strict: bool = False,
        indent: int | None = 2,
        ensure_ascii: bool = False,
    ) -> str:
        """This record as strict MDDF JSON text.

        ``profile="standalone"`` (default) keeps the root element as the
        top-level key; ``"api"`` is the practice's API profile. See
        :mod:`eidr.codecs.mddf`. Arguments and errors as for
        :func:`eidr.codecs.mddf.xml_to_mddf_json`.
        """
        from eidr.codecs import mddf

        return mddf.xml_to_mddf_json(
            self.to_xml(),
            profile=profile,
            embed=embed,
            strict=strict,
            indent=indent,
            ensure_ascii=ensure_ascii,
        )

    @classmethod
    def from_mddf_json(
        cls,
        source: str | bytes | dict[str, Any],
        *,
        profile: MddfProfile = "standalone",
        root: str | None = None,
        embedded: Collection[str] = (),
    ) -> Self:
        """Read strict MDDF JSON (text, bytes, or a ``dict``) as this model.

        ``root`` is needed only for ``profile="api"``, and only for a model
        with more than one root (ContentRecord: ``"FullMetadata"``,
        ``"SelfDefinedMetadata"``, ...); the others default it.

        The JSON round trip is a fixed point; the record that comes back has
        the same content, but equality with the original is not guaranteed
        (children are written in schema order and edge white space is
        trimmed). See ``STABILITY.md``.

        Raises:
            EIDRCodecError: The JSON is invalid or the converter refuses it.
            EIDRClientError: ``profile="api"`` without ``root`` on a model
                with several roots, or XML whose root this model does not
                accept.
        """
        from eidr.codecs import mddf
        from eidr.errors import EIDRClientError

        if profile == "api" and root is None:
            root = cls._MDDF_ROOT
            if root is None:
                raise EIDRClientError(
                    f"{cls.__name__}.from_mddf_json(profile='api') needs root=, "
                    f"for example root='FullMetadata': the API profile has no root key."
                )
        xml = mddf.mddf_json_to_xml(source, profile=profile, root=root, embedded=embedded)
        return cls.from_xml(xml)
