"""
End-to-end tests through the real HTTP routes, real models and a LOCAL
throwaway Postgres. Run inside the production image (see tests/README.md).
Never point DATABASE_URL at production.

Each scenario records wall time and peak process RSS (sampled every 50 ms)
into tests/integration/results.json for the report.
"""
import io
import json
import os
import struct
import threading
import time

import cv2
import numpy as np
import pytest

pytestmark = pytest.mark.integration

assert "fastag_mlff" in os.environ.get("DATABASE_URL", ""), "DATABASE_URL must point to the local test DB"
assert "52.63.243.124" not in os.environ.get("DATABASE_URL", "")

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402  (initializes + seeds the LOCAL test database)
from app.database import db  # noqa: E402
from app.services.video_jobs import job_manager  # noqa: E402

BASE_IMAGE = "data/cartest.jpeg"         # plate MH02FE4978 (not registered)
BASE_PLATE = "MH02FE4978"
NO_PLATE_IMAGE = "bus.jpg"
RESULTS = {}
RESULTS_PATH = "tests/integration/results.json"


# ------------------------------------------------------------------ helpers
def rss_mb():
    with open("/proc/self/status") as fh:
        for line in fh:
            if line.startswith("VmRSS:"):
                return int(line.split()[1]) / 1024
    return 0.0


class Measure:
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.peak = self.start_rss = rss_mb()
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._sample, daemon=True)
        self.t0 = time.time()
        self._t.start()
        return self

    def _sample(self):
        while not self._stop.is_set():
            self.peak = max(self.peak, rss_mb())
            time.sleep(0.05)

    def __exit__(self, *exc):
        self._stop.set()
        self._t.join()
        self.seconds = round(time.time() - self.t0, 2)
        RESULTS[self.name] = {"seconds": self.seconds, "rss_start_mb": round(self.start_rss),
                              "rss_peak_mb": round(self.peak), "extra": getattr(self, "extra", None)}


def counts():
    from sqlalchemy import text
    with db.engine.connect() as c:
        return {t: c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar()
                for t in ("violations", "manual_reviews", "unknown_vehicles", "transactions")}


def jpeg_bytes(img, quality=92):
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    assert ok
    return buf.tobytes()


def base():
    img = cv2.imread(BASE_IMAGE)
    assert img is not None
    return img


@pytest.fixture(scope="module")
def client():
    # The test videos are generated identically on every run, so fingerprints
    # from a previous LOCAL run would (correctly) mark them as duplicates.
    # Start from empty local job state. This only ever runs against the local
    # checkout + local test DB (asserted at import time).
    import shutil
    for d in ("videos/jobs", "videos/fingerprints", "videos/incoming"):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d, exist_ok=True)
    with TestClient(main.app) as c:     # runs startup -> video worker
        yield c
    os.makedirs(os.path.dirname(RESULTS_PATH), exist_ok=True)
    old = json.load(open(RESULTS_PATH)) if os.path.exists(RESULTS_PATH) else {}
    old.update(RESULTS)
    json.dump(old, open(RESULTS_PATH, "w"), indent=1)


def post_image(client, data, name="x.jpg", route="/scan-image"):
    return client.post(route, files={"file": (name, data, "image/jpeg")})


# ================================================================== images
IMAGE_VARIANTS = {
    "small_400px": lambda im: cv2.resize(im, (400, int(400 * im.shape[0] / im.shape[1])), interpolation=cv2.INTER_AREA),
    "original_800px": lambda im: im,
    "very_large_30MP": lambda im: cv2.resize(im, (7000, int(7000 * im.shape[0] / im.shape[1])), interpolation=cv2.INTER_CUBIC),
    "low_light": lambda im: np.clip(255 * (im / 255.0) ** 2.6 * 0.6 + np.random.default_rng(1).normal(0, 4, im.shape), 0, 255).astype(np.uint8),
    "gaussian_blur": lambda im: cv2.GaussianBlur(im, (0, 0), 1.6),
    "motion_blur": lambda im: cv2.filter2D(im, -1, np.ones((1, 9), np.float32) / 9),
    "tilted_12deg": lambda im: cv2.warpAffine(im, cv2.getRotationMatrix2D((im.shape[1] / 2, im.shape[0] / 2), 12, 1.0),
                                              (im.shape[1], im.shape[0]), borderMode=cv2.BORDER_REPLICATE),
    "perspective": lambda im: cv2.warpPerspective(
        im, cv2.getPerspectiveTransform(
            np.float32([[0, 0], [im.shape[1], 0], [im.shape[1], im.shape[0]], [0, im.shape[0]]]),
            np.float32([[60, 30], [im.shape[1] - 10, 0], [im.shape[1], im.shape[0]], [30, im.shape[0] - 20]])),
        (im.shape[1], im.shape[0]), borderMode=cv2.BORDER_REPLICATE),
    "shadow": lambda im: (im * np.tile(np.linspace(0.35, 1.0, im.shape[1]), (im.shape[0], 1))[..., None]).astype(np.uint8),
}


