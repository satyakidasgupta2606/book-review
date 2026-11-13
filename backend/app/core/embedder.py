"""
BookReview API — app/core/embedder.py
────────────────────────────────────────
Ported from the Streamlit app's source/embedder.py. Functionally identical —
PDF text extraction, LLM-based title/author/date extraction, chunking,
rate-limited + resumable embedding, FAISS index management — with every
Streamlit-specific call (st.cache_resource, st.session_state) removed and
replaced with plain Python caching (functools.lru_cache, module-level dicts).
"""

from __future__ import annotations

import logging
import os
import pickle
import random
import re
import shutil
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable, Generator, TypeVar

from langchain_community.vectorstores import FAISS
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from app.config import (
    CHUNK_OVERLAP,
    CHUNK_SIZE,
    EMBED_BATCH_SIZE,
    EMBED_CACHE_DIR,
    EMBED_MAX_RESUME_ATTEMPTS,
    EMBED_MAX_RETRIES,
    EMBED_RATE_LIMIT_INTERVAL,
    EMBED_RESUME_COOLDOWN,
    EMBED_RETRY_BASE_DELAY,
    EMBED_TOKENS_PER_MINUTE,
    EMBEDDING_MODEL,
    ReviewField,
)
from app.core import storage
from app.core.firebase_client import delete_review_meta, get_review_meta, save_review_meta

logger = logging.getLogger(__name__)

_T = TypeVar("_T")
ProgressCallback = Callable[[str, int, int], None]

_DATE_PATTERNS = [
    r"\b(\d{1,2}[\s\-/](?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|"
    r"May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)[\s\-/]\d{2,4})\b",
    r"\b((?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)\s+\d{1,2},?\s+\d{2,4})\b",
    r"\b(\d{4}-\d{2}-\d{2})\b",
    r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b",
]


def _make_embeddings(task_type: str) -> GoogleGenerativeAIEmbeddings:
    api_key = os.getenv("GOOGLE_API_KEY", "")
    if not api_key:
        raise ValueError("GOOGLE_API_KEY not set in environment.")
    return GoogleGenerativeAIEmbeddings(model=EMBEDDING_MODEL, task_type=task_type, google_api_key=api_key)


@lru_cache(maxsize=1)
def _get_doc_embeddings() -> GoogleGenerativeAIEmbeddings:
    return _make_embeddings("retrieval_document")


@lru_cache(maxsize=1)
def get_query_embeddings() -> GoogleGenerativeAIEmbeddings:
    return _make_embeddings("retrieval_query")


# ─── Shared rate limiter (indexing + querying) ─────────────────────────────────
_RESOURCE_EXHAUSTED_RE = re.compile(
    r"RESOURCE_EXHAUSTED|\b429\b|\bquota\b|rate.?limit",
    re.IGNORECASE,
)
_RETRY_DELAY_RE        = re.compile(r"retry in ([\d.]+)\s*s", re.IGNORECASE)


class _RateLimiter:
    """
    Paces embedding requests by BOTH a fixed minimum interval between
    requests (the original behavior — a floor against pure RPM pressure)
    AND actual token volume within a trailing 60-second window.

    Google's own docs confirm the Gemini embedding models are limited
    primarily by TOKEN volume per minute, not request count. The
    original version of this limiter only paced by request interval,
    with zero awareness of how many tokens each request actually
    carried — which meant EMBED_BATCH_SIZE's batching (fewer, larger
    requests) could genuinely INCREASE token throughput per minute even
    while reducing request count, since the same per-request pacing
    interval let much heavier requests through at the same rate. This
    version re-checks in a loop rather than computing one precise wait
    up front, so it correctly handles multiple large entries clustered
    together in the window, not just a single oldest one.
    """
    def __init__(self, min_interval: float, tokens_per_minute: int):
        self._min_interval = min_interval
        self._tokens_per_minute = tokens_per_minute
        self._lock = threading.Lock()
        self._next_allowed = 0.0
        self._token_log: list[tuple[float, int]] = []  # (timestamp, token_count) within the trailing 60s

    def wait_for_slot(self, estimated_tokens: int = 0) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                cutoff = now - 60.0
                self._token_log = [(t, n) for t, n in self._token_log if t > cutoff]
                current_total = sum(n for _, n in self._token_log)

                over_token_budget = current_total + estimated_tokens > self._tokens_per_minute
                interval_wait = max(0.0, self._next_allowed - now)

                if not over_token_budget and interval_wait <= 0:
                    self._next_allowed = max(now, self._next_allowed) + self._min_interval
                    self._token_log.append((now, estimated_tokens))
                    return

                if over_token_budget:
                    # Wait until the oldest entry ages out of the 60s
                    # window, then re-check — a fresh entry might STILL
                    # leave us over budget if several large requests are
                    # clustered together, hence the loop rather than a
                    # single computed wait.
                    oldest_ts = self._token_log[0][0] if self._token_log else now
                    wait = max(0.1, (oldest_ts + 60.0) - now)
                else:
                    wait = interval_wait
            time.sleep(wait)

    def push_cooldown(self, seconds: float) -> None:
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + seconds)


