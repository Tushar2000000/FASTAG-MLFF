"""
Background video jobs: upload -> validate -> queue -> single worker.

Guarantees
  * At most ONE video is processed at a time (one worker thread), so two
    jobs can never compete for RAM. At most VIDEO_MAX_PENDING_JOBS are
    accepted (queued + running); further uploads get HTTP 429.
  * Job state lives in JSON files under videos/jobs (host-mounted), so the
    status survives restarts. Jobs that were queued/running when the app
    stopped are marked INTERRUPTED on the next start and their temporary
    files removed.
  * Duplicate protection: every upload is fingerprinted with SHA-256. The
    fingerprint ledger (videos/fingerprints, never deleted) records each
    toll / violation / manual review BEFORE it is executed. A completed
    video uploaded again is not reprocessed at all; an interrupted or
    failed video can be retried, but actions already recorded for it are
    skipped - so a video can never cause a second toll or violation, even
    across restarts.
  * Cleanup only ever deletes: the job's own temporary upload, partial
    annotated videos, and annotated videos past retention (files named
    annotated_<32 hex>.mp4/.webm). Original image uploads, plate evidence
    crops and fingerprints are never touched.
"""
import hashlib
import os
import queue
import re
import threading
import time
import uuid
from datetime import datetime, timezone

from app.services.anpr_config import (
    MB, VIDEO_ANNOTATED_MAX_TOTAL_BYTES, VIDEO_ANNOTATED_RETENTION_DAYS,
    VIDEO_JOB_RECORD_RETENTION_DAYS, VIDEO_MAX_BYTES, VIDEO_MAX_PENDING_JOBS,
    VIDEO_MIN_FREE_BYTES,
)
from app.utils.logger import logger
from app.utils.storage import (
    PROCESSED_VIDEO_DIR, VIDEO_FINGERPRINTS_DIR, VIDEO_INCOMING_DIR, VIDEO_JOBS_DIR,
    VIDEO_ROOT, atomic_write_json, cleanup_stale_temp_files, ensure_dirs, free_bytes,
    read_json, remove_quietly,
)

QUEUED, RUNNING, COMPLETED, FAILED, INTERRUPTED, DUPLICATE = (
    "queued", "running", "completed", "failed", "interrupted", "duplicate")
ACTIVE = (QUEUED, RUNNING)
ANNOTATED_RE = re.compile(r"^annotated_[0-9a-f]{32}\.(mp4|webm)$")
JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_CHUNK = 1024 * 1024

INTERRUPTED_MESSAGE = ("Processing was interrupted because the server restarted. Please upload the video "
                       "again - vehicles already processed from this video will not be charged twice.")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _job_path(job_id):
    return os.path.join(VIDEO_JOBS_DIR, f"{job_id}.json")


def _fp_path(sha):
    return os.path.join(VIDEO_FINGERPRINTS_DIR, f"{sha}.json")


class FingerprintLedger:
    """Per-video record of side effects, persisted before each one runs."""

    def __init__(self, manager, sha, job_id):
        self.manager, self.sha, self.job_id = manager, sha, job_id

    def _update(self, fn):
        with self.manager.lock:
            fp = read_json(_fp_path(self.sha), {}) or {}
            fp.setdefault("actions", {})
            fn(fp)
            atomic_write_json(_fp_path(self.sha), fp)

    def is_done(self, key):
        with self.manager.lock:
            fp = read_json(_fp_path(self.sha), {}) or {}
        return key in fp.get("actions", {})

    def begin(self, key, detail=None):
        def fn(fp):
            fp["actions"][key] = {"state": "started", "job_id": self.job_id, "at": _now(), **(detail or {})}
        self._update(fn)

    def complete(self, key, detail=None):
        def fn(fp):
            entry = fp["actions"].setdefault(key, {"job_id": self.job_id})
            entry.update({"state": "done", "done_at": _now(), **(detail or {})})
        self._update(fn)