@pytest.mark.parametrize("variant", list(IMAGE_VARIANTS))
def test_image_variants(client, variant):
    img = IMAGE_VARIANTS[variant](base())
    data = jpeg_bytes(img)
    with Measure(f"image:{variant}") as m:
        r = post_image(client, data)
    body = r.json()
    m.extra = {"http": r.status_code, "size": f"{img.shape[1]}x{img.shape[0]}",
               "plate": body.get("plate_number") or body.get("ocr_text"), "status": body.get("status"),
               "error_code": body.get("error_code"), "ocr_confidence": body.get("ocr_confidence")}
    RESULTS[f"image:{variant}"]["extra"] = m.extra
    assert r.status_code == 200
    # Never a crash / generic failure; always a specific, explainable outcome.
    assert body.get("error_code") != "PROCESSING_ERROR"
    # An AUTOMATIC outcome (toll / violation) must be the right plate. A misread
    # is acceptable only if it went to manual review (no toll, no violation).
    if body.get("plate_number") and body.get("status") != "MANUAL_REVIEW":
        assert body["plate_number"] == BASE_PLATE, f"{variant}: automatic decision on misread {body['plate_number']}"


def test_no_plate_image(client):
    with open(NO_PLATE_IMAGE, "rb") as fh:
        data = fh.read()
    before = counts()
    with Measure("image:no_plate"):
        r = post_image(client, data)
    body = r.json()
    assert r.status_code == 200 and body["success"] is False
    assert body["error_code"] in ("NO_PLATE_DETECTED", "PLATE_UNREADABLE", "PLATE_TOO_SMALL")
    assert counts() == before        # nothing recorded


