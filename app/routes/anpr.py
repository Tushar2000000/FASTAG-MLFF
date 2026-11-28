from fastapi import APIRouter, File, UploadFile
from fastapi.responses import JSONResponse

from app.database.db import get_scan_history
from app.services.anpr_service import scan_anpr
from app.services.image_io import ImageValidationError, save_image_upload

router = APIRouter()


# Plain `def` (not async): FastAPI runs it in the thread pool, so a long OCR
# job never blocks the event loop (dashboard / health checks stay responsive).
@router.post("/scan-image")
def scan_image(file: UploadFile = File(...)):
    try:
        file_path = save_image_upload(file)
    except ImageValidationError as e:
        return JSONResponse(status_code=e.http_status, content=e.to_response())
    finally:
        file.file.close()
    return scan_anpr(file_path)


@router.get("/scan-history")
def history():
    return get_scan_history()
