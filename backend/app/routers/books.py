from __future__ import annotations

import json
import logging
import math
import os
import shutil
import tempfile

import threading

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile, status

from app.config import (
    BOOK_CHUNK_OVERLAP_MAX_SHARE, BOOK_CHUNK_SIZE_MAX, BOOK_CHUNK_SIZE_MIN, BOOK_CHUNK_SIZE_STEP,
    CHUNK_SIZE, ReviewField,
)
from app.core import storage
from app.core.embedder import (
    ChapterResolutionError,
    clear_vectorstore_cache,
    compute_docx_paragraph_stats,
    delete_book as delete_book_files,
    embed_pdf_with_resume,
    extract_book_text,
    extract_text_from_file,
    faiss_index_exists,
    get_faiss_index_path,
    list_indexed_files,
    resolve_chapter_boundaries,
)
from app.core import page_reader
from app.core.firebase_client import (
    _canonical_category,
    get_all_review_meta,
    list_categories,
    get_model_pricing,
    get_wallet_balance,
    save_cleaning,
    get_review_meta,
    init_firebase,
    save_chapters,
    save_docx_paragraph_stats,
    save_review_meta,
    update_review_meta,
)
from app.deps import get_current_user, get_session_id, require_admin
from app.jobs import create_job, get_job, run_in_background, update_progress
from app.models.schemas import (
    BookSearchResponse,
    BookSummary,
    EmbedRequest,
    JobStatusResponse,
    UpdateBookRequest,
    UpdateChaptersRequest,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/books", tags=["books"])


def _build_book_summaries(db) -> list[BookSummary]:
    """Shared by list_books() and search_books() — every PDF or DOCX in
    the books folder, merged with whatever Firestore metadata exists for
    it."""
    meta_by_file = {}
    for m in get_all_review_meta(db):
        fname = m.get(ReviewField.FILE_NAME)
        if not fname:
            # A doc missing its own file_name field — almost always a
            # leftover from the old Save-button path (pre-backfill fix)
            # that did a merge=True write with only title/author. Skip it
            # here rather than crash; update_book() below now repairs it
            # in place the next time that book is saved.
            logger.warning("Skipping malformed Firestore review doc (no file_name field): %r", m)
            continue
        meta_by_file[fname] = m

    book_files = storage.list_files("books", suffix=(".pdf", ".docx"))

    logger.info(
        "_build_book_summaries: storage_backend=%s book_count=%d firestore_meta_count=%d",
        "gcs" if storage.is_gcs() else "local", len(book_files), len(meta_by_file),
    )

    out = []
    for file_name in book_files:
        m = meta_by_file.get(file_name, {})
        out.append(BookSummary(
            file_name=file_name,
            title=m.get(ReviewField.TITLE),
            author=m.get(ReviewField.AUTHOR),
            date=m.get(ReviewField.DATE),
            comment=m.get(ReviewField.COMMENT),
            category=m.get(ReviewField.CATEGORY),
            board=m.get(ReviewField.BOARD),
            degree=m.get(ReviewField.DEGREE),
            stream=m.get(ReviewField.STREAM),
            chapters=m.get(ReviewField.CHAPTERS),
            chunk_count=m.get(ReviewField.CHUNK_COUNT),
            embedded_at=m.get(ReviewField.EMBEDDED_AT),
            is_embedded=faiss_index_exists(file_name),
            total_paragraphs=m.get(ReviewField.TOTAL_PARAGRAPHS),
            avg_tokens_per_paragraph=m.get(ReviewField.AVG_TOKENS_PER_PARA),
            max_tokens_in_paragraph=m.get(ReviewField.MAX_TOKENS_IN_PARA),
            min_tokens_in_paragraph=m.get(ReviewField.MIN_TOKENS_IN_PARA),
            cleaning=m.get(ReviewField.CLEANING),
        ))
    return out


@router.get("", response_model=list[BookSummary])
def list_books(user: dict = Depends(get_current_user)):
    """List every PDF in the books folder, merged with Firestore metadata."""
    db = init_firebase()
    return _build_book_summaries(db)


@router.get("/indexed", response_model=list[str])
def list_indexed(user: dict = Depends(get_current_user)):
    """Cheap listing of just the books that already have a FAISS index — used
    to populate the query-tab book picker without touching disk-heavy loads."""
    return list_indexed_files()


@router.get("/search", response_model=BookSearchResponse)
def search_books(
    q: str = "",
    page: int = 1,
    page_size: int = 50,
    user: dict = Depends(require_admin),
):
    """
    Book Details tab: search by title/author (q set), or "Show All" (q
    empty) — both paginated the same way, 50/page by default, matching the
    Search Patients UI pattern this tab is modeled on.
    """
    if page < 1:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "page must be >= 1")
    if not (1 <= page_size <= 200):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "page_size must be between 1 and 200")

    logger.info("search_books: q=%r page=%d page_size=%d", q, page, page_size)

    db = init_firebase()
    all_books = _build_book_summaries(db)

    needle = q.strip().lower()
    if needle:
        all_books = [
            b for b in all_books
            if needle in (b.title or "").lower() or needle in (b.author or "").lower()
        ]

    total = len(all_books)
    total_pages = max(1, math.ceil(total / page_size))
    start = (page - 1) * page_size
    items = all_books[start:start + page_size]

    logger.info("search_books: matched=%d total_pages=%d returning=%d", total, total_pages, len(items))

    return BookSearchResponse(items=items, total=total, page=page, page_size=page_size, total_pages=total_pages)


