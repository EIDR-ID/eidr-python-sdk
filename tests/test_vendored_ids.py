"""The 2026-09-11 adoption of eidr-core's ID rules through the vendored
``eidr._core.ids`` (vendor.toml; eidr-core specs/vendoring.md).

What is pinned:
* the SDK's check character IS eidr-core's, on every vector the SDK has;
* the SDK's own guards (length, hex) survive the delegation;
* the user-ID pattern is the schema's (3-32 chars of [0-9a-zA-Z_#.-()]),
  which changes five edge cases the old ID-Format pattern got wrong;
* direct construction of the superparty ID works (only parse() did);
* the vendored package imports with no eidr_core anywhere.
"""

from __future__ import annotations

import dataclasses
import subprocess
import sys
from pathlib import Path

import pytest

from eidr import EIDRID, IDCategory
from eidr.errors import EIDRIDFormatError
from eidr.models._checkchar import compute_check_char

FIXTURE = Path(__file__).parent / "fixtures" / "random_ids.txt"


def test_check_character_is_eidr_cores_on_every_sdk_vector():
    from eidr._core.ids import check_character

    assert FIXTURE.is_file(), "the 229-ID sample is committed; it must not be skipped over"
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    ids = [ln.strip() for ln in lines if ln.strip().startswith("10.5240/")]
    assert len(ids) >= 200
    for doi in ids:
        suffix = doi.split("/", 1)[1]
        core, given = suffix.rsplit("-", 1)
        hex20 = core.replace("-", "")
        assert compute_check_char(hex20) == check_character(hex20) == given.upper(), doi


def test_the_sdk_guards_survive_the_delegation():
    with pytest.raises(ValueError, match="exactly 20 hex digits"):
        compute_check_char("7791853")
    with pytest.raises(ValueError, match="non-hex"):
        compute_check_char("Z" * 20)


@pytest.mark.parametrize(
    "suffix,ok",
    [
        ("someuser", True),
        ("testuser", True),
        ("a.b-c_(d)#1", True),
        ("abc", True),
        ("ab", False),  # under 3
        ("x" * 32, True),
        ("x" * 33, False),  # over 32
        ("has space", False),
        ("slash/inside", False),
    ],
)
def test_user_ids_follow_the_schema_pattern(suffix, ok):
    if ok:
        assert EIDRID.parse(f"10.5238/{suffix}").suffix == suffix
    else:
        with pytest.raises(EIDRIDFormatError):
            EIDRID.parse(f"10.5238/{suffix}")


def test_superparty_survives_direct_construction_and_replace():
    """Until 2026-09-11 __post_init__ upper-cased every suffix, so the one
    party record the registry operator owns could only be built by parse()."""
    direct = EIDRID(prefix="10.5237", suffix="superparty", category=IDCategory.PARTY)
    assert str(direct) == "10.5237/superparty"
    parsed = EIDRID.parse("10.5237/SUPERPARTY")
    assert parsed == direct
    assert dataclasses.replace(parsed) == direct
    with pytest.raises(EIDRIDFormatError):
        EIDRID(prefix="10.5239", suffix="superparty", category=IDCategory.SERVICE)


def test_party_catalog_accepts_an_empty_name_like_its_service_sibling():
    from eidr.client._operations import (
        build_find_parties_from_catalog,
        build_find_services_from_catalog,
    )

    p = build_find_parties_from_catalog(party_name="")
    s = build_find_services_from_catalog(service_name="")
    assert p is not None and s is not None


def test_vendored_package_imports_with_no_eidr_core_present():
    src = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys\n"
        "sys.modules['eidr_core'] = None\n"
        f"sys.path.insert(0, {src!r})\n"
        "from eidr._core.ids import is_valid_eidr_id, USER_ID_RE\n"
        "from eidr._core import _version\n"
        "assert is_valid_eidr_id('10.5240/7791-8534-2C23-9030-8610-5')\n"
        "assert len(_version.__commit__) == 40\n"
        "print('ok')\n"
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0 and r.stdout.strip() == "ok", r.stderr


# ── 2026-10-02: every suffix rule comes from eidr_core.ids ──────────────────
#
# eidr-core's dictionary audit found that models/ids.py kept its own
# Content, Party and Service suffix patterns beside the vendored ones, and
# that the two disagree on one input: EIDRID.parse accepts
# 10.5237/SUPERPARTY, eidr_core.ids.is_valid_party_id rejects it.
#
# Ruled 2026-10-02 (python-sdk, on measurement): both are right, because
# they answer different questions. is_valid_party_id asks whether a string
# is schema-valid AS WRITTEN -- partyDOIType's pattern is the literal
# lower-case, and XSD patterns are case-sensitive. EIDRID.parse asks which
# party a string identifies, and the registry answers that the same way:
# /party/resolve/ accepts superparty, SUPERPARTY and SuperParty and returns
# <ID>10.5237/superparty</ID> for all three (sandbox2 and resolve.eidr.org).
#
# What makes the two consistent is the property pinned below: whatever the
# SDK EMITS is schema-valid by eidr-core's rule. Lenient in, valid out.


