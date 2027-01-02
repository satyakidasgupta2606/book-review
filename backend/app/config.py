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
COLLECTION_CATEGORIES = "book_categories"  # Masters > Subject (shown as Subject; each has a stream_id)
# Masters > Board/University, Stream, Degree: simple admin-managed lists of names
# (core/list_masters.py). The key is the URL part: /masters/<key>.
# book_field: the ReviewField where a book keeps the chosen entry's NAME (Add Book, Book Details).
LIST_MASTERS = {
    "boards":  {"label": "Board/University", "collection": "master_boards",  "book_field": "board"},
    "streams": {"label": "Stream",           "collection": "master_streams", "book_field": "stream"},
    "degrees": {"label": "Degree",           "collection": "master_degrees", "book_field": "degree"},
}
LIST_MASTER_NAME_MAX = 80
# Student menu (core/students.py): one doc per student. Board/University, Degree and Stream hold
# Masters NAMES (like books); a Roll No is unique within the same Board/University + Degree + Stream.
COLLECTION_STUDENTS = "students"
STUDENT_NAME_MAX    = 80
STUDENT_ADDRESS_MAX = 300
STUDENT_STATE_MAX   = 60
STUDENT_ROLL_MAX    = 30
STUDENT_PIN_DIGITS  = 6            # Indian PIN code
STUDENT_MOBILE_DIGITS = 10         # Indian mobile number (a leading +91 / 0 is dropped)
STUDENT_SEARCH_LIMIT  = 500        # most rows one search / Show All returns
COLLECTION_CLASSROOM_SESSIONS = "classroom_sessions"  # one doc per live class: settings + running AI usage totals
COLLECTION_THINKING_LEVELS = "model_thinking_levels"  # Masters > Thinking Levels: which levels each model allows
COLLECTION_CLASSROOM_ANSWERS  = "classroom_answers"   # one doc per AI-answered question: tokens + cost (see classroom.py)
# ══ Classroom ═════════════════════════════════════════════════════════════════
# Everything below tunes live classes (app/core/classroom.py, app/core/lecture_index.py).
# Sizes are in characters (≈4 characters per token). Restart the backend after changing.

# ── Class limits ──
MAX_STUDENTS            = 200       # students who can join one class
MAX_QUESTION_CHARS      = 600       # longest question a student can type
MAX_PENDING_PER_STUDENT = 3         # unanswered questions one student may have waiting
IDLE_EXPIRY_SECONDS     = 8 * 3600  # forget classes nobody has touched for 8 hours

# ── How much material each round sends ──
# What each round sends. Three ways:
#   "relevant" — search by meaning: the best book passages + the relevant lecture pieces + what was being
#                said when the question was asked (the limits below);
#   "full"     — everything saved, no search: book material up to FULL_BOOK_CHARS and the lecture up to
#                FULL_LECTURE_CHARS (longer material is cut);
#   "auto"     — "full" when the class's book material + lecture together are at most
#                CLASS_SEND_ALL_UNDER_CHARS (cheap, and nothing can be missed), otherwise "relevant".
# New classes start with CLASSROOM_MATERIAL_DEFAULT; the teacher can override it under "Advanced".
CLASSROOM_MATERIAL_DEFAULT = "auto"
CLASS_SEND_ALL_UNDER_CHARS = 25_000
FULL_BOOK_CHARS       = 60_000      # full-material mode: book material sent per round (the rest is cut)
FULL_LECTURE_CHARS    = 40_000      # full-material mode: lecture text sent per round (the rest is cut)
BOOK_CONTEXT_CHARS    = 12_000      # relevant mode: book passages sent per round
CLASS_LECTURE_HITS_CHARS = 6_000    # relevant mode, embedded lecture: lecture pieces found by meaning
LECTURE_CONTEXT_CHARS = 12_000      # cap on the "what was being said" excerpts together
# "What was being said when the question was asked": lecture text before / after that moment.
#   Lecture embedded     → shorter window (other parts are found by meaning):
NOW_BEFORE_CHARS      = 1_500
NOW_AFTER_CHARS       = 400
#   Lecture not embedded → longer window (the only lecture context there is):
LECTURE_BEFORE_CHARS  = 3_000
LECTURE_AFTER_CHARS   = 800
RECENT_QA_IN_PROMPT   = 3           # earlier questions + answers of this class shown for continuity

