"""
BookReview API — app/core/list_masters.py
──────────────────────────────────────────
Masters > Board/University, Stream and Degree: admin-managed lists of names, one Firestore
collection each (LIST_MASTERS in config.py). Names are unique per list, ignoring case and
repeated spaces.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.config import LIST_MASTER_NAME_MAX, LIST_MASTERS

logger = logging.getLogger(__name__)


class ListMasterError(Exception):
    """A problem with a list-master operation (the message is shown to the user)."""


def _norm(name: str) -> str:
    return " ".join((name or "").split())


def _collection(db, kind: str):
    if kind not in LIST_MASTERS:
        raise ListMasterError(f'Unknown master "{kind}".')
    if db is None:
        raise ListMasterError("The database is not available.")
    return db.collection(LIST_MASTERS[kind]["collection"])


def _label(kind: str) -> str:
    return LIST_MASTERS[kind]["label"]


def _check_name(kind: str, name: str) -> str:
    name = _norm(name)
    if not name:
        raise ListMasterError(f"{_label(kind)} name cannot be empty.")
    if len(name) > LIST_MASTER_NAME_MAX:
        raise ListMasterError(f"{_label(kind)} name is too long (max {LIST_MASTER_NAME_MAX} characters).")
    return name


def list_items(db, kind: str) -> list[dict]:
    """[{id, name}] sorted by name, ignoring case."""
    col = _collection(db, kind)
    try:
        items = [{"id": d.id, "name": (d.to_dict() or {}).get("name", "")} for d in col.stream()]
    except Exception:
        logger.exception("list_items failed for %s", kind)
        return []
    items = [i for i in items if i["name"]]
    items.sort(key=lambda i: i["name"].lower())
    return items


def create_item(db, kind: str, name: str) -> dict:
    name = _check_name(kind, name)
    if any(i["name"].lower() == name.lower() for i in list_items(db, kind)):
        raise ListMasterError(f'{_label(kind)} "{name}" already exists.')
    ref = _collection(db, kind).document()
    ref.set({"name": name, "created_at": datetime.now(timezone.utc).isoformat()})
    return {"id": ref.id, "name": name}


def canonical_name(db, kind: str, name: str) -> str | None:
    """The stored spelling of `name` in this list, or None if it isn't there."""
    n = _norm(name).lower()
    return next((i["name"] for i in list_items(db, kind) if i["name"].lower() == n), None)


def _books_using(db, kind: str, name: str) -> list:
    """Book records whose field for this list holds `name`."""
    from app.config import COLLECTION_REVIEWS

    field = LIST_MASTERS[kind]["book_field"]
    return [d for d in db.collection(COLLECTION_REVIEWS).stream() if (d.to_dict() or {}).get(field) == name]


def _students_using(db, kind: str, name: str) -> list:
    """Student records (Student menu) whose field for this list holds `name`."""
    from app.config import COLLECTION_STUDENTS

    field = LIST_MASTERS[kind]["book_field"]          # students use the same field names as books
    return [d for d in db.collection(COLLECTION_STUDENTS).stream() if (d.to_dict() or {}).get(field) == name]


def rename_item(db, kind: str, item_id: str, name: str) -> dict:
    """Renames an entry and every book and student that uses it."""
    name = _check_name(kind, name)
    items = list_items(db, kind)
    cur = next((i for i in items if i["id"] == item_id), None)
    if cur is None:
        raise ListMasterError(f"{_label(kind)} not found.")
    if any(i["id"] != item_id and i["name"].lower() == name.lower() for i in items):
        raise ListMasterError(f'{_label(kind)} "{name}" already exists.')
    _collection(db, kind).document(item_id).set({"name": name}, merge=True)
    if cur["name"] != name:
        for d in _books_using(db, kind, cur["name"]) + _students_using(db, kind, cur["name"]):
            d.reference.set({LIST_MASTERS[kind]["book_field"]: name}, merge=True)
    return {"id": item_id, "name": name}


def delete_item(db, kind: str, item_id: str) -> None:
    item = next((i for i in list_items(db, kind) if i["id"] == item_id), None)
    if item is None:
        raise ListMasterError(f"{_label(kind)} not found.")
    books = len(_books_using(db, kind, item["name"]))
    if books:
        raise ListMasterError(f'Cannot delete "{item["name"]}" — {books} book(s) use it. '
                              f"Change those books in Book Details first.")
    students = len(_students_using(db, kind, item["name"]))
    if students:
        raise ListMasterError(f'Cannot delete "{item["name"]}" — {students} student(s) use it. '
                              f"Change those students in Student first.")
    if kind == "streams":                           # subjects belong to a stream
        from app.core.firebase_client import subjects_in_stream
        used = subjects_in_stream(db, item_id)
        if used:
            raise ListMasterError(
                f'Cannot delete "{item["name"]}" — {len(used)} subject(s) belong to it '
                f'({", ".join(used[:5])}{"…" if len(used) > 5 else ""}). Move or delete them in Masters > Subject first.')
    _collection(db, kind).document(item_id).delete()
