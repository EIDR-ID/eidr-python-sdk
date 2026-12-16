"""Live-registry verification of the 1.2.0 surfaces.

Marked ``integration``; skipped by default. Two lanes:

* **Read-only, anonymous, against the public RESOLVE registry** —
  needs no credentials and changes nothing. Run with::

      pytest -m integration tests/test_integration_120.py -k anonymous

* **Writes against SANDBOX2** — batch registration, cancellation, and
  the expression queries. Needs ``EIDR_TEST_USER_ID`` /
  ``EIDR_TEST_PARTY_ID`` / ``EIDR_TEST_PASSWORD`` (the same variables
  ``test_integration_sandbox.py`` uses); skipped otherwise. Every
  record created is deleted again; the run log names any leftover.
  Sandbox IDs are impermanent, so nothing is hard-coded.
"""

from __future__ import annotations

import contextlib
import os
import time

import pytest

from eidr import Client, Credentials, registries
from eidr.client import BatchStatus, ResolutionType, TokenStatus
from eidr.errors import EIDRProtocolError, EIDRRegistryError, EIDRValidationError
from eidr.models.content import ContentRecord
from eidr.models.ids import EIDRID

pytestmark = pytest.mark.integration

# Gone with the Wind — the ID the 2026-09-09 verification used.
GONE_WITH_THE_WIND = "10.5240/FB0D-0A93-CAD6-8E8D-80C2-4"


def _sandbox_credentials() -> Credentials:
    user = os.environ.get("EIDR_TEST_USER_ID")
    party = os.environ.get("EIDR_TEST_PARTY_ID")
    pw = os.environ.get("EIDR_TEST_PASSWORD")
    if not (user and party and pw):
        pytest.skip("EIDR_TEST_USER_ID / EIDR_TEST_PARTY_ID / EIDR_TEST_PASSWORD not set")
    return Credentials(user_id=user, party_id=party, password=pw)


#: Withdrawn 2026-11-24 while the registry replaces its DOI resolution format
#: (``tests/test_doi_kernel_withdrawn.py``). Strict: these XPASS, and fail,
#: the day the guard is deleted, and the mark comes off with it.
DOI_KERNEL_WITHDRAWN = pytest.mark.xfail(
    reason="DOI kernel view withdrawn 2026-11-24; restore with the view",
    strict=True,
)


# ── anonymous, read-only ─────────────────────────────────────────────────────


class TestAnonymousResolutionViews:
    """L1 of the resolution-type handoff: every view spelling is accepted."""

    @pytest.mark.parametrize(
        "view",
        [
            pytest.param(v, marks=DOI_KERNEL_WITHDRAWN) if v is ResolutionType.DOI_KERNEL else v
            for v in ResolutionType
        ],
    )
    def test_every_view_spelling_is_accepted_by_the_live_registry(
        self, view: ResolutionType
    ) -> None:
        with Client(registries.RESOLVE) as client:
            try:
                body = client.resolve_xml(GONE_WITH_THE_WIND, resolution_type=view)
            except EIDRValidationError as exc:
                # Code 3 "invalid request" is exactly the defect 1.2.0 fixes.
                pytest.fail(f"{view.name} ({view.value!r}) rejected: {exc}")
            except EIDRRegistryError as exc:
                if getattr(exc, "code", None) == 1:
                    # Known registry-side fault, confirmed by eidr-core
                    # on 2026-09-12: the registry cannot build the
                    # DOIKernel or LinkedAlternateIDs view over this
                    # record's 147-entry alternate-ID set. Authenticated
                    # callers get Code 1 on production; anonymous ones
                    # (this lane) succeed. Not an SDK defect — the
                    # request is byte-for-byte a hand-built one. Routed
                    # to registry engineering.
                    pytest.skip(f"registry-side fault for this record on {view.name}: {exc}")
                raise
        assert f"<{view.response_root}".encode() in body, view

    def test_typed_views_resolve(self) -> None:
        with Client(registries.RESOLVE) as client:
            for view in (ResolutionType.FULL, ResolutionType.SELF, ResolutionType.SIMPLE):
                record = client.resolve(GONE_WITH_THE_WIND, resolution_type=view)
                assert isinstance(record, ContentRecord), view
                assert str(record.id) == GONE_WITH_THE_WIND

    def test_party_and_service_typed_wrappers(self) -> None:
        with Client(registries.RESOLVE) as client:
            party = client.resolve_party("10.5237/superparty")
            # Since the 2026-09-11 __post_init__ fix the superparty ID survives
            # direct construction, so the typed record carries it.
            assert party.id == EIDRID.parse("10.5237/superparty")
            assert getattr(party, "party_name", None) is not None

    @DOI_KERNEL_WITHDRAWN
    def test_party_doi_kernel_view(self) -> None:
        with Client(registries.RESOLVE) as client:
            kernel = client.resolve_xml("10.5237/superparty", resolution_type="doi")
        assert b"<kernelMetadata" in kernel

    def test_root_service_has_no_parent_and_leaf_has_no_children(self) -> None:
        # python-tools defects 2 and 3 (2026-09-10): codes 18 and 19.
        with Client(registries.RESOLVE) as client:
            assert client.service_parent("10.5239/1575-4C9C") is None  # A & E Network, root
            leaf = client.service_children("10.5239/6C21-2D32")  # A&E (Andes), leaf
        assert leaf.child_ids == [] and leaf.children == []


