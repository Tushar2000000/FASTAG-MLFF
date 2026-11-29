"""
Image ANPR pipeline + shared OCR primitives used by the video pipeline.

Image flow (scan_anpr):
  1. Load the validated upload with Pillow (EXIF orientation applied,
     memory bounded by the 40 MP limit).
  2. Detect plates on a reduced copy (<= IMAGE_DETECT_MAX_SIDE); retry at a
     higher detector resolution for large photos with small plates.
  3. Crop each candidate box (top 3) from the FULL-resolution original,
     with padding, from a clean image (annotations go on a separate copy).
  4. Normalize the crop to a standard character height (small crops are
     enlarged, large crops are SHRUNK), then run a short OCR cascade that
     stops as soon as a confident, format-valid read is found:
        T1 PaddleOCR on CLAHE grayscale        T2 Paddle recognizer only
        T3 Paddle on rectified + sharpened     T4 Paddle on Otsu binary
        T5 EasyOCR (last resort)
  5. Validate/normalize with plate_text, score confidence, and hand the
     result to anpr_policy, the only place allowed to create tolls,
     violations or manual reviews.
"""
import hashlib
import threading
import time
import uuid
from collections import OrderedDict, namedtuple

import cv2
import easyocr
import numpy as np
from paddleocr import PaddleOCR
from PIL import Image
from rapidfuzz import process
from ultralytics import YOLO

from app.database.db import get_all_plate_numbers, get_vehicle_by_plate
from app.services import anpr_policy
from app.services.anpr_config import (
    DETECTION_HIGH_CONFIDENCE, IMAGE_ANNOTATED_MAX_SIDE, IMAGE_DETECT_MAX_SIDE,
    IMAGE_SLOT_TIMEOUT, MIN_HIGH_CONF_PLATE_HEIGHT, OCR_AGREEMENT_CONFIDENCE,
    OCR_HIGH_CONFIDENCE, OCR_RIVAL_CONFIDENCE, UNREGISTERED_MAX_SCORE,
)
from app.services.image_io import ImageValidationError, load_image_rgb
from app.services.plate_text import (  # re-exported for existing importers
    STATE_CODES, is_ambiguous_format, is_short_number, is_valid_indian_plate, line_combinations,
    normalize_plate_candidate, normalize_plate_detailed, strip_noise,
)
from app.utils.logger import logger
from app.utils.memory import release_memory
from app.utils.storage import PROCESSED_DIR, ensure_dirs

# --------------------------------------------------------------------- models
model = YOLO("ai_models/best.pt")
paddle = PaddleOCR(lang="en", use_angle_cls=True, show_log=False)
easy = easyocr.Reader(["en"], gpu=False)

# PaddleOCR / EasyOCR instances are not thread-safe. Image scans and the
# video worker share them, so every OCR call goes through this lock.
OCR_LOCK = threading.Lock()
# One image scan at a time: bounds peak memory on the 2 GB host.
_IMAGE_SLOT = threading.BoundedSemaphore(1)

_ALNUM = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
DETECT_CONF = 0.25
MAX_BOXES = 3
CROP_PAD_X, CROP_PAD_Y = 0.06, 0.12
MIN_CROP_W, MIN_CROP_H = 30, 10
IMAGE_OCR_BUDGET_SECONDS = 30

Candidate = namedtuple("Candidate", "plate conf engine tag raw subs")


# ============================================================ OCR primitives
def _order_rows(items):
    """items: (text, conf, x, y, h). Group into rows top-to-bottom, join each
    row left-to-right. Returns [(row_text, row_conf)]."""
    if not items:
        return []
    items = sorted(items, key=lambda t: t[3])
    rows = []
    for it in items:
        if rows and abs(it[3] - rows[-1]["y"]) < 0.5 * max(it[4], rows[-1]["h"]):
            rows[-1]["items"].append(it)
        else:
            rows.append({"y": it[3], "h": it[4], "items": [it]})
    out = []
    for r in rows:
        parts = sorted(r["items"], key=lambda t: t[2])
        out.append(("".join(p[0] for p in parts), min(p[1] for p in parts)))
    return out