# ── Finding material (relevant mode) ──
#   • the book's FAISS index is searched with each question, limited to the lesson's chapter
#     (or, for a normal saved query, to the passages its answer was written from);
#   • the lecture is searched by meaning once the teacher has clicked "🧩 Embed lecture";
#   • the hits are ranked with the side panel's "Rank passages with" model chosen when the class starts.
CLASS_BOOK_HITS_PER_QUESTION    = 6   # book passages fetched per question (before ranking)
CLASS_LECTURE_HITS_PER_QUESTION = 3   # lecture pieces fetched per question (before ranking)
BOOK_CHUNK_CHARS      = 1_200       # fallback word matching: piece size the saved material is cut into
# How a book chunk is recognised as one of the passages a saved query's answer was written from:
# its first N characters (spacing ignored) must appear in the saved material. This only identifies
# chunks; it doesn't change how much is sent. Don't change unless two different chunks in a book start
# with the same long text (then raise it); below ~80, chunks that share an opening heading can be confused.
CLASS_MATCH_PREFIX_CHARS = 160

# ── 🧩 Embed lecture: chunk-size slider ──
# A lecture is spoken prose (~850 characters per minute of audio), so 1,000 characters ≈ one minute
# ≈ one explanation step: small enough that a question matches one idea, big enough to keep a
# derivation step together.
LECTURE_CHUNK_DEFAULT = 1000
LECTURE_CHUNK_MIN     = 300
LECTURE_CHUNK_MAX     = 3000
LECTURE_CHUNK_STEP    = 100
LECTURE_CHUNK_OVERLAP = 0.15        # overlap between lecture chunks, as a share of the chunk size
LECTURE_SPEECH_CHARS_PER_MINUTE = 850   # speaking rate used to show a chunk as seconds of speech
EST_CHARS_PER_TOKEN   = 4           # rough characters per token, for cost estimates shown before a run

# ── AI calls ──
MAX_QUESTIONS_PER_CALL = 8          # bigger rounds are split into several calls
ANSWER_MAX_TOKENS      = 1_500      # output allowance per question in a call
CALL_MAX_TOKENS        = 8_000      # output cap for one call

