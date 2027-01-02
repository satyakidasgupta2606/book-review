"""
BookReview API — app/core/board.py
───────────────────────────────────
🧑‍🏫 The class board. For a saved query (a lecture), the AI writes board items — a short bullet
summary for each section and every important formula in LaTeX — each tied to the place in the
lecture where it belongs (an "anchor": a few words copied from the text). In class, an item
appears on every screen when the lecture audio reaches that place.

Timing: the anchor is found in the text the teacher voice reads (tts.speakable). When the audio
was recorded with part timings (audio_marks: characters and seconds of each recorded part), the
time is exact to within a part; otherwise it is the same fraction of the audio as of the text.
An admin can move any item to another time, edit it, or add and delete items.

Stored next to the lecture's PDF as <pdf>_board.json; the record keeps board_path.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.config import (BOARD_ANCHOR_MIN_WORDS, BOARD_CONCURRENCY, BOARD_LATEX_MAX, BOARD_MAX_CUES,
                        BOARD_MAX_TOKENS, BOARD_POINTS_MAX, BOARD_SECTION_CHARS, BOARD_TEXT_MAX,
                        BOARD_DERIVATION_STEPS_MAX, BOARD_VIDEOS_MAX, BOARD_VIDEOS_PER_PART)

logger = logging.getLogger(__name__)

KINDS = ("summary", "formula", "note", "video", "derivation")

_PROMPT = """You are preparing the blackboard for a teacher who will read the lecture below aloud to a class.
Write board items, in the order of the lecture:
- one "summary" at the start of each section (or every few paragraphs when there are no sections):
  a short title and 2 to {points} bullet points of at most 12 words each;
- one "formula" for every important equation, at the place where it is explained: a short title
  and the equation in LaTeX (KaTeX-compatible, without $ signs).
- one "derivation" (instead of separate formulas) wherever the lecture derives a result step by
  step: a short title and its "steps" in order (at most {steps}), each one line of LaTeX, an optional
  "note" of a few words (e.g. "divide by ψ"), and its own "anchor" — the words where the voice
  explains that line, so each line is written on the board as it is explained.
{video_rule}For each item, "anchor" is 6 to 10 consecutive words copied EXACTLY from the lecture text where the
item should appear (the first words of the section for a summary; the sentence that introduces the
equation for a formula).
Return ONLY a JSON object, with no code fences and nothing before or after it:
{{"cues": [{{"kind": "summary", "title": "...", "points": ["...", "..."], "anchor": "..."}},
          {{"kind": "formula", "title": "...", "latex": "...", "anchor": "..."}},
          {{"kind": "derivation", "title": "...", "steps": [{{"latex": "...", "note": "...", "anchor": "..."}}]}}{video_example}]}}

Lecture{part}:
{text}"""


class BoardError(Exception):
    pass


# ── where an item is in the lecture ────────────────────────────────────────

def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^0-9a-z]+", " ", (s or "").lower()).split())


def _find(anchor: str, hay: str, start: int = 0) -> int:
    """Position of the anchor's words in the normalised text (from `start`), trying shorter
    prefixes of the anchor when the whole of it isn't there; -1 if not found."""
    words = _norm(anchor).split()
    for n in range(len(words), BOARD_ANCHOR_MIN_WORDS - 1, -1):
        for w in (words[:n], words[-n:]):
            i = hay.find(" ".join(w), start)
            if i >= 0:
                return i
    return -1


def spoken_norm(text: str) -> str:
    from app.core import tts
    return _norm(tts.speakable(text))


def place(cues: list[dict], text: str) -> list[dict]:
    """Sets each cue's pos (0..1 through the spoken text). Cues are searched in order, so a phrase
    that appears twice goes to the right place; an anchor that can't be found is put between its
    neighbours."""
    hay = spoken_norm(text)
    raw = _norm(text)
    total = max(1, len(hay))
    last = 0
    for c in cues:
        i = _find(c.get("anchor", ""), hay, last)
        if i < 0:
            i = _find(c.get("anchor", ""), hay, 0)
        if i >= 0:
            c["pos"] = i / total
            c["found"] = True
            last = i
        else:
            j = _find(c.get("anchor", ""), raw)          # in the written text, as a fraction
            c["pos"] = (j / max(1, len(raw))) if j >= 0 else None
            c["found"] = j >= 0
    known = [k for k, c in enumerate(cues) if c["pos"] is not None]
    for k, c in enumerate(cues):                       # unplaced: halfway between neighbours
        if c["pos"] is None:
            before = max((cues[j]["pos"] for j in known if j < k), default=0.0)
            after = min((cues[j]["pos"] for j in known if j > k), default=1.0)
            c["pos"] = (before + after) / 2
    for k, c in enumerate(cues):                       # each line of a derivation: after the one before
        if c["kind"] != "derivation":
            continue
        nxt = min((x["pos"] for x in cues[k + 1:] if x["pos"] > c["pos"]), default=1.0)
        last = int(c["pos"] * total)
        steps = c["steps"]
        for st in steps:
            i = _find(st.get("anchor", ""), hay, last)
            st["pos"], st["found"] = (i / total, True) if i >= 0 else (None, False)
            if i >= 0:
                last = i
        prev = c["pos"]
        for n, st in enumerate(steps):                 # lines not found: spread before the next found one
            if st["pos"] is None:
                after = next((x["pos"] for x in steps[n + 1:] if x["pos"] is not None), nxt)
                st["pos"] = prev + (after - prev) / 2
            st["pos"] = max(st["pos"], prev)
            prev = st["pos"]
    return cues


