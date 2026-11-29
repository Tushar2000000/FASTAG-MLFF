"""
Video ANPR pipeline (runs inside the single background video worker).

Memory/CPU/disk design for a 2 GB, 2 vCPU host:
  * Frames are decoded one at a time (never the whole video in RAM).
  * Only ~VIDEO_ANALYSIS_FPS frames per second are analysed. Frames in
    between are skipped with cap.grab() (no colour conversion / copy).
  * Near-identical consecutive frames are not re-analysed, and a track's
    OCR is skipped when its crop has not visibly changed.
  * Duration / frame limits are enforced while reading, not just up front.
  * The annotated output video is written at reduced resolution and only
    for analysed frames, with the most browser-compatible codec available.
  * Capture/writer are always released; a partial output file is deleted
    if processing fails or is interrupted.

Decisions (toll / violation / manual review) go through anpr_policy, and
every side effect is recorded in the per-video fingerprint ledger BEFORE it
is executed, so re-processing the same video can never repeat it.
"""
import os
import threading
import time
import uuid
from collections import deque

import cv2
import numpy as np
from rapidfuzz import fuzz
from ultralytics import YOLO

from app.database.db import deduct_toll, get_all_plate_numbers, get_vehicle_by_plate
from app.services import anpr_policy
from app.services.anpr_config import (
    MIN_HIGH_CONF_PLATE_HEIGHT, VIDEO_ANALYSIS_FPS, VIDEO_ANNOTATED_MAX_WIDTH, VIDEO_MAX_SECONDS,
)
from app.services.anpr_service import (
    deskew_plate, is_valid_indian_plate, ocr_ensemble_read, ocr_read_adaptive,
    variance_of_laplacian,
)
from app.services.plate_tracker import PlateTracker
from app.services.toll_service import calculate_toll
from app.utils.logger import logger
from app.utils.memory import release_memory
from app.utils.storage import PROCESSED_VIDEO_DIR, TMP_DIR, ensure_dirs, remove_quietly

# =====================================================================
# CONFIG
# =====================================================================
MODEL_PATH = "ai_models/best.pt"
DETECT_IMGSZ = 640

# ByteTrack's strength is a second association pass that keeps LOW-score
# detections attached to existing tracks. Filtering detections at 0.45 before
# the tracker (as before) removed that pass: with plate confidence swinging
# 0.1-0.7 frame to frame, tracks were never confirmed and nothing was OCR'd.
# The tracker now sees everything >= TRACKER_INPUT_CONF; only boxes >=
# DETECTION_CONF are used as OCR crops / evidence.
TRACKER_INPUT_CONF = 0.10
DETECTION_CONF = 0.25
MIN_PLATE_W, MIN_PLATE_H = 60, 18
ASPECT_RATIO_RANGE = (1.5, 6.5)
CROP_PAD_RATIO = 0.04

OCR_MIN_CONF = 55.0
MIN_VOTES_TO_FINALIZE = 4
MAX_VOTES_HISTORY = 20
MIN_AGREEMENT_RATIO = 0.55
FUZZY_CLUSTER_THRESHOLD = 82
OCR_FRAME_STRIDE = 1                 # in analysed frames (already sampled)
EARLY_LOCK_MIN_VOTES = 3
EARLY_LOCK_AGREEMENT = 0.75

# A track's result is HIGH confidence (eligible for automatic toll /
# violation) only if all of these hold; otherwise it goes to manual review.
HIGH_CONF_MIN_AGREEMENT = 0.70
HIGH_CONF_MIN_MEAN_OCR = 0.80        # mean confidence of the winning reads

TRACK_MISSING_SECONDS = 2.0
TOLL_LINE_MARGIN = 80
DUPLICATE_FRAME_DIFF = 1.0           # mean abs diff (0-255) of 64x36 thumbnails
SIMILAR_CROP_HAMMING = 3             # dHash bits
MAX_CONSECUTIVE_DECODE_ERRORS = 30
MAX_RESOLUTION = (3840, 2160)

model = YOLO(MODEL_PATH)
_PROCESS_LOCK = threading.Lock()


