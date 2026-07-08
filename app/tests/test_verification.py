from app.services.verification_service import verify_vehicle

print(
    verify_vehicle(
        "MH02FE4978",
        "MH02FE4978"
    )
)

print(
    verify_vehicle(
        "MH02FE4978",
        "DL3CAB1234"
    )
)