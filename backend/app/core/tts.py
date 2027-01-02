"""
BookReview API — app/core/tts.py
──────────────────────────────────
"Teacher voice": turns a saved answer or lesson into an MP3 read by Gemini TTS
(e.g. gemini-3.8-flash-lite-tts) in the style of a lecturer.

Flow
  1. Clean the text for speaking: strip markdown, read equations as words
     ("d/dt" -> "d by d t", "^2" -> "squared", "=" -> "equals"), turn
     numbered section headings into spoken headings with pauses.
  2. Cut it into pieces of about CHUNK_CHARS characters at paragraph or
     sentence boundaries (shorter pieces are faster, safer and keep the
     voice steady), and synthesise them a few at a time.
  3. Join the raw audio with a short silence between pieces and encode one
     MP3 (lameenc, no ffmpeg needed). 64 kbit/s mono ≈ 0.5 MB per minute.

Pricing comes from the Voice (TTS) entry an admin registers in Masters
(model type "tts") — same price fields as any model: input price per input
token limit, output price per output token limit. Audio output is billed per
audio token (Google: 25 tokens per second of audio).
"""

from __future__ import annotations

import base64
import io
import logging
import os
import re
import threading
import time
import wave
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable

logger = logging.getLogger(__name__)

# ── Settings (app/config.py) ────────────────────────────────────────────────
from app.config import (TTS_API_VERSION, TTS_CHUNK_CHARS as CHUNK_CHARS, TTS_PARALLEL as PARALLEL_REQUESTS,
                        TTS_RETRIES as RETRIES, TTS_STYLE, TTS_VOICE)
SAMPLE_RATE = 24_000          # Gemini TTS PCM: 16-bit mono 24 kHz
GAP_SECONDS = 0.35            # silence between pieces
MP3_KBPS = 64
AUDIO_TOKENS_PER_SECOND = 25  # used only when the API reports no usage
SPOKEN_CHARS_PER_SECOND = 14.5  # estimate before generation (~150 words/min)


class TtsError(Exception):
    """User-facing problem (no TTS model registered, API failure, …)."""


# ── 1. Text → speakable text ────────────────────────────────────────────────

_HEADING_RE = re.compile(r"^\s*(\d{1,2})\.\s+(.{1,140})$")


def speakable(text: str) -> str:
    t = text.replace("\r\n", "\n")
    t = re.sub(r"[*_`#]+", "", t)                                  # markdown marks
    t = re.sub(r"^\s*[-•▪]\s+", "", t, flags=re.MULTILINE)          # bullets

    # Angle brackets are vocal-tag syntax for Gemini TTS, so the text's own must go.
    # In physics "<x>" is an average (expectation value).
    t = re.sub(r"<\s*([^<>\n]{1,40}?)\s*>", r"the expectation value of \1", t)
    t = t.replace("<=", " less than or equal to ").replace(">=", " greater than or equal to ")
    t = t.replace("->", " goes to ").replace("<", " less than ").replace(">", " greater than ")

    # Equations in plain-text notation → words.
    t = re.sub(r"\bhbar\b|ħ", "h-bar", t)
    t = re.sub(r"\b(?:∂|partial)\s*/\s*(?:∂|partial)\s*(\w)\b", r" partial by partial \1 ", t)
    t = re.sub(r"\bd\^?2\s*/\s*d(\w)\^?2\b", r" d squared by d \1 squared ", t)
    t = re.sub(r"\bd\s*/\s*d(\w)\b", r" d by d \1 ", t)
    t = re.sub(r"\^\s*2\b", " squared", t)
    t = re.sub(r"\^\s*3\b", " cubed", t)
    t = re.sub(r"\^\s*\(([^()\n]{1,24})\)", r" to the power \1 ", t)
    t = re.sub(r"\^\s*(-?\w+)", r" to the power \1", t)
    t = re.sub(r"(?<=\w)\s\+\s(?=\w)", " plus ", t)
    t = re.sub(r"\bsqrt\s*\(", "square root of (", t)
    t = re.sub(r"\s=\s|(?<=\w)=(?=\w)", " equals ", t)
    t = re.sub(r"\s\*\s|(?<=\w)\*(?=\w)", " times ", t)
    t = re.sub(r"[ \t]{2,}", " ", t)

    # Numbered section headings ("3. 2.1.2 The de Broglie Waves") → spoken headings.
    out = []
    for line in t.split("\n"):
        m = _HEADING_RE.match(line)
        if m and not line.rstrip().endswith((".", ",", ";", ":")) and len(line.split()) <= 16:
            title = re.sub(r"^\d+(?:\.\d+)*\s+", "", m.group(2)).strip()   # drop "2.1.2"
            out.append(f"\n<long pause> {title}. <short pause>\n")
        else:
            out.append(line)
    t = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def chunk_text(text: str, size: int = CHUNK_CHARS) -> list[str]:
    """Pieces of at most ~size characters, cut at paragraph, then sentence, boundaries."""
    pieces: list[str] = []
    for para in [p.strip() for p in text.split("\n\n") if p.strip()]:
        if len(para) <= size:
            pieces.append(para)
            continue
        cur = ""
        for sent in re.split(r"(?<=[.!?])\s+", para):
            if cur and len(cur) + len(sent) + 1 > size:
                pieces.append(cur)
                cur = sent
            else:
                cur = f"{cur} {sent}".strip()
        if cur:
            pieces.append(cur)
    chunks: list[str] = []
    cur = ""
    for p in pieces:
        if cur and len(cur) + len(p) + 2 > size:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}" if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def plan_parts(text: str, model: str, voice: str = TTS_VOICE, style: str = TTS_STYLE) -> list[dict]:
    """
    The pieces the text will be recorded in. Each has a key that changes if its text, the
    model, voice or style changes — so a saved piece is only reused when it would sound the same.
    """
    import hashlib
    out = []
    for i, chunk in enumerate(chunk_text(speakable(text))):
        h = hashlib.sha1(f"{model}|{voice}|{style}|{chunk}".encode("utf-8")).hexdigest()[:12]
        out.append({"index": i, "key": f"{i:03d}_{h}", "text": chunk})
    return out


