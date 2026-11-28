from fastapi import APIRouter, UploadFile, File, HTTPException
from starlette.concurrency import run_in_threadpool
import os
import shutil
import uuid
import threading

from app.services.video_service import process_video

router = APIRouter()
VIDEO_LOCK = threading.Lock()

@router.post("/scan-video")
async def scan_video(file: UploadFile = File(...)):

    if not VIDEO_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=429, detail="Another video is processing. Please wait.")

    video_path = None

    try:
        os.makedirs("videos", exist_ok=True)
        video_path = f"videos/{uuid.uuid4()}.mp4"

        with open(video_path, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        result = await run_in_threadpool(process_video, video_path)
        return result

    finally:
        if video_path and os.path.exists(video_path):
            os.remove(video_path)
        VIDEO_LOCK.release()
        await file.close()
