from __future__ import annotations

import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.config import (GST_PCT, MODEL_TYPE_LABELS, MODEL_TYPES, RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET,
                        RAZORPAY_WEBHOOK_SECRET, READ_PAGES_MODEL_PREFIXES, REASONING_MODEL_TYPES,
                        SERVICE_CHARGE_PCT,
                        USD_TO_INR_RATE)
from app.core.billing import catalog_rows, rank_key_for, topup_breakdown, topup_breakdown_inr
from app.core.firebase_client import (
    credit_wallet,
    delete_model_pricing,
    get_model_pricing,
    get_wallet_balance,
    init_firebase,
    list_model_pricing,
    list_payments,
    record_payment_once,
    set_model_pricing,
)
from app.deps import get_current_user, require_admin
from app.models.schemas import (
    CheckoutRequest,
    CheckoutResponse,
    ModelPricing,
    ModelPricingRequest,
    BillingCatalog,
    CatalogRow,
    PaymentRecord,
    RemainingCredit,
    VerifyPaymentRequest,
    WalletBalance,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/payments", tags=["payments"])


def _get_razorpay_client():
    import razorpay
    return razorpay.Client(auth=(RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET))


# ─── Admin: model pricing ───────────────────────────────────────────────────────

@router.get("/pricing", response_model=list[ModelPricing])
def get_pricing(user: dict = Depends(get_current_user)):
    """Readable by any authenticated user — the Payment tab's model dropdown
    needs current prices/GST to show before checkout, not just admins."""
    db = init_firebase()
    return list_model_pricing(db)


@router.post("/pricing", response_model=ModelPricing)
def upsert_pricing(body: ModelPricingRequest, user: dict = Depends(require_admin)):
    if not body.model_id.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Model name is required.")
    if body.model_type not in MODEL_TYPES:
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Model Type must be Model, Embed, Rank, Voice (TTS) or Read Pages.")
    if body.model_type == "read_pages" and not body.model_id.strip().startswith(READ_PAGES_MODEL_PREFIXES):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "A Read Pages entry's Model Id must start with "
                            f"{' or '.join(READ_PAGES_MODEL_PREFIXES)} — a model that reads images "
                            "(e.g. google_genai:gemini-3.5-flash-lite).")
    if body.model_type == "tts" and not body.model_id.strip().startswith("google_genai:"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "A Voice (TTS) entry's Model Id must start with google_genai: "
                            "(e.g. google_genai:gemini-3.8-flash-lite-tts).")
    # A chat model must have real prices on both sides; an Embed entry has no output
    # side and a free Rank entry has no price at all — those may be 0.
    strict = body.model_type == "model"
    if body.model_type == "rank":
        if rank_key_for(body.model_id) is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "A Rank entry's Model Id must start with cohere: or google_genai:.")
        if body.billing not in ("token", "search"):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Billing must be per token or per search.")
    elif body.billing != "token":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Billing choice only applies to Rank entries.")
    if body.max_tokens <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Max Token must be greater than 0.")

    today = datetime.now(timezone.utc).date().isoformat()
    min_future_date = (datetime.now(timezone.utc).date() + timedelta(days=2)).isoformat()

    if not body.pricing_schedule:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "At least one pricing entry is required.")

    has_currently_effective = False
    for i, entry in enumerate(body.pricing_schedule):
        if (entry.input_price_usd <= 0) if strict else (entry.input_price_usd < 0):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pricing entry {i + 1}: Input Token Price must be greater than 0.")
        # A limit of 0 is allowed: that side of the model is then never charged
        # (token_cost_usd treats a 0 limit as "no price"), e.g. an Embed's output side.
        if entry.input_token_limit < 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pricing entry {i + 1}: Input Token Limit cannot be negative.")
        if (entry.output_price_usd <= 0) if strict else (entry.output_price_usd < 0):
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pricing entry {i + 1}: Output Token Price must be greater than 0.")
        if entry.output_token_limit < 0:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pricing entry {i + 1}: Output Token Limit cannot be negative.")
        if not entry.effective_date:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"Pricing entry {i + 1}: Effective Date is required.")
        if entry.effective_date <= today:
            has_currently_effective = True
        elif entry.effective_date < min_future_date:
            # A FUTURE-dated entry (an announced upcoming rate change) needs
            # genuine advance notice — the same 2-day rule as the free-token
            # schedule. An entry dated today or earlier (the model's current/
            # starting price) has no such restriction, since a brand new
            # model needs to be usable immediately.
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Pricing entry {i + 1}: a future-dated rate change must be at least 2 days from today "
                f"(on or after {min_future_date}).",
            )
    if not has_currently_effective:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "At least one pricing entry must be dated today or earlier, so the model has a "
            "currently-effective price — every entry here is scheduled for the future.",
        )

    db = init_firebase()
    if body.create and get_model_pricing(db, body.model_id.strip(), body.model_type):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            f"“{body.model_id.strip()}” already exists as a "
                            f"{MODEL_TYPE_LABELS.get(body.model_type, body.model_type)} — edit it in Update Model. "
                            "The same Model Id can be added once per Model Type.")
    ok = set_model_pricing(
        db, body.model_id.strip(),
        pricing_schedule=[e.model_dump() for e in body.pricing_schedule],
        gst_pct=body.gst_pct, profit_pct=body.profit_pct, max_tokens=body.max_tokens,
        display_name=body.display_name.strip(), model_type=body.model_type, billing=body.billing,
        reasoning=body.reasoning if body.model_type in REASONING_MODEL_TYPES else None,
    )
    if not ok:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not save pricing.")
    from app.core import thinking as _thinking
    _thinking.clear_cache()   # the Reasoning Model flag feeds the thinking settings

    # Re-fetch rather than construct from body — get_model_pricing() resolves
    # the currently-effective schedule entry into the flat input_price_usd/
    # etc. fields ModelPricing needs, guaranteeing the response matches
    # exactly what's actually stored and resolved.
    saved = get_model_pricing(db, body.model_id.strip(), body.model_type) or {}
    return ModelPricing(**{k: v for k, v in saved.items() if k in ModelPricing.model_fields})


