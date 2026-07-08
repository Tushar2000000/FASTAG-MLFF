from app.database.db import create_violation

def verify_vehicle(rfid_plate, anpr_plate):

    if rfid_plate == anpr_plate:

        return {

            "verified": True,

            "reason": "Vehicle Match"

        }

    create_violation(

        rfid_plate,

        "RFID and ANPR Mismatch"

    )

    return {

        "verified": False,

        "reason": "Possible FASTag Fraud"

    }