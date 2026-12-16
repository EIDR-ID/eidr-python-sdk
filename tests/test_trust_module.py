"""``eidr.trust``: the portfolio's single system-trust injection point."""

from __future__ import annotations

import ssl
import sys
import types

import pytest

from eidr import trust
from eidr.errors import EIDRClientError


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(trust, "_injected", False)
    monkeypatch.setattr(trust, "_fallback_logged", False)


def _fake_truststore(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    fake = types.ModuleType("truststore")
    fake.inject_into_ssl = lambda: calls.append("inject")  # type: ignore[attr-defined]
    fake.SSLContext = ssl.SSLContext  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "truststore", fake)
    return calls


def _no_truststore(monkeypatch: pytest.MonkeyPatch) -> None:
    # A None entry makes `import truststore` raise ImportError.
    monkeypatch.setitem(sys.modules, "truststore", None)


class TestInject:
    def test_injects_once(self, monkeypatch: pytest.MonkeyPatch) -> None:
        calls = _fake_truststore(monkeypatch)
        trust.inject()
        trust.inject()
        assert calls == ["inject"]
        assert trust.is_injected()

    def test_without_truststore_names_the_extra(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _no_truststore(monkeypatch)
        with pytest.raises(EIDRClientError, match=r"eidr\[trust\]"):
            trust.inject()
        assert not trust.is_injected()


class TestAvailabilityAndContext:
    def test_is_available_follows_the_import(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _no_truststore(monkeypatch)
        assert trust.is_available() is False
        _fake_truststore(monkeypatch)
        assert trust.is_available() is True

    def test_context_uses_truststore_when_installed(self) -> None:
        truststore = pytest.importorskip("truststore")
        assert isinstance(trust.ssl_context(), truststore.SSLContext)

    def test_fallback_is_a_verifying_stdlib_context_logged_once(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        _no_truststore(monkeypatch)
        with caplog.at_level("INFO", logger="eidr.trust"):
            ctx = trust.ssl_context()
            trust.ssl_context()
        assert isinstance(ctx, ssl.SSLContext)
        assert ctx.verify_mode == ssl.CERT_REQUIRED
        assert sum("truststore is not installed" in r.message for r in caplog.records) == 1

    def test_needs_no_client_extra(self) -> None:
        # The module must import without httpx: programs use it for
        # their own HTTPS, with or without the SDK client.
        import inspect

        assert "httpx" not in inspect.getsource(trust)
