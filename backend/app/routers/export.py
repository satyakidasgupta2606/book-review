from __future__ import annotations

import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel

import json
import logging
import threading

from app.core import storage, tts
from app.core.billing import token_cost_usd
from app.core.firebase_client import (
    charge_wallet,
    delete_analysis_record,
    get_analysis_record,
    get_analysis_records,
    get_model_pricing,
    get_review_meta,
    get_wallet_balance,
    init_firebase,
    list_model_pricing,
    save_analysis_record,
    update_analysis_record,
)
from app.core.token_tracker import log_usage
from app.jobs import create_job, get_job, run_in_background, update_progress
from app.core.pdf_export import generate_response_pdf
from app.config import SAVED_ANALYSIS_KINDS, ReviewField
from app.deps import get_current_user, get_session_id, require_admin

logger = logging.getLogger(__name__)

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
    # The prompts that produced the answer (book passages + instructions). Saved next to the
    # PDF so the classroom AI can answer students' questions from the same material.
    prompts: list[str] = []
    # The chapter the query was confined to (Whole chapter lesson or a chapter pick), so a class
    # can limit its book search to that chapter.
    chapter: str | None = None
    # "query" → Saved Queries; "questions" → Saved Questions (the ❓ Questions button's question sets).
    kind: str = "query"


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
    if body.kind not in SAVED_ANALYSIS_KINDS:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"kind must be one of: {', '.join(SAVED_ANALYSIS_KINDS)}.")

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

    record_id = save_analysis_record(db, book_title, book_file_name, body.model, model_name, body.question,
                                     pdf_path, answer=body.answer)

    prompts = [p for p in (body.prompts or []) if (p or "").strip()]
    if record_id and prompts:
        context_path = pdf_path.rsplit(".", 1)[0] + "_context.json"
        storage.upload_bytes(
            json.dumps({"question": body.question, "model": body.model, "prompts": prompts},
                       ensure_ascii=False).encode("utf-8"),
            context_path)
        update_analysis_record(db, record_id, {"context_path": context_path})
    if record_id and body.kind != "query":
        update_analysis_record(db, record_id, {"kind": body.kind})
    if record_id and (body.chapter or "").strip():
        update_analysis_record(db, record_id, {"chapter": body.chapter.strip()})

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

    for key in ("pdf_path", "audio_path", "context_path"):
        path = record.get(key)
        if path:
            # Best-effort — if the file is already gone (or storage hiccups),
            # the Firestore record should still be deletable rather than
            # getting stuck because of an orphaned/already-missing file.
            try:
                storage.delete_file(path)
            except Exception:
                pass
    if record.get("pdf_path"):                   # unfinished teacher-voice pieces, lecture index
        for suffix in ("_teacher_parts/", "_lecture_index/"):
            try:
                storage.delete_prefix(record["pdf_path"].rsplit(".", 1)[0] + suffix)
            except Exception:
                pass

    if not delete_analysis_record(db, record_id):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not delete this saved query.")
    return {"deleted": record_id}


# ─── Teacher voice (Gemini TTS) ─────────────────────────────────────────────────
# One MP3 per saved query, made the first time someone asks for it and stored next
# to the PDF; after that it is just streamed back. The user who creates it pays.

_tts_running: dict[str, str] = {}      # record_id -> job_id, so two clicks share one job
_tts_lock = threading.Lock()


def _tts_pricing(db) -> dict:
    registered = list_model_pricing(db)
    entries = [m for m in registered if m.get("model_type") == "tts"]
    if not entries:
        wrong = next((m for m in registered if "tts" in (m.get("model_id") or "").lower()), None)
        if wrong:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Teacher voice isn't set up: \"{wrong.get('display_name') or wrong['model_id']}\" "
                                f"is registered with Model Type \"{wrong.get('model_type', 'model')}\", not "
                                f"\"Voice (TTS)\". Model Type can't be changed after saving, so delete it in "
                                f"Masters and add it again with Model Type = Voice (TTS).")
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Teacher voice isn't set up: an admin needs to add a Voice (TTS) model "
                            "in Masters (e.g. google_genai:gemini-3.8-flash-lite-tts) with its prices.")
    entries.sort(key=lambda m: m.get("model_id", ""))
    mid = entries[0]["model_id"]
    return get_model_pricing(db, mid, "tts") or entries[0]


class _PartStore:
    """Where recorded pieces wait until the whole lesson is done (see tts.synthesise_mp3)."""

    def __init__(self, prefix: str):
        self.prefix = prefix

    def _path(self, key: str) -> str:
        return f"{self.prefix}/{key}.mp3"

    def has(self, key: str) -> bool:
        return storage.file_exists(self._path(key))

    def get(self, key: str) -> bytes | None:
        try:
            return storage.download_bytes(self._path(key)) if self.has(key) else None
        except Exception:
            return None

    def put(self, key: str, data: bytes) -> None:
        storage.upload_bytes(data, self._path(key))

    def delete(self, key: str) -> None:
        try:
            storage.delete_file(self._path(key))
        except Exception:
            pass


