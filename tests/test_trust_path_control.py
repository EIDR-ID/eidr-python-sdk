"""The control-host gate in the live trust module, exercised offline.

``tests/test_integration_trust.py`` decides what to assert by asking a
CONTROL host (``pypi.org``) whether the network path is TLS-inspected.
That gate is the fix for the mistake that made this correction
necessary: five EIDR hosts agreed with each other and were five samples
of one confound, because nothing non-EIDR was ever measured.

**Why this module exists.** eidr-core, who wrote the gate, declared one
honest limit when handing it over: the two inspected-path lanes could
not be run green, because the operator had switched the inspection off
by then, so *the gate itself has been exercised in one direction only*.
These tests close that. They cannot prove what happens against a real
inspecting proxy — only an inspected path can, and this one is not —
but they prove the gate **routes** correctly in both directions, which
is the part that is pure logic and needs no network at all.

Nothing here opens a socket. ``_certifi_verifies`` is substituted, so
each test states the network condition it is describing.
"""

from __future__ import annotations

import socket
import ssl
from collections.abc import Iterator

import pytest

import test_integration_trust as live


@pytest.fixture
def path(monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, object]]:
    """Substitute the control probe; the dict records what was asked."""
    state: dict[str, object] = {"asked": [], "verdict": True, "raise": None}

    def fake(host: str) -> bool:
        asked = state["asked"]
        assert isinstance(asked, list)
        asked.append(host)
        if state["raise"] is not None:
            raise live._ControlUnreachableError(str(state["raise"]))
        return bool(state["verdict"])

    monkeypatch.setattr(live, "_certifi_verifies", fake)
    yield state


class TestClassification:
    def test_an_open_path_is_not_inspected(self, path: dict[str, object]) -> None:
        path["verdict"] = True  # certifi verifies the control host
        assert live._path_is_inspected() is False
        assert path["asked"] == [live._CONTROL_HOST]

    def test_a_path_where_the_control_fails_is_inspected(self, path: dict[str, object]) -> None:
        path["verdict"] = False
        assert live._path_is_inspected() is True

    def test_the_control_host_is_not_an_eidr_host(self) -> None:
        # The whole point. A control drawn from the population under
        # test is not a control.
        assert live._CONTROL_HOST not in live._EIDR_HOSTS
        assert not live._CONTROL_HOST.endswith("eidr.org")


class TestTheGateRoutesBothWays:
    """The direction eidr-core could not exercise, and the one they could."""

    def test_open_path_runs_the_registry_lanes_and_skips_the_inspection_lanes(
        self, path: dict[str, object]
    ) -> None:
        path["verdict"] = True
        # Lanes that assert the registry's own chain must RUN here.
        live._skip_if_inspected()
        # Lanes that assert an inspection failure must SKIP here.
        with pytest.raises(pytest.skip.Exception, match="not TLS-inspected"):
            live._skip_unless_inspected()

    def test_inspected_path_runs_the_inspection_lanes_and_skips_the_registry_lanes(
        self, path: dict[str, object], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The direction that could not be run live once the AV was off.

        With the control host failing under certifi, the gate must do
        the opposite of the case above: run the lanes that assert a
        default client fails, and skip the lanes that would otherwise
        read the inspector's certificate as the registry's — which is
        exactly what the superseded `test_every_host_sends_only_the_leaf`
        did.
        """
        path["verdict"] = False
        monkeypatch.setattr(live, "_presented_chain", lambda host: (1, "CN=Some Proxy Root"))

        # Lanes that assert an inspection failure must RUN here.
        live._skip_unless_inspected()
        # Lanes that would misread the inspector's cert must SKIP here.
        with pytest.raises(pytest.skip.Exception, match="TLS-inspected"):
            live._skip_if_inspected()

    def test_the_inspected_skip_names_the_issuer_it_found(
        self, path: dict[str, object], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # An inspected path must be visible in the output rather than
        # invisible in a pass. That is what makes the confound findable
        # next time instead of silently shaping the result.
        path["verdict"] = False
        monkeypatch.setattr(live, "_presented_chain", lambda host: (1, "O=Norton Web/Mail Shield"))
        with pytest.raises(pytest.skip.Exception, match="Norton Web/Mail Shield"):
            live._skip_if_inspected()

    def test_a_diagnostic_failure_does_not_break_the_skip(
        self, path: dict[str, object], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The classification already stands; re-reading the chain is
        # only for the message, so losing it must not turn a skip into
        # an error.
        path["verdict"] = False

        def boom(host: str) -> tuple[int, str]:
            raise OSError("connection reset while re-reading for the message")

        monkeypatch.setattr(live, "_presented_chain", boom)
        with pytest.raises(pytest.skip.Exception, match="TLS-inspected"):
            live._skip_if_inspected()


class TestAnUnreachableControlIsNotAnAnswer:
    """Offline is not "uninspected", and must not be read as one."""

    def test_it_skips_rather_than_erroring(self, path: dict[str, object]) -> None:
        path["raise"] = "pypi.org: gaierror: getaddrinfo failed"
        with pytest.raises(pytest.skip.Exception, match="cannot classify"):
            live._skip_if_inspected()
        with pytest.raises(pytest.skip.Exception, match="cannot classify"):
            live._skip_unless_inspected()

    def test_the_skip_says_why_the_control_matters(self, path: dict[str, object]) -> None:
        path["raise"] = "pypi.org: TimeoutError: timed out"
        with pytest.raises(pytest.skip.Exception, match="would mean nothing"):
            live._skip_if_inspected()

    @pytest.mark.parametrize(
        "error",
        [
            socket.gaierror("getaddrinfo failed"),
            ConnectionRefusedError("refused"),
            TimeoutError("timed out"),
            ssl.SSLError("handshake failure"),
        ],
    )
    def test_every_network_condition_becomes_unreachable_not_a_verdict(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        """A network condition is not a TLS finding.

        Letting any of these propagate would turn every gated lane into
        an ERROR on an offline machine, which reports a problem with the
        SDK where there is only a problem with the network.
        """

        def refuse(*args: object, **kwargs: object) -> object:
            raise error

        monkeypatch.setattr(socket, "create_connection", refuse)
        with pytest.raises(live._ControlUnreachableError):
            live._certifi_verifies("pypi.org")

    def test_a_verification_failure_is_still_a_verdict(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The one exception that MUST NOT become "unreachable": it is
        # the answer the control exists to give.
        def refuse(*args: object, **kwargs: object) -> object:
            raise ssl.SSLCertVerificationError("unable to get local issuer certificate")

        monkeypatch.setattr(socket, "create_connection", refuse)
        assert live._certifi_verifies("pypi.org") is False


class TestTheSupersededAssertionIsGone:
    def test_no_lane_pins_a_certificate_count_of_one(self) -> None:
        """The assertion that measured the operator's antivirus.

        `test_every_host_sends_only_the_leaf` asserted `len(sent) == 1`
        for every EIDR host. It passed only while the inspection was on,
        and would have failed the moment it was switched off — pinning a
        machine's configuration as though it were a property of the
        registry.
        """
        import inspect

        source = inspect.getsource(live)
        assert "test_every_host_sends_only_the_leaf" not in source
        assert "sends only the leaf" not in source

    def test_the_replacement_asserts_a_chain_instead(self) -> None:
        import inspect

        source = inspect.getsource(live.TestWhatTheRegistryServes)
        assert "count >= 2" in source
        assert "_skip_if_inspected()" in source