class VideoRejected(Exception):
    def __init__(self, code, message, http_status=400):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status


class JobInterrupted(Exception):
    pass


class _NoLedger:
    """Used when process_video() is called without a job (e.g. tests)."""
    def is_done(self, key):
        return False

    def begin(self, key, detail=None):
        pass

    def complete(self, key, detail=None):
        pass


# =====================================================================
# probing / codec
# =====================================================================
def probe_video(path):
    """Validate a video before queueing it. Raises VideoRejected."""
    cap = cv2.VideoCapture(path)
    try:
        if not cap.isOpened():
            raise VideoRejected("INVALID_VIDEO", "The file could not be opened as a video. "
                                                 "Please upload an MP4, MOV, AVI or MKV video.")
        ok, frame = cap.read()
        if not ok or frame is None:
            raise VideoRejected("INVALID_VIDEO", "The video contains no readable frames (it may be damaged).")
        fps = cap.get(cv2.CAP_PROP_FPS) or 0
        fps_estimated = not (1 <= fps <= 240)
        if fps_estimated:
            fps = 25.0
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        h, w = frame.shape[:2]
        if w > MAX_RESOLUTION[0] * 1.05 or h > MAX_RESOLUTION[0] * 1.05 or w * h > MAX_RESOLUTION[0] * MAX_RESOLUTION[1] * 1.05:
            raise VideoRejected("VIDEO_RESOLUTION_TOO_HIGH",
                                f"Video resolution {w}x{h} is above the 4K limit. Please export at 4K or lower.")
        duration = frames / fps if frames > 0 else None
        if duration is not None and duration > VIDEO_MAX_SECONDS + 1:
            raise VideoRejected("VIDEO_TOO_LONG",
                                f"Video is {duration / 60:.1f} minutes long. Maximum is "
                                f"{VIDEO_MAX_SECONDS / 60:.0f} minutes - please trim it.")
        return {"fps": round(fps, 3), "fps_estimated": fps_estimated, "frame_count": frames,
                "width": w, "height": h, "duration_seconds": round(duration, 2) if duration else None}
    finally:
        cap.release()


_CODEC = None
_CODEC_LOCK = threading.Lock()
# (fourcc, extension, browser_playable) in order of preference
_CODEC_PREFERENCE = [("avc1", ".mp4", True), ("H264", ".mp4", True), ("VP80", ".webm", True),
                     ("VP90", ".webm", True), ("mp4v", ".mp4", False)]


def pick_codec():
    """Find the best codec this OpenCV build can actually write."""
    global _CODEC
    with _CODEC_LOCK:
        if _CODEC is not None:
            return _CODEC
        ensure_dirs()
        frame = np.zeros((64, 96, 3), np.uint8)
        for fourcc, ext, playable in _CODEC_PREFERENCE:
            path = os.path.join(TMP_DIR, f"codec_probe_{uuid.uuid4().hex}{ext}")
            try:
                w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*fourcc), 5, (96, 64))
                ok = w.isOpened()
                if ok:
                    for i in range(5):
                        frame[:] = i * 40
                        w.write(frame)
                w.release()
                if ok and os.path.exists(path) and os.path.getsize(path) > 0:
                    # Only accept a codec whose output can be decoded again.
                    cap = cv2.VideoCapture(path)
                    readable = cap.isOpened() and cap.read()[0]
                    cap.release()
                    if readable:
                        _CODEC = (fourcc, ext, playable)
                        break
            except Exception:
                pass
            finally:
                remove_quietly(path)
        if _CODEC is None:
            _CODEC = (None, None, False)
        logger.info(f"[Video] Annotated video codec: {_CODEC}")
        return _CODEC


# =====================================================================
# tracking helpers
# =====================================================================
def _dhash(gray):
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