_embed_rate_limiter = _RateLimiter(EMBED_RATE_LIMIT_INTERVAL, EMBED_TOKENS_PER_MINUTE)


def _is_rate_limit_error(ex: Exception) -> bool:
    return bool(_RESOURCE_EXHAUSTED_RE.search(str(ex)))


def _parse_retry_delay(ex: Exception) -> float | None:
    m = _RETRY_DELAY_RE.search(str(ex))
    return float(m.group(1)) if m else None


def _call_embed_with_retry(fn: Callable[[], _T], estimated_tokens: int = 0) -> _T:
    for attempt in range(EMBED_MAX_RETRIES + 1):
        _embed_rate_limiter.wait_for_slot(estimated_tokens)
        try:
            return fn()
        except Exception as ex:
            if not _is_rate_limit_error(ex) or attempt == EMBED_MAX_RETRIES:
                raise
            delay = _parse_retry_delay(ex) or EMBED_RETRY_BASE_DELAY * (2 ** attempt)
            delay = min(delay + 3 + random.uniform(0, 3), 120)
            # The full exception text — not just "rate-limited" — since
            # Google's 429 responses typically name the EXACT quota
            # metric that was exceeded (e.g. a specific RPM/TPM/RPD
            # identifier). Without this, there's no way to tell which
            # limit is actually being hit without guessing — which is
            # exactly the position this app has been in through several
            # rounds of diagnosis already. This makes the real answer
            # visible in the logs the next time it happens, rather than
            # continuing to speculate.
            logger.warning("Embedding rate-limited (attempt %d/%d) — cooling down %.1fs — error detail: %s",
                           attempt + 1, EMBED_MAX_RETRIES, delay, str(ex))
            _embed_rate_limiter.push_cooldown(delay)
    raise RuntimeError("unreachable")


def _embed_batch_with_retry(model: GoogleGenerativeAIEmbeddings, texts: list[str]) -> list[list[float]]:
    """Same retry/backoff wrapper _embed_chunks previously used for a
    single chunk at a time, now applied to multiple texts in one API call
    — see EMBED_BATCH_SIZE's docstring in config.py for why this exists
    (reduces REQUEST COUNT against RPD, not cost, since Gemini bills per
    token regardless of how many texts share a call). Passes the whole
    batch's estimated token total to the rate limiter — see
    EMBED_TOKENS_PER_MINUTE's docstring: reducing request count alone
    isn't enough, since these requests are also correspondingly heavier
    now, and Google's embedding quota is primarily token-volume-based."""
    estimated_tokens = sum(_estimate_tokens(t) for t in texts)
    return _call_embed_with_retry(lambda: model.embed_documents(texts), estimated_tokens=estimated_tokens)


def embed_query_paced(text: str) -> list[float]:
    model = get_query_embeddings()
    return _call_embed_with_retry(lambda: model.embed_query(text), estimated_tokens=_estimate_tokens(text))


# ─── Resumable checkpoints ──────────────────────────────────────────────────────
def _cache_path(file_name: str) -> str:
    return os.path.join(EMBED_CACHE_DIR, Path(file_name).stem + ".pkl")


def _load_partial_cache(file_name: str, chunks: list[str]) -> dict[int, list[float]]:
    path = _cache_path(file_name)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "rb") as f:
            data = pickle.load(f)
        return data.get("vectors", {}) if data.get("chunks") == chunks else {}
    except Exception:
        return {}


def _save_partial_cache(file_name: str, chunks: list[str], vectors: dict[int, list[float]]) -> None:
    try:
        os.makedirs(EMBED_CACHE_DIR, exist_ok=True)
        with open(_cache_path(file_name), "wb") as f:
            pickle.dump({"chunks": chunks, "vectors": vectors}, f)
    except Exception as ex:
        logger.warning("Could not save embedding checkpoint for %s: %s", file_name, ex)


def _clear_partial_cache(file_name: str) -> None:
    path = _cache_path(file_name)
    if os.path.exists(path):
        try:
            os.remove(path)
        except Exception:
            pass


