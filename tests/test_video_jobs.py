"""
Video job manager: duplicates, restarts, interruptions, limits, cleanup.

The heavy video pipeline is replaced by a fake module so these tests run in
seconds and can simulate crashes precisely. The fake applies "actions"
through the same FingerprintLedger the real pipeline uses.
"""
import io
import json
import os
import sys
import threading
import time
import types

import pytest


class VideoRejected(Exception):
    def __init__(self, code, message, http_status=400):
        super().__init__(message)
        self.code, self.message, self.http_status = code, message, http_status


class JobInterrupted(Exception):
    pass


class FakePipeline:
    def __init__(self):
        self.reset()

    def reset(self):
        self.actions = ["TOLL:HR26AB1234", "VIOLATION:KA05MN7788"]
        self.db_calls = []
        self.crash_after = None          # raise after N executed actions
        self.block = None                # threading.Event to wait on
        self.reject = None               # VideoRejected to raise from probe
        self.running = 0
        self.max_running = 0
        self.lock = threading.Lock()

    def probe_video(self, path):
        if self.reject:
            raise self.reject
        return {"fps": 25.0, "frame_count": 250, "width": 640, "height": 360, "duration_seconds": 10.0}

    def process_video(self, path, progress_cb=None, ledger=None, output_basename=None, stop_event=None):
        with self.lock:
            self.running += 1
            self.max_running = max(self.max_running, self.running)
        try:
            # Simulate a partial annotated output file.
            open(os.path.join("processed_video", output_basename + ".mp4"), "wb").write(b"x" * 10)
            if self.block is not None:
                while not self.block.is_set():
                    if stop_event is not None and stop_event.is_set():
                        raise JobInterrupted()
                    time.sleep(0.02)
            executed, skipped = 0, []
            for key in self.actions:
                if ledger.is_done(key):
                    skipped.append(key)
                    continue
                ledger.begin(key)
                self.db_calls.append(key)
                ledger.complete(key)
                executed += 1
                if self.crash_after is not None and executed >= self.crash_after:
                    raise RuntimeError("simulated crash")
            if progress_cb:
                progress_cb(50, 5, 10)
            return {"success": True, "processed_video": os.path.join("processed_video", output_basename + ".mp4"),
                    "executed": executed, "skipped_already_processed": skipped}
        finally:
            with self.lock:
                self.running -= 1


FAKE = FakePipeline()


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake_mod = types.ModuleType("app.services.video_service")
    fake_mod.VideoRejected, fake_mod.JobInterrupted = VideoRejected, JobInterrupted
    fake_mod.probe_video, fake_mod.process_video = FAKE.probe_video, FAKE.process_video
    monkeypatch.setitem(sys.modules, "app.services.video_service", fake_mod)
    FAKE.reset()
    from app.services import video_jobs
    from app.utils import storage
    storage.ensure_dirs()
    m = video_jobs.VideoJobManager()
    yield m
    m.stop(timeout=3)


def upload(data):
    return types.SimpleNamespace(file=io.BytesIO(data))