@router.get("/chunk-settings")
def chunk_settings(user: dict = Depends(require_admin)):
    """Limits and default for Add Book's Chunk Size / Overlap sliders (config.py)."""
    return {"default": CHUNK_SIZE, "min": BOOK_CHUNK_SIZE_MIN, "max": BOOK_CHUNK_SIZE_MAX,
            "step": BOOK_CHUNK_SIZE_STEP, "overlap_max_share": BOOK_CHUNK_OVERLAP_MAX_SHARE}


@router.post("/analyze-file")
async def analyze_file_preupload(file: UploadFile, user: dict = Depends(require_admin)):
    """
    Preview for the file the admin has just picked in Add Book, before the form is submitted
    or anything is stored: the number of characters of text that will be chunked and embedded
    (after reference lists and the index are removed — see embedder.strip_back_matter), what was
    removed, and, for a DOCX, its paragraph stats. Uses a throwaway
    temp file; add_book() repeats the real work once the form is submitted.
    """
    content = await file.read()
    suffix = os.path.splitext(file.filename or "upload.pdf")[1].lower()
    if suffix not in (".pdf", ".docx"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a PDF or DOCX file.")
    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name
    try:
        text, removed = extract_book_text(tmp_path)
        out = {"characters": len(text), "removed": removed}
        if suffix == ".docx":
            out["docx"] = compute_docx_paragraph_stats(tmp_path)
        return out
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


@router.post("/upload")
async def upload_books(files: list[UploadFile], user: dict = Depends(require_admin)):
    saved = []
    for f in files:
        safe_name = os.path.basename(f.filename or "upload.pdf").replace("/", "_").replace("\\", "_")
        ext = os.path.splitext(safe_name)[1].lower()
        if ext not in (".pdf", ".docx"):
            safe_name += ".pdf"
        content = await f.read()
        storage.upload_bytes(content, f"books/{safe_name}")
        saved.append(safe_name)
    return {"saved": saved}


@router.post("/add", response_model=JobStatusResponse)
async def add_book(
    file: UploadFile,
    title: str = Form(...),
    author: str = Form(...),
    date: str = Form(...),
    comment: str = Form(""),
    category: str = Form(""),
    board: str = Form(""),
    degree: str = Form(""),
    stream: str = Form(""),
    chapters: str = Form("[]"),
    force: bool = Form(False),
    chunk_size: int | None = Form(None),
    chunk_overlap: int | None = Form(None),
    chunk_mode: str = Form("fixed"),
    user: dict = Depends(require_admin),
):
    """
    Upload a single book review PDF with manually-entered title/author/date,
    and embed it as a background job. This is the "Add Book" tab's endpoint
    — there is no automatic LLM metadata extraction anymore, this always
    uses what the admin typed (see title_override/author_override/
    date_override in embed_pdf). comment is optional, free text — unlike
    title/author/date it's never required. chapters is a JSON-encoded list
    of chapter name strings (Part 1 of the "AI teacher" chapter feature —
    see embedder.resolve_chapter_boundaries for how these get validated;
    chunk-to-chapter tagging at embed time is a later phase, not built
    yet, this only resolves and persists the boundaries themselves).
    chunk_size (BOOK_CHUNK_SIZE_MIN–MAX) and chunk_overlap (0 to BOOK_CHUNK_OVERLAP_MAX_SHARE of
    chunk_size) are this
    book's slider values from Add Book — either left None falls back to
    embed_pdf's own defaults. chunk_mode selects the chunking strategy
    ("fixed", "verse", or "paragraph") — chunk_size/chunk_overlap only
    apply when chunk_mode is "fixed".
    Pages read beforehand with 🖨️ Read pages (POST /books/read-pages-preupload, same file name)
    replace their page's text when this book is embedded — see core/page_reader.py.
    """
    title = title.strip()
    author = author.strip()
    date = date.strip()
    comment = comment.strip()
    category = category.strip()
    if not title:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Book title is required.")
    if not author:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Author is required.")
    if not date:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Date is required.")
    board, degree, stream, category = _check_academic(init_firebase(), board, degree, stream, category)
    if chunk_mode not in ("fixed", "verse", "paragraph"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                           "Chunk mode must be 'fixed', 'verse', or 'paragraph'.")
    if chunk_size is not None and not (BOOK_CHUNK_SIZE_MIN <= chunk_size <= BOOK_CHUNK_SIZE_MAX):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"Chunk size must be between {BOOK_CHUNK_SIZE_MIN} and {BOOK_CHUNK_SIZE_MAX}.")
    if chunk_overlap is not None:
        effective_chunk_size = chunk_size if chunk_size is not None else CHUNK_SIZE
        max_overlap = effective_chunk_size * BOOK_CHUNK_OVERLAP_MAX_SHARE
        if not (0 <= chunk_overlap <= max_overlap):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Chunk overlap must be between 0 and {int(max_overlap)} "
                f"({BOOK_CHUNK_OVERLAP_MAX_SHARE:.0%} of the {effective_chunk_size}-character chunk size).",
            )

    try:
        chapter_names = [n.strip() for n in json.loads(chapters) if isinstance(n, str) and n.strip()]
    except (json.JSONDecodeError, TypeError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Chapters must be a JSON list of names.")

    safe_name = os.path.basename(file.filename or "upload.pdf").replace("/", "_").replace("\\", "_")
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in (".pdf", ".docx"):
        # No extension, or an unrecognized one — default to PDF, matching
        # the previous behavior for anything that wasn't already .pdf.
        safe_name += ".pdf"

    # Written to a local scratch path first regardless of backend — PDF
    # text extraction only understands local files. storage.upload_file()
    # then persists it canonically: a no-op copy in local mode (scratch
    # path already IS the canonical books/<name> location), an actual GCS
    # upload otherwise — either way avoiding a wasteful download-right-
    # after-upload round trip.
    dest_path = storage.local_scratch_path(f"books/{safe_name}")
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)
    with open(dest_path, "wb") as out:
        out.write(await file.read())
    storage.upload_file(dest_path, f"books/{safe_name}")

    db = init_firebase()

    # Saved immediately — before chapters, before docx stats, before the
    # embed job even starts — so if embedding fails partway through (a
    # real, observed scenario for large books hitting sustained rate
    # limits), the admin's typed-in metadata isn't lost. Book Details can
    # then trigger a re-embed for this file later (via /books/embed),
    # which now correctly falls back to THIS saved metadata rather than
    # generic filename-derived defaults (see embed_pdf's title/author/date
    # resolution) — resuming genuinely picks up where it left off, not
    # just re-running embedding with the wrong book info.
    update_review_meta(db, safe_name, title=title, author=author, date=date, comment=comment,
                       category=category, board=board, degree=degree, stream=stream)

    if chapter_names:
        # Resolved synchronously, before the background embed job starts —
        # same reasoning as the DOCX stats below: if a chapter name is
        # missing or ambiguous, the admin needs to know right now (and fix
        # it) rather than discovering it later inside a background job.
        full_text = extract_text_from_file(dest_path)
        try:
            resolved_chapters = resolve_chapter_boundaries(full_text, chapter_names)
        except ChapterResolutionError as ex:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, {
                "message": str(ex),
                "chapter_name": ex.chapter_name,
                "occurrences": ex.occurrences,
            })
        save_chapters(db, safe_name, resolved_chapters)

    docx_stats = None
    if safe_name.lower().endswith(".docx"):
        # Computed and saved right here, before the embed job even starts
        # — a DOCX's real paragraph structure (not PDF's guessed-at
        # line-wrap) is available instantly, no need to wait for embedding.
        docx_stats = compute_docx_paragraph_stats(dest_path)
        save_docx_paragraph_stats(db, safe_name, docx_stats)

    job = create_job()
    if docx_stats:
        # Attached to progress (polled continuously), not result (only
        # set once the whole embed finishes) — so the frontend can show
        # these immediately, right after upload, exactly when the admin
        # asked for it, not after waiting for embedding to complete.
        update_progress(job.id, docx_paragraph_stats=docx_stats)

    def _run():
        def _progress_cb(fname, done, chunk_total):
            update_progress(job.id, stage="embed", current_file=fname, chunk_done=done, chunk_total=chunk_total)

        reading = _record_reading(dest_path, safe_name, db) if safe_name.lower().endswith(".pdf") else None
        res = embed_pdf_with_resume(dest_path, db, force=force, progress_cb=_progress_cb,
                                    title_override=title, author_override=author, date_override=date,
                                    chunk_size=chunk_size, chunk_overlap=chunk_overlap, chunk_mode=chunk_mode,
                                    comment=comment)
        if res["status"] == "ok":
            clear_vectorstore_cache()
        if docx_stats:
            res["docx_paragraph_stats"] = docx_stats
        if reading:
            res["read_pages"] = reading
        return {"results": [res]}

    run_in_background(job.id, _run)
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress)


