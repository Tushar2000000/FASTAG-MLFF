from rapidfuzz import process

from app.database.db import (
    get_all_plate_numbers,
    get_vehicle_by_plate
)

plates = get_all_plate_numbers()

ocr_text = "MHOzFE4978"

match = process.extractOne(
    ocr_text,
    plates
)

print("Best Match:", match)

if match and match[1] >= 80:

    vehicle = get_vehicle_by_plate(match[0])

    print("\nVehicle Details:")
    print(vehicle)

else:

    print("Vehicle Not Found")