from app.database.db import (
    get_total_revenue,
    get_total_transactions,
    get_total_vehicles,
    get_total_violations
)

print("Revenue:", get_total_revenue())
print("Transactions:", get_total_transactions())
print("Vehicles:", get_total_vehicles())
print("Violations:", get_total_violations())