@router.post("/embed", response_model=JobStatusResponse)
def start_embed(body: EmbedRequest, user: dict = Depends(require_admin)):
    """
    Kick off embedding as a background job (a large PDF can take minutes —
    see app/jobs.py for why this can't be a normal synchronous endpoint).
    Poll GET /jobs/{id} for progress; embed_pdf_with_resume's checkpointing
    (see app/core/embedder.py) means a retry after a rate-limit failure
    picks up where it left off — and for sustained rate limiting it now
    retries automatically within the job itself, no manual re-click needed.
    """
    db = init_firebase()
    job = create_job()

    if body.file_names:
        candidate_names = body.file_names
    else:
        candidate_names = [
            f for f in storage.list_files("books", suffix=(".pdf", ".docx"))
            if body.force or not faiss_index_exists(f)
        ]

    def _run():
        results = []
        total = len(candidate_names)
        for i, file_name in enumerate(candidate_names):
            try:
                pdf_path = storage.download_to_local(f"books/{file_name}")
            except FileNotFoundError:
                # Explicit file_names can go stale (frontend's view of what
                # exists vs. what's actually still in storage) — a graceful
                # per-file error result, not a crashed job over one bad name.
                results.append({
                    "file": file_name, "status": "error", "title": "", "author": "", "date": "",
                    "msg": "File not found in storage — it may have been deleted.",
                })
                continue

            def _progress_cb(fname, done, chunk_total, _i=i, _file_name=file_name):
                update_progress(
                    job.id, file_index=_i + 1, file_total=total, current_file=fname,
                    chunk_done=done, chunk_total=chunk_total,
                )

            res = embed_pdf_with_resume(pdf_path, db, force=body.force, progress_cb=_progress_cb)
            results.append(res)

        if any(r["status"] == "ok" for r in results):
            clear_vectorstore_cache()
        return {"results": results}

    run_in_background(job.id, _run)
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress)


