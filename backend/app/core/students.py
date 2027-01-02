"""
BookReview API — app/core/students.py
──────────────────────────────────────
Student menu: admins add, search, edit and delete students. Each student has a
Board/University, Degree and Stream (Masters names, checked against Masters), a name,
address, state, PIN, roll number, mobile number and email. A roll number is unique
within the same Board/University + Degree + Stream.

Students hold personal data: every endpoint is admin-only, and records stay in Firestore
(never in logs, exports or the repo).
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime, timezone

from app.config import (COLLECTION_STUDENTS, STUDENT_ADDRESS_MAX, STUDENT_MOBILE_DIGITS, STUDENT_NAME_MAX,
                        STUDENT_PIN_DIGITS, STUDENT_ROLL_MAX, STUDENT_SEARCH_LIMIT, STUDENT_STATE_MAX)
from app.core.list_masters import canonical_name

FIELDS = ("board", "degree", "stream", "name", "address", "state", "pin", "roll_no", "mobile", "email")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class StudentError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _clean(db, data: dict) -> dict:
    """Checks and tidies a student's fields; raises StudentError with a message for the form."""
    out = {k: " ".join(str(data.get(k) or "").split()) for k in FIELDS}
    out["address"] = str(data.get("address") or "").strip()
    for kind, key, label in (("boards", "board", "Board/University"), ("degrees", "degree", "Degree"),
                             ("streams", "stream", "Stream")):
        if not out[key]:
            raise StudentError(f"Choose a {label}.")
        name = canonical_name(db, kind, out[key])
        if not name:
            raise StudentError(f'{label} "{out[key]}" isn\'t in Masters → {label}.')
        out[key] = name
    if not out["name"]:
        raise StudentError("Enter the student's name.")
    if not out["roll_no"]:
        raise StudentError("Enter the roll number.")
    for key, most, label in (("name", STUDENT_NAME_MAX, "Name"), ("address", STUDENT_ADDRESS_MAX, "Address"),
                             ("state", STUDENT_STATE_MAX, "State"), ("roll_no", STUDENT_ROLL_MAX, "Roll No")):
        if len(out[key]) > most:
            raise StudentError(f"{label} can be at most {most} characters.")
    pin = re.sub(r"\s", "", out["pin"])
    if pin and not re.fullmatch(rf"\d{{{STUDENT_PIN_DIGITS}}}", pin):
        raise StudentError(f"PIN must be {STUDENT_PIN_DIGITS} digits.")
    out["pin"] = pin
    mobile = re.sub(r"[\s\-()]", "", out["mobile"])
    mobile = re.sub(r"^(\+91|0091|0)(?=\d{10}$)", "", mobile)
    if mobile and not re.fullmatch(rf"\d{{{STUDENT_MOBILE_DIGITS}}}", mobile):
        raise StudentError(f"Mobile No must be {STUDENT_MOBILE_DIGITS} digits.")
    out["mobile"] = mobile
    out["email"] = out["email"].lower()
    if out["email"] and not _EMAIL_RE.match(out["email"]):
        raise StudentError("Enter a valid email address.")
    return out


def _all(db) -> list[dict]:
    rows = []
    for d in db.collection(COLLECTION_STUDENTS).stream():
        row = d.to_dict() or {}
        row["id"] = d.id
        rows.append(row)
    return rows


def _check_roll(db, data: dict, own_id: str | None) -> None:
    key = lambda r: (r.get("board", "").lower(), r.get("degree", "").lower(), r.get("stream", "").lower(),
                     r.get("roll_no", "").lower())
    clash = next((r for r in _all(db) if r["id"] != own_id and key(r) == key(data)), None)
    if clash:
        raise StudentError(f'Roll No {data["roll_no"]} is already used by {clash.get("name")} in '
                           f'{data["board"]} · {data["degree"]} · {data["stream"]}.', 409)


def search(db, q: str = "") -> list[dict]:
    """Students whose name, roll no, mobile, email, board, degree, stream, state or PIN contain
    every word of `q` (all students when q is empty), sorted by name."""
    words = q.lower().split()
    rows = [r for r in _all(db)
            if all(w in " ".join(str(r.get(k, "")) for k in FIELDS if k != "address").lower() + " "
                   + str(r.get("address", "")).lower() for w in words)]
    rows.sort(key=lambda r: (r.get("name", "").lower(), r.get("roll_no", "")))
    return rows[:STUDENT_SEARCH_LIMIT]


def create(db, data: dict, by: str) -> dict:
    clean = _clean(db, data)
    _check_roll(db, clean, None)
    now = datetime.now(timezone.utc).isoformat()
    doc_id = secrets.token_hex(8)
    rec = {**clean, "created_at": now, "updated_at": now, "created_by": by}
    db.collection(COLLECTION_STUDENTS).document(doc_id).set(rec)
    return {**rec, "id": doc_id}


def update(db, student_id: str, data: dict) -> dict:
    ref = db.collection(COLLECTION_STUDENTS).document(student_id)
    cur = ref.get()
    if not cur.exists:
        raise StudentError("Student not found.", 404)
    clean = _clean(db, data)
    _check_roll(db, clean, student_id)
    clean["updated_at"] = datetime.now(timezone.utc).isoformat()
    ref.set(clean, merge=True)
    return {**(cur.to_dict() or {}), **clean, "id": student_id}


def delete(db, student_id: str) -> None:
    ref = db.collection(COLLECTION_STUDENTS).document(student_id)
    if not ref.get().exists:
        raise StudentError("Student not found.", 404)
    ref.delete()
