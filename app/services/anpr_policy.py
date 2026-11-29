"""
The single decision point between an OCR result and any database side effect.

Every ANPR path (image scans via /scan-image, /upload, /scan-vehicle, and
video jobs) calls decide() and then the record_* helpers below. Nothing else
may create violations, unknown-vehicle rows or tolls from an OCR result.

Rules:
  * LOW confidence                          -> MANUAL_REVIEW (never toll / violation)
  * HIGH confidence, exact registered plate -> REGISTERED (existing toll flow)
  * HIGH confidence, close to a registered
    plate but not identical                 -> MANUAL_REVIEW (could be a misread
                                               of that vehicle; never charge it)
  * HIGH confidence, not close to any
    registered plate                        -> UNREGISTERED (existing violation flow)
"""
from dataclasses import dataclass, field

from rapidfuzz import process

from app.services.anpr_config import UNREGISTERED_MAX_SCORE
from app.services.plate_text import is_ambiguous_format, normalize_registered

REGISTERED = "REGISTERED"
UNREGISTERED = "UNREGISTERED"
MANUAL_REVIEW = "MANUAL_REVIEW"
NO_REGISTRY = "NO_REGISTRY"


@dataclass
class Decision:
    action: str
    plate: str
    reason_code: str
    message: str
    matched_plate: str = None
    score: float = 0.0
    candidates: list = field(default_factory=list)


def decide(ocr_plate, high_confidence, known_plates):
    known_plates = [p for p in (known_plates or []) if p]
    by_norm = {normalize_registered(p): p for p in known_plates}
    norm = normalize_registered(ocr_plate)

    candidates = process.extract(ocr_plate, known_plates, limit=5) if known_plates else []
    closest = candidates[0] if candidates else None

    # Short numbers (KL41M93) and series-less plates (ML064696) are real
    # formats, but they are also what a truncated or misread plate turns into:
    # never act on them automatically.
    if is_ambiguous_format(norm):
        high_confidence = False

    if not high_confidence:
        return Decision(
            MANUAL_REVIEW, ocr_plate, "LOW_CONFIDENCE",
            "Plate read with low confidence - sent to manual review. No toll or violation was recorded.",
            matched_plate=closest[0] if closest else None,
            score=float(closest[1]) if closest else 0.0,
            candidates=candidates,
        )

    if norm in by_norm:
        return Decision(REGISTERED, ocr_plate, "EXACT_MATCH", "Registered vehicle",
                        matched_plate=by_norm[norm], score=100.0, candidates=candidates)

    if closest is None:
        return Decision(NO_REGISTRY, ocr_plate, "NO_REGISTRY",
                        "Plate Matching Failed: no registered vehicles to compare against")

    if closest[1] < UNREGISTERED_MAX_SCORE:
        return Decision(UNREGISTERED, ocr_plate, "NOT_REGISTERED",
                        "Vehicle not registered in database",
                        matched_plate=closest[0], score=float(closest[1]), candidates=candidates)

    return Decision(
        MANUAL_REVIEW, ocr_plate, "NEAR_MATCH",
        f"Plate is similar to registered vehicle {closest[0]} but not identical - "
        "sent to manual review. No toll or violation was recorded.",
        matched_plate=closest[0], score=float(closest[1]), candidates=candidates,
    )


# ------------------------------------------------------------ side effects
# Imported lazily so the decision logic above stays importable without a DB.

def record_manual_review(decision, evidence_path):
    from app.database.db import add_manual_review
    add_manual_review(decision.plate, decision.matched_plate or "", decision.score, evidence_path)


def record_unregistered(decision, evidence_path):
    """Exactly the writes the previous code made for an unregistered plate."""
    if decision.action != UNREGISTERED:
        raise ValueError("record_unregistered called for a non-UNREGISTERED decision")
    from app.database.db import add_unknown_vehicle, add_manual_review, create_unregistered_violation
    add_unknown_vehicle(decision.plate, evidence_path, decision.score)
    add_manual_review(decision.plate, decision.matched_plate or "", decision.score, evidence_path)
    create_unregistered_violation(decision.plate, "Vehicle not registered in database")
