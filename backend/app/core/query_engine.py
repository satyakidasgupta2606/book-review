"""
BookReview API — app/core/query_engine.py
────────────────────────────────────────────
Ported from source/query_engine.py. The retrieval/LLM logic is unchanged.
render_result() (which built inline HTML for Streamlit) is replaced by
parse_answer_to_blocks(), which returns structured blocks so the React
frontend can render them with its own components/CSS instead of raw HTML.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any

from langchain_community.vectorstores import FAISS

from app.config import (HISTORY_MAX_TURNS, HISTORY_TURNS_IN_FULL, MMR_FETCH_MAX_COUNT, MMR_FETCH_MIN_COUNT,
                        MMR_FETCH_MULTIPLIER, MMR_VARIETY_DEFAULT_PCT, RERANK_PASSAGE_CHARS, RETRIEVAL_K,
                        RETRIEVAL_SCORE_LOG_PATH, RETRIEVAL_SCORE_THRESHOLD, ReviewField, THINKING_LEVELS)
from app.core.embedder import embed_query_paced, _is_rate_limit_error
from app.core.answer_formatting import QUOTE_RE, SECTION_RE, TITLE_RE, strip_markdown_syntax
from app.core.firebase_client import charge_wallet, save_grounding_citations
from app.core.llm_response import extract_text
from app.core.billing import rank_key_for, rank_label
from app.core.reranker import RERANK_OFF, rerank
from app.core.token_tracker import (
    InsufficientBalanceError, invoke_tracked, log_usage, reasoning_summary, truncation_note, truncation_of,
)

logger = logging.getLogger(__name__)

_score_log_lock = threading.Lock()


def _log_retrieval_score(question: str, file_name: str, score: float, kept: bool, context: str = "") -> None:
    """Appends one line per retrieved chunk to RETRIEVAL_SCORE_LOG_PATH —
    a plain local text file for manually reviewing real score
    distributions, to calibrate RETRIEVAL_SCORE_THRESHOLD from actual data
    rather than guessing. Thread-safe (queries run as background threads,
    see app/jobs.py) via a simple lock around the file append — fine for
    this app's actual concurrency level, not meant to scale to many
    simultaneous writers. Failures here are logged but never raised —
    this is a diagnostic side-effect, it must never be the reason a real
    query fails.

    context is the retrieved chunk's own text (doc.page_content) — added
    so score calibration can be judged against what was actually
    retrieved at that score, not just the bare number. Newlines are
    stripped (not the content itself — just the line breaks) to keep the
    file's one-line-per-entry format intact; the full context is kept,
    not truncated, since seeing exactly what text a given score
    corresponds to is the whole point of adding this.
    """
    line = (
        f"{datetime.now(timezone.utc).isoformat()} | "
        f"question={question[:80]!r} | book={file_name} | "
        f"score={score:.4f} | kept={kept} | context={context.replace(chr(10), ' ').strip()!r}\n"
    )
    try:
        with _score_log_lock:
            with open(RETRIEVAL_SCORE_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line)
    except Exception as ex:
        logger.warning("Could not write to retrieval score log: %s", ex)


# Conversation memory: how much of the earlier turns goes back into the prompt.
# HISTORY_TURNS_IN_FULL / HISTORY_MAX_TURNS live in config.py.
HISTORY_QUESTION_CHARS = 500
HISTORY_ANSWER_CHARS = 1500    # answers are cut so memory can't blow up the prompt (and the bill)
HISTORY_OLD_Q_CHARS = 120      # an older turn shrinks to one line: its question ...
HISTORY_OLD_A_CHARS = 160      # ... and the start of its answer


def format_history(history: list[dict] | None) -> str:
    """The "conversation so far" block placed ahead of the current question; "" when no memory.
    The latest HISTORY_TURNS_IN_FULL turns are kept in full; older ones become one line each
    (no AI call — just the question and the opening of the answer)."""
    turns = [t for t in (history or []) if (t.get("question") or "").strip()][-HISTORY_MAX_TURNS:]
    if not turns:
        return ""
    n_old = max(0, len(turns) - max(1, HISTORY_TURNS_IN_FULL))
    lines = []
    for i, t in enumerate(turns, 1):
        if i <= n_old:
            q = " ".join(t["question"].split())[:HISTORY_OLD_Q_CHARS]
            a = " ".join((t.get("answer") or "").split())[:HISTORY_OLD_A_CHARS]
            lines.append(f"Earlier turn {i} (summary): asked \"{q}\" → answered: {a or '(no answer)'}…")
        else:
            q = " ".join(t["question"].split())[:HISTORY_QUESTION_CHARS]
            a = " ".join((t.get("answer") or "").split())[:HISTORY_ANSWER_CHARS]
            lines.append(f"Earlier question {i}: {q}\nYour answer {i}: {a or '(no answer)'}")
    return ("CONVERSATION SO FAR — the user's earlier questions in this conversation and your answers. "
            "Use them to understand follow-ups (\"explain that more\", \"what about the other book?\"). "
            "Answer ONLY the current question below, using the excerpts provided for it.\n\n"
            + "\n\n".join(lines) + "\n\n--- END OF CONVERSATION SO FAR ---\n\n")


_REWRITE_PROMPT = """\
Rewrite the user's latest question into ONE standalone search query for finding passages in book \
reviews. Use the earlier conversation to resolve references such as "it", "that", "he", "the other \
book" or "explain more". If the latest question is already clear on its own, return it unchanged.
Output ONLY the query — no quotes, no explanation.

