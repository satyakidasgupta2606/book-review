"""
BookReview API — app/config.py
─────────────────────────────────
Ported from the Streamlit app's constants.py. No framework-specific code —
safe to import from anywhere in the backend.
"""

from __future__ import annotations

import os

BASE_DIR         = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # backend/
BOOKS_DIR        = os.path.join(BASE_DIR, "books")
FAISS_DIR        = os.path.join(BASE_DIR, "FAISS")
EMBED_CACHE_DIR  = os.path.join(BASE_DIR, "FAISS", "_partial_cache")
FONT_DIR         = os.path.join(BASE_DIR, "assets", "fonts")

COLLECTION_REVIEWS = "book_reviews"
COLLECTION_QUERY_ANALYSES = "query_analyses"  # saved Query Review PDFs + their metadata (see save_analysis_record)
COLLECTION_GROUNDING_CITATIONS = "grounding_citations"  # every URL Google Search grounding retrieved,
                                                        # tagged by admin email + question (see save_grounding_citations)
COLLECTION_USERS   = "book_review_users"
COLLECTION_CATEGORIES = "book_categories"  # Masters > Category (admin-managed list of book categories)


class ReviewField:
    FILE_NAME    = "file_name"
    TITLE        = "title"
    AUTHOR       = "author"
    DATE         = "date"
    COMMENT      = "comment"
    CATEGORY     = "category"   # name from the Category master (optional)
    CHAPTERS     = "chapters"
    EMBEDDED_AT  = "embedded_at"
    CHUNK_COUNT  = "chunk_count"
    FAISS_INDEX  = "faiss_index"
    # DOCX-only — computed right after upload, before embedding (see
    # compute_docx_paragraph_stats in embedder.py). Absent for PDF uploads.
    TOTAL_PARAGRAPHS       = "total_paragraphs"
    AVG_TOKENS_PER_PARA    = "avg_tokens_per_paragraph"
    MAX_TOKENS_IN_PARA     = "max_tokens_in_paragraph"
    MIN_TOKENS_IN_PARA     = "min_tokens_in_paragraph"


EMBEDDING_MODEL   = "models/gemini-embedding-2"
CHUNK_SIZE        = 800
CHUNK_OVERLAP     = 120
RETRIEVAL_K       = 3
# Optional relevance cutoff on top of RETRIEVAL_K — without this, FAISS
# always pads out to exactly k results by pulling in progressively
# less-relevant chunks once the genuinely-relevant ones run out, since
# similarity_search_by_vector has no built-in "good enough" cutoff.
# None (default) = disabled, current behavior unchanged (always exactly k).
# Set to a float to only keep chunks scoring at or below this value —
# this index uses Euclidean/L2 distance (LangChain's FAISS default, no
# distance_strategy was set when building it — see embedder.py), so
# LOWER = MORE similar here, the opposite of cosine similarity. There's
# no universal "correct" threshold — it depends on this embedding model's
# actual score distribution. Start with this unset, run a few real
# queries (the scores are logged — see query_engine.py), see what a
# genuinely relevant chunk actually scores for your data, then set this
# a bit above that.
RETRIEVAL_SCORE_THRESHOLD: float | None = None

# ─── Passage re-ranking (optional second stage after FAISS retrieval) ───────
# When the user picks a reranker in the sidebar's "Rank passages with"
# dropdown, FAISS first pulls a LARGER candidate pool per book, the
# reranker scores each candidate against the question (0-1), and only the
# best "Chunks pulled per Query" (k) per book go to the LLM. With no
# reranker selected none of this applies and retrieval is unchanged.
#
# The pool size and the number sent to the LLM both come from the sidebar:
# "Chunks pulled per Query" (pool, per book) and "Max passages sent to the AI".
# With a ranking method on, all pulled passages are scored and the cap keeps the best.
# Passages are cut to this many characters before being sent to a reranker
# (keeps prompts/requests small; the full text still goes to the answering LLM).
RERANK_PASSAGE_CHARS    = 2500
# Conversation memory: the latest HISTORY_TURNS_IN_FULL turns go back to the AI with the full
# question and answer; older turns (up to HISTORY_MAX_TURNS in all) shrink to one short line each.
HISTORY_TURNS_IN_FULL   = 6
HISTORY_MAX_TURNS       = 20
# Which model does the ranking is NOT configured here: the "Rank passages with" dropdown lists
# the Rank entries admins add in Masters (Model Id like google_genai:..., cohere:..., bge:...).
RERANK_GEMINI_BATCH     = 25   # passages scored per Gemini call
# Cohere reranker: plain REST call (uses the `requests` package already in
# requirements) — only needs an API key from https://dashboard.cohere.com.
COHERE_API_KEY          = os.getenv("COHERE_API_KEY", "")
# BGE reranker: local cross-encoder; needs `pip install sentence-transformers`
# (pulls in torch). Defaults to CPU so it can't compete with the answering
# model for GPU memory; set RERANK_BGE_DEVICE to "cuda" here to use a GPU.
RERANK_BGE_DEVICE       = "cpu"
# Keep BGE from starving the machine (torch otherwise grabs every CPU core and ~2-3 GB RAM):
RERANK_BGE_THREADS      = 2       # CPU threads torch may use
RERANK_BGE_BATCH        = 4         # passages scored at a time
RERANK_BGE_MIN_FREE_MB  = 3000  # refuse to load below this free RAM (0 = no check)

