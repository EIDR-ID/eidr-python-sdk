"""Live verification of the administrative surface against sandbox2.

Marked ``integration``; skipped by default. Needs
``EIDR_TEST_USER_ID`` / ``EIDR_TEST_PARTY_ID`` / ``EIDR_TEST_PASSWORD``
and, for everything but the read lane, Superparty credentials.

Three lanes, by how much they leave behind:

* **Reads** — nothing is written. Runs whenever credentials are set.
* **ACLs and party roles** — creates a throwaway record or party and
  deletes it in a ``finally``. Runs whenever credentials are set; a
  leftover is an assertion failure, not a silent mess.
* **The user lifecycle** — opt-in with ``EIDR_TEST_USER_WRITES=1``,
  because **the registry has no user-delete operation**: the account it
  creates can only be deactivated, so every run leaves one behind. That
  is the one thing here that cannot be cleaned up, which is exactly why
  it is not on by default.

All of it was run by hand on 2026-09-12 before being written down; the
results are in the commit that added the surface.
"""

from __future__ import annotations

import os
import time

import pytest

from eidr import AclType, Client, Credentials, registries
from eidr.client import Token
from eidr.errors import EIDRError
from eidr.models import UserRecord
from eidr.models.content import ContentRecord
from eidr.models.party import PartyRecord

pytestmark = pytest.mark.integration


def _credentials() -> Credentials:
    user = os.environ.get("EIDR_TEST_USER_ID")
    party = os.environ.get("EIDR_TEST_PARTY_ID")
    password = os.environ.get("EIDR_TEST_PASSWORD")
    if not (user and party and password):
        pytest.skip("EIDR_TEST_USER_ID / EIDR_TEST_PARTY_ID / EIDR_TEST_PASSWORD not set")
    return Credentials(user_id=user, party_id=party, password=password)


def _require_superparty(creds: Credentials) -> None:
    if not creds.party_id.lower().endswith("/superparty"):
        pytest.skip("this lane needs Superparty credentials")


def _throwaway_record(party_id: str, name: str) -> ContentRecord:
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


def _register(client: Client, record: ContentRecord) -> str:
    """Register and return the ID, whichever way the registry answers."""
    result = client.register(record, immediate=True)
    if isinstance(result, Token):
        result.wait(timeout=180)
        new_id = result.result_id()
        assert new_id, f"registration did not yield an ID: {result.operation_statuses()}"
        return new_id
    assert result.id is not None
    return str(result.id)


# ── reads ───────────────────────────────────────────────────────────────────


class TestAdminReads:
    def test_resolve_own_user(self) -> None:
        creds = _credentials()
        with Client(registries.SANDBOX2, creds) as client:
            user = client.resolve_user(creds.user_id)
        assert isinstance(user, UserRecord)
        assert str(user.id) == creds.user_id
        assert user.username == creds.user_id.split("/", 1)[1]
        assert user.parent_party is not None
        assert user.contact_info is not None, "a live user record carries contact details"

    def test_list_users_of_own_party(self) -> None:
        creds = _credentials()
        _require_superparty(creds)
        with Client(registries.SANDBOX2, creds) as client:
            users = client.list_users(creds.party_id)
        assert users, "the caller's own party has at least the caller"
        assert creds.user_id in users
        assert len(users) == len(set(users)), "the SDK de-duplicates the list"

    def test_system_status(self) -> None:
        creds = _credentials()
        _require_superparty(creds)
        with Client(registries.SANDBOX2, creds) as client:
            status = client.system_status()
        assert status.code == 0 and status.action_code == 0
        assert status.latest_transaction and status.latest_transaction > 0
        assert status.emails
        assert status.healthy

    def test_system_sql_returns_csv(self) -> None:
        creds = _credentials()
        _require_superparty(creds)
        with Client(registries.SANDBOX2, creds) as client:
            out = client.system_sql("select count(*) as n from doi")
        lines = out.strip().splitlines()
        assert len(lines) == 2, f"expected a header and one row, got {out!r}"
        assert lines[1].strip().isdigit()

    def test_validate_credentials_answers_rather_than_raising(self) -> None:
        creds = _credentials()
        with Client(registries.SANDBOX2, creds) as client:
            good = client.validate_credentials(creds.party_id, creds.user_id, creds.password)
            bad = client.validate_credentials(creds.party_id, creds.user_id, "definitely-not-it")
        assert good.valid and good.code == 15 and bool(good)
        assert not bad.valid and bad.code in (16, 17) and not bool(bad)


# ── ACLs, with cleanup ──────────────────────────────────────────────────────


