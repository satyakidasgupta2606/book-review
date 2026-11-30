"""
BookReview API — app/core/firebase_client.py
────────────────────────────────────────────────
Ported from source/firebase_client.py. st.cache_resource → functools.lru_cache;
st.secrets removed. Credentials come from FIREBASE_CREDENTIALS_PATH, then
backend/firebase_credentials.json, then (Cloud Run only) the service
account — see _resolve_credentials().
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from functools import lru_cache

import firebase_admin
from firebase_admin import credentials, firestore
from langchain.chat_models import init_chat_model

from app.config import (
    BASE_DIR,
    COLLECTION_CLASSROOM_ANSWERS,
    COLLECTION_CLASSROOM_SESSIONS,
    COLLECTION_GROUNDING_CITATIONS,
    COLLECTION_MODEL_PRICING,
    COLLECTION_THINKING_LEVELS,
    COLLECTION_QUERY_ANALYSES,
    COLLECTION_CATEGORIES,
    COLLECTION_REVIEWS,
    COLLECTION_USERS,
    ReviewField,
)

logger = logging.getLogger(__name__)


_firebase_init_lock = threading.Lock()


@lru_cache(maxsize=1)
def init_firebase():
    """
    lru_cache alone isn't enough here: it's NOT thread-safe on the FIRST
    call — if multiple threads call this concurrently before any of them
    finishes (exactly what happens at startup, when /auth/me, /tokens,
    /books, /payments/pricing etc. all fire nearly simultaneously via
    FastAPI's thread pool for sync handlers), more than one thread can race
    past the "already initialized?" check before either has actually
    initialized anything — both then call initialize_app(), and the second
    one crashes with "The default Firebase app already exists." That
    specific request gets db=None for its duration, which is exactly what
    caused an intermittent firestore_meta_count=0 in earlier logs. The lock
    makes the check-and-initialize sequence atomic.
    """
    with _firebase_init_lock:
        try:
            if not firebase_admin._apps:
                cred = _resolve_credentials()
                if cred is None:
                    logger.error("Firebase credentials not found.")
                    return None
                firebase_admin.initialize_app(cred)
            return firestore.client()
        except Exception:
            logger.exception("Firebase init failed")
            return None


def _resolve_credentials():
    """
    Finds Firebase Admin credentials, in this order:

    1. FIREBASE_CREDENTIALS_PATH, if set and the file exists. A relative
       path is resolved against backend/ (BASE_DIR), NOT the current working
       directory — so it works no matter which folder uvicorn is started
       from. On Cloud Run this is /secrets/firebase/credentials.json, the
       Secret Manager key mounted by the deploy command.
    2. backend/firebase_credentials.json — the local-dev default. Never
       present in the container (.dockerignore excludes it on purpose).
    3. On Cloud Run only: Application Default Credentials, i.e. the Cloud
       Run service account itself (needs roles/datastore.user). This makes
       the mounted key secret optional in production. Deliberately NOT used
       on a dev machine: local ADC can point at a different Google Cloud
       project (gcloud's "quota project" warning), which would silently
       read/write the wrong Firestore database.
    """
    env_path = os.getenv("FIREBASE_CREDENTIALS_PATH", "").strip()
    if env_path:
        if not os.path.isabs(env_path):
            env_path = os.path.join(BASE_DIR, env_path)
        if os.path.exists(env_path):
            logger.info("Firebase credentials: FIREBASE_CREDENTIALS_PATH (%s)", env_path)
            return credentials.Certificate(env_path)
        logger.warning(
            "FIREBASE_CREDENTIALS_PATH is set but no file exists at %s — "
            "falling back to the next credentials source.", env_path
        )

    local = os.path.join(BASE_DIR, "firebase_credentials.json")
    if os.path.exists(local):
        logger.info("Firebase credentials: %s", local)
        return credentials.Certificate(local)

    if os.getenv("K_SERVICE"):  # set automatically by Cloud Run
        logger.info("Firebase credentials: Cloud Run service account (Application Default Credentials)")
        return credentials.ApplicationDefault()

    return None


def save_review_meta(db, file_name: str, title: str, author: str, date: str,
                     chunk_count: int, faiss_index: str, comment: str | None = None,
                     category: str | None = None) -> bool:
    if db is None:
        return False
    try:
        doc_data = {
            ReviewField.FILE_NAME: file_name, ReviewField.TITLE: title,
            ReviewField.AUTHOR: author, ReviewField.DATE: date,
            ReviewField.CHUNK_COUNT: chunk_count, ReviewField.FAISS_INDEX: faiss_index,
            ReviewField.EMBEDDED_AT: datetime.now(timezone.utc).isoformat(),
        }
        if comment is not None:
            doc_data[ReviewField.COMMENT] = comment
        if category is not None:
            doc_data[ReviewField.CATEGORY] = category
        # merge=True — this runs on every successful embed completion, and
        # a non-merge .set() here would silently wipe out any fields this
        # function doesn't know about, e.g. the DOCX-only paragraph stats
        # (see save_docx_paragraph_stats) written moments earlier, right
        # after upload but before embedding started.
        db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).set(doc_data, merge=True)
        return True
    except Exception:
        logger.exception("save_review_meta failed for %s", file_name)
        return False


def get_all_review_meta(db) -> list[dict]:
    if db is None:
        return []
    try:
        return [d.to_dict() for d in db.collection(COLLECTION_REVIEWS).stream()]
    except Exception:
        logger.exception("get_all_review_meta failed")
        return []


def get_review_meta(db, file_name: str) -> dict | None:
    if db is None:
        return None
    try:
        doc = db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).get()
        return doc.to_dict() if doc.exists else None
    except Exception:
        logger.exception("get_review_meta failed for %s", file_name)
        return None


def save_analysis_record(db, book_title: str, book_file_name: str, model_id: str,
                         model_name: str, question: str, pdf_path: str,
                         answer: str | None = None) -> str | None:
    """
    Records a saved Query Review analysis (see /export/save-analysis) —
    the question asked, which book/model it was for, and where the PDF
    landed in storage. Auto-generated doc ID (not one-per-book like
    book_reviews) since a book can have many saved analyses over time —
    each save appends a new record here even though the PDF file itself
    at the fixed Book Review/<title>/<model>/... path gets overwritten by
    each new save for that same book+model pair.

    answer is the plain answer text (not just a reference to the PDF) —
    stored so features like "Listen" (text-to-speech) can work directly
    against saved queries without needing to re-extract text from a
    generated PDF file. Optional so this stays backward compatible with
    records saved before this field existed — those just won't have
    Listen available, handled gracefully on the frontend rather than
    assuming every record has it.
    """
    if db is None:
        return None
    try:
        doc_data = {
            "book_title": book_title,
            "book_file_name": book_file_name,
            "model_id": model_id,
            "model_name": model_name,
            "question": question,
            "pdf_path": pdf_path,
            "answer": answer,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _, ref = db.collection(COLLECTION_QUERY_ANALYSES).add(doc_data)
        return ref.id
    except Exception:
        logger.exception("save_analysis_record failed for %s", book_file_name)
        return None


def save_grounding_citations(db, email: str, question: str, citations: list[dict]) -> str | None:
    """
    Records every URL Google Search grounding retrieved for a query,
    tagged by which admin asked and what they asked — a running log of
    external sources this app's grounding has ever pulled in, since
    grounding is admin-only and carries a real, separately-billed cost
    (see invoke_tracked's docstring) this app's credit system can't see.

    One record per grounded query (not one per URL) — citations is the
    full list [{"title", "url", "cited_text"}, ...] from
    query_engine._extract_web_citations for that single answer. Auto-ID,
    same reasoning as save_analysis_record: a single admin can trigger
    many grounded queries over time, each gets its own record.

    No-ops (returns None, doesn't write anything) when citations is
    empty — nothing meaningful to log for a query that requested
    grounding but the model didn't actually cite anything.
    """
    if db is None or not citations:
        return None
    try:
        doc_data = {
            "email": email,
            "question": question,
            "urls": [c.get("url") for c in citations if c.get("url")],
            "citations": citations,  # full detail (title + cited_text too), not just bare URLs
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        _, ref = db.collection(COLLECTION_GROUNDING_CITATIONS).add(doc_data)
        return ref.id
    except Exception:
        logger.exception("save_grounding_citations failed for %s", email)
        return None


def get_analysis_records(db, book_file_names: list[str]) -> list[dict]:
    """
    Every saved analysis for any of the given books, most recent first.
    Filters via .where(...) only, without .order_by() — a Firestore
    composite index is required to combine a filter and a sort on
    different fields, which isn't created automatically and would surface
    as a confusing runtime error on first use rather than at deploy time.
    Sorting in Python instead avoids that deployment gotcha entirely —
    this collection's scale (a handful of saved analyses per book) makes
    the fetch-then-sort approach genuinely fine, matching
    get_all_review_meta's same "simple full scan" philosophy elsewhere in
    this file.
    """
    if db is None or not book_file_names:
        return []
    try:
        docs = db.collection(COLLECTION_QUERY_ANALYSES) \
                 .where("book_file_name", "in", book_file_names).stream()
        out = []
        for d in docs:
            data = d.to_dict() or {}
            data["id"] = d.id
            out.append(data)
        out.sort(key=lambda r: r.get("created_at", ""), reverse=True)
        return out
    except Exception:
        logger.exception("get_analysis_records failed for %s", book_file_names)
        return []


def get_analysis_record(db, record_id: str) -> dict | None:
    """A single saved analysis by its Firestore doc ID — used by
    delete_analysis_record to look up the pdf_path before deleting, so
    the actual PDF file in storage can be cleaned up alongside the
    record, not just the Firestore entry."""
    if db is None:
        return None
    try:
        doc = db.collection(COLLECTION_QUERY_ANALYSES).document(record_id).get()
        if not doc.exists:
            return None
        data = doc.to_dict() or {}
        data["id"] = doc.id
        return data
    except Exception:
        logger.exception("get_analysis_record failed for %s", record_id)
        return None


def update_analysis_record(db, record_id: str, fields: dict) -> bool:
    """Merges extra fields into a saved-query record (e.g. the teacher-voice MP3's
    audio_path, length and cost once it has been generated)."""
    if db is None:
        return False
    try:
        db.collection(COLLECTION_QUERY_ANALYSES).document(record_id).set(fields, merge=True)
        return True
    except Exception:
        logger.exception("update_analysis_record failed for %s", record_id)
        return False


def delete_analysis_record(db, record_id: str) -> bool:
    """Deletes a saved-query Firestore record. Does NOT delete the PDF
    file itself — see the /export/history/{id} endpoint, which fetches
    the record first (for its pdf_path) and deletes the storage file
    separately before calling this, so a storage failure and a Firestore
    failure are each visible on their own rather than one hiding the
    other."""
    if db is None:
        return False
    try:
        db.collection(COLLECTION_QUERY_ANALYSES).document(record_id).delete()
        return True
    except Exception:
        logger.exception("delete_analysis_record failed for %s", record_id)
        return False


def save_docx_paragraph_stats(db, file_name: str, stats: dict) -> bool:
    """
    Saves the DOCX-only pre-embed paragraph stats (see
    embedder.compute_docx_paragraph_stats) against the book's Firestore
    doc. Called right after upload, before embedding even starts — uses
    merge=True since the review doc likely doesn't exist yet at this
    point (save_review_meta only creates/overwrites it once embedding
    actually completes), so this needs to coexist with whatever gets
    written there later rather than clobbering it.
    """
    if db is None:
        return False
    try:
        doc_data = {
            ReviewField.TOTAL_PARAGRAPHS: stats.get("total_paragraphs", 0),
            ReviewField.AVG_TOKENS_PER_PARA: stats.get("avg_tokens_per_paragraph", 0),
            ReviewField.MAX_TOKENS_IN_PARA: stats.get("max_tokens_in_paragraph", 0),
            ReviewField.MIN_TOKENS_IN_PARA: stats.get("min_tokens_in_paragraph", 0),
        }
        db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).set(doc_data, merge=True)
        return True
    except Exception:
        logger.exception("save_docx_paragraph_stats failed for %s", file_name)
        return False


def save_chapters(db, file_name: str, chapters: list[dict]) -> bool:
    """
    Saves resolved chapter boundaries (see embedder.resolve_chapter_boundaries)
    against the book's Firestore doc — Part 1 of the "AI teacher" chapter
    feature: manual chapter definition on Add Book. Called right after
    upload, before embedding starts, same timing/reasoning as
    save_docx_paragraph_stats above (merge=True, doc may not exist yet).

    Chunk-to-chapter tagging at embed time (using these boundaries) is a
    later phase, not built yet — this only persists the resolved
    name/position pairs themselves.
    """
    if db is None:
        return False
    try:
        db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).set(
            {ReviewField.CHAPTERS: chapters}, merge=True
        )
        return True
    except Exception:
        logger.exception("save_chapters failed for %s", file_name)
        return False


def update_review_meta(db, file_name: str, title: str | None = None, author: str | None = None,
                       date: str | None = None, comment: str | None = None,
                       category: str | None = None) -> bool:
    """Partial update — used by the Book Details tab's inline edit form,
    and by /books/add's upfront metadata save (before embedding starts,
    so an admin's typed-in title/author/date/comment survives a failed
    embed and Book Details can trigger a resume later). Only overwrites
    the fields actually supplied; leaves chunk_count/faiss_index/
    embedded_at untouched (and title/author/date/comment individually,
    if not passed).

    Always includes file_name in the write — this can be the FIRST write
    for a book (the upfront save above, before any embed has ever
    succeeded), and _build_book_summaries() explicitly skips any
    Firestore doc missing file_name (see its "malformed doc" handling) —
    without this, a book saved upfront would be invisible in the book
    list until embedding actually completed.
    """
    if db is None:
        return False
    try:
        updates = {ReviewField.FILE_NAME: file_name}
        if title is not None:
            updates[ReviewField.TITLE] = title
        if author is not None:
            updates[ReviewField.AUTHOR] = author
        if date is not None:
            updates[ReviewField.DATE] = date
        if comment is not None:
            updates[ReviewField.COMMENT] = comment
        if category is not None:
            updates[ReviewField.CATEGORY] = category
        db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).set(updates, merge=True)
        return True
    except Exception:
        logger.exception("update_review_meta failed for %s", file_name)
        return False


def delete_review_meta(db, file_name: str) -> bool:
    if db is None:
        return False
    try:
        db.collection(COLLECTION_REVIEWS).document(_doc_id(file_name)).delete()
        return True
    except Exception:
        logger.exception("delete_review_meta failed for %s", file_name)
        return False


def _doc_id(file_name: str) -> str:
    return file_name.replace("/", "_").replace(".", "_").replace(" ", "_")


def save_user_profile(db, email: str, data: dict) -> bool:
    if db is None:
        return False
    try:
        db.collection(COLLECTION_USERS).document(email).set(data, merge=True)
        return True
    except Exception:
        logger.exception("save_user_profile failed for %s", email)
        return False


def load_user_profile(db, email: str) -> dict | None:
    if db is None:
        return None
    try:
        doc = db.collection(COLLECTION_USERS).document(email).get()
        return doc.to_dict() if doc.exists else None
    except Exception:
        logger.exception("load_user_profile failed for %s", email)
        return None


@lru_cache(maxsize=32)
def get_llm(model_id: str, max_tokens: int = 0):
    """
    Cached per (model_id, max_tokens) — if the admin changes a model's Max
    Token setting via Update Model, that's a different cache key, so new
    calls automatically get a freshly-constructed model with the new
    ceiling instead of reusing a stale instance. maxsize bumped from the
    original 3 to accommodate this extra key dimension.
    """
    kwargs = {}
    if max_tokens and max_tokens > 0:
        kwargs["max_tokens"] = max_tokens
    return init_chat_model(model_id, **kwargs)


# ─── Model pricing (admin-configured) ──────────────────────────────────────────

def _resolve_current_pricing_entry(pricing_schedule: list[dict]) -> dict:
    """
    Given a model's full pricing_schedule, returns whichever entry is
    currently in effect — the one with the LATEST effective_date that is
    <= today. This is what lets an admin announce a future rate change
    ahead of time (e.g. a provider's own pricing page showing "$0.75
    through Dec 31, $1.50 starting Jan 1") without anyone needing to
    manually flip the price at midnight on the change date — every read
    just resolves to whatever's current as of right now. Returns {} if
    nothing is effective yet (shouldn't happen — validation requires at
    least one entry dated today or earlier).
    """
    if not pricing_schedule:
        return {}
    today = datetime.now(timezone.utc).date().isoformat()
    effective_entries = [e for e in pricing_schedule if str(e.get("effective_date", "")) <= today]
    if not effective_entries:
        return {}
    return max(effective_entries, key=lambda e: str(e.get("effective_date", "")))


def _with_resolved_pricing(data: dict) -> dict:
    """Merges the currently-effective pricing_schedule entry's fields onto
    the model doc's dict as flat top-level keys, so every OTHER caller in
    the app (compute_remaining_credit, compute_token_limits, token_tracker.py,
    the checkout/verify flow) keeps reading pricing.get("input_price_usd")
    etc. exactly as before, with no idea a schedule exists underneath.

    Backward compatibility: a model created before pricing became a
    schedule has none of this — just the old flat input_price_usd/
    input_token_limit/output_price_usd/output_token_limit fields directly
    on the doc, no pricing_schedule key at all. Without handling this,
    ModelPricing's required pricing_schedule field would fail FastAPI's
    response validation for every pre-existing model (this is exactly
    what caused "Failed to fetch" on /payments/pricing). Synthesizes a
    single-entry schedule from the legacy flat fields instead, dated far
    in the past so it's unambiguously treated as "already in effect."
    """
    data.setdefault("billing", "token")
    data.setdefault("model_type", "model")     # docs saved before Model Type existed are chat models
    schedule = data.get("pricing_schedule")
    if not schedule:
        legacy_input_price = data.get("input_price_usd")
        legacy_output_price = data.get("output_price_usd")
        if legacy_input_price is not None and legacy_output_price is not None:
            schedule = [{
                "input_price_usd": legacy_input_price,
                "input_token_limit": data.get("input_token_limit", 1_000_000),
                "output_price_usd": legacy_output_price,
                "output_token_limit": data.get("output_token_limit", 1_000_000),
                "effective_date": "2020-01-01",
            }]
            data["pricing_schedule"] = schedule
        else:
            schedule = []
    resolved = _resolve_current_pricing_entry(schedule)
    data["input_price_usd"] = resolved.get("input_price_usd", 0)
    data["input_token_limit"] = resolved.get("input_token_limit", 0)
    data["output_price_usd"] = resolved.get("output_price_usd", 0)
    data["output_token_limit"] = resolved.get("output_token_limit", 0)
    return data


def list_model_pricing(db) -> list[dict]:
    if db is None:
        return []
    try:
        docs = db.collection(COLLECTION_MODEL_PRICING).stream()
        out = []
        for d in docs:
            data = d.to_dict() or {}
            data.setdefault("model_id", d.id)
            out.append(_with_resolved_pricing(data))
        return out
    except Exception:
        logger.exception("list_model_pricing failed")
        return []


def get_model_pricing(db, model_id: str) -> dict | None:
    if db is None:
        return None
    try:
        doc = db.collection(COLLECTION_MODEL_PRICING).document(_pricing_doc_id(model_id)).get()
        if not doc.exists:
            return None
        return _with_resolved_pricing(doc.to_dict() or {})
    except Exception:
        logger.exception("get_model_pricing failed for %s", model_id)
        return None


def set_model_pricing(db, model_id: str, pricing_schedule: list[dict],
                      gst_pct: float, profit_pct: float, max_tokens: int,
                      display_name: str = "", model_type: str = "model",
                      billing: str = "token", reasoning: bool | None = None) -> bool:
    if db is None:
        return False
    try:
        db.collection(COLLECTION_MODEL_PRICING).document(_pricing_doc_id(model_id)).set({
            "model_id": model_id,
            "display_name": display_name or model_id,
            "model_type": model_type,
            "billing": billing,
            "pricing_schedule": pricing_schedule or [],
            "gst_pct": gst_pct,
            "profit_pct": profit_pct,
            "max_tokens": max_tokens,
            "reasoning": reasoning if model_type == "model" else None,
        })
        return True
    except Exception:
        logger.exception("set_model_pricing failed for %s", model_id)
        return False


def delete_model_pricing(db, model_id: str) -> bool:
    if db is None:
        return False
    try:
        db.collection(COLLECTION_MODEL_PRICING).document(_pricing_doc_id(model_id)).delete()
        return True
    except Exception:
        logger.exception("delete_model_pricing failed for %s", model_id)
        return False


def _pricing_doc_id(model_id: str) -> str:
    return model_id.replace("/", "_").replace(".", "_").replace(":", "_").replace(" ", "_")


# ─── Payment history ────────────────────────────────────────────────────────────

def record_payment(db, email: str, payment: dict) -> str | None:
    """Appends to users/{email}/payments — returns the new doc id, or None on failure."""
    if db is None:
        return None
    try:
        ref = db.collection(COLLECTION_USERS).document(email).collection("payments").document()
        ref.set(payment)
        return ref.id
    except Exception:
        logger.exception("record_payment failed for %s", email)
        return None


def list_payments(db, email: str) -> list[dict]:
    if db is None:
        return []
    try:
        docs = db.collection(COLLECTION_USERS).document(email).collection("payments") \
                 .order_by("created_at", direction=firestore.Query.DESCENDING).stream()
        out = []
        for d in docs:
            data = d.to_dict() or {}
            data["id"] = d.id
            out.append(data)
        return out
    except Exception:
        logger.exception("list_payments failed for %s", email)
        return []


def compute_remaining_credit(payment: dict, pricing: dict) -> float:
    """
    remaining_credit = payment.amount_paid_usd - (
        (input_price/input_token_limit)  * payment.aggregated_input_tokens +
        (output_price/output_token_limit) * payment.aggregated_output_tokens
    )
    Applied separately per token type (input/output have independent
    pricing throughout this app) rather than as one blended rate, then
    summed and subtracted from what was actually paid for this payment.
    """
    input_price = float(pricing.get("input_price_usd", 0) or 0)
    input_limit = float(pricing.get("input_token_limit", 0) or 0)
    output_price = float(pricing.get("output_price_usd", 0) or 0)
    output_limit = float(pricing.get("output_token_limit", 0) or 0)

    input_cost = (input_price / input_limit) * float(payment.get("aggregated_input_tokens", 0) or 0) if input_limit > 0 else 0.0
    output_cost = (output_price / output_limit) * float(payment.get("aggregated_output_tokens", 0) or 0) if output_limit > 0 else 0.0

    return float(payment.get("amount_paid_usd", 0) or 0) - input_cost - output_cost


def promote_oldest_waiting_payment(db, email: str, model_id: str) -> dict | None:
    """
    Called right after a payment's remaining credit drops to <= 0 and it's
    closed — promotes the OLDEST queued ("wait") payment for this (user,
    model) to "active" (FCFS), ordered by created_at. Returns the
    newly-activated payment, or None if nothing was waiting (the user
    genuinely needs to make a new payment).
    """
    if db is None:
        return None
    try:
        waiting = [p for p in list_payments(db, email)
                  if p.get("model_id") == model_id and p.get("status") == "wait"]
        if not waiting:
            return None
        # list_payments() is ordered created_at DESCENDING — pick the
        # actual oldest by value rather than relying on list position.
        oldest = min(waiting, key=lambda p: p.get("created_at", ""))
        col = db.collection(COLLECTION_USERS).document(email).collection("payments")
        col.document(oldest["id"]).set({"status": "active"}, merge=True)
        oldest["status"] = "active"
        return oldest
    except Exception:
        logger.exception("promote_oldest_waiting_payment failed for %s/%s", email, model_id)
        return None


def get_active_payment(db, email: str, model_id: str) -> dict | None:
    """Returns the single active payment for (user, model), or None if
    there isn't one (either never paid, or the last payment's credit ran
    out — in which case this also promotes the oldest waiting payment
    before giving up). Filters in Python rather than a compound Firestore
    query, since that would need a composite index most setups won't have
    configured."""
    if db is None:
        return None
    payments = [p for p in list_payments(db, email) if p.get("model_id") == model_id]
    active = [p for p in payments if p.get("status") == "active"]
    if active:
        # Defensive: there should only ever be one, but if something left
        # more than one active (a bug elsewhere, or manual Firestore
        # edits), use the most recent — list_payments is already ordered
        # created_at DESCENDING.
        return active[0]
    # Nothing currently active — before giving up, check whether something
    # is already waiting and promote it (e.g. a queued real payment made
    # while another was still active).
    return promote_oldest_waiting_payment(db, email, model_id)


def log_token_usage(db, email: str, payment_id: str, input_tokens: float, output_tokens: float,
                    pricing: dict) -> float | None:
    """
    Appends to the payment's full token-consumption log (an actual entry
    per call, not just an aggregate — "entire token log" per the request),
    atomically increments the payment's running aggregate counters, and
    checks whether the resulting remaining credit has dropped to <= 0 —
    if so, closes the payment and promotes the next payment in line
    (checking scheduled-but-now-due grants first, then the wait queue).
    Returns the new remaining credit, or None on failure (caller treats
    that as "unknown, don't block").
    """
    if db is None:
        return None
    try:
        payment_ref = db.collection(COLLECTION_USERS).document(email).collection("payments").document(payment_id)
        payment_ref.collection("token_log").document().set({
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        payment_ref.set({
            "aggregated_input_tokens": firestore.Increment(input_tokens),
            "aggregated_output_tokens": firestore.Increment(output_tokens),
        }, merge=True)

        updated = payment_ref.get().to_dict() or {}
        remaining = compute_remaining_credit(updated, pricing)
        if remaining <= 0 and updated.get("status") == "active":
            payment_ref.set({"status": "closed"}, merge=True)
            promote_oldest_waiting_payment(db, email, updated.get("model_id", ""))
        return remaining
    except Exception:
        logger.exception("log_token_usage failed for %s/%s", email, payment_id)
        return None


# ─── Single wallet (model-independent balance) ─────────────────────────────────
# users/{email}/wallet/balance  →  {balance_usd, legacy_migrated, updated_at}
# users/{email}/wallet_usage/*  →  one ledger row per charge (kind, label, cost, tokens)
# Balance changes only ever go through firestore.Increment, which is atomic,
# so concurrent queries can't lose an update. A charge CAN take the balance
# slightly negative (actual usage is only known after a call); the next call
# is then blocked until the user tops up.

def _wallet_ref(db, email: str):
    return db.collection(COLLECTION_USERS).document(email).collection("wallet").document("balance")


def _migrate_legacy_credit(db, email: str) -> None:
    """
    One-time, idempotent: folds whatever is still unspent in the OLD per-model,
    per-payment credits (status active/wait) into the single wallet, then closes
    those payments so the same money can never be counted twice. Guarded by a
    transaction on the wallet doc's legacy_migrated flag.
    """
    ref = _wallet_ref(db, email)
    snap = ref.get()
    if snap.exists and (snap.to_dict() or {}).get("legacy_migrated"):
        return

    legacy_total, to_close = 0.0, []
    for p in list_payments(db, email):
        if p.get("status") not in ("active", "wait") or not p.get("model_id"):
            continue
        pricing = get_model_pricing(db, p["model_id"]) or {}
        legacy_total += max(0.0, compute_remaining_credit(p, pricing))
        to_close.append(p["id"])

    @firestore.transactional
    def _apply(txn):
        cur = ref.get(transaction=txn)
        data = cur.to_dict() if cur.exists else {}
        if data.get("legacy_migrated"):
            return False
        txn.set(ref, {
            "balance_usd": float(data.get("balance_usd", 0.0) or 0.0) + round(legacy_total, 6),
            "legacy_migrated": True,
            "legacy_migrated_usd": round(legacy_total, 6),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, merge=True)
        return True

    if _apply(db.transaction()):
        col = db.collection(COLLECTION_USERS).document(email).collection("payments")
        for pid in to_close:
            col.document(pid).set({"status": "closed", "migrated_to_wallet": True}, merge=True)


def get_wallet_balance(db, email: str) -> float | None:
    """Current US$ balance (migrating any legacy per-model credit first).
    None when Firestore is unavailable — callers treat that as 'unknown'."""
    if db is None:
        return None
    try:
        _migrate_legacy_credit(db, email)
        snap = _wallet_ref(db, email).get()
        return float((snap.to_dict() or {}).get("balance_usd", 0.0) or 0.0) if snap.exists else 0.0
    except Exception:
        logger.exception("get_wallet_balance failed for %s", email)
        return None


def credit_wallet(db, email: str, amount_usd: float) -> None:
    _migrate_legacy_credit(db, email)      # so a top-up can't race ahead of the one-time fold-in
    _wallet_ref(db, email).set({
        "balance_usd": firestore.Increment(float(amount_usd)),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }, merge=True)


def charge_wallet(db, email: str, cost_usd: float, kind: str, label: str,
                  input_tokens: float = 0, output_tokens: float = 0, detail: str = "",
                  reasoning_tokens: float = 0) -> float | None:
    """Deducts cost_usd and appends a ledger row. kind: chat | embedding | rerank.
    Returns the new balance, or None on failure (never raises — a bookkeeping
    failure must not fail an answer that was already produced)."""
    if db is None or cost_usd <= 0:
        return None
    try:
        ref = _wallet_ref(db, email)
        ref.set({"balance_usd": firestore.Increment(-float(cost_usd)),
                 "updated_at": datetime.now(timezone.utc).isoformat()}, merge=True)
        db.collection(COLLECTION_USERS).document(email).collection("wallet_usage").document().set({
            "kind": kind, "label": label, "detail": detail,
            "cost_usd": float(cost_usd), "input_tokens": input_tokens, "output_tokens": output_tokens,
            "reasoning_tokens": reasoning_tokens,   # part of output_tokens (thinking)
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return float((ref.get().to_dict() or {}).get("balance_usd", 0.0) or 0.0)
    except Exception:
        logger.exception("charge_wallet failed for %s (%s %.6f)", email, kind, cost_usd)
        return None


def record_payment_once(db, email: str, order_id: str, payment: dict) -> bool:
    """Writes the payment doc keyed by the Razorpay order id with create(), which
    fails if it already exists — so the verify call and the webhook racing each
    other can never both credit the wallet. True only for the caller that wrote it."""
    from google.api_core.exceptions import AlreadyExists
    ref = db.collection(COLLECTION_USERS).document(email).collection("payments").document(order_id)
    try:
        ref.create(payment)
        return True
    except AlreadyExists:
        return False


# ─── Category master ────────────────────────────────────────────────────────────
# One doc per category in COLLECTION_CATEGORIES: {name, created_at}. A book
# stores the category *name* (ReviewField.CATEGORY), so renaming a category
# cascades to its books and deleting one that is in use is refused.

class CategoryError(Exception):
    """Validation problem with a category operation (message is user-facing)."""


def _norm_cat(name: str) -> str:
    return " ".join((name or "").split())


def list_categories(db) -> list[dict]:
    """[{id, name, book_count}] sorted by name (case-insensitive)."""
    if db is None:
        return []
    try:
        cats = [{"id": d.id, **(d.to_dict() or {})} for d in db.collection(COLLECTION_CATEGORIES).stream()]
        counts: dict[str, int] = {}
        for m in db.collection(COLLECTION_REVIEWS).stream():
            c = (m.to_dict() or {}).get(ReviewField.CATEGORY)
            if c:
                counts[c] = counts.get(c, 0) + 1
        out = [{"id": c["id"], "name": c.get("name", ""), "book_count": counts.get(c.get("name", ""), 0)}
               for c in cats if c.get("name")]
        out.sort(key=lambda c: c["name"].lower())
        return out
    except Exception:
        logger.exception("list_categories failed")
        return []


def category_exists(db, name: str) -> bool:
    n = _norm_cat(name).lower()
    return any(c["name"].lower() == n for c in list_categories(db))


def _canonical_category(db, name: str) -> str | None:
    n = _norm_cat(name).lower()
    for c in list_categories(db):
        if c["name"].lower() == n:
            return c["name"]
    return None


def create_category(db, name: str) -> dict:
    name = _norm_cat(name)
    if not name:
        raise CategoryError("Category name cannot be empty.")
    if len(name) > 80:
        raise CategoryError("Category name is too long (max 80 characters).")
    if category_exists(db, name):
        raise CategoryError(f'Category "{name}" already exists.')
    ref = db.collection(COLLECTION_CATEGORIES).document()
    ref.set({"name": name, "created_at": datetime.now(timezone.utc).isoformat()})
    return {"id": ref.id, "name": name, "book_count": 0}


def rename_category(db, cat_id: str, new_name: str) -> dict:
    new_name = _norm_cat(new_name)
    if not new_name:
        raise CategoryError("Category name cannot be empty.")
    if len(new_name) > 80:
        raise CategoryError("Category name is too long (max 80 characters).")
    cats = list_categories(db)
    cur = next((c for c in cats if c["id"] == cat_id), None)
    if cur is None:
        raise CategoryError("Category not found.")
    if any(c["id"] != cat_id and c["name"].lower() == new_name.lower() for c in cats):
        raise CategoryError(f'Category "{new_name}" already exists.')
    db.collection(COLLECTION_CATEGORIES).document(cat_id).set({"name": new_name}, merge=True)
    if cur["name"] != new_name:
        for m in db.collection(COLLECTION_REVIEWS).stream():
            if (m.to_dict() or {}).get(ReviewField.CATEGORY) == cur["name"]:
                m.reference.set({ReviewField.CATEGORY: new_name}, merge=True)
    return {"id": cat_id, "name": new_name, "book_count": cur["book_count"]}


def delete_category(db, cat_id: str) -> None:
    cur = next((c for c in list_categories(db) if c["id"] == cat_id), None)
    if cur is None:
        raise CategoryError("Category not found.")
    if cur["book_count"]:
        raise CategoryError(
            f'Cannot delete "{cur["name"]}" — {cur["book_count"]} book(s) use it. '
            "Change those books to another category first.")
    db.collection(COLLECTION_CATEGORIES).document(cat_id).delete()


# ─── Classroom usage records ──────────────────────────────────────────────────────
# Live classes themselves live in memory (app/core/classroom.py); what they COST is
# kept here so it survives the class: one session doc per class (settings + running
# totals, updated atomically) and one doc per answered question.

def save_classroom_session(db, code: str, data: dict) -> None:
    if db is None:
        return
    try:
        db.collection(COLLECTION_CLASSROOM_SESSIONS).document(code).set(data, merge=True)
    except Exception:
        logger.exception("save_classroom_session failed for %s", code)


def record_classroom_answer(db, code: str, answer: dict) -> None:
    """Stores one answered question's tokens and cost, and adds them to the class totals."""
    if db is None:
        return
    try:
        db.collection(COLLECTION_CLASSROOM_ANSWERS).add(answer)
        db.collection(COLLECTION_CLASSROOM_SESSIONS).document(code).set({
            "answers": firestore.Increment(1),
            "input_tokens": firestore.Increment(int(answer.get("input_tokens", 0))),
            "output_tokens": firestore.Increment(int(answer.get("output_tokens", 0))),
            "cost_usd": firestore.Increment(float(answer.get("cost_usd", 0.0))),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, merge=True)
    except Exception:
        logger.exception("record_classroom_answer failed for %s", code)


# ── Masters > Thinking Levels ──────────────────────────────────────────────
# One doc per model: {"model_id", "parameter", "levels": [{"name", "value", "order"}, ...],
# "updated_by", "updated_at"} (see app/core/thinking.py).
# Kept apart from model_pricing because set_model_pricing() replaces that whole doc.

def list_thinking_levels(db) -> list[dict]:
    if db is None:
        return []
    try:
        out = []
        for d in db.collection(COLLECTION_THINKING_LEVELS).stream():
            data = d.to_dict() or {}
            if data.get("model_id"):
                out.append({"model_id": data["model_id"], "parameter": data.get("parameter") or "auto",
                            "levels": list(data.get("levels") or []),
                            "updated_by": data.get("updated_by", ""),
                            "updated_at": data.get("updated_at")})
        return out
    except Exception:
        logger.exception("list_thinking_levels failed")
        return []


def set_thinking_levels(db, model_id: str, parameter: str, levels: list[dict], updated_by: str = "") -> bool:
    if db is None:
        return False
    try:
        from datetime import datetime, timezone
        db.collection(COLLECTION_THINKING_LEVELS).document(_pricing_doc_id(model_id)).set({
            "model_id": model_id, "parameter": parameter, "levels": list(levels), "updated_by": updated_by,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        })
        return True
    except Exception:
        logger.exception("set_thinking_levels failed for %s", model_id)
        return False


def delete_thinking_levels(db, model_id: str) -> bool:
    if db is None:
        return False
    try:
        db.collection(COLLECTION_THINKING_LEVELS).document(_pricing_doc_id(model_id)).delete()
        return True
    except Exception:
        logger.exception("delete_thinking_levels failed for %s", model_id)
        return False