@router.delete("/pricing/{model_id}")
def delete_pricing(model_id: str, model_type: str = "model", user: dict = Depends(require_admin)):
    """Update Model tab's Delete — removes the model from the pricing
    catalog. Does NOT touch existing user token balances or payment
    history for that model — those stay as a historical record; the model
    just becomes unselectable for new purchases going forward."""
    db = init_firebase()
    if not get_model_pricing(db, model_id, model_type):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Model not found.")
    if not delete_model_pricing(db, model_id, model_type):
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not delete model.")
    return {"deleted": model_id, "model_type": model_type}



# ─── Checkout / payment (Razorpay) ─────────────────────────────────────────────
# Razorpay uses an in-page checkout modal (JS SDK), not a redirect-to-hosted-
# page flow like Stripe: the backend only creates an Order; the frontend
# opens Razorpay's widget with that order_id, and on success gets back
# {razorpay_order_id, razorpay_payment_id, razorpay_signature} which is what
# /verify checks. No success/cancel URLs needed.

@router.post("/checkout", response_model=CheckoutResponse)
def create_checkout(body: CheckoutRequest, user: dict = Depends(get_current_user)):
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Razorpay keys not configured.")
    if body.amount_usd <= 0:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Amount must be greater than 0.")

    b = topup_breakdown(body.amount_usd)          # US$ amounts; amount_inr = total_usd x rate
    amount_paise = int(round(b["amount_inr"] * 100))
    if amount_paise < 100:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "The total must be at least ₹1.")

    client = _get_razorpay_client()
    try:
        order = client.order.create({
            "amount": amount_paise,
            "currency": "INR",
            "payment_capture": 1,
            # The rates in force NOW are frozen into the order, so the verify call
            # and the webhook credit exactly what the user was charged for, even if
            # the admin changes SERVICE_CHARGE_PCT / GST_PCT / USD_TO_INR_RATE meanwhile.
            "notes": {
                "email": user["email"],
                "amount_usd": str(b["amount_usd"]),
                "service_charge_pct": str(b["service_charge_pct"]),
                "gst_pct": str(b["gst_pct"]),
                "usd_to_inr_rate": str(USD_TO_INR_RATE),
            },
        })
    except Exception as ex:
        logger.exception("Razorpay order creation failed")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Payment provider error: {ex}")

    return CheckoutResponse(
        order_id=order["id"], amount_paise=amount_paise, currency="INR", key_id=RAZORPAY_KEY_ID,
        amount_usd=b["amount_usd"], service_charge_pct=b["service_charge_pct"],
        service_charge_usd=b["service_charge_usd"], gst_pct=b["gst_pct"], gst_amount_usd=b["gst_amount_usd"],
        total_usd=b["total_usd"], total_inr=b["amount_inr"], usd_to_inr_rate=USD_TO_INR_RATE,
    )


