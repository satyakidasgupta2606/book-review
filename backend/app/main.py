"""
BookReview API — app/main.py
────────────────────────────────
FastAPI entrypoint. Run with:
    uvicorn app.main:app --reload --port 8001
"""

from __future__ import annotations

import logging
import os

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# Captured BEFORE load_dotenv() runs, to detect a common gotcha: python-dotenv
# does NOT override a variable that's already set in the process environment.
# If GOOGLE_API_KEY is set at the OS/shell level (Windows System/User env
# vars, or exported in a parent shell), backend/.env's value is silently
# ignored — which means your traffic (and billing) could be landing on a
# completely different Google Cloud project than the one you're checking.
_pre_existing_google_key = os.environ.get("GOOGLE_API_KEY")

load_dotenv()
logging.basicConfig(level=logging.INFO)
_startup_logger = logging.getLogger("startup")

_active_google_key = os.environ.get("GOOGLE_API_KEY", "")
_masked = f"...{_active_google_key[-6:]}" if _active_google_key else "(not set)"
if _pre_existing_google_key:
    _startup_logger.warning(
        "GOOGLE_API_KEY was ALREADY set in the OS/shell environment before "
        "backend/.env was loaded — python-dotenv does not override existing "
        "env vars, so backend/.env's value is being IGNORED right now. "
        "Active key ends in: %s — check Windows Environment Variables (User "
        "and System) if this isn't the project you expect billing to land on.",
        _masked,
    )
else:
    _startup_logger.info("GOOGLE_API_KEY loaded from backend/.env, ends in: %s", _masked)

from app.routers import auth, books, categories, classroom, export, jobs, list_masters, payments, query, students, thinking, tokens, wordcloud  # noqa: E402

app = FastAPI(title="Book Review Analysis API", version="1.0.0")

# In dev, allow the Vite dev server origin(s). Tighten this to your real
# frontend origin(s) before deploying.
# .strip() on each entry guards against a stray space after a comma (e.g.
# "http://localhost:5175, http://localhost:5176") silently breaking the
# match — CORS origin comparison is an exact string match, so " http://..."
# with a leading space would never match the browser's real Origin header,
# and would fail exactly like the origin wasn't in the list at all.
_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "http://localhost:5175").split(",") if o.strip()]
_startup_logger.info("CORS allow_origins: %r", _cors_origins)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(books.router)
app.include_router(categories.router)
app.include_router(list_masters.router)
app.include_router(students.router)
app.include_router(jobs.router)
app.include_router(query.router)
app.include_router(export.router)
app.include_router(wordcloud.router)
app.include_router(tokens.router)
app.include_router(payments.router)
app.include_router(classroom.router)
app.include_router(thinking.router)


@app.get("/health")
def health():
    return {"status": "ok"}
