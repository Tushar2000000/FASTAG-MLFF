from app.services.anpr_service import scan_vehicle

result = scan_vehicle(
    "data/cartest.jpeg"
)

print(result)