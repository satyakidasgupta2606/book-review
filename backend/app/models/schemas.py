from __future__ import annotations

from pydantic import BaseModel


class SignupRequest(BaseModel):
    email: str
    password: str
    first_name: str
    last_name: str
    state: str
    city: str
    pin: str


class UpdateProfileRequest(BaseModel):
    first_name: str
    last_name: str
    state: str
    city: str
    pin: str
    gender: str = ""  # optional — free-text-ish but frontend offers a fixed
                      # select (Male/Female/Other/Prefer not to say)
    # No email/password here on purpose — email is tied to Firebase Auth
    # identity (changing it would break login), and password changes go
    # through Firebase's own reset flow, not this app's profile form.


class ProfileResponse(BaseModel):
    email: str
    first_name: str
    last_name: str
    state: str
    city: str
    pin: str
    gender: str = ""


class LoginRequest(BaseModel):
    email: str
    password: str


class AuthResponse(BaseModel):
    token: str
    email: str
    display_name: str
    admin: str  # "Y" or "N"


class BookSummary(BaseModel):
    file_name: str
    title: str | None = None
    author: str | None = None
    date: str | None = None
    comment: str | None = None
    category: str | None = None   # the Subject
    board: str | None = None
    degree: str | None = None
    stream: str | None = None
    # Manually-entered chapter names + resolved positions (see
    # embedder.resolve_chapter_boundaries) — Part 1 of the "AI teacher"
    # chapter feature. None/empty if no chapters were defined for this book.
    chapters: list[dict] | None = None
    chunk_count: int | None = None
    embedded_at: str | None = None
    is_embedded: bool
    # DOCX-only — see ReviewField.TOTAL_PARAGRAPHS etc. and
    # embedder.compute_docx_paragraph_stats(). None for PDF uploads.
    total_paragraphs: int | None = None
    avg_tokens_per_paragraph: float | None = None
    max_tokens_in_paragraph: int | None = None
    min_tokens_in_paragraph: int | None = None
    # 🖨️ Read pages result — see ReviewField.CLEANING. None if never run.
    cleaning: dict | None = None


class BookSearchResponse(BaseModel):
    items: list[BookSummary]
    total: int
    page: int
    page_size: int
    total_pages: int


class UpdateBookRequest(BaseModel):
    title: str | None = None
    author: str | None = None
    date: str | None = None
    comment: str | None = None
    category: str | None = None   # the Subject: "" clears it; must exist in Masters > Subject
    board: str | None = None      # "" clears it; must exist in Masters > Board/University
    degree: str | None = None     # "" clears it; must exist in Masters > Degree
    stream: str | None = None     # "" clears it; must exist in Masters > Stream (the Subject must be in it)


class CategoryRequest(BaseModel):      # Masters > Subject
    name: str
    stream_id: str | None = None        # required: the Stream (Masters > Stream) the subject belongs to


class CategoryItem(BaseModel):         # a Subject
    id: str
    name: str
    stream_id: str | None = None        # None for a subject saved before subjects had streams
    book_count: int = 0


class EmbedRequest(BaseModel):
    force: bool = False
    file_names: list[str] | None = None  # None = embed all pending


class UpdateChaptersRequest(BaseModel):
    chapters: list[str]  # empty list = clear all chapters for this book


class HistoryTurn(BaseModel):
    """One earlier turn of the Query Reviews conversation (the user's question and the AI's answer)."""
    question: str
    answer: str = ""


