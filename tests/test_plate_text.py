import pytest

from app.services.plate_text import (
    is_short_number, is_valid_indian_plate, line_combinations, normalize_plate_candidate,
    normalize_plate_detailed,
)


@pytest.mark.parametrize("raw,expected", [
    ("MH12AB1234", "MH12AB1234"),
    ("MH 12 AB 1234", "MH12AB1234"),
    ("mh-12-ab-1234", "MH12AB1234"),
    ("DL3CAB1234", "DL3CAB1234"),          # 1-digit RTO, 3-letter series
    ("HR51S6666", "HR51S6666"),            # 1-letter series
    ("HP01A1234", "HP01A1234"),            # state missing from the old 21-state list
    ("GA07B4321", "GA07B4321"),
    ("JH05AB0001", "JH05AB0001"),
    ("TG09AB1234", "TG09AB1234"),          # Telangana new code
    ("22BH1234AA", "22BH1234AA"),          # BH series
    ("22 BH 1234 A", "22BH1234A"),
    ("IND MH12AB1234", "MH12AB1234"),      # emblem text
    ("INDIA MH12AB1234", "MH12AB1234"),
    ("MH12AB12З4".replace("З", "3"), "MH12AB1234"),
])
def test_valid_plates(raw, expected):
    assert normalize_plate_candidate(raw) == expected


@pytest.mark.parametrize("raw,expected", [
    ("MHI2AB1234", "MH12AB1234"),   # I->1 in RTO
    ("MH12A81234", "MH12AB1234"),   # 8->B in series... (A8 -> AB)
    ("MH12ABI234", "MH12AB1234"),   # I->1 in number
    ("0L3CAB1234", "DL3CAB1234"),   # 0->O? no: state must be letters; 0->O gives OL (invalid) -> see below
])
def test_confusion_corrections(raw, expected):
    out = normalize_plate_candidate(raw)
    if raw.startswith("0L"):
        # "OL" is not a state code, so this must NOT be forced into a plate.
        assert out is None
    else:
        assert out == expected


def test_prefers_fewest_corrections():
    plate, subs = normalize_plate_detailed("HR26AB1234")
    assert plate == "HR26AB1234" and subs == 0


@pytest.mark.parametrize("raw", ["", "HELLO", "1234", "XX12AB1234", "LICENSE PLATE", "ABCDEFGHIJKL", "MH1234"])
def test_rejects_non_plates(raw):
    assert normalize_plate_candidate(raw) is None


def test_short_number_plates_are_valid_but_flagged():
    # Real plate printed with a 2-digit number (seen in the labelled dataset).
    assert normalize_plate_candidate("KL 41 M 93") == "KL41M93"
    assert is_short_number("KL41M93")
    # A truncated read looks the same, so it is also flagged (never auto-actioned).
    assert normalize_plate_candidate("MH12AB12") == "MH12AB12" and is_short_number("MH12AB12")
    # A full 4-digit read is preferred when available and is not flagged.
    assert normalize_plate_candidate("MH12AB1234") == "MH12AB1234"
    assert not is_short_number("MH12AB1234")


def test_rto_zero_does_not_exist():
    # Seen on a blurred image: "MH0ZFE4970" must not be accepted with RTO "0".
    assert normalize_plate_candidate("MH0ZFE4970") == "MH02FE4970"
    assert normalize_plate_candidate("MH00AB1234") is None


def test_series_never_contains_i_or_o():
    assert normalize_plate_candidate("PB1IBG7347") == "PB11BG7347"


def test_garbled_number_block_is_not_invented():
    # Two letters in the number block would need two letter->digit fixes.
    assert normalize_plate_candidate("MH12ABAB") is None


def test_extracts_plate_from_noisy_string():
    assert normalize_plate_candidate("..MH12AB1234..") == "MH12AB1234"
    assert normalize_plate_candidate("XMH12AB1234") == "MH12AB1234"


def test_two_row_plate_combination():
    combos = line_combinations(["MH12", "AB1234"])
    assert "MH12AB1234" in combos
    assert any(normalize_plate_candidate(c) == "MH12AB1234" for c in combos)


def test_is_valid():
    assert is_valid_indian_plate("MH12AB1234")
    assert is_valid_indian_plate("22BH1234AA")
    assert not is_valid_indian_plate("MH12AB12345")
    assert not is_valid_indian_plate(None)
