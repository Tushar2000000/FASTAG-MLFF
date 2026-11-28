from ultralytics import YOLO
import cv2
from paddleocr import PaddleOCR
import uuid
import time
import re
import os
import numpy as np
from app.database.db import add_manual_review
import easyocr
from rapidfuzz import process
from app.database.db import add_unknown_vehicle
from app.database.db import (
    get_all_plate_numbers,
    get_vehicle_by_plate
)
from app.database.db import create_unregistered_violation
from app.utils.logger import logger

# Load Models
model = YOLO("ai_models/best.pt")

paddle = PaddleOCR(
    lang="en",
    use_angle_cls=True
)

easy = easyocr.Reader(
    ['en'],
    gpu=False
)

def detect_plate(image_path):

    image = cv2.imread(image_path)

    results = model(image_path)

    boxes = results[0].boxes

    print("Detections:", len(boxes))

    if len(boxes) == 0:
        return None

    box = boxes[boxes.conf.argmax()]

    confidence = float(box.conf)

    x1, y1, x2, y2 = map(int, box.xyxy[0])

    cv2.rectangle(
        image,
        (x1, y1),
        (x2, y2),
        (0,255,0),
        3
    )

    filename = str(uuid.uuid4())

    annotated_path = f"processed/{filename}.jpg"

    crop_path = f"processed/{filename}_plate.jpg"

    cv2.imwrite(
        annotated_path,
        image
    )

    plate = image[y1:y2, x1:x2]
    

    cv2.imwrite(
        crop_path,
        plate
    )

    return {
        "cropped_path": crop_path,
        "annotated_path": annotated_path,
        "confidence": round(confidence*100,2)
    }
def detect_plate_from_frame(frame):

    results = model(frame)

    boxes = results[0].boxes

    if len(boxes) == 0:
        return None

    box = boxes[boxes.conf.argmax()]

    confidence = float(box.conf)

    x1, y1, x2, y2 = map(int, box.xyxy[0])

    cv2.rectangle(
        frame,
        (x1, y1),
        (x2, y2),
        (0,255,0),
        3
    )

    filename = str(uuid.uuid4())

    annotated_path = f"processed/{filename}.jpg"

    crop_path = f"processed/{filename}_plate.jpg"

    cv2.imwrite(
        annotated_path,
        frame
    )

    plate = frame[y1:y2, x1:x2]
    


    cv2.imwrite(
        crop_path,
        plate
    )

    return {

        "cropped_path": crop_path,

        "annotated_path": annotated_path,

        "confidence": round(confidence*100,2)

    }
def preprocess_plate(image_path):

    image = cv2.imread(image_path)

    if image is None:
        return None

    image = cv2.resize(
        image,
        None,
        fx=4,
        fy=4,
        interpolation=cv2.INTER_CUBIC
    )

    gray = cv2.cvtColor(
        image,
        cv2.COLOR_BGR2GRAY
    )

    gray = cv2.fastNlMeansDenoising(gray)

    clahe = cv2.createCLAHE(
        clipLimit=2.0,
        tileGridSize=(8,8)
    )

    gray = clahe.apply(gray)

    gray = cv2.adaptiveThreshold(
        gray,
        255,
        cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
        cv2.THRESH_BINARY,
        31,
        5
    )

    processed_path = image_path.replace(
        ".jpg",
        "_processed.jpg"
    )

    cv2.imwrite(
        processed_path,
        gray
    )

    return processed_path