# ── 📝 Exam in a class (core/exam.py): the teacher runs a saved question set (❓ Question) ──
EXAM_PREP_MAX_TOKENS    = 8_000     # output cap for turning a saved question set into exam questions
#                                     (one call for the multiple-choice part, one for the descriptive part;
#                                      the model's Max Token in Masters still applies)
EXAM_GRADE_MAX_TOKENS   = 3_000     # output cap for marking one student's descriptive answers
EXAM_GRADE_CONCURRENCY  = 4         # students marked at the same time
EXAM_MAX_ANSWER_CHARS   = 3_000     # longest descriptive answer a student can send
EXAM_MCQ_OPTIONS        = 4         # options per multiple-choice question
# ── 🧑‍🏫 Board: formulas and section summaries shown in time with a lecture (core/board.py) ──
BOARD_SECTION_CHARS     = 12_000    # the lecture is sent to the AI in pieces of about this size
BOARD_MAX_TOKENS        = 6_000     # output cap per piece (the model's Max Token in Masters still applies)
BOARD_CONCURRENCY       = 4         # pieces worked on at the same time
BOARD_MAX_CUES          = 200       # most items one lecture's board can hold
BOARD_LATEX_MAX         = 600       # longest formula (characters of LaTeX)
BOARD_POINTS_MAX        = 6         # bullet points per summary
BOARD_TEXT_MAX          = 200       # longest title or bullet point
BOARD_ANCHOR_MIN_WORDS  = 4         # shortest phrase used to find where an item belongs in the lecture
# 🎬 Lecture video (core/lecture_video.py): the board written in chalk with the teacher's voice
LECTURE_VIDEO_WIDTH     = 1280
LECTURE_VIDEO_HEIGHT    = 720
LECTURE_VIDEO_FPS       = 10        # frames a second while the chalk writes (a still board is one frame)
LECTURE_VIDEO_CRF       = 23        # H.264 quality: lower = better and bigger
LECTURE_VIDEO_WRITE_SECONDS_PER_CHAR = 0.06   # chalk speed (as in the class's animated teacher)
LECTURE_VIDEO_WRITE_MIN_SECONDS      = 1.5
LECTURE_VIDEO_WRITE_MAX_SECONDS      = 9
BOARD_DERIVATION_STEPS_MAX = 12     # lines of one step-by-step derivation (each appears when the voice reaches it)
BOARD_VIDEOS_PER_PART   = 2         # 📺 YouTube videos the AI may suggest per piece of lecture
BOARD_VIDEOS_MAX        = 6         # most videos on one lecture's board
# YouTube Data API v3 (core/youtube.py): a free key from Google Cloud → APIs & Services → enable
# "YouTube Data API v3" → Credentials → API key. Each search uses 100 of the 10,000 daily units.
YOUTUBE_API_KEY         = os.getenv("YOUTUBE_API_KEY", "")
YOUTUBE_RESULTS         = 8         # results looked at per search
YOUTUBE_MIN_SECONDS     = 90        # videos shorter than this are skipped (Shorts, trailers)
YOUTUBE_MAX_SECONDS     = 20 * 60   # videos longer than this are skipped (whole lectures)
YOUTUBE_SAFE_SEARCH     = "strict"
YOUTUBE_LANGUAGE        = "en"      # preferred language of results
YOUTUBE_TIMEOUT_SECONDS = 10
EXAM_INVITE_MAX         = 1_000     # most students one exam emails its link to
EXAM_EMAIL_CONCURRENCY  = 4         # emails sent at the same time


class ReviewField:
    FILE_NAME    = "file_name"
    TITLE        = "title"
    AUTHOR       = "author"
    DATE         = "date"
    COMMENT      = "comment"
    CATEGORY     = "category"   # the book's Subject: a name from Masters > Subject (optional)
    BOARD        = "board"      # name from Masters > Board/University (optional)
    DEGREE       = "degree"     # name from Masters > Degree (optional)
    STREAM       = "stream"     # name from Masters > Stream (optional); the Subject must belong to it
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
    # 🖨️ Read pages result (see core/page_reader.py): {"status": "cleaned" | "not_required" |
    # "partial", "pages_cleaned", "pages_failed", "model_id", "model_name", "characters", "updated_at"}
    CLEANING               = "cleaning"


EMBEDDING_MODEL   = "models/gemini-embedding-2"
CHUNK_SIZE        = 800
CHUNK_OVERLAP     = 120
# Add Book's "Fixed chunk size" sliders. 6,000 characters ≈ 1,500 tokens, well inside the
# embedding model's per-text input limit; a batch of EMBED_BATCH_SIZE such chunks is ≈ 30,000 tokens.
BOOK_CHUNK_SIZE_MIN   = 50
BOOK_CHUNK_SIZE_MAX   = 6000
BOOK_CHUNK_SIZE_STEP  = 50
BOOK_CHUNK_OVERLAP_MAX_SHARE = 0.5   # overlap may be at most this share of the chunk size

