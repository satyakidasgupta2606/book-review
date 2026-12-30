"""
BookReview API — app/routers/thinking.py
─────────────────────────────────────────
Masters > Thinking Levels. Any signed-in user can read it (it feeds the Thinking dropdowns);
only admins can change it. Model ids contain ":" and "/", so they travel in the body /
query string rather than the path.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.config import REASONING_MODEL_TYPES
from app.core import thinking as th
from app.core.firebase_client import (
    delete_thinking_levels, init_firebase, list_model_pricing, list_thinking_levels, set_thinking_levels,
)
from app.deps import get_current_user, require_admin

router = APIRouter(prefix="/thinking-levels", tags=["thinking-levels"])

_PARAM_RE = re.compile(r"^[a-z_][a-z0-9_]{1,40}$")


class LevelItem(BaseModel):
    name: str = Field(..., max_length=40)     # shown in the dropdowns
    value: str = Field("", max_length=40)     # sent to the API (blank = same as name, lower-case)
    order: int = 1                            # 1 = least thinking


class ThinkingLevelsRequest(BaseModel):
    model_id: str
    parameter: str
    levels: list[LevelItem]


def _chat_models(db) -> dict[str, str]:
    """Registered chat and Read Pages models (the types with "Reasoning Model") → display name."""
    return {m["model_id"]: (m.get("display_name") or m["model_id"])
            for m in list_model_pricing(db) if m.get("model_type", "model") in REASONING_MODEL_TYPES}


@router.get("")
def get_levels(user: dict = Depends(get_current_user)):
    """Every registered chat model with its parameter and level line items."""
    db = init_firebase()
    saved = {r["model_id"]: th.normalise(r) | {"updated_by": r.get("updated_by", ""),
                                                "updated_at": r.get("updated_at")}
             for r in list_thinking_levels(db)}
    out = []
    for mid, name in sorted(_chat_models(db).items(), key=lambda kv: kv[1].lower()):
        r = saved.get(mid)
        info = th.model_info(mid)
        out.append({"model_id": mid, "display_name": name,
                    "reasons": info["reasons"], "provider": info["provider"],
                    "reasoning_flag": th.flagged(mid),
                    "configured": bool(r and r["levels"]),
                    "parameter": r["parameter"] if r else "",
                    "levels": r["levels"] if r else [],
                    "updated_by": (r or {}).get("updated_by", ""), "updated_at": (r or {}).get("updated_at")})
    # Suggestions for the "Parameter sent" box: every keyword already saved, so a new one
    # appears for all models once it is used.
    names = {m["parameter"] for m in out if m["parameter"]}
    return {"parameters": sorted(names), "models": out}


@router.put("")
def save_levels(body: ThinkingLevelsRequest, user: dict = Depends(require_admin)):
    db = init_firebase()
    mid = body.model_id.strip()
    if mid not in _chat_models(db):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Unknown model. Add it first in Masters → Add Model (Model Type: LLM model).")
    param = body.parameter.strip()
    if not param:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Enter the parameter the provider expects, e.g. thinking_level.")
    if not _PARAM_RE.match(param) or param == "auto":
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Parameter must be a keyword like thinking_level or reasoning_effort.")
    if not body.levels:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Add at least one level, or use Remove to send no thinking setting.")
    seen, items = set(), []
    for it in body.levels:
        name = it.name.strip()
        value = it.value.strip() or name.lower()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Every level needs a name.")
        if name.lower() in th.RESERVED:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f'"{name}" is used by the dropdowns; choose another level name.')
        if name.lower() in seen:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f'Level "{name}" is listed twice.')
        seen.add(name.lower())
        items.append({"name": name, "value": value, "order": int(it.order)})
    items.sort(key=lambda x: x["order"])
    if not set_thinking_levels(db, mid, param, items, user.get("email", "")):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not save. Please try again.")
    th.clear_cache()
    return {"model_id": mid, "parameter": param, "levels": items}


@router.delete("")
def remove_levels(model_id: str = Query(...), user: dict = Depends(require_admin)):
    if not delete_thinking_levels(init_firebase(), model_id.strip()):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not remove. Please try again.")
    th.clear_cache()
    return {"deleted": model_id}
