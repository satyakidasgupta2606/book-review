"""Masters > Board/University, Stream, Degree — see core/list_masters.py."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from app.config import LIST_MASTERS
from app.core.firebase_client import init_firebase
from app.core.list_masters import ListMasterError, create_item, delete_item, list_items, rename_item
from app.deps import get_current_user, require_admin

router = APIRouter(prefix="/masters", tags=["masters"])


class ListMasterRequest(BaseModel):
    name: str


class ListMasterItem(BaseModel):
    id: str
    name: str


def _kind(kind: str) -> str:
    if kind not in LIST_MASTERS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f'Unknown master "{kind}".')
    return kind


@router.get("/{kind}", response_model=list[ListMasterItem])
def get_items(kind: str, user: dict = Depends(get_current_user)):
    """Readable by any signed-in user (for dropdowns); changes are admin-only."""
    try:
        return list_items(init_firebase(), _kind(kind))
    except ListMasterError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.post("/{kind}", response_model=ListMasterItem)
def add_item(kind: str, body: ListMasterRequest, user: dict = Depends(require_admin)):
    try:
        return create_item(init_firebase(), _kind(kind), body.name)
    except ListMasterError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.put("/{kind}/{item_id}", response_model=ListMasterItem)
def update_item(kind: str, item_id: str, body: ListMasterRequest, user: dict = Depends(require_admin)):
    try:
        return rename_item(init_firebase(), _kind(kind), item_id, body.name)
    except ListMasterError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.delete("/{kind}/{item_id}")
def remove_item(kind: str, item_id: str, user: dict = Depends(require_admin)):
    try:
        delete_item(init_firebase(), _kind(kind), item_id)
    except ListMasterError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(e))
    return {"deleted": item_id}
