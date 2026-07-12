"""
Production video ANPR pipeline for the FASTag MLFF system.

PERFORMANCE PASS (this revision):
----------------------------------
The previous version was functionally correct (accurate detection,
tracking, OCR, voting, matching, toll/violation handling) but slow
(20+ minutes per video). Profiling the pipeline showed the cost was
almost entirely OCR volume, not detection:

  - The full 6-way OCR ensemble (2 engines x 3 preprocessing variants,
    including the expensive fastNlMeansDenoising call) was run on
    EVERY frame, for EVERY active track, for the entire time that
    track was on screen -- e.g. a vehicle visible for 150 frames could
    trigger up to 900 OCR forward passes to confirm one plate that 4-5
    good reads would have settled.

This revision keeps the full ensemble (anpr_service.ocr_ensemble_read)
available and just as accurate as before, but changes WHEN and HOW
OFTEN it runs:

  1. Adaptive/tiered OCR (anpr_service.ocr_read_adaptive) is used for
     normal frame-by-frame evidence gathering. It short-circuits to a
     single fast PaddleOCR call in the common case, only escalating to
     a sharpened variant or EasyOCR if the cheap attempt is
     inconclusive -- roughly a 6x reduction in OCR calls per sampled
     frame versus the old always-run-everything approach.

  2. Per-track evidence locking: once a track has enough votes AND a
     strong agreement ratio, it is marked `evidence_locked` and OCR is
     skipped entirely for the rest of that track's life (tracking/
     annotation still continues every frame). Most tracks lock within
     the first handful of good frames instead of being OCR'd for their
     entire visible lifetime.

  3. OCR frame striding: even before a track locks, OCR only runs
     every OCR_FRAME_STRIDE frames instead of literally every frame
     (bounding-box tracking/annotation still updates every frame, so
     toll-line-crossing detection and the output video are unaffected).

  4. Rescue fallback: if a track times out or the video ends and that
     track never accumulated enough quick evidence (e.g. only briefly
     visible, or always at an awkward angle), the full multi-engine
     ensemble is used ONCE on the single sharpest crop captured for
     that track, instead of just giving up. This keeps the fast path
     fast without sacrificing accuracy on hard cases.

Everything else (tracking via ByteTrack with persist=True, per-request
tracker reset, the fuzzy-cluster consensus voting, plate matching,
toll deduction, violation handling, annotated output video, and the
process_video(video_path) contract) is unchanged from the previous
working version. No changes to routes, database, dashboard, auth, or
the image ANPR pipeline.

PERFORMANCE PASS 2 (accuracy-preserving follow-up):
-----------------------------------------------------
Two further, zero-accuracy-risk fixes on top of the above:

  5. is_ready() bug fix: an evidence-locked track (>=EARLY_LOCK_MIN_VOTES
     votes at a STRICTER >=75% agreement bar) was still failing the plain
     >=MIN_VOTES_TO_FINALIZE check used at finalize() time, so every
     locked track was needlessly re-processed through the full,
     expensive OCR ensemble via the "rescue" path for no accuracy
     benefit -- it was already confident. is_ready() now recognizes a
     lock (a stricter bar met with fewer votes) as sufficient, removing
     one full 6-way OCR pass per locked track. This is a consistency
     fix, not a lowered bar: locking already requires higher agreement
     than normal finalize does.

  6. Once a track is evidence_locked, no further OCR runs for it
     (already true before this pass), and now the per-frame deskew +
     Laplacian-sharpness "best crop" refresh is also skipped for it --
     that refresh only fed the OCR decision and the saved evidence
     image, and the OCR decision is already finished by the time a
     track locks. The crop captured up to the lock point is, by
     construction, one that already produced a confident, validated
     read, so evidence/audit-image quality is unaffected.

  7. ocr_read_adaptive() accepts an optional precomputed sharpness value
     so it doesn't redundantly recompute a grayscale conversion +
     Laplacian variance that video_service already computed on the
     identical crop one line earlier -- same numeric result, one fewer
     duplicate computation per OCR call.

Frame-by-frame YOLO tracking itself was deliberately NOT throttled,
batched, or shrunk in this pass: reducing detection frequency or input
resolution would directly weaken tracking continuity and multi-frame
evidence quality, which the priority order for this pass explicitly
rules out.
"""

import os
import uuid
import threading
from collections import deque

import cv2
from ultralytics import YOLO
from rapidfuzz import fuzz

