"""
BookReview API — app/core/billing.py
────────────────────────────────────────────
Single-wallet billing helpers: top-up maths and the price catalog shown on the
Payment page. The wallet itself (balance / charge / credit) lives in
firebase_client.py.

Usage is charged at ACTUAL prices. Service charge and GST exist only at top-up:
    service = amount * SERVICE_CHARGE_PCT / 100
    gst     = (amount + service) * GST_PCT / 100
    total   = amount + service + gst          (the wallet receives `amount`)
"""

from __future__ import annotations

from app.config import GST_PCT, SERVICE_CHARGE_PCT, USD_TO_INR_RATE


def topup_breakdown(amount_usd: float, service_pct: float = SERVICE_CHARGE_PCT,
                    gst_pct: float = GST_PCT) -> dict:
    amount = round(float(amount_usd), 2)
    service = round(amount * service_pct / 100, 2)
    gst = round((amount + service) * gst_pct / 100, 2)
    total = round(amount + service + gst, 2)
    return {"amount_usd": amount, "service_charge_pct": service_pct, "service_charge_usd": service,
            "gst_pct": gst_pct, "gst_amount_usd": gst, "total_usd": total,
            "amount_inr": round(total * USD_TO_INR_RATE, 2)}


def topup_breakdown_inr(amount_inr: float, service_pct: float = SERVICE_CHARGE_PCT,
                        gst_pct: float = GST_PCT, rate: float = USD_TO_INR_RATE) -> dict:
    """Same maths as topup_breakdown, but the user types and pays in rupees. The wallet
    itself stays in US$ (that's what model prices are quoted in): it is credited
    amount_inr / rate."""
    amount = round(float(amount_inr), 2)
    service = round(amount * service_pct / 100, 2)
    gst = round((amount + service) * gst_pct / 100, 2)
    total = round(amount + service + gst, 2)
    return {"amount_inr": amount, "service_charge_pct": service_pct, "service_charge_inr": service,
            "gst_pct": gst_pct, "gst_amount_inr": gst, "total_inr": total,
            "usd_to_inr_rate": rate, "amount_usd": amount / rate if rate > 0 else 0.0}


def token_cost_usd(pricing: dict, input_tokens: float, output_tokens: float) -> float:
    """Cost of a call at a model's currently-effective prices (US$ per *_token_limit tokens)."""
    in_lim = float(pricing.get("input_token_limit", 0) or 0)
    out_lim = float(pricing.get("output_token_limit", 0) or 0)
    in_cost = float(pricing.get("input_price_usd", 0) or 0) / in_lim * input_tokens if in_lim > 0 else 0.0
    out_cost = float(pricing.get("output_price_usd", 0) or 0) / out_lim * output_tokens if out_lim > 0 else 0.0
    return in_cost + out_cost


def per_million_cost(price_per_1m: float, tokens: float) -> float:
    return price_per_1m * tokens / 1_000_000


# ─── Embed / Rank prices ─────────────────────────────────────────────────────
# Admins register Embed and Rank entries in Masters → Add Model (Model Type).
# A registered entry overrides the built-in default below. Rank entries are
# matched to the sidebar's reranker choice by name: model id or display name
# containing "cohere" or "gemini".

# Rank entries must have a model id starting with one of these; the prefix decides
# which sidebar option the entry prices.
RANK_PREFIXES = {"cohere:": "cohere", "google_genai:": "gemini"}


class MissingPriceError(Exception):
    """A step the user is about to be charged for has no price in Masters."""


def require_embed_price(prices: dict) -> dict:
    if "embed" not in prices:
        raise MissingPriceError(
            "No price is set for the embedding model, so this question can't be billed. "
            "Ask an admin to add it in Masters → Add Model (Model Type: Embed).")
    return prices["embed"]


def require_rank_price(prices: dict, model_id: str) -> dict:
    """The Masters Rank entry for `model_id` (the id chosen in "Rank passages with")."""
    entry = (prices.get("rank") or {}).get(model_id)
    if entry is None:
        raise MissingPriceError(
            f"The ranking model “{model_id}” has no price in Masters, so it can't be billed. "
            f"Ask an admin to add it in Masters → Add Model (Model Type: Rank), or pick another "
            f"option in “Rank passages with”.")
    return entry


def rank_label(prices: dict, model_id: str) -> str:
    """Display name of a Masters Rank entry (falls back to the id)."""
    entry = ((prices or {}).get("rank") or {}).get(model_id)
    return entry["name"] if entry else (model_id or "")


def rank_key_for(model_id: str, display_name: str = "") -> str | None:
    mid = (model_id or "").strip().lower()
    for prefix, key in RANK_PREFIXES.items():
        if mid.startswith(prefix):
            return key
    return None


def _per_1m(price, limit) -> float:
    limit = float(limit or 0)
    return float(price or 0) * 1_000_000 / limit if limit > 0 else 0.0


def _rank_price_entry(m: dict) -> dict:
    """One registered Rank doc -> price entry. billing "search": the INPUT price is the
    cost of `input_token_limit` searches (e.g. 1.00 per 1000). billing "token": per-token."""
    name = m.get("display_name") or m.get("model_id", "")
    if m.get("billing") == "search":
        lim = float(m.get("input_token_limit") or 0)
        price = float(m.get("input_price_usd") or 0)
        return {"name": name, "billing": "search", "per_search": price / lim if lim > 0 else 0.0,
                "price": price, "limit": int(lim)}
    return {"name": name, "billing": "token",
            "in_per_1m": _per_1m(m.get("input_price_usd"), m.get("input_token_limit")),
            "out_per_1m": _per_1m(m.get("output_price_usd"), m.get("output_token_limit"))}


