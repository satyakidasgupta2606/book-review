from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel

from app.core import storage
from app.core.firebase_client import (
    delete_analysis_record,
    get_analysis_record,
    get_analysis_records,
    get_model_pricing,
    get_review_meta,
    init_firebase,
    save_analysis_record,
)
from app.core.pdf_export import generate_response_pdf
from app.config import ReviewField
from app.deps import get_current_user, require_admin

router = APIRouter(prefix="/export", tags=["export"])

_ANALYSIS_ROOT = "Book Review"


class ExportPdfRequest(BaseModel):
    question: str
    answer: str
    filename: str = "book_review_analysis.pdf"
    model: str | None = None  # model_id, e.g. "google_genai:gemini-3.5-flash-lite" —
                              # resolved to its display name below, same lookup save_analysis
                              # already does, so the PDF shows a readable name, not the raw ID


@router.post("/pdf")
def export_pdf(body: ExportPdfRequest, user: dict = Depends(get_current_user)):
    model_name = None
    if body.model:
        db = init_firebase()
        pricing = get_model_pricing(db, body.model) or {}
        model_name = pricing.get("display_name") or body.model
    pdf_bytes = generate_response_pdf(body.question, body.answer, model_name=model_name)
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{body.filename}"'},
    )


def _sanitize_path_component(name: str) -> str:
    """Makes a book title or model name safe to use as a directory
    component — strips path separators and other characters that would
    otherwise break the storage key or escape the intended directory,
    matching the same safety concern as Add Book's filename sanitization."""
    cleaned = re.sub(r'[/\\:*?"<>|]', "_", name).strip()
    return cleaned or "Untitled"


class SaveAnalysisRequest(BaseModel):
    question: str
    answer: str
    books: list[str]  # admin may have selected more than one — see save_analysis_record's docstring
    model: str


@router.post("/save-analysis")
def save_analysis(body: SaveAnalysisRequest, user: dict = Depends(require_admin)):
    """
    Saves a Query Review answer as a PDF into Book Review/<book title>/
    <model name>/book_review_analysis_<timestamp>.pdf, and records the
    query against that book+model in Firestore. If the admin selected
    more than one book for this query, only the FIRST one is used for the
    save location and the Firestore record — this endpoint doesn't
    attempt to save against every selected book.

    Each save gets its own timestamped PDF, not a fixed shared filename —
    an earlier version used a fixed "book_review_analysis.pdf" name per
    book+model, which meant two different questions against the same
    book+model silently overwrote each other's PDF (a real bug: two
    entries in the saved-queries list both pointed at whichever was saved
    most recently). Every saved query now has its own, correctly distinct
    PDF.
    """
    if not body.books:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No book was selected for this query.")

    db = init_firebase()
    book_file_name = body.books[0]

    book_meta = get_review_meta(db, book_file_name) or {}
    book_title = book_meta.get(ReviewField.TITLE) or book_file_name

    pricing = get_model_pricing(db, body.model) or {}
    model_name = pricing.get("display_name") or body.model

    safe_title = _sanitize_path_component(book_title)
    safe_model = _sanitize_path_component(model_name)
    # A timestamp suffix, not a fixed "book_review_analysis.pdf" name —
    # without this, two different questions against the same book+model
    # would silently overwrite each other's PDF at the identical path
    # (confirmed as a real, observed bug: two saved queries' "PDF" links
    # both pointed at whichever was saved most recently). Microsecond
    # precision makes a same-second collision for the same user
    # effectively impossible for this app's actual usage pattern.
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    pdf_path = f"{_ANALYSIS_ROOT}/{safe_title}/{safe_model}/book_review_analysis_{timestamp}.pdf"

    pdf_bytes = generate_response_pdf(body.question, body.answer, model_name=model_name)
    storage.upload_bytes(pdf_bytes, pdf_path)

    save_analysis_record(db, book_title, book_file_name, body.model, model_name, body.question, pdf_path,
                         answer=body.answer)

    return {"pdf_path": pdf_path, "book_title": book_title, "model_name": model_name}


@router.get("/history")
def get_history(books: list[str] = Query(...), user: dict = Depends(get_current_user)):
    """Every saved analysis for any of the given books, most recent
    first — used by Query Review to show past questions + PDF links once
    one or more books are selected. Open to any authenticated user (only
    /save-analysis itself is admin-only) — viewing prior analyses isn't
    restricted the way creating them is."""
    db = init_firebase()
    return get_analysis_records(db, books)


@router.get("/download-analysis")
def download_analysis(path: str = Query(...), user: dict = Depends(get_current_user)):
    """Streams a previously-saved analysis PDF back for download. Only
    accepts paths genuinely under Book Review/ — without this check, this
    endpoint would otherwise let an authenticated user read ANY file in
    storage by path (uploaded books, FAISS index files, anything), not
    just saved analyses."""
    if not path.startswith(f"{_ANALYSIS_ROOT}/"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid analysis path.")
    try:
        pdf_bytes = storage.download_bytes(path)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That analysis PDF no longer exists.")
    filename = path.rsplit("/", 1)[-1]
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.delete("/history/{record_id}")
def delete_history_entry(record_id: str, user: dict = Depends(require_admin)):
    """
    Deletes a saved-query entry (Saved Queries list, Query Review) — the
    Firestore record AND its PDF in storage. Admin-only, matching
    /save-analysis — deleting someone's saved analysis is a destructive
    content-management action, not a read like /history and
    /download-analysis, so it doesn't get the same open-to-any-user
    access.
    """
    db = init_firebase()
    record = get_analysis_record(db, record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")

    pdf_path = record.get("pdf_path")
    if pdf_path:
        # Best-effort — if the PDF is already gone (or storage hiccups),
        # the Firestore record should still be deletable rather than
        # getting stuck because of an orphaned/already-missing file.
        try:
            storage.delete_file(pdf_path)
        except Exception:
            pass

    if not delete_analysis_record(db, record_id):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not delete this saved query.")
    return {"deleted": record_id}
