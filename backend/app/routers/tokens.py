from __future__ import annotations

from fastapi import APIRouter, Depends

from app.config import USD_TO_INR_RATE
from app.core.token_tracker import get_usage, reset_usage
from app.deps import get_current_user, get_session_id

router = APIRouter(prefix="/tokens", tags=["tokens"])


@router.get("")
def token_usage(user: dict = Depends(get_current_user)):
    # Costs are tracked in US$ (how models are priced); the sidebar shows rupees at this rate.
    return {**get_usage(get_session_id(user)), "usd_to_inr_rate": USD_TO_INR_RATE}


@router.post("/reset")
def token_reset(user: dict = Depends(get_current_user)):
    reset_usage(get_session_id(user))
    return {"ok": True}
