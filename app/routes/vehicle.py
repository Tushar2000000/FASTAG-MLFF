from fastapi import APIRouter, UploadFile, File
from fastapi.responses import JSONResponse
from app.services.image_io import ImageValidationError, save_image_upload
from app.database.db import delete_vehicle
from app.database.db import search_vehicle
from app.database.db import update_vehicle
from pydantic import BaseModel
from app.database.db import recharge_fastag
from app.database.db import (
    get_all_vehicles,
    add_vehicle,
    get_fastag_details,
    deduct_toll
)

from app.services.anpr_service import scan_anpr

router = APIRouter()

class Vehicle(BaseModel):

    plate_number: str
    owner_name: str
    vehicle_type: str
    brand: str
    model: str
    color: str
    phone_number: str
    balance: float = 500

class TollRequest(BaseModel):
    plate_number: str
    toll_amount: float

@router.post("/deduct_toll")
def toll_deduction(
    request: TollRequest
):

    return deduct_toll(
        request.plate_number,
        request.toll_amount
    )
@router.get("/vehicles")
def get_vehicles():
    return get_all_vehicles()


@router.post("/vehicle")
def create_vehicle(vehicle: Vehicle):

    return add_vehicle(
        vehicle.plate_number,
        vehicle.owner_name,
        vehicle.vehicle_type,
        vehicle.brand,
        vehicle.model,
        vehicle.color,
        vehicle.phone_number,
        vehicle.balance
    )

@router.get("/fastag/{plate_number}")
def get_fastag(plate_number: str):

    return get_fastag_details(
        plate_number
    )
@router.post("/upload")
def upload_vehicle_image(file: UploadFile = File(...)):
    # Same safe upload handling as /scan-image; plain `def` so OCR runs in
    # the thread pool instead of blocking the event loop.
    try:
        file_path = save_image_upload(file)
    except ImageValidationError as e:
        return JSONResponse(status_code=e.http_status, content=e.to_response())
    finally:
        file.file.close()

    return scan_anpr(file_path)
@router.get("/search/{plate_number}")
def search(plate_number: str):

    vehicle = search_vehicle(plate_number)

    if vehicle is None:
        return {
            "success": False,
            "message": "Vehicle Not Found"
        }

    return {
        "success": True,
        "vehicle": vehicle
    }
class RechargeRequest(BaseModel):
    plate_number: str
    amount: float
@router.post("/recharge")
def recharge(request: RechargeRequest):

    return recharge_fastag(
        request.plate_number,
        request.amount
    )
@router.delete("/vehicle/{plate_number}")
def remove_vehicle(plate_number: str):

    return delete_vehicle(plate_number)
class UpdateVehicle(BaseModel):

    plate_number:str
    owner_name:str
    vehicle_type:str
    brand:str
    model:str
    color:str
    
@router.put("/vehicle")
def edit_vehicle(data: UpdateVehicle):

    return update_vehicle(

        data.plate_number,
        data.owner_name,
        data.vehicle_type,
        data.brand,
        data.model,
        data.color

    )