def seconds_at(pos: float, text: str, audio_seconds: float, marks: list | None) -> float:
    """Audio time of a position (0..1 of the spoken text). marks = [[chars, seconds], ...] per
    recorded part, in order."""
    if not audio_seconds:
        return 0.0
    if marks:
        from app.core import tts
        lens = [max(1, len(_norm(p["text"]))) for p in tts.plan_parts(text, "m")]
        if len(lens) == len(marks):
            target = pos * sum(lens)
            t = 0.0
            for chars, (_, secs) in zip(lens, marks):
                if target <= chars:
                    return round(t + secs * target / chars, 1)
                target -= chars
                t += secs
            return round(t, 1)
    return round(pos * audio_seconds, 1)


def timed(board: dict, record: dict) -> list[dict]:
    """The board's items with `t` (seconds into the recording), sorted by time. An admin's own
    time (t_set) wins over the worked-out one."""
    text = record.get("answer") or ""
    secs = float(record.get("audio_seconds") or 0)
    marks = record.get("audio_marks")
    out = []
    for c in board.get("cues", []):
        auto = seconds_at(float(c.get("pos") or 0), text, secs, marks)
        t = c.get("t_set")
        if t is None:
            t = auto
        item = {**c, "t": round(float(t), 1)}
        if c.get("kind") == "derivation":
            shift = float(t) - auto                    # the whole derivation moved by hand
            prev, steps = float(t), []
            for st in c.get("steps", []):
                ts = st.get("t_set")
                if ts is None:
                    ts = seconds_at(float(st.get("pos") or 0), text, secs, marks) + shift
                ts = max(prev, float(ts))
                steps.append({**st, "t": round(ts, 1)})
                prev = ts
            if steps:
                steps[0]["t"] = item["t"]              # the first line starts the derivation
            item["steps"] = steps
        out.append(item)
    out.sort(key=lambda c: c["t"])
    return out


# ── making and keeping the board ───────────────────────────────────────────

def _clean(c: dict) -> dict | None:
    kind = c.get("kind") if c.get("kind") in KINDS else None
    title = str(c.get("title") or "").strip()[:BOARD_TEXT_MAX]
    if kind == "video":
        vid = str(c.get("video_id") or "").strip()
        search = str(c.get("search") or "").strip()[:BOARD_TEXT_MAX]
        if not vid and not search:
            return None
        body = {"video_id": vid, "search": search, "channel": str(c.get("channel") or "")[:BOARD_TEXT_MAX],
                "seconds": int(c.get("seconds") or 0), "start": max(0, int(float(c.get("start") or 0)))}
    elif kind == "derivation":
        steps = []
        for st in (c.get("steps") or [])[:BOARD_DERIVATION_STEPS_MAX]:
            if not isinstance(st, dict):
                continue
            latex = str(st.get("latex") or "").strip().strip("$").strip()[:BOARD_LATEX_MAX]
            if latex:
                step = {"latex": latex, "note": str(st.get("note") or "").strip()[:BOARD_TEXT_MAX],
                        "anchor": str(st.get("anchor") or "")[:300]}
                for k in ("pos", "found", "t_set"):
                    if st.get(k) is not None:
                        step[k] = st[k]
                steps.append(step)
        if not steps:
            return None
        body = {"steps": steps}
        if not c.get("anchor"):
            c = {**c, "anchor": steps[0]["anchor"]}
    elif kind == "formula":
        latex = str(c.get("latex") or "").strip().strip("$").strip()[:BOARD_LATEX_MAX]
        if not latex:
            return None
        body = {"latex": latex}
    elif kind in ("summary", "note"):
        points = [str(p).strip()[:BOARD_TEXT_MAX] for p in (c.get("points") or []) if str(p).strip()]
        points = points[:BOARD_POINTS_MAX]
        if not points and not title:
            return None
        body = {"points": points}
    else:
        return None
    if kind == "video" and c.get("yt_title"):
        body["yt_title"] = str(c["yt_title"])[:BOARD_TEXT_MAX]
    return {"id": c.get("id") or secrets.token_hex(4), "kind": kind, "title": title, **body,
            "anchor": str(c.get("anchor") or "")[:300]}


