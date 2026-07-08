from fastapi import APIRouter

from app.services.mlff_service import process_vehicle

router = APIRouter()


@router.post("/scan_rfid")
def scan_rfid(data: dict):

    fastag_number = data["fastag_number"]

    toll_amount = data["toll_amount"]

    result = process_vehicle(
        fastag_number,
        toll_amount
    )

    return result