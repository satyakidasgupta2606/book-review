"""Student menu — see core/students.py. Admin-only: students hold personal data."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.core import students as st
from app.core.firebase_client import init_firebase
from app.deps import require_admin

router = APIRouter(prefix="/students", tags=["students"])


class StudentRequest(BaseModel):
    board: str = ""
    degree: str = ""
    stream: str = ""
    name: str = ""
    address: str = ""
    state: str = ""
    pin: str = ""
    roll_no: str = ""
    mobile: str = ""
    email: str = ""


def _db():
    db = init_firebase()
    if db is None:
        raise HTTPException(503, "The database isn't available.")
    return db


@router.get("")
def list_students(q: str = "", user: dict = Depends(require_admin)):
    """Search (every word of q must match); an empty q lists every student (Show All)."""
    return st.search(_db(), q)


@router.post("")
def add_student(body: StudentRequest, user: dict = Depends(require_admin)):
    try:
        return st.create(_db(), body.model_dump(), by=user["email"])
    except st.StudentError as ex:
        raise HTTPException(ex.status_code, str(ex))


@router.put("/{student_id}")
def edit_student(student_id: str, body: StudentRequest, user: dict = Depends(require_admin)):
    try:
        return st.update(_db(), student_id, body.model_dump())
    except st.StudentError as ex:
        raise HTTPException(ex.status_code, str(ex))


@router.delete("/{student_id}")
def remove_student(student_id: str, user: dict = Depends(require_admin)):
    try:
        st.delete(_db(), student_id)
    except st.StudentError as ex:
        raise HTTPException(ex.status_code, str(ex))
    return {"deleted": student_id}