# PaddleOCR keeps internal buffers for every new input shape it sees, so
# variable-width crops made its memory grow with each new width (+100 MB
# steps measured). Padding OCR inputs to a few fixed sizes bounds the set
# of shapes, so memory plateaus early. Padding is on the right/bottom with
# replicated edge pixels: no new edges, text coordinates unchanged.
_PAD_WIDTHS = (256, 384, 512, 640, 768, 896, 960)
_PAD_HEIGHTS = (96, 192)


def _bucket_pad(img):
    h, w = img.shape[:2]
    tw = next((b for b in _PAD_WIDTHS if b >= w), w)
    th = next((b for b in _PAD_HEIGHTS if b >= h), h)
    if (tw, th) == (w, h):
        return img
    return cv2.copyMakeBorder(img, 0, th - h, 0, tw - w, cv2.BORDER_REPLICATE)


def _paddle_rows(img, det=True):
    img = _bucket_pad(img)
    with OCR_LOCK:
        res = paddle.ocr(img, det=det, cls=False)
    if not res or res[0] is None:
        return []
    page = res[0]
    if not det:
        out = []
        for item in page:
            if isinstance(item, (list, tuple)) and len(item) == 2 and isinstance(item[0], str):
                out.append((item[0], float(item[1])))
        return out
    items = []
    for box, (text, conf) in page:
        pts = np.asarray(box, dtype=float)
        items.append((text, float(conf), pts[:, 0].min(), pts[:, 1].mean(),
                      pts[:, 1].max() - pts[:, 1].min()))
    return _order_rows(items)


def _easy_rows(img):
    img = _bucket_pad(img)
    with OCR_LOCK:
        res = easy.readtext(img, allowlist=_ALNUM, paragraph=False)
    items = []
    for box, text, conf in res:
        pts = np.asarray(box, dtype=float)
        items.append((text, float(conf), pts[:, 0].min(), pts[:, 1].mean(),
                      pts[:, 1].max() - pts[:, 1].min()))
    return _order_rows(items)


def _candidates(rows, engine, tag):
    """All format-valid plates obtainable from OCR rows (single rows and
    rows joined for two-line plates). Confidence is the weakest row's,
    reduced slightly for every character correction needed."""
    out = []
    texts = [r[0] for r in rows]
    confs = [r[1] for r in rows]
    combos = [(t, c) for t, c in zip(texts, confs)]
    for i in range(len(rows) - 1):
        combos.append((texts[i] + texts[i + 1], min(confs[i], confs[i + 1])))
    if len(rows) > 2:
        combos.append(("".join(texts), min(confs)))
    for raw, conf in combos:
        plate, subs = normalize_plate_detailed(raw)
        if plate:
            out.append(Candidate(plate, conf * (0.97 ** subs), engine, tag, raw, subs))
    return out


# ========================================================== crop processing
def variance_of_laplacian(gray_image):
    return cv2.Laplacian(gray_image, cv2.CV_64F).var()


def normalize_crop(crop_bgr):
    """Resize a plate crop to a standard character height. Enlarges small
    crops and shrinks large ones, so filters and OCR always see characters
    of a predictable size (and memory never grows with photo resolution)."""
    h, w = crop_bgr.shape[:2]
    if h == 0 or w == 0:
        return crop_bgr
    two_row = (w / h) < 2.6
    target_h = 180 if two_row else 96
    scale = min(target_h / h, 4.0, float(_PAD_WIDTHS[-1]) / w)
    if abs(scale - 1.0) < 0.05:
        return crop_bgr
    interp = cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA
    return cv2.resize(crop_bgr, None, fx=scale, fy=scale, interpolation=interp)