class VideoJobManager:
    def __init__(self):
        self.lock = threading.RLock()
        self._queue = queue.Queue()
        self._stop = threading.Event()
        self._thread = None
        self._active = set()

    # ------------------------------------------------------------ lifecycle
    def start(self):
        with self.lock:
            if self._thread and self._thread.is_alive():
                return
            ensure_dirs()
            self._recover()
            self.run_cleanup()
            self._stop.clear()
            self._thread = threading.Thread(target=self._worker, name="video-worker", daemon=True)
            self._thread.start()
            logger.info("[VideoJobs] worker started")

    def stop(self, timeout=8.0):
        """Ask the worker to stop; a running job is marked interrupted."""
        self._stop.set()
        self._queue.put(None)
        if self._thread:
            self._thread.join(timeout)

    def _recover(self):
        for name in os.listdir(VIDEO_JOBS_DIR):
            if not name.endswith(".json"):
                continue
            job = read_json(os.path.join(VIDEO_JOBS_DIR, name))
            if not job or job.get("status") not in ACTIVE:
                continue
            self._mark_interrupted(job)
        for name in os.listdir(VIDEO_FINGERPRINTS_DIR):
            if not name.endswith(".json"):
                continue
            path = os.path.join(VIDEO_FINGERPRINTS_DIR, name)
            fp = read_json(path)
            if fp and fp.get("status") in ACTIVE:
                fp["status"] = INTERRUPTED
                atomic_write_json(path, fp)
        # Any remaining incoming file has no live job: it is a temporary upload.
        for name in os.listdir(VIDEO_INCOMING_DIR):
            remove_quietly(os.path.join(VIDEO_INCOMING_DIR, name))

    def _mark_interrupted(self, job):
        job.update(status=INTERRUPTED, finished_at=_now(),
                   error={"code": "JOB_INTERRUPTED", "message": INTERRUPTED_MESSAGE})
        self._delete_job_temp_files(job["job_id"], keep_output=False)
        atomic_write_json(_job_path(job["job_id"]), job)
        logger.warning(f"[VideoJobs] job {job['job_id']} marked interrupted")

    def _delete_job_temp_files(self, job_id, keep_output):
        for name in os.listdir(VIDEO_INCOMING_DIR):
            if name.startswith(job_id):
                remove_quietly(os.path.join(VIDEO_INCOMING_DIR, name))
        if not keep_output:
            for ext in (".mp4", ".webm"):
                remove_quietly(os.path.join(PROCESSED_VIDEO_DIR, f"annotated_{job_id}{ext}"))

    # ------------------------------------------------------------- submit
    def pending_count(self):
        with self.lock:
            return len(self._active)

    def submit(self, upload, original_name=""):
        """Returns (http_status, body). Never raises for user errors."""
        ensure_dirs()
        if self.pending_count() >= VIDEO_MAX_PENDING_JOBS:
            return 429, _err("QUEUE_FULL", f"{VIDEO_MAX_PENDING_JOBS} videos are already queued or processing. "
                                           "Please wait for one to finish and try again.")
        if free_bytes(VIDEO_ROOT) < VIDEO_MIN_FREE_BYTES:
            return 507, _err("INSUFFICIENT_STORAGE", "The server is low on disk space, so new videos cannot be "
                                                     "accepted right now. Please contact the administrator.")
        job_id = uuid.uuid4().hex
        part = os.path.join(VIDEO_INCOMING_DIR, f"{job_id}.part")
        sha = hashlib.sha256()
        size = 0
        try:
            too_large = False
            with open(part, "wb") as out:
                while True:
                    chunk = upload.file.read(_CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > VIDEO_MAX_BYTES:
                        too_large = True
                        break
                    sha.update(chunk)
                    out.write(chunk)
            if too_large:
                remove_quietly(part)
                return 413, _err("VIDEO_TOO_LARGE", f"Video is larger than {VIDEO_MAX_BYTES // MB} MB.")
            if size == 0:
                remove_quietly(part)
                return 400, _err("INVALID_VIDEO", "The uploaded file is empty.")
            if free_bytes(VIDEO_ROOT) < VIDEO_MIN_FREE_BYTES:
                remove_quietly(part)
                return 507, _err("INSUFFICIENT_STORAGE", "The server is low on disk space, so this video "
                                                         "cannot be processed right now.")
            from app.services.video_service import VideoRejected, probe_video
            try:
                info = probe_video(part)
            except VideoRejected as e:
                remove_quietly(part)
                return e.http_status, _err(e.code, e.message)
            digest = sha.hexdigest()
            return self._enqueue(job_id, part, digest, size, info, original_name)
        except BaseException:
            remove_quietly(part)
            raise

    def _enqueue(self, job_id, part, digest, size, info, original_name):
        with self.lock:
            fp = read_json(_fp_path(digest)) or {"sha256": digest, "first_seen": _now(), "jobs": [], "actions": {}}
            status = fp.get("status")
            if status == COMPLETED:
                remove_quietly(part)
                job = self._new_job(job_id, digest, size, info, original_name, DUPLICATE)
                job.update(finished_at=_now(), duplicate_of=fp.get("completed_job_id"),
                           result=fp.get("result"),
                           message="This exact video was already processed. Showing the earlier result - "
                                   "no tolls or violations were recorded again.")
                atomic_write_json(_job_path(job_id), job)
                fp["jobs"].append(job_id)
                atomic_write_json(_fp_path(digest), fp)
                return 200, self.public(job)
            if status in ACTIVE and fp.get("active_job_id") in self._active:
                remove_quietly(part)
                return 409, _err("DUPLICATE_IN_PROGRESS", "This exact video is already being processed.",
                                 job_id=fp.get("active_job_id"))
            if len(self._active) >= VIDEO_MAX_PENDING_JOBS:
                remove_quietly(part)
                return 429, _err("QUEUE_FULL", f"{VIDEO_MAX_PENDING_JOBS} videos are already queued or "
                                               "processing. Please wait for one to finish and try again.")

            final = os.path.join(VIDEO_INCOMING_DIR, f"{job_id}.video")
            os.replace(part, final)
            job = self._new_job(job_id, digest, size, info, original_name, QUEUED)
            job["retry_of_previous_attempt"] = status in (FAILED, INTERRUPTED)
            atomic_write_json(_job_path(job_id), job)
            fp.update(status=QUEUED, active_job_id=job_id)
            fp["jobs"].append(job_id)
            atomic_write_json(_fp_path(digest), fp)
            self._active.add(job_id)
            self._queue.put(job_id)
            body = self.public(job)
            body["queue_position"] = len(self._active)
            return 202, body

    @staticmethod
    def _new_job(job_id, digest, size, info, original_name, status):
        return {
            "job_id": job_id, "sha256": digest, "status": status, "created_at": _now(),
            "started_at": None, "finished_at": None, "size_bytes": size,
            "original_name": re.sub(r"[^\w.\- ]", "_", original_name or "")[:80],
            "video_info": info, "progress": 0, "stage": status, "error": None, "result": None,
        }

    # ------------------------------------------------------------- worker
    def _worker(self):
        while not self._stop.is_set():
            job_id = self._queue.get()
            if job_id is None:
                # Wake-up marker from stop(). A marker left over from an
                # earlier stop() must not end a freshly started worker.
                if self._stop.is_set():
                    break
                continue
            try:
                self._run(job_id)
            except Exception:
                logger.exception(f"[VideoJobs] unexpected worker error for {job_id}")
            finally:
                with self.lock:
                    self._active.discard(job_id)
                try:
                    self.run_cleanup()
                except Exception:
                    logger.exception("[VideoJobs] cleanup failed")

    def _save(self, job):
        with self.lock:
            atomic_write_json(_job_path(job["job_id"]), job)

    def _set_fp(self, digest, **fields):
        with self.lock:
            fp = read_json(_fp_path(digest)) or {"sha256": digest, "jobs": [], "actions": {}}
            fp.update(fields)
            atomic_write_json(_fp_path(digest), fp)

    def _run(self, job_id):
        from app.services.video_service import JobInterrupted, VideoRejected, process_video
        job = read_json(_job_path(job_id))
        if not job or job.get("status") != QUEUED:
            return
        video = os.path.join(VIDEO_INCOMING_DIR, f"{job_id}.video")
        digest = job["sha256"]
        job.update(status=RUNNING, stage="processing", started_at=_now())
        self._save(job)
        self._set_fp(digest, status=RUNNING, active_job_id=job_id)

        last_save = [0.0]

        def progress(pct, analyzed, expected):
            if time.time() - last_save[0] < 2:
                return
            last_save[0] = time.time()
            job.update(progress=pct, frames_analyzed=analyzed, frames_expected=expected)
            try:
                self._save(job)
            except OSError as e:
                # Progress is informational; never fail a job (possibly after
                # tolls were recorded) because a status update could not be written.
                logger.warning(f"[VideoJobs] progress update for {job_id} not saved: {e}")

        try:
            result = process_video(video, progress_cb=progress,
                                   ledger=FingerprintLedger(self, digest, job_id),
                                   output_basename=f"annotated_{job_id}", stop_event=self._stop)
            remove_quietly(video)  # temporary upload; removed before reporting completion
            job.update(status=COMPLETED, stage="completed", progress=100, result=result, finished_at=_now())
            self._save(job)
            self._set_fp(digest, status=COMPLETED, completed_job_id=job_id, result=result, active_job_id=None)
            logger.info(f"[VideoJobs] job {job_id} completed")
        except JobInterrupted:
            job.update(status=INTERRUPTED, stage="interrupted", finished_at=_now(),
                       error={"code": "JOB_INTERRUPTED", "message": INTERRUPTED_MESSAGE})
            self._delete_job_temp_files(job_id, keep_output=False)
            self._save(job)
            self._set_fp(digest, status=INTERRUPTED, active_job_id=None)
        except VideoRejected as e:
            job.update(status=FAILED, stage="failed", finished_at=_now(),
                       error={"code": e.code, "message": e.message})
            self._save(job)
            self._set_fp(digest, status=FAILED, active_job_id=None)
        except Exception as e:
            logger.exception(f"[VideoJobs] job {job_id} failed")
            job.update(status=FAILED, stage="failed", finished_at=_now(),
                       error={"code": "PROCESSING_ERROR",
                              "message": "Video processing failed due to an internal error "
                                         f"({type(e).__name__}). You can upload the video again - vehicles "
                                         "already processed will not be charged twice."})
            self._delete_job_temp_files(job_id, keep_output=False)
            self._save(job)
            self._set_fp(digest, status=FAILED, active_job_id=None)
        finally:
            remove_quietly(video)  # the uploaded video is temporary (existing retention rule)

    # -------------------------------------------------------------- query
    def get(self, job_id):
        if not JOB_ID_RE.match(job_id or ""):
            return None
        job = read_json(_job_path(job_id))
        return self.public(job) if job else None

    def recent(self, limit=10):
        jobs = []
        for name in os.listdir(VIDEO_JOBS_DIR):
            if name.endswith(".json") and JOB_ID_RE.match(name[:-5]):
                j = read_json(os.path.join(VIDEO_JOBS_DIR, name))
                if j:
                    jobs.append(j)
        jobs.sort(key=lambda j: j.get("created_at") or "", reverse=True)
        return [self.public(j) for j in jobs[:limit]]

    @staticmethod
    def public(job):
        out = {k: job.get(k) for k in ("job_id", "status", "stage", "progress", "created_at", "started_at",
                                       "finished_at", "error", "result", "video_info", "original_name",
                                       "duplicate_of", "message", "frames_analyzed", "frames_expected",
                                       "retry_of_previous_attempt")}
        out["success"] = job.get("status") not in (FAILED, INTERRUPTED)
        res = out.get("result")
        if res and res.get("processed_video") and not os.path.exists(res["processed_video"]):
            res = dict(res, processed_video="", annotated_video_expired=True)
            out["result"] = res
        return out

    # ------------------------------------------------------------ cleanup
    def run_cleanup(self):
        cleanup_stale_temp_files()
        now = time.time()
        with self.lock:
            active = set(self._active)
        files = []
        for name in os.listdir(PROCESSED_VIDEO_DIR):
            if not ANNOTATED_RE.match(name):
                continue  # never touch evidence crops or anything else
            if name[len("annotated_"):len("annotated_") + 32] in active:
                continue
            path = os.path.join(PROCESSED_VIDEO_DIR, name)
            try:
                files.append((os.path.getmtime(path), os.path.getsize(path), path))
            except OSError:
                pass
        files.sort()
        cutoff = now - VIDEO_ANNOTATED_RETENTION_DAYS * 86400
        keep = []
        for mtime, size, path in files:
            if mtime < cutoff:
                remove_quietly(path)
            else:
                keep.append((mtime, size, path))
        total = sum(s for _, s, _ in keep)
        for mtime, size, path in keep:
            if total <= VIDEO_ANNOTATED_MAX_TOTAL_BYTES:
                break
            remove_quietly(path)
            total -= size
        job_cutoff = now - VIDEO_JOB_RECORD_RETENTION_DAYS * 86400
        for name in os.listdir(VIDEO_JOBS_DIR):
            path = os.path.join(VIDEO_JOBS_DIR, name)
            if not (name.endswith(".json") and JOB_ID_RE.match(name[:-5])):
                continue
            job = read_json(path)
            if job and job.get("status") not in ACTIVE and os.path.getmtime(path) < job_cutoff:
                remove_quietly(path)


def _err(code, message, **extra):
    body = {"success": False, "error_code": code, "message": message}
    body.update(extra)
    return body


job_manager = VideoJobManager()
