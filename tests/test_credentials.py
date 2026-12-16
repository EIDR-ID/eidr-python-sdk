"""Tests for ``eidr.credentials``."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path
from typing import Any

import pytest

from eidr.credentials import (
    ENV_AWS_SECRET,
    ENV_CONFIG_FILE,
    ENV_PARTY,
    ENV_PASSWORD,
    ENV_SOURCE,
    ENV_USER,
    Credentials,
)
from eidr.errors import (
    EIDRClientError,
    EIDRCredentialAmbiguityError,
    EIDRCredentialsNotFoundError,
)


@pytest.fixture
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Clear all EIDR-relevant environment variables for each test."""
    for name in (
        ENV_USER,
        ENV_PARTY,
        ENV_PASSWORD,
        ENV_CONFIG_FILE,
        ENV_AWS_SECRET,
        ENV_SOURCE,
        "EIDR_BASE_URL",
        "EIDR_AWS_REGION",
    ):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def _clean_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Redirect ``~`` to a fresh temp dir so default file paths miss."""
    monkeypatch.setenv("HOME", str(tmp_path))
    # Also handle Windows USERPROFILE just in case the test runs there
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    # And reset the working directory so ./.secrets.json and ./eidr.xml miss
    monkeypatch.chdir(tmp_path)
    return tmp_path


# Convenience: combine the two so tests don't have to request both
@pytest.fixture
def _isolated_env(_clean_env: None, _clean_home: Path) -> Path:
    return _clean_home


class _FakeAWS:
    """A stand-in for boto3 and botocore.exceptions; no network, no AWS.

    ``response`` is what ``get_secret_value`` returns; set ``error`` to make
    it raise instead. ``calls`` records (region, secret id) per call.
    """

    def __init__(self) -> None:
        self.response: dict[str, Any] = {}
        self.error: BaseException | None = None
        self.calls: list[tuple[str | None, str]] = []
        exceptions = types.ModuleType("botocore.exceptions")
        for name in ("BotoCoreError", "ClientError", "NoCredentialsError"):
            setattr(exceptions, name, type(name, (Exception,), {}))
        self.exceptions = exceptions
        fake = self

        class _Client:
            def __init__(self, region: str | None) -> None:
                self.region = region

            def get_secret_value(self, *, SecretId: str) -> dict[str, Any]:  # noqa: N803
                fake.calls.append((self.region, SecretId))
                if fake.error is not None:
                    raise fake.error
                return fake.response

        boto3 = types.ModuleType("boto3")
        boto3.client = lambda service, region_name=None: _Client(region_name)  # type: ignore[attr-defined]
        self.boto3 = boto3

    def secret(self, value: object) -> None:
        self.response = {"SecretString": json.dumps(value)}


@pytest.fixture
def fake_aws(monkeypatch: pytest.MonkeyPatch) -> _FakeAWS:
    fake = _FakeAWS()
    botocore = types.ModuleType("botocore")
    botocore.exceptions = fake.exceptions  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "boto3", fake.boto3)
    monkeypatch.setitem(sys.modules, "botocore", botocore)
    monkeypatch.setitem(sys.modules, "botocore.exceptions", fake.exceptions)
    return fake


# ─────────────────────────────────────────────────────────────────────────────
# Default paths are computed when the chain runs (FCR CA-01, CR-04)
# ─────────────────────────────────────────────────────────────────────────────

_HOME_VARS = ("HOME", "USERPROFILE", "HOMEPATH", "HOMEDRIVE")


class TestDefaultPathsAreLazy:
    def test_home_change_after_import_is_honored(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The fixture redirected HOME/USERPROFILE after eidr was imported.
        # With import-time paths this file was invisible (and the
        # developer's real ~/.eidr was searched instead).
        secrets = _isolated_env / ".eidr" / "secrets.json"
        secrets.parent.mkdir()
        secrets.write_text(
            json.dumps({"user_id": "10.5238/u", "party_id": "10.5237/P", "password": "x"})
        )
        creds = Credentials.load()
        assert creds.source == "json"
        assert creds.user_id == "10.5238/u"

    def test_no_home_directory_is_not_an_error(
        self, _clean_env: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for name in _HOME_VARS:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.chdir(tmp_path)
        with pytest.raises(EIDRCredentialsNotFoundError):
            Credentials.load()
        explicit = tmp_path / "s.json"
        explicit.write_text(
            json.dumps({"user_id": "10.5238/u", "party_id": "10.5237/P", "password": "x"})
        )
        assert Credentials.from_json(explicit).source == "json"

    def test_import_succeeds_without_a_home_directory(self, tmp_path: Path) -> None:
        import os
        import subprocess
        import sys

        import eidr

        env = {k: v for k, v in os.environ.items() if k not in _HOME_VARS}
        # Import the tree under test, not whatever else is installed.
        env["PYTHONPATH"] = str(Path(eidr.__file__).resolve().parents[1])
        result = subprocess.run(
            [sys.executable, "-c", "import eidr; print(eidr.__file__)"],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr


# ─────────────────────────────────────────────────────────────────────────────
# Loaders keep to EIDRClientError (FCR CR-07, CM-05)
# ─────────────────────────────────────────────────────────────────────────────


class TestLoaderErrorsAreClientErrors:
    def test_json_path_is_a_directory(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError, match="could not be read"):
            Credentials.from_json(tmp_path)

    def test_xml_path_is_a_directory(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError, match="could not be read"):
            Credentials.from_eidr_xml(tmp_path)

    def test_json_file_not_utf8(self, tmp_path: Path) -> None:
        path = tmp_path / "s.json"
        path.write_bytes(b'{"user_id": "\xff"}')
        with pytest.raises(EIDRClientError, match="could not be read"):
            Credentials.from_json(path)

    @pytest.mark.parametrize("value", [[1, 2], "just a string", 7])
    def test_aws_secret_that_is_not_an_object(self, fake_aws: _FakeAWS, value: object) -> None:
        # It used to escape as AttributeError from data.items().
        fake_aws.secret(value)
        with pytest.raises(EIDRClientError, match="must contain a JSON object"):
            Credentials.from_aws_secret("my-secret", "us-east-1")

    def test_shared_extraction_keeps_each_loaders_wording(
        self, tmp_path: Path, fake_aws: _FakeAWS
    ) -> None:
        path = tmp_path / "s.json"
        path.write_text(json.dumps({"USER": "u"}))
        with pytest.raises(EIDRClientError) as json_err:
            Credentials.from_json(path)
        assert str(json_err.value) == (
            f"JSON credentials file {path} missing required field(s): party_id, password"
        )
        fake_aws.secret({"user": "u", "party": "p"})
        with pytest.raises(EIDRClientError) as aws_err:
            Credentials.from_aws_secret("my-secret")
        assert str(aws_err.value) == "AWS secret 'my-secret' missing required field(s): password"


# ─────────────────────────────────────────────────────────────────────────────
# from_aws_secret and the EIDR_CONFIG_FILE override (FCR CR-06)
# ─────────────────────────────────────────────────────────────────────────────

_GOOD = {"USER_ID": "10.5238/u", "Party": "10.5237/P", "password": "x", "url": "https://h/EIDR"}


class TestFromAwsSecret:
    def test_happy_path(self, _isolated_env: Path, fake_aws: _FakeAWS) -> None:
        fake_aws.secret(_GOOD)
        creds = Credentials.from_aws_secret("my-secret", "eu-west-1")
        assert creds.source == "aws"
        assert (creds.user_id, creds.party_id, creds.password) == ("10.5238/u", "10.5237/P", "x")
        assert creds.base_url == "https://h/EIDR"
        assert fake_aws.calls == [("eu-west-1", "my-secret")]

    def test_name_and_region_from_environment_then_defaults(
        self, _isolated_env: Path, fake_aws: _FakeAWS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_aws.secret(_GOOD)
        Credentials.from_aws_secret()
        monkeypatch.setenv(ENV_AWS_SECRET, "env-secret")
        monkeypatch.setenv("EIDR_AWS_REGION", "ap-south-1")
        Credentials.from_aws_secret()
        assert fake_aws.calls == [
            ("us-west-2", "EIDR_Credentials"),
            ("ap-south-1", "env-secret"),
        ]

    def test_no_secret_string(self, _isolated_env: Path, fake_aws: _FakeAWS) -> None:
        fake_aws.response = {"SecretBinary": b"..."}
        with pytest.raises(EIDRClientError, match="no SecretString"):
            Credentials.from_aws_secret("s")

    def test_secret_not_json(self, _isolated_env: Path, fake_aws: _FakeAWS) -> None:
        fake_aws.response = {"SecretString": "not json"}
        with pytest.raises(EIDRClientError, match="not valid JSON"):
            Credentials.from_aws_secret("s")

    def test_retrieval_failure_is_a_client_error(
        self, _isolated_env: Path, fake_aws: _FakeAWS
    ) -> None:
        fake_aws.error = fake_aws.exceptions.ClientError("AccessDenied")  # type: ignore[attr-defined]
        with pytest.raises(EIDRClientError, match="Unable to retrieve AWS secret 's'"):
            Credentials.from_aws_secret("s", "us-east-1")

    def test_boto3_missing_names_the_extra(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "boto3", None)
        with pytest.raises(EIDRClientError, match=r"eidr\[aws\]"):
            Credentials.from_aws_secret("s")

    def test_load_selects_aws_when_the_secret_is_named(
        self, _isolated_env: Path, fake_aws: _FakeAWS, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        fake_aws.secret(_GOOD)
        monkeypatch.setenv(ENV_AWS_SECRET, "env-secret")
        assert Credentials.load().source == "aws"

    def test_load_skips_aws_without_boto3(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setitem(sys.modules, "boto3", None)
        monkeypatch.setenv(ENV_AWS_SECRET, "env-secret")
        with pytest.raises(EIDRCredentialsNotFoundError):
            Credentials.load()


class TestConfigFileOverride:
    def test_load_reads_eidr_config_file(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = _isolated_env / "elsewhere" / "my-eidr.xml"
        config.parent.mkdir()
        config.write_text(
            "<EIDRConfig><User>10.5238/u</User><Party>10.5237/P</Party>"
            "<Password>x</Password></EIDRConfig>"
        )
        monkeypatch.setenv(ENV_CONFIG_FILE, str(config))
        creds = Credentials.load()
        assert creds.source == "xml"
        assert creds.user_id == "10.5238/u"

    def test_override_to_a_missing_file_is_an_error_not_a_skip(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ENV_CONFIG_FILE, str(_isolated_env / "nope.xml"))
        with pytest.raises(EIDRClientError, match="not found"):
            Credentials.load()


# ─────────────────────────────────────────────────────────────────────────────
# Direct construction
# ─────────────────────────────────────────────────────────────────────────────


class TestDirectConstruction:
    def test_basic_fields(self) -> None:
        c = Credentials(user_id="10.5238/u", party_id="10.5237/AAAA-BBBB", password="secret")
        assert c.user_id == "10.5238/u"
        assert c.party_id == "10.5237/AAAA-BBBB"
        assert c.password == "secret"
        assert c.base_url is None
        assert c.source == "direct"

    def test_password_not_in_repr(self) -> None:
        c = Credentials(user_id="u", party_id="p", password="very-secret-pw")
        assert "very-secret-pw" not in repr(c)
        assert "very-secret-pw" not in str(c)
        assert "<redacted>" in repr(c)

    def test_is_frozen(self) -> None:
        c = Credentials(user_id="u", party_id="p", password="pw")
        with pytest.raises(AttributeError):
            c.password = "new"  # type: ignore[misc]


# ─────────────────────────────────────────────────────────────────────────────
# XML config file
# ─────────────────────────────────────────────────────────────────────────────


class TestFromEidrXml:
    def test_standard_layout(self, tmp_path: Path) -> None:
        xml_path = tmp_path / "eidr.xml"
        xml_path.write_text(
            """<?xml version="1.0"?>
