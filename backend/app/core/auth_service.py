"""
BookReview API — app/core/auth_service.py
────────────────────────────────────────────
sign_up()/sign_in() are ported unchanged from source/auth.py (same Firebase
Identity Toolkit REST calls). What's new: create_session_token()/
decode_session_token(), since Streamlit's st.session_state gave the old app
free per-browser-session state — a stateless API needs its own token. This
issues a JWT containing the Firebase ID token + user info; the frontend
stores it and sends it back as a Bearer token on every request.

Note: this decodes our own JWT but does NOT re-verify the wrapped Firebase
ID token server-side on every call (same trust level the Streamlit app had).
For production, verify it with firebase_admin.auth.verify_id_token() in
get_current_user() (see app/deps.py) — flagged there too.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import jwt
import requests as http_requests

from app.config import AUTH_ERRORS, JWT_ALGORITHM, JWT_EXPIRE_MINUTES, JWT_SECRET

logger = logging.getLogger(__name__)


def friendly_error(msg: str) -> str:
    for key, friendly in AUTH_ERRORS.items():
        if key in msg:
            return friendly
    return msg


def sign_up(email: str, password: str, display_name: str, api_key: str) -> tuple[bool, dict | str]:
    base = "https://identitytoolkit.googleapis.com/v1/accounts"
    try:
        resp = http_requests.post(
            f"{base}:signUp?key={api_key}",
            json={"email": email, "password": password, "returnSecureToken": True}, timeout=10,
        )
        data = resp.json()
        if "error" in data:
            return False, data["error"].get("message", "Signup failed.")
        http_requests.post(
            f"{base}:update?key={api_key}",
            json={"idToken": data["idToken"], "displayName": display_name, "returnSecureToken": False},
            timeout=10,
        )
        return True, {"email": email, "display_name": display_name, "id_token": data["idToken"]}
    except Exception as ex:
        logger.exception("sign_up failed")
        return False, str(ex)


def sign_in(email: str, password: str, api_key: str) -> tuple[bool, dict | str]:
    try:
        resp = http_requests.post(
            f"https://identitytoolkit.googleapis.com/v1/accounts:signInWithPassword?key={api_key}",
            json={"email": email, "password": password, "returnSecureToken": True}, timeout=10,
        )
        data = resp.json()
        if "error" in data:
            return False, data["error"].get("message", "Login failed.")
        return True, {
            "email": data.get("email", email),
            "display_name": data.get("displayName", email.split("@")[0]),
            "id_token": data["idToken"],
        }
    except Exception as ex:
        logger.exception("sign_in failed")
        return False, str(ex)


def create_session_token(user: dict) -> str:
    payload = {
        "email": user["email"],
        "display_name": user["display_name"],
        "exp": datetime.now(timezone.utc) + timedelta(minutes=JWT_EXPIRE_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_session_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.PyJWTError:
        return None
