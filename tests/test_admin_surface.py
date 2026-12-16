"""The administrative surface: users, ACLs, party roles, system reads.

Placement was ruled on 2026-09-12 (python-tools accepted the SDK's
recommendation, eidr-core concurred): one public distribution, gated by
``enforce_superparty_gate`` exactly as the Party writes are.

Every response body below was captured from sandbox2 — the probe run of
2026-09-07 for the user, ACL and system endpoints, and 2026-09-12 for
``system/view`` and ``system/sql``; names and contact details are
placeholders. Which methods are gated is asserted here, because gating
one that ordinary accounts use would break them and is invisible
without a test.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import httpx
import pytest

from eidr.client import AclType, AsyncClient, Client, CredentialValidation, SystemStatus
from eidr.client._http import TransportConfig
from eidr.credentials import Credentials
from eidr.errors import EIDRProtocolError, EIDRRegistryError, EIDRSDKPolicyError
from eidr.models import UserRecord
from eidr.registries import Registry

REGISTRY = Registry(name="T", url="https://t.example/EIDR", writable=True, description="t")
SUPER = Credentials(user_id="10.5238/su", party_id="10.5237/superparty", password="p")
ORDINARY = Credentials(user_id="10.5238/u", party_id="10.5237/9DD9-E249", password="p")

Handler = Callable[[httpx.Request], httpx.Response]

NS = 'xmlns="http://www.eidr.org/schema" xmlns:md="http://www.movielabs.com/schema/md/v2.8/md"'

# ── captured bodies ─────────────────────────────────────────────────────────

USER = (
    '<?xml version="1.0" ?>'
    f"<User {NS}>"
    "<ID>10.5238/example-user</ID>"
    "<ParentParty>10.5237/superparty</ParentParty>"
    "<ContactInfo><md:Name>Pat Example</md:Name>"
    "<md:PrimaryEmail>pat@user.example</md:PrimaryEmail></ContactInfo>"
    "<Active>true</Active>"
    "<Username>example-user</Username>"
    "</User>"
)
USER_CREATED = USER.replace("example-user", "zz-probe-1").replace(
    "10.5237/superparty</ParentParty>", "10.5237/805A-BE88</ParentParty>"
)
USER_ID_LIST = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<UserIDList xmlns="http://www.eidr.org/schema">'
    "<UserID>10.5238/example-user-1</UserID>"
    "<UserID>10.5238/example-superuser</UserID>"
    "<UserID>10.5238/example-user-2</UserID>"
    "</UserIDList>"
)
ADMIN_OK = (
    '<?xml version="1.0" ?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>0</Code><Type>success</Type></AdminResponse>"
)
ADMIN_OK_CREATED = (
    '<?xml version="1.0" ?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>0</Code><Type>success</Type>"
    "<Details>10.5238/zz-probe-1</Details></AdminResponse>"
)
BAD_USER = (
    '<?xml version="1.0" ?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>14</Code><Type>bad user</Type>"
    "<Details>10.5238/zz-probe-nobody</Details></AdminResponse>"
)
CRED_ALL_VALID = (
    '<?xml version="1.0" ?>'
    '<AdminResponse xmlns="http://www.eidr.org/schema">'
    "<Code>15</Code><Type>all valid</Type></AdminResponse>"
)
CRED_WRONG_GROUP = CRED_ALL_VALID.replace(
    "<Code>15</Code><Type>all valid</Type>", "<Code>16</Code><Type>wrong group</Type>"
)
CRED_INVALID = CRED_ALL_VALID.replace(
    "<Code>15</Code><Type>all valid</Type>", "<Code>17</Code><Type>invalid</Type>"
)
# The registry really does repeat an entry after adding a party twice.
PARTY_ID_LIST_WITH_DUPLICATE = (
    '<?xml version="1.0" ?>'
    '<PartyIDList xmlns="http://www.eidr.org/schema">'
    "<PartyID>10.5237/superparty</PartyID>"
    "<PartyID>10.5237/superparty</PartyID>"
    "<PartyID>10.5237/805A-BE88</PartyID>"
    "</PartyIDList>"
)
SYSTEM_STATUS = (
    '<?xml version="1.0" ?>'
    '<SystemStatus xmlns="http://www.eidr.org/schema">'
    '<Code code="0">OK</Code>'
    '<Action code="0">Processing</Action>'
    "<LatestTransaction>32924419</LatestTransaction>"
    "<Exceptions/>"
    "<Emails><Email>support@eidr.org</Email></Emails>"
    "</SystemStatus>"
)
PARTY = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    f"<Party {NS}>"
    "<ID>10.5237/9DD9-E249</ID>"
    "<PartyName><md:DisplayName>MovieLabs</md:DisplayName></PartyName>"
    "<ContactInfo><md:Name>Jo Example</md:Name>"
    "<md:PrimaryEmail>jo@party.example</md:PrimaryEmail></ContactInfo>"
    "<Active>true</Active>"
    "<AllowedRoles>Registrant</AllowedRoles>"
    "<AllowedRoles>Reader</AllowedRoles>"
    "</Party>"
)


def make_client(handler: Handler, *, creds: Credentials = SUPER, gate: bool = True) -> Client:
    return Client(
        REGISTRY,
        creds,
        enforce_superparty_gate=gate,
        transport_config=TransportConfig(
            max_retries=0, httpx_transport=httpx.MockTransport(handler)
        ),
    )


def make_async_client(handler: Handler, *, creds: Credentials = SUPER) -> AsyncClient:
    return AsyncClient(
        REGISTRY,
        creds,
        transport_config=TransportConfig(
            max_retries=0, async_httpx_transport=httpx.MockTransport(handler)
        ),
    )


def route(**bodies: str) -> tuple[Handler, list[httpx.Request]]:
    """A handler that answers by URL fragment, recording every request."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        for fragment, body in bodies.items():
            if fragment.replace("__", "/") in str(request.url):
                return httpx.Response(200, text=body)
        raise AssertionError(f"unrouted request: {request.method} {request.url}")

    return handler, seen