# ─── Board/University, Degree, Stream and Subject on a book ─────────────────────

def _check_academic(db, board: str | None, degree: str | None, stream: str | None,
                    subject: str | None) -> tuple[str | None, str | None, str | None, str | None]:
    """Each value: None = not given (left as is), "" = cleared, else a name that must exist in its
    master. Returns the stored spellings. A subject chosen with a stream must belong to it."""
    from app.core.list_masters import canonical_name, list_items

    def one(kind: str, value: str | None, label: str) -> str | None:
        if value is None or not value.strip():
            return value.strip() if value is not None else None
        name = canonical_name(db, kind, value)
        if name is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f'Unknown {label} "{value}". Add it in Masters > {label} first.')
        return name

    board = one("boards", board, "Board/University")
    degree = one("degrees", degree, "Degree")
    stream = one("streams", stream, "Stream")
    if subject is not None and subject.strip():
        canonical = _canonical_category(db, subject)
        if canonical is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f'Unknown subject "{subject}". Add it in Masters > Subject first.')
        subject = canonical
        if stream:
            stream_id = next((i["id"] for i in list_items(db, "streams") if i["name"] == stream), None)
            subject_stream = next((c.get("stream_id") for c in list_categories(db) if c["name"] == subject), None)
            if subject_stream and subject_stream != stream_id:
                raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                    f'Subject "{subject}" isn\'t in the {stream} stream. Choose one of its subjects.')
    elif subject is not None:
        subject = ""
    return board, degree, stream, subject


