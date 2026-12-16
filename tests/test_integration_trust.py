"""Live proof of what ``trust="system"`` is for: a TLS-inspected network path.

Marked ``integration``; skipped by default. Anonymous and read-only —
no credentials needed::

    pytest -m integration tests/test_integration_trust.py

This is the only place the claim can be tested. The whole point of
``TransportConfig(trust="system")`` is what a real TLS handshake with
a real registry does, and a mocked transport never opens one.

**What this module used to assert, and why it was wrong.** It claimed
eidr.org serves a leaf-only chain that certifi can never verify, and
pinned "every host sends exactly one certificate". That was measured
on a machine whose antivirus re-signs all TLS: the single certificate
was the inspector's, and github.com and pypi.org showed the identical
thing. With the inspection off (2026-09-20) every EIDR host sends a
complete three-certificate public chain and certifi verifies all five.
Five agreeing hosts were five samples of one confound — **a
measurement of "every X" needs one non-X.** So every lane below that
depends on the network path first asks a CONTROL host which kind of
path it is on, and says so when it skips.

**This module must not run under a process-wide TLS patch.** Every
consumer in the portfolio calls ``truststore.inject_into_ssl()`` at
start-up, and the SDK's own live-test runner does too. Under that
patch certifi would appear to work and the certifi lane below would
pass for the wrong reason, so it detects the patch and skips instead
of reporting a false green.
"""

from __future__ import annotations

import pathlib
import ssl

import httpx
import pytest

from eidr import Client, registries
from eidr.client._http import TransportConfig
from eidr.errors import EIDRTransportError

pytestmark = pytest.mark.integration

GONE_WITH_THE_WIND = "10.5240/FB0D-0A93-CAD6-8E8D-80C2-4"

#: What a failed chain build says, in either library's wording.
_CERT_ERROR = ("certificate", "certificate_verify_failed", "unable to get local issuer")

#: A host that has nothing to do with EIDR and certainly serves a full
#: public chain. If certifi cannot verify THIS, the path is inspected and
#: a certifi failure against eidr.org says nothing about eidr.org.
_CONTROL_HOST = "pypi.org"

_EIDR_HOSTS = [
    "registry1.eidr.org",
    "sandbox1.eidr.org",
    "sandbox2.eidr.org",
    "sandbox2-mirror.eidr.org",
    "resolve.eidr.org",
]


def _ssl_is_patched() -> bool:
    """True when something has replaced the standard SSL context class.

    ``truststore.inject_into_ssl()`` swaps ``ssl.SSLContext`` for its
    own, so a class defined outside the ``ssl`` module is the patch's
    fingerprint.
    """
    return ssl.SSLContext.__module__ != "ssl"


def _skip_if_patched() -> None:
    if _ssl_is_patched():
        pytest.skip(
            "a process-wide TLS patch (truststore.inject_into_ssl) is active, which is "
            "exactly what would make this pass for the wrong reason"
        )


def _is_cert_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return any(fragment in text for fragment in _CERT_ERROR)


class _ControlUnreachableError(Exception):
    """The control host could not be reached, so the path is unclassified.

    Distinct from "inspected": not reaching ``pypi.org`` says nothing
    about TLS at all, and a lane that cannot tell which path it is on
    must skip rather than assert or error.
    """


def _certifi_verifies(host: str) -> bool:
    """Does a context holding certifi's roots ONLY verify ``host``?

    Raises:
        _ControlUnreachableError: For anything that is not a verification
            verdict — no DNS, no route, a timeout, a closed port. Those
            are network conditions, not TLS findings, and letting them
            propagate would turn every gated lane into an ERROR on an
            offline machine instead of a skip.
    """
    import socket

    import certifi

    context = ssl.create_default_context(cafile=certifi.where())
    try:
        with (
            socket.create_connection((host, 443), timeout=20) as raw,
            context.wrap_socket(raw, server_hostname=host),
        ):
            return True
    except ssl.SSLCertVerificationError:
        return False
    except (OSError, ssl.SSLError) as exc:
        # OSError covers socket.gaierror, ConnectionError and timeout.
        raise _ControlUnreachableError(f"{host}: {type(exc).__name__}: {exc}") from exc


