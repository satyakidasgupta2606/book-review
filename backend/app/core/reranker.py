"""
BookReview API — app/core/reranker.py
────────────────────────────────────────────
Optional second-stage ranking of retrieved passages.

Flow (see query_engine.query): FAISS pulls a larger candidate pool per book,
rerank() scores every candidate against the question (0-1, higher = better
match), and the caller keeps the best k per book for the LLM prompt.

Methods (the keys the frontend sends as `rerank_model`):
  none    — no re-ranking; FAISS similarity order only (today's behaviour)
  gemini  — an LLM scores each passage; one extra Gemini call per ~25 passages
  cohere  — Cohere Rerank over REST (needs COHERE_API_KEY)
  bge     — local BAAI/bge-reranker-base cross-encoder (needs sentence-transformers)

If the chosen method cannot run for ANY reason (missing key, missing package,
network or quota error, malformed model output) rerank() returns no scores
(used="none") and says so in RerankOutcome.note; the caller then keeps the
passages in similarity order — a failed reranker must never fail the query.

Heavy imports (langchain, torch, firebase) are done lazily inside the
functions that need them, so importing this module is cheap and safe.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass

from app.core.billing import rank_cost_usd, rank_key_for, rank_label, require_rank_price
from app.config import (
    COHERE_API_KEY,
    RERANK_BGE_BATCH,
    RERANK_BGE_DEVICE,
    RERANK_BGE_MIN_FREE_MB,
    RERANK_BGE_THREADS,
    RERANK_GEMINI_BATCH,
    RERANK_PASSAGE_CHARS,
)

logger = logging.getLogger(__name__)

RERANK_OFF = "none"

@dataclass
class RerankOutcome:
    scores: list[float]   # one 0-1 score per input passage, same order; [] if the method failed
    used: str             # Masters model id that produced the scores ("none" if ranking failed)
    note: str = ""        # non-empty when a fallback happened (shown to the user)
    tokens_in: int = 0     # estimated input tokens sent (Cohere/BGE; Gemini's real usage is logged by invoke_tracked)
    elapsed_s: float = 0.0
    cost_usd: float = 0.0  # what the attempt cost, to be deducted from the user's wallet
                           # (counts calls that were paid for even if the method then fell back)
    raw: str = ""          # the ranker's raw reply (Gemini) — shown in the Passage popup for debugging


def _clip(text: str) -> str:
    text = " ".join(text.split())
    return text[:RERANK_PASSAGE_CHARS]


# ─── Gemini (LLM scoring) ────────────────────────────────────────────────────

_SCORE_PROMPT = """\
You are ranking passages by how useful they are for answering a question.

Question: {question}

