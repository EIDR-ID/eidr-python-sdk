"""The shared codec-shape helpers (FCR BR-05).

They replace seven copies of ``_scalar_text`` and the duplicated
presence/root helpers, so their behavior on each codec shape is pinned
here once.
"""

from __future__ import annotations

import pytest

from eidr.models import _shape


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("t", "t"),
        ({"value": "t", "_lang": "en"}, "t"),
        (["t"], "t"),
        ([{"value": "t"}], "t"),
        (["a", "b"], None),
        ({"_lang": "en"}, None),
        (None, None),
        (" t ", " t "),
    ],
)
def test_scalar_text(value: object, expected: str | None) -> None:
    assert _shape.scalar_text(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [(" t ", "t"), (["  "], None), ([{"value": " u "}], "u"), (["a", "b"], None)],
)
def test_stripped_text(value: object, expected: str | None) -> None:
    assert _shape.stripped_text(value) == expected


def test_root_value_unwraps_only_named_wrappers() -> None:
    inner = {"ID": "x"}
    assert _shape.root_value({"Party": inner}, frozenset({"Party"})) is inner
    assert _shape.root_value({"Other": inner}, frozenset({"Party"})) == {"Other": inner}
    assert _shape.root_value({}, frozenset({"Party"})) == {}


def test_list_helpers_differ_only_in_copying() -> None:
    items = ["a"]
    assert _shape.ensure_list(items) is items
    assert _shape.as_list_copy(items) == items
    assert _shape.as_list_copy(items) is not items
    assert _shape.ensure_list(None) == _shape.as_list_copy(None) == []