def _sections(text: str) -> list[str]:
    """The lecture in pieces of about BOARD_SECTION_CHARS, cut between paragraphs."""
    out, cur = [], ""
    for para in text.split("\n\n"):
        if cur and len(cur) + len(para) > BOARD_SECTION_CHARS:
            out.append(cur)
            cur = para
        else:
            cur = f"{cur}\n\n{para}" if cur else para
    if cur.strip():
        out.append(cur)
    return out


def make(record: dict, model_id: str, email: str, session_id: str, thinking: str = "auto",
         progress=None) -> dict:
    """Asks the AI for the board (charged to `email`), places every item and returns the board."""
    from app.core.firebase_client import get_llm, get_model_pricing, init_firebase
    from app.core.llm_json import json_from
    from app.core.llm_response import extract_text
    from app.core.token_tracker import invoke_tracked, truncation_of
    text = (record.get("answer") or "").strip()
    if not text:
        raise BoardError("This saved query has no lecture text.")
    db = init_firebase()
    pricing = get_model_pricing(db, model_id)
    if not pricing:
        raise BoardError(f"{model_id} isn't set up in Masters → Add Model.")
    llm = get_llm(model_id, max_tokens=int(pricing.get("max_tokens", 0) or BOARD_MAX_TOKENS))
    from app.core.billing import token_cost_usd
    from app.core.classroom import _usage_of
    import time
    from app.core import youtube
    parts = _sections(text)
    videos = youtube.is_configured()
    video_rule = (f'- at most {BOARD_VIDEOS_PER_PART} "video" items, only where a short explanatory YouTube video '
                  f'would really help (a demonstration, an experiment, a visual derivation): a title, and "search": '
                  f'the words to search YouTube with (specific, e.g. "double slit experiment electrons explained").\n'
                  if videos else "")
    video_example = (',\n          {"kind": "video", "title": "...", "search": "...", "anchor": "..."}' if videos else "")
    done = {"n": 0, "cut": 0}
    calls: list[dict] = [None] * len(parts)      # tokens, cost and passage of each AI call
    lock = threading.Lock()

    def one(i_part):
        i, part = i_part
        prompt = _PROMPT.format(points=BOARD_POINTS_MAX, steps=BOARD_DERIVATION_STEPS_MAX, text=part, video_rule=video_rule,
                                video_example=video_example,
                                part=f" (part {i + 1} of {len(parts)})" if len(parts) > 1 else "")
        t0 = time.time()
        resp = invoke_tracked(llm, prompt, session_id, label=f"Board ({i + 1}/{len(parts)})", db=db,
                              email=email, model_id=model_id, user_max_tokens=BOARD_MAX_TOKENS,
                              thinking=thinking)
        reply = extract_text(resp.content) or ""
        try:
            cues = json_from(reply).get("cues") or []
        except (ValueError, json.JSONDecodeError):
            cues = []
        used = _usage_of(resp, prompt, reply, pricing, token_cost_usd, time.time() - t0)
        calls[i] = {"part": i + 1, "of": len(parts), "passage": part, "passage_chars": len(part),
                    "items": len(cues), "cut_off": bool(truncation_of(resp)), **used}
        with lock:
            done["n"] += 1
            done["cut"] += 1 if truncation_of(resp) else 0
            if progress:
                progress(done["n"], len(parts))
        return cues

    with ThreadPoolExecutor(max_workers=max(1, BOARD_CONCURRENCY)) as pool:
        lists = list(pool.map(one, enumerate(parts)))
    cues = [c for c in (_clean(x) for lst in lists for x in lst if isinstance(x, dict)) if c][:BOARD_MAX_CUES]
    if not cues:
        raise BoardError("The AI's reply had no board items"
                         + (" — it was cut off: raise this model's Max Token in Masters." if done["cut"] else "."))
    cues, video_note, searches = _find_videos(cues, videos)
    place(cues, text)
    instructions = _PROMPT.format(points=BOARD_POINTS_MAX, steps=BOARD_DERIVATION_STEPS_MAX,
                                  text="«the lecture passage of this part»",
                                  video_rule=video_rule, video_example=video_example,
                                  part=" (part N of M)" if len(parts) > 1 else "")
    usage = {k: sum(c[k] for c in calls) for k in ("input", "output", "reasoning")}
    usage.update(calls=len(calls), cost_usd=round(sum(c["cost_usd"] for c in calls), 6),
                 estimated=any(c["estimated"] for c in calls), youtube_searches=len(searches))
    return {"cues": cues, "model_id": model_id, "made_at": datetime.now(timezone.utc).isoformat(),
            "cut_off_parts": done["cut"], "video_note": video_note,
            "usage": usage, "instructions": instructions, "calls": calls, "video_searches": searches}


