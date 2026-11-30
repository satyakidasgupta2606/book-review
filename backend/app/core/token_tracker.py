"""
BookReview API — app/core/token_tracker.py
────────────────────────────────────────────
Two responsibilities:
  1. Usage logging (per-session, in-memory) — powers the sidebar's token-
     usage display.
  2. Credit ENFORCEMENT (per-user single wallet, persisted in Firestore,
     independent of model) — before every LLM call, checks the user's
     wallet balance is positive. No upfront estimate of input token cost — the char/4
     heuristic used as a fallback elsewhere was overestimating real
     RAG-batch prompt cost and blocking calls that would have fit fine.
     Actual input/output consumption is read from the LLM's own
     usage_metadata AFTER the call and logged against that payment then.
     Output is still capped via max_tokens, converted from the payment's
     remaining DOLLAR credit into an affordable token count using the
     model's output price, so a call can't blow through what's left in
     one shot.

(RPM/TPM per-model rate limiting was added and then explicitly removed —
not in scope for now.)

Same in-memory-per-process caveat as jobs.py for the usage LOG (fine for
single-process, swap for Redis if you scale out) — but credit enforcement
itself lives in Firestore, so it's already consistent across processes.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timezone
from typing import Any

from app.config import QUERY_MAX_RETRIES, QUERY_RETRY_BASE_DELAY
from app.core.embedder import _is_rate_limit_error, _parse_retry_delay
from app.core.billing import token_cost_usd
from app.core.firebase_client import (
    charge_wallet,
    get_model_pricing,
    get_wallet_balance,
)
from app.core.llm_response import extract_text

logger = logging.getLogger(__name__)
# "reasoning" = thinking tokens. They are PART of "output" (billed as output), not extra.
_EMPTY_TOTALS = {"input": 0, "output": 0, "reasoning": 0, "total": 0, "calls": 0, "cost_usd": 0.0}


def reasoning_tokens(usage: dict | None) -> int:
    """Thinking tokens from LangChain usage_metadata (Gemini thoughts, OpenAI/Anthropic
    reasoning). 0 when the model doesn't think or the provider doesn't report it."""
    details = (usage or {}).get("output_token_details") or {}
    try:
        return max(0, int(details.get("reasoning", 0) or 0))
    except (TypeError, ValueError):
        return 0


_store: dict[str, dict] = {}
_lock = threading.Lock()


class InsufficientBalanceError(Exception):
    """Raised BEFORE an LLM call is made — no tokens were spent attempting it."""


def _get_session(session_id: str) -> dict:
    with _lock:
        if session_id not in _store:
            _store[session_id] = {"log": [], "totals": dict(_EMPTY_TOTALS)}
        return _store[session_id]


def _invoke_with_retry(llm, prompt) -> Any:
    """
    Reuses embedder.py's rate-limit detection (same RESOURCE_EXHAUSTED/429
    regex, same "retry in N s" parsing) rather than duplicating it — the
    embedding pipeline already had this resilience; the query/generation
    path never did, which is exactly what let a transient 429 immediately
    fail a user's query with no retry attempt at all. No proactive pacing/
    rate-limiting is added here (that was explicitly removed elsewhere) —
    this only reacts to an actual rate-limit error after it happens.
    """
    for attempt in range(QUERY_MAX_RETRIES + 1):
        try:
            return llm.invoke(prompt)
        except Exception as ex:
            if not _is_rate_limit_error(ex) or attempt == QUERY_MAX_RETRIES:
                raise
            delay = _parse_retry_delay(ex) or QUERY_RETRY_BASE_DELAY * (2 ** attempt)
            delay = min(delay + 3 + random.uniform(0, 3), 120)
            logger.warning("LLM call rate-limited (attempt %d/%d) — cooling down %.1fs",
                           attempt + 1, QUERY_MAX_RETRIES, delay)
            time.sleep(delay)
    raise RuntimeError("unreachable")



# ── Incomplete (cut-off) responses ──────────────────────────────────────────
# Each provider reports "stopped because it hit the output limit" differently:
#   Gemini            finish_reason = "MAX_TOKENS"
#   OpenAI chat       finish_reason = "length"
#   OpenAI Responses  status = "incomplete", incomplete_details.reason = "max_output_tokens"
#   Anthropic         stop_reason = "max_tokens"
#   Ollama            done_reason = "length"
_LIMIT_REASONS = ("max_tokens", "max_output_tokens", "length")


def hit_output_limit(response) -> bool:
    meta = getattr(response, "response_metadata", None) or {}
    reasons = [meta.get(k) for k in ("finish_reason", "stop_reason", "done_reason")]
    details = meta.get("incomplete_details") or {}
    if isinstance(details, dict):
        reasons.append(details.get("reason"))
    for r in reasons:
        r = str(r or "").lower().rsplit(".", 1)[-1]      # "FinishReason.MAX_TOKENS" → "max_tokens"
        if r in _LIMIT_REASONS:
            return True
    return False


def truncation_of(response) -> dict | None:
    """What invoke_tracked found about a cut-off response, or None when it finished normally.
    {"cap", "limited_by": "credit"|"sidebar"|"admin"|"model", "during_thinking", "reasoning",
     "retried_at": level name or None}"""
    return (getattr(response, "response_metadata", None) or {}).get("truncation")


def truncation_note(info: dict | None, what: str = "The answer") -> str:
    """A plain message for the user explaining a cut-off and what to do; "" when not cut off."""
    if not info:
        return ""
    cap = f"{info['cap']:,} tokens" if info.get("cap") else "the model's output limit"
    fix = {
        "credit": "Your remaining balance only covers this much output; top up to get full answers.",
        "sidebar": "Raise Max Token in the side panel and ask again.",
        "admin": "This is the model's Max Token in Masters; an admin can raise it.",
    }.get(info.get("limited_by"), "Try a shorter question or a higher Max Token.")
    if info.get("during_thinking"):
        retried = f" (also after retrying at {info['retried_at']} thinking)" if info.get("retried_at") else ""
        return (f"{what} wasn't written: the model used the whole output allowance ({cap}) "
                f"on thinking{retried}. Choose a lower Thinking level, or: {fix}")
    return f"{what} was cut off at the output limit ({cap}). {fix}"


# ── Reasoning summaries ─────────────────────────────────────────────────────
# Providers can return a readable summary of the model's thinking. Asking for it:
#   OpenAI   reasoning={"summary": "auto"}  (call goes through the Responses API)
#   Gemini   include_thoughts=True          ("thought summaries")
#   Anthropic/Ollama: thinking text comes back whenever thinking is on; nothing extra to ask.
def _summary_kwargs(model_id: str, thinking_kwargs: dict) -> dict:
    """thinking_kwargs plus whatever asks this provider for a reasoning summary."""
    from app.core.thinking import model_info
    info = model_info(model_id)
    if info["reasons"] is False:
        return thinking_kwargs
    kw = dict(thinking_kwargs)
    if info["provider"] == "openai":
        reasoning = {"summary": "auto"}
        if "reasoning_effort" in kw:                      # one reasoning dict, not both forms
            reasoning["effort"] = kw.pop("reasoning_effort")
        kw["reasoning"] = {**kw.get("reasoning", {}), **reasoning}
    elif info["provider"] == "google_genai":
        kw["include_thoughts"] = True
    return kw


def reasoning_summary(response) -> str:
    """The model's reasoning summary as plain text; "" when none came back.
    Reads the provider-neutral content_blocks first, then the raw shapes as a fallback
    (OpenAI {"type": "reasoning", "summary": [...]}, Gemini/Anthropic {"type": "thinking"})."""
    parts: list[str] = []
    try:
        for b in getattr(response, "content_blocks", None) or []:
            if isinstance(b, dict) and b.get("type") == "reasoning" and b.get("reasoning"):
                parts.append(str(b["reasoning"]).strip())
    except Exception:
        parts = []
    if not parts and isinstance(getattr(response, "content", None), list):
        for b in response.content:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "reasoning":
                for s in b.get("summary") or []:
                    if isinstance(s, dict) and s.get("text"):
                        parts.append(s["text"].strip())
            elif b.get("type") == "thinking" and b.get("thinking"):
                parts.append(str(b["thinking"]).strip())
    if not parts:   # Ollama and some others put it here
        rc = (getattr(response, "additional_kwargs", None) or {}).get("reasoning_content")
        if rc:
            parts.append(str(rc).strip())
    return "\n\n".join(p for p in parts if p)


def invoke_tracked(
    llm,
    prompt,
    session_id: str,
    label: str = "LLM",
    db=None,
    email: str | None = None,
    model_id: str | None = None,
    user_max_tokens: int | None = None,
    use_google_search: bool = False,
    price_fn=None,
    thinking: str | None = None,
    thinking_model_id: str | None = None,
    want_reasoning: bool = False,
    _lowered: bool = False,
) -> Any:
    """
    db/email/model_id are optional — when all three are supplied, credit
    enforcement runs; when any is missing (e.g. a system-internal call with
    no end-user billing context), this behaves exactly as before with no
    enforcement, just usage logging.

    user_max_tokens is the Sidebar's Max Token slider (1,000-20,000) — a
    per-query preference that can only ever LOWER the effective cap below
    the admin's configured ceiling, never raise it past what the admin
    allows. It's a request for "let this answer run longer," not a way to
    bypass an admin-set safety/cost limit.

    use_google_search enables Gemini's native Google Search grounding
    (Part 4 of the "AI teacher" feature) — silently a no-op for non-Gemini
    models (LangChain's google_search tool binding is Gemini-specific;
    OpenAI/Groq models don't support it at all). IMPORTANT COST CAVEAT:
    grounding is billed separately by Google, on top of normal token
    costs — this app's credit system only tracks input/output tokens, so
    a grounded call's true cost is NOT fully reflected in what gets
    deducted here. Callers must surface this to the user explicitly
    rather than let it look like ordinary token billing (see the
    "external_sources_used" flag returned by query_engine.query()).
    """
    session = _get_session(session_id)
    enforce = db is not None and email is not None and model_id is not None
    pricing: dict = {}
    cap_info = {"cap": None, "limited_by": "model"}   # which limit applies, for cut-off messages

    if enforce:
        pricing = get_model_pricing(db, model_id) or {}
        # ONE wallet for every model (see firebase_client's wallet section).
        remaining_credit = get_wallet_balance(db, email)
        if remaining_credit is None:
            raise InsufficientBalanceError("Could not read your balance. Please try again.")
        if remaining_credit <= 0:
            raise InsufficientBalanceError(
                f"Your balance is ${remaining_credit:.4f}: token credit exhausted. "
                f"Please make a payment to continue."
            )

        # Admin-configured Max Token requires > 0 (Add/Update Model
        # validation), so this should always be set for any properly
        # configured model — 2048 is only a last-resort fallback.
        admin_max_tokens = int(pricing.get("max_tokens", 0) or 0) or 2048

        # The Sidebar slider can only ever tighten this, never loosen it —
        # min(), not a replacement. A user asking for more output than the
        # admin allows just gets the admin's ceiling, same as always.
        effective_max_tokens = admin_max_tokens
        if user_max_tokens is not None and user_max_tokens > 0:
            effective_max_tokens = min(admin_max_tokens, user_max_tokens)

        # Convert the remaining DOLLAR credit into an affordable OUTPUT
        # token count using this model's output price, then cap generation
        # to whichever is smaller — the effective ceiling above, or what's
        # actually left to spend. This is what prevents a near-exhausted
        # payment from being blown through in one large response.
        output_price = float(pricing.get("output_price_usd", 0) or 0)
        output_limit = float(pricing.get("output_token_limit", 0) or 0)
        limited_by = "sidebar" if effective_max_tokens < admin_max_tokens else "admin"
        if output_price > 0 and output_limit > 0:
            affordable_output_tokens = remaining_credit / (output_price / output_limit)
            max_out = int(min(effective_max_tokens, affordable_output_tokens))
            if affordable_output_tokens < effective_max_tokens:
                limited_by = "credit"
        else:
            max_out = effective_max_tokens
        max_out = max(max_out, 1)  # never bind a non-positive max_tokens
        cap_info = {"cap": max_out, "limited_by": limited_by}

        # ChatGoogleGenerativeAI's underlying GenerateContentConfig rejects
        # "max_tokens" outright (Pydantic extra_forbidden) — its real field
        # name is "max_output_tokens". OpenAI/Groq-style integrations use
        # "max_tokens". ChatOllama (self-hosted models, e.g. Gemma 4 via
        # Ollama) doesn't recognize either top-level name — any .bind()
        # kwarg it doesn't declare itself gets forwarded verbatim to
        # ollama's own Client.chat(), and that call only accepts a nested
        # "options" dict, not a top-level "num_predict" (confirmed by
        # "Client.chat() got an unexpected keyword argument 'num_predict'"
        # when it was bound as a bare kwarg). So the Ollama branch nests it
        # under options instead. init_chat_model() picks the provider class
        # based on the model_id prefix, so branch on that same prefix here.
        # Without this, the credit-based output cap silently does nothing
        # for that provider (the bind() below is best-effort and swallows
        # the mismatch instead of raising).
        is_gemini = model_id.startswith("google_genai:")
        is_ollama = model_id.startswith("ollama:")
        if is_gemini:
            bind_kwargs = {"max_output_tokens": max_out}
        elif is_ollama:
            bind_kwargs = {"options": {"num_predict": max_out}}
        else:
            bind_kwargs = {"max_tokens": max_out}
        if use_google_search and is_gemini:
            # Gemini-only — LangChain's google_search tool binding has no
            # equivalent for OpenAI/Groq/Ollama models, so this is silently
            # skipped (not an error) for any non-Gemini model_id. See this
            # function's docstring for the real cost caveat.
            bind_kwargs["tools"] = [{"google_search": {}}]
        try:
            llm = llm.bind(**bind_kwargs)
        except Exception:
            pass  # not every LangChain chat model wrapper supports this identically — best effort

    # Lower thinking for calls that don't need deep reasoning (config.THINKING_LEVELS) —
    # thinking tokens are billed as output. If the provider rejects the setting, the call
    # is repeated once without it rather than failing.
    # Masters > Thinking Levels decides what this model allows (no entry → no setting).
    from app.core.thinking import kwargs_for as _thinking_kwargs_for
    thinking_kwargs = _thinking_kwargs_for(model_id or thinking_model_id or "", thinking)
    if want_reasoning:   # also ask for a readable reasoning summary (Reasoning button)
        thinking_kwargs = _summary_kwargs(model_id or thinking_model_id or "", thinking_kwargs)
    t0 = time.perf_counter()
    if thinking_kwargs:
        try:
            response = _invoke_with_retry(llm.bind(**thinking_kwargs), prompt)
        except InsufficientBalanceError:
            raise
        except Exception as ex:
            err = str(ex).lower()
            if not any(w in err for w in ("think", "reasoning", "effort", "budget", "summary", "thought",
                                          *(k.lower() for k in thinking_kwargs))):
                raise
            logger.warning("Thinking setting %s rejected for %s (%s) — retrying without it",
                           thinking_kwargs, model_id or thinking_model_id, str(ex)[:200])
            response = _invoke_with_retry(llm, prompt)
    else:
        response = _invoke_with_retry(llm, prompt)
    elapsed = round(time.perf_counter() - t0, 2)

    usage = getattr(response, "usage_metadata", None) or {}
    inp = int(usage.get("input_tokens", 0))
    out = int(usage.get("output_tokens", 0))
    tot = int(usage.get("total_tokens", 0))
    rsn = reasoning_tokens(usage)

    if tot == 0:
        prompt_str = prompt if isinstance(prompt, str) else str(prompt)
        # extract_text() gives an accurate character count for the estimate
        # below regardless of whether the model returned a plain string or
        # a list of content blocks — str(content) on the list form would
        # measure the length of Python's repr of that list instead of the
        # actual text, inflating/skewing the estimate.
        content_str = extract_text(response.content)
        inp = max(1, len(prompt_str) // 4)
        out = max(1, len(content_str) // 4)
        tot = inp + out
        rsn = 0
        estimated = True
    else:
        estimated = False

    # What this call cost (US$), for the sidebar's per-call and "Charged" figures. Billed
    # chat calls use the model's prices; a caller whose price lives elsewhere (the Gemini
    # reranker) passes price_fn(input, output) -> US$ instead.
    if enforce:
        cost_usd = token_cost_usd(pricing, inp, out)
    elif price_fn is not None:
        cost_usd = float(price_fn(inp, out))
    else:
        cost_usd = 0.0

    # Cut off at the output limit? Record why, so callers can tell the user what to change.
    truncation = None
    if hit_output_limit(response):
        visible = extract_text(response.content).strip()
        truncation = {**cap_info, "during_thinking": not visible, "reasoning": rsn, "retried_at": None}
        logger.warning("%s hit the output limit (%s, cap=%s, during_thinking=%s, model=%s)",
                       label, cap_info["limited_by"], cap_info["cap"], not visible, model_id)
        try:
            response.response_metadata["truncation"] = truncation
        except Exception:
            pass

    entry = {
        "label": label, "input": inp, "output": out, "reasoning": rsn, "total": tot,
        "truncated": bool(truncation),
        "elapsed_s": elapsed, "timestamp": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        "estimated": estimated, "cost_usd": cost_usd,
    }
    with _lock:
        session["log"].append(entry)
        t = session["totals"]
        t["input"] += inp
        t["output"] += out
        t["reasoning"] = t.get("reasoning", 0) + rsn
        t["total"] += tot
        t["calls"] += 1
        t["cost_usd"] += cost_usd

    if enforce:
        # Deducts the ACTUAL cost (this model's current prices x real token
        # usage) from the single wallet and writes a ledger row. Increment
        # is atomic, so concurrent calls can't lose updates; the balance can
        # dip slightly negative (usage is only known after the call), which
        # simply blocks the NEXT call until the user tops up.
        charge_wallet(db, email, cost_usd, kind="chat", label=label,
                      input_tokens=inp, output_tokens=out, detail=model_id, reasoning_tokens=rsn)

    # Ran out while still thinking (no answer at all): try once more at this model's lowest
    # thinking level, so the allowance goes to the answer. Not when the limit is the user's
    # balance (a retry would fail the same way) or when already at the lowest level.
    if truncation and truncation["during_thinking"] and not _lowered and cap_info["limited_by"] != "credit":
        from app.core.thinking import allowed as _allowed, fit as _fit
        tm = model_id or thinking_model_id or ""
        levels = _allowed(tm)
        current = (_fit(tm, thinking) or {}).get("name") if thinking else None
        if levels and current != levels[0]:
            logger.info("%s: retrying at thinking level %s after running out while thinking", label, levels[0])
            retry = invoke_tracked(llm, prompt, session_id, label=f"{label} (retry, {levels[0]} thinking)",
                                   db=db, email=email, model_id=model_id, user_max_tokens=user_max_tokens,
                                   use_google_search=use_google_search, price_fn=price_fn,
                                   thinking=levels[0], thinking_model_id=thinking_model_id,
                                   want_reasoning=want_reasoning, _lowered=True)
            later = truncation_of(retry)
            if later is not None:
                later["retried_at"] = levels[0]
            elif extract_text(retry.content).strip():
                try:
                    retry.response_metadata["retried_note"] = (
                        f"The first attempt used the whole output allowance thinking, so it was "
                        f"repeated at {levels[0]} thinking.")
                except Exception:
                    pass
            return retry

    return response


def log_usage(session_id: str, label: str, input_tokens: int, output_tokens: int = 0,
              elapsed_s: float = 0.0, estimated: bool = True, cost_usd: float = 0.0) -> None:
    """Adds one row to the sidebar's Token Usage log for a step that doesn't go through
    invoke_tracked (the query embedding, a Cohere rerank). Usage logging only —
    charging the wallet is done separately by the caller."""
    inp, out = max(0, int(input_tokens)), max(0, int(output_tokens))
    entry = {
        "label": label, "input": inp, "output": out, "reasoning": 0, "total": inp + out,
        "elapsed_s": round(elapsed_s, 2), "timestamp": datetime.now(timezone.utc).strftime("%H:%M:%S"),
        "estimated": estimated, "cost_usd": cost_usd,
    }
    session = _get_session(session_id)
    with _lock:
        session["log"].append(entry)
        t = session["totals"]
        t["input"] += inp
        t["output"] += out
        t["total"] += inp + out
        t["calls"] += 1
        t["cost_usd"] += cost_usd


def get_usage(session_id: str) -> dict:
    session = _get_session(session_id)
    with _lock:
        return {"totals": dict(session["totals"]), "log": list(reversed(session["log"][-20:]))}


def reset_usage(session_id: str) -> None:
    with _lock:
        _store[session_id] = {"log": [], "totals": dict(_EMPTY_TOTALS)}