def read_plate(cropped_plate_path):

    processed = preprocess_plate(cropped_plate_path)

    if processed is None:
        return None

    candidates = []

    # -------------------------------
    # PaddleOCR
    # -------------------------------

    try:

        paddle_result = paddle.ocr(
            processed,
            cls=True
        )

        if paddle_result and paddle_result[0]:

            for item in paddle_result[0]:

                text = item[1][0].upper()
                conf = float(item[1][1])

                text = "".join(
                    ch for ch in text
                    if ch.isalnum()
                )

                candidates.append((text, conf, "Paddle"))

    except Exception as e:

        print("Paddle Error :", e)

    # -------------------------------
    # EasyOCR
    # -------------------------------

    try:

        easy_result = easy.readtext(processed)

        for item in easy_result:

            text = item[1].upper()
            conf = float(item[2])

            text = "".join(
                ch for ch in text
                if ch.isalnum()
            )

            candidates.append((text, conf, "Easy"))

    except Exception as e:

        print("EasyOCR Error :", e)

    if len(candidates) == 0:
        return None

    cleaned = []

    states = [
        "DL","HR","UP","PB","RJ","UK","CH",
        "MP","MH","KA","TN","AP","TS","CG",
        "BR","WB","GJ","KL","AS","OD","JK"
    ]

    pattern = r"[A-Z]{2}[0-9]{1,2}[A-Z]{1,3}[0-9]{3,4}"

    for text, conf, engine in candidates:

        for word in [
            "LICENSEPLATE",
            "LICENSE",
            "PLATE",
            "INDIA",
            "IND"
        ]:
            text = text.replace(word, "")

        match = re.search(pattern, text)

        if match:
            text = match.group()

        if len(text) < 6:
            continue

        if not any(text.startswith(s) for s in states):
            continue

        cleaned.append((text, conf, engine))

    if len(cleaned) == 0:

        print("No valid OCR candidate")

        return None

    best = max(
        cleaned,
        key=lambda x: x[1]
    )

    print("="*60)
    print("OCR Candidates")
    for c in cleaned:
        print(c)
    print("="*60)

    return {

        "text": best[0],

        "confidence": round(best[1]*100,2),

        "engine": best[2]

    }
def match_plate(ocr_text):

    plates = get_all_plate_numbers()

    matches = process.extract(
        ocr_text,
        plates,
        limit=5
    )

    print("\n========== OCR Matching ==========")
    print("OCR :", ocr_text)

    for m in matches:
        print(m)

    if len(matches) == 0:
        return None

    best = matches[0]

    if best[1] < 75:

        return {
            "registered": False,
            "ocr_plate": ocr_text,
            "candidates": matches
        }

    return {

        "registered": True,

        "plate": best[0],

        "score": best[1],

        "candidates": matches

    }
def scan_anpr(image_path=None,frame=None):

    start = time.time()

    print("Starting ANPR Pipeline...")

    if frame is not None:

        detection = detect_plate_from_frame(frame)

    else:

        detection = detect_plate(image_path)

    if detection is None:
        return {
            "success": False,
            "message": "No Number Plate Detected"
        }

    ocr = read_plate(detection["cropped_path"])

    if ocr is None:
        return {
            "success": False,
            "message": "OCR Failed"
        }

    matched = match_plate(
    ocr["text"]
    )

    if matched is None:

        return {

            "success": False,

            "message": "Plate Matching Failed"

        }

    if not matched["registered"]:

        best = matched["candidates"][0]

    # Save Unknown Vehicle
        add_unknown_vehicle(

            matched["ocr_plate"],

            detection["annotated_path"],

            best[1]

        )

    # Save Manual Review
        add_manual_review(

            matched["ocr_plate"],

            best[0],

            best[1],

            detection["annotated_path"]

        )

    # Save Violation (same mechanism used by the video ANPR pipeline for
    # genuinely unregistered plates -- this is the single, exact call
    # site for this branch, and scan_anpr() runs at most once per
    # /scan-vehicle request, so there is no risk of a duplicate
    # violation row from one image scan)
        create_unregistered_violation(

            matched["ocr_plate"],

            "Vehicle not registered in database"

        )

        return {

            "success": False,

            "status": "UNKNOWN",

            "verification": "VIOLATION",

            "message": "Vehicle not registered in database",

            "plate_number": matched["ocr_plate"],

            "ocr_plate": matched["ocr_plate"],

            "closest_match": best[0],

            "confidence": best[1],

            "processed_image": detection["annotated_path"]

        }

    vehicle = get_vehicle_by_plate(matched["plate"])

    if vehicle is None:
        return {
            "success": False,
            "message": "Vehicle Not Found in Database"
        }

    end = time.time()

    return {
        "success": True,
        "processing_time": round(end - start, 2),
        "yolo_confidence": detection["confidence"],
        "ocr_text": ocr["text"],
        "ocr_confidence": ocr["confidence"],
        "matched_plate": matched["plate"],
        "rapidfuzz_score": matched["score"],
        "annotated_image": detection["annotated_path"],
        "processed_image": detection["annotated_path"],
        "original_image": "/" + image_path,
        "cropped_plate": detection["cropped_path"],
        "vehicle": vehicle
    }