# ─── 🖨️ Read pages (core/page_reader.py) ───────────────────────────────────────

_reading_lock = threading.Lock()
_reading_jobs: dict[str, str] = {}      # file name -> job id of the reading in progress


def _read_pages_pricing(db, model_id: str) -> dict:
    """The Masters entry of a Read Pages model, with its current prices."""
    pricing = get_model_pricing(db, model_id.strip(), "read_pages") if model_id.strip() else None
    if not pricing or pricing.get("model_type") != "read_pages":
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"“{model_id}” is not a Read Pages model. Add one in Masters → Add Model "
                            f"(Model Type: Read Pages), then choose it in “Read pages with”.")
    return {**pricing, "model_id": model_id.strip()}


def _record_reading(pdf_path: str, file_name: str, db) -> dict | None:
    """Add Book: when this PDF's pages were checked or read with 🖨️ Read pages before adding,
    records the result on the new book. None if they weren't."""
    state = page_reader.load_state(file_name)
    if not state or state.get("source_size") != os.path.getsize(pdf_path):
        return None
    info = page_reader.summary(state, state.get("model_id"), state.get("model_name"),
                               characters=len(extract_text_from_file(pdf_path)),
                               cleaned_pdf=page_reader.cleaned_pdf_key(file_name) if state.get("pages") else None)
    save_cleaning(db, file_name, info)
    return info