from eidr._core import ids as core  # noqa: E402

_SUPERPARTY_SPELLINGS = ["superparty", "SUPERPARTY", "SuperParty", "sUpErPaRtY"]


@pytest.mark.parametrize("spelling", _SUPERPARTY_SPELLINGS)
def test_any_spelling_of_superparty_parses_to_the_canonical_form(spelling: str) -> None:
    parsed = EIDRID.parse(f"10.5237/{spelling}")
    assert parsed.category is IDCategory.PARTY
    assert parsed.suffix == "superparty"
    assert str(parsed) == "10.5237/superparty"


@pytest.mark.parametrize("spelling", _SUPERPARTY_SPELLINGS)
def test_the_canonical_form_is_what_eidr_core_accepts(spelling: str) -> None:
    """The reconciling property: the SDK never emits what eidr-core refuses."""
    assert core.is_valid_party_id(str(EIDRID.parse(f"10.5237/{spelling}")))


def test_eidr_core_still_refuses_the_upper_case_spelling_as_written() -> None:
    """Pinned so the two answers stay distinguishable, not merged.

    If eidr-core ever loosens this, the SDK loses nothing -- but the
    docstring on SUPERPARTY_SUFFIX would be describing a difference that no
    longer exists, and this is where that becomes visible.
    """
    assert core.is_valid_party_id("10.5237/superparty")
    assert not core.is_valid_party_id("10.5237/SUPERPARTY")


@pytest.mark.parametrize(
    ("raw", "validator"),
    [
        ("10.5237/89c3-1b75", core.is_valid_party_id),
        ("10.5237/89C3-1B75", core.is_valid_party_id),
        ("10.5239/1575-4c9c", core.is_valid_service_id),
        ("10.5238/jsmith", core.is_valid_user_id),
        ("10.5238/Has#Hash(1)", core.is_valid_user_id),
        ("10.5238/ABCD-1234", core.is_valid_user_id),
    ],
)
def test_every_canonical_form_passes_the_vendored_validator(raw: str, validator: object) -> None:
    assert callable(validator)
    assert validator(str(EIDRID.parse(raw)))


@pytest.mark.parametrize(
    "raw",
    [
        "10.5237/superparty2",  # superparty is a whole literal, not a prefix
        "10.5239/superparty",  # and only a Party may be the superparty
        "10.5237/GGGG-0000",  # not hex
        "10.5237/89C3-1B7",  # wrong length
        "10.5238/ab",  # userDOIType minimum is 3
        "10.5238/" + "x" * 33,  # and maximum 32
        "10.5238/with space",
        "10.5240/F6C3-8904-A094-7EBC-9B5B",  # no check character
    ],
)
def test_what_eidr_core_refuses_the_sdk_refuses_too(raw: str) -> None:
    """The leniency is case only. Anything else invalid stays invalid."""
    with pytest.raises(EIDRIDFormatError):
        EIDRID.parse(raw)


def test_the_suffix_rules_are_composed_from_the_vendored_module() -> None:
    """No local copy of a shared rule survives.

    Asserted on the compiled patterns' source, which is the vendored
    constant wrapped in anchors -- so a hand-written pattern reintroduced
    here fails this test even if it happens to accept the same strings.
    """
    from eidr.models import ids as sdk

    assert sdk._CONTENT_SUFFIX_PATTERN.pattern == f"^{core.CONTENT_ID_SUFFIX}$"
    assert sdk._PARTY_SUFFIX_PATTERN.pattern == f"^{core.PARTY_ID_SUFFIX}$"
    assert sdk._SERVICE_SUFFIX_PATTERN.pattern == f"^{core.SERVICE_ID_SUFFIX}$"
    assert sdk._USER_SUFFIX_PATTERN.pattern == f"^{core.USER_ID_SUFFIX}$"
    assert not hasattr(sdk, "_SHORT_SUFFIX_PATTERN")
    assert not hasattr(sdk, "_EIDR_CONTENT_ID_RE")


def test_the_check_character_alphabet_is_the_vendored_one() -> None:
    """Asserted on the SOURCE, because identity cannot see a copy.

    CPython interns identifier-like string literals, so a hand-written
    ``"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"`` in this package and the
    vendored ``ALPHABET`` are the very same object: ``is`` answers True for
    a reintroduced copy. Mutation testing caught the first version of this
    test doing exactly that. The value check stays as a sanity line; the
    source check is what has teeth.
    """
    import inspect

    from eidr.models import _checkchar
    from eidr.models._checkchar import CHECK_CHAR_ALPHABET

    assert CHECK_CHAR_ALPHABET == core.ALPHABET
    source = inspect.getsource(_checkchar)
    assert "CHECK_CHAR_ALPHABET: Final = _CORE_ALPHABET" in source
    assert '"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"' not in source