def _credit_payment_for_order(db, email: str, order_id: str, payment_id: str, notes: dict) -> PaymentRecord:
    """
    Shared by BOTH verify_payment() (client-side handler → immediate UI
    confirmation) and the /webhook endpoint (server-side backup for when
    the client callback never arrives). The payment doc is keyed by the
    Razorpay order id and written with create(), so exactly one of the two
    paths can win; the loser sees it already exists and does NOT credit again.
    The wallet is credited in US$: amount_inr / the rate frozen into the order.
    """
    service_pct = float(notes.get("service_charge_pct", SERVICE_CHARGE_PCT))
    gst_pct = float(notes.get("gst_pct", GST_PCT))
    rate = float(notes.get("usd_to_inr_rate", USD_TO_INR_RATE))
    if "amount_usd" in notes:
        u = topup_breakdown(float(notes["amount_usd"]), service_pct, gst_pct)
        usd = {"amount": u["amount_usd"], "service": u["service_charge_usd"],
               "gst": u["gst_amount_usd"], "total": u["total_usd"]}
        charged_inr = round(u["total_usd"] * rate, 2)
    else:   # an order created while top-ups were entered in rupees
        r = topup_breakdown_inr(float(notes.get("amount_inr", 0)), service_pct, gst_pct, rate)
        to_usd = lambda inr: inr / rate if rate > 0 else 0.0
        usd = {"amount": to_usd(r["amount_inr"]), "service": to_usd(r["service_charge_inr"]),
               "gst": to_usd(r["gst_amount_inr"]), "total": to_usd(r["total_inr"])}
        charged_inr = r["total_inr"]
    record = {
        "amount_paid_usd": usd["amount"],
        "service_charge_pct": service_pct,
        "service_charge_usd": usd["service"],
        "gst_pct": gst_pct,
        "gst_amount_usd": usd["gst"],
        "total_charged_usd": usd["total"],
        "amount_paid_inr": round(usd["amount"] * rate, 2),
        "service_charge_inr": round(usd["service"] * rate, 2),
        "gst_amount_inr": round(usd["gst"] * rate, 2),
        "total_charged_inr": charged_inr,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "razorpay_order_id": order_id,
        "razorpay_payment_id": payment_id,
        "status": "credited",
    }
    if record_payment_once(db, email, order_id, record):
        credit_wallet(db, email, record["amount_paid_usd"])
    else:
        existing = next((p for p in list_payments(db, email) if p.get("id") == order_id), None)
        if existing:
            record = existing
    record["id"] = order_id
    return PaymentRecord(**{k: v for k, v in record.items() if k in PaymentRecord.model_fields})


