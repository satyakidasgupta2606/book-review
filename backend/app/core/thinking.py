"""
BookReview API — app/core/thinking.py
──────────────────────────────────────
Masters > Thinking Levels. Per model:
  parameter — the keyword the level is sent under, typed by the admin exactly as the
              provider's LangChain class expects it (thinking_level, reasoning_effort,
              thinking_budget, or any new one);
  levels    — line items {name, value, order}: `name` is what the dropdowns show (and what
              config.THINKING_LEVELS refers to, case-insensitively), `value` is sent to the
              API (all digits → sent as a number, otherwise as text), `order` 1 = least thinking.

Nothing here hard-codes a provider's parameter or level names, so a new model with a new
keyword or new level names is set up in the Masters page without a code change.

Every AI call goes through kwargs_for() (inside invoke_tracked):
  - a model with no master entry gets no thinking setting (the model's own default);
  - a level name the model has is used as is;
  - any other name (e.g. config's "low" on a model whose levels are "Light"/"Deep") moves to
    the nearest level: by the usual minimal < low < medium < high scale when the model uses
    those words, otherwise the cheapest level.
"""

from __future__ import annotations

import re
import threading
import time

from app.config import REASONING_MODEL_TYPES

RESERVED = ("auto", "default", "sidebar", "keep")      # dropdown words, not level names
_NUMBER_RE = re.compile(r"-?\d+")
_SCALE = {"none": 0, "minimal": 1, "low": 2, "medium": 3, "high": 4, "xhigh": 5, "max": 6}
_CACHE_SECONDS = 60

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "by_model": {}, "flags": {}}


def normalise(entry: dict) -> dict:
    """Stored doc → {"parameter", "levels": [{name, value, order}] sorted by order}.
    Also reads the first format (levels saved as a plain list of words)."""
    raw = entry.get("levels") or []
    items = []
    for i, it in enumerate(raw, start=1):
        if isinstance(it, str):
            it = {"name": it.capitalize(), "value": it, "order": i}
        name = str(it.get("name", "")).strip()
        if not name:
            continue
        items.append({"name": name, "value": str(it.get("value", name)).strip() or name,
                      "order": int(it.get("order") or i)})
    items.sort(key=lambda x: (x["order"], x["name"].lower()))
    param = (entry.get("parameter") or "").strip()
    if param == "auto":          # saved before "Automatic (by provider)" was removed: no keyword
        param = ""               # until the admin types one (the model gets no thinking setting)
    return {"parameter": param, "levels": items}


def _load() -> dict[str, dict]:
    with _lock:
        if time.time() - _cache["at"] < _CACHE_SECONDS:
            return _cache["by_model"]
    from app.core.firebase_client import init_firebase, list_model_pricing, list_thinking_levels
    db = init_firebase()
    by_model = {}
    for r in list_thinking_levels(db):
        n = normalise(r)
        if n["levels"] and n["parameter"]:
            by_model[r["model_id"]] = n
    # "Reasoning Model" Yes/No from Add/Update Model (None = not set)
    # The same Model Id can be both a Model and a Read Pages entry: the chat Model's flag wins.
    entries = sorted((m for m in list_model_pricing(db)
                      if m.get("model_type", "model") in REASONING_MODEL_TYPES and m.get("reasoning") is not None),
                     key=lambda m: m.get("model_type") == "model")
    flags = {m["model_id"]: m.get("reasoning") for m in entries}
    with _lock:
        _cache.update(at=time.time(), by_model=by_model, flags=flags)
    return by_model


def flagged(model_id: str | None) -> bool | None:
    """The admin's "Reasoning Model" setting: True / False, or None when not set."""
    _load()
    with _lock:
        return _cache["flags"].get(model_id or "")


def clear_cache() -> None:
    with _lock:
        _cache["at"] = 0.0


def entry(model_id: str | None) -> dict | None:
    """Master levels for this model; None when not set up or marked "Reasoning Model: No"."""
    if flagged(model_id) is False:
        return None
    return _load().get(model_id or "")


def allowed(model_id: str | None) -> list[str]:
    """Level names for this model in order (least thinking first); [] = not set up."""
    e = entry(model_id)
    return [x["name"] for x in e["levels"]] if e else []


def has_level(model_id: str | None, name: str | None) -> bool:
    return bool(name) and name.lower() in {n.lower() for n in allowed(model_id)}


def fit(model_id: str | None, name: str | None) -> dict | None:
    """The master line item used for this model and requested level (None = send nothing)."""
    e = entry(model_id)
    if not e or not name:
        return None
    items = e["levels"]
    for it in items:
        if it["name"].lower() == name.lower():
            return it
    want = _SCALE.get(name.lower())
    scaled = [it for it in items if it["name"].lower() in _SCALE]
    if want is not None and scaled:
        return min(scaled, key=lambda it: (abs(_SCALE[it["name"].lower()] - want), _SCALE[it["name"].lower()]))
    return items[0]


# LangChain chat class → the provider family it talks to.
_CLASS_PROVIDER = {"ChatOpenAI": "openai", "AzureChatOpenAI": "openai", "ChatAnthropic": "anthropic",
                   "ChatGoogleGenerativeAI": "google_genai", "ChatVertexAI": "google_genai",
                   "ChatOllama": "ollama", "ChatGroq": "groq"}
_info_cache: dict[str, dict] = {}


def model_info(model_id: str) -> dict:
    """What LangChain itself knows about a model, without calling it:
    {"provider": "openai" | "google_genai" | ... | None,
     "reasons": True | False | None   (model.profile["reasoning_output"]; None = LangChain doesn't know),
     "max_output_tokens": int | None}
    init_chat_model also resolves ids without a provider prefix (e.g. "gpt-5.6-sol" → OpenAI).
    Cached per model id; any failure (package missing, unknown model) gives Nones."""
    mid = (model_id or "").strip()
    flag = flagged(mid)          # the admin's Yes/No beats LangChain's profile
    if mid in _info_cache:
        info = _info_cache[mid]
        return {**info, "reasons": flag} if flag is not None else info
    info = {"provider": None, "reasons": None, "max_output_tokens": None}
    if ":" in mid:
        info["provider"] = mid.split(":", 1)[0].lower()
    try:
        from langchain.chat_models import init_chat_model
        llm = init_chat_model(mid)
        info["provider"] = _CLASS_PROVIDER.get(type(llm).__name__, info["provider"])
        profile = getattr(llm, "profile", None) or {}
        if "reasoning_output" in profile:
            info["reasons"] = bool(profile["reasoning_output"])
        if profile.get("max_output_tokens"):
            info["max_output_tokens"] = int(profile["max_output_tokens"])
    except Exception:
        pass   # no profile data / package / key: callers fall back to the model name
    _info_cache[mid] = info
    return {**info, "reasons": flag} if flag is not None else info


def kwargs_for(model_id: str | None, name: str | None) -> dict:
    """Call-time kwargs for this model and level name; {} = no thinking setting."""
    it = fit(model_id, name)
    if not it:
        return {}
    param = entry(model_id)["parameter"]
    value: str | int = it["value"]
    if _NUMBER_RE.fullmatch(value):      # "512", "0", "-1" → numbers (token budgets and the like)
        value = int(value)
    return {param: value}