class TeacherAudioRequest(BaseModel):
    confirm: bool = False   # False: only report whether audio exists, or what it would cost


@router.post("/history/{record_id}/teacher-audio")
def teacher_audio(record_id: str, body: TeacherAudioRequest, user: dict = Depends(get_current_user)):
    """
    Returns one of:
      {"status": "ready", "audio_path", "seconds"}           — already made
      {"status": "running", "job_id"}                        — being made (poll /jobs)
      {"status": "estimate", "minutes", "cost_usd", "model"} — confirm=False and not made yet
    """
    db = init_firebase()
    record = get_analysis_record(db, record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    path = record.get("audio_path")
    if path and storage.file_exists(path):
        return {"status": "ready", "audio_path": path, "seconds": record.get("audio_seconds")}
    with _tts_lock:
        running = _tts_running.get(record_id)
        if running and (j := get_job(running)) and j.status in ("pending", "running"):
            return {"status": "running", "job_id": running}

    text = (record.get("answer") or "").strip()
    if not text:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This saved query has no answer text to read.")
    pricing = _tts_pricing(db)
    model_id = pricing["model_id"]
    api_model = model_id.split(":", 1)[1] if ":" in model_id else model_id
    base = (record.get("pdf_path") or f"{_ANALYSIS_ROOT}/audio/{record_id}.pdf").rsplit(".", 1)[0]
    store = _PartStore(f"{base}_teacher_parts")
    parts = tts.plan_parts(text, api_model)
    saved = [p for p in parts if store.has(p["key"])]
    remaining = [p for p in parts if not store.has(p["key"])]
    est = tts.estimate(remaining, pricing)
    if not body.confirm:
        return {"status": "estimate", **est, "model": pricing.get("display_name") or model_id,
                "parts_total": len(parts), "parts_saved": len(saved),
                "minutes_total": tts.estimate(parts, pricing)["minutes"]}

    email = user["email"]
    balance = get_wallet_balance(db, email)
    if balance is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not read your balance. Please try again.")
    if balance < est["cost_usd"]:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED,
                            f"The teacher voice needs about ${est['cost_usd']:.2f}; your balance is "
                            f"${balance:.4f}. Please top up to continue.")

    session_id = get_session_id(user)
    job = create_job()
    with _tts_lock:
        _tts_running[record_id] = job.id
    label = f"Teacher voice ({(pricing.get('display_name') or model_id).split(':')[-1]})"

    def _work():
        update_progress(job.id, done=0, total=0, label="Preparing the text")
        spent = {"usd": 0.0}

        def on_piece(done, total, inp, out):
            if inp or out:                       # saved pieces reused from an earlier attempt cost nothing
                cost = token_cost_usd(pricing, inp, out)
                spent["usd"] += cost
                charge_wallet(db, email, cost, kind="tts", label=label,
                              input_tokens=inp, output_tokens=out, detail=model_id)
                log_usage(session_id, label, inp, out, estimated=False, cost_usd=cost)
            update_progress(job.id, done=done, total=total, label=f"Recording part {done}/{total}")

        try:
            res = tts.synthesise_mp3(
                parts, api_model, store, on_chunk_done=on_piece,
                on_wait=lambda part, secs, attempt: update_progress(
                    job.id, label=f"Google is limiting requests — part {part}: retry {attempt} "
                                  f"in {secs}s (saved parts are kept)"))
        except Exception as ex:
            done = sum(1 for p in parts if store.has(p["key"]))
            raise RuntimeError(
                f"{ex} — {done} of {len(parts)} parts are saved; click 🎙️ Teacher again to "
                f"continue from there (saved parts aren't charged again).")
        finally:
            with _tts_lock:
                _tts_running.pop(record_id, None)

        audio_path = f"{base}_teacher.mp3"
        storage.upload_bytes(res["mp3"], audio_path)
        try:                                     # the pieces are now inside the full MP3
            storage.delete_prefix(store.prefix)
        except Exception:
            logger.warning("Could not remove teacher-voice parts under %s", store.prefix)
        update_analysis_record(db, record_id, {
            "audio_path": audio_path, "audio_seconds": res["seconds"], "audio_marks": res.get("marks"),
            "audio_model": model_id, "audio_voice": tts.TTS_VOICE,
            "audio_cost_usd": round(spent["usd"], 6),
            "audio_created_at": datetime.now(timezone.utc).isoformat(),
        })
        return {"audio_path": audio_path, "seconds": res["seconds"], "cost_usd": round(spent["usd"], 6)}

    run_in_background(job.id, _work)
    return {"status": "running", "job_id": job.id}