def estimate(parts: list[dict], pricing: dict) -> dict:
    """Rough cost of recording these pieces, from the length of their text."""
    from app.core.billing import token_cost_usd
    chars = sum(len(p["text"]) for p in parts)
    seconds = chars / SPOKEN_CHARS_PER_SECOND
    cost = token_cost_usd(pricing, chars / 4 + 60 * len(parts), seconds * AUDIO_TOKENS_PER_SECOND)
    return {"minutes": round(seconds / 60, 1), "cost_usd": round(cost, 4)}


# ── 2. One request ──────────────────────────────────────────────────────────

_client = None
_client_lock = threading.Lock()


def _get_client():
    global _client
    with _client_lock:
        if _client is None:
            from google import genai   # google-genai >= 2.25 (Interactions API)
            key = os.getenv("GOOGLE_API_KEY", "")
            if not key:
                raise TtsError("GOOGLE_API_KEY is not set on the server.")
            # The TTS models are served on v1beta (Google's Interactions examples use
            # /v1beta/interactions); some SDK versions default to v1, which answers 404.
            _client = genai.Client(api_key=key,
                                   http_options={"api_version": TTS_API_VERSION})
        return _client


def _pcm_from(data) -> bytes:
    if isinstance(data, str):
        data = base64.b64decode(data)
    elif isinstance(data, (bytes, bytearray)) and not bytes(data[:4]) == b"RIFF":
        try:
            data = base64.b64decode(data, validate=True)
        except Exception:
            pass                                     # already raw bytes
    data = bytes(data)
    if data[:4] == b"RIFF":                          # a WAV file → its PCM frames
        with wave.open(io.BytesIO(data)) as w:
            if w.getframerate() != SAMPLE_RATE or w.getnchannels() != 1 or w.getsampwidth() != 2:
                raise TtsError("Unexpected audio format from the TTS model.")
            return w.readframes(w.getnframes())
    return data


def _synthesise(model: str, text: str, voice: str, style: str,
                on_wait: Callable[[int, int], None] | None = None) -> tuple[bytes, int, int]:
    """→ (pcm, input_tokens, output_tokens)"""
    client = _get_client()
    last = None
    for attempt in range(1, RETRIES + 1):
        try:
            ia = client.interactions.create(
                model=model,
                input=[{
                    "type": "user_input",
                    "content": [{
                        "type": "text",
                        "text": text,
                        "annotations": [{"type": "speech_metadata", "style": style}],
                    }],
                }],
                response_format={"type": "audio", "mime_type": "audio/l16", "sample_rate": SAMPLE_RATE},
                generation_config={"speech_config": [{"voice": voice}]},
            )
            audio = getattr(ia, "output_audio", None)
            if audio is None or not getattr(audio, "data", None):
                raise TtsError("The TTS model returned no audio.")
            pcm = _pcm_from(audio.data)
            usage = getattr(ia, "usage", None)
            inp = int(getattr(usage, "total_input_tokens", 0) or 0)
            out = int(getattr(usage, "total_output_tokens", 0) or 0)
            if not out:
                out = int(len(pcm) / 2 / SAMPLE_RATE * AUDIO_TOKENS_PER_SECOND)
            if not inp:
                inp = len(text) // 4 + 60
            return pcm, inp, out
        except TtsError:
            raise
        except Exception as ex:   # rate limits / transient server errors → wait and retry
            last = ex
            msg = str(ex).lower()
            logger.warning("TTS attempt %d/%d failed: %s", attempt, RETRIES, str(ex)[:400])
            if "spend cap" in msg or "spending cap" in msg or "billing" in msg:
                raise TtsError("Google refused the request: the API key's project has reached its "
                               "monthly spend cap (AI Studio → Spend). Changes to the cap can take "
                               "about 10 minutes to apply.") from ex
            transient = any(s in msg for s in ("429", "resource_exhausted", "rate", "quota",
                                                "500", "502", "503", "504", "unavailable",
                                                "deadline", "timeout", "overloaded"))
            if not transient or attempt == RETRIES:
                break
            wait = min(20 * attempt, 90)            # 20, 40, 60, 80, 90 s
            if on_wait:
                on_wait(wait, attempt)
            time.sleep(wait)
    raise TtsError(f"Text-to-speech failed: {last}")