class TestAclLifecycle:
    def test_read_add_remove_clear_on_a_throwaway_record(self) -> None:
        creds = _credentials()
        _require_superparty(creds)
        grantee = "10.5237/9DD9-E249"  # MovieLabs; a stable sandbox party
        stamp = time.strftime("%Y%m%d%H%M%S")
        asset: str | None = None
        with Client(registries.SANDBOX2, creds) as client:
            try:
                asset = _register(client, _throwaway_record(creds.party_id, f"ZZ SDK ACL {stamp}"))
                before = client.acl_read(asset, AclType.MODIFY)
                assert creds.party_id in before

                client.acl_add(asset, AclType.MODIFY, grantee)
                assert grantee in client.acl_read(asset, AclType.MODIFY)

                client.acl_remove(asset, AclType.MODIFY, grantee)
                assert grantee not in client.acl_read(asset, AclType.MODIFY)

                client.acl_add(asset, AclType.VIEW, grantee)
                assert grantee in client.acl_read(asset, AclType.VIEW)
                client.acl_clear(asset, AclType.VIEW)
                after_clear = client.acl_read(asset, AclType.VIEW)
                assert grantee not in after_clear
                # The registry keeps its own access; documented on acl_clear.
                assert creds.party_id in after_clear
            finally:
                if asset:
                    client.delete(asset, immediate=True)


# ── party roles, with cleanup ───────────────────────────────────────────────


class TestSetPartyRolesLive:
    def test_set_and_reset_on_a_throwaway_party(self) -> None:
        creds = _credentials()
        _require_superparty(creds)
        stamp = time.strftime("%Y%m%d%H%M%S")
        party_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Party xmlns="http://www.eidr.org/schema"
       xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <PartyName><md:DisplayName>ZZ SDK Roles {stamp}</md:DisplayName></PartyName>
  <ContactInfo><md:Name>SDK Test</md:Name>
    <md:PrimaryEmail>support@eidr.org</md:PrimaryEmail></ContactInfo>
  <Active>true</Active>
  <AllowedRoles>Reader</AllowedRoles>
</Party>""".encode()
        party: str | None = None
        with Client(registries.SANDBOX2, creds) as client:
            try:
                created = client.create_party(
                    PartyRecord.from_xml(party_xml), password="zz-sdk-temp-pw"
                )
                assert isinstance(created, PartyRecord) and created.id is not None
                party = str(created.id)
                assert created.allowed_roles == ["Reader"]

                after = client.set_party_roles(
                    party, ["Registrant", "MetadataAuthority", "AltIDWriter"]
                )
                assert set(after.allowed_roles) == {
                    "Registrant",
                    "MetadataAuthority",
                    "AltIDWriter",
                }

                back = client.set_party_roles(party, ["Reader"])
                assert back.allowed_roles == ["Reader"]
            finally:
                if party:
                    client.delete_party(party)


# ── the user lifecycle, opt-in ──────────────────────────────────────────────


class TestUserLifecycle:
    def test_create_modify_password_deactivate_activate(self) -> None:
        if os.environ.get("EIDR_TEST_USER_WRITES") != "1":
            pytest.skip(
                "creates a user account the registry cannot delete; "
                "set EIDR_TEST_USER_WRITES=1 to run"
            )
        creds = _credentials()
        _require_superparty(creds)
        stamp = time.strftime("%Y%m%d%H%M%S")
        username = f"zz-sdk-{stamp}"
        password = "zz-sdk-temp-pw"
        new = UserRecord.from_xml(
            f"""<?xml version="1.0" encoding="UTF-8"?>
<User xmlns="http://www.eidr.org/schema"
      xmlns:md="http://www.movielabs.com/schema/md/v2.8/md">
  <ParentParty>{creds.party_id}</ParentParty>
  <ContactInfo><md:Name>SDK Probe User</md:Name>
    <md:PrimaryEmail>support@eidr.org</md:PrimaryEmail></ContactInfo>
  <Active>true</Active>
  <Username>{username}</Username>
</User>""".encode()
        )
        user_id: str | None = None
        with Client(registries.SANDBOX2, creds) as client:
            try:
                created = client.create_user(new, password=password)
                user_id = str(created.id)
                # The registry derives the ID from the username.
                assert user_id == f"10.5238/{username}"
                assert created.active is True

                edited = UserRecord.from_xml(created.to_xml())
                root = edited.data["User"]
                assert isinstance(root, dict)
                contact = root["ContactInfo"]
                assert isinstance(contact, dict)
                contact["md:Name"] = "SDK Probe User (modified)"
                client.modify_user(edited)
                reread = client.resolve_user(user_id)
                assert reread.contact_info is not None
                assert reread.contact_info.name == "SDK Probe User (modified)"

                client.change_user_password(user_id, password + "2")
                assert client.validate_credentials(creds.party_id, user_id, password + "2").valid

                client.deactivate_user(user_id)
                assert client.resolve_user(user_id).active is False
                client.activate_user(user_id)
                assert client.resolve_user(user_id).active is True
            finally:
                if user_id:
                    # The only retirement the registry offers.
                    try:
                        client.deactivate_user(user_id)
                    except EIDRError as exc:  # pragma: no cover - reported, not swallowed
                        pytest.fail(f"could not deactivate {user_id}: {exc}")
