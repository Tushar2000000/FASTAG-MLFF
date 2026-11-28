"""
Filesystem layout and helpers for ANPR uploads, evidence and video jobs.

All paths are relative to the app working directory (/app in Docker). In
production every directory below is bind-mounted from the EC2 host, so
nothing here writes into the container's writable layer.

    uploads/              original uploaded images        (permanent evidence)
    processed/            annotated images + plate crops  (permanent evidence)
    processed_video/      video plate crops               (permanent evidence)
                          annotated_<job>.mp4|webm        (retention-managed)
    videos/incoming/      uploaded videos waiting/being processed (temporary)
    videos/jobs/          video job status records (JSON)
    videos/fingerprints/  SHA-256 duplicate-upload ledger (JSON, kept forever)
    videos/tmp/           Python/Starlette temp files for request uploads
"""
import json
import os
import shutil
import tempfile
import time

UPLOADS_DIR = "uploads"
PROCESSED_DIR = "processed"
PROCESSED_VIDEO_DIR = "processed_video"
VIDEO_ROOT = "videos"
VIDEO_INCOMING_DIR = os.path.join(VIDEO_ROOT, "incoming")
VIDEO_JOBS_DIR = os.path.join(VIDEO_ROOT, "jobs")
VIDEO_FINGERPRINTS_DIR = os.path.join(VIDEO_ROOT, "fingerprints")
TMP_DIR = os.path.join(VIDEO_ROOT, "tmp")

_ALL_DIRS = (UPLOADS_DIR, PROCESSED_DIR, PROCESSED_VIDEO_DIR, VIDEO_INCOMING_DIR,
             VIDEO_JOBS_DIR, VIDEO_FINGERPRINTS_DIR, TMP_DIR)


def ensure_dirs():
    for d in _ALL_DIRS:
        os.makedirs(d, exist_ok=True)


def configure_tempdir():
    """
    Starlette spools request uploads larger than 1 MB to tempfile's default
    directory (/tmp inside the container = the container's writable layer).
    Point it at a host-mounted directory instead.
    """
    ensure_dirs()
    tempfile.tempdir = os.path.abspath(TMP_DIR)


def free_bytes(path="."):
    return shutil.disk_usage(path).free


def atomic_write_json(path, data):
    """Write JSON so readers never see a partial file, even after a crash."""
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=1, default=str)
            fh.flush()
            os.fsync(fh.fileno())
        for attempt in range(20):
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                # Windows refuses to replace a file another thread is reading;
                # Linux never raises here. Retry briefly.
                if attempt == 19:
                    raise
                time.sleep(0.01)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def remove_quietly(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
            return True
    except OSError:
        pass
    return False


def cleanup_stale_temp_files(max_age_seconds=3600):
    """Remove abandoned temp files. Only ever touches TMP_DIR and the
    '.tmp-*' / '*.part' files this module and the upload code create."""
    removed = 0
    now = time.time()
    candidates = [os.path.join(TMP_DIR, f) for f in _listdir(TMP_DIR)]
    for d in (UPLOADS_DIR, VIDEO_INCOMING_DIR, VIDEO_JOBS_DIR, VIDEO_FINGERPRINTS_DIR):
        candidates += [os.path.join(d, f) for f in _listdir(d)
                       if f.endswith(".part") or f.startswith(".tmp-")]
    for path in candidates:
        try:
            if os.path.isfile(path) and now - os.path.getmtime(path) > max_age_seconds:
                os.remove(path)
                removed += 1
        except OSError:
            pass
    return removed


def _listdir(d):
    try:
        return os.listdir(d)
    except OSError:
        return []


configure_tempdir()
