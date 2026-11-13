"""
BookReview API — app/deps.py
───────────────────────────────
get_current_user() extracts and validates the session JWT from the
Authorization header. This replaces Streamlit's built-in per-browser-tab
session_state — every request must now carry its own auth.

NOTE: this only verifies OUR OWN JWT signature/expiry, not the Firebase ID
token embedded in it. For production, add:
    firebase_admin.auth.verify_id_token(payload["id_token"])
here (or in auth_service.create_session_token) so a revoked/expired
Firebase session can't keep issuing valid API requests until our JWT
independently expires. Flagged in auth_service.py too.
"""

from __future__ import annotations

from fastapi import Depends, Header, HTTPException, status

from app.core.auth_service import decode_session_token


def get_current_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or malformed Authorization header")
    token = authorization.removeprefix("Bearer ").strip()
    payload = decode_session_token(token)
    if payload is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid or expired session")
    return payload  # {"email": ..., "display_name": ...}


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    """
    Server-side enforcement for admin-only endpoints (Add Book, Book
    Details search/edit/delete, Embed/Manage). Hiding the corresponding
    tabs in the frontend (see App.jsx) is a UI convenience, not a security
    boundary by itself — a non-admin user still has a perfectly valid JWT
    and could call these endpoints directly. This checks the user's
    Firestore profile every time (not cached in the JWT), so revoking
    admin access takes effect immediately without needing the user to log
    out and back in.
    """
    from app.core.firebase_client import init_firebase, load_user_profile  # local import avoids a circular import with routers

    db = init_firebase()
    profile = load_user_profile(db, user["email"]) or {}
    if profile.get("admin", "N") != "Y":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Admin access required.")
    return user


def get_session_id(user: dict = None) -> str:
    """Stable per-user key for token-tracker/job scoping. Email is unique per account."""
    return user["email"] if user else "anonymous"
