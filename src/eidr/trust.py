"""System trust for TLS: the EIDR portfolio's single injection point.

EIDR's hosts serve a complete public certificate chain that certifi
verifies. What breaks verification is the network in between: antivirus
HTTPS scanning or a corporate proxy re-signs every connection with a root
that lives only in the operating system's trust store, so any client that
verifies against certifi fails against every host, EIDR's included.

``truststore`` fixes that by handing verification to the platform's own
verifier (schannel on Windows, the Security framework on macOS, OpenSSL
with the system store on Linux), which is what a browser on the same
machine does. Install it with the SDK's ``trust`` extra::

    pip install 'eidr[trust]'

With it installed, :class:`eidr.client.TransportConfig` uses system trust
by default (``trust="auto"``), so the SDK's own clients need nothing more.
This module is for the **other** HTTPS a program makes (``requests``,
``urllib``, a SPARQL or Google API client):

* :func:`ssl_context` returns a system-trust ``ssl.SSLContext`` for any
  library that accepts one. Prefer it: it changes nothing else in the
  process.
* :func:`inject` switches the whole process to system trust, once. Use it
  at program start-up for libraries that take no SSL context. It is the
  one place in the portfolio that calls ``truststore.inject_into_ssl()``;
  call this rather than truststore directly.

Nothing here imports ``truststore`` until it is called, and nothing here
needs the ``client`` extra.
"""

from __future__ import annotations

import logging
import ssl

from eidr.errors import EIDRClientError

__all__ = ["inject", "is_available", "is_injected", "ssl_context"]

_logger = logging.getLogger("eidr.trust")
_injected = False


def is_available() -> bool:
    """Whether ``truststore`` is installed, so system trust is available.

    This is what ``TransportConfig(trust="auto")`` checks to choose
    between system trust and certifi.
    """
    try:
        import truststore  # noqa: F401
    except ImportError:
        return False
    return True


def ssl_context() -> ssl.SSLContext:
    """A client ``ssl.SSLContext`` verifying against the system trust store.

    Uses ``truststore`` when it is installed. Without it, falls back to
    :func:`ssl.create_default_context`, which loads the OS root store but
    cannot consult anything the platform verifier would (such as roots
    fetched on demand on Windows), and logs that once at INFO.
    """
    try:
        import truststore
    except ImportError:
        _log_fallback_once()
        return ssl.create_default_context()
    ctx: ssl.SSLContext = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    return ctx


def inject() -> None:
    """Switch every TLS connection this process makes to system trust.

    Calls ``truststore.inject_into_ssl()`` once; later calls do nothing.
    Call it at start-up, before creating any HTTP client, in a program
    whose other libraries take no SSL context. The SDK's own clients do
    not need it.

    Raises:
        EIDRClientError: ``truststore`` is not installed. Install
            ``eidr[trust]``.
    """
    global _injected
    if _injected:
        return
    try:
        import truststore
    except ImportError as exc:
        raise EIDRClientError(
            "eidr.trust.inject() needs the truststore package; install 'eidr[trust]'"
        ) from exc
    truststore.inject_into_ssl()
    _injected = True
    _logger.debug("system trust injected into the ssl module for this process")


def is_injected() -> bool:
    """Whether :func:`inject` has switched this process to system trust."""
    return _injected


_fallback_logged = False


def _log_fallback_once() -> None:
    global _fallback_logged
    if not _fallback_logged:
        _fallback_logged = True
        _logger.info(
            "truststore is not installed; system trust falls back to the standard "
            "library's OS root store (install 'eidr[trust]' for the platform verifier)"
        )