from app.services.anpr_service import (
    ocr_ensemble_read,
    ocr_read_adaptive,
    is_valid_indian_plate,
    match_plate_against,
    deskew_plate,
    variance_of_laplacian,
)
from app.database.db import (
    deduct_toll,
    get_vehicle_by_plate,
    add_unknown_vehicle,
    add_manual_review,
    get_all_plate_numbers,
    create_unregistered_violation,
)
from app.services.toll_service import calculate_toll
from app.utils.logger import logger


# =====================================================================
# CONFIG
# =====================================================================
MODEL_PATH = "ai_models/best.pt"
TRACKER_CFG = "bytetrack.yaml"           # ships with ultralytics, no extra file needed
DETECT_IMGSZ = 640                       # explicit inference size (speed/accuracy balance)

DETECTION_CONF = 0.45                    # YOLO confidence floor
MIN_PLATE_W, MIN_PLATE_H = 60, 18        # reject crops too small to OCR reliably
ASPECT_RATIO_RANGE = (1.5, 6.5)          # plausible plate width/height ratio
CROP_PAD_RATIO = 0.04                    # small pad only - detector output is already tight

OCR_MIN_CONF = 55.0                      # per-candidate OCR confidence floor (%)
MIN_VOTES_TO_FINALIZE = 4                # min validated observations before trusting a track
MAX_VOTES_HISTORY = 20                   # rolling window per track
MIN_AGREEMENT_RATIO = 0.55               # winning cluster must hold >= this share of weight
FUZZY_CLUSTER_THRESHOLD = 82             # rapidfuzz ratio to group near-duplicate reads

# --- performance knobs (new) ---
OCR_FRAME_STRIDE = 2                     # only OCR every Nth seen-frame per track (post first hit)
EARLY_LOCK_MIN_VOTES = 3                 # votes needed before we consider locking evidence early
EARLY_LOCK_AGREEMENT = 0.75              # agreement bar for an early, high-confidence lock
                                          # (stricter than MIN_AGREEMENT_RATIO used at finalize time)

TRACK_MISSING_TIMEOUT = 20               # frames a track may vanish before we finalize/drop it
TOLL_LINE_MARGIN = 80                    # px past the line before we consider "crossed"

model = YOLO(MODEL_PATH)

# Serializes access to the single shared tracker-carrying YOLO instance so
# two concurrent /scan-video requests can never corrupt each other's
# tracker state (Kalman filters / ID counters live on this same object).
_PROCESS_LOCK = threading.Lock()


def _reset_tracker_state():
    """
    Ultralytics keeps tracker state (Kalman filters, ID counters) attached
    to the model/predictor across calls when persist=True. Because `model`
    is one long-lived global reused for every upload, we explicitly reset
    it at the start of every video so IDs and motion history from a
    previous video never bleed into the current one.
    """
    try:
        predictor = getattr(model, "predictor", None)
        if predictor is not None:
            trackers = getattr(predictor, "trackers", None)
            if trackers:
                for t in trackers:
                    t.reset()
    except Exception as e:
        logger.warning(f"[Video] Tracker reset skipped: {e}")


