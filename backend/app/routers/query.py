from __future__ import annotations

import math
import os
import time

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import MAX_CHAPTER_BOOKS, RETRIEVAL_K, RETRIEVAL_SEARCH_TYPES, ReviewField
from app.core import chapter_lesson, query_engine
from app.core.embedder import embed_query_paced, load_vectorstores, vectorstore_load_error
from app.config import EMBEDDING_MODEL
from app.core.billing import (MissingPriceError, embedding_cost_usd, get_service_prices,
                              rank_label, require_embed_price, require_rank_price)
from app.core.reranker import availability
from app.core.token_tracker import log_usage
from app.core.firebase_client import (list_model_pricing, charge_wallet, get_all_review_meta, get_llm, get_model_pricing,
                                      get_wallet_balance, init_firebase)
from app.deps import get_current_user, get_session_id
from app.jobs import create_job, run_in_background, update_progress
from app.models.schemas import JobStatusResponse, RagQueryRequest

router = APIRouter(prefix="/query", tags=["query"])

_BATCH_SIZE  = 3


def _thinking_for(choice: str | None, task: str, keep_auto: bool = False) -> str | None:
    """Sidebar "Thinking level" → the level for this call. "auto" = config.THINKING_LEVELS[task]
    (passed through as "auto" when the callee resolves it itself), "default" = model default (None)."""
    from app.config import THINKING_LEVELS
    choice = (choice or "auto").strip()
    if choice.lower() == "auto":
        return "auto" if keep_auto else THINKING_LEVELS.get(task)
    if choice.lower() == "default":
        return None
    return choice   # a level name from Masters > Thinking Levels (case kept)
_BATCH_DELAY = 1.5  # seconds between batches — eases rate-limit pressure, same as before


@router.get("/rank-options")
def rank_options(user: dict = Depends(get_current_user)):
    """The "Rank passages with" dropdown: every Rank model in Masters, and whether this server
    can run it right now (key set, package installed, ...) with the reason when it can't."""
    from app.core.billing import rank_key_for
    out = []
    for m in list_model_pricing(init_firebase()):
        if m.get("model_type") != "rank" or not rank_key_for(m.get("model_id", "")):
            continue
        ok, why = availability(m["model_id"])
        out.append({"model_id": m["model_id"], "display_name": m.get("display_name") or m["model_id"],
                    "available": ok, "reason": why})
    return out