def _embed_chunks(chunks: list[str], file_name: str, progress_cb: ProgressCallback | None = None) -> list[list[float]]:
    """
    Embeds every chunk not already in the partial cache (see
    _load_partial_cache — supports resuming after a rate-limit/crash mid-
    embed), in batches of EMBED_BATCH_SIZE rather than one chunk per API
    call. This is purely a REQUEST-COUNT reduction, not a cost one —
    Gemini bills by token regardless of how many chunks share a call —
    but request count is exactly what a daily (RPD) rate-limit ceiling
    actually counts, and RPD doesn't reset intraday, so a large book
    embedded one-chunk-at-a-time can burn through a meaningful chunk of a
    day's quota by itself.

    Progress/cache-saving granularity is now per-BATCH rather than per-
    chunk — a real, deliberate tradeoff: resuming after an interruption
    might now redo up to one batch's worth of already-embedded work
    instead of at most one chunk, in exchange for far fewer requests
    during normal operation.
    """
    total   = len(chunks)
    vectors = _load_partial_cache(file_name, chunks)
    if progress_cb:
        progress_cb(file_name, len(vectors), total)

    missing_indices = [i for i in range(total) if i not in vectors]
    model = _get_doc_embeddings()

    for batch_start in range(0, len(missing_indices), EMBED_BATCH_SIZE):
        batch_indices = missing_indices[batch_start:batch_start + EMBED_BATCH_SIZE]
        batch_texts = [chunks[i] for i in batch_indices]
        batch_vectors = _embed_batch_with_retry(model, batch_texts)
        for idx, vec in zip(batch_indices, batch_vectors):
            vectors[idx] = vec
        _save_partial_cache(file_name, chunks, vectors)
        if progress_cb:
            progress_cb(file_name, len(vectors), total)

    return [vectors[i] for i in range(total)]


def extract_text_from_pdf(pdf_path: str) -> str:
    try:
        reader = PdfReader(pdf_path)
        text = ""
        for page in reader.pages:
            try:
                text += (page.extract_text() or "") + "\n"
            except Exception:
                pass
        return text.strip()
    except Exception as ex:
        logger.error("Failed to read PDF %s: %s", pdf_path, ex)
        return ""


def extract_paragraphs_from_docx(docx_path: str) -> list[str]:
    """
    Real, native paragraphs via python-docx — unlike a PDF (which only
    gives back a stream of visually-wrapped lines, no structural
    information at all), a DOCX file actually stores paragraph
    boundaries as part of its own file format. No blank-line/line-wrap
    guessing needed here, unlike the PDF-side paragraph heuristics
    elsewhere in this file.
    """
    try:
        import docx
        document = docx.Document(docx_path)
        return [p.text.strip() for p in document.paragraphs if p.text.strip()]
    except Exception as ex:
        logger.error("Failed to read DOCX %s: %s", docx_path, ex)
        return []


def extract_text_from_docx(docx_path: str) -> str:
    """Plain text for embedding purposes — paragraphs joined with blank
    lines, matching the shape chunk_text()'s "fixed"/"paragraph" modes
    expect."""
    return "\n\n".join(extract_paragraphs_from_docx(docx_path))


def extract_text_from_file(file_path: str) -> str:
    """Dispatches to the right extractor based on file extension — lets
    the rest of the embedding pipeline (chunking, FAISS, etc.) work
    identically regardless of whether the source was a PDF or DOCX."""
    if file_path.lower().endswith(".docx"):
        return extract_text_from_docx(file_path)
    return extract_text_from_pdf(file_path)


class ChapterResolutionError(Exception):
    """Raised by resolve_chapter_boundaries when a chapter name can't be
    unambiguously located — either not found at all, or found more than
    once. Carries enough detail (which name, and where the matches are)
    for the Add Book form to show a clear, actionable error rather than
    silently guessing wrong."""
    def __init__(self, message: str, chapter_name: str, occurrences: list[dict] | None = None):
        super().__init__(message)
        self.chapter_name = chapter_name
        self.occurrences = occurrences or []


def resolve_chapter_boundaries(full_text: str, chapter_names: list[str]) -> list[dict]:
    """
    Manually-entered chapter names (see Add Book) are the ONLY source of
    chapter structure here — no heading-detection heuristics, no guessing.
    The admin knows the book and supplies the name; this just needs to
    find WHERE that name occurs in the actual extracted text, since that's
    what defines the chapter's boundary for later chunk tagging.

    A name is only accepted as a boundary if it appears EXACTLY ONCE in
    the text. If it's missing entirely, or appears more than once (e.g.
    once in a table of contents, once as the real chapter heading — this
    exact ambiguity showed up for real with "Our World Mission" in Bunch
    of Thoughts earlier in this project), this raises rather than guessing
    — the admin needs to either fix a typo or make the name more specific
    (e.g. include a bit more surrounding text) so it's genuinely unique.

    Returns [{"name": ..., "start_pos": ...}, ...] sorted by position —
    ready for chunk-to-chapter tagging (a later phase of this project,
    not built yet).
    """
    boundaries = []
    for name in chapter_names:
        positions = []
        start = 0
        while True:
            pos = full_text.find(name, start)
            if pos == -1:
                break
            positions.append(pos)
            start = pos + 1

        if not positions:
            raise ChapterResolutionError(
                f'Chapter name "{name}" was not found in the extracted text. '
                f"Check for typos, or that it matches the text exactly (including punctuation/capitalization).",
                chapter_name=name,
            )
        if len(positions) > 1:
            occurrences = [
                {"start_pos": p, "context": full_text[max(0, p - 40):p + len(name) + 40].replace("\n", " ")}
                for p in positions
            ]
            raise ChapterResolutionError(
                f'Chapter name "{name}" appears {len(positions)} times in the text — '
                f"not unique enough to use as a chapter boundary. Make it more specific "
                f"(e.g. include a bit more surrounding text) so it matches only the real chapter start.",
                chapter_name=name,
                occurrences=occurrences,
            )
        boundaries.append({"name": name, "start_pos": positions[0]})

    boundaries.sort(key=lambda b: b["start_pos"])
    return boundaries


