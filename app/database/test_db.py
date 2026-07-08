from rapidfuzz import process

from app.database.db import (
    get_all_plate_numbers
)

plates = get_all_plate_numbers()

ocr_plate = "DL3CAB1Z34"

match = process.extractOne(
    ocr_plate,
    plates
)

print(match)