# =====================================================================
# VIDEO PIPELINE HELPERS (ADDITIVE ONLY)
# =====================================================================
# Nothing above this line has been changed. detect_plate,
# detect_plate_from_frame, preprocess_plate, read_plate, match_plate and
# scan_anpr are byte-for-byte identical to before, so the image ANPR
# pipeline's behaviour is unaffected.
#
# Everything below is new and is used ONLY by app/services/video_service.py.
# It intentionally does not touch the functions above so there is zero
# risk of regressing the image pipeline.
# =====================================================================

# Decorative / frame text that YOLO plate crops sometimes include
# (holder frames, state emblems, "INDIA" text, dealer stickers, etc.)
# This is stripped BEFORE any regex extraction is attempted, which is
# what stops "INDIA" or "LICENSE PLATE" from ever being treated as part
# of a plate candidate.
BLACKLIST_TOKENS = [
    "LICENSEPLATE", "LICENSE", "PLATE", "NUMBER", "REGISTRATION",
    "REGISTERATION", "GOVERNMENT", "GOVT", "INDIA", "IND", "BHARAT",
    "TRANSPORT", "MOTOR", "VEHICLE", "ANDHRAPRADESH", "TAMILNADU",
]

STATE_CODES = [
    "AN", "AP", "AR", "AS", "BR", "CH", "CG", "DD", "DL", "DN", "GA",
    "GJ", "HR", "HP", "JH", "JK", "KA", "KL", "LA", "LD", "MH", "ML",
    "MN", "MP", "MZ", "NL", "OD", "OR", "PB", "PY", "RJ", "SK", "TN",
    "TR", "TS", "UK", "UP", "WB",
]

# Strict Indian plate format: SS DD LLL NNNN (fullmatch, not search -
# the old video code used re.search which happily matched an 8-char
# substring buried inside a longer noisy OCR string).
PLATE_REGEX = re.compile(r"^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}$")

_DIGIT_TO_LETTER = {"0": "O", "1": "I", "5": "S", "2": "Z", "8": "B", "6": "G"}
_LETTER_TO_DIGIT = {v: k for k, v in _DIGIT_TO_LETTER.items()}
_LETTER_TO_DIGIT.update({"D": "0", "Q": "0"})


def strip_noise_tokens(text):
    """Upper-case, strip non-alnum, remove known decorative/frame tokens."""
    cleaned = re.sub(r"[^A-Z0-9]", "", text.upper())
    for token in BLACKLIST_TOKENS:
        cleaned = cleaned.replace(token, "")
    return cleaned


def _fix_segment(segment, want_digit):
    out = []
    for ch in segment:
        if want_digit and ch in _LETTER_TO_DIGIT:
            out.append(_LETTER_TO_DIGIT[ch])
        elif (not want_digit) and ch in _DIGIT_TO_LETTER:
            out.append(_DIGIT_TO_LETTER[ch])
        else:
            out.append(ch)
    return "".join(out)


def normalize_plate_candidate(raw_text):
    """
    Recover a valid Indian plate from a noisy OCR string using
    POSITION-AWARE confusion correction (state letters vs RTO digits vs
    series letters vs the final 4 digits are corrected independently),
    instead of the old approach of a blind regex search over the whole
    string. Blind search is what let stray characters or an adjacent
    decorative word survive inside an "accepted" plate. Returns a valid
    plate string or None.
    """
    if not raw_text:
        return None

    text = strip_noise_tokens(raw_text)
    if not (8 <= len(text) <= 11):
        m = re.search(r"[A-Z0-9]{9,11}", text)
        if not m:
            return None
        text = m.group()

    n = len(text)
    state_len, num_len = 2, 4

    for rto_len in (2, 1):
        for series_len in (3, 2, 1, 0):
            if state_len + rto_len + series_len + num_len != n:
                continue

            state = text[0:state_len]
            rto = text[state_len:state_len + rto_len]
            series = text[state_len + rto_len: state_len + rto_len + series_len]
            number = text[n - num_len:]

            state_fixed = _fix_segment(state, want_digit=False)
            rto_fixed = _fix_segment(rto, want_digit=True)
            series_fixed = _fix_segment(series, want_digit=False)
            number_fixed = _fix_segment(number, want_digit=True)

            if state_fixed not in STATE_CODES:
                continue

            candidate = state_fixed + rto_fixed + series_fixed + number_fixed
            if PLATE_REGEX.match(candidate):
                return candidate

    return None