def deskew_plate(image):
    """Rotate a tilted plate level using its outline. Leaves the crop
    untouched when the estimate is unreliable."""
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        edges = cv2.dilate(cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150),
                           np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return image
        largest = max(contours, key=cv2.contourArea)
        if cv2.contourArea(largest) < 0.2 * gray.shape[0] * gray.shape[1]:
            return image
        (_, _), (rw, rh), angle = cv2.minAreaRect(largest)
        if rw < rh:
            angle -= 90
        if angle < -45:
            angle += 90
        if angle > 45:
            angle -= 90
        if abs(angle) < 1.0 or abs(angle) > 20:
            return image
        h, w = image.shape[:2]
        M = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
        return cv2.warpAffine(image, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except Exception:
        return image


def _order_quad(pts):
    pts = pts.reshape(4, 2).astype(np.float32)
    s, d = pts.sum(1), np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)], pts[np.argmax(s)], pts[np.argmax(d)]], np.float32)


def rectify_plate(image):
    """Perspective-correct the plate when its four corners are clearly
    visible; otherwise fall back to rotation-only deskew."""
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(cv2.bilateralFilter(gray, 7, 50, 50), 40, 140)
        edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=1)
        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        h, w = gray.shape
        for c in sorted(contours, key=cv2.contourArea, reverse=True)[:3]:
            if cv2.contourArea(c) < 0.35 * w * h:
                break
            approx = cv2.approxPolyDP(c, 0.03 * cv2.arcLength(c, True), True)
            if len(approx) == 4 and cv2.isContourConvex(approx):
                q = _order_quad(approx)
                tw = int(max(np.linalg.norm(q[1] - q[0]), np.linalg.norm(q[2] - q[3])))
                th = int(max(np.linalg.norm(q[3] - q[0]), np.linalg.norm(q[2] - q[1])))
                if tw < 20 or th < 8 or not (1.0 < tw / th < 8.0):
                    continue
                dst = np.array([[0, 0], [tw - 1, 0], [tw - 1, th - 1], [0, th - 1]], np.float32)
                return cv2.warpPerspective(image, cv2.getPerspectiveTransform(q, dst), (tw, th),
                                           flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except Exception:
        pass
    return deskew_plate(image)


def _clahe_gray(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)


def _sharpened(bgr):
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.bilateralFilter(gray, 5, 50, 50)
    gray = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(gray)
    blur = cv2.GaussianBlur(gray, (0, 0), sigmaX=2)
    return cv2.addWeighted(gray, 1.6, blur, -0.6, 0)


def _binary(gray):
    """Otsu binarization (global, so stroke interiors are never hollowed
    out like a fixed-size adaptive threshold does). Inverted when the plate
    has light characters on a dark background."""
    _, bw = cv2.threshold(cv2.GaussianBlur(gray, (3, 3), 0), 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    if bw.mean() < 110:
        bw = cv2.bitwise_not(bw)
    return bw


# =============================================================== OCR cascade
def _tiers(crop_bgr):
    """Yield (tag, thunk) in increasing cost. Variants are built lazily."""
    norm = normalize_crop(crop_bgr)
    two_row = norm.shape[1] / max(1, norm.shape[0]) < 2.6
    cache = {}

    def clahe():
        if "clahe" not in cache:
            cache["clahe"] = _clahe_gray(norm)
        return cache["clahe"]

    def rect_sharp():
        if "rect" not in cache:
            cache["rect"] = _sharpened(normalize_crop(rectify_plate(norm)))
        return cache["rect"]

    yield "t1_paddle_clahe", lambda: _candidates(_paddle_rows(clahe()), "Paddle", "t1_paddle_clahe")
    if not two_row:
        yield "t2_paddle_rec", lambda: _candidates(_paddle_rows(clahe(), det=False), "Paddle", "t2_paddle_rec")
    yield "t3_paddle_rectified", lambda: _candidates(_paddle_rows(rect_sharp()), "Paddle", "t3_paddle_rectified")
    yield "t4_paddle_binary", lambda: _candidates(_paddle_rows(_binary(rect_sharp())), "Paddle", "t4_paddle_binary")
    yield "t5_easyocr", lambda: _candidates(_easy_rows(rect_sharp()), "Easy", "t5_easyocr")


def assess_candidates(cands):
    """
    Pick the best plate and decide HIGH vs LOW confidence (see anpr_config).
    HIGH needs two independent agreeing reads (one >= OCR_HIGH_CONFIDENCE),
    no competing plate reading, and a full 4-digit number. The plate-size
    requirement is applied by analyze_image, which knows the crop size.
    """
    if not cands:
        return None
    by_plate = {}
    for c in cands:
        by_plate.setdefault(c.plate, []).append(c)

    def support(lst):
        return len({c.tag for c in lst if c.conf >= OCR_AGREEMENT_CONFIDENCE})

    def rank(p):
        lst = by_plate[p]
        return (support(lst), max(c.conf for c in lst))

    ranked = sorted(by_plate, key=rank, reverse=True)
    best = ranked[0]
    lst = by_plate[best]
    best_c = max(lst, key=lambda c: c.conf)
    sup = support(lst)
    rivals = [p for p in ranked[1:] if max(c.conf for c in by_plate[p]) >= OCR_RIVAL_CONFIDENCE]
    high = (sup >= 2 and best_c.conf >= OCR_HIGH_CONFIDENCE and not rivals
            and not is_ambiguous_format(best))
    return {
        "text": best,
        "confidence": round(best_c.conf * 100, 2),
        "engine": best_c.engine,
        "tier": best_c.tag,
        "raw": best_c.raw,
        "support": sup,
        "high_confidence": bool(high),
        "rival": rivals[0] if rivals else None,
        "candidates": sorted({(c.plate, round(c.conf * 100, 1), c.tag) for c in cands},
                             key=lambda t: -t[1])[:8],
    }


_OCR_CACHE = OrderedDict()
_OCR_CACHE_SIZE = 64
_OCR_CACHE_LOCK = threading.Lock()


def read_plate_robust(crop_bgr):
    """OCR one plate crop with early stopping. Results are cached by crop
    content so the same crop is never OCR'd twice."""
    if crop_bgr is None or crop_bgr.size == 0:
        return None, []
    key = hashlib.sha1(crop_bgr.tobytes()).hexdigest() + str(crop_bgr.shape)
    with _OCR_CACHE_LOCK:
        if key in _OCR_CACHE:
            _OCR_CACHE.move_to_end(key)
            return _OCR_CACHE[key]
    cands, raw_seen = [], []
    for tag, run in _tiers(crop_bgr):
        try:
            found = run()
        except Exception as e:
            logger.warning(f"[ANPR] OCR tier {tag} failed: {e}")
            continue
        cands.extend(found)
        raw_seen.extend(c.raw for c in found)
        verdict = assess_candidates(cands)
        if verdict and verdict["high_confidence"]:
            break
    result = (assess_candidates(cands), raw_seen)
    with _OCR_CACHE_LOCK:
        _OCR_CACHE[key] = result
        if len(_OCR_CACHE) > _OCR_CACHE_SIZE:
            _OCR_CACHE.popitem(last=False)
    return result


# ================================================================ detection
def _detect_boxes(pil_img):
    """Detect on a reduced copy; return boxes in full-resolution coords."""
    W, H = pil_img.size
    scale = min(1.0, IMAGE_DETECT_MAX_SIDE / max(W, H))
    if scale < 1.0:
        small = pil_img.resize((max(1, round(W * scale)), max(1, round(H * scale))),
                               Image.BILINEAR, reducing_gap=2.0)
    else:
        small = pil_img
    small_bgr = cv2.cvtColor(np.asarray(small), cv2.COLOR_RGB2BGR)

    def run(imgsz):
        res = model(small_bgr, imgsz=imgsz, conf=DETECT_CONF, verbose=False)[0].boxes
        out = []
        for b in res:
            x1, y1, x2, y2 = (float(v) / scale for v in b.xyxy[0])
            out.append((float(b.conf), x1, y1, x2, y2))
        return out

    boxes = run(640)
    if not boxes and max(small_bgr.shape[:2]) > 1000:
        boxes = run(1280)  # large photo, small plate
    if not boxes:
        # Dark / low-contrast photo: the detector misses plates it would find
        # in a normally exposed image. Retry on a brightness-corrected copy
        # (boxes are still mapped back to and cropped from the original).
        gray_mean = float(cv2.cvtColor(small_bgr, cv2.COLOR_BGR2GRAY).mean())
        if gray_mean < 100:
            gamma = max(0.3, min(0.8, np.log(115 / 255) / np.log(max(gray_mean, 1) / 255)))
            lut = np.array([((i / 255.0) ** gamma) * 255 for i in range(256)], np.uint8)
            lab = cv2.cvtColor(cv2.LUT(small_bgr, lut), cv2.COLOR_BGR2LAB)
            lab[..., 0] = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(lab[..., 0])
            original_small = small_bgr
            small_bgr = cv2.cvtColor(lab, cv2.COLOR_LAB2BGR)
            boxes = run(640)
            small_bgr = original_small
    plausible = []
    for conf, x1, y1, x2, y2 in sorted(boxes, reverse=True):
        w, h = x2 - x1, y2 - y1
        if w <= 0 or h <= 0 or not (0.9 <= w / h <= 8.5):
            continue
        plausible.append((conf, x1, y1, x2, y2))
    return plausible[:MAX_BOXES], small_bgr, scale


def _crop(pil_img, box):
    W, H = pil_img.size
    _, x1, y1, x2, y2 = box
    px, py = (x2 - x1) * CROP_PAD_X, (y2 - y1) * CROP_PAD_Y
    rect = (max(0, int(x1 - px)), max(0, int(y1 - py)), min(W, int(x2 + px)), min(H, int(y2 + py)))
    crop = np.asarray(pil_img.crop(rect))
    return cv2.cvtColor(crop, cv2.COLOR_RGB2BGR), (int(x1), int(y1), int(x2), int(y2))


def _save_evidence(small_bgr, scale, boxes, chosen_idx, crop_bgr, label):
    """Annotated image (reduced size, boxes drawn on a copy) + clean crop."""
    ensure_dirs()
    token = str(uuid.uuid4())
    annotated = small_bgr.copy()
    h, w = annotated.shape[:2]
    s2 = min(1.0, IMAGE_ANNOTATED_MAX_SIDE / max(h, w))
    if s2 < 1.0:
        annotated = cv2.resize(annotated, (int(w * s2), int(h * s2)), interpolation=cv2.INTER_AREA)
    k = scale * s2
    thick = max(2, int(round(max(annotated.shape[:2]) / 500)))
    for i, (conf, x1, y1, x2, y2) in enumerate(boxes):
        color = (0, 255, 0) if i == chosen_idx else (0, 165, 255)
        p1, p2 = (int(x1 * k), int(y1 * k)), (int(x2 * k), int(y2 * k))
        cv2.rectangle(annotated, p1, p2, color, thick)
        if i == chosen_idx and label:
            cv2.putText(annotated, label, (p1[0], max(20, p1[1] - 8)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6 * thick / 2 + 0.3, color, thick)
    annotated_path = f"{PROCESSED_DIR}/{token}.jpg"
    cv2.imwrite(annotated_path, annotated, [cv2.IMWRITE_JPEG_QUALITY, 90])
    crop_path = ""
    if crop_bgr is not None:
        crop_path = f"{PROCESSED_DIR}/{token}_plate.jpg"
        cv2.imwrite(crop_path, crop_bgr, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return annotated_path, crop_path


# ================================================================ image scan
def _fail(code, message, **extra):
    out = {"success": False, "error_code": code, "message": message}
    out.update(extra)
    return out


def scan_anpr(image_path=None, frame=None):
    """Public entry point (signature unchanged). Never raises."""
    if not _IMAGE_SLOT.acquire(timeout=IMAGE_SLOT_TIMEOUT):
        return _fail("BUSY", "The ANPR engine is busy with another image. Please try again in a moment.")
    try:
        return _scan_anpr_impl(image_path, frame)
    except ImageValidationError as e:
        return e.to_response()
    except Exception:
        logger.exception("[ANPR] Unexpected error during image scan")
        return _fail("PROCESSING_ERROR", "An internal error occurred while processing the image. Please try again.")
    finally:
        release_memory()
        _IMAGE_SLOT.release()


def analyze_image(pil_img):
    """
    Detection + OCR for one image, with NO side effects (no files, no DB).
    Used by scan_anpr and by the accuracy benchmark, so both measure the
    exact same logic.
    """
    boxes, small_bgr, scale = _detect_boxes(pil_img)
    out = {"boxes": boxes, "small_bgr": small_bgr, "scale": scale, "best": None,
           "best_idx": 0, "crop": None, "raw": [], "too_small": 0, "det_conf": 0.0}
    t0 = time.time()
    for i, box in enumerate(boxes):
        if i > 0 and time.time() - t0 > IMAGE_OCR_BUDGET_SECONDS:
            # Bound worst-case latency (e.g. many false boxes on a photo with
            # no plate); the most confident boxes are always tried first.
            break
        crop, (x1, y1, x2, y2) = _crop(pil_img, box)
        if (x2 - x1) < MIN_CROP_W or (y2 - y1) < MIN_CROP_H:
            out["too_small"] += 1
            continue
        verdict, raw = read_plate_robust(crop)
        out["raw"].extend(raw)
        if verdict and (y2 - y1) < MIN_HIGH_CONF_PLATE_HEIGHT:
            # Too few pixels to trust even a unanimous read.
            verdict = dict(verdict, high_confidence=False, small_plate=True)
        best = out["best"]
        if verdict and (best is None or (verdict["high_confidence"], verdict["confidence"])
                        > (best["high_confidence"], best["confidence"])):
            out.update(best=verdict, best_idx=i, crop=crop)
        if out["best"] and out["best"]["high_confidence"]:
            break
        if out["crop"] is None:
            out.update(best_idx=i, crop=crop)
    if boxes:
        out["det_conf"] = boxes[out["best_idx"]][0]
        b = boxes[out["best_idx"]]
        out["plate_px"] = (int(b[3] - b[1]), int(b[4] - b[2]))  # (w, h) in the original image
    out["high_confidence"] = bool(out["best"] and out["best"]["high_confidence"]
                                  and out["det_conf"] >= DETECTION_HIGH_CONFIDENCE)
    return out


def _scan_anpr_impl(image_path, frame):
    start = time.time()
    if frame is not None:
        pil_img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    else:
        pil_img = load_image_rgb(image_path)

    try:
        a = analyze_image(pil_img)
    finally:
        if frame is None:
            pil_img.close()

    boxes, small_bgr, scale = a["boxes"], a["small_bgr"], a["scale"]
    if not boxes:
        return _fail("NO_PLATE_DETECTED",
                     "No number plate was detected in the image. Make sure the plate is clearly visible.")
    best, best_idx, best_crop, best_raw, too_small = a["best"], a["best_idx"], a["crop"], a["raw"], a["too_small"]
    det_conf = a["det_conf"]
    label = best["text"] if best else ""
    annotated_path, crop_path = _save_evidence(small_bgr, scale, boxes, best_idx, best_crop, label)

    if best is None:
        if too_small == len(boxes):
            return _fail("PLATE_TOO_SMALL",
                         "A number plate was found but it is too small to read. Use a closer or higher-resolution photo.",
                         processed_image=annotated_path)
        guess = max(best_raw, key=len) if best_raw else ""
        return _fail("PLATE_UNREADABLE",
                     "A number plate was detected but its text could not be read as a valid registration number.",
                     processed_image=annotated_path, raw_text=strip_noise(guess)[:20])

    high = a["high_confidence"]
    decision = anpr_policy.decide(best["text"], high, get_all_plate_numbers())
    logger.info(f"[ANPR] image={image_path} plate={best['text']} ocr={best['confidence']} "
                f"tier={best['tier']} det={det_conf:.2f} high={high} -> {decision.action}/{decision.reason_code}")

    if decision.action == anpr_policy.REGISTERED:
        vehicle = get_vehicle_by_plate(decision.matched_plate)
        if vehicle is None:
            return _fail("VEHICLE_NOT_FOUND", "Vehicle Not Found in Database")
        return {
            "success": True,
            "processing_time": round(time.time() - start, 2),
            "yolo_confidence": round(det_conf * 100, 2),
            "ocr_text": best["text"],
            "ocr_confidence": best["confidence"],
            "matched_plate": decision.matched_plate,
            "rapidfuzz_score": decision.score,
            "annotated_image": annotated_path,
            "processed_image": annotated_path,
            "original_image": "/" + image_path if image_path else "",
            "cropped_plate": crop_path,
            "vehicle": vehicle,
        }

    if decision.action == anpr_policy.UNREGISTERED:
        anpr_policy.record_unregistered(decision, annotated_path)
        return {
            "success": False,
            "status": "UNKNOWN",
            "verification": "VIOLATION",
            "message": decision.message,
            "plate_number": decision.plate,
            "ocr_plate": decision.plate,
            "closest_match": decision.matched_plate,
            "confidence": decision.score,
            "ocr_confidence": best["confidence"],
            "processed_image": annotated_path,
        }

    if decision.action == anpr_policy.MANUAL_REVIEW:
        anpr_policy.record_manual_review(decision, annotated_path)
        return {
            "success": False,
            "status": "MANUAL_REVIEW",
            "verification": "MANUAL REVIEW",
            "error_code": decision.reason_code,
            "message": decision.message,
            "plate_number": decision.plate,
            "ocr_plate": decision.plate,
            "closest_match": decision.matched_plate,
            "confidence": decision.score,
            "ocr_confidence": best["confidence"],
            "processed_image": annotated_path,
        }

    return _fail("PLATE_MATCHING_FAILED", decision.message, plate_number=decision.plate,
                 processed_image=annotated_path)


# ================================================== helpers for video pipeline
def _as_tuples(cands):
    return [(c.plate, c.conf * 100.0, c.engine, c.tag) for c in cands]


def ocr_read_adaptive(plate_bgr, high_conf_threshold=70.0, precomputed_sharpness=None):
    """Fast per-frame OCR for video: cascade with early stop on the first
    format-valid read >= high_conf_threshold (%). Skips blurred crops.
    Returns [(text, confidence_pct, engine, tag)]."""
    if plate_bgr is None or plate_bgr.size == 0:
        return []
    sharpness = precomputed_sharpness
    if sharpness is None:
        sharpness = variance_of_laplacian(cv2.cvtColor(plate_bgr, cv2.COLOR_BGR2GRAY))
    if sharpness < 40:
        return []
    out = []
    for tag, run in _tiers(plate_bgr):
        if tag == "t5_easyocr":
            break  # EasyOCR is reserved for the per-track rescue pass
        try:
            found = run()
        except Exception as e:
            logger.warning(f"[Video-OCR] {tag} failed: {e}")
            continue
        out.extend(found)
        if any(c.conf * 100 >= high_conf_threshold for c in found):
            break
    return _as_tuples(out)


def ocr_ensemble_read(plate_bgr):
    """Full cascade (all tiers, both engines) - used once per track as a
    rescue when quick per-frame evidence was insufficient."""
    if plate_bgr is None or plate_bgr.size == 0:
        return []
    out = []
    for tag, run in _tiers(plate_bgr):
        try:
            out.extend(run())
        except Exception as e:
            logger.warning(f"[Video-OCR] {tag} failed: {e}")
    return _as_tuples(out)


def match_plate_against(ocr_text, known_plates):
    """Kept for backward compatibility; decisions now go through anpr_policy."""
    if not known_plates:
        return None
    matches = process.extract(ocr_text, known_plates, limit=5)
    if not matches:
        return None
    best = matches[0]
    if best[1] < UNREGISTERED_MAX_SCORE:
        return {"registered": False, "ocr_plate": ocr_text, "candidates": matches}
    return {"registered": True, "plate": best[0], "score": best[1], "candidates": matches}
