from fastapi import APIRouter, UploadFile, File
import shutil
import os

from app.database.db import get_scan_history
from app.services.anpr_service import scan_anpr

router = APIRouter()

UPLOAD_DIR = "uploads"
os.makedirs(UPLOAD_DIR, exist_ok=True)


@router.post("/scan-image")
async def scan_image(file: UploadFile = File(...)):

    file_path = os.path.join(UPLOAD_DIR, file.filename)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file.file, buffer)

    result = scan_anpr(file_path)

    return result


@router.get("/scan-history")
def history():

    return get_scan_history()