def is_valid_indian_plate(text):
    return bool(text and PLATE_REGEX.match(text))


def variance_of_laplacian(gray_image):
    """Blur/sharpness score - higher means sharper. Used to skip OCR on
    frames that are too motion-blurred to read reliably instead of
    manufacturing a confident wrong answer."""
    return cv2.Laplacian(gray_image, cv2.CV_64F).var()


def deskew_plate(image):
    """
    Plate alignment. Finds the plate's own bounding contour and rotates
    it level. Any failure, or a skew estimate outside a sane range,
    leaves the crop untouched -- this never distorts an already-good
    crop, it only helps genuinely tilted ones.
    """
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        edges = cv2.dilate(cv2.Canny(blur, 50, 150), np.ones((3, 3), np.uint8), iterations=1)

        contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if not contours:
            return image

        largest = max(contours, key=cv2.contourArea)
        if cv2.contourArea(largest) < 0.2 * gray.shape[0] * gray.shape[1]:
            return image

        angle = cv2.minAreaRect(largest)[-1]
        if angle < -45:
            angle = 90 + angle
        if abs(angle) < 1.0 or abs(angle) > 20:
            return image  # negligible or unreliable skew estimate

        h, w = image.shape[:2]
        M = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
        return cv2.warpAffine(image, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    except Exception:
        return image


_SR_MODEL = None
_SR_CHECKED = False


def _get_super_res_model():
    """
    Lazily loads an OpenCV DNN super-resolution model (FSRCNN x2) IF the
    weight file is bundled at ai_models/FSRCNN_x2.pb AND opencv-contrib's
    dnn_superres module is available. If either is missing, we silently
    fall back to Lanczos upscaling -- no runtime downloads, no crashes,
    fully Docker-safe either way.
    """
    global _SR_MODEL, _SR_CHECKED
    if _SR_CHECKED:
        return _SR_MODEL

    _SR_CHECKED = True
    model_path = "ai_models/FSRCNN_x2.pb"
    try:
        if hasattr(cv2, "dnn_superres") and os.path.exists(model_path):
            sr = cv2.dnn_superres.DnnSuperResImpl_create()
            sr.readModel(model_path)
            sr.setModel("fsrcnn", 2)
            _SR_MODEL = sr
    except Exception as e:
        logger.warning(f"[Video-OCR] Super-resolution model unavailable, using Lanczos fallback: {e}")
        _SR_MODEL = None

    return _SR_MODEL


def super_resolve(image, scale=2):
    sr = _get_super_res_model()
    if sr is not None:
        try:
            return sr.upsample(image)
        except Exception:
            pass
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LANCZOS4)


def enhance_plate_variants(plate_bgr):
    """
    Builds several independently-preprocessed versions of a plate crop.
    Different lighting/motion conditions favour different filters, so
    instead of committing to one fixed preprocessing chain (as the old
    code did), we generate a few variants and let OCR run on all of
    them -- the multi-frame voter downstream then reconciles the results.
    """
    variants = []
    if plate_bgr is None or plate_bgr.size == 0:
        return variants

    upscaled = super_resolve(plate_bgr, scale=2)
    gray = cv2.cvtColor(upscaled, cv2.COLOR_BGR2GRAY)
    denoised = cv2.fastNlMeansDenoising(gray, h=10)

    # Variant 1: CLAHE - handles glare / underexposed plates
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    v_clahe = clahe.apply(denoised)
    variants.append(v_clahe)

    # Variant 2: unsharp-mask sharpening. This is the practical stand-in
    # for "deblur" -- true blind deconvolution is unstable on compressed
    # video frames and tends to amplify compression artefacts, whereas an
    # unsharp mask reliably boosts character-edge contrast.
    gauss = cv2.GaussianBlur(v_clahe, (0, 0), sigmaX=3)
    sharpened = cv2.addWeighted(v_clahe, 1.5, gauss, -0.5, 0)
    variants.append(sharpened)

    # Variant 3: adaptive binary threshold - helps embossed/monospaced plates
    binary = cv2.adaptiveThreshold(
        sharpened, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 5
    )
    variants.append(binary)

    return variants


