from fastapi import APIRouter, UploadFile, File
import os
import shutil

from app.services.video_service import process_video

router = APIRouter()


@router.post("/scan-video")
async def scan_video(file: UploadFile = File(...)):

    os.makedirs("videos", exist_ok=True)

    video_path = f"videos/{file.filename}"

    with open(video_path, "wb") as buffer:

        shutil.copyfileobj(file.file, buffer)

    result = process_video(video_path)

    return result