Earlier conversation:
{turns}

Latest question: {question}
"""


def mmr_pool_size(n: int) -> int:
    """How many candidates MMR chooses its n chunks from (per book): N × MMR_FETCH_MULTIPLIER,
    kept between MMR_FETCH_MIN_COUNT and MMR_FETCH_MAX_COUNT, and never fewer than n."""
    return max(n, min(MMR_FETCH_MAX_COUNT, max(MMR_FETCH_MIN_COUNT, n * MMR_FETCH_MULTIPLIER)))


def rewrite_search_query(llm, question: str, history: list[dict] | None, session_id: str,
                         db=None, email: str | None = None, model_id: str | None = None) -> str:
    """The question to SEARCH with. Without history it is the question itself (no AI call). With
    history, the AI turns a follow-up ("explain that more") into a standalone query. The call is
    billed like any chat call; any failure falls back to the user's own question."""
    turns = [t for t in (history or []) if (t.get("question") or "").strip()][-3:]
    if not turns:
        return question
    lines = [f"Q{i}: {' '.join(t['question'].split())[:300]}\nA{i}: {' '.join((t.get('answer') or '').split())[:300]}"
             for i, t in enumerate(turns, 1)]
    try:
        resp = invoke_tracked(llm, _REWRITE_PROMPT.format(turns="\n".join(lines), question=question),
                              session_id, label="Search query rewrite", db=db, email=email, model_id=model_id,
                              thinking=THINKING_LEVELS.get("rewrite"))
        out = " ".join(extract_text(resp.content).split()).strip(' "\'')
        return out[:400] or question
    except Exception:
        logger.warning("Search-query rewrite failed; using the question as typed", exc_info=True)
        return question


_SYSTEM_PROMPT = """\
You are an expert literary critic and book review analyst.
Analyse the provided book-review excerpts and answer the user's question.
Be factual, precise, and structured.
Write in plain text only — no markdown syntax (no asterisks for bold/italic, no hash marks for headings).
"""