class RagQueryRequest(BaseModel):
    history: list[HistoryTurn] | None = None   # earlier turns, oldest first; None/empty = no memory
    question: str
    books: list[str]          # file names to search; empty/None = all indexed
    model: str
    k: int | None = None      # overrides RETRIEVAL_K for this query — the
                              # Sidebar's "Chunks pulled" slider (4-200);
                              # None/omitted falls back to the config default
    max_tokens: int | None = None  # the Sidebar's "Max Token" slider
                              # (1,000-20,000) — can only ever LOWER the
                              # effective per-call cap below the model's
                              # admin-configured Max Token, never raise it;
                              # None/omitted falls back to the admin's setting
    chapter: str | None = None     # Part 3 of the "AI teacher" chapter
                              # feature — the Query Review chapter dropdown.
                              # None/omitted = today's exact behavior,
                              # unscoped. A chapter name filters retrieval
                              # to that chapter's tagged chunks first, then
                              # ranks by similarity within that subset.
    max_passages: int | None = None  # "Max passages sent to the AI" slider (total across books,
                              # k..3x200; None = no cap).
    chapters: dict[str, str] | None = None  # a chapter per book {file_name: chapter}, for up to
    #                                         MAX_CHAPTER_BOOKS books; overrides `chapter` when given
    search_type: str = "similarity"  # sidebar "Search": "similarity" | "mmr" (RETRIEVAL_SEARCH_TYPES)
    variety_pct: int = 50            # sidebar "Variety" (MMR only), 0–100: lambda_mult = 1 - variety/100
    rerank_model: str | None = None  # "Rank passages with" dropdown:
                              # none | gemini | cohere.
                              # None/omitted = similarity order only.
    whole_chapter: bool = False      # "Whole chapter lesson": teach every section of
                              # the selected chapter in book order, one AI call per
                              # section (see app/core/chapter_lesson.py). Needs
                              # chapter + exactly one book; k / ranking are unused.
    lesson_minutes: int = 30         # target lecture length at ~140 spoken words/min (5-120)
    include_exercises: bool = False  # whole_chapter only: also teach Exercises /
                              # Self-Examination sections (left out by default)
    thinking: str = "auto"    # Sidebar "Thinking level" for the answer / lesson parts:
                              # "auto" = config.THINKING_LEVELS per task, "default" = model's own,
                              # or "minimal" | "low" | "medium" | "high" (Gemini only)
    use_google_search: bool = False  # Part 4 — external sourcing via
                              # Gemini's native Google Search grounding.
                              # Only takes effect when chapter is also set
                              # AND the selected model is Gemini — silently
                              # ignored otherwise. Costs real money billed
                              # SEPARATELY from tokens by Google, not
                              # tracked by this app's credit system — see
                              # the response's external_sources_used flag,
                              # which tells the truth about whether
                              # grounding actually applied to this call.


class JobStatusResponse(BaseModel):
    id: str
    status: str
    progress: dict
    result: object | None = None
    error: str | None = None


# ─── Payments / token-based billing ────────────────────────────────────────────

class PricingScheduleEntry(BaseModel):
    input_price_usd: float   # admin's cost basis, USD per input_token_limit input tokens
    input_token_limit: int   # e.g. 1_000_000
    output_price_usd: float  # admin's cost basis, USD per output_token_limit output tokens
    output_token_limit: int  # e.g. 1_000_000
    effective_date: str      # ISO date "YYYY-MM-DD" — the entry with the LATEST effective_date
                              # that is <= today is the one currently in effect (see
                              # _resolve_current_pricing_entry in firebase_client.py). Providers
                              # routinely announce future rate changes ahead of time (e.g. "$0.75
                              # through Dec 31, $1.50 starting Jan 1") — this lets an admin line
                              # those up in advance instead of having to manually flip the price
                              # at midnight on the change date.


class ModelPricingRequest(BaseModel):
    model_id: str          # technical identifier passed to init_chat_model(), e.g. "provider:model-name"
    create: bool = False   # Add Model: refuse if this Model Id + Model Type already exists (Update sends False)
    display_name: str = "" # friendly label shown in dropdowns — falls back to model_id if blank
    model_type: str = "model"  # "model" (chat LLM, selectable in the sidebar) | "embed" | "rank" | "tts" (teacher voice)
    #                            | "read_pages" (reads scanned/handwritten PDF pages — see core/page_reader.py).
                           # Embed/Rank entries exist only to carry a price shown and charged on the
                           # Payment page; they are never offered as a chat model.
    gst_pct: float = 0.0     # retired: GST and service charge are now global top-up settings
    profit_pct: float = 0.0  # (config.GST_PCT / SERVICE_CHARGE_PCT); kept so old Firestore docs still load
    max_tokens: int = 2048  # passed to init_chat_model() as the model's default max_tokens;
                            # also used as the ceiling in min(max_tokens, remaining_balance) per call.
                            # No longer collected on Add/Update Model — admins no longer set this per
                            # model; 2048 (the same value already used elsewhere as the last-resort
                            # fallback) is now the universal default for every model.
    billing: str = "token"  # Rank entries only: "token" (e.g. Gemini grading) or "search" (e.g. Cohere
                            # Rerank, priced per search: the Input price is the cost of
                            # `input_token_limit` searches). Always "token" for the other types.
    reasoning: bool | None = None  # Model and Read Pages types: does it think before answering? Set on Add/Update Model.
                                   # None (old entries) = not set → LangChain's model profile decides.
                                   # False → no thinking setting, no reasoning summary, Thinking dropdowns off.
    pricing_schedule: list[PricingScheduleEntry]
    # One or more dated pricing entries — replaces the old single flat
    # input_price_usd/input_token_limit/output_price_usd/output_token_limit
    # fields. At least one entry must be effective today or earlier (so the
    # model always has a currently-resolvable price); additional entries
    # dated in the future represent an announced upcoming rate change and
    # must be at least 2 days out (enforced server-side in /pricing).