# ── Model types (Masters → Add Model) ──
# Saved answers on the Ask page: "query" (Saved Queries) or "questions" (Saved Questions).
SAVED_ANALYSIS_KINDS = ("query", "questions")
MODEL_TYPES = ("model", "embed", "rank", "tts", "read_pages")
MODEL_TYPE_LABELS = {"model": "Model", "embed": "Embed", "rank": "Rank", "tts": "Voice (TTS)",
                     "read_pages": "Read Pages"}   # names shown in messages
REASONING_MODEL_TYPES = ("model", "read_pages")   # types that have "Reasoning Model" and Thinking Levels
READ_PAGES_MODEL_PREFIXES = ("google_genai:", "openai:")   # providers whose models read images

# ── Reading pages with a model (core/page_reader.py, 🖨️ Read pages in Add Book) ──
# Step 1, the free check: a PDF page is marked "needs reading" when any of these holds.
READ_PAGES_IMAGE_COVER_SHARE = 0.5   # pictures cover at least this share of the page (scans)
READ_PAGES_ANNOT_SUBTYPES = ("/Ink", "/FreeText", "/Stamp")   # pen ink, typed notes, stamps added on top
READ_PAGES_MIN_LETTERS   = 80        # fewer letters than this…
READ_PAGES_MIN_SHAPES    = 20        # …with pictures or at least this many drawn shapes (handwriting, outlined text)
READ_PAGES_MIN_LETTER_SHARE = 0.6    # below this share of letters among the characters: garbled text
READ_PAGES_GARBLE_MIN_CHARS = 40     # the letter-share test needs at least this many characters
READ_PAGES_VOWELLESS_SHARE  = 0.35   # above this share of Latin "words" without vowels: an old Hindi font (Kruti Dev)
READ_PAGES_VOWELLESS_MIN_WORDS = 20
# Step 2, reading the marked pages.
READ_PAGES_DPI          = 150
READ_PAGES_CONCURRENCY  = 8          # pages read at once
READ_PAGES_TRIES        = 2          # tries per page for an ordinary failure
READ_PAGES_RATE_LIMIT_RETRIES = 6    # extra waits when the provider is busy
READ_PAGES_RATE_LIMIT_WAIT_S  = (15, 60)   # min and max wait between those tries, in seconds
READ_PAGES_MAX_OUTPUT_TOKENS  = 8192
# Cost estimate shown before reading (the charge is the real token count): an A4/Letter page at
# 150 dpi is about 1,500 image tokens plus the instructions; a dense page about 1,000 tokens out.
READ_PAGES_EST_INPUT_TOKENS_PER_PAGE  = 1900
READ_PAGES_EST_OUTPUT_TOKENS_PER_PAGE = 1000
# Where the reading's progress, result and cleaned PDF are kept (storage keys; not under books/,
# which lists the books themselves).
READ_PAGES_STORAGE_PREFIX = "cleaned"
# The cleaned PDF's text pages. Fonts under FONT_DIR, tried in order; fpdf2's core Helvetica
# (Latin only) when none is there. Add NotoSansDevanagari-Regular.ttf for Hindi.
CLEANED_PDF_FONTS = ("NotoSans-Regular.ttf", "NotoSansDevanagari-Regular.ttf", "CustomFont.ttf")
CLEANED_PDF_FONT_SIZE_PT = 10

# ── Back matter removed from book text before chunking (embedder.strip_back_matter) ──
# Reference lists and the back-of-book index match search queries poorly ("Smith AB… Clin Orthop
# 2003;…" or "Patella, 12, 45–48") and crowd real passages out of the results.
STRIP_REFERENCES = True
STRIP_INDEX      = True
# A heading line made of one of these words alone is removed along with the list under it.
REFERENCE_HEADINGS = ("references", "bibliography", "literature", "literature cited", "works cited",
                      "further reading", "suggested reading", "selected references", "selected reading")
