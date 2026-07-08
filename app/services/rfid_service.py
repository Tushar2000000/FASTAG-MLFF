from app.database.db import get_fastag_by_number


def scan_fastag(fastag_number):

    details = get_fastag_by_number(fastag_number)

    if details:

        return {
            "success": True,
            "vehicle": details
        }

    return {
        "success": False,
        "message": "FASTag Not Found"
    }