def _locate_chunk_positions(full_text: str, chunks: list[str]) -> list[int]:
    """
    Finds each chunk's start position in the original text, searching
    sequentially forward — works uniformly across all three chunk_mode
    values without needing to modify any of their splitting logic, since
    every chunk (fixed, verse, or paragraph mode) is always a verbatim
    substring of the original text, produced in text order.

    Searches from the START of the previous chunk (not its end) so
    overlapping chunks — fixed mode's CHUNK_OVERLAP — still resolve
    correctly rather than the search cursor skipping past an overlapping
    chunk's true position.
    """
    positions = []
    search_from = 0
    for chunk in chunks:
        pos = full_text.find(chunk, search_from)
        if pos == -1:
            # Extremely unlikely (would mean a chunk isn't actually a
            # substring of the source text at all) — fall back to
            # whatever the previous chunk's position was, rather than
            # crashing chapter tagging over one anomalous chunk.
            pos = positions[-1] if positions else 0
        positions.append(pos)
        search_from = pos  # not pos + len(chunk) — allows overlap
    return positions


def tag_chunks_with_chapters(full_text: str, chunks: list[str],
                             chapter_boundaries: list[dict]) -> list[str | None]:
    """
    Returns a chapter name (or None) for each chunk, parallel to the
    chunks list — None means the chunk falls before any defined chapter
    (e.g. a preface). Same "last chapter boundary at or before this
    position" logic as the standalone sample shown before building this
    for real.
    """
    positions = _locate_chunk_positions(full_text, chunks)
    tags = []
    for pos in positions:
        current_chapter = None
        for boundary in chapter_boundaries:
            if boundary["start_pos"] <= pos:
                current_chapter = boundary["name"]
            else:
                break
        tags.append(current_chapter)
    return tags


_tiktoken_encoder = None
_tiktoken_load_attempted = False


def _get_tiktoken_encoder():
    """Lazily loads tiktoken's cl100k_base encoder (the same encoding
    GPT-3.5/GPT-4 use) — loaded once, reused across every call. Returns
    None if tiktoken isn't installed, so _estimate_tokens can fall back
    to the character-based approximation instead of crashing."""
    global _tiktoken_encoder, _tiktoken_load_attempted
    if not _tiktoken_load_attempted:
        _tiktoken_load_attempted = True
        try:
            import tiktoken
            _tiktoken_encoder = tiktoken.get_encoding("cl100k_base")
        except Exception as ex:
            logger.warning("tiktoken not available, falling back to character-based token estimate: %s", ex)
            _tiktoken_encoder = None
    return _tiktoken_encoder


