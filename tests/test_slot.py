import pytest

import orpheus_graph as orp
from orpheus_graph.graph.slot import BUILTIN_NORMALIZERS, check_builtin


@pytest.mark.parametrize("raw,expected", [
    (True, True), ("true", True), ("Yes", True), (" no ", False), ("false", False), (0, False),
])
def test_to_bool(raw, expected):
    assert BUILTIN_NORMALIZERS["to_bool"](raw) is expected


@pytest.mark.parametrize("raw", ["maybe", 5, None, []])
def test_to_bool_rejects(raw):
    with pytest.raises(ValueError):
        BUILTIN_NORMALIZERS["to_bool"](raw)


@pytest.mark.parametrize("raw,expected", [("6", 6), (6, 6), (6.0, 6), ("6.0", 6), (" 12 ", 12)])
def test_to_int(raw, expected):
    assert BUILTIN_NORMALIZERS["to_int"](raw) == expected


@pytest.mark.parametrize("raw", ["six", 6.5, True, None, "6.5"])
def test_to_int_rejects(raw):
    with pytest.raises(ValueError):
        BUILTIN_NORMALIZERS["to_int"](raw)


def test_to_date_time_phone_list():
    assert BUILTIN_NORMALIZERS["to_date"]("2026-03-04") == "2026-03-04"
    with pytest.raises(ValueError):
        BUILTIN_NORMALIZERS["to_date"]("tomorrow")
    assert BUILTIN_NORMALIZERS["to_time"]("19:30:00") == "19:30"
    assert BUILTIN_NORMALIZERS["to_phone"]("+1 (555) 123-4567") == "+15551234567"
    with pytest.raises(ValueError):
        BUILTIN_NORMALIZERS["to_phone"]("12")
    assert BUILTIN_NORMALIZERS["to_list"]('["a", "b"]') == ["a", "b"]
    with pytest.raises(ValueError):
        BUILTIN_NORMALIZERS["to_duration"](-1)


def test_enum_is_canonicalised_case_insensitively():
    slot = orp.Slot.enum("seating", ["indoor", "terrace"])
    assert check_builtin(slot, "Terrace") == "terrace"
    with pytest.raises(ValueError, match="one of indoor, terrace"):
        check_builtin(slot, "roof")


def test_range_messages():
    both = orp.Slot.int("n", min=1, max=40)
    assert check_builtin(both, 5) == 5
    with pytest.raises(ValueError, match="between 1 and 40"):
        check_builtin(both, 0)
    only_max = orp.Slot.int("n", max=3)
    with pytest.raises(ValueError, match="at most 3"):
        check_builtin(only_max, 4)


def test_shorthand_constructors_and_defaults():
    slot = orp.Slot.int("party_size", min=1, sensitive=True)
    assert slot.type is orp.SlotType.INT
    assert slot.normalizer_name == "to_int"
    assert slot.sticky and slot.on_correction is orp.Correction.UPDATE
    assert orp.Slot.str("note", normalizer="clean").normalizer_name == "clean"
    assert orp.Slot.derived("big", inputs=["n"], function="is_big").is_derived


def test_slot_is_frozen_and_describes_itself():
    slot = orp.Slot.int("n", description="Guests", min=1, max=40)
    with pytest.raises(AttributeError):
        slot.name = "x"  # type: ignore[misc]
    assert "range 1..40" in slot.describe()