class TrackAggregator:
    __slots__ = ("track_id", "votes", "best_crop", "best_crop_sharpness", "frames_missing",
                 "frames_since_ocr", "finalized", "evidence_locked", "crossed_line",
                 "last_ocr_hash", "used_rescue")

    def __init__(self, track_id):
        self.track_id = track_id
        self.votes = deque(maxlen=MAX_VOTES_HISTORY)
        self.best_crop = None
        self.best_crop_sharpness = -1.0
        self.frames_missing = 0
        self.frames_since_ocr = OCR_FRAME_STRIDE
        self.finalized = False
        self.evidence_locked = False
        self.crossed_line = False
        self.last_ocr_hash = None
        self.used_rescue = False

    def add_candidates(self, candidates):
        for text, conf, _engine, _tag in candidates:
            if conf >= OCR_MIN_CONF and is_valid_indian_plate(text):
                self.votes.append((text, conf / 100.0))

    def consider_crop(self, crop, sharpness):
        if sharpness > self.best_crop_sharpness:
            self.best_crop = crop
            self.best_crop_sharpness = sharpness

    def is_ready(self):
        if self.evidence_locked:
            return len(self.votes) >= EARLY_LOCK_MIN_VOTES
        return len(self.votes) >= MIN_VOTES_TO_FINALIZE

    def should_run_ocr(self):
        if self.evidence_locked:
            return False
        if not self.votes:
            return True
        return self.frames_since_ocr >= OCR_FRAME_STRIDE

    def _clusters(self):
        clusters = []
        for text, weight in self.votes:
            for c in clusters:
                if fuzz.ratio(text, c["rep"]) >= FUZZY_CLUSTER_THRESHOLD:
                    c["weight"] += weight
                    c["count"] += 1
                    c["members"][text] = c["members"].get(text, 0) + 1
                    if c["members"][text] > c["members"][c["rep"]]:
                        c["rep"] = text
                    break
            else:
                clusters.append({"rep": text, "weight": weight, "count": 1, "members": {text: 1}})
        return clusters

    def consensus(self):
        if not self.votes:
            return None, 0.0
        clusters = self._clusters()
        total = sum(c["weight"] for c in clusters)
        best = max(clusters, key=lambda c: c["weight"])
        return best["rep"], (best["weight"] / total if total else 0.0)

    def assessment(self):
        """(plate, agreement, mean_conf, high_confidence)"""
        if not self.votes:
            return None, 0.0, 0.0, False
        clusters = self._clusters()
        total = sum(c["weight"] for c in clusters)
        best = max(clusters, key=lambda c: c["weight"])
        agreement = best["weight"] / total if total else 0.0
        mean_conf = best["weight"] / best["count"]
        crop_h = self.best_crop.shape[0] if self.best_crop is not None else 0
        high = (self.is_ready() and not self.used_rescue
                and agreement >= HIGH_CONF_MIN_AGREEMENT
                and mean_conf >= HIGH_CONF_MIN_MEAN_OCR
                and crop_h >= MIN_HIGH_CONF_PLATE_HEIGHT)
        return best["rep"], agreement, mean_conf, high

    def maybe_lock_evidence(self):
        if self.evidence_locked or len(self.votes) < EARLY_LOCK_MIN_VOTES:
            return
        text, agreement = self.consensus()
        if text is not None and agreement >= EARLY_LOCK_AGREEMENT:
            self.evidence_locked = True


# =====================================================================
# main entry point
# =====================================================================
def process_video(video_path, progress_cb=None, ledger=None, output_basename=None, stop_event=None):
    """
    Process one video. Signature is backward compatible: process_video(path)
    still works (no ledger, no progress). Raises VideoRejected for limit
    violations found during processing and JobInterrupted on shutdown.
    """
    with _PROCESS_LOCK:
        return _process_video_impl(video_path, progress_cb, ledger or _NoLedger(),
                                   output_basename or f"annotated_{uuid.uuid4().hex}", stop_event)