def _estimate_tokens(text: str) -> int:
    """
    Token count for a paragraph — uses tiktoken's cl100k_base encoder
    (the same tokenizer GPT-3.5/GPT-4 use) when available, for a genuine
    token count rather than a guess. Falls back to a rough character-based
    approximation (~4 characters/token) only if tiktoken isn't installed.

    Still not guaranteed exact for every model this app supports — this
    app works with multiple LLM providers (Gemini, OpenAI, Groq...), and
    tiktoken is specifically OpenAI's tokenizer. A real tokenizer's count
    is a meaningfully better number than a naive character-count guess,
    but may not match exactly what Gemini or another provider would
    compute for the same text.
    """
    encoder = _get_tiktoken_encoder()
    if encoder is not None:
        return max(1, len(encoder.encode(text)))
    return max(1, len(text) // 4)


def compute_docx_paragraph_stats(docx_path: str) -> dict:
    """
    DOCX-only pre-embed diagnostic (see Add Book) — total paragraph count
    and estimated-token min/max/average across them, computed instantly
    from the file's real paragraph structure, before any embedding or
    LLM call happens. Saved to Firestore against the book (see
    ReviewField.TOTAL_PARAGRAPHS etc.) and shown in Book Details.
    """
    paragraphs = extract_paragraphs_from_docx(docx_path)
    if not paragraphs:
        return {
            "total_paragraphs": 0, "avg_tokens_per_paragraph": 0,
            "max_tokens_in_paragraph": 0, "min_tokens_in_paragraph": 0,
        }
    token_counts = [_estimate_tokens(p) for p in paragraphs]
    return {
        "total_paragraphs": len(paragraphs),
        "avg_tokens_per_paragraph": round(sum(token_counts) / len(token_counts), 1),
        "max_tokens_in_paragraph": max(token_counts),
        "min_tokens_in_paragraph": min(token_counts),
    }



def _regex_fallback_date(text: str) -> str:
    for pattern in _DATE_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return "Unknown"


_VERSE_NUMBER_RE = re.compile(r'(?=\b\d{1,3}\.\d{1,3}\.)')  # lookahead split, keeps the marker in the chunk


def _split_by_verse_numbering(text: str, max_chunk_chars: int = 2000) -> list[str]:
    """
    One chunk per verse — splits wherever a "N.N." style verse marker
    appears (e.g. "5.125."), so a chunk runs from one verse number up to
    the next, whatever length that happens to be. Any text before the
    first marker (title page, table of contents) becomes its own chunk
    too — not itself a verse, but still valid text worth keeping.

    Safety fallback: if a single "verse" segment comes out larger than
    max_chunk_chars — verse numbering didn't actually show up as expected
    somewhere in this stretch (a section without numbered verses, or a
    numbering pattern this regex didn't catch) — it gets further split by
    the fixed-size splitter rather than risking a chunk too large for the
    embedding model's input limit.
    """
    pieces = [p.strip() for p in _VERSE_NUMBER_RE.split(text) if p.strip()]
    result = []
    for piece in pieces:
        if len(piece) <= max_chunk_chars:
            result.append(piece)
        else:
            result.extend(chunk_text(piece, chunk_size=max_chunk_chars))
    return result


def _group_lines_into_paragraph_like_chunks(lines: list[str], target_chars: int = 600) -> list[str]:
    """
    Groups consecutive lines together up to roughly target_chars each,
    instead of treating every individual raw line as its own chunk. Used
    as _split_by_paragraph's fallback, when blank-line-based paragraph
    detection isn't trustworthy for a given PDF.

    A PDF's visual line breaks are just wherever text ran out of
    horizontal room on the page — not where a real paragraph or thought
    actually ends (see the difference explained earlier: one is layout,
    the other is meaning). Treating each raw line as its own chunk turns
    a single paragraph like "Manu's teachings on dharma form the
    foundation of / the entire text, establishing principles..." into
    several disconnected sentence fragments. Grouping consecutive lines
    up to a paragraph-ish size produces coherent, self-contained chunks
    instead, even though it can't perfectly detect the TRUE paragraph
    boundary the way real blank-line detection would.
    """
    groups = []
    current: list[str] = []
    current_len = 0
    for line in lines:
        added_len = len(line) + (1 if current else 0)  # +1 for the joining space
        if current and current_len + added_len > target_chars:
            groups.append(" ".join(current))
            current = [line]
            current_len = len(line)
        else:
            current.append(line)
            current_len += added_len
    if current:
        groups.append(" ".join(current))
    return groups


def _split_by_paragraph(text: str, max_chunk_chars: int = 2000) -> list[str]:
    """
    One chunk per paragraph. Same blank-line-vs-line-wrap detection as
    analyze_paragraph_stats() used to (see the removed feature's history)
    — pypdf's extract_text() doesn't reliably preserve real paragraph
    breaks, only single newlines between lines. Tries splitting on blank
    lines first; only trusts that if the resulting pieces actually look
    like real paragraphs (a handful of lines each, not dozens — a book
    that comes back as a few dozen "paragraphs" almost certainly means
    blank lines only survived at chapter/section boundaries, merging many
    real paragraphs together in between).

    Falls back to GROUPING consecutive lines into paragraph-sized chunks
    (see _group_lines_into_paragraph_like_chunks) rather than one chunk
    per raw line — an earlier version did the latter, which produced
    sentence fragments rather than coherent chunks, since a PDF line
    break is about page layout, not where a thought actually ends.

    Same oversized-piece safety fallback as _split_by_verse_numbering —
    nothing here is ever silently dropped: every line ends up in some
    group, and every group either becomes a chunk directly or gets
    further split if it's still too large.
    """
    blank_line_pieces = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    avg_lines_per_piece = (
        sum(p.count("\n") + 1 for p in blank_line_pieces) / len(blank_line_pieces)
        if blank_line_pieces else 0
    )
    if len(blank_line_pieces) >= 3 and avg_lines_per_piece <= 8:
        pieces = blank_line_pieces
    else:
        raw_lines = [p.strip() for p in text.split("\n") if p.strip()]
        pieces = _group_lines_into_paragraph_like_chunks(raw_lines)

    result = []
    for piece in pieces:
        if len(piece) <= max_chunk_chars:
            result.append(piece)
        else:
            result.extend(chunk_text(piece, chunk_size=max_chunk_chars))
    return result


def chunk_text(text: str, chunk_size: int | None = None, chunk_overlap: int | None = None,
               mode: str = "fixed") -> list[str]:
    """
    mode="fixed" (default) — the original behavior, unchanged: fixed
    character-count chunks via RecursiveCharacterTextSplitter.
    mode="verse" — one chunk per "N.N." verse marker (see
    _split_by_verse_numbering); chunk_size/chunk_overlap are ignored.
    mode="paragraph" — one chunk per detected paragraph (see
    _split_by_paragraph); chunk_size/chunk_overlap are ignored.
    """
    if mode == "verse":
        return _split_by_verse_numbering(text)
    if mode == "paragraph":
        return _split_by_paragraph(text)

    size = chunk_size if chunk_size else CHUNK_SIZE
    if chunk_overlap is not None:
        # Explicit override — Add Book's Chunk Overlap slider (0-50% of
        # chunk size).
        overlap = chunk_overlap
    else:
        # Overlap scales with a custom chunk_size rather than staying fixed at
        # CHUNK_OVERLAP — at the low end of the Add Book slider (50), a fixed
        # 120-character overlap would exceed the chunk itself, which
        # RecursiveCharacterTextSplitter doesn't handle sensibly. Keeps the
        # same ~15% ratio as the current default (120/800), floored at 10
        # characters so even the smallest chunk size still gets a little
        # continuity between chunks.
        overlap = max(10, min(CHUNK_OVERLAP, int(size * 0.15)))
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=size, chunk_overlap=overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )
    return splitter.split_text(text)


