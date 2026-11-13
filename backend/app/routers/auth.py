from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.config import FIREBASE_WEB_API_KEY
from app.core.auth_service import create_session_token, friendly_error, sign_in, sign_up
from app.core.firebase_client import init_firebase, load_user_profile, save_user_profile
from app.deps import get_current_user
from app.models.schemas import AuthResponse, LoginRequest, ProfileResponse, SignupRequest, UpdateProfileRequest

router = APIRouter(prefix="/auth", tags=["auth"])

DEFAULT_ADMIN_FLAG = "N"


@router.post("/signup", response_model=AuthResponse)
def signup(body: SignupRequest):
    if not FIREBASE_WEB_API_KEY:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "FIREBASE_WEB_API_KEY not configured.")
    if len(body.password) < 6:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Password must be at least 6 characters.")

    first_name = body.first_name.strip()
    last_name = body.last_name.strip()
    state = body.state.strip()
    city = body.city.strip()
    pin = body.pin.strip()
    if not first_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "First name is required.")
    if not last_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Last name is required.")

    # Firebase Auth still wants a display name — built from first/last since
    # there's no standalone "Full Name" field in the signup form anymore.
    display_name = f"{first_name} {last_name}".strip()

    ok, result = sign_up(body.email.strip(), body.password, display_name, FIREBASE_WEB_API_KEY)
    if not ok:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, friendly_error(str(result)))

    db = init_firebase()
    save_user_profile(db, result["email"], {
        "first_name": first_name,
        "last_name": last_name,
        "state": state,
        "city": city,
        "pin": pin,
        "email": result["email"],
        "admin": DEFAULT_ADMIN_FLAG,  # every new signup starts as a non-admin
    })

    token = create_session_token(result)
    return AuthResponse(token=token, email=result["email"], display_name=result["display_name"],
                        admin=DEFAULT_ADMIN_FLAG)


@router.post("/login", response_model=AuthResponse)
def login(body: LoginRequest):
    if not FIREBASE_WEB_API_KEY:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "FIREBASE_WEB_API_KEY not configured.")

    ok, result = sign_in(body.email.strip(), body.password, FIREBASE_WEB_API_KEY)
    if not ok:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, friendly_error(str(result)))

    db = init_firebase()
    profile = load_user_profile(db, result["email"]) or {}
    # Accounts created before this feature existed (or if the profile write
    # ever failed) have no Firestore profile — default them to non-admin
    # rather than erroring or silently granting admin access.
    admin = profile.get("admin", DEFAULT_ADMIN_FLAG)

    token = create_session_token(result)
    return AuthResponse(token=token, email=result["email"], display_name=result["display_name"], admin=admin)


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    """
    Resolves a stored token back into a user — used on page load/refresh to
    rehydrate the frontend's auth state instead of just knowing "a token
    exists" without knowing who it belongs to. get_current_user already
    validates the JWT's signature/expiry (see app/deps.py); this adds the
    current admin flag from Firestore (not embedded in the JWT itself, so a
    changed admin flag takes effect on next load without needing a fresh
    login).
    """
    db = init_firebase()
    profile = load_user_profile(db, user["email"]) or {}
    admin = profile.get("admin", DEFAULT_ADMIN_FLAG)
    return {"email": user["email"], "display_name": user["display_name"], "admin": admin}


@router.get("/profile", response_model=ProfileResponse)
def get_profile(user: dict = Depends(get_current_user)):
    """
    Full editable profile for the Profile page — deliberately separate
    from /auth/me, which is a lightweight "who am I" check called on every
    page load and only returns email/display_name/admin. Always operates
    on the CALLER's own email from the JWT, never a path/query param, so
    there's no way to fetch or edit someone else's profile.
    """
    db = init_firebase()
    profile = load_user_profile(db, user["email"]) or {}
    return ProfileResponse(
        email=user["email"],
        first_name=profile.get("first_name", ""),
        last_name=profile.get("last_name", ""),
        state=profile.get("state", ""),
        city=profile.get("city", ""),
        pin=profile.get("pin", ""),
        gender=profile.get("gender", ""),
    )


@router.patch("/profile", response_model=ProfileResponse)
def update_profile(body: UpdateProfileRequest, user: dict = Depends(get_current_user)):
    """
    Updates the CALLER's own profile — email comes from the JWT, never
    from the request body, so this can never be used to edit another
    user's profile. admin is deliberately not editable here — only
    changeable by directly editing Firestore (or a future dedicated
    admin-only endpoint), never self-service.
    """
    first_name = body.first_name.strip()
    last_name = body.last_name.strip()
    state = body.state.strip()
    city = body.city.strip()
    pin = body.pin.strip()
    gender = body.gender.strip()
    if not first_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "First name is required.")
    if not last_name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Last name is required.")

    db = init_firebase()
    # merge=True (via save_user_profile) — only touches these fields,
    # leaves email/admin/token_balances/anything else on the doc untouched.
    save_user_profile(db, user["email"], {
        "first_name": first_name,
        "last_name": last_name,
        "state": state,
        "city": city,
        "pin": pin,
        "gender": gender,
    })
    return ProfileResponse(
        email=user["email"], first_name=first_name, last_name=last_name,
        state=state, city=city, pin=pin, gender=gender,
    )
