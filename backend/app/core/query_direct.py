"""
BookReview API — app/core/query_direct.py
────────────────────────────────────────────
Ported from source/query_reviews_direct.py. Same per-PDF direct-query logic;
the HTML renderer is replaced with parse_answer_to_blocks() (shared with
query_engine.py) so the frontend renders results with its own components.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Generator

from app.config import BOOKS_DIR, ReviewField
from app.core.embedder import extract_text_from_pdf, _is_rate_limit_error
from app.core.firebase_client import get_review_meta
from app.core.llm_response import extract_text
from app.core.token_tracker import InsufficientBalanceError, invoke_tracked, truncation_note, truncation_of

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
You are an expert literary critic and book review analyst.
You will be given the full text of a single book review and a question about it.
Answer only from the content of this review.
Be factual, concise, and structured.
If the answer is not present in the review, reply with exactly: NOT_FOUND
"""

_USER_TEMPLATE = """\
Question: {question}

Review Text:
{review_text}

Answer the question using evidence from this review.
Quote relevant lines directly.
Keep the answer focused and no longer than necessary.
"""


def query_single_pdf(pdf_path: str, question: str, llm, session_id: str,
                     db=None, email: str | None = None, model_id: str | None = None) -> dict:
    file_name = os.path.basename(pdf_path)
    text = extract_text_from_pdf(pdf_path)
    if not text:
        return {"file_name": file_name, "title": Path(file_name).stem, "author": "Unknown",
                "date": "Unknown", "answer": "", "skipped": False,
                "error": "Could not extract text (may be a scanned PDF)."}

    # Title/author/date come from Firestore — whatever the admin entered via
    # Add Book — instead of re-extracting via an LLM on every single direct
    # query, which was both wasteful (a real API call purely for a display
    # label, on every query) and unnecessary now that this metadata is
    # always admin-supplied. Falls back to filename/Unknown only for a PDF
    # that was never actually added through the app (e.g. dropped directly
    # into the books folder), so this never crashes on a missing record.
    meta = get_review_meta(db, file_name) if db else None
    title = (meta or {}).get(ReviewField.TITLE) or Path(file_name).stem.replace("_", " ").title()
    author = (meta or {}).get(ReviewField.AUTHOR) or "Unknown"
    date = (meta or {}).get(ReviewField.DATE) or "Unknown"
    prompt = f"{_SYSTEM_PROMPT}\n\n" + _USER_TEMPLATE.format(question=question, review_text=text[:12000])

    try:
        response = invoke_tracked(llm, prompt, session_id, label=f"DirectQuery:{file_name[:30]}",
                                  db=db, email=email, model_id=model_id)
        answer = extract_text(response.content).strip()
        cut = truncation_note(truncation_of(response))
        if cut:
            answer = f"{answer}\n\n⚠️ {cut}" if answer else f"⚠️ {cut}"
    except InsufficientBalanceError as ex:
        return {"file_name": file_name, "title": title, "author": author, "date": date,
                "answer": "", "skipped": False, "error": str(ex)}
    except Exception as ex:
        logger.exception("query_single_pdf() failed for %s (model_id=%s)", file_name, model_id)
        err = str(ex).lower()
        raw_detail = str(ex)[:400]
        if _is_rate_limit_error(ex):
            msg = f"API rate limit reached — skipped. [raw: {raw_detail}]"
        elif "api key" in err or "authentication" in err:
            msg = f"Invalid or missing API key. [raw: {raw_detail}]"
        elif "timeout" in err:
            msg = f"Request timed out. [raw: {raw_detail}]"
        else:
            msg = f"AI error: {ex}"
        return {"file_name": file_name, "title": title, "author": author, "date": date,
                "answer": "", "skipped": False, "error": msg}

    skipped = answer.strip().upper().startswith("NOT_FOUND")
    return {"file_name": file_name, "title": title, "author": author, "date": date,
            "answer": "" if skipped else answer, "skipped": skipped, "error": ""}


def query_all_pdfs(question: str, llm, session_id: str,
                    selected_files: list[str] | None = None,
                    db=None, email: str | None = None, model_id: str | None = None) -> Generator[dict, None, None]:
    if not os.path.isdir(BOOKS_DIR):
        return
    all_pdfs = sorted(f for f in os.listdir(BOOKS_DIR) if f.lower().endswith(".pdf"))
    if selected_files:
        all_pdfs = [f for f in all_pdfs if f in selected_files]
    for file_name in all_pdfs:
        yield query_single_pdf(os.path.join(BOOKS_DIR, file_name), question, llm, session_id,
                               db=db, email=email, model_id=model_id)


def results_to_plain_text(results: list[dict]) -> str:
    parts = []
    for res in results:
        if res["error"] or res["skipped"] or not res["answer"]:
            continue
        parts.append(f'{res["title"]} by {res.get("author", "Unknown")} — {res["date"]}')
        parts.append(res["answer"])
        parts.append("")
    return "\n".join(parts)