def _safe_book_name(filename: str | None) -> str:
    safe_name = os.path.basename(filename or "upload.pdf").replace("/", "_").replace("\\", "_")
    if os.path.splitext(safe_name)[1].lower() not in (".pdf", ".docx"):
        safe_name += ".pdf"
    return safe_name


@router.post("/read-pages-preupload", response_model=JobStatusResponse)
async def read_pages_preupload(file: UploadFile, model_id: str = Form(...), confirm: bool = Form(False),
                               thinking: str = Form(""), user: dict = Depends(require_admin)):
    """
    🖨️ Read pages in Add Book, before the book is added, as a background job (poll /jobs/{id}).
    The picked PDF is checked page by page for free; result:
      {"status": "not_required", ...}  no page needs reading
      {"status": "estimate", "pages_marked", "to_read", "cost_usd", "model", "needs": [...]}
                                       confirm=False and some pages need reading
      {"status": "cleaned" | "partial", "pages_cleaned", "pages_failed", ...}
                                       confirm=True: the pages are read, charged per page
    Kept under the file's name (READ_PAGES_STORAGE_PREFIX), so adding this file uses the read
    pages; reading it again reads only pages not read yet.
    thinking: a level from Masters → Thinking Levels, for a model marked "Reasoning Model: Yes"
    ("" = THINKING_LEVELS["read_pages"]).
    """
    file_name = _safe_book_name(file.filename)
    if not file_name.lower().endswith(".pdf"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Only PDFs are read this way — a Word file already holds real text.")
    db = init_firebase()
    pricing = _read_pages_pricing(db, model_id)
    email, session_id = user["email"], get_session_id(user)
    content = await file.read()
    with _reading_lock:
        running = _reading_jobs.get(file_name)
        if running and (j := get_job(running)) and j.status in ("pending", "running"):
            raise HTTPException(status.HTTP_409_CONFLICT, "This file's pages are already being read.")
    job = create_job()
    with _reading_lock:
        _reading_jobs[file_name] = job.id

    def progress(done, total, label):
        update_progress(job.id, done=done, total=total, label=label)

    def _run():
        tmp_dir = tempfile.mkdtemp()
        pdf_path = os.path.join(tmp_dir, file_name)      # the real name: the reading is kept by it
        try:
            with open(pdf_path, "wb") as fh:
                fh.write(content)
            info = page_reader.plan(pdf_path, file_name, pricing["model_id"], progress)
            model_name = pricing.get("display_name") or pricing["model_id"]
            if not info["needs"]:
                return page_reader.summary(page_reader.load_state(file_name), None, None,
                                           characters=len(extract_text_from_file(pdf_path)))
            cost = page_reader.estimate_cost(pricing, len(info["to_read"]))
            if not confirm and info["to_read"]:
                return {"status": "estimate", "page_count": info["page_count"],
                        "pages_marked": len(info["needs"]), "to_read": len(info["to_read"]),
                        "cost_usd": round(cost, 6), "model": model_name, "needs": info["needs"]}
            balance = get_wallet_balance(db, email)
            if balance is None:
                raise RuntimeError("Could not read your balance. Please try again.")
            if balance < cost:
                raise RuntimeError(f"Reading {len(info['to_read'])} page(s) needs about ${cost:.4f}; your "
                                   f"balance is ${balance:.4f}. Please top up to continue.")
            result = page_reader.read_and_record(pdf_path, file_name, db, pricing, email, session_id,
                                                 progress, record=False, thinking=thinking.strip() or None)
            if result.get("index_dropped"):
                clear_vectorstore_cache()
            return result
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            with _reading_lock:
                if _reading_jobs.get(file_name) == job.id:
                    _reading_jobs.pop(file_name, None)

    run_in_background(job.id, _run)
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress)


# ─── Parameterized routes ──────────────────────────────────────────────────────
# IMPORTANT: /{file_name} is a catch-all single-segment path parameter — it
# must stay defined AFTER every literal-path route above (/indexed, /upload,
# /add, /embed, /search), or FastAPI/Starlette's first-match routing would
# incorrectly match e.g. GET /books/search as file_name="search".

