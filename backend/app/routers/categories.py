"""Masters > Subject (stored as categories; each subject belongs to a Stream)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.core.firebase_client import (
    CategoryError, create_category, delete_category, init_firebase, list_categories, rename_category,
)
from app.deps import get_current_user, require_admin
from app.models.schemas import CategoryItem, CategoryRequest

router = APIRouter(prefix="/categories", tags=["categories"])


@router.get("", response_model=list[CategoryItem])
def get_categories(user: dict = Depends(get_current_user)):
    """Readable by any signed-in user (dropdowns); writes are admin-only."""
    return list_categories(init_firebase())


@router.post("", response_model=CategoryItem)
def add_category(body: CategoryRequest, user: dict = Depends(require_admin)):
    try:
        return create_category(init_firebase(), body.name, body.stream_id)
    except CategoryError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.put("/{cat_id}", response_model=CategoryItem)
def update_category(cat_id: str, body: CategoryRequest, user: dict = Depends(require_admin)):
    try:
        return rename_category(init_firebase(), cat_id, body.name, body.stream_id)
    except CategoryError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.delete("/{cat_id}")
def remove_category(cat_id: str, user: dict = Depends(require_admin)):
    try:
        delete_category(init_firebase(), cat_id)
    except CategoryError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return {"deleted": cat_id}