# ── users ───────────────────────────────────────────────────────────────────


class TestUserRegistry:
    def test_resolve_user_returns_a_typed_record(self) -> None:
        handler, seen = route(user__resolve=USER)
        with make_client(handler) as client:
            user = client.resolve_user("10.5238/example-user")
        assert isinstance(user, UserRecord)
        assert user.username == "example-user"
        assert str(user.parent_party) == "10.5237/superparty"
        assert user.contact_info is not None and user.contact_info.name == "Pat Example"
        assert seen[0].url.params["type"] == "full"

    def test_resolve_user_rejects_a_non_user_id_before_any_request(self) -> None:
        handler, seen = route(user__resolve=USER)
        with make_client(handler) as client, pytest.raises(ValueError, match=r"10\.5238/"):
            client.resolve_user("10.5237/superparty")
        assert seen == []

    def test_unknown_user_raises_with_the_registrys_code(self) -> None:
        handler, _ = route(user__resolve=BAD_USER)
        with make_client(handler) as client, pytest.raises(EIDRRegistryError) as ei:
            client.resolve_user("10.5238/zz-probe-nobody")
        assert getattr(ei.value, "code", None) == 14

    def test_list_users(self) -> None:
        handler, seen = route(user__get=USER_ID_LIST)
        with make_client(handler) as client:
            users = client.list_users("10.5237/superparty")
        assert users == [
            "10.5238/example-user-1",
            "10.5238/example-superuser",
            "10.5238/example-user-2",
        ]
        assert seen[0].url.params["partyID"] == "10.5237/superparty"

    def test_create_user_sends_the_schema_body_and_resolves_the_new_id(self) -> None:
        handler, seen = route(user__create=ADMIN_OK_CREATED, user__resolve=USER_CREATED)
        record = UserRecord.from_xml(USER_CREATED.encode())
        with make_client(handler) as client:
            created = client.create_user(record, password="initial-pw")
        body = seen[0].content.decode("utf-8")
        assert "name=user" in body  # the multipart form field
        assert "<CreateUser " in body
        assert (
            "<ID>" not in body.split("<CreateUser ", 1)[1].split(">", 1)[1].split("<ContactInfo")[0]
        )
        assert "<Password>initial-pw</Password></CreateUser>" in body
        assert isinstance(created, UserRecord)
        assert created.username == "zz-probe-1"

    def test_create_user_refuses_a_password_the_schema_would(self) -> None:
        handler, seen = route(user__create=ADMIN_OK_CREATED)
        record = UserRecord.from_xml(USER.encode())
        with make_client(handler) as client:
            with pytest.raises(ValueError, match="6 to 32"):
                client.create_user(record, password="short")
            with pytest.raises(ValueError, match="non-empty"):
                client.create_user(record, password="")
        assert seen == []

    def test_modify_user_requires_an_id_and_posts_a_user_body(self) -> None:
        handler, seen = route(user__modify=ADMIN_OK)
        with make_client(handler) as client:
            with pytest.raises(ValueError, match=r"record\.id"):
                client.modify_user(UserRecord.from_codec_dict({"User": {"Username": "x"}}))
            assert client.modify_user(UserRecord.from_xml(USER.encode())) is None
        body = seen[0].content.decode("utf-8")
        assert "name=user" in body
        assert "<User " in body and "<ID>10.5238/example-user</ID>" in body

    def test_reparent_activate_deactivate_and_password(self) -> None:
        handler, seen = route(user__=ADMIN_OK)
        with make_client(handler) as client:
            client.reparent_user("10.5238/zz-probe-1", "10.5237/805A-BE88")
            client.activate_user("10.5238/zz-probe-1")
            client.deactivate_user("10.5238/zz-probe-1")
            client.change_user_password("10.5238/zz-probe-1", "new-password")
        assert seen[0].url.params["partyID"] == "10.5237/805A-BE88"
        assert seen[1].url.path.endswith("/user/activate/10.5238/zz-probe-1")
        assert seen[2].url.path.endswith("/user/deactivate/10.5238/zz-probe-1")
        assert seen[3].url.params["password"] == "new-password"

    def test_a_registry_rejection_of_a_user_write_raises(self) -> None:
        handler, _ = route(user__=BAD_USER)
        with make_client(handler) as client, pytest.raises(EIDRRegistryError):
            client.activate_user("10.5238/zz-probe-nobody")