_USER_TEMPLATE = """\
Question: {question}

Review Excerpts:
{context}

FORMAT YOUR ANSWER EXACTLY AS FOLLOWS — no deviations:

For EACH book review used, start with a header line:
<book title> by <author> — <date>

Then list your findings as numbered thematic sections.
Under each section, include direct quoted lines from the review in double quotes.
If an excerpt's own text begins with a verse or section number (e.g. "5.125." at the start of the
passage), keep that number as part of the quoted text itself — inside the quotation marks, at the
start — so the reader can locate it in the source text. Excerpts without such a number (most prose
reviews) don't need one invented — only include it when the source text actually has it.

Example format:
The Midnight Library by Matt Haig — March 3, 2023
1. Praise for the central premise
   "A dazzlingly inventive meditation on regret and possibility."
2. Criticism of pacing
   "The middle section drags under the weight of repeated visits."

Manusmriti English Verses by Manu — 3000 BC
1. On a wife's conduct
   "5.147. By a girl, by a young woman, or even by an aged one, nothing must be done independently."

If the answer cannot be found in the excerpts, say so clearly.
"""

# Part 4's "AI teacher" persona — used INSTEAD of the two prompts above
# when a chapter is selected (see Part 3), not in addition. Deliberately
# a different tone/structure from the thematic-sections format above:
# explanatory and pedagogical rather than a review-analysis writeup,
# since the point of chapter-scoped querying is being taught the
# chapter's content, not getting a structured literature-review summary
# of it.
_TEACHER_SYSTEM_PROMPT = """\
You are a knowledgeable, patient teacher helping a student understand a specific chapter of a book.
Explain clearly, connect ideas together, and help the student genuinely understand the material —
not just list facts from it.
Write in plain text only — no markdown syntax (no asterisks for bold/italic, no hash marks for headings).
"""

_TEACHER_USER_TEMPLATE = """\
The student asks: {question}

(This question is scoped to {chapter})

Chapter Excerpts:
{context}

Explain this clearly and in a teaching style — as if walking the student through the material,
not just summarizing it. Reference the excerpts naturally as you go, but prioritize genuine
understanding over exhaustively cataloguing every source line.
{grounding_note}
"""

_GROUNDING_NOTE = """
You have web search available. Where it genuinely adds useful context beyond the book excerpts \
themselves — historical background, other perspectives, related discussion elsewhere — feel free \
to search and reference what you find, citing it clearly as an external source distinct from the \
book's own text. If a specific YouTube video would genuinely help the student understand this \
material — a lecture, documentary segment, or explainer directly on point — look for one via search \
and reference it too; don't force a video reference where none is genuinely relevant. Note plainly \
if you're pointing to a source rather than one you've directly watched, read in full, or listened to.
"""


