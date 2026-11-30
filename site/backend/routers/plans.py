# backend/routers/plans.py
from fastapi import APIRouter
from config import PLANS, MONEY_BACK_DAYS, SUPPORT_URL

router = APIRouter()

@router.get("/")
def get_plans():
    trial = PLANS.get("trial")
    return {
        "plans": [
            {"id": pid, **{k: v for k, v in p.items() if k != "is_trial"}}
            for pid, p in PLANS.items()
            if not p.get("is_trial")
        ],
        "trial": {"id": "trial", **{k: v for k, v in trial.items() if k != "is_trial"}} if trial else None,
        "money_back_days": MONEY_BACK_DAYS,
        "support_url": SUPPORT_URL,
    }