Rate every passage with an integer from 0 to 10:
10 = directly answers the question; 7-9 = strongly relevant (key facts, arguments or examples \
on the question's topic); 4-6 = partly relevant or useful background; 1-3 = only loosely related; \
0 = unrelated.
Rate RELATIVE to the other passages: use the whole range, and give the most useful passage the \
highest score even if none answers the question completely. Do not give every passage the same score.
Reply ONLY with a JSON array with one object per passage, using the passage numbers shown in [ ]:
[{{"n": 1, "score": 7}}, {{"n": 2, "score": 3}}, ...]
Exactly {n} objects. No words, no markdown, no code fences.

Passages:
{passages}
"""


def _parse_score_array(text: str, n: int) -> list[float]:
    """Pulls the grades out of an LLM reply (code fences / a sentence of chatter are tolerated).
    Accepts [{"n": 1, "score": 7}, ...] — matched to passages by their number, so a skipped or
    re-ordered row can't shift the scores — or a plain array of n numbers. Grades are 0-10;
    returns n scores on 0-1. Raises ValueError if anything is missing or malformed."""
    cleaned = re.sub(r"```(?:json)?", "", text)
    m = re.search(r"\[.*\]", cleaned, flags=re.DOTALL)
    if not m:
        raise ValueError("no JSON array in reply")
    arr = json.loads(m.group(0))
    if not isinstance(arr, list) or len(arr) != n:
        raise ValueError(f"expected {n} scores, got {len(arr) if isinstance(arr, list) else 'non-list'}")

    def grade(v) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("non-numeric score in reply")
        return float(min(10.0, max(0.0, v))) / 10.0

    if arr and all(isinstance(x, dict) for x in arr):
        out: dict[int, float] = {}
        for row in arr:
            idx = row.get("n")
            if isinstance(idx, bool) or not isinstance(idx, int) or not 1 <= idx <= n or idx in out:
                raise ValueError(f"bad or repeated passage number {idx!r}")
            out[idx] = grade(row.get("score", row.get("case")))
        return [out[i] for i in range(1, n + 1)]
    return [grade(v) for v in arr]


def gemini_scores(question: str, passages: list[str], session_id: str, meter: list[float],
                  prices: dict | None = None, trace: list | None = None, model_id: str = "") -> list[float]:
    # Lazy: these pull in firebase/langchain, which this module shouldn't need to import.
    from app.core.firebase_client import get_llm
    from app.core.llm_response import extract_text
    from app.core.token_tracker import invoke_tracked

    entry = require_rank_price(prices or {}, model_id)   # no price in Masters -> don't call (or pay for) anything
    llm = get_llm(entry["model"])                         # the model comes from the Masters entry picked in the dropdown
    scores: list[float] = []
    for start in range(0, len(passages), RERANK_GEMINI_BATCH):
        group = passages[start:start + RERANK_GEMINI_BATCH]
        numbered = "\n\n".join(f"[{i + 1}] {_clip(p)}" for i, p in enumerate(group))
        prompt = _SCORE_PROMPT.format(question=question, n=len(group), passages=numbered)
        last_err: Exception | None = None
        for _attempt in range(2):                       # one retry on malformed output
            # No db/email/model_id here on purpose: usage is logged to the session's
            # token panel, and the cost is reported via `meter` so rerank()'s caller
            # deducts it from the wallet at the rerank price (not the chat-model price).
            resp = invoke_tracked(llm, prompt, session_id, label="Rerank (Gemini)",
                                 price_fn=lambda i, o: rank_cost_usd(model_id, prices, 1, i, o))
            usage = getattr(resp, "usage_metadata", None) or {}
            in_tok = int(usage.get("input_tokens", 0)) or max(1, len(prompt) // 4)
            out_tok = int(usage.get("output_tokens", 0)) or max(1, len(extract_text(resp.content)) // 4)
            meter.append(rank_cost_usd(model_id, prices, 1, in_tok, out_tok))     # paid even if the reply is unusable
            reply = extract_text(resp.content)
            logger.info("Gemini rerank reply (%d passages): %s", len(group), reply[:500])
            if trace is not None:
                trace.append(reply[:2000])
            try:
                scores.extend(_parse_score_array(reply, len(group)))
                break
            except ValueError as ex:
                last_err = ex
        else:
            raise ValueError(f"Gemini returned unusable scores ({last_err})")
    return scores


# ─── Cohere (REST) ───────────────────────────────────────────────────────────

_COHERE_URL = "https://api.cohere.com/v2/rerank"
_COHERE_BATCH = 500


def cohere_scores(question: str, passages: list[str], session_id: str, meter: list[float],
                  prices: dict | None = None, trace: list | None = None, model_id: str = "") -> list[float]:
    entry = require_rank_price(prices or {}, model_id)
    if not COHERE_API_KEY:
        raise RuntimeError("COHERE_API_KEY is not set on the server")
    import requests

    scores = [0.0] * len(passages)
    for start in range(0, len(passages), _COHERE_BATCH):
        group = passages[start:start + _COHERE_BATCH]
        resp = requests.post(
            _COHERE_URL,
            headers={"Authorization": f"Bearer {COHERE_API_KEY}",
                     "Content-Type": "application/json", "Accept": "application/json"},
            json={"model": entry["model"], "query": question,
                  "documents": [_clip(p) for p in group], "top_n": len(group)},
            timeout=30,
        )
        if resp.status_code == 200:
            meter.append(rank_cost_usd(model_id, prices, 1,
                                       (len(question) + sum(len(_clip(p)) for p in group)) // 4))
        if resp.status_code != 200:
            raise RuntimeError(f"Cohere HTTP {resp.status_code}: {resp.text[:160]}")
        results = resp.json().get("results") or []
        if len(results) != len(group):
            raise RuntimeError(f"Cohere returned {len(results)} results for {len(group)} passages")
        for r in results:
            scores[start + int(r["index"])] = float(r["relevance_score"])
    return scores


# ─── BGE (local cross-encoder) ───────────────────────────────────────────────

_bge_lock = threading.Lock()
_bge_models: dict = {}
_bge_errors: dict = {}      # model name -> why loading failed (so a broken model isn't retried on every question)


def _check_free_memory() -> None:
    """Loading torch + the model needs ~2-3 GB of free RAM. On a machine that is already
    full (e.g. a local LLM is loaded) it can freeze the whole computer or kill the server,
    so refuse up front — the query then keeps similarity order with a clear note."""
    if RERANK_BGE_MIN_FREE_MB <= 0:
        return
    try:
        import psutil
        free_mb = psutil.virtual_memory().available / (1024 * 1024)
    except Exception:
        return                                   # can't measure -> don't block
    if free_mb < RERANK_BGE_MIN_FREE_MB:
        raise RuntimeError(f"not enough free memory to load the BGE model "
                           f"({free_mb:,.0f} MB free, needs about {RERANK_BGE_MIN_FREE_MB:,} MB)")


def _load_bge(model_name: str):
    with _bge_lock:
        if model_name not in _bge_models:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as ex:
                raise RuntimeError("sentence-transformers is not installed on the server") from ex
            if model_name in _bge_errors:
                raise RuntimeError(f"BGE model {model_name} could not be loaded earlier ({_bge_errors[model_name]}); "
                                   f"fix it and restart the backend")
            _check_free_memory()          # not cached: memory may free up later
            try:
                import torch
                torch.set_num_threads(max(1, RERANK_BGE_THREADS))   # don't let torch take every core
            except Exception:
                pass
            logger.info("Loading BGE reranker %s on %s (first use downloads the model)",
                        model_name, RERANK_BGE_DEVICE)
            try:
                _bge_models[model_name] = CrossEncoder(model_name, max_length=512,
                                                    device=None if RERANK_BGE_DEVICE.lower() in ("", "auto") else RERANK_BGE_DEVICE)
            except Exception as ex:           # bad model name, no network for the first download, ...
                _bge_errors[model_name] = " ".join(str(ex).split())[:200]
                raise RuntimeError(f"BGE model {model_name} could not be loaded: {ex}") from ex
        return _bge_models[model_name]


def bge_scores(question: str, passages: list[str], session_id: str, meter: list[float],
               prices: dict | None = None, trace: list | None = None, model_id: str = "") -> list[float]:
    entry = require_rank_price(prices or {}, model_id)
    model = _load_bge(entry["model"])
    pairs = [(question, _clip(p)) for p in passages]
    raw = [float(s) for s in model.predict(pairs, batch_size=max(1, RERANK_BGE_BATCH), show_progress_bar=False)]
    meter.append(rank_cost_usd(model_id, prices, 1, sum(len(q) + len(c) for q, c in pairs) // 4))   # 0 unless the admin priced it
    if any(s < 0.0 or s > 1.0 for s in raw):            # raw logits → probability
        raw = [1.0 / (1.0 + math.exp(-max(-60.0, min(60.0, s)))) for s in raw]
    return raw


# ─── availability (for the dropdown) ─────────────────────────────────────────

def availability(model_id: str) -> tuple[bool, str]:
    """Can this Rank model run on this server right now? (ok, short reason when not)."""
    key = rank_key_for(model_id)
    if key == "bge":
        import importlib.util
        try:
            if importlib.util.find_spec("sentence_transformers") is None:
                return False, "sentence-transformers is not installed on the server"
        except Exception:
            return False, "sentence-transformers is not installed on the server"
        model = model_id.split(":", 1)[1]
        if model in _bge_errors:
            return False, f"could not load the model: {_bge_errors[model]}"
        return True, ""
    if key == "cohere":
        return (True, "") if COHERE_API_KEY else (False, "COHERE_API_KEY is not set on the server")
    if key == "gemini":
        return (True, "") if os.getenv("GOOGLE_API_KEY") else (False, "GOOGLE_API_KEY is not set on the server")
    return False, "Model Id must start with cohere:, bge: or google_genai:"


# ─── dispatcher ──────────────────────────────────────────────────────────────

_METHODS = {
    "gemini": gemini_scores,
    "cohere": cohere_scores,
    "bge": bge_scores,
}


def _short(ex: Exception) -> str:
    return " ".join(str(ex).split())[:140] or ex.__class__.__name__


def rerank(question: str, passages: list[str], model_id: str, session_id: str,
           prices: dict | None = None) -> RerankOutcome:
    """Scores passages with the Masters Rank model `model_id` (its id prefix picks the method). Never raises: any failure returns
    no scores (similarity order is kept) with an explanatory note."""
    if not passages:
        return RerankOutcome([], model_id)
    label = rank_label(prices, model_id)
    fn = _METHODS.get(rank_key_for(model_id) or "")
    if fn is None:
        return RerankOutcome([], "none", f"Unknown ranking model '{model_id}'; kept similarity order.")
    # Each distinct passage is scored once (the same text can come back from more than one
    # book/search); its score is then copied to every copy.
    uniq: dict[str, int] = {}
    order: list[int] = []
    unique_passages: list[str] = []
    for p in passages:
        key = " ".join(p.split())
        if key not in uniq:
            uniq[key] = len(unique_passages)
            unique_passages.append(p)
        order.append(uniq[key])
    meter: list[float] = []
    trace: list[str] = []
    t0 = time.perf_counter()
    try:
        unique_scores = fn(question, unique_passages, session_id, meter, prices, trace, model_id)
        if len(unique_scores) != len(unique_passages) or any(not math.isfinite(s) for s in unique_scores):
            raise ValueError("reranker returned the wrong number of scores")
        scores = [float(min(1.0, max(0.0, unique_scores[i]))) for i in order]
        note = ""
        if len(scores) > 1 and max(scores) == min(scores):
            note = (f"{label} gave every passage the same score "
                    f"({scores[0]:g}), so the order is unchanged.")
        return RerankOutcome(scores, model_id, note, cost_usd=sum(meter),
                             tokens_in=(len(question) + sum(len(_clip(p)) for p in unique_passages)) // 4,
                             elapsed_s=time.perf_counter() - t0, raw="\n---\n".join(trace))
    except Exception as ex:
        logger.warning("Reranker %r failed (%s); falling back to similarity order", model_id, ex, exc_info=True)
        return RerankOutcome(
            [], "none",
            f"{label} could not run ({_short(ex)}); kept similarity order instead.",
            cost_usd=sum(meter), raw="\n---\n".join(trace),
        )