def _extract_web_citations(response) -> list[dict]:
    """
    Pulls the actual external web sources Gemini's grounding cited. Tries
    two paths, since this metadata's exposure has a real, documented
    history of inconsistency across langchain-google-genai versions
    (multiple open GitHub issues) — this app can't pin an exact version
    or test against a live API response, so rather than commit to one
    shape, this tries the modern one first and falls back to the raw
    Gemini API shape LangChain often still surfaces underneath it.

    Path 1 — LangChain's standardized content_blocks/annotations:
      response.content_blocks == [{"type": "text", "annotations": [
          {"type": "citation", "url": ..., "title": ..., "cited_text": ...},
          ...
      ]}, ...]

    Path 2 — Gemini's own raw groundingMetadata, often present verbatim
    in response.response_metadata even when path 1 comes back empty:
      groundingMetadata == {
          "groundingChunks": [{"web": {"uri": ..., "title": ...}}, ...],
          "webSearchQueries": [...],
      }

    Returns [{"title", "url", "cited_text"}, ...], deduplicated by URL.
    Logs what was actually found (or not found) at INFO level whenever
    grounding was requested — this is the only way to see the TRUE shape
    of a real response without guessing, since this environment can't
    call the live API to inspect it directly.
    """
    citations: list[dict] = []
    seen_urls: set[str] = set()

    try:
        blocks = getattr(response, "content_blocks", None) or []
        logger.info("Grounding extraction: content_blocks present=%s, count=%d",
                    bool(blocks), len(blocks) if blocks else 0)
        for block in blocks:
            for ann in (block.get("annotations") or []):
                if ann.get("type") != "citation":
                    continue
                url = ann.get("url")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                citations.append({
                    "title": strip_markdown_syntax(ann.get("title") or url),
                    "url": url,
                    "cited_text": strip_markdown_syntax(ann.get("cited_text") or ""),
                })
    except Exception:
        logger.warning("Grounding extraction: content_blocks path failed", exc_info=True)

    if not citations:
        try:
            meta = getattr(response, "response_metadata", None) or {}
            logger.info("Grounding extraction: response_metadata keys=%s", list(meta.keys()))
            grounding_meta = meta.get("groundingMetadata") or meta.get("grounding_metadata")
            if not grounding_meta:
                # Gemini's raw API shape nests it under candidates[0] —
                # possible if LangChain surfaces the raw response verbatim
                # here rather than flattening it.
                candidates = meta.get("candidates") or []
                if candidates and isinstance(candidates[0], dict):
                    grounding_meta = candidates[0].get("groundingMetadata") or candidates[0].get("grounding_metadata")
            grounding_meta = grounding_meta or {}
            chunks = grounding_meta.get("groundingChunks") or grounding_meta.get("grounding_chunks") or []
            logger.info("Grounding extraction: groundingMetadata present=%s, chunk_count=%d",
                        bool(grounding_meta), len(chunks))
            for chunk in chunks:
                web = chunk.get("web") or {}
                url = web.get("uri") or web.get("url")
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                citations.append({
                    "title": strip_markdown_syntax(web.get("title") or url),
                    "url": url,
                    "cited_text": "",  # raw groundingChunks shape doesn't carry a cited-text span
                })
        except Exception:
            logger.warning("Grounding extraction: raw groundingMetadata fallback path failed", exc_info=True)

    if not citations:
        logger.info("Grounding extraction: no citations found via either path — response attrs available: %s",
                    [a for a in dir(response) if not a.startswith("_")])
    return citations