# Every retrieval score gets appended here as a plain text log, one line
# per chunk, on every query — a local file rather than routed through
# storage.py's GCS abstraction, since this is a debug/calibration
# artifact for you to review by hand, not durable production data that
# needs to survive a Cloud Run restart. Local disk is fine for this.
RETRIEVAL_SCORE_LOG_PATH = os.path.join(BASE_DIR, "retrieval_scores.txt")

# Embedding requests/minute your project's Gemini Embedding quota actually
# allows. This is NOT hardcoded to the free tier's 100 RPM — it's set here,
# because the real number depends on your
# project's usage tier (Free/Tier 1/2/3) and isn't published as a static
# table anymore. Check your project's real current number at:
#   https://aistudio.google.com/rate-limit
# (look for "Gemini Embedding" in the model list) and set it below. The
# default below (100) is a conservative free-tier-safe fallback, not a claim
# about what tier you're on.
EMBED_REQUESTS_PER_MINUTE = 100
# Small safety margin below the raw RPM->interval math, so we don't ride
# exactly on the ceiling (bursty timing, concurrent queries sharing the same
# quota, etc. can still tip you over even at the "correct" steady-state rate).
EMBED_RATE_LIMIT_INTERVAL = (60.0 / EMBED_REQUESTS_PER_MINUTE) * 1.05
EMBED_MAX_RETRIES         = 8
EMBED_RETRY_BASE_DELAY    = 20
# How many chunks go into a single embed_documents() call — reduces the
# NUMBER of API requests, not the cost (Gemini bills per token, not per
# request; confirmed directly — combining N chunks into one call costs
# identically to N separate calls). What this actually helps with is
# Requests-Per-Day pressure: 1,883 individual calls for one book is a lot
# of requests against a daily ceiling that doesn't reset intraday, while
# the same book in batches of 20 is ~95 requests instead. Kept
# conservative rather than pushed toward the documented ceiling for
# Gemini's async Batch API (a different, unrelated mechanism) — there's
# no fully authoritative source for the exact max batch size on this
# specific synchronous endpoint, so this stays comfortably below any
# plausible limit rather than risk a "batch too large" failure.
EMBED_BATCH_SIZE = 20
# Google's own docs confirm the Gemini embedding models are limited
# primarily by TOKEN volume per minute, not request count — "unlike
# previous embedding models which were primarily limited by RPM quotas,
# the quota for the Gemini Embedding models limits the number of tokens
# that can be sent per minute". The batch-size reduction above helps
# against request-count-based limits, but on its own it can actually
# WORSEN token throughput per minute (same request-pacing interval now
# lets much heavier, multi-chunk requests through at the same rate) —
# this budget makes the rate limiter aware of actual token volume, not
# just request count. Conservative default since Google AI Studio's
# exact Tier 1 TPM figure for this specific model isn't independently
# confirmed here (only Vertex AI's, a different product/quota system) —
# tune via env var if you have your project's actual dashboard numbers.
EMBED_TOKENS_PER_MINUTE = 150000

# Retry/backoff for the LLM GENERATION calls (RAG/Direct query), separate
# from the embedding retry budget above — kept more modest since a user is
# waiting on this (via the polled job progress banner) rather than a
# background embedding batch. Reuses embedder.py's rate-limit detection
# regexes rather than duplicating them.
QUERY_MAX_RETRIES      = 4
QUERY_RETRY_BASE_DELAY = 15

# For very large documents (1000+ chunks), per-chunk retries can still be
# exhausted by a sustained rate-limit window. Rather than surface that as a
# job failure and make the user manually re-click "Embed" to resume from
# the checkpoint, the job itself retries the whole document a few times
# with a longer cooldown — each attempt resumes from wherever the last one
# left off (see embed_pdf_with_resume in app/core/embedder.py).
EMBED_MAX_RESUME_ATTEMPTS = 5
EMBED_RESUME_COOLDOWN     = 60  # seconds between whole-document resume attempts