def resolve_prices(registered: list[dict]) -> dict:
    """Prices from the Embed/Rank entries the admin registered in Masters — nothing else.
    Keys present: "embed", and "rank" = {model_id: entry} for every registered Rank model."""
    prices: dict = {}
    for m in registered:
        mtype = m.get("model_type", "model")
        if mtype == "embed":
            prices["embed"] = {"name": m.get("display_name") or m.get("model_id", ""),
                               "in_per_1m": _per_1m(m.get("input_price_usd"), m.get("input_token_limit"))}
        elif mtype == "rank":
            mid = (m.get("model_id") or "").strip()
            key = rank_key_for(mid)
            if key:
                # `model` is what the provider is called with: Gemini wants the full
                # "google_genai:..." id; Cohere wants it without its prefix.
                model = mid if key == "gemini" else mid.split(":", 1)[1]
                prices.setdefault("rank", {})[mid] = {**_rank_price_entry(m), "method": key, "model": model}
    return prices


def embedding_cost_usd(input_tokens: float, prices: dict) -> float:
    return per_million_cost(require_embed_price(prices)["in_per_1m"], input_tokens)


def rank_cost_usd(model_id: str, prices: dict, searches: int = 1,
                  input_tokens: float = 0, output_tokens: float = 0) -> float:
    """Cost of one reranker call under whichever billing mode that reranker's price entry uses."""
    p = require_rank_price(prices or {}, model_id)
    if p.get("billing") == "search":
        return p["per_search"] * searches
    return per_million_cost(p["in_per_1m"], input_tokens) + per_million_cost(p.get("out_per_1m", 0.0), output_tokens)


def _inr(x_usd: float) -> str:
    """A US$ price formatted for the Payment page's price table (name kept for the call sites below)."""
    return f"${x_usd:.2f}" if x_usd >= 0.01 or x_usd == 0 else f"${x_usd:.4f}"


def catalog_rows(registered: list[dict]) -> list[dict]:
    """Embed + Rank rows for the Payment page — only entries an admin has registered."""
    rows: list[dict] = []
    choose_rank = "Yes — “Rank passages with” in the sidebar settings"
    for m in registered:
        if m.get("model_type") != "embed":
            continue
        ppm = _per_1m(m.get("input_price_usd"), m.get("input_token_limit"))
        rows.append({"type": "embed", "name": m.get("display_name") or m["model_id"], "free": ppm == 0,
                     "price_text": "Free" if ppm == 0 else f"{_inr(ppm)} per 1M input tokens",
                     "choosable": "No — fixed; it's the model the books were indexed with", "rerank_key": None})

    def rank_text(e: dict) -> tuple[str, bool]:
        if e["billing"] == "search":
            if e["limit"] <= 0:
                return "Free", True               # 0 searches per price = not charged
            return f"{_inr(e['price'])} per {e['limit']:,} searches", e["price"] == 0
        if e["in_per_1m"] == 0 and e.get("out_per_1m", 0) == 0:
            return "Free", True
        text = f"{_inr(e['in_per_1m'])} per 1M input tokens"
        if e.get("out_per_1m", 0) > 0:
            text += f" · {_inr(e['out_per_1m'])} per 1M output tokens"
        return text, False

    for m in registered:
        if m.get("model_type") != "rank":
            continue
        key = rank_key_for(m["model_id"])
        text, free = rank_text(_rank_price_entry(m))
        rows.append({"type": "rank", "name": m.get("display_name") or m["model_id"], "free": free,
                     "price_text": text, "rerank_key": m["model_id"] if key else None,
                     "choosable": choose_rank if key else "No — not linked to a sidebar option"})
    for m in registered:
        if m.get("model_type") != "tts":
            continue
        e = _rank_price_entry({**m, "billing": "token"})
        text = (f"{_inr(e['in_per_1m'])} per 1M input tokens · {_inr(e['out_per_1m'])} per 1M audio tokens "
                f"(≈ {_inr(e['out_per_1m'] * 25 * 60 / 1_000_000)} per minute of audio)")
        rows.append({"type": "tts", "name": m.get("display_name") or m["model_id"],
                     "free": e["in_per_1m"] == 0 and e["out_per_1m"] == 0, "price_text": text,
                     "rerank_key": None,
                     "choosable": "Used by 🎙️ Teacher voice on saved queries (made once, then replayed free)"})
    for m in registered:
        if m.get("model_type") != "read_pages":
            continue
        e = _rank_price_entry({**m, "billing": "token"})
        rows.append({"type": "read_pages", "name": m.get("display_name") or m["model_id"],
                     "free": e["in_per_1m"] == 0 and e["out_per_1m"] == 0,
                     "price_text": f"{_inr(e['in_per_1m'])} per 1M input tokens · "
                                   f"{_inr(e['out_per_1m'])} per 1M output tokens (each page read once)",
                     "rerank_key": None,
                     "choosable": "Yes — “Read pages with” in Add Book"})
    return rows


def get_service_prices(db) -> dict:
    """Current Embed/Rank prices from Masters. Empty if none are set (or Firestore is
    unreachable) — callers then raise MissingPriceError rather than guess."""
    try:
        from app.core.firebase_client import list_model_pricing
        return resolve_prices(list_model_pricing(db))
    except Exception:
        return {}
