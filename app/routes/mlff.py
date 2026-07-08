from fastapi import APIRouter, UploadFile, File, Form
import shutil
import os

from app.services.mlff_service import process_vehicle

router = APIRouter()

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@router.post("/scan-vehicle")
async def scan_vehicle(
    fastag_number: str = Form(...),
    file: UploadFile = File(...)
):

    file_path = os.path.join(
        UPLOAD_DIR,
        file.filename
    )

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    result = process_vehicle(
        fastag_number=fastag_number,
        image_path=file_path
    )

    return result