def _faiss_remote_prefix(file_name: str) -> str:
    """The canonical storage location for this book's FAISS index folder —
    "FAISS/<stem>" as a storage.py remote_key/prefix, not a raw local path
    (see storage.py for why that distinction matters under STORAGE_BACKEND=gcs)."""
    return f"FAISS/{Path(file_name).stem}"


def get_faiss_index_path(file_name: str) -> str:
    """Public wrapper around _faiss_remote_prefix — used by routers/books.py
    when backfilling a Firestore record that never got created (e.g. a book
    embedded before Firestore was enabled on the project). Returns the
    canonical remote_key/prefix, not necessarily a path that exists on
    local disk under STORAGE_BACKEND=gcs."""
    return _faiss_remote_prefix(file_name)


def faiss_index_exists(file_name: str) -> bool:
    prefix = _faiss_remote_prefix(file_name)
    return storage.files_exist_under(prefix, ["index.faiss", "index.pkl"])


def _save_faiss_index(vs: FAISS, file_name: str) -> str:
    """Builds the FAISS index into a local scratch directory (FAISS's own
    save_local() only understands local paths), then persists it via
    storage.py — a no-op copy in local mode (scratch dir IS the canonical
    location already), an actual upload to GCS otherwise. Returns the
    canonical remote_key/prefix, which is what gets stored in Firestore."""
    remote_prefix = _faiss_remote_prefix(file_name)
    scratch_dir = os.path.join(EMBED_CACHE_DIR, "_faiss_build", Path(file_name).stem)
    os.makedirs(scratch_dir, exist_ok=True)
    vs.save_local(scratch_dir)
    storage.upload_dir(scratch_dir, remote_prefix)
    shutil.rmtree(scratch_dir, ignore_errors=True)
    return remote_prefix