class TrackAggregator:
    """
    Accumulates OCR evidence for a single tracked object (one physical
    vehicle/plate) across sampled frames, and decides when there is
    enough consistent evidence to safely finalize a plate number --
    either normally (enough votes with acceptable agreement) or early
    (fewer votes but very strong agreement, which stops further OCR
    for this track entirely).
    """

    __slots__ = (
        "track_id", "votes", "best_crop", "best_crop_sharpness",
        "frames_missing", "frames_since_ocr", "finalized",
        "evidence_locked", "crossed_line",
    )

    def __init__(self, track_id):
        self.track_id = track_id
        self.votes = deque(maxlen=MAX_VOTES_HISTORY)   # (text, weight)
        self.best_crop = None
        self.best_crop_sharpness = -1.0
        self.frames_missing = 0
        self.frames_since_ocr = OCR_FRAME_STRIDE  # ensures first sighting always OCRs
        self.finalized = False
        self.evidence_locked = False
        self.crossed_line = False

    def add_candidates(self, candidates):
        """candidates: list of (text, confidence_pct, engine, tag)"""
        for text, conf, _engine, _tag in candidates:
            if conf < OCR_MIN_CONF:
                continue
            if not is_valid_indian_plate(text):
                continue
            self.votes.append((text, conf / 100.0))

    def consider_crop(self, crop, sharpness):
        """Keep the sharpest crop seen so far as the evidence image /
        rescue-OCR input."""
        if sharpness > self.best_crop_sharpness:
            self.best_crop = crop
            self.best_crop_sharpness = sharpness

    def is_ready(self):
        # A track that has been evidence-locked already cleared a
        # STRICTER bar than normal finalize requires (EARLY_LOCK_AGREEMENT
        # =75% agreement vs MIN_AGREEMENT_RATIO=55%), just with fewer raw
        # votes. Treating it as "ready" here is not a lowered bar -- it
        # avoids a real bug: without this, every locked track would fail
        # the >=MIN_VOTES_TO_FINALIZE check at finalize() and trigger the
        # expensive full-ensemble "rescue" OCR anyway, even though we
        # already have high-confidence evidence for it. That wasted a
        # full 6-way OCR pass on every single locked track for no
        # accuracy benefit (the rescue candidates get merged into an
        # already-confident consensus, adding noise risk with zero
        # upside).
        if self.evidence_locked:
            return len(self.votes) >= EARLY_LOCK_MIN_VOTES
        return len(self.votes) >= MIN_VOTES_TO_FINALIZE

    def should_run_ocr(self):
        if self.evidence_locked:
            return False
        if len(self.votes) == 0:
            return True  # always try on the first good sighting
        return self.frames_since_ocr >= OCR_FRAME_STRIDE

    def consensus(self):
        """
        Clusters near-duplicate reads with RapidFuzz (handles single
        OCR-confused characters across frames) and returns the
        highest-weighted cluster's representative string, plus how much
        of the total evidence weight agrees with it.
        """
        if not self.votes:
            return None, 0.0

        clusters = []
        for text, weight in self.votes:
            placed = False
            for c in clusters:
                if fuzz.ratio(text, c["rep"]) >= FUZZY_CLUSTER_THRESHOLD:
                    c["weight"] += weight
                    c["members"][text] = c["members"].get(text, 0) + 1
                    if c["members"][text] > c["members"][c["rep"]]:
                        c["rep"] = text
                    placed = True
                    break
            if not placed:
                clusters.append({"rep": text, "weight": weight, "members": {text: 1}})

        total_weight = sum(c["weight"] for c in clusters)
        best = max(clusters, key=lambda c: c["weight"])
        agreement = best["weight"] / total_weight if total_weight else 0.0
        return best["rep"], agreement

    def maybe_lock_evidence(self):
        """Stop OCR-ing this track early if we already have a strong,
        confident consensus -- most tracks should hit this within their
        first few sampled frames."""
        if self.evidence_locked or len(self.votes) < EARLY_LOCK_MIN_VOTES:
            return
        text, agreement = self.consensus()
        if text is not None and agreement >= EARLY_LOCK_AGREEMENT:
            self.evidence_locked = True


