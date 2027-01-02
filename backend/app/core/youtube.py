"""
BookReview API — app/core/youtube.py
─────────────────────────────────────
Finds YouTube videos for the class board with the YouTube Data API v3 (YOUTUBE_API_KEY).
Only embeddable videos of a sensible length are kept, so they can be played inside the class.
"""

from __future__ import annotations

import logging
import re

import requests

from app.config import (YOUTUBE_API_KEY, YOUTUBE_LANGUAGE, YOUTUBE_MAX_SECONDS, YOUTUBE_MIN_SECONDS,
                        YOUTUBE_RESULTS, YOUTUBE_SAFE_SEARCH, YOUTUBE_TIMEOUT_SECONDS)

logger = logging.getLogger(__name__)
_API = "https://www.googleapis.com/youtube/v3"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class YouTubeError(Exception):
    pass


def is_configured() -> bool:
    return bool(YOUTUBE_API_KEY)


def video_id_from(text: str) -> str | None:
    """The 11-character video id in a YouTube link (watch?v=, youtu.be/, embed/, shorts/, live/) or an id."""
    t = (text or "").strip()
    if _ID_RE.match(t):
        return t
    m = re.search(r"(?:v=|youtu\.be/|/embed/|/shorts/|/live/|/v/)([A-Za-z0-9_-]{11})", t)
    return m.group(1) if m else None


def _seconds(iso: str) -> int:
    m = re.match(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def _get(path: str, **params) -> dict:
    if not YOUTUBE_API_KEY:
        raise YouTubeError("YOUTUBE_API_KEY isn't set on the server.")
    r = requests.get(f"{_API}/{path}", params={**params, "key": YOUTUBE_API_KEY}, timeout=YOUTUBE_TIMEOUT_SECONDS)
    if r.status_code != 200:
        try:
            msg = r.json()["error"]["message"]
        except Exception:
            msg = r.text[:200]
        raise YouTubeError(f"YouTube said: {msg}")
    return r.json()


def details(ids: list[str]) -> dict[str, dict]:
    """{video_id: {video_id, title, channel, seconds, embeddable}} for up to 50 ids."""
    if not ids:
        return {}
    data = _get("videos", part="snippet,contentDetails,status", id=",".join(ids[:50]))
    out = {}
    for it in data.get("items", []):
        out[it["id"]] = {"video_id": it["id"], "title": it["snippet"].get("title", ""),
                         "channel": it["snippet"].get("channelTitle", ""),
                         "seconds": _seconds(it.get("contentDetails", {}).get("duration", "")),
                         "embeddable": bool(it.get("status", {}).get("embeddable", True))}
    return out


def find(query: str, exclude: set[str] | None = None) -> dict | None:
    """The most relevant embeddable video for `query` between YOUTUBE_MIN/MAX_SECONDS long."""
    exclude = exclude or set()
    data = _get("search", part="id", q=query, type="video", videoEmbeddable="true",
                maxResults=YOUTUBE_RESULTS, safeSearch=YOUTUBE_SAFE_SEARCH,
                relevanceLanguage=YOUTUBE_LANGUAGE)
    ids = [it["id"]["videoId"] for it in data.get("items", []) if it.get("id", {}).get("videoId")]
    info = details([i for i in ids if i not in exclude])
    for vid in ids:                                   # keep YouTube's relevance order
        v = info.get(vid)
        if v and v["embeddable"] and YOUTUBE_MIN_SECONDS <= v["seconds"] <= YOUTUBE_MAX_SECONDS:
            return v
    return None