@router.patch("/{file_name}", response_model=BookSummary)
def update_book(file_name: str, body: UpdateBookRequest, user: dict = Depends(require_admin)):
    """
    Book Details tab's Save Changes — edits title/author, no re-embedding
    needed since these are just metadata, not part of the index.

    Handles two cases where a plain merge=True update isn't enough:
      1. No Firestore record exists at all (e.g. embedded before Firestore
         was enabled on the project).
      2. A record exists but is MALFORMED — missing its own file_name field
         (a leftover from this endpoint's pre-fix behavior, which did a
         merge=True write with only title/author). get_review_meta() still
         finds these by document ID even though the field is missing, so
         "existing is None" alone doesn't catch them.
    In both cases this writes a complete record via save_review_meta (same
    shape embed_pdf() would have written) instead of a partial merge —
    which also self-heals any already-malformed doc the next time it's saved.
    """
    # A book is editable if it has a FAISS index OR a Firestore record. A
    # book whose embed never finished (e.g. stopped by chapter validation)
    # has metadata but no index yet — Book Details lists it, so its
    # title/author/etc. must be editable too, not reported as "not found".
    has_index = faiss_index_exists(file_name)
    if not has_index and not get_review_meta(init_firebase(), file_name):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book not found.")

    title = body.title.strip() if body.title is not None else None
    author = body.author.strip() if body.author is not None else None
    date = body.date.strip() if body.date is not None else None
    comment = body.comment.strip() if body.comment is not None else None
    category = body.category.strip() if body.category is not None else None
    if title is not None and not title:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Title cannot be empty.")
    if author is not None and not author:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Author cannot be empty.")
    if date is not None and not date:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Date cannot be empty.")
    # Comment is intentionally allowed to be an empty string — unlike
    # title/author/date it's optional, so clearing it out entirely is a
    # valid edit, not an error.

    db = init_firebase()
    # "" clears a value; anything else must be a master entry (and the subject must be in the stream).
    board, degree, stream, category = _check_academic(db, body.board, body.degree, body.stream, category)
    existing = get_review_meta(db, file_name) or {}
    is_malformed = ReviewField.FILE_NAME not in existing

    if is_malformed:
        final_title = title or existing.get(ReviewField.TITLE) or \
            os.path.splitext(file_name)[0].replace("_", " ").title()
        final_author = author or existing.get(ReviewField.AUTHOR) or "Unknown"
        final_date = date or existing.get(ReviewField.DATE, "Unknown")
        final_comment = comment if comment is not None else existing.get(ReviewField.COMMENT, "")
        ok = save_review_meta(
            db, file_name, final_title, final_author,
            date=final_date,
            chunk_count=existing.get(ReviewField.CHUNK_COUNT, 0),
            faiss_index=existing.get(ReviewField.FAISS_INDEX) or get_faiss_index_path(file_name),
            comment=final_comment,
            category=category,
        )
        if ok and any(v is not None for v in (board, degree, stream)):
            update_review_meta(db, file_name, board=board, degree=degree, stream=stream)
        if is_malformed and existing:
            logger.info("Repaired malformed Firestore doc for %s (was missing file_name field)", file_name)
    else:
        ok = update_review_meta(db, file_name, title=title, author=author, date=date, comment=comment,
                                category=category, board=board, degree=degree, stream=stream)

    if not ok:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not save changes.")

    meta = get_review_meta(db, file_name) or {}
    return BookSummary(
        file_name=file_name,
        title=meta.get(ReviewField.TITLE),
        author=meta.get(ReviewField.AUTHOR),
        date=meta.get(ReviewField.DATE),
        comment=meta.get(ReviewField.COMMENT),
        category=meta.get(ReviewField.CATEGORY),
        board=meta.get(ReviewField.BOARD),
        degree=meta.get(ReviewField.DEGREE),
        stream=meta.get(ReviewField.STREAM),
        chunk_count=meta.get(ReviewField.CHUNK_COUNT),
        embedded_at=meta.get(ReviewField.EMBEDDED_AT),
        is_embedded=has_index,
    )