AUTH_ERRORS: dict[str, str] = {
    "EMAIL_NOT_FOUND":             "No account found with this email.",
    "INVALID_PASSWORD":            "Incorrect password.",
    "INVALID_EMAIL":               "Invalid email address.",
    "EMAIL_EXISTS":                "An account with this email already exists.",
    "WEAK_PASSWORD":               "Password must be at least 6 characters.",
    "TOO_MANY_ATTEMPTS_TRY_LATER": "Too many attempts. Please try again later.",
    "INVALID_LOGIN_CREDENTIALS":   "Invalid email or password.",
    "USER_DISABLED":               "This account has been disabled.",
}

FIREBASE_WEB_API_KEY = os.getenv("FIREBASE_WEB_API_KEY", "")
JWT_SECRET            = os.getenv("JWT_SECRET", "dev-secret-change-me")
JWT_ALGORITHM          = "HS256"
JWT_EXPIRE_MINUTES     = 60 * 24  # 24h session

# ─── Payments / token-based billing ────────────────────────────────────────────
COLLECTION_MODEL_PRICING = "model_pricing"  # admin-configured, one doc per model_id

RAZORPAY_KEY_ID     = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
# Separate from RAZORPAY_KEY_SECRET on purpose — Razorpay's own docs note
# "The webhook secret does not need to be the Razorpay API key secret."
# Set when creating the webhook in Dashboard → Account & Settings → Webhooks.
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
# Admin pricing (Price field) is entered in US$ per the spec, but Razorpay's
# Orders API is INR-native — most Razorpay accounts don't have USD/
# international-payments approval. This rate converts the USD checkout total
# to INR paise at charge time; it does NOT affect the token-limit formula,
# which stays entirely in USD. Update as needed — this is a static config
# value, not a live FX lookup.
USD_TO_INR_RATE = 88.0

# ─── Single-wallet billing ──────────────────────────────────────────────────
# Every user has ONE US$ balance, independent of model. The chat model,
# the query embedding and the passage reranker are each deducted from it at
# their ACTUAL price (no markup on usage). Service charge and GST are added
# only when topping up: service = amount * SERVICE_CHARGE_PCT/100,
# GST = (amount + service) * GST_PCT/100.
SERVICE_CHARGE_PCT = 10.0
GST_PCT            = 18.0   # charged on (amount + service charge)

# Embed and Rank prices have NO built-in defaults: they come only from the entries
# an admin adds in Masters → Add Model (Model Type: Embed / Rank), exactly like chat
# models. A query that needs a price that hasn't been entered stops with an error.

# ─── File storage backend ──────────────────────────────────────────────────
# "local" (default) — BOOKS_DIR/FAISS_DIR above, unchanged local-disk dev
# workflow. "gcs" — Google Cloud Storage, required for Cloud Run (or any
# stateless/multi-instance deployment): local disk is ephemeral there and
# doesn't survive a redeploy, restart, or scale-out to a second instance.
# See app/core/storage.py for the actual read/write abstraction this drives.
STORAGE_BACKEND = os.getenv("STORAGE_BACKEND", "local")  # Cloud Run sets gcs via --set-env-vars
GCS_BUCKET_NAME = os.getenv("GCS_BUCKET_NAME", "")
# Local scratch space used even in "gcs" mode — FAISS's own read/write API
# only understands local files, so a GCS-backed index still gets
# downloaded here before FAISS can load it, and uploaded from here after
# FAISS builds it. On Cloud Run this is the container's ephemeral disk,
# which is fine as a short-lived cache within one instance's lifetime.
LOCAL_CACHE_DIR = os.path.join(BASE_DIR, "_gcs_cache")




# ── Teacher voice (Gemini TTS, app/core/tts.py) ──────────────────────────────
# The model and its prices come from the Voice (TTS) entry in Masters; these are
# the voice's settings. GOOGLE_API_KEY (in .env) is used for the calls.
TTS_VOICE         = "Charon"      # one of Gemini's prebuilt voices
TTS_STYLE         = (
    "an experienced, warm university lecturer explaining to a class: unhurried and clear, "
    "genuinely interested in the subject, with natural rises and falls in pitch; slightly "
    "stress key terms and results, pause briefly after each equation and before a new idea, "
    "and sound encouraging rather than monotonous"
)
TTS_API_VERSION   = "v1beta"      # the TTS models are served on v1beta
TTS_PARALLEL      = 1             # parts recorded at the same time (preview models have low per-minute limits)
TTS_RETRIES       = 6             # attempts per part on rate limits / server errors (waits 20, 40, 60, 80, 90 s)
TTS_CHUNK_CHARS   = 2500          # text per request, ≈ 3 minutes of speech