<config>
    <user>10.5238/testuser</user>
    <party>10.5237/AAAA-BBBB</party>
    <password>s3cret</password>
    <url>https://sandbox2.eidr.org/EIDR</url>
</config>
""",
            encoding="utf-8",
        )
        c = Credentials.from_eidr_xml(xml_path)
        assert c.user_id == "10.5238/testuser"
        assert c.party_id == "10.5237/AAAA-BBBB"
        assert c.password == "s3cret"
        assert c.base_url == "https://sandbox2.eidr.org/EIDR"
        assert c.source == "xml"

    def test_alternate_tag_names(self, tmp_path: Path) -> None:
        xml_path = tmp_path / "eidr.xml"
        xml_path.write_text(
            """<?xml version="1.0"?>
<eidr>
    <UserID>10.5238/u</UserID>
    <PartyID>10.5237/AAAA-BBBB</PartyID>
    <Password>pw</Password>
    <RegistryURL>https://example.com</RegistryURL>
</eidr>
""",
            encoding="utf-8",
        )
        c = Credentials.from_eidr_xml(xml_path)
        assert c.user_id == "10.5238/u"
        assert c.base_url == "https://example.com"

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError, match="not found"):
            Credentials.from_eidr_xml(tmp_path / "does-not-exist.xml")

    def test_malformed_xml_raises(self, tmp_path: Path) -> None:
        xml_path = tmp_path / "bad.xml"
        xml_path.write_text("this is not xml<<<", encoding="utf-8")
        with pytest.raises(EIDRClientError, match="not valid XML"):
            Credentials.from_eidr_xml(xml_path)

    def test_missing_required_field_raises(self, tmp_path: Path) -> None:
        xml_path = tmp_path / "incomplete.xml"
        xml_path.write_text(
            "<c><user>u</user><party>p</party></c>",  # no password
            encoding="utf-8",
        )
        with pytest.raises(EIDRClientError, match="password"):
            Credentials.from_eidr_xml(xml_path)

    def test_expands_tilde(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        xml_path = tmp_path / "my.xml"
        xml_path.write_text(
            "<c><user>u</user><party>p</party><password>pw</password></c>",
            encoding="utf-8",
        )
        c = Credentials.from_eidr_xml("~/my.xml")
        assert c.user_id == "u"


# ─────────────────────────────────────────────────────────────────────────────
# JSON file
# ─────────────────────────────────────────────────────────────────────────────


class TestFromJson:
    def test_uppercase_keys(self, tmp_path: Path) -> None:
        p = tmp_path / "secrets.json"
        p.write_text(
            json.dumps(
                {
                    "USER_ID": "10.5238/u",
                    "PARTY_ID": "10.5237/AAAA-BBBB",
                    "PASSWORD": "pw",
                    "BASE_URL": "https://example.com",
                }
            ),
            encoding="utf-8",
        )
        c = Credentials.from_json(p)
        assert c.user_id == "10.5238/u"
        assert c.source == "json"

    def test_lowercase_keys(self, tmp_path: Path) -> None:
        p = tmp_path / "secrets.json"
        p.write_text(
            json.dumps(
                {
                    "user": "u",
                    "party": "p",
                    "password": "pw",
                }
            ),
            encoding="utf-8",
        )
        c = Credentials.from_json(p)
        assert c.user_id == "u"

    def test_utf8_bom_is_accepted(self, tmp_path: Path) -> None:
        # Windows editors such as Notepad can save with a UTF-8 BOM; the
        # file is still valid JSON (python-tools handoff, 2026-12-04).
        p = tmp_path / "secrets.json"
        body = {"eidr": {"USER_ID": "10.5238/u", "PARTY_ID": "10.5237/p", "PASSWORD": "pw"}}
        p.write_bytes(b"\xef\xbb\xbf" + json.dumps(body).encode("utf-8"))
        c = Credentials.from_json(p, key="eidr")
        assert (c.user_id, c.party_id, c.password) == ("10.5238/u", "10.5237/p", "pw")

    def test_missing_file_raises(self, tmp_path: Path) -> None:
        with pytest.raises(EIDRClientError, match="not found"):
            Credentials.from_json(tmp_path / "nope.json")

    def test_not_json_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.json"
        p.write_text("not json", encoding="utf-8")
        with pytest.raises(EIDRClientError, match="not valid JSON"):
            Credentials.from_json(p)

    def test_must_be_object_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "array.json"
        p.write_text("[1, 2, 3]", encoding="utf-8")
        with pytest.raises(EIDRClientError, match="must contain a JSON object"):
            Credentials.from_json(p)

    def test_missing_required_raises(self, tmp_path: Path) -> None:
        p = tmp_path / "incomplete.json"
        p.write_text(json.dumps({"user": "u", "party": "p"}), encoding="utf-8")
        with pytest.raises(EIDRClientError, match="password"):
            Credentials.from_json(p)


# ─────────────────────────────────────────────────────────────────────────────
# Environment variables
# ─────────────────────────────────────────────────────────────────────────────


class TestFromEnv:
    def test_reads_all_env_vars(self, _clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_USER, "10.5238/u")
        monkeypatch.setenv(ENV_PARTY, "10.5237/AAAA-BBBB")
        monkeypatch.setenv(ENV_PASSWORD, "pw")
        monkeypatch.setenv("EIDR_BASE_URL", "https://example.com")

        c = Credentials.from_env()
        assert c.user_id == "10.5238/u"
        assert c.party_id == "10.5237/AAAA-BBBB"
        assert c.password == "pw"
        assert c.base_url == "https://example.com"
        assert c.source == "env"

    def test_base_url_is_optional(self, _clean_env: None, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(ENV_USER, "u")
        monkeypatch.setenv(ENV_PARTY, "p")
        monkeypatch.setenv(ENV_PASSWORD, "pw")
        c = Credentials.from_env()
        assert c.base_url is None

    def test_missing_raises(self, _clean_env: None) -> None:
        with pytest.raises(EIDRClientError, match="not set"):
            Credentials.from_env()


# ─────────────────────────────────────────────────────────────────────────────
# load() — default chain
# ─────────────────────────────────────────────────────────────────────────────


class TestLoadChain:
    def test_no_sources_raises_not_found(self, _isolated_env: Path) -> None:
        with pytest.raises(EIDRCredentialsNotFoundError):
            Credentials.load()

    def test_single_source_env_is_selected(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ENV_USER, "u")
        monkeypatch.setenv(ENV_PARTY, "p")
        monkeypatch.setenv(ENV_PASSWORD, "pw")
        c = Credentials.load()
        assert c.source == "env"

    def test_single_source_json_is_selected(self, _isolated_env: Path) -> None:
        p = _isolated_env / ".secrets.json"
        p.write_text(json.dumps({"user": "u", "party": "p", "password": "pw"}), encoding="utf-8")
        c = Credentials.load()
        assert c.source == "json"

    def test_ambiguous_sources_raises(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Set both env and a JSON file
        monkeypatch.setenv(ENV_USER, "u")
        monkeypatch.setenv(ENV_PARTY, "p")
        monkeypatch.setenv(ENV_PASSWORD, "pw")
        (_isolated_env / ".secrets.json").write_text(
            json.dumps({"user": "u2", "party": "p2", "password": "pw2"}),
            encoding="utf-8",
        )
        with pytest.raises(EIDRCredentialAmbiguityError) as excinfo:
            Credentials.load()
        assert "env" in excinfo.value.sources
        assert "json" in excinfo.value.sources

    def test_explicit_source_wins(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ENV_USER, "u")
        monkeypatch.setenv(ENV_PARTY, "p")
        monkeypatch.setenv(ENV_PASSWORD, "pw")
        (_isolated_env / ".secrets.json").write_text(
            json.dumps({"user": "u2", "party": "p2", "password": "pw2"}),
            encoding="utf-8",
        )
        monkeypatch.setenv(ENV_SOURCE, "env")
        c = Credentials.load()
        assert c.source == "env"
        assert c.user_id == "u"

    def test_invalid_explicit_source_raises(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ENV_SOURCE, "telepathy")
        with pytest.raises(EIDRClientError, match="not a recognized credential source"):
            Credentials.load()

    def test_explicit_source_but_empty_raises_not_found(
        self, _isolated_env: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(ENV_SOURCE, "env")
        # env variables NOT set
        with pytest.raises(EIDRCredentialsNotFoundError):
            Credentials.load()