def query(question: str, vectorstores: dict[str, FAISS], review_meta: list[dict],
          llm: Any, session_id: str, k: int = RETRIEVAL_K,
          db=None, email: str | None = None, model_id: str | None = None,
          question_vector: list[float] | None = None, max_tokens: int | None = None,
          chapter: str | dict[str, str] | None = None, use_google_search: bool = False,
          rerank_model: str | None = None, service_prices: dict | None = None,
          max_passages: int | None = None, history: list[dict] | None = None,
          search_question: str | None = None, thinking: str | None = None,
          search_type: str = "similarity", variety_pct: int = MMR_VARIETY_DEFAULT_PCT) -> dict:
    """
    thinking (optional) — Gemini thinking level for the answer call (None = model default).

    search_type — "similarity" (default): the k chunks closest to the question, per book.
    "mmr": Maximal Marginal Relevance — k chunks close to the question but unlike each other,
    picked from a wider pool (mmr_pool_size); variety_pct sets the balance
    (lambda_mult = 1 - variety_pct/100: 0 % = pure relevance, 100 % = most varied).

    rerank_model (optional) — the Masters Rank model id picked in "Rank passages with". None or
    "none" (default): today's exact behaviour. Otherwise FAISS pulls a larger
    pool of k chunks per book (the "Chunks pulled per Query" slider) is
    pulled; when more than max_passages came back, the reranker re-scores
    them against the question and only the best
    max_passages in total (the "Max passages sent to the AI" slider, only
    shown with 2+ books) go to the LLM. Reranker failures fall back to
    similarity order and never fail the query (see app/core/reranker.py).

    chapter (optional) — Part 3 of the "AI teacher" chapter feature. One chapter name for every
    book, or {file_name: chapter} — a chapter per book (books missing from it are searched whole).
    None (default): today's exact behavior, completely untouched — plain
    top-k similarity search across the whole book. A chapter name:
    retrieval filters to that chapter's tagged chunks FIRST, then ranks by
    similarity WITHIN that subset — not "take the global top-k, then
    discard whichever ones aren't in this chapter," which would miss
    genuinely relevant chapter content that just didn't make the
    UNFILTERED top-k. See the retrieval loop below for how this is done
    without any special FAISS index type (a plain flat index already
    scores every vector regardless of k — see the size/score discussion
    earlier in this project — so retrieving everything, filtering, then
    truncating to k achieves a correct "filter-then-rank" without needing
    metadata-aware search support FAISS's basic API doesn't have).

    use_google_search — Part 4's external sourcing. Only takes effect
    when chapter is also set (this is specifically the "AI teacher"
    experience, not a general RAG option) and only for Gemini models —
    see invoke_tracked's docstring for the real, separately-billed cost
    caveat this carries. The response's "external_sources_used" flag
    tells the caller definitively whether grounding actually applied
    (e.g. it's silently False for a non-Gemini model even if requested),
    so the UI can show the cost warning only when it's actually true.
    """
    if not vectorstores:
        return {"answer": "", "sources": [], "error": "No book-review indexes loaded."}
    if not question.strip():
        return {"answer": "", "sources": [], "error": "Please enter a question."}

    # Caller can pass a pre-computed question_vector (see routers/query.py's
    # RAG batch loop, which embeds the question ONCE and reuses it across
    # every batch — this function used to re-embed the identical question
    # on every batch call, doubling/tripling real embedding API calls for
    # no reason and adding avoidable rate-limit pressure as book count grows).
    if question_vector is None:
        try:
            question_vector = embed_query_paced(search_question or question)
        except Exception as ex:
            err = str(ex).lower()
            if "resource_exhausted" in err or "429" in err:
                return {"answer": "", "sources": [], "error": "Embedding rate limit reached. Please wait and retry."}
            return {"answer": "", "sources": [], "error": f"Embedding error: {ex}"}

    meta_by_file = {m[ReviewField.FILE_NAME]: m for m in review_meta}
    all_docs, used_sources = [], {}
    rerank_on = bool(rerank_model) and rerank_model != RERANK_OFF
    keep_n = k   # chunks pulled per book ("Chunks pulled per Query")

    for file_name, vs in vectorstores.items():
        # chapter: one name for every book, or {file_name: chapter} (a chapter per book; a book
        # missing from it is searched whole).
        book_chapter = chapter.get(file_name) if isinstance(chapter, dict) else chapter
        try:
            if book_chapter:
                # Retrieve EVERYTHING in this book's index (a flat FAISS
                # index already scores every vector regardless of k — see
                # earlier project discussion), so no chapter-matching
                # chunk gets missed just because it wasn't in the
                # unfiltered top-k. FAISS always returns results sorted
                # by score (closest first), and filtering preserves that
                # order, so truncating the FILTERED list to k afterward
                # gives the correctly-ranked top-k WITHIN the chapter.
                search_k = getattr(getattr(vs, "index", None), "ntotal", None) or k
            else:
                search_k = keep_n
            # with_score returns (Document, distance) pairs — lower distance
            # = more similar (Euclidean/L2, this index's default metric).
            # Always fetches k regardless of relevance; RETRIEVAL_SCORE_THRESHOLD
            # (if set) then drops any that scored worse than "good enough",
            # rather than always padding out to exactly k with filler.
            if search_type == "mmr":
                # MMR picks keep_n varied chunks from a wider pool. With a chapter, the pool is the
                # whole index filtered to that chapter, so chapter chunks outside the unfiltered top
                # results still count (the same filter-then-rank idea as below).
                fetch_k = search_k if book_chapter else mmr_pool_size(keep_n)
                scored_docs = vs.max_marginal_relevance_search_with_score_by_vector(
                    question_vector, k=keep_n, fetch_k=fetch_k, lambda_mult=1 - variety_pct / 100,
                    filter={"chapter": book_chapter} if book_chapter else None)
            else:
                scored_docs = vs.similarity_search_with_score_by_vector(question_vector, k=search_k)
                if book_chapter:
                    scored_docs = [(doc, score) for doc, score in scored_docs
                                  if doc.metadata.get("chapter") == book_chapter][:keep_n]
            for doc, score in scored_docs:
                # FAISS returns scores as numpy.float32, not a native
                # Python float — Pydantic's JSON serializer has no idea
                # how to handle that type at all and throws a 500 the
                # moment this reaches the job-result response (confirmed
                # directly: "Unable to serialize unknown type:
                # <class 'numpy.float32'>"). Converting here, once, at the
                # source, means every downstream use (comparison, log,
                # storage in retrieval_scores) already has a plain float.
                score = float(score)
                doc.metadata.setdefault("source", file_name)
                doc.metadata["_retrieval_score"] = score
                if RETRIEVAL_SCORE_THRESHOLD is not None and score > RETRIEVAL_SCORE_THRESHOLD:
                    logger.info("Dropped chunk from %s: score=%.4f exceeds threshold=%.4f",
                               file_name, score, RETRIEVAL_SCORE_THRESHOLD)
                    _log_retrieval_score(question, file_name, score, kept=False, context=doc.page_content)
                    continue
                # DEBUG, not INFO — this fires once per retrieved chunk on
                # EVERY query, so at INFO it would flood production logs
                # forever. Bump logging to DEBUG temporarily when you
                # actually want to see these numbers for calibration.
                logger.debug("Retrieved chunk from %s: score=%.4f", file_name, score)
                _log_retrieval_score(question, file_name, score, kept=True, context=doc.page_content)
                all_docs.append(doc)
        except Exception as ex:
            logger.warning("Retrieval failed for %s: %s", file_name, ex)

    if not all_docs:
        return {"answer": "", "sources": [], "error": "No relevant passages found. Try rephrasing your question."}

    pulled_count = len(all_docs)
    rerank_used, rerank_note, rerank_raw = RERANK_OFF, "", ""
    # "Max passages sent to the AI": a cap on the TOTAL passages (all books together).
    # With a ranking method selected, ranking always runs (no "enough room" skip);
    # the cap, when set, then keeps only the best.
    cap = max_passages
    if rerank_on or (cap is not None and len(all_docs) > cap):
        if rerank_on:
            outcome = rerank(search_question or question, [d.page_content for d in all_docs], rerank_model, session_id,
                             prices=service_prices)
            if rank_key_for(outcome.used) == "cohere":      # Gemini's own call is already in the log
                log_usage(session_id, f"Rerank ({rank_label(service_prices, outcome.used)})", outcome.tokens_in, 0,
                          outcome.elapsed_s, estimated=True, cost_usd=outcome.cost_usd)
            if outcome.cost_usd > 0 and db is not None and email:
                charge_wallet(db, email, outcome.cost_usd, kind="rerank",
                              label=f"Rerank:{rank_label(service_prices, rerank_model)}",
                              detail=rerank_model)
            rerank_used, rerank_note, rerank_raw = outcome.used, outcome.note, outcome.raw
            if outcome.scores:
                for doc, sc in zip(all_docs, outcome.scores):
                    doc.metadata["_rerank_score"] = float(f"{sc:.3g}")   # 3 significant digits: tiny scores stay visible (not rounded to 0)
                # sorted() is stable: equal scores keep FAISS (similarity) order.
                all_docs = sorted(all_docs, key=lambda x: -x.metadata["_rerank_score"])[:cap]  # [:None] keeps all
            elif cap is not None:   # ranking failed: closest by similarity
                all_docs = sorted(all_docs, key=lambda x: x.metadata.get("_retrieval_score", 0.0))[:cap]
        else:
            # No ranking method: keep the best by similarity (FAISS distance, lower = closer).
            all_docs = sorted(all_docs, key=lambda x: x.metadata.get("_retrieval_score", 0.0))[:cap]

    context_parts, sent_passages = [], []
    for doc in all_docs:
        src    = doc.metadata.get("source", "Unknown")
        meta   = meta_by_file.get(src, {})
        title  = meta.get(ReviewField.TITLE,  doc.metadata.get("title",  src))
        author = meta.get(ReviewField.AUTHOR, doc.metadata.get("author", "Unknown"))
        date   = meta.get(ReviewField.DATE,   doc.metadata.get("date",   "Unknown"))
        context_parts.append(f"[Book: {title} | Author: {author} | Date: {date}]\n{doc.page_content.strip()}")
        sent_passages.append({
            "order": len(sent_passages) + 1, "file_name": src, "book": title, "author": author,
            "text": doc.page_content.strip(),
            "chars": len(doc.page_content.strip()),   # full length, before any ranker truncation
            "ranker_truncated": len(" ".join(doc.page_content.split())) > RERANK_PASSAGE_CHARS,
            "similarity_score": round(doc.metadata.get("_retrieval_score", 0.0), 4),  # FAISS distance, lower = closer
            "rerank_score": doc.metadata.get("_rerank_score"),                        # 0-1, higher = better; None if not ranked
        })
        entry = used_sources.setdefault(src, {"file_name": src, "title": title, "author": author,
                                              "date": date, "retrieval_scores": [], "rerank_scores": []})
        # Exposed here (not just logged) so scores are visible directly in
        # the app's response — useful for calibrating
        # RETRIEVAL_SCORE_THRESHOLD without needing to touch logging config.
        # Lower = more similar (Euclidean/L2, this index's distance metric).
        entry["retrieval_scores"].append(round(doc.metadata.get("_retrieval_score", 0.0), 4))
        if "_rerank_score" in doc.metadata:
            entry["rerank_scores"].append(doc.metadata["_rerank_score"])

    # Part 4 — teacher persona swaps in INSTEAD of the standard prompt when
    # a chapter is selected (Part 3), not in addition to it. Grounding
    # only actually applies for Gemini models (see invoke_tracked); the
    # note about it is only included in the prompt when it's genuinely
    # going to take effect, so the model isn't told it has a capability
    # that was silently dropped for this particular model_id.
    is_gemini = bool(model_id) and model_id.startswith("google_genai:")
    grounding_will_apply = use_google_search and bool(chapter) and is_gemini

    if chapter:
        if isinstance(chapter, dict):
            names = [(meta_by_file.get(f, {}).get(ReviewField.TITLE) or f, c) for f, c in chapter.items()]
            scope = (f'one chapter: "{names[0][1]}"' if len(names) == 1 else
                     "these chapters, one per book: " + "; ".join(f'"{c}" ({t})' for t, c in names))
        else:
            scope = f'one chapter: "{chapter}"'
        prompt = f"{_TEACHER_SYSTEM_PROMPT}\n\n" + format_history(history) + _TEACHER_USER_TEMPLATE.format(
            question=question, chapter=scope,
            context="\n\n---\n\n".join(context_parts),
            grounding_note=_GROUNDING_NOTE if grounding_will_apply else "",
        )
    else:
        prompt = f"{_SYSTEM_PROMPT}\n\n" + format_history(history) + _USER_TEMPLATE.format(
            question=question, context="\n\n---\n\n".join(context_parts)
        )

    try:
        response = invoke_tracked(llm, prompt, session_id, label="ReviewQuery",
                                  db=db, email=email, model_id=model_id, user_max_tokens=max_tokens,
                                  use_google_search=grounding_will_apply, thinking=thinking,
                                  want_reasoning=True)
        answer = extract_text(response.content).strip()
        cut_note = truncation_note(truncation_of(response))
        reasoning_text = reasoning_summary(response)
        retried_note = (getattr(response, "response_metadata", None) or {}).get("retried_note", "")
        web_citations = _extract_web_citations(response) if grounding_will_apply else []
        if web_citations:
            # Best-effort — grounding worked and the answer is already
            # produced at this point; a logging failure here shouldn't
            # turn a successful query into a failed one.
            save_grounding_citations(db, email, question, web_citations)
    except InsufficientBalanceError as ex:
        return {"answer": "", "sources": [], "error": str(ex)}
    except Exception as ex:
        # Log the REAL raw error before returning a friendly message — this
        # was previously swallowed entirely, meaning the only place the
        # actual cause of a failure existed was in a terminal scrollback
        # that had usually already moved on by the time anyone looked.
        # This is now the single unmissable place to check what genuinely
        # went wrong, regardless of which friendly-message branch fires
        # below (or whether the message-matching missed a phrasing variant
        # entirely, in which case this log line is the ONLY way to find out).
        logger.exception("query() failed for model_id=%s", model_id)
        err = str(ex).lower()
        # Raw detail is appended directly into the JSON error field — the
        # terminal log line above has proven unreliable to actually observe
        # in practice (missed across multiple restarts), but the browser's
        # Network tab response body has proven reliable, so put the real
        # cause somewhere it's guaranteed to be visible.
        raw_detail = str(ex)[:400]
        if _is_rate_limit_error(ex):
            return {"answer": "", "sources": [],
                    "error": f"API rate limit reached. Please wait and retry. [raw: {raw_detail}]"}
        if "api key" in err or "authentication" in err:
            return {"answer": "", "sources": [],
                    "error": f"Invalid or missing API key. [raw: {raw_detail}]"}
        if "timeout" in err:
            return {"answer": "", "sources": [],
                    "error": f"Request timed out. Please try again. [raw: {raw_detail}]"}
        return {"answer": "", "sources": [], "error": f"AI error: {ex}"}

    if not answer and cut_note:
        return {"answer": "", "sources": [], "error": cut_note}
    return {"answer": answer, "sources": list(used_sources.values()), "error": "",
            "notes": [n for n in (cut_note, retried_note) if n],
            "reasoning": reasoning_text,
            "external_sources_used": grounding_will_apply, "web_citations": web_citations,
            "rerank_used": rerank_used, "rerank_note": rerank_note,
            "search_question": search_question or question, "prompt": prompt, "passages": sent_passages, "pulled_count": pulled_count,
            "rerank_raw": rerank_raw}