@router.put("/{file_name}/chapters", response_model=JobStatusResponse)
def update_chapters(file_name: str, body: UpdateChaptersRequest, user: dict = Depends(require_admin)):
    """
    Book Details' add/modify/delete chapters — validates the new chapter
    names against the book's actual extracted text (same
    resolve_chapter_boundaries check Add Book uses — not found or
    ambiguous names are rejected with the same structured error detail),
    saves them, then re-embeds the book so chunk-to-chapter tagging
    reflects the new boundaries.

    An empty chapters list is valid — clears all chapters for this book
    (see save_chapters), no re-validation needed since there's nothing to
    check against the text.

    This re-embeds the ENTIRE book, not just refreshes chapter metadata
    in place — chunk-to-chapter tagging happens as part of the embedding
    pipeline itself (see embed_pdf), and safely updating just the tags on
    an existing FAISS index without going through that pipeline would
    mean reaching into LangChain's internal docstore structure directly,
    which is fragile and version-dependent. The actual embedding API
    calls themselves are NOT wasted, though: embed_pdf's chunk-level
    partial cache would normally make this fast automatically — however
    a full initial embed always CLEARS that cache on success (see
    _clear_partial_cache), so a chapter-only edit on an already-embedded
    book unfortunately still means the full embedding cost, not just a
    metadata refresh. Same job-polling pattern as the other embed
    endpoints — this can take a while for a large book.
    """
    db = init_firebase()
    existing_meta = get_review_meta(db, file_name)
    if not existing_meta:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book not found.")

    try:
        local_path = storage.download_to_local(f"books/{file_name}")
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book file not found in storage.")

    chapter_names = [n.strip() for n in body.chapters if n.strip()]
    if chapter_names:
        full_text = extract_text_from_file(local_path)
        try:
            resolved_chapters = resolve_chapter_boundaries(full_text, chapter_names)
        except ChapterResolutionError as ex:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, {
                "message": str(ex),
                "chapter_name": ex.chapter_name,
                "occurrences": ex.occurrences,
            })
    else:
        resolved_chapters = []

    save_chapters(db, file_name, resolved_chapters)

    job = create_job()

    def _run():
        def _progress_cb(fname, done, chunk_total):
            update_progress(job.id, current_file=fname, chunk_done=done, chunk_total=chunk_total)

        res = embed_pdf_with_resume(local_path, db, force=True, progress_cb=_progress_cb)
        if res["status"] == "ok":
            clear_vectorstore_cache()
        return {"results": [res]}

    run_in_background(job.id, _run)
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress)


@router.get("/{file_name}/cleaned-pdf")
def download_cleaned_pdf(file_name: str, user: dict = Depends(require_admin)):
    """The copy of the PDF with its read pages replaced by their text (Download → Cleaned PDF)."""
    key = page_reader.cleaned_pdf_key(os.path.basename(file_name))
    if not storage.file_exists(key):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This book has no cleaned PDF yet — use 🖨️ Read pages.")
    stem = os.path.splitext(os.path.basename(file_name))[0]
    return Response(content=storage.download_bytes(key), media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{stem}_cleaned.pdf"'})


@router.delete("/{file_name}")
def delete_book(file_name: str, user: dict = Depends(require_admin)):
    """Book Details tab's Delete — removes the FAISS index, the raw PDF, any
    leftover embedding checkpoint, and the Firestore metadata."""
    db = init_firebase()
    existed = delete_book_files(file_name, db)
    if not existed:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Book not found.")
    return {"deleted": file_name}
