"""
BookReview API — app/core/lecture_index.py
────────────────────────────────────────────
"🧩 Embed lecture": a small FAISS index of one saved query's lecture text (the answer the
teacher-voice MP3 was made from), so a class can find the part of the lecture a student's
question is about — wherever it was in the recording, not only around the moment they asked.

  • Built on request by the teacher, with the chunk size they choose (config: LECTURE_CHUNK_*).
  • Saved next to the PDF: "<pdf base>_lecture_index/index.faiss|index.pkl".
  • Each piece keeps its position in the text and its approximate time in the recording.
  • Uses the same embedding model as the books (EMBEDDING_MODEL, "retrieval_document"), so
    questions embedded for the book search can be reused for the lecture search.
  • Charged to the teacher's balance like book embedding (Masters → embed price).
  • A failed run leaves any earlier index in place; the teacher can simply run it again.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone

from app.config import (
    EMBED_BATCH_SIZE, EMBEDDING_MODEL, LECTURE_CHUNK_MAX, LECTURE_CHUNK_MIN, LECTURE_CHUNK_OVERLAP,
)
from app.core import storage

logger = logging.getLogger(__name__)

_jobs: dict[str, dict] = {}          # record_id → {"state", "done", "total", "error", "started"}
_jobs_lock = threading.Lock()
_cache: dict[str, object] = {}       # index prefix + indexed_at → loaded FAISS store


class LectureIndexError(Exception):
    """Message is safe to show to the teacher."""


def index_prefix(record: dict) -> str:
    pdf = record.get("pdf_path") or ""
    if not pdf:
        raise LectureIndexError("This saved query has no PDF path, so there is nowhere to keep the index.")
    return pdf.rsplit(".", 1)[0] + "_lecture_index"


def chunk_lecture(text: str, chunk_size: int) -> list[dict]:
    """Pieces of the lecture with their character position (for the time estimate)."""
    from app.core.embedder import chunk_text
    overlap = max(20, int(chunk_size * LECTURE_CHUNK_OVERLAP))
    pieces = chunk_text(text, chunk_size=chunk_size, chunk_overlap=overlap)
    out, cursor = [], 0
    for p in pieces:
        p = p.strip()
        if not p:
            continue
        # The next piece starts at most `overlap` characters before the previous one ended.
        pos = text.find(p[:80], max(0, cursor - overlap - 20))
        if pos < 0:
            pos = cursor
        cursor = pos + len(p)
        out.append({"text": p, "start": pos})
    return out


def status(record_id: str, record: dict | None) -> dict:
    """{"state": "none"|"running"|"ready"|"failed", ...} for the Saved Queries row."""
    with _jobs_lock:
        job = dict(_jobs.get(record_id) or {})
    if job.get("state") == "running":
        return {"state": "running", "done": job.get("done", 0), "total": job.get("total", 0)}
    record = record or {}
    ready = bool(record.get("lecture_index_path"))
    out = {"state": "ready" if ready else "none",
           "chunk_size": record.get("lecture_chunk_size"), "chunks": record.get("lecture_chunks"),
           "indexed_at": record.get("lecture_indexed_at")}
    if job.get("state") == "failed":                     # the last run in this server process failed
        out["error"] = job.get("error", "")
        if not ready:
            out["state"] = "failed"
    elif not ready and record.get("lecture_index_error"):  # failed earlier (e.g. before a restart)
        out.update(state="failed", error=record["lecture_index_error"])
    return out


def start(record_id: str, record: dict, chunk_size: int, email: str, session_id: str) -> dict:
    """Starts embedding in the background; returns the status right away."""
    text = (record.get("answer") or "").strip()
    if not text:
        raise LectureIndexError("This saved query has no lecture text to embed.")
    if not (LECTURE_CHUNK_MIN <= chunk_size <= LECTURE_CHUNK_MAX):
        raise LectureIndexError(f"Chunk size must be between {LECTURE_CHUNK_MIN} and {LECTURE_CHUNK_MAX} characters.")
    prefix = index_prefix(record)
    from app.core.billing import MissingPriceError, get_service_prices, require_embed_price
    from app.core.firebase_client import init_firebase
    prices = get_service_prices(init_firebase())
    try:
        require_embed_price(prices)
    except MissingPriceError as ex:
        raise LectureIndexError(str(ex))
    with _jobs_lock:
        if (_jobs.get(record_id) or {}).get("state") == "running":
            return status(record_id, record)
        _jobs[record_id] = {"state": "running", "done": 0, "total": 0, "error": "", "started": time.time()}
    threading.Thread(target=_run, name=f"lecture-index-{record_id}", daemon=True,
                     args=(record_id, record, text, chunk_size, prefix, prices, email, session_id)).start()
    return status(record_id, record)


def _run(record_id: str, record: dict, text: str, chunk_size: int, prefix: str, prices: dict,
         email: str, session_id: str) -> None:
    try:
        _build(record_id, record, text, chunk_size, prefix, prices, email, session_id)
    except Exception as ex:                       # anything before the build's own handler (imports, setup)
        logger.exception("Lecture index could not start for %s", record_id)
        with _jobs_lock:
            _jobs[record_id] = {"state": "failed", "error": " ".join(str(ex).split())[:300] or "error",
                                "done": 0, "total": 0}


def _build(record_id: str, record: dict, text: str, chunk_size: int, prefix: str, prices: dict,
           email: str, session_id: str) -> None:
    from langchain_community.vectorstores import FAISS
    from app.core.billing import embedding_cost_usd
    from app.core.embedder import _embed_batch_with_retry, _estimate_tokens, _get_doc_embeddings
    from app.core.firebase_client import charge_wallet, init_firebase, update_analysis_record
    from app.core.token_tracker import log_usage

    db = init_firebase()
    pieces = chunk_lecture(text, chunk_size)
    seconds = float(record.get("audio_seconds") or 0)
    with _jobs_lock:
        _jobs[record_id]["total"] = len(pieces)
    vectors: list[list[float]] = []
    tokens_done = 0
    t0 = time.perf_counter()
    scratch = tempfile.mkdtemp(prefix="lecture_index_")
    try:
        model = _get_doc_embeddings()
        for i in range(0, len(pieces), EMBED_BATCH_SIZE):
            batch = [p["text"] for p in pieces[i:i + EMBED_BATCH_SIZE]]
            vectors.extend(_embed_batch_with_retry(model, batch))
            tokens_done += sum(_estimate_tokens(t) for t in batch)
            with _jobs_lock:
                _jobs[record_id]["done"] = len(vectors)
        metadatas = [{"start": p["start"], "piece": n, "length": len(text),
                      "at_seconds": round(p["start"] / max(1, len(text)) * seconds, 1) if seconds else None}
                     for n, p in enumerate(pieces)]
        vs = FAISS.from_embeddings(list(zip([p["text"] for p in pieces], vectors)),
                                   embedding=model, metadatas=metadatas)
        vs.save_local(scratch)
        try:
            storage.delete_prefix(prefix + "/")         # replace the earlier index, if any
        except Exception:
            pass
        storage.upload_dir(scratch, prefix)
        now = datetime.now(timezone.utc).isoformat()
        update_analysis_record(db, record_id, {
            "lecture_index_path": prefix, "lecture_chunk_size": chunk_size, "lecture_chunks": len(pieces),
            "lecture_indexed_at": now, "lecture_index_error": None, "lecture_index_model": EMBEDDING_MODEL,
        })
        with _jobs_lock:
            _jobs.pop(record_id, None)
        logger.info("Lecture index built for %s: %d pieces of %d chars", record_id, len(pieces), chunk_size)
    except Exception as ex:
        msg = " ".join(str(ex).split())[:300] or ex.__class__.__name__
        logger.exception("Lecture index failed for %s", record_id)
        with _jobs_lock:
            _jobs[record_id] = {"state": "failed", "error": msg, "done": len(vectors), "total": len(pieces)}
        try:
            update_analysis_record(db, record_id, {"lecture_index_error": msg})
        except Exception:
            pass
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        if tokens_done:                                  # embedding that ran is billed, even if a later step failed
            cost = embedding_cost_usd(tokens_done, prices)
            log_usage(session_id, f"Lecture embedding ({EMBEDDING_MODEL.split('/')[-1]})", tokens_done, 0,
                      time.perf_counter() - t0, estimated=True, cost_usd=cost)
            charge_wallet(db, email, cost, kind="embedding", label="LectureEmbedding",
                          input_tokens=tokens_done, detail=record_id)


def load(record: dict):
    """The lecture's FAISS store, or None when it hasn't been embedded (or can't be loaded)."""
    prefix = record.get("lecture_index_path")
    if not prefix:
        return None
    key = f"{prefix}@{record.get('lecture_indexed_at')}"
    if key in _cache:
        return _cache[key]
    try:
        from langchain_community.vectorstores import FAISS
        from app.core.embedder import _get_doc_embeddings
        if not storage.files_exist_under(prefix, ["index.faiss", "index.pkl"]):
            return None
        local_dir = storage.download_dir_to_local(prefix)
        vs = FAISS.load_local(local_dir, _get_doc_embeddings(), allow_dangerous_deserialization=True)
        _cache[key] = vs
        return vs
    except Exception:
        logger.warning("Could not load the lecture index at %s", prefix, exc_info=True)
        return None