class ModelPricing(ModelPricingRequest):
    # Resolved from pricing_schedule server-side (see
    # _resolve_current_pricing_entry) — whichever entry is currently in
    # effect, exposed as flat fields so every OTHER part of the app
    # (compute_remaining_credit, compute_token_limits, token_tracker.py,
    # the checkout/verify flow, PaymentPage's pricing display) keeps
    # reading a simple current price without needing to know the schedule
    # exists at all. Defaults only matter if resolution somehow finds
    # nothing effective, which validation is meant to prevent.
    input_price_usd: float = 0.0
    input_token_limit: int = 0
    output_price_usd: float = 0.0
    output_token_limit: int = 0


class CheckoutRequest(BaseModel):
    amount_usd: float   # US$ added to the balance, BEFORE service charge and GST
                        # (no model: one balance covers every model, embedding and reranker)


class CheckoutResponse(BaseModel):
    order_id: str
    amount_paise: int      # Razorpay Checkout expects the INR amount in paise
    currency: str          # always "INR" — see USD_TO_INR_RATE note in config.py
    key_id: str             # Razorpay's public key, safe to expose client-side
    amount_usd: float
    service_charge_pct: float
    service_charge_usd: float
    gst_pct: float
    gst_amount_usd: float
    total_usd: float
    total_inr: float            # what Razorpay actually charges: total_usd x rate
    usd_to_inr_rate: float


class VerifyPaymentRequest(BaseModel):
    order_id: str
    payment_id: str
    signature: str



class PaymentRecord(BaseModel):
    id: str | None = None
    migrated_to_wallet: bool = False   # paid before the single wallet; unspent credit was moved into it
    amount_paid_usd: float
    service_charge_pct: float = 0.0
    service_charge_usd: float = 0.0
    gst_pct: float
    gst_amount_usd: float
    total_charged_usd: float
    amount_paid_inr: float = 0.0        # top-ups since the move to rupees record these; older
    service_charge_inr: float = 0.0     # payments only have the US$ fields above, which the
    gst_amount_inr: float = 0.0         # page converts at the current rate for display
    total_charged_inr: float = 0.0
    created_at: str
    status: str = "credited"  # "credited" for wallet top-ups; "closed" for payments from before the wallet


class WalletBalance(BaseModel):
    balance_usd: float
    balance_inr: float
    usd_to_inr_rate: float
    has_balance: bool


class CatalogRow(BaseModel):
    type: str            # "model" | "embed" | "rank" | "tts" | "read_pages"
    name: str
    price_text: str
    free: bool = False
    choosable: str
    model_id: str | None = None     # model rows only — lets the page mark the selected one
    rerank_key: str | None = None   # rank rows only — matches the sidebar's "Rank passages with"


class BillingCatalog(BaseModel):
    rows: list[CatalogRow]
    service_charge_pct: float
    gst_pct: float
    usd_to_inr_rate: float


class RemainingCredit(BaseModel):
    model_id: str
    payment_id: str | None = None   # None if there's no active payment at all yet
    remaining_credit_usd: float
    has_active_payment: bool
    is_free_grant: bool = False  # True if the active payment is a free-token grant
                                  # rather than a real payment — determines whether the
                                  # UI shows "Remaining Free Credit" or "Remaining Paid Credit"