# ── 3. Whole text → MP3 ─────────────────────────────────────────────────────

def _to_mp3(pcm: bytes) -> bytes:
    import lameenc
    enc = lameenc.Encoder()
    enc.set_bit_rate(MP3_KBPS)
    enc.set_in_sample_rate(SAMPLE_RATE)
    enc.set_channels(1)
    enc.set_quality(2)
    return bytes(enc.encode(pcm) + enc.flush())


def _mp3_seconds(mp3: bytes) -> float:
    return len(mp3) * 8 / (MP3_KBPS * 1000)


def synthesise_mp3(parts: list[dict], model: str, part_store, voice: str = TTS_VOICE,
                   style: str = TTS_STYLE,
                   on_chunk_done: Callable[[int, int, int, int], None] | None = None,
                   on_wait: Callable[[int, int, int], None] | None = None) -> dict:
    """
    Records every piece that isn't saved yet and joins them all into one MP3.

    part_store: object with get(key) -> bytes | None and put(key, bytes). Each piece is saved
    (as its own small MP3, with the pause after it) the moment it's made, so if the job stops
    part-way — rate limit, spend cap, server restart — the next attempt reuses the saved
    pieces and only records (and charges for) the rest.

    on_chunk_done(done, total, input_tokens, output_tokens) is called after each piece,
    including saved ones (with 0 tokens), so progress counts from where it left off.
    Returns {mp3, marks, seconds, input_tokens, output_tokens, chunks, reused}.
    """
    if not parts:
        raise TtsError("There is no text to read.")
    total = len(parts)
    results: list[bytes | None] = [None] * total
    totals = {"in": 0, "out": 0, "done": 0, "reused": 0}
    lock = threading.Lock()
    gap = b"\x00\x00" * int(SAMPLE_RATE * GAP_SECONDS)

    def tick(inp: int, out: int):
        with lock:
            totals["in"] += inp
            totals["out"] += out
            totals["done"] += 1
            done = totals["done"]
        if on_chunk_done:
            on_chunk_done(done, total, inp, out)

    todo = []
    for p in parts:
        saved = part_store.get(p["key"])
        if saved:
            results[p["index"]] = saved
            totals["reused"] += 1
            tick(0, 0)
        else:
            todo.append(p)

    stop = threading.Event()

    def record(p: dict) -> tuple[bytes, int, int]:
        if stop.is_set():
            raise TtsError("stopped after an earlier part failed")
        waited = (lambda secs, attempt: on_wait(p["index"] + 1, secs, attempt)) if on_wait else None
        try:
            pcm, inp, out = _synthesise(model, p["text"], voice, style, on_wait=waited)
        except BaseException:
            stop.set()                         # no point starting the next pieces
            raise
        mp3 = _to_mp3(pcm + gap)
        part_store.put(p["key"], mp3)          # saved before anything else can go wrong
        return mp3, inp, out

    pool = ThreadPoolExecutor(max_workers=max(1, PARALLEL_REQUESTS))
    try:
        futures = {pool.submit(record, p): p["index"] for p in todo}
        for fut in as_completed(futures):
            try:
                mp3, inp, out = fut.result()   # raises TtsError → the job stops; saved pieces stay
            except BaseException:
                stop.set()
                raise
            results[futures[fut]] = mp3
            tick(inp, out)
    except BaseException:
        # Don't start the remaining pieces once one has failed for good (rate limit,
        # spend cap…) — they would only fail too, each after minutes of retrying.
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown(wait=True)

    # MP3 frames are independent, so the pieces can simply be joined end to end.
    mp3_all = b"".join(r for r in results if r)
    # [characters, seconds] of each part, in order: lets the class board time items exactly.
    marks = [[len(p["text"]), round(_mp3_seconds(results[p["index"]]), 2)] for p in parts if results[p["index"]]]
    return {
        "mp3": mp3_all,
        "marks": marks,
        "seconds": round(_mp3_seconds(mp3_all), 1),
        "input_tokens": totals["in"],
        "output_tokens": totals["out"],
        "chunks": total,
        "reused": totals["reused"],
    }