def embed_pdf(pdf_path: str, db, force: bool = False, progress_cb: ProgressCallback | None = None,
              title_override: str | None = None, author_override: str | None = None,
              date_override: str | None = None, chunk_size: int | None = None,
              chunk_overlap: int | None = None, chunk_mode: str = "fixed",
              comment: str | None = None) -> dict:
    """
    Title/author/date always come from the caller now (Add Book collects
    all three from the admin) — there is no LLM-based extraction fallback
    anymore. Any override left unset falls back to a simple, deterministic
    default: title from the filename, author "Unknown", date from a local
    regex scan of the PDF text (cheap/no API call — kept as a convenience
    for date specifically, not a substitute for admin input elsewhere).

    chunk_size overrides the global CHUNK_SIZE for this book only (see
    Add Book's slider) — None falls back to the config default.
    chunk_overlap overrides the auto-calculated overlap (~15% of
    chunk_size) — None falls back to that auto-calculation.
    chunk_mode selects the chunking strategy: "fixed" (default, uses
    chunk_size/chunk_overlap above), "verse" (one chunk per "N.N." verse
    marker), or "paragraph" (one chunk per detected paragraph) — see
    chunk_text() for the full behavior of each.
    """
    file_name = os.path.basename(pdf_path)

    if not force and faiss_index_exists(file_name):
        meta = get_review_meta(db, file_name) if db else None
        return {
            "file": file_name, "status": "skipped",
            "title": (meta or {}).get(ReviewField.TITLE, "—"),
            "author": (meta or {}).get(ReviewField.AUTHOR, "—"),
            "date": (meta or {}).get(ReviewField.DATE, "—"),
            "msg": "Already embedded",
        }

    text = extract_text_from_file(pdf_path)
    if not text:
        return {"file": file_name, "status": "error", "title": "", "author": "", "date": "",
                "msg": "No text extracted (may be a scanned PDF)"}

    # Fetched once, used for two things below: (1) title/author/date/
    # comment fallback when no explicit override was passed — critical for
    # a resume/re-embed via /books/embed, which never passes overrides at
    # all, so without this fallback a book whose metadata was saved
    # upfront (see /books/add) would have it silently overwritten with
    # generic filename-derived defaults the moment embedding finally
    # succeeds; and (2) chapter boundaries, further below.
    existing_meta = get_review_meta(db, file_name) if db else None

    title  = (title_override.strip() if title_override else None) \
             or (existing_meta or {}).get(ReviewField.TITLE) \
             or Path(file_name).stem.replace("_", " ").title()
    author = (author_override.strip() if author_override else None) \
             or (existing_meta or {}).get(ReviewField.AUTHOR) \
             or "Unknown"
    date   = (date_override.strip() if date_override else None) \
             or (existing_meta or {}).get(ReviewField.DATE) \
             or _regex_fallback_date(text)

    chunks = chunk_text(text, chunk_size=chunk_size, chunk_overlap=chunk_overlap, mode=chunk_mode)
    if not chunks:
        return {"file": file_name, "status": "error", "title": title, "author": author, "date": date,
                "msg": "No chunks produced"}

    # Chapter boundaries (Part 1's manual chapter definition, see
    # resolve_chapter_boundaries) were resolved and saved to Firestore
    # right after upload, before embedding started — if present, tag each
    # chunk with which chapter it falls in, so chapter-scoped retrieval
    # has something to filter on.
    chunk_chapters = None
    saved_chapters = (existing_meta or {}).get(ReviewField.CHAPTERS)
    if saved_chapters:
        chunk_chapters = tag_chunks_with_chapters(text, chunks, saved_chapters)

    try:
        vectors = _embed_chunks(chunks, file_name, progress_cb=progress_cb)
        metadatas = [
            {"source": file_name, "title": title, "author": author, "date": date,
             "chapter": chunk_chapters[i] if chunk_chapters else None}
            for i in range(len(chunks))
        ]
        vs = FAISS.from_embeddings(list(zip(chunks, vectors)), _get_doc_embeddings(), metadatas=metadatas)
    except Exception as ex:
        if _is_rate_limit_error(ex):
            n_done = len(_load_partial_cache(file_name, chunks))
            msg = (f"Rate limit exceeded even after retries — {n_done}/{len(chunks)} chunks embedded "
                   f"so far, and that progress is saved. Retry to resume from where it left off.")
            return {"file": file_name, "status": "error", "title": title, "author": author, "date": date,
                    "msg": msg, "_rate_limited": True, "_chunks_done": n_done, "_chunks_total": len(chunks)}
        return {"file": file_name, "status": "error", "title": title, "author": author, "date": date,
                "msg": f"Embedding failed: {ex}"}

    try:
        idx_path = _save_faiss_index(vs, file_name)
    except Exception as ex:
        return {"file": file_name, "status": "error", "title": title, "author": author, "date": date,
                "msg": f"FAISS save failed: {ex}"}

    _clear_partial_cache(file_name)
    if db:
        save_review_meta(db, file_name, title, author, date, chunk_count=len(chunks),
                         faiss_index=idx_path, comment=comment)

    return {"file": file_name, "status": "ok", "title": title, "author": author, "date": date,
            "msg": f"{len(chunks)} chunks embedded"}


