"""
Central, environment-overridable limits for the image and video ANPR
pipelines. Defaults are the values agreed for production (t3.small, 2 GB RAM).
Override any of them with an environment variable of the same name.
"""
import os


def _int(name, default):
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _float(name, default):
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


MB = 1024 * 1024
GB = 1024 * MB

# ---------------------------------------------------------------- images
IMAGE_MAX_BYTES = _int("IMAGE_MAX_BYTES", 25 * MB)
IMAGE_MAX_PIXELS = _int("IMAGE_MAX_PIXELS", 40_000_000)
# Longest side of the reduced copy used for plate detection. The plate is
# always cropped from the full-resolution original, so detail is preserved.
IMAGE_DETECT_MAX_SIDE = _int("IMAGE_DETECT_MAX_SIDE", 1920)
# Longest side of the saved annotated evidence image.
IMAGE_ANNOTATED_MAX_SIDE = _int("IMAGE_ANNOTATED_MAX_SIDE", 1600)
# Seconds an image scan waits for the (single) ANPR slot before answering "busy".
IMAGE_SLOT_TIMEOUT = _float("IMAGE_SLOT_TIMEOUT", 90)

# ---------------------------------------------------------------- videos
VIDEO_MAX_BYTES = _int("VIDEO_MAX_BYTES", 200 * MB)
VIDEO_MAX_SECONDS = _float("VIDEO_MAX_SECONDS", 300)
VIDEO_ANALYSIS_FPS = _float("VIDEO_ANALYSIS_FPS", 5)
VIDEO_MIN_FREE_BYTES = _int("VIDEO_MIN_FREE_BYTES", 3 * GB)
VIDEO_MAX_PENDING_JOBS = _int("VIDEO_MAX_PENDING_JOBS", 3)   # queued + running
VIDEO_ANNOTATED_MAX_WIDTH = _int("VIDEO_ANNOTATED_MAX_WIDTH", 960)
VIDEO_ANNOTATED_RETENTION_DAYS = _float("VIDEO_ANNOTATED_RETENTION_DAYS", 7)
VIDEO_ANNOTATED_MAX_TOTAL_BYTES = _int("VIDEO_ANNOTATED_MAX_TOTAL_BYTES", 2 * GB)
VIDEO_JOB_RECORD_RETENTION_DAYS = _float("VIDEO_JOB_RECORD_RETENTION_DAYS", 30)

# ------------------------------------------------------------ confidence
# An OCR read is HIGH confidence (eligible for automatic toll / violation)
# only when ALL of these hold; everything else that is format-valid is LOW
# confidence and goes to manual review only. Benchmarking showed the OCR
# engine's own score alone is not trustworthy (wrong reads at 91%), so a
# single read is never enough:
#   * at least two independent reads (different preprocessing tiers) agree,
#     each >= OCR_AGREEMENT_CONFIDENCE, and one of them >= OCR_HIGH_CONFIDENCE
#   * no competing plate reading >= OCR_RIVAL_CONFIDENCE
#   * the plate is at least MIN_HIGH_CONF_PLATE_HEIGHT pixels tall in the
#     original image (tiny plates are upscaled guesses)
OCR_HIGH_CONFIDENCE = _float("OCR_HIGH_CONFIDENCE", 0.90)
OCR_AGREEMENT_CONFIDENCE = _float("OCR_AGREEMENT_CONFIDENCE", 0.80)
OCR_RIVAL_CONFIDENCE = _float("OCR_RIVAL_CONFIDENCE", 0.50)
MIN_HIGH_CONF_PLATE_HEIGHT = _int("MIN_HIGH_CONF_PLATE_HEIGHT", 24)
# Minimum plate-detector confidence for an automatic decision.
DETECTION_HIGH_CONFIDENCE = _float("DETECTION_HIGH_CONFIDENCE", 0.40)
# RapidFuzz WRatio below this => clearly not a registered plate (unchanged
# from the previous behaviour). Between this and an exact match => manual review.
UNREGISTERED_MAX_SCORE = _float("UNREGISTERED_MAX_SCORE", 75)