def ocr_ensemble_read(plate_bgr):
    """
    Runs PaddleOCR + EasyOCR across every preprocessing variant of a
    plate crop and returns every plausible, format-validated candidate
    as (text, confidence_percent, engine, variant_index).

    Deliberately does NOT pick a single winner (unlike read_plate(),
    which is correct for single-shot image scans) -- for video, the
    winner should emerge from evidence gathered across many frames by
    the track-level voter in video_service.py, not from one frame alone.

    Reuses the SAME `paddle` / `easy` model instances already loaded
    above for the image pipeline, so no extra OCR models are loaded and
    no extra RAM is used.
    """
    candidates = []
    if plate_bgr is None or plate_bgr.size == 0:
        return candidates

    gray_for_blur = cv2.cvtColor(plate_bgr, cv2.COLOR_BGR2GRAY)
    if variance_of_laplacian(gray_for_blur) < 40:
        # Too motion-blurred to trust -- skip this frame's evidence
        # entirely rather than feed OCR a frame that will likely produce
        # a confident WRONG answer.
        return candidates

    for idx, variant in enumerate(enhance_plate_variants(plate_bgr)):
        try:
            result = paddle.ocr(variant, cls=True)
            if result and result[0]:
                for item in result[0]:
                    normalized = normalize_plate_candidate(item[1][0])
                    if normalized:
                        candidates.append((normalized, float(item[1][1]) * 100, "Paddle", idx))
        except Exception as e:
            logger.warning(f"[Video-OCR] Paddle error: {e}")

        try:
            for item in easy.readtext(variant):
                normalized = normalize_plate_candidate(item[1])
                if normalized:
                    candidates.append((normalized, float(item[2]) * 100, "Easy", idx))
        except Exception as e:
            logger.warning(f"[Video-OCR] EasyOCR error: {e}")

    return candidates


def match_plate_against(ocr_text, known_plates):
    """
    Same matching semantics as match_plate(), but takes a pre-fetched
    plate list so video_service can call get_all_plate_numbers() ONCE
    per video instead of once per candidate/frame -- removing a large,
    avoidable source of per-frame DB latency that contributed to
    unstable video throughput.
    """
    if not known_plates:
        return None

    matches = process.extract(ocr_text, known_plates, limit=5)
    if not matches:
        return None

    best = matches[0]
    if best[1] < 75:
        return {"registered": False, "ocr_plate": ocr_text, "candidates": matches}

    return {"registered": True, "plate": best[0], "score": best[1], "candidates": matches}


# =====================================================================
# VIDEO PIPELINE — ADAPTIVE / LOW-LATENCY OCR PATH (ADDITIVE ONLY)
# =====================================================================
# Added for the performance pass. Nothing above this line -- including
# the original image-pipeline functions AND the first round of video
# helpers (ocr_ensemble_read, enhance_plate_variants, etc.) -- is
# modified. ocr_ensemble_read() is kept exactly as-is and is still used,
# just far less often (as a rare last-resort rescue instead of on every
# frame). Everything below is new and is only used by video_service.py.
# =====================================================================

def _fast_upscale(image, scale):
    if scale == 1.0:
        return image
    return cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)


def enhance_plate_fast(plate_bgr, variant="clahe"):
    """
    Lightweight single-variant preprocessing for the adaptive/tiered OCR
    path (ocr_read_adaptive). Unlike enhance_plate_variants() (used by
    the full ocr_ensemble_read), this intentionally SKIPS:
      - fastNlMeansDenoising (measured as one of the slowest calls in
        the whole per-frame pipeline for a benefit that rarely changed
        the OCR outcome on video crops that are already reasonably
        sharp),
      - the super-resolution / Lanczos 2x upscale (a cheap 1.5x linear
        upscale, applied only to small crops, is enough for the fast
        path).
    A fast bilateral filter is used instead of NLM denoising -- visually
    similar noise reduction, a fraction of the cost.
    """
    if plate_bgr is None or plate_bgr.size == 0:
        return None

    h, w = plate_bgr.shape[:2]
    scale = 1.5 if max(h, w) < 200 else 1.0
    upscaled = _fast_upscale(plate_bgr, scale)

    gray = cv2.cvtColor(upscaled, cv2.COLOR_BGR2GRAY)
    denoised = cv2.bilateralFilter(gray, 5, 50, 50)

    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    v_clahe = clahe.apply(denoised)

    if variant == "clahe":
        return v_clahe

    gauss = cv2.GaussianBlur(v_clahe, (0, 0), sigmaX=3)
    return cv2.addWeighted(v_clahe, 1.5, gauss, -0.5, 0)