def embed_pdf_with_resume(pdf_path: str, db, force: bool = False, progress_cb: ProgressCallback | None = None,
                          title_override: str | None = None, author_override: str | None = None,
                          date_override: str | None = None, chunk_size: int | None = None,
                          chunk_overlap: int | None = None, chunk_mode: str = "fixed",
                          comment: str | None = None) -> dict:
    """
    Wraps embed_pdf() with automatic whole-document resume on sustained rate
    limiting. embed_pdf() already retries individual chunk failures with
    backoff (see _call_embed_with_retry) and checkpoints progress after every
    chunk — but for a very large document, a long enough rate-limit window
    can still exhaust those per-chunk retries and return an error. Rather
    than surface that to the user and require a manual re-click to resume
    from the checkpoint, this retries the whole call up to
    EMBED_MAX_RESUME_ATTEMPTS times with a longer cooldown between attempts
    — each attempt naturally resumes from wherever the checkpoint left off,
    since chunks already embedded are skipped (see _embed_chunks). chunk_size
    stays identical across every retry attempt within one call here, so the
    resulting chunk list — and therefore checkpoint matching — stays
    consistent throughout.
    """
    result = None
    for attempt in range(EMBED_MAX_RESUME_ATTEMPTS):
        result = embed_pdf(pdf_path, db, force=force, progress_cb=progress_cb,
                           title_override=title_override, author_override=author_override,
                           date_override=date_override, chunk_size=chunk_size, chunk_overlap=chunk_overlap,
                           chunk_mode=chunk_mode, comment=comment)
        if not result.get("_rate_limited"):
            return result
        if attempt < EMBED_MAX_RESUME_ATTEMPTS - 1:
            logger.warning(
                "Whole-document resume %d/%d for %s (%d/%d chunks so far) — cooling down %ds",
                attempt + 1, EMBED_MAX_RESUME_ATTEMPTS, os.path.basename(pdf_path),
                result.get("_chunks_done", 0), result.get("_chunks_total", 0), EMBED_RESUME_COOLDOWN,
            )
            if progress_cb:
                progress_cb(os.path.basename(pdf_path), result.get("_chunks_done", 0), result.get("_chunks_total", 0))
            time.sleep(EMBED_RESUME_COOLDOWN)
            force = False  # only the first call's `force` should bypass the "already embedded" skip
    # Exhausted all resume attempts — surface the last error, with a message
    # reflecting that whole-document resume was already tried automatically.
    if result and result.get("_rate_limited"):
        result["msg"] = (
            f"Rate limit persisted after {EMBED_MAX_RESUME_ATTEMPTS} automatic resume attempts — "
            f"{result.get('_chunks_done', 0)}/{result.get('_chunks_total', 0)} chunks embedded so far, "
            f"and that progress is saved. Try again later to resume."
        )
    return result


def embed_all_pdfs(db, force: bool = False, progress_cb: ProgressCallback | None = None) -> Generator[dict, None, None]:
    book_files = storage.list_files("books", suffix=(".pdf", ".docx"))
    for file_name in book_files:
        local_path = storage.download_to_local(f"books/{file_name}")
        yield embed_pdf_with_resume(local_path, db, force=force, progress_cb=progress_cb)


# ─── On-demand vectorstore loading ──────────────────────────────────────────────
def list_indexed_files() -> list[str]:
    stems = storage.list_subdirs("FAISS")
    # The FAISS folder name is just the stem (no extension — see
    # _faiss_remote_prefix), so going back to a full filename is
    # genuinely ambiguous between "stem.pdf" and "stem.docx". Resolve it
    # by checking which one actually exists in storage, rather than
    # guessing — this used to just always append ".pdf", which was wrong
    # for any DOCX-sourced book.
    all_books = storage.list_files("books", suffix=(".pdf", ".docx"))
    books_by_stem = {os.path.splitext(f)[0]: f for f in all_books}
    files = []
    for stem in stems:
        if storage.files_exist_under(f"FAISS/{stem}", ["index.faiss", "index.pkl"]):
            file_name = books_by_stem.get(stem)
            if file_name:
                files.append(file_name)
    return sorted(files)


@lru_cache(maxsize=32)
def load_vectorstore(file_name: str) -> FAISS | None:
    remote_prefix = _faiss_remote_prefix(file_name)
    if not storage.files_exist_under(remote_prefix, ["index.faiss", "index.pkl"]):
        return None
    try:
        local_dir = storage.download_dir_to_local(remote_prefix)
        return FAISS.load_local(local_dir, _get_doc_embeddings(), allow_dangerous_deserialization=True)
    except Exception as ex:
        logger.warning("Could not load FAISS index for %s: %s", file_name, ex)
        return None


def load_vectorstores(file_names: list[str]) -> dict[str, FAISS]:
    stores = {}
    for fname in file_names:
        vs = load_vectorstore(fname)
        if vs is not None:
            stores[fname] = vs
    return stores


def clear_vectorstore_cache() -> None:
    load_vectorstore.cache_clear()


def delete_book(file_name: str, db) -> bool:
    """
    Delete a book entirely: its FAISS index, the raw PDF, any leftover
    resumable-embedding checkpoint, and its Firestore metadata. Used by the
    Book Details tab's Delete button.

    lru_cache doesn't support evicting a single key, so this clears the
    *entire* vectorstore cache rather than just this book's entry — fine in
    practice since deletes are infrequent and reloading is cheap.

    Returns True if anything was actually found to delete (index or file),
    False if the book didn't exist in the first place.
    """
    file_name = os.path.basename(file_name)
    remote_prefix = _faiss_remote_prefix(file_name)
    pdf_key = f"books/{file_name}"
    existed = storage.files_exist_under(remote_prefix, ["index.faiss"]) or storage.file_exists(pdf_key)

    storage.delete_prefix(remote_prefix)
    storage.delete_file(pdf_key)

    _clear_partial_cache(file_name)
    clear_vectorstore_cache()

    if db:
        delete_review_meta(db, file_name)

    return existed