def parse_answer_to_blocks(answer: str) -> list[dict]:
    """
    Structured replacement for the Streamlit HTML renderer. Returns a list of
    {"type": "title"|"section"|"quote"|"text", ...fields} for the frontend
    to render with its own components.

    Markdown syntax is stripped from every block's text content (title,
    section heading, quote, and plain text) — AnswerBlocks.jsx renders
    plain strings with no markdown parsing, so raw **/*/# characters would
    otherwise show up literally on screen (a real, observed issue) despite
    the prompt asking for plain text.
    """
    blocks = []
    for line in answer.split("\n"):
        stripped = line.strip()
        if not stripped:
            continue
        m = TITLE_RE.match(stripped)
        if m:
            blocks.append({"type": "title", "title": strip_markdown_syntax(m.group(1).strip()),
                          "date": strip_markdown_syntax(m.group(2).strip())})
            continue
        m = SECTION_RE.match(stripped)
        if m:
            blocks.append({"type": "section", "number": m.group(1),
                          "heading": strip_markdown_syntax(m.group(2).strip())})
            continue
        m = QUOTE_RE.match(stripped)
        if m:
            blocks.append({"type": "quote", "text": strip_markdown_syntax(m.group(1).rstrip('"'))})
            continue
        blocks.append({"type": "text", "text": strip_markdown_syntax(stripped)})
    return blocks