@router.post("/verify", response_model=PaymentRecord)
def verify_payment(body: VerifyPaymentRequest, user: dict = Depends(get_current_user)):
    """
    Called by the frontend once Razorpay's checkout widget's success handler
    fires. The signature is an HMAC-SHA256 of "{order_id}|{payment_id}"
    keyed with RAZORPAY_KEY_SECRET — verifying it here (server-side, with
    the secret key) is what actually proves this payment is real and wasn't
    forged by a client just calling this endpoint with made-up IDs.
    """
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Razorpay keys not configured.")

    client = _get_razorpay_client()
    try:
        client.utility.verify_payment_signature({
            "razorpay_order_id": body.order_id,
            "razorpay_payment_id": body.payment_id,
            "razorpay_signature": body.signature,
        })
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment signature verification failed.")

    try:
        order = client.order.fetch(body.order_id)
    except Exception as ex:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Could not retrieve order: {ex}")

    if order.get("status") != "paid":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Payment not completed.")

    notes = order.get("notes") or {}
    if notes.get("email") != user["email"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This payment does not belong to your account.")

    db = init_firebase()
    return _credit_payment_for_order(db, user["email"], body.order_id, body.payment_id, notes)


@router.post("/webhook")
async def razorpay_webhook(request: Request):
    """
    Server-side backup to verify_payment() — see Razorpay's own best
    practices docs on why relying on a client-side handler callback alone
    isn't reliable (browser closes, network drops, or the tab is switched
    away before the callback reaches your server, but the payment still
    succeeded on Razorpay's side). Subscribed to payment.captured
    specifically — that's the event that reliably means money was actually
    captured. Uses the SAME idempotency-guarded crediting logic as
    verify_payment(), so whichever path (client callback or this webhook)
    arrives first credits the payment; the other is a safe no-op.

    Takes a raw Request rather than a Pydantic body model deliberately —
    Razorpay signs the exact raw bytes it sent, so letting FastAPI parse
    and re-serialize the JSON first would produce a different (mismatching)
    signature on verification.

    No auth dependency — Razorpay's servers call this directly, there's no
    logged-in user/JWT in play. Security here comes entirely from the
    signature check below, not from session auth.
    """
    raw_body = await request.body()
    signature = request.headers.get("X-Razorpay-Signature", "")

    if not RAZORPAY_WEBHOOK_SECRET:
        logger.error("Webhook received but RAZORPAY_WEBHOOK_SECRET is not configured — rejecting.")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Webhook secret not configured.")

    client = _get_razorpay_client()
    try:
        client.utility.verify_webhook_signature(raw_body.decode("utf-8"), signature, RAZORPAY_WEBHOOK_SECRET)
    except Exception:
        logger.warning("Webhook signature verification failed.")
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid webhook signature.")

    try:
        event = json.loads(raw_body)
    except Exception:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Invalid JSON body.")

    event_type = event.get("event", "")
    if event_type != "payment.captured":
        # Not an error — just not acting on this event type. 200 so
        # Razorpay doesn't treat it as a delivery failure and keep retrying
        # (it retries up to 24 times over 24 hours on non-2xx responses).
        return {"status": "ignored", "event": event_type}

    try:
        payment_entity = event["payload"]["payment"]["entity"]
        order_id = payment_entity["order_id"]
        payment_id = payment_entity["id"]
    except (KeyError, TypeError):
        logger.error("Webhook payload missing expected payment.captured fields: %s", event)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Malformed payment.captured payload.")

    # Notes (email, model_id, amount_usd) were attached to the ORDER at
    # checkout time, not guaranteed to be duplicated onto the payment
    # entity — fetch the order directly, exactly like verify_payment()
    # does, so both paths read notes the same reliable way.
    try:
        order = client.order.fetch(order_id)
    except Exception as ex:
        logger.exception("Webhook: could not fetch order %s", order_id)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Could not retrieve order: {ex}")

    notes = order.get("notes") or {}
    email = notes.get("email")
    if not email:
        logger.error("Webhook: order %s has no email in notes — cannot credit.", order_id)
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Order notes missing email.")

    db = init_firebase()
    record = _credit_payment_for_order(db, email, order_id, payment_id, notes)
    logger.info("Webhook credited payment for %s: order=%s status=%s", email, order_id, record.status)
    return {"status": "ok", "payment_id": record.id}


# ─── Balance / history ──────────────────────────────────────────────────────────

@router.get("/balance", response_model=WalletBalance)
def get_balance(user: dict = Depends(get_current_user)):
    """The user's single US$ balance — the same for every model."""
    bal = get_wallet_balance(init_firebase(), user["email"]) or 0.0
    return WalletBalance(balance_usd=round(bal, 6), balance_inr=round(bal * USD_TO_INR_RATE, 4),
                         usd_to_inr_rate=USD_TO_INR_RATE, has_balance=bal > 0)


@router.get("/credit/{model_id}", response_model=RemainingCredit)
def get_remaining_credit(model_id: str, user: dict = Depends(get_current_user)):
    """Kept for older clients: the balance is no longer per model, so this just
    reports the single wallet under whatever model_id was asked for."""
    bal = get_wallet_balance(init_firebase(), user["email"]) or 0.0
    return RemainingCredit(model_id=model_id, remaining_credit_usd=round(bal, 6), has_active_payment=bal > 0)


@router.get("/catalog", response_model=BillingCatalog)
def get_catalog(user: dict = Depends(get_current_user)):
    """Everything the Payment page's 'What each AI step costs' table needs."""
    db = init_firebase()
    rows: list[CatalogRow] = []
    registered = list_model_pricing(db)
    for m in registered:
        if m.get("model_type", "model") != "model":
            continue
        in_lim = int(m.get("input_token_limit") or 0)
        out_lim = int(m.get("output_token_limit") or 0)
        def _per_m(price, lim): return float(price or 0) * 1_000_000 / lim if lim > 0 else 0.0   # 0 limit = not charged
        rows.append(CatalogRow(
            type="model", name=m.get("display_name") or m["model_id"], model_id=m["model_id"],
            price_text=(f"${_per_m(m.get('input_price_usd'), in_lim):.2f} per 1M input tokens · "
                        f"${_per_m(m.get('output_price_usd'), out_lim):.2f} per 1M output tokens"),
            choosable="Yes — the model dropdown at the top of the page",
        ))
    for r in catalog_rows(registered):
        rows.append(CatalogRow(**{k: r[k] for k in ("type", "name", "price_text", "free", "choosable", "rerank_key")}))
    return BillingCatalog(rows=rows, service_charge_pct=SERVICE_CHARGE_PCT, gst_pct=GST_PCT,
                          usd_to_inr_rate=USD_TO_INR_RATE)


@router.get("/history", response_model=list[PaymentRecord])
def get_history(user: dict = Depends(get_current_user)):
    db = init_firebase()
    payments = list_payments(db, user["email"])
    return [PaymentRecord(**{k: v for k, v in p.items() if k in PaymentRecord.model_fields}) for p in payments]


@router.get("/config")
def get_public_config(user: dict = Depends(get_current_user)):
    """key_id is Razorpay's public key — safe to expose client-side by
    design, needed by the frontend to open the checkout widget."""
    return {"razorpay_key_id": RAZORPAY_KEY_ID}

