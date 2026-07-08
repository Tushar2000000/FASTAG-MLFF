from fastapi import APIRouter
from app.database.db import get_daily_revenue
from app.database.db import get_recent_transactions
from app.database.db import get_total_revenue
from app.database.db import (
    get_total_revenue,
    get_total_vehicles,
    get_total_transactions,
    get_total_violations
)
from app.database.db import get_recent_violations

router = APIRouter(
    prefix="/analytics",
    tags=["Analytics"]
)


@router.get("/revenue")
def revenue():

    total = get_total_revenue()

    return {
        "total_revenue": total
    }
@router.get("/dashboard")
def dashboard():

    return {
        "total_revenue": get_total_revenue(),
        "total_vehicles": get_total_vehicles(),
        "total_transactions": get_total_transactions(),
        "total_violations": get_total_violations()
    }
    
@router.get("/recent-transactions")
def recent_transactions():

    return get_recent_transactions()

@router.get("/recent-violations")
def recent_violations():

    return get_recent_violations()
@router.get("/revenue-chart")
def revenue_chart():

    return get_daily_revenue()
def revenue_chart():

    return {
        "labels": [
            "Mon",
            "Tue",
            "Wed",
            "Thu",
            "Fri",
            "Sat",
            "Sun"
        ],
        "values": [
            450,
            520,
            610,
            700,
            850,
            920,
            1100
        ]
    }