class TestCredentialValidation:
    @pytest.mark.parametrize(
        ("body", "valid", "code"),
        [(CRED_ALL_VALID, True, 15), (CRED_WRONG_GROUP, False, 16), (CRED_INVALID, False, 17)],
        ids=["all-valid", "wrong-group", "invalid"],
    )
    def test_the_three_answers_are_answers_not_exceptions(
        self, body: str, valid: bool, code: int
    ) -> None:
        handler, seen = route(credentials__validate=body)
        with make_client(handler) as client:
            result = client.validate_credentials("10.5237/superparty", "10.5238/su", "the-password")
        assert isinstance(result, CredentialValidation)
        assert result.valid is valid and bool(result) is valid
        assert result.code == code
        assert seen[0].url.params["password"] == "the-password"

    def test_a_real_failure_still_raises(self) -> None:
        body = (
            '<AdminResponse xmlns="http://www.eidr.org/schema">'
            "<Code>4</Code><Type>authentication error</Type></AdminResponse>"
        )
        handler, _ = route(credentials__validate=body)
        with make_client(handler) as client, pytest.raises(EIDRProtocolError):
            client.validate_credentials("10.5237/superparty", "10.5238/su", "x")


# ── ACLs ────────────────────────────────────────────────────────────────────


class TestAccessControlLists:
    def test_acl_read_deduplicates_while_keeping_order(self) -> None:
        handler, seen = route(permissions__read=PARTY_ID_LIST_WITH_DUPLICATE)
        with make_client(handler) as client:
            parties = client.acl_read("10.5240/0000-02ED-1DCE-6AAF-99F7-M", AclType.MODIFY)
        assert parties == ["10.5237/superparty", "10.5237/805A-BE88"]
        assert seen[0].url.params["aclType"] == "Modify"

    def test_every_schema_acl_type_is_accepted(self) -> None:
        handler, seen = route(permissions__read=PARTY_ID_LIST_WITH_DUPLICATE)
        with make_client(handler) as client:
            for acl in AclType:
                client.acl_read("10.5240/0000-02ED-1DCE-6AAF-99F7-M", acl)
        assert [r.url.params["aclType"] for r in seen] == [a.value for a in AclType]
        assert len(seen) == 7

    def test_a_plain_string_acl_type_works_and_a_wrong_one_does_not(self) -> None:
        handler, seen = route(permissions__read=PARTY_ID_LIST_WITH_DUPLICATE)
        with make_client(handler) as client:
            client.acl_read("10.5240/x", "ReadACL")
            with pytest.raises(ValueError, match="not a valid AclType"):
                client.acl_read("10.5240/x", "NotAnAcl")
        assert seen[0].url.params["aclType"] == "ReadACL"

    def test_add_remove_and_clear(self) -> None:
        handler, seen = route(permissions__=ADMIN_OK)
        with make_client(handler) as client:
            client.acl_add("10.5240/x", AclType.MODIFY, "10.5237/805A-BE88")
            client.acl_remove("10.5240/x", AclType.MODIFY, "10.5237/805A-BE88")
            client.acl_clear("10.5240/x", AclType.MODIFY)
        assert seen[0].url.path.endswith("/permissions/add/10.5240/x")
        assert seen[0].url.params["partyID"] == "10.5237/805A-BE88"
        assert seen[1].url.path.endswith("/permissions/remove/10.5240/x")
        assert seen[2].url.path.endswith("/permissions/clear/10.5240/x")
        assert "partyID" not in seen[2].url.params