@router.post("/rag", response_model=JobStatusResponse)
def start_rag_query(body: RagQueryRequest, user: dict = Depends(get_current_user)):
    """
    RAG query across the selected books, as a background job (batched the
    same way the Streamlit app did — a handful of books per LLM call — to
    keep prompts from growing unbounded when many books are selected).
    """
    if not body.question.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Please enter a question.")
    if not body.books:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Select at least one book.")
    if body.k is not None and not (4 <= body.k <= 200):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Chunks pulled must be between 4 and 200.")
    if (body.thinking or "auto").lower() not in ("auto", "default"):
        from app.core.thinking import allowed as _allowed_thinking, has_level as _has_level
        ok = _allowed_thinking(body.model)
        if not _has_level(body.model, body.thinking):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Thinking level '{body.thinking}' isn't enabled for this model "
                                f"(allowed: {', '.join(ok) or 'none'}). See Masters → Thinking Levels.")
    if body.history and len(body.history) > 20:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Too many earlier turns.")
    if body.search_type not in RETRIEVAL_SEARCH_TYPES:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY,
                            f"Search must be one of: {', '.join(RETRIEVAL_SEARCH_TYPES)}.")
    if not 0 <= body.variety_pct <= 100:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Variety must be between 0 and 100.")
    if body.max_passages is not None and not (4 <= body.max_passages <= 3 * 200):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Max passages sent must be between 4 and 600.")
    if body.max_passages is not None and body.max_passages < (body.k or RETRIEVAL_K):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Max passages sent cannot be lower than Chunks pulled per Query.")
    if body.max_tokens is not None and not (1000 <= body.max_tokens <= 20000):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Max Token must be between 1,000 and 20,000.")
    # A chapter per book: {file_name: chapter}. The older single `chapter` still works for one book.
    chapter_map = {f: c.strip() for f, c in (body.chapters or {}).items() if c and c.strip()}
    if not chapter_map and body.chapter:
        if len(body.books) != 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Send `chapters` (a chapter per book) to scope several books to chapters.")
        chapter_map = {body.books[0]: body.chapter}
    if chapter_map:
        if any(f not in body.books for f in chapter_map):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "A chapter was chosen for a book that isn't selected.")
        if len(body.books) > MAX_CHAPTER_BOOKS:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Chapters can be chosen when up to {MAX_CHAPTER_BOOKS} books are selected.")
    if body.whole_chapter and len(chapter_map) == 1 and len(body.books) == 1:
        body.chapter = next(iter(chapter_map.values()))
    if body.whole_chapter:
        if not body.chapter or len(body.books) != 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                               "Whole chapter lesson needs one book and one chapter selected.")
        if not (5 <= body.lesson_minutes <= 120):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Lesson length must be between 5 and 120 minutes.")
    # Backend-enforced, not just a hidden checkbox — grounding has a real,
    # separately-billed cost this app's credit system can't track (see
    # invoke_tracked's docstring), so this can't be left to a UI-only
    # restriction that anyone could bypass with a direct API call.
    use_google_search = body.use_google_search and user.get("admin") == "Y"
    retrieval_k = body.k or RETRIEVAL_K

    db = init_firebase()
    review_meta = get_all_review_meta(db)
    session_id = get_session_id(user)
    job = create_job()

    def _run():
        # One wallet for every model — stop before spending anything if it's empty.
        balance = get_wallet_balance(db, user["email"])
        if balance is not None and balance <= 0:
            raise RuntimeError(f"Your balance is ${balance:.4f}: token credit exhausted. "
                               f"Please make a payment to continue.")

        # Embed/Rank prices come only from Masters. Check everything this query will be
        # charged for BEFORE spending anything, and say exactly what's missing.
        # (A whole-chapter lesson neither embeds the question nor ranks passages.)
        service_prices = get_service_prices(db)
        if not body.whole_chapter:
            try:
                require_embed_price(service_prices)
                if body.rerank_model not in (None, "none"):
                    require_rank_price(service_prices, body.rerank_model)
            except MissingPriceError as ex:
                raise RuntimeError(str(ex))

        # Only the selected books get deserialized — see embedder.load_vectorstores.
        vectorstores = load_vectorstores(body.books)
        if not vectorstores:
            reasons = "; ".join(f"{b}: {vectorstore_load_error(b) or 'not loaded'}" for b in body.books)
            raise RuntimeError(f"None of the selected books could be searched. {reasons}")

        # Pull the admin-configured Max Token ceiling for this model (if
        # set) so init_chat_model() gets it as the model's own default —
        # invoke_tracked() still applies the tighter of this and the
        # user's remaining balance per call, but this sets a sane baseline
        # even for any code path that doesn't go through that enforcement.
        _pricing = get_model_pricing(db, body.model) or {}
        if _pricing.get("model_type", "model") != "model":
            raise RuntimeError("The selected entry is not a chat model. Pick a model of type Model.")
        llm = get_llm(body.model, max_tokens=int(_pricing.get("max_tokens", 0) or 0))

        if body.whole_chapter:
            file_name, vs = next(iter(vectorstores.items()))
            book_meta = next((m for m in review_meta if m.get(ReviewField.FILE_NAME) == file_name), {})
            lesson = chapter_lesson.build_lesson(
                body.question, file_name, vs, body.chapter, book_meta, llm, session_id,
                minutes=body.lesson_minutes, db=db, email=user["email"], model_id=body.model,
                max_tokens=body.max_tokens, include_exercises=body.include_exercises,
                thinking=_thinking_for(body.thinking, "lesson", keep_auto=True),
                progress_cb=lambda done, total, title: update_progress(
                    job.id, mode="lesson", section=done, total=total, title=title))
            return {
                **lesson,
                "blocks": query_engine.parse_answer_to_blocks(lesson["answer"]),
                "external_sources_used": False,
                "web_citations": [],
                "rerank_used": "none",
                "rerank_label": "",
                "rerank_note": "",
                "search_question": "Whole chapter, in book order (no similarity search)",
                "rerank_raw": "",
            }

        vs_items = list(vectorstores.items())
        batches = [dict(vs_items[i:i + _BATCH_SIZE]) for i in range(0, len(vs_items), _BATCH_SIZE)]

        # Embed the question ONCE, up front, and reuse the same vector for
        # every batch below — previously query_engine.query() re-embedded
        # the identical question on every batch call, doubling/tripling
        # real embedding API calls for a multi-batch query and adding
        # avoidable rate-limit pressure as book count grows.
        # Follow-up questions ("explain that more") are rewritten into a standalone search
        # query first (one small, billed AI call); the answer itself still sees the user's words.
        search_question = query_engine.rewrite_search_query(
            llm, body.question, [t.model_dump() for t in (body.history or [])], session_id,
            db=db, email=user["email"], model_id=body.model)
        _t0 = time.perf_counter()
        try:
            question_vector = embed_query_paced(search_question)
        except Exception as ex:
            err = str(ex).lower()
            msg = ("Embedding rate limit reached. Please wait and retry."
                   if "resource_exhausted" in err or "429" in err
                   else f"Embedding error: {ex}")
            raise RuntimeError(msg)
        # The embedding step is billed too (estimated tokens: ~4 characters each).
        _est = max(1, len(search_question) // 4)
        log_usage(session_id, f"Query embedding ({EMBEDDING_MODEL.split('/')[-1]})", _est, 0,
                  time.perf_counter() - _t0, estimated=True, cost_usd=embedding_cost_usd(_est, service_prices))
        charge_wallet(db, user["email"], embedding_cost_usd(_est, service_prices), kind="embedding",
                      label="QueryEmbedding", input_tokens=_est)

        merged_answer_parts: list[str] = []
        merged_sources: list[dict] = []
        batch_errors: list[str] = []
        # Only ever True/non-empty when chapter is set (which itself
        # requires exactly one book — see the validation above), so
        # there's realistically only ever one batch when either of these
        # matters — but tracked with a merge across batches for
        # correctness regardless.
        external_sources_used = False
        merged_web_citations: list[dict] = []
        rerank_used = "none"
        merged_prompts: list[dict] = []
        merged_reasoning: list[dict] = []   # reasoning summaries per batch
        merged_passages: list[dict] = []
        pulled_total = 0
        rerank_raws: list[str] = []
        rerank_notes: list[str] = []

        for i, batch in enumerate(batches):
            update_progress(job.id, batch=i + 1, total=len(batches), books=list(batch.keys()))
            try:
                result = query_engine.query(body.question, batch, review_meta, llm, session_id,
                                            db=db, email=user["email"], model_id=body.model,
                                            question_vector=question_vector, k=retrieval_k,
                                            max_tokens=body.max_tokens,
                                            chapter={f: c for f, c in chapter_map.items() if f in batch} or None,
                                            use_google_search=use_google_search,
                                            rerank_model=body.rerank_model, service_prices=service_prices,
                                            search_type=body.search_type, variety_pct=body.variety_pct,
                                            history=[t.model_dump() for t in (body.history or [])], search_question=search_question,
                                            thinking=_thinking_for(body.thinking, "query"),
                                            max_passages=(None if body.max_passages is None else
                                                          max(1, math.ceil(body.max_passages * len(batch) / len(vs_items)))))
            except Exception as ex:
                batch_errors.append(str(ex))
                continue
            if result["error"]:
                batch_errors.append(result["error"])
                # A balance error means every remaining batch will fail the
                # same way — stop burning batches (and rate-limit budget)
                # instead of looping through all of them for nothing.
                if "token" in result["error"].lower() and "please make a payment" in result["error"].lower():
                    break
            else:
                if result["answer"]:
                    merged_answer_parts.append(result["answer"])
                for note in result.get("notes", []):
                    batch_errors.append(f"Batch {i + 1}: {note}" if len(batches) > 1 else note)
                merged_sources.extend(result["sources"])
                merged_prompts.append({"batch": i + 1, "books": list(batch.keys()), "prompt": result.get("prompt", "")})
                if result.get("reasoning"):
                    merged_reasoning.append({"batch": i + 1, "books": list(batch.keys()), "text": result["reasoning"]})
                merged_passages.extend({**p_, "batch": i + 1} for p_ in result.get("passages", []))
                pulled_total += result.get("pulled_count", 0)
                if result.get("rerank_raw"):
                    rerank_raws.append(result["rerank_raw"])
                external_sources_used = external_sources_used or result.get("external_sources_used", False)
                merged_web_citations.extend(result.get("web_citations", []))
                if result.get("rerank_used", "none") != "none":
                    rerank_used = result["rerank_used"]
                if result.get("rerank_note") and result["rerank_note"] not in rerank_notes:
                    rerank_notes.append(result["rerank_note"])
            if i < len(batches) - 1:
                time.sleep(_BATCH_DELAY)

        if not merged_answer_parts:
            raise RuntimeError(batch_errors[0] if batch_errors else "No relevant passages found.")

        answer = "\n\n".join(merged_answer_parts)
        return {
            "answer": answer,
            "blocks": query_engine.parse_answer_to_blocks(answer),
            "sources": merged_sources,
            "warnings": batch_errors,
            "external_sources_used": external_sources_used,
            "web_citations": merged_web_citations,
            "rerank_used": rerank_used,
            "rerank_label": rank_label(service_prices, rerank_used),
            "rerank_note": " ".join(rerank_notes),
            "prompts": merged_prompts,
            "reasoning": merged_reasoning,
            "passages": merged_passages,
            "pulled_count": pulled_total,
            "search_question": search_question,
            "rerank_raw": "\n=====\n".join(rerank_raws),
        }

    run_in_background(job.id, _run)
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress)
