"""TLS trust configuration: ``trust="system"`` and ``ca_bundle``.

The problem these settle: behind TLS inspection (antivirus HTTPS
scanning, a corporate proxy) every connection is re-signed by a root
that lives in the OS trust store and never in certifi, so a default
client fails with ``CERTIFICATE_VERIFY_FAILED: unable to get local
issuer certificate``. First measured against ``resolve.eidr.org`` and
``sandbox2.eidr.org`` on 2026-09-12 and misread as the registry not
serving its intermediate chain; corrected 2026-09-20, when the same
single re-signed certificate was found on github.com and pypi.org and,
with the inspection off, certifi verified every EIDR host. Every
consumer in the portfolio had been calling
``truststore.inject_into_ssl()`` at start-up, which patches TLS for
the whole process; ``trust="system"`` is that fix scoped to one
client.

The live proof is in ``tests/test_integration_trust.py``, the only
place it can be proved. Everything here is offline: that the settings
resolve to the right ``verify=`` value, and that a contradictory
combination is refused at construction rather than silently ignored.
"""

from __future__ import annotations

import pathlib
import ssl

import pytest

from eidr.client._http import TransportConfig, resolve_verify


def _real_pem(count: int = 2) -> str:
    """The first ``count`` certificates out of certifi's bundle.

    Real PEM, so a context actually loads it and ``get_ca_certs()``
    can be counted — which is what shows the file was read rather than
    quietly ignored. An invented certificate would only prove that
    OpenSSL rejects nonsense.
    """
    import certifi

    marker = "-----END CERTIFICATE-----\n"
    text = pathlib.Path(certifi.where()).read_text(encoding="ascii")
    parts = text.split(marker)
    return marker.join(parts[:count]) + marker


class TestResolveVerify:
    def test_default_is_auto(self) -> None:
        assert TransportConfig().trust == "auto"

    def test_auto_is_certifi_without_truststore(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from eidr import trust

        monkeypatch.setattr(trust, "is_available", lambda: False)
        assert resolve_verify(TransportConfig()) is True

    def test_auto_is_system_trust_with_truststore(self) -> None:
        truststore = pytest.importorskip("truststore")
        assert isinstance(resolve_verify(TransportConfig()), truststore.SSLContext)

    def test_explicit_certifi_opts_out_even_with_truststore(self) -> None:
        assert resolve_verify(TransportConfig(trust="certifi")) is True

    def test_ca_bundle_takes_precedence_over_auto(self, tmp_path: pathlib.Path) -> None:
        bundle = tmp_path / "corporate.pem"
        bundle.write_text(_real_pem(1), encoding="ascii")
        verify = resolve_verify(TransportConfig(ca_bundle=bundle))
        assert isinstance(verify, ssl.SSLContext)
        assert len(verify.get_ca_certs()) == 1

    def test_verify_off_disables_everything(self) -> None:
        assert resolve_verify(TransportConfig(verify_tls=False)) is False

    def test_system_trust_gives_an_ssl_context(self) -> None:
        assert isinstance(resolve_verify(TransportConfig(trust="system")), ssl.SSLContext)

    def test_ca_bundle_is_loaded_into_a_context(self, tmp_path: pathlib.Path) -> None:
        # httpx deprecated verify=<str>, so the bundle is read into a
        # context rather than handed over as a path. Counting the
        # loaded certificates is what shows the file was read.
        bundle = tmp_path / "corporate.pem"
        bundle.write_text(_real_pem(2), encoding="ascii")
        verify = resolve_verify(TransportConfig(ca_bundle=bundle))
        assert isinstance(verify, ssl.SSLContext)
        assert len(verify.get_ca_certs()) == 2

    def test_ca_bundle_directory_uses_the_hashed_dir_form(self, tmp_path: pathlib.Path) -> None:
        # An empty hashed directory trusts nothing, which is the
        # observable difference from the default context.
        verify = resolve_verify(TransportConfig(ca_bundle=tmp_path))
        assert isinstance(verify, ssl.SSLContext)
        assert verify.get_ca_certs() == []

    def test_a_malformed_bundle_is_rejected_rather_than_ignored(
        self, tmp_path: pathlib.Path
    ) -> None:
        bundle = tmp_path / "broken.pem"
        bundle.write_text("-----BEGIN CERTIFICATE-----\nnot base64\n", encoding="ascii")
        with pytest.raises(ssl.SSLError):
            resolve_verify(TransportConfig(ca_bundle=bundle))

    def test_system_trust_prefers_truststore_when_installed(self) -> None:
        # truststore delegates to the platform's own verifier, which is
        # what trust="system" means; the stdlib context is the fallback.
        truststore = pytest.importorskip("truststore")
        verify = resolve_verify(TransportConfig(trust="system"))
        assert isinstance(verify, truststore.SSLContext)

    def test_stdlib_fallback_when_truststore_is_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import builtins

        real_import = builtins.__import__

        def no_truststore(name: str, *args: object, **kwargs: object) -> object:
            if name == "truststore":
                raise ImportError("no truststore")
            return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(builtins, "__import__", no_truststore)
        verify = resolve_verify(TransportConfig(trust="system"))
        assert type(verify) is ssl.SSLContext


class TestContradictionsAreRefused:
    """Each of these means the caller believes something untrue about
    verification, and a TLS setting that fails quietly is the worst
    kind — so they raise at construction, not at the first request."""

    def test_unknown_trust_value(self) -> None:
        with pytest.raises(ValueError, match="trust must be"):
            TransportConfig(trust="sytsem")  # type: ignore[arg-type]

    def test_ca_bundle_with_system_trust(self, tmp_path: pathlib.Path) -> None:
        bundle = tmp_path / "corporate.pem"
        bundle.write_text(_real_pem(1), encoding="ascii")
        with pytest.raises(ValueError, match="mutually exclusive"):
            TransportConfig(trust="system", ca_bundle=bundle)

    def test_verify_off_with_system_trust(self) -> None:
        with pytest.raises(ValueError, match="verify_tls=False"):
            TransportConfig(verify_tls=False, trust="system")

    def test_verify_off_with_ca_bundle(self, tmp_path: pathlib.Path) -> None:
        bundle = tmp_path / "corporate.pem"
        bundle.write_text(_real_pem(1), encoding="ascii")
        with pytest.raises(ValueError, match="verify_tls=False"):
            TransportConfig(verify_tls=False, ca_bundle=bundle)

    def test_missing_ca_bundle_fails_at_construction(self, tmp_path: pathlib.Path) -> None:
        with pytest.raises(ValueError, match="does not exist"):
            TransportConfig(ca_bundle=tmp_path / "not-there.pem")

    def test_verify_off_alone_is_still_allowed(self) -> None:
        # Disabling verification deliberately remains possible; only
        # the contradictory combinations are refused.
        assert TransportConfig(verify_tls=False).verify_tls is False

    def test_the_default_config_is_unaffected(self) -> None:
        config = TransportConfig()
        assert config.trust == "auto"
        assert config.ca_bundle is None
        assert config.verify_tls is True


class TestBothTransportsUseIt:
    def test_sync_and_async_read_the_same_helper(self) -> None:
        # The two transports must not drift on TLS. Asserted by
        # source inspection rather than by opening sockets.
        import inspect

        from eidr.client import _async_http, _http

        assert "resolve_verify(self._config)" in inspect.getsource(_http._Transport.__init__)
        assert "resolve_verify(self._config)" in inspect.getsource(
            _async_http._AsyncTransport.__init__
        )