def _presented_chain(host: str) -> tuple[int | None, str]:
    """(certificates sent, issuer of the leaf) — read without verifying.

    The count is ``None`` before Python 3.13: ``SSLSocket.get_unverified_chain``
    only exists from 3.13, and older interpreters expose the leaf alone
    (``getpeercert(binary_form=True)``), which cannot say whether an
    intermediate was sent. The integration lane runs 3.12, so without this
    every host failed with AttributeError (CI, 2026-10-12) instead of testing
    anything.
    """
    import socket

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with (
        socket.create_connection((host, 443), timeout=20) as raw,
        context.wrap_socket(raw, server_hostname=host) as tls,
    ):
        chain = getattr(tls, "get_unverified_chain", None)
        if chain is None:
            leaf = tls.getpeercert(binary_form=True)
            return None, (_issuer_of(leaf) if leaf else "")
        sent = chain() or []
    return len(sent), (_issuer_of(sent[0]) if sent else "")


def _issuer_of(der: bytes) -> str:
    """The leaf's issuer, for a skip or failure message only.

    Decoded with the interpreter's own helper so the diagnostic costs no
    extra dependency. That helper is private, so any failure degrades to
    a placeholder: a test must never fail because its MESSAGE could not
    be built.
    """
    import os
    import tempfile

    try:
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as handle:
            handle.write(ssl.DER_cert_to_PEM_cert(der))
        try:
            info = ssl._ssl._test_decode_cert(handle.name)  # type: ignore[attr-defined]
        finally:
            os.unlink(handle.name)
        return ", ".join(f"{k}={v}" for rdn in info.get("issuer", ()) for k, v in rdn)
    except Exception:  # noqa: BLE001 - diagnostic only, see docstring
        return "<issuer not decodable>"


def _path_is_inspected() -> bool:
    """True when certifi cannot verify the CONTROL host either.

    Raises:
        _ControlUnreachableError: When the control host cannot be reached,
            so the question is unanswerable rather than answered "no".
    """
    return not _certifi_verifies(_CONTROL_HOST)


def _classify_path() -> bool:
    """:func:`_path_is_inspected`, but skipping when it cannot be asked."""
    try:
        return _path_is_inspected()
    except _ControlUnreachableError as exc:
        pytest.skip(
            f"cannot classify this network path: the control host is unreachable "
            f"({exc}). Without it a certifi failure against eidr.org would mean "
            f"nothing, which is the mistake this control exists to prevent."
        )


def _skip_if_inspected() -> None:
    if _classify_path():
        try:
            _count, issuer = _presented_chain(_CONTROL_HOST)
        except OSError:  # diagnostic only; the classification already stands
            issuer = "<not re-readable>"
        pytest.skip(
            f"this network path is TLS-inspected: {_CONTROL_HOST} is presented by "
            f"{issuer!r} and certifi cannot verify it. Nothing about eidr.org's own "
            f"chain is observable from here."
        )


def _skip_unless_inspected() -> None:
    if not _classify_path():
        pytest.skip(
            "this network path is not TLS-inspected, so a default client verifies "
            "eidr.org and there is no failure for trust='system' to fix"
        )