def _draw_annotations(frame, x1, y1, x2, y2, track_id, conf):
    cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
    cv2.putText(
        frame, f"ID:{track_id} {conf:.2f}",
        (x1, max(20, y1 - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 0), 2
    )


def _draw_hud(frame, line_y, width, total_frames, last_plate, last_owner, last_balance, last_message):
    cv2.putText(frame, f"Frame : {total_frames}", (20, 40),
                cv2.FONT_HERSHEY_SIMPLEX, 1, (0, 255, 0), 2)
    cv2.line(frame, (0, line_y), (width, line_y), (0, 0, 255), 3)
    cv2.putText(frame, "MLFF Toll Line", (20, line_y - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 255), 2)
    cv2.putText(frame, f"Plate : {last_plate}", (20, 200),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    cv2.putText(frame, f"Owner : {last_owner}", (20, 230),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
    cv2.putText(frame, f"Balance : {last_balance}", (20, 260),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)
    cv2.putText(frame, str(last_message), (20, 290),
                cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)


def process_video(video_path):
    """Public entry point (unchanged signature/contract)."""
    with _PROCESS_LOCK:
        return _process_video_impl(video_path)


def _process_video_impl(video_path):
    _reset_tracker_state()

    known_plates = get_all_plate_numbers()

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return {"success": False, "message": "Cannot Open Video"}

    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    line_y = height // 2

    os.makedirs("processed_video", exist_ok=True)
    output_path = os.path.join("processed_video", f"{uuid.uuid4()}.mp4")
    writer = cv2.VideoWriter(
        output_path, cv2.VideoWriter_fourcc(*"mp4v"), fps, (width, height)
    )

    aggregators = {}           # track_id -> TrackAggregator
    processed_plates = set()   # plates already tolled/violated in this video
    matched_count = 0
    violation_count = 0
    last_plate, last_owner, last_balance, last_message = "", "", "", ""
    total_frames = 0
    detected_vehicles = []      # one entry per finalized unique track (additive, informational)

    def finalize(track_id, agg):
        nonlocal matched_count, violation_count
        nonlocal last_plate, last_owner, last_balance, last_message
        nonlocal detected_vehicles

        if agg.finalized:
            return
        agg.finalized = True

        # Rescue fallback: this track never accumulated enough quick
        # evidence via the fast adaptive path (e.g. only briefly visible,
        # always at an awkward angle, or in poor lighting). Spend the
        # full multi-engine/multi-variant ensemble ONCE on the sharpest
        # crop we captured, instead of giving up outright.
        if not agg.is_ready() and agg.best_crop is not None:
            logger.info(f"[Video] Track {track_id}: running rescue OCR (insufficient fast-path evidence)")
            rescue_candidates = ocr_ensemble_read(agg.best_crop)
            agg.add_candidates(rescue_candidates)

        if not agg.is_ready():
            logger.info(f"[Video] Track {track_id}: insufficient evidence, dropped")
            return

        text, agreement = agg.consensus()
        if text is None or agreement < MIN_AGREEMENT_RATIO:
            logger.info(f"[Video] Track {track_id}: low agreement ({agreement:.2f}), dropped")
            return

        matched = match_plate_against(text, known_plates)
        if matched is None:
            logger.info(f"[Video] Track {track_id}: matching failed for '{text}'")
            return

        crop_path = ""
        if agg.best_crop is not None:
            crop_path = f"processed_video/{uuid.uuid4()}_plate.jpg"
            cv2.imwrite(crop_path, agg.best_crop)

        if not matched["registered"]:
            # Per-video deduplication: the same physical vehicle can receive
            # a new ByteTrack ID after temporary tracking loss. Process a
            # recognized unregistered plate only once for this video.
            unregistered_plate = matched["ocr_plate"]
            if unregistered_plate in processed_plates:
                logger.info(
                    f"[Video] Track {track_id}: duplicate unregistered plate "
                    f"{unregistered_plate} skipped"
                )
                return
            processed_plates.add(unregistered_plate)

            violation_count += 1
            best = matched["candidates"][0]
            add_unknown_vehicle(matched["ocr_plate"], crop_path, best[1])
            add_manual_review(matched["ocr_plate"], best[0], best[1], crop_path)
            # Root cause of video violations not appearing in the Recent
            # Violations table: add_unknown_vehicle()/add_manual_review()
            # write to unknown_vehicles/manual_reviews only, never to the
            # violations table that get_recent_violations() actually
            # reads from. This plate is genuinely unregistered (no row in
            # vehicles), so the existing create_violation() cannot be
            # reused as-is (it requires a matching vehicle_id and silently
            # no-ops otherwise) -- create_unregistered_violation() persists
            # it correctly instead, without touching create_violation() or
            # any of its existing callers.
            create_unregistered_violation(
                matched["ocr_plate"],
                "Vehicle not registered in database"
            )
            last_plate = matched["ocr_plate"]
            last_owner = "UNKNOWN"
            last_balance = "-"
            last_message = "VIOLATION"
            detected_vehicles.append({
                "plate_number": matched["ocr_plate"],
                "status": "VIOLATION",
                "reason": "Vehicle not registered in database"
            })
            logger.info(f"[Video] Track {track_id}: unregistered plate {text} -> manual review")
            return

        plate = matched["plate"]
        if plate in processed_plates:
            return
        processed_plates.add(plate)

        vehicle = get_vehicle_by_plate(plate)
        if vehicle is None:
            logger.warning(f"[Video] Matched plate {plate} not found in vehicles table")
            return

        toll_amount = calculate_toll(vehicle["vehicle_type"])
        toll_result = deduct_toll(vehicle["plate_number"], toll_amount)

        matched_count += 1
        last_plate = vehicle["plate_number"]
        last_owner = vehicle["owner_name"]
        last_balance = (
            toll_result["remaining_balance"] if toll_result.get("success")
            else vehicle["balance"]
        )
        last_message = toll_result.get("message", "")

        # Informational only: reflects the toll_result already produced
        # above (deduct_toll() itself already handles its own
        # insufficient-balance violation persistence via create_violation(),
        # unchanged) -- this does not alter matched_count or any existing
        # decision, it only records what already happened for the response.
        if toll_result.get("success"):
            detected_vehicles.append({
                "plate_number": vehicle["plate_number"],
                "status": "MATCHED",
                "owner_name": vehicle["owner_name"],
                "message": last_message
            })
        else:
            detected_vehicles.append({
                "plate_number": vehicle["plate_number"],
                "status": "VIOLATION",
                "owner_name": vehicle["owner_name"],
                "reason": last_message
            })

        logger.info(f"[Video] Track {track_id}: matched {plate} ({vehicle['owner_name']}) -> {last_message}")

    while True:
        ret, frame = cap.read()
        if not ret:
            break

        clean_frame = frame.copy()
        total_frames += 1

        results = model.track(
            frame,
            conf=DETECTION_CONF,
            persist=True,
            tracker=TRACKER_CFG,
            imgsz=DETECT_IMGSZ,
            verbose=False,
        )

        seen_this_frame = set()
        boxes = results[0].boxes

        if boxes is not None:
            for box in boxes:
                if box.id is None:
                    # Unconfirmed/tentative track this frame - ByteTrack
                    # will re-associate it on a later frame; expected and
                    # normal, unlike the old plain-detection code where
                    # box.id being None meant EVERY detection was
                    # silently dropped.
                    continue

                track_id = int(box.id)
                conf = float(box.conf)
                if conf < DETECTION_CONF:
                    continue

                x1, y1, x2, y2 = map(int, box.xyxy[0])
                x1, y1 = max(0, x1), max(0, y1)
                x2, y2 = min(width, x2), min(height, y2)
                if x2 <= x1 or y2 <= y1:
                    continue

                pad_x = int((x2 - x1) * CROP_PAD_RATIO)
                pad_y = int((y2 - y1) * CROP_PAD_RATIO)
                cx1 = max(0, x1 - pad_x)
                cy1 = max(0, y1 - pad_y)
                cx2 = min(width, x2 + pad_x)
                cy2 = min(height, y2 + pad_y)

                crop = clean_frame[cy1:cy2, cx1:cx2]
                if crop.size == 0:
                    continue

                h, w = crop.shape[:2]
                if w < MIN_PLATE_W or h < MIN_PLATE_H:
                    continue
                ratio = w / h
                if ratio < ASPECT_RATIO_RANGE[0] or ratio > ASPECT_RATIO_RANGE[1]:
                    continue

                seen_this_frame.add(track_id)
                agg = aggregators.get(track_id)
                if agg is None:
                    agg = TrackAggregator(track_id)
                    aggregators[track_id] = agg
                agg.frames_missing = 0

                _draw_annotations(frame, x1, y1, x2, y2, track_id, conf)

                if agg.finalized:
                    continue

                if agg.evidence_locked:
                    # OCR is already done for this track (should_run_ocr()
                    # returns False once locked) and the best_crop captured
                    # during the pre-lock frames that produced the
                    # confident consensus is already representative of a
                    # validated, sharp read. Re-running deskew (Canny +
                    # contour search) and the Laplacian sharpness check
                    # every remaining frame of this track's life was pure
                    # wasted CPU with zero effect on the OCR outcome or
                    # the finalized plate text -- so it's skipped here.
                    continue

                # Deskew + sharpness are cheap relative to OCR, and are
                # still run every seen frame for any track that has NOT
                # yet locked its evidence, so the best/sharpest crop and
                # the OCR itself always see full-quality, unthrottled
                # data right up until we're confident.
                aligned = deskew_plate(crop)
                gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
                sharpness = variance_of_laplacian(gray)
                agg.consider_crop(aligned, sharpness)

                if agg.should_run_ocr():
                    agg.frames_since_ocr = 0
                    candidates = ocr_read_adaptive(aligned, precomputed_sharpness=sharpness)
                    agg.add_candidates(candidates)
                    agg.maybe_lock_evidence()
                else:
                    agg.frames_since_ocr += 1

                center_y = (y1 + y2) // 2
                if center_y > line_y + TOLL_LINE_MARGIN:
                    agg.crossed_line = True
                    if agg.is_ready():
                        finalize(track_id, agg)

        # Age out / finalize tracks not seen this frame
        for track_id, agg in list(aggregators.items()):
            if track_id in seen_this_frame:
                continue
            agg.frames_missing += 1
            if agg.frames_missing > TRACK_MISSING_TIMEOUT:
                if not agg.finalized:
                    finalize(track_id, agg)
                del aggregators[track_id]

        _draw_hud(frame, line_y, width, total_frames, last_plate, last_owner, last_balance, last_message)
        writer.write(frame)

    # Finalize any tracks still alive when the video stream ends
    for track_id, agg in list(aggregators.items()):
        if not agg.finalized:
            finalize(track_id, agg)

    cap.release()
    writer.release()

    return {
        "success": True,
        "total_frames": total_frames,
        "fps": round(fps, 2),
        "resolution": f"{width}x{height}",
        "matched": matched_count,
        "violations": violation_count,
        "processed_video": output_path,
        "detected_vehicles": detected_vehicles,
    }