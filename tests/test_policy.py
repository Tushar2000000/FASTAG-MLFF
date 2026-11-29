"""The decision rule: low confidence can never produce a toll or violation."""
import pytest

from app.services import anpr_policy as P

KNOWN = ["DL3CAB1234", "HR26AB1234", "DL8CAF4321", "HR51S6666", "HR51J7777", "HR26FJ3075"]


def test_low_confidence_exact_match_goes_to_manual_review():
    d = P.decide("HR26AB1234", high_confidence=False, known_plates=KNOWN)
    assert d.action == P.MANUAL_REVIEW and d.reason_code == "LOW_CONFIDENCE"


def test_low_confidence_unknown_plate_goes_to_manual_review_not_violation():
    d = P.decide("MH12XY9999", high_confidence=False, known_plates=KNOWN)
    assert d.action == P.MANUAL_REVIEW


def test_high_confidence_exact_match_is_registered():
    d = P.decide("HR26AB1234", high_confidence=True, known_plates=KNOWN)
    assert d.action == P.REGISTERED and d.matched_plate == "HR26AB1234"


def test_registered_plates_compared_without_spaces():
    d = P.decide("HR26AB1234", high_confidence=True, known_plates=["HR 26 AB 1234"])
    assert d.action == P.REGISTERED and d.matched_plate == "HR 26 AB 1234"


def test_high_confidence_near_match_is_never_charged():
    # One character off a registered plate: could be a misread of that car.
    d = P.decide("HR26AB1284", high_confidence=True, known_plates=KNOWN)
    assert d.action == P.MANUAL_REVIEW and d.reason_code == "NEAR_MATCH"
    assert d.matched_plate == "HR26AB1234"


def test_high_confidence_clearly_unregistered_is_violation():
    d = P.decide("KA05MN7788", high_confidence=True, known_plates=KNOWN)
    assert d.action == P.UNREGISTERED


def test_short_number_never_auto_actioned_even_if_reported_high():
    d = P.decide("KL41M93", high_confidence=True, known_plates=KNOWN + ["KL41M93"])
    assert d.action == P.MANUAL_REVIEW and d.reason_code == "LOW_CONFIDENCE"


@pytest.mark.parametrize("plate", ["DN090143", "ML050057", "ML064696"])
def test_series_less_plates_never_auto_actioned(plate):
    # Benchmark: DN09D1438 and ML05D0571 were read unanimously as series-less
    # plates. The format is legitimate but must always go to manual review.
    d = P.decide(plate, high_confidence=True, known_plates=KNOWN + [plate])
    assert d.action == P.MANUAL_REVIEW


def test_no_registry():
    assert P.decide("KA05MN7788", True, []).action == P.NO_REGISTRY


def test_record_unregistered_refuses_other_decisions():
    d = P.decide("HR26AB1234", high_confidence=False, known_plates=KNOWN)
    with pytest.raises(ValueError):
        P.record_unregistered(d, "x.jpg")