@router.get("/teacher-audio")
def download_teacher_audio(path: str = Query(...), user: dict = Depends(get_current_user)):
    """Streams a saved teacher-voice MP3. Same path check as /download-analysis."""
    if not (path.startswith(f"{_ANALYSIS_ROOT}/") and path.endswith("_teacher.mp3")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid audio path.")
    try:
        data = storage.download_bytes(path)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That audio file no longer exists.")
    return Response(content=data, media_type="audio/mpeg",
                    headers={"Content-Disposition": f'inline; filename="{path.rsplit("/", 1)[-1]}"'})


# ─── 🧩 Embed lecture (classroom search by meaning) ──────────────────────────

class LectureIndexRequest(BaseModel):
    chunk_size: int


@router.get("/lecture-index-settings")
def lecture_index_settings(user: dict = Depends(get_current_user)):
    """Slider limits and default for the lecture chunk size (config.py), plus what the panel needs
    to show a chunk as seconds of speech and to estimate the embedding cost before a run."""
    from app.config import (EST_CHARS_PER_TOKEN, LECTURE_CHUNK_DEFAULT, LECTURE_CHUNK_MAX,
                            LECTURE_CHUNK_MIN, LECTURE_CHUNK_OVERLAP, LECTURE_CHUNK_STEP,
                            LECTURE_SPEECH_CHARS_PER_MINUTE)
    from app.core.billing import get_service_prices
    from app.core.firebase_client import init_firebase
    embed = get_service_prices(init_firebase()).get("embed") or {}
    return {"default": LECTURE_CHUNK_DEFAULT, "min": LECTURE_CHUNK_MIN, "max": LECTURE_CHUNK_MAX,
            "step": LECTURE_CHUNK_STEP, "overlap": LECTURE_CHUNK_OVERLAP,
            "speech_chars_per_minute": LECTURE_SPEECH_CHARS_PER_MINUTE,
            "chars_per_token": EST_CHARS_PER_TOKEN,
            "embed_price_per_1m": embed.get("in_per_1m")}      # None when no Embed price is set in Masters


@router.get("/history/{record_id}/lecture-index")
def lecture_index_status(record_id: str, user: dict = Depends(get_current_user)):
    from app.core import lecture_index
    record = get_analysis_record(init_firebase(), record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    return lecture_index.status(record_id, record)


@router.post("/history/{record_id}/lecture-index")
def lecture_index_build(record_id: str, body: LectureIndexRequest, user: dict = Depends(require_admin)):
    """Embeds the lecture text in the background (charged to the caller); poll the GET for progress.
    Running it again replaces the index (e.g. with another chunk size, or after a failure)."""
    from app.core import lecture_index
    from app.deps import get_session_id
    db = init_firebase()
    record = get_analysis_record(db, record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    try:
        return lecture_index.start(record_id, record, int(body.chunk_size), user["email"], get_session_id(user))
    except lecture_index.LectureIndexError as ex:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(ex))


# ─── 🧑‍🏫 Board: section summaries and formulas in time with the lecture (core/board.py) ─────

class BoardMakeRequest(BaseModel):
    model: str                  # the AI model that writes the board (charged to the caller)
    thinking: str = "auto"


class BoardSaveRequest(BaseModel):
    cues: list[dict]            # [{id?, kind, title, points | latex, t, moved}] — see board.apply_edits


_board_running: dict[str, str] = {}      # record_id → job id


def _board_view(record: dict, board: dict | None) -> dict:
    from app.core import board as board_mod
    from app.core import youtube
    return {"cues": board_mod.timed(board, record) if board else [],
            "made_at": (board or {}).get("made_at"), "edited_at": (board or {}).get("edited_at"),
            "model_id": (board or {}).get("model_id"), "video_note": (board or {}).get("video_note"),
            "youtube_ready": youtube.is_configured(),
            # How the board was written: tokens and cost, the instructions, each AI call's passage,
            # and the YouTube searches.
            "usage": (board or {}).get("usage"), "instructions": (board or {}).get("instructions"),
            "calls": (board or {}).get("calls") or [], "video_searches": (board or {}).get("video_searches") or [],
            "audio_seconds": record.get("audio_seconds"), "exact_timing": bool(record.get("audio_marks"))}


@router.get("/history/{record_id}/board")
def board_get(record_id: str, user: dict = Depends(get_current_user)):
    from app.core import board as board_mod
    record = get_analysis_record(init_firebase(), record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    job_id = _board_running.get(record_id)
    job = get_job(job_id) if job_id else None
    out = _board_view(record, board_mod.load(record))
    if job and job.status in ("pending", "running"):
        out["job_id"] = job_id
    return out


@router.post("/history/{record_id}/board")
def board_make(record_id: str, body: BoardMakeRequest, user: dict = Depends(require_admin)):
    """Writes (or rewrites) the lecture's board in the background; poll /jobs/{job_id}."""
    from app.core import board as board_mod
    from app.deps import get_session_id
    db = init_firebase()
    record = get_analysis_record(db, record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    if not (record.get("answer") or "").strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This saved query has no lecture text.")
    running = _board_running.get(record_id)
    if running and (j := get_job(running)) and j.status in ("pending", "running"):
        return {"job_id": running}
    balance = get_wallet_balance(db, user["email"])
    if balance is not None and balance <= 0:
        raise HTTPException(status.HTTP_402_PAYMENT_REQUIRED, "Your balance is empty. Please top up to continue.")
    job = create_job()
    _board_running[record_id] = job.id
    email, session_id = user["email"], get_session_id(user)

    def _work():
        try:
            update_progress(job.id, done=0, total=0, label="Writing the board")
            board = board_mod.make(record, body.model, email, session_id, body.thinking,
                                   progress=lambda d, t: update_progress(
                                       job.id, done=d, total=t, label=f"Writing the board: part {d}/{t}"))
            board_mod.save(record_id, record, board)
            return _board_view(record, board)
        except board_mod.BoardError as ex:
            raise RuntimeError(str(ex))
        finally:
            _board_running.pop(record_id, None)

    run_in_background(job.id, _work)
    return {"job_id": job.id}


@router.put("/history/{record_id}/board")
def board_save(record_id: str, body: BoardSaveRequest, user: dict = Depends(require_admin)):
    from app.core import board as board_mod
    record = get_analysis_record(init_firebase(), record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    try:
        board = board_mod.apply_edits(board_mod.load(record) or {"cues": []}, body.cues)
    except board_mod.BoardError as ex:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(ex))
    board_mod.save(record_id, record, board)
    return _board_view(record, board)


# ─── 🎬 Lecture video: the board in chalk with the teacher's voice (core/lecture_video.py) ───

_video_running: dict[str, str] = {}      # record_id → job id


@router.post("/history/{record_id}/lecture-video")
def lecture_video_make(record_id: str, user: dict = Depends(require_admin)):
    """Renders the lecture video in the background (no AI cost); poll /jobs/{job_id}."""
    import tempfile
    from app.core import board as board_mod
    from app.core import lecture_video
    db = init_firebase()
    record = get_analysis_record(db, record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    if not record.get("audio_path"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Record the 🎙️ Teacher voice first — the video uses it.")
    board = board_mod.load(record)
    if not board or not board.get("cues"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Write the 🧑‍🏫 Board first — the video shows it.")
    running = _video_running.get(record_id)
    if running and (j := get_job(running)) and j.status in ("pending", "running"):
        return {"job_id": running}
    job = create_job()
    _video_running[record_id] = job.id

    def _work():
        try:
            update_progress(job.id, done=0, total=0, label="Getting the voice")
            mp3 = storage.download_bytes(record["audio_path"])
            cues = board_mod.timed(board, record)
            with tempfile.TemporaryDirectory() as tmp:
                out = f"{tmp}/lecture.mp4"
                info = lecture_video.render(
                    cues, mp3, float(record.get("audio_seconds") or 0),
                    record.get("chapter") or record.get("question", "")[:80], record.get("book_title", ""), out,
                    progress=lambda d, t, label: update_progress(job.id, done=d, total=t, label=f"{label} ({d}/{t})"))
                path = record["audio_path"].replace("_teacher.mp3", "") + "_lecture.mp4"
                with open(out, "rb") as fh:
                    storage.upload_bytes(fh.read(), path)
            fields = {"video_path": path, "video_seconds": info["seconds"], "video_bytes": info["bytes"],
                      "video_made_at": info["made_at"]}
            update_analysis_record(init_firebase(), record_id, fields)
            return fields
        except lecture_video.VideoError as ex:
            raise RuntimeError(str(ex))
        finally:
            _video_running.pop(record_id, None)

    run_in_background(job.id, _work)
    return {"job_id": job.id}


@router.get("/lecture-video")
def lecture_video_download(path: str = Query(...), user: dict = Depends(get_current_user)):
    """Downloads a lecture video. Same path check as /teacher-audio."""
    if not (path.startswith(f"{_ANALYSIS_ROOT}/") and path.endswith("_lecture.mp4")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid video path.")
    try:
        data = storage.download_bytes(path)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That video no longer exists — make it again.")
    return Response(content=data, media_type="video/mp4",
                    headers={"Content-Disposition": f'attachment; filename="{path.rsplit("/", 1)[-1]}"'})