# ── party roles ─────────────────────────────────────────────────────────────


class TestSetPartyRoles:
    def test_resolve_edit_modify_and_re_resolve(self) -> None:
        posted: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                posted.append(request.content.decode("utf-8"))
                return httpx.Response(200, text=ADMIN_OK)
            return httpx.Response(200, text=PARTY)

        with make_client(handler) as client:
            result = client.set_party_roles(
                "10.5237/9DD9-E249", ["Registrant", "MetadataAuthority"]
            )
        assert len(posted) == 1
        assert "<AllowedRoles>Registrant</AllowedRoles>" in posted[0]
        assert "<AllowedRoles>MetadataAuthority</AllowedRoles>" in posted[0]
        assert "<AllowedRoles>Reader</AllowedRoles>" not in posted[0]
        assert result.allowed_roles == ["Registrant", "Reader"]  # the re-resolved record

    def test_a_role_outside_the_vocabulary_is_refused_before_sending(self) -> None:
        posted: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.method == "POST":
                posted.append(request.content.decode("utf-8"))
                return httpx.Response(200, text=ADMIN_OK)
            return httpx.Response(200, text=PARTY)

        from eidr.errors import EIDRValidationError

        with make_client(handler) as client, pytest.raises(EIDRValidationError):
            client.set_party_roles("10.5237/9DD9-E249", ["Registrant", "Wizard"])
        assert posted == [], "nothing may be submitted once validation fails"


# ── system ──────────────────────────────────────────────────────────────────


