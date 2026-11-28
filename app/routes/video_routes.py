from fastapi import APIRouter, File, UploadFile
from fastapi.responses import JSONResponse

from app.services.video_jobs import job_manager

router = APIRouter()


@router.on_event("startup")
def _start_video_worker():
    job_manager.start()


@router.on_event("shutdown")
def _stop_video_worker():
    job_manager.stop()


@router.post("/scan-video")
def scan_video(file: UploadFile = File(...)):
    """
    Accepts a video and queues it for background processing.
      202 -> {"job_id": ..., "status": "queued"}; poll GET /video-jobs/{job_id}
      200 -> {"status": "duplicate", "result": {...}} (same video already processed)
      4xx/5xx -> {"success": false, "error_code": ..., "message": ...}
    """
    try:
        status, body = job_manager.submit(file, original_name=file.filename or "")
    finally:
        file.file.close()
    return JSONResponse(status_code=status, content=body)


@router.get("/video-jobs/{job_id}")
def video_job_status(job_id: str):
    job = job_manager.get(job_id)
    if job is None:
        return JSONResponse(status_code=404, content={
            "success": False, "error_code": "JOB_NOT_FOUND",
            "message": "This video job was not found. It may have expired - please upload the video again."})
    return job


@router.get("/video-jobs")
def recent_video_jobs(limit: int = 10):
    return {"jobs": job_manager.recent(max(1, min(limit, 50)))}