class TestSystemTrust:
    def test_behind_inspection_a_default_client_cannot_verify_eidr_org(self) -> None:
        """The failure ``trust="system"`` exists for, where it exists.

        Behind TLS inspection the presented issuer is in the OS store
        and never in certifi, so a default client fails against every
        host. On an uninspected path there is no such failure, and
        this lane skips saying so rather than asserting a registry
        defect that was never there.
        """
        _skip_if_patched()
        _skip_unless_inspected()
        with (
            pytest.raises((EIDRTransportError, httpx.ConnectError)) as excinfo,
            Client(registries.RESOLVE, transport_config=TransportConfig(trust="certifi")) as client,
        ):
            client.resolve_xml(GONE_WITH_THE_WIND)
        assert _is_cert_error(excinfo.value)

    def test_on_an_open_path_a_default_client_verifies_eidr_org(self) -> None:
        """The registry's chain is complete: certifi alone is enough."""
        _skip_if_patched()
        _skip_if_inspected()
        with Client(
            registries.RESOLVE, transport_config=TransportConfig(trust="certifi")
        ) as client:
            assert b"<FullMetadata" in client.resolve_xml(GONE_WITH_THE_WIND)

    def test_system_trust_verifies_eidr_org(self) -> None:
        with Client(registries.RESOLVE, transport_config=TransportConfig(trust="system")) as client:
            body = client.resolve_xml(GONE_WITH_THE_WIND)
        assert b"<FullMetadata" in body

    def test_system_trust_verifies_the_sandbox_too(self) -> None:
        # A different host and certificate: the fix is not specific to
        # the resolve endpoint.
        with Client(
            registries.SANDBOX2, transport_config=TransportConfig(trust="system")
        ) as client:
            body = client.resolve_xml(GONE_WITH_THE_WIND)
        assert b"<FullMetadata" in body

    def test_the_fix_is_scoped_to_one_client(self) -> None:
        """The reason this setting exists rather than a start-up call.

        ``truststore.inject_into_ssl()`` changes TLS verification for
        everything in the interpreter, including libraries that never
        asked for it. This asserts the scoped fix works on its own,
        and that a certifi client beside it is left alone. (Since the
        `trust` extra, a default client uses system trust whenever
        truststore is installed, so the certifi client is explicit.)
        """
        _skip_if_patched()
        # Scoping is only OBSERVABLE where the two settings differ, which
        # is an inspected path; elsewhere both clients simply work.
        _skip_unless_inspected()
        with Client(registries.RESOLVE, transport_config=TransportConfig(trust="system")) as good:
            assert b"<FullMetadata" in good.resolve_xml(GONE_WITH_THE_WIND)
        with (
            pytest.raises((EIDRTransportError, httpx.ConnectError)) as excinfo,
            Client(registries.RESOLVE, transport_config=TransportConfig(trust="certifi")) as plain,
        ):
            plain.resolve_xml(GONE_WITH_THE_WIND)
        assert _is_cert_error(excinfo.value)


class TestWhatTheRegistryServes:
    """eidr.org's own chain, measured only where it can be.

    This class used to be ``TestTheRootCause`` and asserted that every
    host sends exactly ONE certificate. It was pinning the measuring
    machine's antivirus (see the module docstring). What it asserts now
    is the corrected finding, and only on a path the control host shows
    to be uninspected: a complete chain that certifi verifies. If this
    ever fails on an open path, THAT is a registry finding worth
    raising — and it will arrive with its control attached.
    """

    @pytest.mark.parametrize("host", _EIDR_HOSTS)
    def test_every_host_serves_a_chain_certifi_verifies(self, host: str) -> None:
        _skip_if_patched()
        _skip_if_inspected()
        count, issuer = _presented_chain(host)
        # Before 3.13 the chain length is unobservable (see _presented_chain);
        # the certifi verification below is still the decisive check.
        assert count is None or count >= 2, (
            f"{host} sent {count} certificate(s), issued by {issuer!r}, on a path where "
            f"{_CONTROL_HOST} verifies under certifi. A leaf with no intermediate from "
            f"a PUBLIC issuer would be a real registry finding."
        )
        assert _certifi_verifies(host), f"{host}: certifi could not verify; leaf issuer {issuer!r}"


class TestCaBundle:
    def test_a_valid_but_wrong_bundle_rejects_the_registry(self, tmp_path: pathlib.Path) -> None:
        """A ca_bundle is honoured, proved by one that cannot work.

        The bundle holds a real, well-formed CA certificate that is
        simply not eidr.org's issuer (nor any inspecting proxy's), so the failure is a genuine
        chain-building failure at handshake time. A malformed file
        would only prove that OpenSSL rejects nonsense, and would fail
        before a socket was ever opened.

        Skipped under a process-wide TLS patch, like the two lanes
        above and for the same reason: ``inject_into_ssl()`` replaces
        ``ssl.SSLContext``, so ``create_default_context(cafile=...)``
        hands back a truststore context that verifies against the
        platform store and ignores the bundle entirely. The connection
        then succeeds, and the test would be asserting the opposite of
        what it claims to.
        """
        _skip_if_patched()

        import certifi

        marker = "-----END CERTIFICATE-----\n"
        one_ca = pathlib.Path(certifi.where()).read_text(encoding="ascii").split(marker)[0] + marker
        bundle = tmp_path / "one-unrelated-ca.pem"
        bundle.write_text(one_ca, encoding="ascii")

        config = TransportConfig(ca_bundle=bundle, max_retries=0)
        with (
            pytest.raises((EIDRTransportError, httpx.ConnectError)) as excinfo,
            Client(registries.RESOLVE, transport_config=config) as client,
        ):
            client.resolve_xml(GONE_WITH_THE_WIND)
        assert _is_cert_error(excinfo.value)