class TestSystem:
    def test_system_status(self) -> None:
        handler, _ = route(system__view=SYSTEM_STATUS)
        with make_client(handler) as client:
            status = client.system_status()
        assert isinstance(status, SystemStatus)
        assert status.code == 0 and status.status == "OK"
        assert status.action_code == 0 and status.action == "Processing"
        assert status.latest_transaction == 32924419
        assert status.exceptions == []
        assert status.emails == ["support@eidr.org"]
        assert status.healthy is True

    def test_an_unhealthy_registry_is_not_healthy(self) -> None:
        body = SYSTEM_STATUS.replace(
            "<Exceptions/>", "<Exceptions><Exception>dedupe backlog</Exception></Exceptions>"
        ).replace('<Code code="0">OK</Code>', '<Code code="2">Degraded</Code>')
        handler, _ = route(system__view=body)
        with make_client(handler) as client:
            status = client.system_status()
        assert status.code == 2 and status.status == "Degraded"
        assert status.exceptions == ["dedupe backlog"]
        assert status.healthy is False

    def test_system_sql_returns_the_csv_verbatim(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            assert "/system/sql/select%20count" in str(request.url)
            return httpx.Response(200, text="N\n63204\n")

        with make_client(handler) as client:
            out = client.system_sql("select count(*) as n from doi")
        assert out == "N\n63204\n"

    def test_system_sql_refuses_an_empty_statement(self) -> None:
        handler, seen = route(system__sql="N\n1\n")
        with make_client(handler) as client, pytest.raises(ValueError, match="non-empty"):
            client.system_sql("   ")
        assert seen == []


# ── the gate ────────────────────────────────────────────────────────────────

GATED: list[tuple[str, tuple[object, ...]]] = [
    ("list_users", ("10.5237/9DD9-E249",)),
    ("create_user", (UserRecord.from_xml(USER.encode()), "a-password")),
    ("modify_user", (UserRecord.from_xml(USER.encode()),)),
    ("reparent_user", ("10.5238/zz", "10.5237/9DD9-E249")),
    ("activate_user", ("10.5238/zz",)),
    ("deactivate_user", ("10.5238/zz",)),
    ("acl_add", ("10.5240/x", AclType.MODIFY, "10.5237/9DD9-E249")),
    ("acl_remove", ("10.5240/x", AclType.MODIFY, "10.5237/9DD9-E249")),
    ("acl_clear", ("10.5240/x", AclType.MODIFY)),
    ("set_party_roles", ("10.5237/9DD9-E249", ["Registrant"])),
    ("system_status", ()),
    ("system_sql", ("select 1 from doi",)),
    ("system_reset", ()),
    ("system_mirror", ()),
    ("system_readonly", ()),
    ("force_token_status", ("1795650099061000138",)),
]

#: Deliberately NOT gated, each for a reason in the evidence.
UNGATED: list[tuple[str, tuple[object, ...], str]] = [
    ("resolve_user", ("10.5238/example-user",), "user__resolve"),
    ("change_user_password", ("10.5238/zz", "new-password"), "user__password"),
    ("validate_credentials", ("10.5237/9DD9-E249", "10.5238/u", "pw"), "credentials__validate"),
    ("acl_read", ("10.5240/x", AclType.MODIFY), "permissions__read"),
]

# Keyword-only arguments of the gated methods (FCR AM-09: `on`).
GATED_KWARGS: dict[str, dict[str, object]] = {
    "system_mirror": {"on": False},
    "system_readonly": {"on": True},
}


class TestTheSuperpartyGate:
    @pytest.mark.parametrize(("method", "args"), GATED, ids=[g[0] for g in GATED])
    def test_gated_methods_refuse_an_ordinary_party_before_any_request(
        self, method: str, args: tuple[object, ...]
    ) -> None:
        handler, seen = route(anything=ADMIN_OK)
        with (
            make_client(handler, creds=ORDINARY) as client,
            pytest.raises(EIDRSDKPolicyError) as ei,
        ):
            getattr(client, method)(*args, **GATED_KWARGS.get(method, {}))
        assert ei.value.policy == "superparty_required"
        assert ei.value.operation == method
        assert seen == [], f"{method} must not reach the registry when the gate refuses"

    @pytest.mark.parametrize(("method", "args", "fragment"), UNGATED, ids=[u[0] for u in UNGATED])
    def test_ungated_methods_work_for_an_ordinary_party(
        self, method: str, args: tuple[object, ...], fragment: str
    ) -> None:
        """Ordinary accounts use these, so the SDK must not refuse them.

        Nothing would notice a gate here: the failure is a call that
        never happens.
        """
        bodies = {
            "user__resolve": USER,
            "user__password": ADMIN_OK,
            "credentials__validate": CRED_ALL_VALID,
            "permissions__read": PARTY_ID_LIST_WITH_DUPLICATE,
        }
        handler, seen = route(**{fragment: bodies[fragment]})
        with make_client(handler, creds=ORDINARY) as client:
            getattr(client, method)(*args)
        assert len(seen) == 1

    def test_disabling_the_gate_lets_an_ordinary_party_through(self) -> None:
        handler, seen = route(system__view=SYSTEM_STATUS)
        with make_client(handler, creds=ORDINARY, gate=False) as client:
            assert client.system_status().healthy is True
        assert len(seen) == 1

    def test_every_gated_name_is_registered_for_the_error_message(self) -> None:
        from eidr.client._shared import SUPERPARTY_GATED_OPERATIONS

        for name, _ in GATED:
            assert name in SUPERPARTY_GATED_OPERATIONS, name
        for name, _, _ in UNGATED:
            assert name not in SUPERPARTY_GATED_OPERATIONS, name


# ── async parity ────────────────────────────────────────────────────────────


class TestAsyncMirror:
    def test_the_async_client_serves_the_same_calls(self) -> None:
        handler, seen = route(
            user__resolve=USER,
            user__get=USER_ID_LIST,
            permissions__read=PARTY_ID_LIST_WITH_DUPLICATE,
            system__view=SYSTEM_STATUS,
            credentials__validate=CRED_ALL_VALID,
        )

        async def run() -> tuple[object, ...]:
            async with make_async_client(handler) as client:
                return (
                    await client.resolve_user("10.5238/example-user"),
                    await client.list_users("10.5237/superparty"),
                    await client.acl_read("10.5240/x", AclType.VIEW),
                    await client.system_status(),
                    await client.validate_credentials("10.5237/superparty", "10.5238/su", "p"),
                )

        user, users, acl, status, cred = asyncio.run(run())
        assert isinstance(user, UserRecord) and user.username == "example-user"
        assert len(users) == 3
        assert acl == ["10.5237/superparty", "10.5237/805A-BE88"]
        assert isinstance(status, SystemStatus) and status.healthy
        assert isinstance(cred, CredentialValidation) and cred.valid
        assert len(seen) == 5

    def test_the_async_gate_refuses_the_same_methods(self) -> None:
        handler, seen = route(anything=ADMIN_OK)

        async def run() -> None:
            async with make_async_client(handler, creds=ORDINARY) as client:
                await client.system_status()

        with pytest.raises(EIDRSDKPolicyError):
            asyncio.run(run())
        assert seen == []