REFERENCE_ENTRY_MAX_LINES = 6       # a numbered citation runs at most this many lines
# The back-of-book index = the closing stretch of the text where, in every window of
# INDEX_WINDOW_LINES non-blank lines, at least INDEX_PAGE_NUMBER_SHARE end in a page number
# ("Patella, 12, 45–48"). Searched only in the last INDEX_SEARCH_LAST_SHARE of the text, and removed
# only when it is at least INDEX_MIN_LINES lines long.
INDEX_SEARCH_LAST_SHARE = 0.2
INDEX_WINDOW_LINES      = 40
INDEX_PAGE_NUMBER_SHARE = 0.5
INDEX_MIN_LINES         = 80
RETRIEVAL_K       = 3
# Search type (sidebar "Search"): "similarity" = the chunks closest to the question;
# "mmr" = Maximal Marginal Relevance: chunks close to the question but unlike each other, picked
# from a wider pool. Variety (0–100 %) is MMR's lambda_mult = 1 - variety/100 (50 % = 0.5).
# Chapters can be chosen for up to this many books in one question (Ask LLM, one chapter per book).
MAX_CHAPTER_BOOKS       = 3
RETRIEVAL_SEARCH_TYPES  = ("similarity", "mmr")
RETRIEVAL_SEARCH_DEFAULT = "similarity"
MMR_VARIETY_DEFAULT_PCT = 50
# MMR's wider pool per book: max(N, min(MAX, max(MIN, N × MULTIPLIER))), N = chunks pulled per book.
MMR_FETCH_MULTIPLIER    = 4
MMR_FETCH_MIN_COUNT     = 20
MMR_FETCH_MAX_COUNT     = 400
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
# the Rank entries admins add in Masters (Model Id like google_genai:... or cohere:...).
RERANK_GEMINI_BATCH     = 25   # passages scored per Gemini call
# Cohere reranker: plain REST call (uses the `requests` package already in
# requirements) — only needs an API key from https://dashboard.cohere.com.
COHERE_API_KEY          = os.getenv("COHERE_API_KEY", "")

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

# ─── Email (exam links to students; core/mailer.py) — any SMTP service: Gmail with an app
# password, AWS SES SMTP, Brevo, Zoho… Port 587 = STARTTLS, 465 = SSL. Cloud Run blocks port 25.
SMTP_HOST     = os.getenv("SMTP_HOST", "")
SMTP_PORT     = int(os.getenv("SMTP_PORT", "587") or 587)
SMTP_USER     = os.getenv("SMTP_USER", "")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_FROM     = os.getenv("SMTP_FROM", "")          # e.g. "Book Review <noreply@yourdomain.com>"; default SMTP_USER
SMTP_TIMEOUT_SECONDS = 20
# The frontend's address, for links in emails (e.g. https://book-review.amplify.app). When unset, the
# address the teacher's browser is on is used, if it is one of CORS_ORIGINS.
FRONTEND_BASE_URL = os.getenv("FRONTEND_BASE_URL", "").rstrip("/")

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


# ── Thinking ("reasoning") levels per kind of AI call ────────────────────────
# Gemini 3.x models think before answering, and thinking tokens are billed as OUTPUT — often
# more than the answer itself. Calls that don't need deep reasoning are set lower here.
# Values: "minimal" | "low" | "medium" | "high", or None to leave the model's default.
# Masters > Thinking Levels decides which levels each model allows: a model with no entry there
# gets no thinking setting at all (model default), and a level the model doesn't allow is moved
# to the nearest one it does. Gemini 2.5 models get a matching thinking budget instead;
# OpenAI / Anthropic models get reasoning_effort. "auto" in the dropdowns means these values.
THINKING_LEVELS = {
    "lesson":    "low",   # writing one part of a whole-chapter lesson from its book text
    "classroom": "low",   # answering students' questions from the lecture + book passages
    "rerank":    "low",   # Gemini scoring passages for relevance
    "rewrite":   "low",   # turning a follow-up question into a standalone search query
    "query":     None,    # normal Query Reviews answers — model default
    "read_pages": "low",  # 🖨️ Read pages, when no level is chosen in Add Book (copying a page out)
}
