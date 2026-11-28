from fastapi import APIRouter, File, Form, UploadFile
from fastapi.responses import JSONResponse

from app.services.image_io import ImageValidationError, save_image_upload
from app.services.mlff_service import process_vehicle

router = APIRouter()


# Plain `def`: runs in the thread pool so OCR never blocks the event loop.
@router.post("/scan-vehicle")
def scan_vehicle(
    fastag_number: str = Form(...),
    file: UploadFile = File(...)
):
    try:
        file_path = save_image_upload(file)
    except ImageValidationError as e:
        return JSONResponse(status_code=e.http_status, content=e.to_response())
    finally:
        file.file.close()

    return process_vehicle(
        fastag_number=fastag_number,
        image_path=file_path
    )