def _process_video_impl(video_path, progress_cb, ledger, output_basename, stop_event):
    t_start = time.time()
    known_plates = get_all_plate_numbers()
    info = probe_video(video_path)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise VideoRejected("INVALID_VIDEO", "The video could not be opened.")

    fps = info["fps"]
    width, height = info["width"], info["height"]
    line_y = height // 2
    step = max(1.0, fps / VIDEO_ANALYSIS_FPS)
    analysis_fps = fps / step
    max_frame_index = int(fps * VIDEO_MAX_SECONDS)
    expected_analyzed = max(1, int((info["frame_count"] or max_frame_index) / step))
    track_timeout = max(3, int(round(TRACK_MISSING_SECONDS * analysis_fps)))
    tracker = PlateTracker(start_conf=DETECTION_CONF, max_misses=track_timeout + 2)

    out_scale = min(1.0, VIDEO_ANNOTATED_MAX_WIDTH / width)
    out_w, out_h = int(width * out_scale) // 2 * 2, int(height * out_scale) // 2 * 2
    fourcc, ext, playable = pick_codec()
    ensure_dirs()
    output_path = os.path.join(PROCESSED_VIDEO_DIR, output_basename + (ext or ".mp4"))
    writer = cv2.VideoWriter(output_path, cv2.VideoWriter_fourcc(*fourcc), analysis_fps,
                             (out_w, out_h)) if fourcc else None
    if writer is not None and not writer.isOpened():
        writer = None

    st = {
        "matched": 0, "violations": 0, "manual_reviews": 0,
        "last_plate": "", "last_owner": "", "last_balance": "", "last_message": "",
        "detected": [], "skipped_already_processed": [],
    }
    final_plates, reviewed_plates = set(), set()
    aggregators = {}
    frame_idx, analyzed, dup_frames, ocr_calls, ocr_skipped_similar = -1, 0, 0, 0, 0
    truncated, decode_errors = False, 0
    prev_thumb, last_out = None, None
    ok_finished = False

    def save_crop(agg):
        if agg.best_crop is None:
            return ""
        path = f"{PROCESSED_VIDEO_DIR}/{uuid.uuid4()}_plate.jpg"
        cv2.imwrite(path, agg.best_crop, [cv2.IMWRITE_JPEG_QUALITY, 95])
        return path

    def finalize(track_id, agg):
        if agg.finalized:
            return
        agg.finalized = True
        if not agg.is_ready() and agg.best_crop is not None:
            logger.info(f"[Video] Track {track_id}: rescue OCR")
            agg.used_rescue = True
            agg.add_candidates(ocr_ensemble_read(agg.best_crop))
        plate, agreement, mean_conf, high = agg.assessment()
        if plate is None:
            logger.info(f"[Video] Track {track_id}: no valid plate read, dropped")
            return
        decision = anpr_policy.decide(plate, high, known_plates)
        logger.info(f"[Video] Track {track_id}: {plate} agree={agreement:.2f} conf={mean_conf:.2f} "
                    f"votes={len(agg.votes)} high={high} -> {decision.action}/{decision.reason_code}")

        if decision.action == anpr_policy.REGISTERED:
            key_plate = decision.matched_plate
            if key_plate in final_plates:
                return
            ledger_key = f"TOLL:{key_plate}"
        elif decision.action == anpr_policy.UNREGISTERED:
            key_plate = decision.plate
            if key_plate in final_plates:
                return
            ledger_key = f"VIOLATION:{key_plate}"
        elif decision.action == anpr_policy.MANUAL_REVIEW:
            key_plate = decision.plate
            if key_plate in final_plates or key_plate in reviewed_plates:
                return
            ledger_key = f"REVIEW:{key_plate}"
        else:
            return

        if ledger.is_done(ledger_key):
            st["skipped_already_processed"].append(key_plate)
            logger.info(f"[Video] {ledger_key} already recorded for this video in an earlier run - skipped")
            (final_plates if decision.action != anpr_policy.MANUAL_REVIEW else reviewed_plates).add(key_plate)
            return

        crop_path = save_crop(agg)
        ledger.begin(ledger_key, {"track": track_id, "evidence": crop_path})

        if decision.action == anpr_policy.REGISTERED:
            final_plates.add(key_plate)
            vehicle = get_vehicle_by_plate(key_plate)
            if vehicle is None:
                logger.warning(f"[Video] Matched plate {key_plate} not found in vehicles table")
                ledger.complete(ledger_key, {"result": "vehicle_missing"})
                return
            toll_result = deduct_toll(vehicle["plate_number"], calculate_toll(vehicle["vehicle_type"]))
            ledger.complete(ledger_key, {"result": toll_result.get("message")})
            st["matched"] += 1
            st["last_plate"], st["last_owner"] = vehicle["plate_number"], vehicle["owner_name"]
            st["last_balance"] = (toll_result["remaining_balance"] if toll_result.get("success")
                                  else vehicle["balance"])
            st["last_message"] = toll_result.get("message", "")
            entry = {"plate_number": vehicle["plate_number"], "owner_name": vehicle["owner_name"]}
            if toll_result.get("success"):
                entry.update(status="MATCHED", message=st["last_message"])
            else:
                entry.update(status="VIOLATION", reason=st["last_message"])
            st["detected"].append(entry)

        elif decision.action == anpr_policy.UNREGISTERED:
            final_plates.add(key_plate)
            anpr_policy.record_unregistered(decision, crop_path)
            ledger.complete(ledger_key)
            st["violations"] += 1
            st.update(last_plate=key_plate, last_owner="UNKNOWN", last_balance="-", last_message="VIOLATION")
            st["detected"].append({"plate_number": key_plate, "status": "VIOLATION",
                                   "reason": "Vehicle not registered in database"})

        else:
            reviewed_plates.add(key_plate)
            anpr_policy.record_manual_review(decision, crop_path)
            ledger.complete(ledger_key)
            st["manual_reviews"] += 1
            st["detected"].append({"plate_number": key_plate, "status": "MANUAL_REVIEW",
                                   "reason": decision.message,
                                   "closest_match": decision.matched_plate})

    try:
        next_sample = 0.0
        while True:
            if stop_event is not None and stop_event.is_set():
                raise JobInterrupted()
            if not cap.grab():
                break
            frame_idx += 1
            if frame_idx > max_frame_index:
                truncated = True
                break
            if frame_idx < next_sample:
                continue
            next_sample += step
            ok, frame = cap.retrieve()
            if not ok or frame is None:
                decode_errors += 1
                if decode_errors >= MAX_CONSECUTIVE_DECODE_ERRORS:
                    logger.warning("[Video] too many consecutive decode errors - stopping early")
                    truncated = True
                    break
                continue
            decode_errors = 0
            analyzed += 1

            gray_full = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            thumb = cv2.resize(gray_full, (64, 36), interpolation=cv2.INTER_AREA)
            if prev_thumb is not None and cv2.absdiff(thumb, prev_thumb).mean() < DUPLICATE_FRAME_DIFF:
                dup_frames += 1
                if writer is not None and last_out is not None:
                    writer.write(last_out)
                continue
            prev_thumb = thumb

            results = model(frame, conf=TRACKER_INPUT_CONF, imgsz=DETECT_IMGSZ, verbose=False)
            out = cv2.resize(frame, (out_w, out_h), interpolation=cv2.INTER_AREA) if writer is not None else None
            seen = set()
            dets = []
            for b in results[0].boxes:
                x1, y1, x2, y2 = map(int, b.xyxy[0])
                x1, y1, x2, y2 = max(0, x1), max(0, y1), min(width, x2), min(height, y2)
                if x2 > x1 and y2 > y1:
                    dets.append((x1, y1, x2, y2, float(b.conf)))
            for track_id, (x1, y1, x2, y2, conf) in tracker.update(dets):
                if conf < DETECTION_CONF:
                    # Weak detection of an existing track: keep the track
                    # alive, but don't use this crop as OCR evidence.
                    if track_id in aggregators:
                        seen.add(track_id)
                        aggregators[track_id].frames_missing = 0
                    continue
                px, py = int((x2 - x1) * CROP_PAD_RATIO), int((y2 - y1) * CROP_PAD_RATIO)
                crop = frame[max(0, y1 - py):min(height, y2 + py), max(0, x1 - px):min(width, x2 + px)]
                if crop.size == 0:
                    continue
                h, w = crop.shape[:2]
                if w < MIN_PLATE_W or h < MIN_PLATE_H or not (ASPECT_RATIO_RANGE[0] <= w / h <= ASPECT_RATIO_RANGE[1]):
                    continue
                seen.add(track_id)
                agg = aggregators.get(track_id)
                if agg is None:
                    agg = aggregators[track_id] = TrackAggregator(track_id)
                agg.frames_missing = 0
                if out is not None:
                    s = out_scale
                    cv2.rectangle(out, (int(x1 * s), int(y1 * s)), (int(x2 * s), int(y2 * s)), (0, 255, 0), 2)
                    cv2.putText(out, f"ID:{track_id} {conf:.2f}", (int(x1 * s), max(16, int(y1 * s) - 6)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 1)
                if agg.finalized or agg.evidence_locked:
                    continue
                aligned = deskew_plate(crop.copy())
                gray = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY)
                sharpness = variance_of_laplacian(gray)
                agg.consider_crop(aligned, sharpness)
                if agg.should_run_ocr():
                    h_now = _dhash(gray)
                    if agg.last_ocr_hash is not None and bin(h_now ^ agg.last_ocr_hash).count("1") <= SIMILAR_CROP_HAMMING:
                        ocr_skipped_similar += 1
                    else:
                        agg.last_ocr_hash = h_now
                        agg.frames_since_ocr = 0
                        ocr_calls += 1
                        agg.add_candidates(ocr_read_adaptive(aligned, precomputed_sharpness=sharpness))
                        agg.maybe_lock_evidence()
                else:
                    agg.frames_since_ocr += 1
                if (y1 + y2) // 2 > line_y + TOLL_LINE_MARGIN:
                    agg.crossed_line = True
                    if agg.is_ready():
                        finalize(track_id, agg)

            for track_id, agg in list(aggregators.items()):
                if track_id in seen:
                    continue
                agg.frames_missing += 1
                if agg.frames_missing > track_timeout:
                    finalize(track_id, agg)
                    del aggregators[track_id]
                    tracker.drop(track_id)

            if out is not None:
                ly = int(line_y * out_scale)
                cv2.line(out, (0, ly), (out_w, ly), (0, 0, 255), 2)
                for i, txt in enumerate((f"Time {frame_idx / fps:6.1f}s",
                                         f"Plate: {st['last_plate']}", f"Owner: {st['last_owner']}",
                                         f"Balance: {st['last_balance']}", str(st['last_message']))):
                    cv2.putText(out, txt, (12, 24 + 22 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
                writer.write(out)
                last_out = out

            if analyzed % 25 == 0:
                release_memory()
            if progress_cb is not None and analyzed % 10 == 0:
                progress_cb(min(99, int(100 * analyzed / expected_analyzed)), analyzed, expected_analyzed)

        for track_id, agg in list(aggregators.items()):
            finalize(track_id, agg)
        ok_finished = True
    finally:
        cap.release()
        if writer is not None:
            writer.release()
        release_memory()
        if not ok_finished:
            remove_quietly(output_path)

    has_video = writer is not None and os.path.exists(output_path) and os.path.getsize(output_path) > 0
    if not has_video:
        remove_quietly(output_path)
    return {
        "success": True,
        "total_frames": frame_idx + 1,
        "analyzed_frames": analyzed,
        "duplicate_frames_skipped": dup_frames,
        "ocr_calls": ocr_calls,
        "ocr_skipped_similar_crops": ocr_skipped_similar,
        "fps": round(fps, 2),
        "analysis_fps": round(analysis_fps, 2),
        "resolution": f"{width}x{height}",
        "duration_seconds": round((frame_idx + 1) / fps, 2),
        "truncated": truncated,
        "matched": st["matched"],
        "violations": st["violations"],
        "manual_reviews": st["manual_reviews"],
        "processed_video": output_path if has_video else "",
        "browser_playable": bool(has_video and playable),
        "detected_vehicles": st["detected"],
        "skipped_already_processed": st["skipped_already_processed"],
        "processing_seconds": round(time.time() - t_start, 1),
    }
