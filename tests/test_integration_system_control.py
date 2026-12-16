"""Live verification of the four system controls against sandbox2.

Marked ``integration``, and opt-in on top of that: set
``EIDR_TEST_SYSTEM_CONTROL=1`` as well as the usual ``EIDR_TEST_*``
Superparty credentials. These switch registry-wide state (read-only
mode refuses every caller's writes while it is on), so they never run
in CI's integration job, and never against production.

Every lane restores what it changed in a ``finally`` and checks the
registry is back as found. First run 2026-11-25.

What this cannot cover: ``force_token_status`` on a token in manual
de-duplication review, the case the Administrators Handbook documents.
sandbox2 had no such token, so the lane checks only the two refusals the
registry gives.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator

import pytest

from eidr import Client, Credentials, registries
from eidr.client import Token
from eidr.errors import EIDRRegistryError
from test_integration_admin import _register, _throwaway_record

pytestmark = pytest.mark.integration


@pytest.fixture
def client() -> Iterator[Client]:
    if os.environ.get("EIDR_TEST_SYSTEM_CONTROL") != "1":
        pytest.skip("set EIDR_TEST_SYSTEM_CONTROL=1 to switch sandbox2's registry-wide state")
    user = os.environ.get("EIDR_TEST_USER_ID")
    party = os.environ.get("EIDR_TEST_PARTY_ID")
    password = os.environ.get("EIDR_TEST_PASSWORD")
    if not (user and party and password):
        pytest.skip("EIDR_TEST_USER_ID / EIDR_TEST_PARTY_ID / EIDR_TEST_PASSWORD not set")
    if not party.lower().endswith("/superparty"):
        pytest.skip("the system controls need Superparty credentials")
    creds = Credentials(user_id=user, party_id=party, password=password)
    with Client(registries.SANDBOX2, creds) as c:
        before = c.system_status()
        if not before.healthy or not before.is_mirroring:
            pytest.skip(f"sandbox2 is not in its normal state; leaving it alone: {before}")
        yield c
        after = c.system_status()
        assert after.healthy and after.is_mirroring, f"sandbox2 left changed: {after}"


def _write_check(c: Client) -> str | None:
    """Register a throwaway record; delete it; return its ID (None if refused)."""
    party = os.environ["EIDR_TEST_PARTY_ID"]
    asset = _register(c, _throwaway_record(party, f"ZZ SDK SYS {time.time_ns()}"))
    c.delete(asset, immediate=True)
    return asset


def test_mirroring_off_and_back_on(client: Client) -> None:
    try:
        off = client.system_mirror(on=False)
        assert not off.is_mirroring
        assert not client.system_status().is_mirroring
    finally:
        on = client.system_mirror(on=True)
    assert on.is_mirroring


def test_read_only_refuses_writes_until_switched_off(client: Client) -> None:
    try:
        on = client.system_readonly(on=True)
        assert on.is_read_only and client.system_status().is_read_only
        with pytest.raises(EIDRRegistryError) as ei:
            _write_check(client)
        assert ei.value.code == 2
        assert ei.value.type == "registry in read-only error"
    finally:
        off = client.system_readonly(on=False)
    assert not off.is_read_only
    assert _write_check(client)


def test_reset_on_a_healthy_registry(client: Client) -> None:
    # The fixture skipped unless the registry was healthy, so there are
    # no exceptions for the reset to discard.
    status = client.system_reset()
    assert status.healthy


def test_force_token_status_refuses_unknown_and_finished_tokens(client: Client) -> None:
    with pytest.raises(EIDRRegistryError) as ei:
        client.force_token_status("1000000000000000001")
    assert ei.value.type == "invalid"

    party = os.environ["EIDR_TEST_PARTY_ID"]
    token = client.register(
        _throwaway_record(party, f"ZZ SDK PEND {time.time_ns()}"), immediate=False, wait_timeout=0
    )
    assert isinstance(token, Token)
    asset: str | None = None
    try:
        token.wait(timeout=180)
        asset = token.result_id()
        assert asset, token.operation_statuses()
        with pytest.raises(EIDRRegistryError) as finished:
            client.force_token_status(token)
        assert finished.value.type == "invalid"
    finally:
        if asset:
            client.delete(asset, immediate=True)
