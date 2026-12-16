"""Record hashing is identity, and documented as such (FCR BA-01, BR-15).

The four record classes compare by codec-dict value but hash by
identity, because the codec dict is mutable. That breaks Python's
"equal implies same hash" rule; making records unhashable fixes it but
breaks PyPI callers, so it is reserved for 2.0. These tests pin the 1.x
contract the class docstrings describe, so a change to it is deliberate.
"""

from __future__ import annotations

import pytest

from eidr.models import ContentRecord, PartyRecord, ServiceRecord, UserRecord

_DATA = {
    ContentRecord: {
        "FullMetadata": {"BaseObjectData": {"ID": "10.5240/0000-0000-0000-0000-0000-X"}}
    },
    PartyRecord: {"Party": {"ID": "10.5237/7791-8534"}},
    ServiceRecord: {"Service": {"ID": "10.5239/7791-8534"}},
    UserRecord: {"User": {"Username": "jdoe"}},
}


@pytest.mark.parametrize("cls", list(_DATA))
class TestIdentityHash:
    def _pair(self, cls: type) -> tuple[object, object]:
        import copy

        return cls.from_codec_dict(copy.deepcopy(_DATA[cls])), cls.from_codec_dict(
            copy.deepcopy(_DATA[cls])
        )

    def test_equal_but_both_kept_in_a_set(self, cls: type) -> None:
        a, b = self._pair(cls)
        assert a == b
        assert hash(a) == id(a)
        assert len({a, b}) == 2

    def test_deduplicating_on_the_canonical_form_works(self, cls: type) -> None:
        a, b = self._pair(cls)
        unique = {r.to_json_canonical(): r for r in (a, b)}
        assert len(unique) == 1