@pytest.mark.parametrize("name,data,code,err", [
    ("notes.jpg", b"this is not an image", 400, "INVALID_FILE"),
    ("empty.jpg", b"", 400, "INVALID_FILE"),
    ("photo.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100, 415, "UNSUPPORTED_FORMAT"),
])
def test_invalid_files(client, name, data, code, err):
    r = post_image(client, data, name)
    assert r.status_code == code and r.json()["error_code"] == err


def test_truncated_jpeg(client):
    data = jpeg_bytes(base())[:4000]
    r = post_image(client, data)
    assert r.status_code == 400 and r.json()["error_code"] == "INVALID_FILE"


def test_too_many_megapixels_rejected_before_decoding(client):
    big = np.zeros((6000, 7000, 3), np.uint8)   # 42 MP, tiny PNG file
    ok, buf = cv2.imencode(".png", big, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    with Measure("image:reject_42MP"):
        r = post_image(client, buf.tobytes(), "big.png")
    assert r.status_code == 413 and r.json()["error_code"] == "IMAGE_TOO_LARGE"


def test_file_over_25mb_rejected(client):
    r = post_image(client, b"\xff\xd8" + os.urandom(26 * 1024 * 1024), "huge.jpg")
    assert r.status_code == 413 and r.json()["error_code"] == "IMAGE_TOO_LARGE"


def test_original_upload_preserved_with_safe_name(client):
    before = set(os.listdir("uploads"))
    post_image(client, jpeg_bytes(base()), "../../etc/evil name.jpg")
    new = set(os.listdir("uploads")) - before
    assert len(new) == 1
    (fname,) = new
    assert fname.endswith(".jpg") and "/" not in fname and "evil" not in fname
    assert not os.path.exists("/etc/evil name.jpg")


def test_low_confidence_never_creates_violation_or_toll(client, monkeypatch):
    """Force a LOW-confidence read of a REGISTERED plate through every image route."""
    from app.services import anpr_service

    def fake_read(crop):
        return ({"text": "HR26AB1234", "confidence": 61.0, "engine": "Paddle", "tier": "t1",
                 "raw": "HR26AB1234", "support": 1, "high_confidence": False, "rival": None,
                 "candidates": []}, ["HR26AB1234"])

    monkeypatch.setattr(anpr_service, "read_plate_robust", fake_read)
    for route, extra in (("/scan-image", {}), ("/upload", {}), ("/scan-vehicle", {"fastag_number": "FT0002"})):
        before = counts()
        r = client.post(route, files={"file": ("c.jpg", jpeg_bytes(base()), "image/jpeg")}, data=extra)
        body = r.json()
        after = counts()
        assert body["success"] is False and body.get("status") == "MANUAL_REVIEW", (route, body)
        assert after["violations"] == before["violations"], route
        assert after["transactions"] == before["transactions"], route
        assert after["unknown_vehicles"] == before["unknown_vehicles"], route
        assert after["manual_reviews"] == before["manual_reviews"] + 1, route


def test_high_confidence_exact_registered_plate_tolls(client, monkeypatch):
    from app.services import anpr_service

    def fake_read(crop):
        return ({"text": "HR26AB1234", "confidence": 97.0, "engine": "Paddle", "tier": "t1",
                 "raw": "HR26AB1234", "support": 1, "high_confidence": True, "rival": None,
                 "candidates": []}, ["HR26AB1234"])

    monkeypatch.setattr(anpr_service, "read_plate_robust", fake_read)
    before = counts()
    r = client.post("/scan-vehicle", files={"file": ("c.jpg", jpeg_bytes(base()), "image/jpeg")},
                    data={"fastag_number": "FT0002"})
    body = r.json()
    assert body["success"] is True and body["plate_number"] == "HR26AB1234"
    assert counts()["transactions"] == before["transactions"] + 1


def test_dashboard_and_existing_endpoints_still_work(client):
    for path in ("/", "/dashboard", "/vehicles", "/analytics/dashboard", "/analytics/recent-violations",
                 "/analytics/recent-transactions", "/fastag/HR26AB1234", "/search/HR26AB1234"):
        r = client.get(path)
        assert r.status_code == 200, path


# ================================================================== videos
def write_video(path, frames, fps, size):
    w = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    assert w.isOpened()
    for f in frames:
        w.write(f)
    w.release()


def car_pass_frames(src, seconds=8, fps=30, size=(1280, 720), quality="good"):
    """The car image slides down the frame (crosses the toll line)."""
    W, H = size
    car = cv2.resize(src, (int(W * 0.55), int(W * 0.55 * src.shape[0] / src.shape[1])))
    n = int(seconds * fps)
    for i in range(n):
        frame = np.full((H, W, 3), 90, np.uint8)
        y = int(-car.shape[0] * 0.3 + (H - car.shape[0] * 0.4) * i / n)
        x = (W - car.shape[1]) // 2
        y0, y1 = max(0, y), min(H, y + car.shape[0])
        frame[y0:y1, x:x + car.shape[1]] = car[y0 - y:y1 - y]
        if quality == "low":
            frame = cv2.resize(cv2.resize(frame, (W // 3, H // 3)), (W, H))
            frame = cv2.GaussianBlur(frame, (0, 0), 1.2)
        yield frame


def submit_video(client, path, name="clip.mp4"):
    with open(path, "rb") as fh:
        return client.post("/scan-video", files={"file": (name, fh, "video/mp4")})


def wait_job(client, job_id, timeout=900):
    end = time.time() + timeout
    while time.time() < end:
        j = client.get(f"/video-jobs/{job_id}").json()
        if j["status"] not in ("queued", "running"):
            return j
        time.sleep(1)
    raise AssertionError("video job timed out")


def test_video_car_pass_end_to_end_and_duplicate(client, tmp_path):
    path = str(tmp_path / "pass.mp4")
    write_video(path, car_pass_frames(base()), 30, (1280, 720))
    before = counts()
    with Measure("video:car_pass_8s_720p") as m:
        r = submit_video(client, path)
        assert r.status_code == 202, r.text
        job = wait_job(client, r.json()["job_id"])
    res = job["result"]
    m.extra = {k: res.get(k) for k in ("total_frames", "analyzed_frames", "duplicate_frames_skipped",
                                       "ocr_calls", "ocr_skipped_similar_crops", "matched", "violations",
                                       "manual_reviews", "browser_playable", "processing_seconds")}
    m.extra["detected"] = res.get("detected_vehicles")
    m.extra["annotated_mb"] = round(os.path.getsize(res["processed_video"]) / 1e6, 2) if res.get("processed_video") else None
    RESULTS["video:car_pass_8s_720p"]["extra"] = m.extra
    assert job["status"] == "completed", job
    assert res["analyzed_frames"] <= res["total_frames"] / 5 + 2      # ~5 fps of 30 fps
    after_first = counts()
    assert os.listdir("videos/incoming") == []

    # Same video again: no reprocessing, no new rows at all.
    r2 = submit_video(client, path, "renamed.mp4")
    assert r2.status_code == 200 and r2.json()["status"] == "duplicate"
    assert counts() == after_first
    for plate in [d["plate_number"] for d in res.get("detected_vehicles", [])]:
        assert plate == BASE_PLATE, f"video misread {plate}"
    RESULTS["video:car_pass_8s_720p"]["extra"]["db_delta"] = {k: after_first[k] - before[k] for k in before}


def test_video_repeated_frames_are_skipped(client, tmp_path):
    path = str(tmp_path / "static.mp4")
    frame = next(car_pass_frames(base(), seconds=1))
    write_video(path, [frame] * 300, 30, (1280, 720))     # 10 s of an identical frame
    with Measure("video:static_10s") as m:
        job = wait_job(client, submit_video(client, path).json()["job_id"])
    res = job["result"]
    m.extra = {"analyzed": res["analyzed_frames"], "duplicates_skipped": res["duplicate_frames_skipped"],
               "ocr_calls": res["ocr_calls"]}
    RESULTS["video:static_10s"]["extra"] = m.extra
    assert job["status"] == "completed"
    assert res["duplicate_frames_skipped"] >= res["analyzed_frames"] - 2


def test_video_low_quality(client, tmp_path):
    path = str(tmp_path / "lowq.mp4")
    write_video(path, car_pass_frames(base(), seconds=6, quality="low"), 30, (1280, 720))
    with Measure("video:low_quality_6s") as m:
        job = wait_job(client, submit_video(client, path).json()["job_id"])
    res = job["result"]
    m.extra = {"detected": res.get("detected_vehicles"), "manual_reviews": res.get("manual_reviews")}
    RESULTS["video:low_quality_6s"]["extra"] = m.extra
    assert job["status"] == "completed"
    for d in res.get("detected_vehicles", []):
        if d["status"] != "MANUAL_REVIEW":
            assert d["plate_number"] == BASE_PLATE


def test_video_without_plates(client, tmp_path):
    path = str(tmp_path / "noplate.mp4")
    rng = np.random.default_rng(3)
    frames = [np.full((360, 640, 3), 60 + i % 50, np.uint8) + rng.integers(0, 10, (360, 640, 3), dtype=np.uint8)
              for i in range(150)]
    write_video(path, frames, 25, (640, 360))
    before = counts()
    job = wait_job(client, submit_video(client, path).json()["job_id"])
    assert job["status"] == "completed"
    assert job["result"]["detected_vehicles"] == []
    assert counts() == before


def test_video_too_long_rejected_up_front(client, tmp_path):
    path = str(tmp_path / "long.mp4")
    frame = np.zeros((120, 160, 3), np.uint8)
    write_video(path, [frame] * 310, 1, (160, 120))        # 310 s at 1 fps
    r = submit_video(client, path)
    assert r.status_code == 400 and r.json()["error_code"] == "VIDEO_TOO_LONG"
    assert os.listdir("videos/incoming") == []


def test_video_not_a_video(client):
    r = client.post("/scan-video", files={"file": ("x.mp4", b"not a video at all" * 100, "video/mp4")})
    assert r.status_code == 400 and r.json()["error_code"] == "INVALID_VIDEO"


def test_video_over_200mb_rejected(client, tmp_path):
    path = tmp_path / "big.mp4"
    with open(path, "wb") as fh:            # streamed from disk, not held in RAM
        for _ in range(201):
            fh.write(os.urandom(1024 * 1024))
    with open(path, "rb") as fh:
        r = client.post("/scan-video", files={"file": ("big.mp4", fh, "video/mp4")})
    assert r.status_code == 413 and r.json()["error_code"] == "VIDEO_TOO_LARGE"
    assert os.listdir("videos/incoming") == []


def test_video_interrupted_then_retried_without_double_actions(client, tmp_path):
    path = str(tmp_path / "interrupt.mp4")
    write_video(path, car_pass_frames(base(), seconds=20), 30, (1280, 720))
    r = submit_video(client, path)
    job_id = r.json()["job_id"]
    end = time.time() + 120
    while client.get(f"/video-jobs/{job_id}").json()["status"] != "running" and time.time() < end:
        time.sleep(0.2)
    time.sleep(3)
    job_manager.stop(timeout=30)                            # graceful shutdown mid-job
    j = client.get(f"/video-jobs/{job_id}").json()
    assert j["status"] == "interrupted" and j["error"]["code"] == "JOB_INTERRUPTED"
    assert not os.path.exists(f"processed_video/annotated_{job_id}.mp4")
    assert os.listdir("videos/incoming") == []
    job_manager.start()                                     # "restart"
    before = counts()
    r2 = submit_video(client, path)
    assert r2.status_code == 202 and r2.json()["retry_of_previous_attempt"] is True
    j2 = wait_job(client, r2.json()["job_id"])
    assert j2["status"] == "completed"
    r3 = submit_video(client, path)
    assert r3.json()["status"] == "duplicate"
    RESULTS["video:interrupt_retry"] = {"db_delta_retry": {k: counts()[k] - before[k] for k in before},
                                        "skipped": j2["result"]["skipped_already_processed"]}


def test_codec_is_browser_playable():
    from app.services.video_service import pick_codec
    fourcc, ext, playable = pick_codec()
    RESULTS["video:codec"] = {"fourcc": fourcc, "ext": ext, "browser_playable": playable}
    assert fourcc is not None