def _find_videos(cues: list[dict], enabled: bool) -> tuple[list[dict], str]:
    """Turns the AI's video suggestions (search words) into real YouTube videos; drops the rest."""
    from app.core import youtube
    if not enabled:
        return [c for c in cues if c["kind"] != "video"], "Set YOUTUBE_API_KEY on the server to add videos.", []
    out, used, missing, errors, searches = [], set(), 0, [], []
    for c in cues:
        if c["kind"] != "video":
            out.append(c)
            continue
        if len(used) >= BOARD_VIDEOS_MAX:
            searches.append({"search": c["search"], "found": None, "note": f"skipped: {BOARD_VIDEOS_MAX} videos already"})
            continue
        try:
            v = youtube.find(c["search"], exclude=used)
        except youtube.YouTubeError as ex:
            errors.append(str(ex))
            searches.append({"search": c["search"], "found": None, "note": str(ex)[:200]})
            continue
        searches.append({"search": c["search"], "found": v,
                         "note": "" if v else "no embeddable video of a suitable length"})
        if not v:
            missing += 1
            continue
        used.add(v["video_id"])
        c.update(video_id=v["video_id"], channel=v["channel"], seconds=v["seconds"],
                 title=c.get("title") or v["title"], yt_title=v["title"])
        out.append(c)
    note = f"{len(used)} video(s) added"
    if missing:
        note += f"; no suitable video found for {missing} suggestion(s)"
    if errors:
        note += f" — {errors[0]}"
    return out, note, searches


def add_video_details(c: dict) -> dict:
    """An admin's video item: the id from a pasted link, and its title/length from YouTube."""
    from app.core import youtube
    vid = youtube.video_id_from(c.get("url") or c.get("video_id") or "")
    if not vid:
        raise BoardError("That doesn't look like a YouTube link.")
    c["video_id"] = vid
    if youtube.is_configured() and (not c.get("seconds") or c.get("url")):
        try:
            v = youtube.details([vid]).get(vid)
            if v:
                c.update(channel=v["channel"], seconds=v["seconds"], yt_title=v["title"],
                         title=c.get("title") or v["title"])
        except youtube.YouTubeError:
            pass
    return c


def board_path(record: dict, record_id: str) -> str:
    base = (record.get("pdf_path") or f"Book Review/boards/{record_id}.pdf").rsplit(".", 1)[0]
    return f"{base}_board.json"


def load(record: dict) -> dict | None:
    from app.core import storage
    path = record.get("board_path")
    if not path:
        return None
    try:
        return json.loads(storage.download_bytes(path).decode("utf-8"))
    except Exception:
        logger.warning("Board %s could not be read", path)
        return None


def save(record_id: str, record: dict, board: dict) -> str:
    from app.core import storage
    from app.core.firebase_client import init_firebase, update_analysis_record
    path = record.get("board_path") or board_path(record, record_id)
    storage.upload_bytes(json.dumps(board, ensure_ascii=False).encode("utf-8"), path)
    update_analysis_record(init_firebase(), record_id, {"board_path": path, "board_items": len(board["cues"]),
                                                         "board_edited_at": datetime.now(timezone.utc).isoformat()})
    record["board_path"] = path
    return path


def apply_edits(board: dict, edited: list[dict]) -> dict:
    """An admin's edited list. Each item keeps its place in the text (its time follows the audio),
    unless it is marked moved: then its time `t` is kept as set. New items: send moved + t."""
    old = {c["id"]: c for c in board.get("cues", [])}
    cues = []
    for e in edited[:BOARD_MAX_CUES]:
        if e.get("kind") == "video" and (e.get("url") or not e.get("video_id")):
            e = add_video_details(dict(e))
        c = _clean({**old.get(e.get("id"), {}), **e})
        if not c:
            continue
        prev = old.get(c["id"], {})
        c["pos"] = prev.get("pos", 0.0)
        c["found"] = prev.get("found", False)
        if e.get("moved") and e.get("t") is not None:   # the admin set this item's time
            c["t_set"] = max(0.0, round(float(e["t"]), 1))
        if c["kind"] == "derivation":                  # each line: keep its place, or the time set for it
            old_steps = prev.get("steps") or []
            for n, st in enumerate(c["steps"]):
                src = (e.get("steps") or [])[n] if n < len(e.get("steps") or []) else {}
                keep = old_steps[n] if n < len(old_steps) else {}
                st["pos"] = keep.get("pos", c["pos"])
                st["found"] = keep.get("found", False)
                st.pop("t_set", None)
                if src.get("moved") and src.get("t") is not None:
                    st["t_set"] = max(0.0, round(float(src["t"]), 1))
        cues.append(c)
    return {**board, "cues": cues, "edited_at": datetime.now(timezone.utc).isoformat()}