# ── sandbox2 writes ──────────────────────────────────────────────────────────


def _short(party_id: str, name: str) -> ContentRecord:
    return ContentRecord.from_xml(
        f"""<?xml version="1.0" encoding="UTF-8"?>
<FullMetadata xmlns="http://www.eidr.org/schema"
              xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <BaseObjectData>
    <StructuralType>Abstraction</StructuralType>
    <Mode>AudioVisual</Mode>
    <ReferentType>Short</ReferentType>
    <ResourceName lang="en" titleClass="release">{name}</ResourceName>
    <OriginalLanguage mode="Audio" type="primary">en</OriginalLanguage>
    <AssociatedOrg idType="EIDRPartyID" organizationID="{party_id}" role="producer"/>
    <ReleaseDate>2026</ReleaseDate>
    <CountryOfOrigin>US</CountryOfOrigin>
    <Status>in development</Status>
    <ApproximateLength>PT1M</ApproximateLength>
    <Administrators><Registrant>{party_id}</Registrant></Administrators>
  </BaseObjectData>
</FullMetadata>""".encode()
    )


class TestSandboxBatch:
    def test_register_batch_then_delete_batch(self) -> None:  # L1
        creds = _sandbox_credentials()
        stamp = time.strftime("%Y%m%d%H%M%S")
        created: list[str] = []
        with Client(registries.SANDBOX2, creds) as client:
            batch = client.register_batch(
                [_short(creds.party_id, f"ZZ SDK Batch {stamp} {i}") for i in range(2)],
                operation_tokens=[f"zz-sdk-{stamp}-{i}" for i in range(2)],
            )
            assert batch.status is TokenStatus.PENDING
            batch.wait(timeout=180)
            poll = batch.last_batch
            assert poll is not None and poll.batch_status in (BatchStatus.QUEUED, None)
            results = batch.operation_results()
            assert len(results) == 2
            assert [r.user_token for r in results] == [f"zz-sdk-{stamp}-{i}" for i in range(2)]
            created = [r.id for r in results if r.status is TokenStatus.SUCCESS and r.id]
            try:
                assert len(created) == 2, [(r.status, r.details) for r in results]
                # A user token is looked up like a system token.
                looked_up = client.status_lookup(f"zz-sdk-{stamp}-0")
                assert looked_up.status_code == 0
            finally:
                if created:
                    cleanup = client.delete_batch(created)
                    cleanup.wait(timeout=180)
                    leftovers = [
                        op for op in cleanup.operation_statuses() if op.status_type != "success"
                    ]
                    assert not leftovers, f"LEFTOVER records: {created} -> {leftovers}"

    def test_register_then_cancel(self) -> None:  # L2
        creds = _sandbox_credentials()
        stamp = time.strftime("%Y%m%d%H%M%S")
        with Client(registries.SANDBOX2, creds) as client:
            batch = client.register_batch([_short(creds.party_id, f"ZZ SDK Cancel {stamp}")])
            cancelled = batch.cancel()
            if not cancelled.cancelled:
                pytest.skip("registry reached de-duplication before the cancel landed")
            status = batch.wait(timeout=60)
            assert status is TokenStatus.FAILURE
            (op,) = batch.operation_statuses()
            assert op.status_type == "rejected" and op.details == "cancelled"

    def test_reused_user_token_across_batches(self) -> None:  # L3
        # The proposal expected the registry to reject a second batch that
        # reuses a user token ("invalid batch"). Observed on sandbox2,
        # 2026-09-10: the second batch was ACCEPTED and succeeded. So the
        # SDK does not promise uniqueness across requests (only within one
        # request, which it checks itself); this test records the observed
        # behaviour either way and cleans up whatever was created.
        creds = _sandbox_credentials()
        stamp = time.strftime("%Y%m%d%H%M%S")
        token = f"zz-sdk-dup-{stamp}"
        created: list[str] = []
        with Client(registries.SANDBOX2, creds) as client:
            first = client.register_batch(
                [_short(creds.party_id, f"ZZ SDK Dup {stamp} a")], operation_tokens=[token]
            )
            second = None
            with contextlib.suppress(EIDRProtocolError):  # rejected outright is acceptable
                second = client.register_batch(
                    [_short(creds.party_id, f"ZZ SDK Dup {stamp} b")], operation_tokens=[token]
                )
            try:
                assert first.wait(timeout=180) is not TokenStatus.PENDING
                created += [r.id for r in first.operation_results() if r.id]
                if second is not None:
                    status = second.wait(timeout=180)
                    assert status is not TokenStatus.PENDING
                    if status is TokenStatus.FAILURE:
                        assert second.last_batch is not None
                        assert second.last_batch.batch_status is BatchStatus.INVALID
                    else:
                        created += [r.id for r in second.operation_results() if r.id]
            finally:
                if created:
                    cleanup = client.delete_batch(created)
                    cleanup.wait(timeout=180)
                    leftovers = [
                        op for op in cleanup.operation_statuses() if op.status_type != "success"
                    ]
                    assert not leftovers, f"LEFTOVER records: {created} -> {leftovers}"


class TestSandboxPartyRead:
    def test_contact_info_is_read_from_the_wire(self) -> None:
        # python-tools defect 1 (2026-09-10): the wire form is md:Name /
        # md:PrimaryEmail. Authenticated on purpose: the registry blanks
        # both fields for anonymous callers (observed on resolve.eidr.org,
        # 2026-09-10), and from_codec treats blanks as "no contact".
        creds = _sandbox_credentials()
        with Client(registries.SANDBOX2, creds) as client:
            party = client.resolve_party("10.5237/superparty")
        ci = getattr(party, "contact_info", None)
        assert ci is not None and ci.name and ci.primary_email


class TestSandboxQueries:
    def test_expression_queries(self) -> None:
        creds = _sandbox_credentials()
        with Client(registries.SANDBOX2, creds) as client:
            parties = client.find_parties("(/Party/PartyName/DisplayName MovieLabs)", page_size=5)
            assert parties.total_matches is not None
            services = client.find_services("(/Service/ServiceName/DisplayName tv)", page_size=5)
            assert services.total_matches is not None and services.total_matches > 0
            assert services.service_records
            whole = client.find_services_from_catalog("", page_size=2)
            assert whole.total_matches is not None and whole.total_matches > 0