def _paddle_read_tagged(gray_variant, tag, cls=False):
    out = []
    if gray_variant is None:
        return out
    try:
        result = paddle.ocr(gray_variant, cls=cls)
        if result and result[0]:
            for item in result[0]:
                normalized = normalize_plate_candidate(item[1][0])
                if normalized:
                    out.append((normalized, float(item[1][1]) * 100, "Paddle", tag))
    except Exception as e:
        logger.warning(f"[Video-OCR] Paddle error ({tag}): {e}")
    return out


def _easy_read_tagged(gray_variant, tag):
    out = []
    if gray_variant is None:
        return out
    try:
        for item in easy.readtext(gray_variant):
            normalized = normalize_plate_candidate(item[1])
            if normalized:
                out.append((normalized, float(item[2]) * 100, "Easy", tag))
    except Exception as e:
        logger.warning(f"[Video-OCR] EasyOCR error ({tag}): {e}")
    return out


def ocr_read_adaptive(plate_bgr, high_conf_threshold=70.0, precomputed_sharpness=None):
    """
    Tiered / short-circuiting OCR used for the common case -- most
    sampled frames of most tracks. Escalates through progressively more
    expensive options ONLY if the cheaper ones fail to produce a
    confident, format-valid candidate:

        Tier 1: PaddleOCR (angle-classifier off, we already deskew
                ourselves) on a single CLAHE variant.
        Tier 2: PaddleOCR on a sharpened variant (catches softer crops
                Tier 1 missed).
        Tier 3: EasyOCR on the CLAHE variant (different failure modes
                than Paddle, worth trying before giving up on this
                frame -- but EasyOCR is the slowest option so it goes
                last).

    Returns as soon as a high-confidence hit is found. In the typical
    well-lit, in-focus case this is ONE OCR call instead of six (the old
    ocr_ensemble_read's 2 engines x 3 variants on every single frame),
    which was the dominant cost behind the 20+ minute processing times.

    `precomputed_sharpness`: video_service already computes a Laplacian
    sharpness score on this exact crop (at the exact same resolution)
    for its own best-crop tracking, immediately before calling this
    function. Passing that value in lets us skip re-decoding it to
    grayscale and re-running the Laplacian a second time on identical
    data -- a pure duplicate-computation removal with an IDENTICAL
    numeric result, not a quality shortcut. If not supplied, the
    blur check is computed here exactly as before.

    Returns a list of (text, confidence_pct, engine, tag) tuples -- same
    shape as ocr_ensemble_read's output, so TrackAggregator.add_candidates
    works unchanged with either function.
    """
    candidates = []
    if plate_bgr is None or plate_bgr.size == 0:
        return candidates

    if precomputed_sharpness is not None:
        sharpness = precomputed_sharpness
    else:
        gray_check = cv2.cvtColor(plate_bgr, cv2.COLOR_BGR2GRAY)
        sharpness = variance_of_laplacian(gray_check)

    if sharpness < 40:
        return candidates  # too blurry - don't spend OCR calls on it

    clahe_variant = enhance_plate_fast(plate_bgr, "clahe")
    tier1 = _paddle_read_tagged(clahe_variant, "tier1_clahe", cls=False)
    candidates.extend(tier1)
    if any(c[1] >= high_conf_threshold for c in tier1):
        return candidates

    sharp_variant = enhance_plate_fast(plate_bgr, "sharpen")
    tier2 = _paddle_read_tagged(sharp_variant, "tier2_sharpen", cls=False)
    candidates.extend(tier2)
    if any(c[1] >= high_conf_threshold for c in tier2):
        return candidates

    tier3 = _easy_read_tagged(clahe_variant, "tier3_easy")
    candidates.extend(tier3)

    return candidates