def wait_status(m, job_id, statuses, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        job = m.get(job_id)
        if job and job["status"] in statuses:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {statuses}: {m.get(job_id)}")


def test_accepts_processes_and_cleans_temp_upload(mgr):
    mgr.start()
    code, body = mgr.submit(upload(b"video-1" * 100), "clip.mp4")
    assert code == 202 and body["status"] == "queued"
    job = wait_status(mgr, body["job_id"], {"completed"})
    assert FAKE.db_calls == ["TOLL:HR26AB1234", "VIOLATION:KA05MN7788"]
    assert os.listdir("videos/incoming") == []          # temporary upload removed
    assert job["result"]["processed_video"].endswith(".mp4")


def test_same_video_again_is_not_reprocessed(mgr):
    mgr.start()
    data = b"same-video" * 100
    _, body = mgr.submit(upload(data))
    wait_status(mgr, body["job_id"], {"completed"})
    code, dup = mgr.submit(upload(data))
    assert code == 200 and dup["status"] == "duplicate"
    assert dup["duplicate_of"] == body["job_id"]
    assert dup["result"] is not None
    assert FAKE.db_calls.count("TOLL:HR26AB1234") == 1   # no second toll


def test_duplicate_detection_survives_restart(mgr, tmp_path):
    from app.services import video_jobs
    mgr.start()
    data = b"restart-video" * 100
    _, body = mgr.submit(upload(data))
    wait_status(mgr, body["job_id"], {"completed"})
    mgr.stop()
    restarted = video_jobs.VideoJobManager()   # simulates a new app process
    restarted.start()
    try:
        code, dup = restarted.submit(upload(data))
        assert code == 200 and dup["status"] == "duplicate"
        assert FAKE.db_calls.count("TOLL:HR26AB1234") == 1
    finally:
        restarted.stop()


def test_crash_mid_job_then_retry_never_repeats_actions(mgr):
    mgr.start()
    data = b"crashy" * 100
    FAKE.crash_after = 1
    _, first = mgr.submit(upload(data))
    job = wait_status(mgr, first["job_id"], {"failed"})
    assert job["error"]["code"] == "PROCESSING_ERROR"
    assert FAKE.db_calls == ["TOLL:HR26AB1234"]
    FAKE.crash_after = None
    code, second = mgr.submit(upload(data))
    assert code == 202 and second["retry_of_previous_attempt"] is True
    job2 = wait_status(mgr, second["job_id"], {"completed"})
    assert FAKE.db_calls == ["TOLL:HR26AB1234", "VIOLATION:KA05MN7788"]   # toll NOT repeated
    assert job2["result"]["skipped_already_processed"] == ["TOLL:HR26AB1234"]


def test_killed_process_recovery_marks_interrupted_and_retry_skips_started_actions(mgr):
    """Simulate the container being killed mid-job (no graceful shutdown)."""
    from app.services import video_jobs
    from app.utils.storage import atomic_write_json
    sha = "a" * 64
    job_id = "b" * 32
    atomic_write_json(f"videos/jobs/{job_id}.json", {"job_id": job_id, "sha256": sha, "status": "running"})
    # The toll was started (intent written) but the process died before "done".
    atomic_write_json(f"videos/fingerprints/{sha}.json", {
        "sha256": sha, "status": "running", "active_job_id": job_id, "jobs": [job_id],
        "actions": {"TOLL:HR26AB1234": {"state": "started", "job_id": job_id}}})
    open(f"videos/incoming/{job_id}.video", "wb").write(b"partial")
    open(f"processed_video/annotated_{job_id}.mp4", "wb").write(b"partial")

    mgr.start()
    job = mgr.get(job_id)
    assert job["status"] == "interrupted" and job["error"]["code"] == "JOB_INTERRUPTED"
    assert not os.path.exists(f"videos/incoming/{job_id}.video")
    assert not os.path.exists(f"processed_video/annotated_{job_id}.mp4")
    fp = json.load(open(f"videos/fingerprints/{sha}.json"))
    assert fp["status"] == "interrupted"

    # A started-but-unconfirmed action is treated as done: never risk a double toll.
    ledger = video_jobs.FingerprintLedger(mgr, sha, "c" * 32)
    assert ledger.is_done("TOLL:HR26AB1234")


def test_graceful_shutdown_interrupts_running_job(mgr):
    mgr.start()
    FAKE.block = threading.Event()
    _, body = mgr.submit(upload(b"long" * 100))
    wait_status(mgr, body["job_id"], {"running"})
    mgr.stop(timeout=5)
    job = mgr.get(body["job_id"])
    assert job["status"] == "interrupted"
    assert not os.path.exists(f"processed_video/annotated_{body['job_id']}.mp4")   # partial output removed
    assert FAKE.db_calls == []


def test_worker_restarts_cleanly_after_stop(mgr):
    """A stop() wake-up marker left in the queue must not kill the next worker."""
    FAKE.block = threading.Event()
    mgr.start()
    _, b1 = mgr.submit(upload(b"first" * 100))
    wait_status(mgr, b1["job_id"], {"running"})
    mgr.stop(timeout=5)                       # job interrupted; marker may remain queued
    FAKE.block = None
    mgr.start()
    _, b2 = mgr.submit(upload(b"second" * 100))
    assert wait_status(mgr, b2["job_id"], {"completed"})["status"] == "completed"


def test_only_one_job_runs_at_a_time(mgr, monkeypatch):
    from app.services import video_jobs
    monkeypatch.setattr(video_jobs, "VIDEO_MAX_PENDING_JOBS", 3)
    mgr.start()
    ids = [mgr.submit(upload(f"v{i}".encode() * 100))[1]["job_id"] for i in range(3)]
    for j in ids:
        wait_status(mgr, j, {"completed"})
    assert FAKE.max_running == 1


def test_queue_full_returns_429(mgr, monkeypatch):
    from app.services import video_jobs
    monkeypatch.setattr(video_jobs, "VIDEO_MAX_PENDING_JOBS", 1)
    FAKE.block = threading.Event()
    mgr.start()
    code1, b1 = mgr.submit(upload(b"q1" * 100))
    code2, b2 = mgr.submit(upload(b"q2" * 100))
    FAKE.block.set()
    assert code1 == 202 and code2 == 429 and b2["error_code"] == "QUEUE_FULL"


def test_same_video_while_processing_returns_409(mgr):
    FAKE.block = threading.Event()
    mgr.start()
    data = b"busy" * 100
    _, b1 = mgr.submit(upload(data))
    wait_status(mgr, b1["job_id"], {"running"})
    code, b2 = mgr.submit(upload(data))
    FAKE.block.set()
    assert code == 409 and b2["error_code"] == "DUPLICATE_IN_PROGRESS" and b2["job_id"] == b1["job_id"]


def test_low_disk_rejected_before_saving(mgr, monkeypatch):
    from app.services import video_jobs
    monkeypatch.setattr(video_jobs, "free_bytes", lambda p: 1 * 1024 ** 3)
    code, body = mgr.submit(upload(b"x" * 1000))
    assert code == 507 and body["error_code"] == "INSUFFICIENT_STORAGE"
    assert os.listdir("videos/incoming") == []


def test_oversized_video_rejected_and_not_kept(mgr, monkeypatch):
    from app.services import video_jobs
    monkeypatch.setattr(video_jobs, "VIDEO_MAX_BYTES", 5000)
    code, body = mgr.submit(upload(b"x" * 6000))
    assert code == 413 and body["error_code"] == "VIDEO_TOO_LARGE"
    assert os.listdir("videos/incoming") == []


def test_invalid_video_rejected_without_fingerprint(mgr):
    FAKE.reject = VideoRejected("VIDEO_TOO_LONG", "too long")
    code, body = mgr.submit(upload(b"x" * 1000))
    assert code == 400 and body["error_code"] == "VIDEO_TOO_LONG"
    assert os.listdir("videos/incoming") == []
    assert os.listdir("videos/fingerprints") == []


def test_empty_upload(mgr):
    code, body = mgr.submit(upload(b""))
    assert code == 400 and body["error_code"] == "INVALID_VIDEO"


def test_cleanup_only_removes_expired_annotated_videos(mgr, monkeypatch):
    from app.services import video_jobs
    old = time.time() - 30 * 86400

    def make(path, size=10, mtime=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").write(b"x" * size)
        if mtime:
            os.utime(path, (mtime, mtime))

    evidence = ["processed_video/3d1c_plate.jpg", "processed/abc.jpg", "processed/abc_plate.jpg",
                "uploads/original.jpg", "processed_video/91eb78df-ee0c-4ae5-929a-24d3ed873a80.mp4",
                "videos/fingerprints/" + "f" * 64 + ".json"]
    for p in evidence:
        make(p, mtime=old)
    expired = "processed_video/annotated_" + "1" * 32 + ".mp4"
    recent = "processed_video/annotated_" + "2" * 32 + ".webm"
    make(expired, mtime=old)
    make(recent)
    mgr.run_cleanup()
    assert not os.path.exists(expired)
    assert os.path.exists(recent)
    for p in evidence:
        assert os.path.exists(p), f"cleanup deleted protected file {p}"

    # Size cap: oldest annotated videos go first, evidence still untouched.
    monkeypatch.setattr(video_jobs, "VIDEO_ANNOTATED_MAX_TOTAL_BYTES", 150)
    a = "processed_video/annotated_" + "3" * 32 + ".mp4"
    b = "processed_video/annotated_" + "4" * 32 + ".mp4"
    make(a, size=100, mtime=time.time() - 100)
    make(b, size=100)
    mgr.run_cleanup()
    assert not os.path.exists(a) and os.path.exists(b)
    for p in evidence:
        assert os.path.exists(p)


def test_unknown_job_id(mgr):
    assert mgr.get("not-a-job") is None
    assert mgr.get("0" * 32) is None
