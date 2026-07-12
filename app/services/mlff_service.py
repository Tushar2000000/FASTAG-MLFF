from app.services.rfid_service import scan_fastag
from app.services.anpr_service import scan_anpr
from app.services.verification_service import verify_vehicle
from app.database.db import deduct_toll
from app.services.toll_service import calculate_toll
from app.utils.logger import logger
from app.services.sms_service import send_sms


def process_vehicle(
    fastag_number=None,
    image_path=None
):

    logger.info("MLFF Controller Started")

    # =====================================================
    # RFID + ANPR
    # =====================================================

    if fastag_number and image_path:

        logger.info("Using RFID + ANPR Verification Flow")

        rfid_result = scan_fastag(fastag_number)

        if not rfid_result["success"]:
            return {
                "success": False,
                "message": "FASTag Not Found"
            }

        anpr_result = scan_anpr(image_path)

        if not anpr_result["success"]:
            return anpr_result

        vehicle = rfid_result["vehicle"]

        verification = verify_vehicle(
            vehicle["plate_number"],
            anpr_result["vehicle"]["plate_number"]
        )

        if not verification["verified"]:

            send_sms(
                vehicle["phone_number"],
                "⚠ Possible FASTag Fraud Detected."
            )

            return {

                "success": False,

                "fraud": True,

                "verification": "VIOLATION",

                "plate_number": anpr_result["vehicle"]["plate_number"],

                "reason": verification["reason"],

                "message": verification["reason"],

                "processed_image":
                anpr_result.get("processed_image", "")

            }

        toll_amount = calculate_toll(
            vehicle["vehicle_type"]
        )

        old_balance = vehicle["balance"]

        toll_result = deduct_toll(
            vehicle["plate_number"],
            toll_amount
        )

        if toll_result["success"]:

            send_sms(
                vehicle["phone_number"],
                f"₹{toll_amount} deducted. Remaining Balance ₹{toll_result.get('remaining_balance', vehicle['balance'])}"
            )

        return {

            "success": True,

            "method": "RFID + ANPR",

            "verification": "VERIFIED",

            "plate_number": vehicle["plate_number"],

            "owner_name": vehicle["owner_name"],

            "vehicle_name": vehicle["brand"] + " " + vehicle["model"],

            "vehicle_type": vehicle["vehicle_type"],

            "fastag_number": vehicle["fastag_number"],

            "old_balance": old_balance,

            "toll_amount": toll_amount,

            "remaining_balance": toll_result.get(
                "remaining_balance",
                vehicle["balance"]
            ),

            "processed_image":
            anpr_result.get("processed_image", "")

        }

    # =====================================================
    # RFID ONLY
    # =====================================================

    if fastag_number:

        logger.info("Using RFID Flow")

        rfid_result = scan_fastag(fastag_number)

        if not rfid_result["success"]:
            return {

                "success": False,

                "message": "FASTag Not Found"

            }

        vehicle = rfid_result["vehicle"]

        toll_amount = calculate_toll(
            vehicle["vehicle_type"]
        )

        old_balance = vehicle["balance"]

        toll_result = deduct_toll(
            vehicle["plate_number"],
            toll_amount
        )

        if toll_result["success"]:

            send_sms(
                vehicle["phone_number"],
                f"₹{toll_amount} deducted. Remaining Balance ₹{toll_result.get('remaining_balance', vehicle['balance'])}"
           )

        return {

            "success": True,

            "method": "RFID",

            "verification": "RFID VERIFIED",

            "plate_number": vehicle["plate_number"],

            "owner_name": vehicle["owner_name"],

            "vehicle_name": vehicle["brand"] + " " + vehicle["model"],

            "vehicle_type": vehicle["vehicle_type"],

            "fastag_number": vehicle["fastag_number"],

            "old_balance": old_balance,

            "toll_amount": toll_amount,

            "remaining_balance": toll_result.get(
                "remaining_balance",
                vehicle["balance"]
            ),

            "processed_image": ""

        }

    # =====================================================
    # ANPR ONLY
    # =====================================================

    if image_path:

        logger.info("Using ANPR Flow")

        anpr_result = scan_anpr(image_path)

        if not anpr_result["success"]:
            return anpr_result

        vehicle = anpr_result["vehicle"]

        toll_amount = calculate_toll(
            vehicle["vehicle_type"]
        )

        old_balance = vehicle["balance"]

        toll_result = deduct_toll(
            vehicle["plate_number"],
            toll_amount
        )

        if toll_result["success"]:

            send_sms(
                vehicle["phone_number"],
                f"₹{toll_amount} deducted. Remaining Balance ₹{toll_result['remaining_balance']}"
            )

        return {

            "success": True,

            "method": "ANPR",

            "verification": "ANPR VERIFIED",

            "plate_number": vehicle["plate_number"],

            "owner_name": vehicle["owner_name"],

            "vehicle_name": vehicle["brand"] + " " + vehicle["model"],

            "vehicle_type": vehicle["vehicle_type"],

            "fastag_number": vehicle["fastag_number"],

            "old_balance": old_balance,

            "toll_amount": toll_amount,

            "remaining_balance": toll_result.get(
                "remaining_balance",
                vehicle["balance"]
            ),

            "processed_image":
            anpr_result.get("processed_image", "")

        }

    # =====================================================
    # INVALID REQUEST
    # =====================================================

    return {

        "success": False,

        "message": "Provide fastag_number or image_path"

    }