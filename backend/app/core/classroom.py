"""
BookReview API — app/core/classroom.py
───────────────────────────────────────
Live classrooms: a teacher plays a saved query's teacher-voice recording, students
join from a link as guests, hear the lecture in step with the teacher, and type
questions. Queued questions are answered by the AI, in order, when the teacher's
chosen rule fires:

  "end"    — when the lecture finishes (questions asked after that are answered at once)
  "count"  — as soon as `threshold` questions are waiting (default 5)
  "manual" — only when the teacher clicks "Answer questions now"
  (the button works in every mode)

While the AI answers, the lecture is paused for everyone; the teacher resumes it.

State lives in memory, like app/jobs.py — fine for this app's single Cloud Run
instance (--max-instances 1). A server restart ends any class in progress.

Playback sync: the teacher's player reports play / pause / seek (and a heartbeat
while playing). The state carries {playing, position, updated_at} plus the server's
clock, so each student's player works out where the lecture should be "now" and
corrects itself if it drifts more than a second or so.
"""

from __future__ import annotations

import logging
import math
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from typing import Any

# Tunable limits live in config.py (the "Classroom" block), so they can be changed without
# touching this file. What one answering call sends is described in _build_round_prompt.
from app.config import (
    ANSWER_MAX_TOKENS, BOOK_CHUNK_CHARS, BOOK_CONTEXT_CHARS, CALL_MAX_TOKENS, CLASS_MATCH_PREFIX_CHARS,
    FULL_BOOK_CHARS,
    FULL_LECTURE_CHARS, IDLE_EXPIRY_SECONDS, LECTURE_AFTER_CHARS, LECTURE_BEFORE_CHARS,
    LECTURE_CONTEXT_CHARS, MAX_PENDING_PER_STUDENT, MAX_QUESTION_CHARS, MAX_QUESTIONS_PER_CALL,
    MAX_STUDENTS, NOW_AFTER_CHARS, NOW_BEFORE_CHARS, RECENT_QA_IN_PROMPT,
)

logger = logging.getLogger(__name__)


MATERIAL_MODES = ("auto", "relevant", "full")


def _material_default() -> str:
    """config.CLASSROOM_MATERIAL_DEFAULT, read when a class is created."""
    from app.config import CLASSROOM_MATERIAL_DEFAULT
    return CLASSROOM_MATERIAL_DEFAULT if CLASSROOM_MATERIAL_DEFAULT in MATERIAL_MODES else "auto"


def material_size(room: "Classroom") -> int:
    """Characters of book material + lecture this class could send in full."""
    return len("\n\n---\n\n".join(room.prompts)) + len(room.lecture_text or "")


def effective_material(room: "Classroom") -> str:
    """"relevant" or "full" for the next round ("auto" resolved by size)."""
    if room.material in ("relevant", "full"):
        return room.material
    from app.config import CLASS_SEND_ALL_UNDER_CHARS
    return "full" if material_size(room) <= CLASS_SEND_ALL_UNDER_CHARS else "relevant"


@dataclass
class Student:
    id: str
    name: str
    token: str
    joined_at: float
    last_seen: float
    removed: bool = False


@dataclass
class Classroom:
    code: str
    record_id: str
    title: str
    book_title: str
    lecture_question: str
    lecture_text: str
    prompts: list[str]
    audio_path: str
    duration: float
    model_id: str
    max_tokens: int
    teacher_email: str
    teacher_name: str
    teacher_session: str
    mode: str                     # "end" | "count" | "manual"
    threshold: int
    created_at: float
    status: str = "waiting"       # waiting | lecture | answering | finished | ended
    lecture_finished: bool = False
    playing: bool = False
    position: float = 0.0
    updated_at: float = 0.0
    students: dict[str, Student] = field(default_factory=dict)
    messages: list[dict] = field(default_factory=list)
    queue: list[int] = field(default_factory=list)    # message seqs of unanswered questions
    seq: int = 0
    last_activity: float = 0.0
    context_source: str = ""      # "saved" | "chapter" | "search" | "" (lecture text only)
    # What the AI answers have cost so far (charged to the teacher). Teacher-only in the state.
    # Teacher's answering settings (changeable during the class from the console):
    thinking: str | None = None   # "minimal" | "low" | "medium" | "high" | None (model default)
    batch: bool = True            # True: one AI call per round of waiting questions
    material: str = field(default_factory=lambda: _material_default())   # "auto" | "relevant" | "full"
                                  # True: only the relevant lecture part + book passages
    usage: dict = field(default_factory=lambda: {"calls": 0, "answers": 0, "input": 0, "output": 0,
                                                  "reasoning": 0, "cost_usd": 0.0, "retrieval_usd": 0.0,
                                                  "estimated": False})
    # Search by meaning (see _retrieve): the book's index (limited to the lesson's chapter or the
    # passages the lesson used), the lecture's own index, and the side panel's ranking model.
    book_file: str = ""
    chapter: str = ""
    rerank_model: str = "none"
    lecture_index_path: str = ""
    lecture_indexed_at: str = ""
    retrieval_note: str = ""      # shown to the teacher: what the last round searched, or why it fell back
    exam: dict | None = None      # 📝 the class's exam, if the teacher started one (see core/exam.py)
    board: list = field(default_factory=list)   # 🧑‍🏫 board items [{id, kind, title, points|latex, t, live?}]
    board_v: int = 0              # changes whenever the board does; clients fetch it only then
    video: dict | None = None     # 📺 a board video the teacher is showing to everyone (see video_control)
    videos_shown: list = field(default_factory=list)   # board videos already opened (auto-play opens each once)


_classes: dict[str, Classroom] = {}
_lock = threading.RLock()


class ClassroomError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


# ── helpers ────────────────────────────────────────────────────────────────

def _now() -> float:
    return time.time()


def _expire_old() -> None:
    cutoff = _now() - IDLE_EXPIRY_SECONDS
    for code in [c for c, room in _classes.items() if room.last_activity < cutoff]:
        _classes.pop(code, None)


def _add_message(room: Classroom, kind: str, text: str, **extra) -> dict:
    room.seq += 1
    msg = {"seq": room.seq, "kind": kind, "text": text, "at": _now(), **extra}
    room.messages.append(msg)
    room.last_activity = _now()
    return msg


def _current_position(room: Classroom) -> float:
    pos = room.position + (_now() - room.updated_at if room.playing else 0.0)
    return max(0.0, min(pos, room.duration or pos))


def _set_playback(room: Classroom, playing: bool, position: float | None = None) -> None:
    room.position = _current_position(room) if position is None else max(0.0, float(position))
    room.playing = playing
    room.updated_at = _now()
    room.last_activity = room.updated_at


def get(code: str) -> Classroom:
    with _lock:
        _expire_old()
        room = _classes.get(code)
        if not room or room.status == "ended":
            raise ClassroomError("This class has ended or the link is wrong.", 404)
        return room


def _mmss(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}:{s % 60:02d}"


# ── teacher actions ────────────────────────────────────────────────────────

def create(*, record_id: str, title: str, book_title: str, lecture_question: str, lecture_text: str,
           prompts: list[str], audio_path: str, duration: float, model_id: str, max_tokens: int,
           teacher_email: str, teacher_name: str, teacher_session: str, mode: str, threshold: int,
           book_file: str = "", chapter: str = "", rerank_model: str = "none",
           lecture_index_path: str = "", lecture_indexed_at: str = "") -> Classroom:
    if mode not in ("end", "count", "manual"):
        raise ClassroomError("Answer mode must be end, count or manual.")
    with _lock:
        _expire_old()
        code = secrets.token_urlsafe(9)
        from app.config import THINKING_LEVELS
        from app.core.thinking import fit as _fit_thinking
        room = Classroom(
            thinking=(_fit_thinking(model_id, THINKING_LEVELS.get("classroom")) or {}).get("name"),
            code=code, record_id=record_id, title=title, book_title=book_title,
            lecture_question=lecture_question, lecture_text=lecture_text, prompts=prompts,
            audio_path=audio_path, duration=float(duration or 0), model_id=model_id,
            max_tokens=max_tokens, teacher_email=teacher_email, teacher_name=teacher_name,
            teacher_session=teacher_session, mode=mode, threshold=max(1, min(int(threshold or 5), 50)),
            created_at=_now(), last_activity=_now(), updated_at=_now(),
            book_file=book_file or "", chapter=chapter or "", rerank_model=rerank_model or "none",
            lecture_index_path=lecture_index_path or "", lecture_indexed_at=lecture_indexed_at or "",
        )
        rule = {"end": "at the end of the lecture",
                "count": f"whenever {room.threshold} questions are waiting",
                "manual": "when the teacher asks for them"}[mode]
        _add_message(room, "system", f"Class opened. Type your questions any time — the AI will answer them {rule}.")
        _classes[code] = room
        return room


def owned(code: str, email: str, is_admin: bool) -> Classroom:
    room = get(code)
    if room.teacher_email != email and not is_admin:
        raise ClassroomError("Only the teacher who started this class can do that.", 403)
    return room


def list_for_teacher(email: str) -> list[dict]:
    with _lock:
        _expire_old()
        return [{"code": r.code, "title": r.title, "status": r.status, "record_id": r.record_id,
                 "students": sum(1 for s in r.students.values() if not s.removed)}
                for r in _classes.values() if r.teacher_email == email and r.status != "ended"]


def _thinking_choices(model_id: str) -> list[str]:
    from app.core.thinking import allowed as _allowed_thinking
    return _allowed_thinking(model_id)


def update_settings(room: Classroom, thinking: str | None = "keep", batch: bool | None = None,
                    material: str | None = None) -> dict:
    """Teacher changes how questions are answered; takes effect from the next AI call."""
    with _lock:
        changes = []
        if thinking != "keep":
            from app.core.thinking import allowed as _allowed_thinking, has_level as _has_level
            ok = _allowed_thinking(room.model_id)
            if thinking is not None and not _has_level(room.model_id, thinking):
                raise ClassroomError(f"Thinking '{thinking}' isn't enabled for this model "
                                     f"(allowed: {', '.join(ok) or 'none'}). See Masters → Thinking Levels.")
            if thinking != room.thinking:
                room.thinking = thinking
                changes.append(f"thinking {thinking or 'model default'}")
        if batch is not None and batch != room.batch:
            room.batch = bool(batch)
            changes.append("one call per round" if room.batch else "one call per question")
        if material is not None and material != room.material:
            if material not in MATERIAL_MODES:
                raise ClassroomError("Material must be auto, relevant or full.")
            room.material = material
            changes.append({"auto": "material chosen automatically", "relevant": "search for relevant material",
                            "full": "send all material"}[material])
        if changes:
            room.last_activity = _now()
        return {"thinking": room.thinking, "batch": room.batch, "material": room.material,
                "material_effective": effective_material(room), "changed": changes}


def write_on_board(room: Classroom, item: dict) -> dict:
    """The teacher's own board item: shown from the current point of the lecture onwards."""
    from app.core import board as board_mod
    cue = board_mod._clean({**item, "id": None})
    if not cue:
        raise ClassroomError("Write a formula, or a title or a point.")
    with _lock:
        if room.status == "ended":
            raise ClassroomError("The class has ended.")
        cue.update(t=round(_current_position(room), 1), live=True)
        cue.pop("anchor", None)
        room.board.append(cue)
        room.board.sort(key=lambda c: c.get("t", 0))
        room.board_v += 1
    return cue


def remove_from_board(room: Classroom, cue_id: str) -> None:
    with _lock:
        before = len(room.board)
        room.board = [c for c in room.board if c.get("id") != cue_id]
        if len(room.board) == before:
            raise ClassroomError("That board item is gone.", 404)
        room.board_v += 1


def video_control(room: Classroom, action: str, cue_id: str = "", position: float | None = None,
                  autoplay: bool = False) -> None:
    """📺 The teacher shows a board video to the class, mirrored like the lecture:
    open (pauses the lecture) / play / pause / seek / sync (heartbeat) / close."""
    with _lock:
        if room.status == "ended":
            raise ClassroomError("The class has ended.")
        if action == "open":
            cue = next((c for c in room.board if c.get("id") == cue_id and c.get("kind") == "video"
                        and c.get("video_id")), None)
            if not cue:
                raise ClassroomError("That video isn't on the board.", 404)
            if room.playing:
                _set_playback(room, False)
            room.video = {"cue_id": cue_id, "video_id": cue["video_id"], "title": cue.get("title", ""),
                          "channel": cue.get("channel", ""), "seconds": cue.get("seconds", 0),
                          "playing": bool(autoplay), "position": float(cue.get("start") or 0), "updated_at": _now()}
            if cue_id not in room.videos_shown:
                room.videos_shown.append(cue_id)
            _add_message(room, "system", f"📺 The teacher is showing a video: {cue.get('title', '')}.")
            return
        v = room.video
        if not v:
            raise ClassroomError("No video is open.", 409)
        if action == "close":
            room.video = None
            _add_message(room, "system", "📺 Back to the lecture.")
            return
        if action not in ("play", "pause", "seek", "sync"):
            raise ClassroomError("Unknown action.")
        cur = v["position"] + (_now() - v["updated_at"] if v["playing"] else 0.0)
        v["position"] = max(0.0, float(position)) if position is not None else cur
        v["playing"] = action == "play" or (action in ("seek", "sync") and v["playing"])
        v["updated_at"] = _now()
        room.last_activity = v["updated_at"]


def control(room: Classroom, action: str, position: float | None) -> None:
    """play / pause / seek / sync (heartbeat) / ended — from the teacher's player."""
    trigger = False
    with _lock:
        if room.status == "answering" and action == "play":
            raise ClassroomError("The AI is still answering — the lecture can resume when it's done.", 409)
        if action == "play":
            if room.status in ("waiting", "finished"):
                room.status = "lecture"
            if room.lecture_finished and position is not None and position < (room.duration or 0) - 1:
                room.lecture_finished = False     # teacher replays part of it
            _set_playback(room, True, position)
        elif action == "pause":
            _set_playback(room, False, position)
        elif action in ("seek", "sync"):
            _set_playback(room, room.playing, position)
        elif action == "ended":
            _set_playback(room, False, room.duration or position)
            room.lecture_finished = True
            room.status = "finished"
            _add_message(room, "system", "The lecture has finished.")
            trigger = room.mode == "end" and bool(room.queue)
        else:
            raise ClassroomError("Unknown action.")
    if trigger:
        start_answering(room, reason="the lecture has finished")


def remove_student(room: Classroom, student_id: str) -> None:
    with _lock:
        st = room.students.get(student_id)
        if not st:
            raise ClassroomError("No such student.", 404)
        st.removed = True
        room.queue = [q for q in room.queue
                      if next((m for m in room.messages if m["seq"] == q), {}).get("student_id") != student_id]
        _add_message(room, "system", f"{st.name} was removed by the teacher.")


def end(room: Classroom) -> None:
    with _lock:
        _set_playback(room, False)
        room.status = "ended"
        _add_message(room, "system", "The teacher has ended the class.")


# ── students ───────────────────────────────────────────────────────────────

def join(room: Classroom, name: str) -> Student:
    # "(teacher)" is reserved for the teacher's own questions.
    name = " ".join(re.sub(r"\(\s*teacher\s*\)", "", name or "", flags=re.I).split())[:40]
    if not name:
        raise ClassroomError("Please enter your name.")
    with _lock:
        active = [s for s in room.students.values() if not s.removed]
        if len(active) >= MAX_STUDENTS:
            raise ClassroomError("This class is full.", 409)
        taken = {s.name.lower() for s in active}
        base, n = name, 2
        while name.lower() in taken:
            name = f"{base} ({n})"
            n += 1
        st = Student(id=secrets.token_hex(4), name=name, token=secrets.token_urlsafe(16),
                     joined_at=_now(), last_seen=_now())
        room.students[st.id] = st
        _add_message(room, "system", f"{st.name} joined.")
        return st


def student_by_token(room: Classroom, token: str) -> Student:
    st = next((s for s in room.students.values() if secrets.compare_digest(s.token, token or "")), None)
    if not st:
        raise ClassroomError("Please join the class first.", 401)
    if st.removed:
        raise ClassroomError("The teacher removed you from this class.", 403)
    st.last_seen = _now()
    return st


def ask_as_teacher(room: Classroom, text: str) -> dict:
    """The teacher's own question: shown to everyone as from the teacher, queued like any
    other (no per-person limit), answered by the same rule or by "Answer questions now"."""
    teacher = Student(id="teacher", name=f"{room.teacher_name} (teacher)", token="",
                      joined_at=room.created_at, last_seen=_now())
    return ask(room, teacher, text, limit=False)


def ask(room: Classroom, student: Student, text: str, limit: bool = True) -> dict:
    text = (text or "").strip()
    if not text:
        raise ClassroomError("Type a question first.")
    if len(text) > MAX_QUESTION_CHARS:
        raise ClassroomError(f"Please keep questions under {MAX_QUESTION_CHARS} characters.")
    trigger = None
    with _lock:
        mine = sum(1 for q in room.queue
                   if next((m for m in room.messages if m["seq"] == q), {}).get("student_id") == student.id)
        if limit and mine >= MAX_PENDING_PER_STUDENT:
            raise ClassroomError(f"You already have {mine} questions waiting — they'll be answered soon.", 429)
        msg = _add_message(room, "question", text, student_id=student.id, name=student.name,
                           from_teacher=student.id == "teacher",
                           at_position=round(_current_position(room), 1))
        room.queue.append(msg["seq"])
        if room.status != "answering":
            if room.mode == "count" and len(room.queue) >= room.threshold:
                trigger = f"{len(room.queue)} questions are waiting"
            elif room.lecture_finished:
                trigger = "the lecture has finished"
    if trigger:
        start_answering(room, reason=trigger)
    return msg


# ── state for polling ──────────────────────────────────────────────────────

def state(room: Classroom, since: int = 0, teacher: bool = False, student_id: str = "",
          board_v: int = -1) -> dict[str, Any]:
    from app.core import exam as _exam
    with _lock:
        out = {
            "code": room.code, "title": room.title, "book_title": room.book_title,
            "teacher_name": room.teacher_name, "status": room.status, "mode": room.mode,
            "threshold": room.threshold, "lecture_finished": room.lecture_finished,
            "playback": {"playing": room.playing, "position": room.position,
                         "updated_at": room.updated_at, "duration": room.duration},
            "server_now": _now(),
            "queue_count": len(room.queue),
            "student_count": sum(1 for s in room.students.values() if not s.removed),
            "messages": [m if teacher else {k: v for k, v in m.items() if k != "usage"}
                         for m in room.messages if m["seq"] > since],
            "last_seq": room.seq,
            "exam": _exam.view(room, student_id=student_id, teacher=teacher),
            "board_v": room.board_v,
            "video": dict(room.video) if room.video else None,
            "videos_shown": list(room.videos_shown),
            # The board only when the client's copy is out of date (it can be long).
            **({"board": list(room.board)} if board_v != room.board_v else {}),
        }
        if teacher:
            out["students"] = [{"id": s.id, "name": s.name, "online": _now() - s.last_seen < 20}
                               for s in room.students.values() if not s.removed]
            out["has_book_context"] = bool(room.prompts)
            out["context_source"] = room.context_source
            out["usage"] = dict(room.usage)
            from app.config import CLASS_SEND_ALL_UNDER_CHARS
            eff = effective_material(room)
            out["settings"] = {"thinking": room.thinking, "batch": room.batch,
                               "material": room.material, "material_effective": eff,
                               "focused": eff == "relevant",
                               "material_size": material_size(room), "send_all_under": CLASS_SEND_ALL_UNDER_CHARS,
                               "retrieval": _retrieval_summary(room), "retrieval_note": room.retrieval_note,
                               "thinking_choices": _thinking_choices(room.model_id)}
            out["model_id"] = room.model_id
        return out


# ── AI answers ─────────────────────────────────────────────────────────────

_WORD_RE = re.compile(r"[a-zA-Z\u00C0-\u024F][a-zA-Z\u00C0-\u024F0-9'-]{2,}")
_STOPWORDS = set("""the and for are but not you your with this that from have has had was were what when
where which who whom why how can could would should will shall about into than then them they their
there these those does did doing done its it's also just like more most such some any all each other
very much many only over under again further here once both few own same too while between through
during before after above below off out upon our ours his her hers him she he we us i me my mine of to
in on at by an a is be been being do as if or so no nor up down please explain tell describe mean
meant say said know understand question answer""".split())


def _terms(text: str) -> list[str]:
    return [w for w in (m.group(0).lower() for m in _WORD_RE.finditer(text or "")) if w not in _STOPWORDS]


def _lecture_outline(room: Classroom) -> str:
    """The lecture's numbered part headings ("3. 2.1.2 The de Broglie Waves"), so the AI knows its shape."""
    heads = [ln.strip() for ln in room.lecture_text.splitlines()
             if re.match(r"^\s*\d{1,2}\.\s+\S.{1,120}$", ln) and not ln.rstrip().endswith((".", ",", ";", ":"))]
    return "\n".join(heads[:40])


def _lecture_excerpts(room: Classroom, questions: list[dict]) -> str:
    """The stretch of lecture just before (and a little after) each question was asked — the part the
    student is asking about. Positions map onto the text in proportion to the recording's length."""
    text = room.lecture_text
    if not text:
        return ""
    windows = []
    for q in questions:
        if room.duration and q.get("at_position") is not None:
            frac = max(0.0, min(1.0, float(q["at_position"]) / room.duration))
            idx = int(frac * len(text))
        else:
            idx = len(text) if room.lecture_finished else LECTURE_BEFORE_CHARS
        windows.append([max(0, idx - LECTURE_BEFORE_CHARS), min(len(text), idx + LECTURE_AFTER_CHARS)])
    windows.sort()
    merged: list[list[int]] = []
    for a, b in windows:
        if merged and a <= merged[-1][1] + 200:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    parts, used = [], 0
    for a, b in merged:
        piece = text[a:b]
        if used + len(piece) > LECTURE_CONTEXT_CHARS:
            piece = piece[: max(0, LECTURE_CONTEXT_CHARS - used)]
        if not piece:
            break
        parts.append(("[…] " if a > 0 else "") + piece.strip() + (" […]" if b < len(text) else ""))
        used += len(piece)
    return "\n\n".join(parts)


def _book_chunks(room: Classroom) -> list[str]:
    cached = getattr(room, "_chunks", None)
    if cached is not None:
        return cached
    chunks: list[str] = []
    for prompt in room.prompts:
        cur = ""
        for para in re.split(r"\n\s*\n", prompt):
            para = para.strip()
            if not para:
                continue
            if cur and len(cur) + len(para) > BOOK_CHUNK_CHARS:
                chunks.append(cur)
                cur = para
            else:
                cur = f"{cur}\n\n{para}" if cur else para
        if cur:
            chunks.append(cur)
    room._chunks = chunks
    return chunks


def _relevant_book_material(room: Classroom, questions: list[dict], lecture_bits: str) -> str:
    """The book passages that best match these questions (plus, weakly, the lecture around them),
    scored by shared words weighted by rarity — no API call. Kept in book order."""
    chunks = _book_chunks(room)
    if not chunks:
        return ""
    chunk_terms = [set(_terms(c)) for c in chunks]
    df: dict[str, int] = {}
    for ts in chunk_terms:
        for t in ts:
            df[t] = df.get(t, 0) + 1
    n = len(chunks)
    q_weight: dict[str, float] = {}
    for t in _terms(" ".join(q["text"] for q in questions)):
        q_weight[t] = 1.0
    for t in _terms(lecture_bits):
        q_weight.setdefault(t, 0.25)
    scores = []
    for i, ts in enumerate(chunk_terms):
        sc = sum(w * math.log(1 + n / df[t]) for t, w in q_weight.items() if t in ts)
        scores.append((sc, i))
    picked, used = [], 0
    for sc, i in sorted(scores, reverse=True):
        if sc <= 0 or used + len(chunks[i]) > BOOK_CONTEXT_CHARS:
            continue
        picked.append(i)
        used += len(chunks[i])
    return "\n\n---\n\n".join(chunks[i] for i in sorted(picked))


# ─── Search by meaning ──────────────────────────────────────────────────────────


def _key(text: str) -> str:
    return " ".join((text or "").split())[:CLASS_MATCH_PREFIX_CHARS]


def _retrieval_summary(room: Classroom) -> str:
    parts = ["book index" + (f' (chapter "{room.chapter}")' if room.chapter else
                             " (the lesson's passages)" if room.prompts else "")]
    parts.append("lecture index" if room.lecture_index_path else "lecture around the question's time")
    rank = "" if room.rerank_model in ("", "none", None) else f", ranked by {room.rerank_model}"
    return " + ".join(parts) + rank


def _book_store(room: Classroom):
    """The book's FAISS store and the rule that keeps a passage: same chapter, or one of the
    passages the lesson was written from. Cached on the room."""
    if getattr(room, "_book", None) is not None:
        return room._book
    from app.core.embedder import load_vectorstore
    vs = load_vectorstore(room.book_file) if room.book_file else None
    allowed = None
    if vs is not None and not room.chapter and room.prompts:
        material = " ".join(" ".join(room.prompts).split())     # the lesson's saved material, one line
        from app.core.chapter_lesson import _docs_in_book_order
        allowed = {_key(d.page_content) for d in _docs_in_book_order(vs)
                   if _key(d.page_content) in material}
        if not allowed:
            allowed = None                    # material came from elsewhere: search the whole book
    order = {}
    if vs is not None:
        from app.core.chapter_lesson import _docs_in_book_order
        order = {_key(d.page_content): i for i, d in enumerate(_docs_in_book_order(vs))}
    room._book = (vs, allowed, order)
    return room._book


def _lecture_store(room: Classroom):
    if getattr(room, "_lecture", None) is not None:
        return room._lecture
    from app.core import lecture_index
    vs = lecture_index.load({"lecture_index_path": room.lecture_index_path,
                             "lecture_indexed_at": room.lecture_indexed_at}) if room.lecture_index_path else None
    room._lecture = vs or False
    return room._lecture


def _retrieve(room: Classroom, questions: list[dict]) -> dict | None:
    """Book passages and lecture pieces for these questions, found by meaning and ranked with the
    class's ranking model. None when the book can't be searched (the caller then falls back to
    word matching). Costs (question embedding, ranking) are charged to the teacher here."""
    from app.config import (CLASS_BOOK_HITS_PER_QUESTION, CLASS_LECTURE_HITS_CHARS,
                            CLASS_LECTURE_HITS_PER_QUESTION, EMBEDDING_MODEL)
    from app.core.billing import embedding_cost_usd, get_service_prices, rank_key_for, rank_label
    from app.core.embedder import embed_query_paced
    from app.core.firebase_client import charge_wallet, init_firebase
    from app.core.reranker import rerank
    from app.core.token_tracker import log_usage

    vs, allowed, order = _book_store(room)
    if vs is None:
        room.retrieval_note = "The book's index isn't available; used word matching on the lesson's material."
        return None
    lecture_vs = _lecture_store(room) or None
    db = init_firebase()
    prices = get_service_prices(db)
    cost = 0.0

    # 1. One vector per question (questions in a round can be about different things).
    t0 = time.perf_counter()
    vectors = [embed_query_paced(q["text"]) for q in questions]
    est = max(1, sum(len(q["text"]) for q in questions) // 4)
    try:
        c = embedding_cost_usd(est, prices)
        cost += c
        log_usage(room.teacher_session, f"Class question embedding ({EMBEDDING_MODEL.split('/')[-1]})", est, 0,
                  time.perf_counter() - t0, estimated=True, cost_usd=c)
        charge_wallet(db, room.teacher_email, c, kind="embedding", label="ClassEmbedding", input_tokens=est)
    except Exception:
        logger.warning("Class %s: could not price the question embedding", room.code)

    # 2. Book: search the whole index, keep only the lesson's chapter / passages, top-k per question.
    total = getattr(getattr(vs, "index", None), "ntotal", None) or 50
    filtered = bool(room.chapter or allowed)
    candidates: dict[str, dict] = {}
    for vec in vectors:
        hits = vs.similarity_search_with_score_by_vector(vec, k=total if filtered else CLASS_BOOK_HITS_PER_QUESTION)
        kept = 0
        for doc, dist in hits:
            k = _key(doc.page_content)
            if room.chapter and doc.metadata.get("chapter") != room.chapter:
                continue
            if allowed is not None and k not in allowed:
                continue
            c = candidates.setdefault(k, {"kind": "book", "text": doc.page_content, "dist": float(dist),
                                          "pos": order.get(k, 10**9)})
            c["dist"] = min(c["dist"], float(dist))
            kept += 1
            if kept >= CLASS_BOOK_HITS_PER_QUESTION:
                break

    # 3. Lecture: its own small index, top-k per question.
    if lecture_vs is not None:
        for vec in vectors:
            for doc, dist in lecture_vs.similarity_search_with_score_by_vector(vec, k=CLASS_LECTURE_HITS_PER_QUESTION):
                k = "L:" + _key(doc.page_content)
                c = candidates.setdefault(k, {"kind": "lecture", "text": doc.page_content, "dist": float(dist),
                                              "pos": int(doc.metadata.get("start") or 0),
                                              "at": doc.metadata.get("at_seconds")})
                c["dist"] = min(c["dist"], float(dist))
    items = list(candidates.values())
    if not items:
        room.retrieval_note = "No passages matched in the chapter / lesson; used word matching."
        return None

    # 4. Rank with the side panel's model (all candidates together, against all the questions).
    ranked_by = ""
    if room.rerank_model not in ("", "none", None):
        query = "\n".join(q["text"] for q in questions)
        outcome = rerank(query, [it["text"] for it in items], room.rerank_model, room.teacher_session,
                         prices=prices)
        if rank_key_for(outcome.used) == "cohere":        # Gemini's own call is logged by invoke_tracked
            log_usage(room.teacher_session, f"Class rerank ({rank_label(prices, outcome.used)})",
                      outcome.tokens_in, 0, outcome.elapsed_s, estimated=True, cost_usd=outcome.cost_usd)
        if outcome.cost_usd > 0:
            cost += outcome.cost_usd
            charge_wallet(db, room.teacher_email, outcome.cost_usd, kind="rerank",
                          label=f"ClassRerank:{rank_label(prices, room.rerank_model)}", detail=room.rerank_model)
        if outcome.scores:
            for it, sc in zip(items, outcome.scores):
                it["score"] = sc
            ranked_by = rank_label(prices, outcome.used)
        elif outcome.note:
            room.retrieval_note = outcome.note
    if any("score" in it for it in items):
        items.sort(key=lambda it: -it.get("score", 0.0))
    else:
        items.sort(key=lambda it: it["dist"])          # FAISS distance: lower = closer

    # 5. Fill the budgets, best first; then present in book / lecture order.
    book, lect, used_b, used_l = [], [], 0, 0
    for it in items:
        n = len(it["text"])
        if it["kind"] == "book" and used_b + n <= BOOK_CONTEXT_CHARS:
            book.append(it); used_b += n
        elif it["kind"] == "lecture" and used_l + n <= CLASS_LECTURE_HITS_CHARS:
            lect.append(it); used_l += n
    book.sort(key=lambda it: it["pos"])
    lect.sort(key=lambda it: it["pos"])
    room.retrieval_note = (f"Last round: {len(book)} book passage(s)"
                           + (f" + {len(lect)} lecture piece(s)" if lecture_vs is not None else
                              " (lecture not embedded: only the part around the question's time)")
                           + (f", ranked by {ranked_by}" if ranked_by else ""))
    return {"book": book, "lecture": lect, "cost_usd": cost, "lecture_indexed": lecture_vs is not None}


def _lecture_now(room: Classroom, questions: list[dict], before: int, after: int) -> list[tuple[int, int, float | None]]:
    """Character windows of the lecture around the moment each question was asked:
    (start, end, latest question time in seconds or None)."""
    text = room.lecture_text
    out = []
    for q in questions:
        at = None
        if room.duration and q.get("at_position") is not None:
            at = float(q["at_position"])
            idx = int(max(0.0, min(1.0, at / room.duration)) * len(text))
        else:
            idx = len(text) if room.lecture_finished else before
        out.append((max(0, idx - before), min(len(text), idx + after), at))
    out.sort(key=lambda w: w[0])
    merged: list[list] = []
    for a, b, at in out:
        if merged and a <= merged[-1][1] + 200:
            merged[-1][1] = max(merged[-1][1], b)
            if at is not None:
                merged[-1][2] = max(at, merged[-1][2] or 0)
        else:
            merged.append([a, b, at])
    return [(a, b, at) for a, b, at in merged]


def _format_retrieved(room: Classroom, questions: list[dict], found: dict) -> tuple[str, str]:
    """(book section, lecture section) text for the prompt."""
    book = "\n\n---\n\n".join(it["text"] for it in found["book"])
    text = room.lecture_text
    windows = _lecture_now(room, questions, NOW_BEFORE_CHARS if found["lecture_indexed"] else LECTURE_BEFORE_CHARS,
                           NOW_AFTER_CHARS if found["lecture_indexed"] else LECTURE_AFTER_CHARS)
    lines = []
    for a, b, at in windows:
        label = f"What was being said when the question was asked (at {_mmss(at)})" if at is not None \
            else "What was being said when the question was asked"
        lines.append(f"[{label}]\n{text[a:b]}")
    for it in found["lecture"]:
        start = it["pos"]
        if any(a <= start <= b for a, b, _ in windows):  # already in "what was being said"
            continue
        when = f"around {_mmss(it['at'])}" if it.get("at") is not None else "elsewhere in the lecture"
        lines.append(f"[Earlier/later in the lecture, {when}]\n{it['text']}")
    lecture = "\n\n".join(lines)[:LECTURE_CONTEXT_CHARS + 6000]
    return book, lecture


def _build_round_prompt(room: Classroom, questions: list[dict], recent: list[tuple[dict, dict]],
                        focused: bool = True, found: dict | None = None) -> str:
    if focused and found:
        book, lecture_bits = _format_retrieved(room, questions, found)
        outline = _lecture_outline(room)
        lecture_heading = ("=== The lecture: what was just said, and other parts about these questions ==="
                           if found["lecture_indexed"] else
                           "=== What the lecture said around the time of these questions ===")
        book_heading = "=== Book passages about these questions ==="
    elif focused:
        lecture_bits = _lecture_excerpts(room, questions)
        book = _relevant_book_material(room, questions, lecture_bits)
        outline = _lecture_outline(room)
        lecture_heading = "=== What the lecture said around the time of these questions ==="
        book_heading = "=== Relevant book material ==="
    else:
        # Teacher chose "full material": everything, as the class first worked (costs far more).
        lecture_bits = room.lecture_text[:FULL_LECTURE_CHARS]
        book = "\n\n---\n\n".join(room.prompts)[:FULL_BOOK_CHARS]
        outline = ""
        lecture_heading = "=== The lecture the students are listening to ==="
        book_heading = "=== Book material the lecture was written from ==="
    n = len(questions)
    lines = [
        "You are the teaching assistant in a live class. The teacher is playing a recorded lecture from "
        f"the book \"{room.book_title}\" and students type questions during it.",
        "Answer each question the way a good teacher would speak to the class: explain rather than just "
        "state, define symbols, and connect the answer to what the lecture said. Base your answers on the "
        "lecture and book material below; if a question goes beyond them, say so in one sentence and then "
        "answer from general knowledge. If a question is off-topic or inappropriate, politely steer back.",
        "Plain text only (no markdown, headings or bullet lists); equations in readable plain-text "
        "notation. Usually 80–250 words per answer; longer only if a question truly needs a derivation.",
        "",
        f"The lecture was written for this request: {room.lecture_question}",
    ]
    if outline:
        lines += ["", "=== Lecture outline ===", outline]
    lines += ["", book_heading,
              book or "(no book material saved for this lecture — rely on the lecture text)"]
    if lecture_bits:
        lines += ["", lecture_heading, lecture_bits]
    if recent:
        lines += ["", "=== Earlier questions in this class (for continuity; don't repeat these answers) ==="]
        for qq, aa in recent:
            lines.append(f"Q ({qq.get('name')}): {qq['text']}\nA: {aa['text'][:500]}")
    lines += ["", f"=== {n} question{'s' if n != 1 else ''} to answer, in order ==="]
    for i, q in enumerate(questions, 1):
        where = f" (asked at {_mmss(q.get('at_position') or 0)} of {_mmss(room.duration)})" if room.duration else ""
        lines.append(f"Question {i}, from {q.get('name')}{where}:\n{q['text']}")
    lines += ["", "Answer every question separately and in order. Start each answer with its marker on a "
                  "line of its own, exactly like this:",
              "\n".join(f"<<<ANSWER {i}>>>" for i in range(1, n + 1)),
              "Write nothing before the first marker."]
    return "\n".join(lines)


_MARKER_RE = re.compile(r"<<<\s*ANSWER\s*(\d+)\s*>>>", re.I)


def _split_answers(text: str, n: int) -> dict[int, str]:
    """{question number: answer} from the markers; a single question with no marker is the whole text."""
    pieces = _MARKER_RE.split(text or "")
    out: dict[int, str] = {}
    for j in range(1, len(pieces) - 1, 2):
        try:
            k = int(pieces[j])
        except ValueError:
            continue
        body = pieces[j + 1].strip()
        if 1 <= k <= n and body and k not in out:
            out[k] = body
    if not out and n == 1 and (text or "").strip():
        out[1] = text.strip()
    return out


def _usage_of(resp, prompt: str, text: str, pricing: dict, cost_fn, seconds: float) -> dict:
    """Tokens and cost of one answer — the same figures invoke_tracked charged (it reads
    usage_metadata, or estimates ~4 characters per token when the provider reports none)."""
    meta = getattr(resp, "usage_metadata", None) or {}
    inp, out = int(meta.get("input_tokens", 0) or 0), int(meta.get("output_tokens", 0) or 0)
    from app.core.token_tracker import reasoning_tokens
    rsn = reasoning_tokens(meta)          # thinking tokens: part of `out`, not extra
    estimated = not (inp or out)
    if estimated:
        inp, out, rsn = max(1, len(prompt) // 4), max(1, len(text) // 4), 0
    return {"input": inp, "output": out, "reasoning": rsn, "cost_usd": round(cost_fn(pricing, inp, out), 6),
            "seconds": round(seconds, 1), "estimated": estimated}


def start_answering(room: Classroom, reason: str) -> bool:
    """Pauses the lecture and answers every waiting question in order, in the background."""
    with _lock:
        if room.status in ("answering", "ended") or not room.queue:
            return False
        room.status = "answering"
        was_playing = room.playing
        _set_playback(room, False)
        n = len(room.queue)
        _add_message(room, "system",
                     f"⏸ {'Lecture paused — ' if was_playing else ''}answering {n} question{'s' if n != 1 else ''} "
                     f"({reason}).")
    threading.Thread(target=_answer_loop, args=(room,), daemon=True, name=f"class-{room.code}").start()
    return True


def _answer_loop(room: Classroom) -> None:
    """Answers the waiting questions in rounds: ONE AI call per round of up to MAX_QUESTIONS_PER_CALL
    questions, sharing one compact context (outline + matching book passages + the lecture around the
    questions). A question the reply leaves out is retried on its own."""
    from app.core.billing import token_cost_usd
    from app.core.firebase_client import get_llm, get_model_pricing, init_firebase, record_classroom_answer
    from app.core.llm_response import extract_text
    from app.core.token_tracker import InsufficientBalanceError, invoke_tracked
    stopped_reason = None
    try:
        db = init_firebase()
        pricing = get_model_pricing(db, room.model_id) or {}
        llm = get_llm(room.model_id, max_tokens=int(pricing.get("max_tokens", 0) or room.max_tokens or 0))
        retry_alone: list[int] = []
        while True:
            with _lock:
                if room.status != "answering":
                    break
                pending = [s for s in room.queue]
                if not pending:
                    break
                # Questions a multi-question reply skipped go one at a time.
                per_call = MAX_QUESTIONS_PER_CALL if room.batch else 1
                thinking, focused = room.thinking, effective_material(room) == "relevant"
                batch_seqs = [retry_alone.pop(0)] if retry_alone and retry_alone[0] in pending \
                    else pending[:per_call]
                retry_alone = [s for s in retry_alone if s in pending and s not in batch_seqs]
                by_seq = {m["seq"]: m for m in room.messages}
                questions = [by_seq[s] for s in batch_seqs if s in by_seq]
                answered = [(m, a) for m in room.messages if m["kind"] == "question"
                            for a in room.messages if a["kind"] == "answer" and a.get("question_seq") == m["seq"]]
                recent = answered[-RECENT_QA_IN_PROMPT:]
            if not questions:
                with _lock:
                    room.queue = [s for s in room.queue if s not in batch_seqs]
                continue

            n = len(questions)
            found = None
            if focused:
                try:
                    found = _retrieve(room, questions)
                except Exception as ex:
                    logger.warning("Class %s: search by meaning failed, using word matching: %s", room.code, ex)
                    room.retrieval_note = f"Search failed ({' '.join(str(ex).split())[:120]}); used word matching."
            if not focused:
                room.retrieval_note = (f"Last round: sent all material ({material_size(room):,} characters"
                                       + (", the rest cut" if material_size(room) > FULL_BOOK_CHARS + FULL_LECTURE_CHARS
                                          else "") + ").")
            retrieval_usd = (found or {}).get("cost_usd", 0.0)
            if retrieval_usd:
                with _lock:
                    room.usage["retrieval_usd"] = round(room.usage.get("retrieval_usd", 0.0) + retrieval_usd, 6)
                    room.usage["cost_usd"] = round(room.usage["cost_usd"] + retrieval_usd, 6)
            prompt = _build_round_prompt(room, questions, recent, focused=focused, found=found)
            try:
                t0 = time.time()
                resp = invoke_tracked(llm, prompt, room.teacher_session,
                                      label=f"Classroom answers ({n})" if n > 1 else "Classroom answer",
                                      db=db, email=room.teacher_email, model_id=room.model_id,
                                      user_max_tokens=min(CALL_MAX_TOKENS, ANSWER_MAX_TOKENS * n),
                                      thinking=thinking)
                raw = (extract_text(resp.content) or "").strip()
                from app.core.token_tracker import truncation_of
                cut_off = truncation_of(resp)
                call_usage = _usage_of(resp, prompt, raw, pricing, token_cost_usd, time.time() - t0)
                answers = _split_answers(raw, n)
            except InsufficientBalanceError as ex:
                stopped_reason = f"Stopped answering: the teacher's balance is too low ({ex})."
                break
            except Exception as ex:
                logger.exception("Classroom answer failed in %s", room.code)
                call_usage, answers, cut_off = None, {}, None
                with _lock:
                    for q in questions:
                        if q["seq"] in room.queue:
                            room.queue.remove(q["seq"])
                        _add_message(room, "answer", f"(Couldn't answer this one: {str(ex)[:200]})",
                                     question_seq=q["seq"], to_name=q.get("name"), question_text=q["text"])
                continue

            # One call answered n questions: its input is shared evenly, its output by answer length.
            total_chars = sum(len(answers.get(i, "")) for i in range(1, n + 1)) or 1
            missing = []
            with _lock:
                if call_usage:
                    u = room.usage
                    u["calls"] += 1
                    u["input"] += call_usage["input"]
                    u["output"] += call_usage["output"]
                    u["reasoning"] = u.get("reasoning", 0) + call_usage.get("reasoning", 0)
                    u["cost_usd"] = round(u["cost_usd"] + call_usage["cost_usd"], 6)
                    u["estimated"] = u["estimated"] or call_usage["estimated"]
                    u["answers"] = u.get("answers", 0) + len(answers)
            last_written = max(answers) if answers else 0
            for i, q in enumerate(questions, 1):
                text = answers.get(i)
                if not text:
                    missing.append(q["seq"])
                    continue
                if cut_off and i == last_written:
                    # The reply stopped at the output limit: this answer is the one that was cut.
                    text += "\n\n(This answer was cut off at the output limit. Ask again for the rest.)"
                share = len(text) / total_chars
                qu = None
                if call_usage:
                    qu = {
                        "input": round(call_usage["input"] / n), "output": round(call_usage["output"] * share),
                        "reasoning": round(call_usage.get("reasoning", 0) * share),
                        "cost_usd": round(token_cost_usd(pricing, call_usage["input"] / n,
                                                         call_usage["output"] * share), 6),
                        "seconds": call_usage["seconds"], "estimated": call_usage["estimated"],
                        "shared_by": n,
                    }
                with _lock:
                    if q["seq"] in room.queue:
                        room.queue.remove(q["seq"])
                    _add_message(room, "answer", text, question_seq=q["seq"], to_name=q.get("name"),
                                 question_text=q["text"], **({"usage": qu} if qu else {}))
                if qu:
                    record_classroom_answer(db, room.code, {
                        "class_code": room.code, "record_id": room.record_id,
                        "lecture_title": room.title, "book_title": room.book_title,
                        "teacher_email": room.teacher_email, "model_id": room.model_id,
                        "question": q["text"], "asked_by": q.get("name"),
                        "asked_by_teacher": bool(q.get("from_teacher")),
                        "asked_at_position_s": q.get("at_position"), "answer_chars": len(text),
                        "input_tokens": qu["input"], "output_tokens": qu["output"],
                        "reasoning_tokens": qu["reasoning"],   # part of output_tokens
                        "cost_usd": qu["cost_usd"], "seconds": qu["seconds"], "estimated": qu["estimated"],
                        "retrieval_usd": round(retrieval_usd / n, 6),   # this question's share of search + ranking
                        "retrieval": "meaning" if found else "words",
                        # this question shared one AI call with (shared_by - 1) others; tokens are its share
                        "thinking": thinking or "default", "focused_context": focused,
                        "material": room.material, "material_used": "relevant" if focused else "full",
                        "shared_by": n, "call_input_tokens": call_usage["input"],
                        "call_output_tokens": call_usage["output"],
                        "call_reasoning_tokens": call_usage.get("reasoning", 0), "call_cost_usd": call_usage["cost_usd"],
                        "answered_at": datetime.now(timezone.utc).isoformat(),
                    })
            if missing:
                if n == 1:   # even alone the reply was empty — don't loop forever
                    with _lock:
                        q = questions[0]
                        if q["seq"] in room.queue:
                            room.queue.remove(q["seq"])
                        _add_message(room, "answer", "(The AI returned an empty answer.)",
                                     question_seq=q["seq"], to_name=q.get("name"), question_text=q["text"])
                else:
                    retry_alone.extend(missing)
    except Exception as ex:
        logger.exception("Classroom answering crashed in %s", room.code)
        stopped_reason = f"Answering stopped because of an error: {str(ex)[:200]}"
    finally:
        with _lock:
            if room.status == "answering":
                room.status = "finished" if room.lecture_finished else "lecture"
            if stopped_reason:
                _add_message(room, "system", stopped_reason)
            elif room.status != "ended":
                _add_message(room, "system",
                             "All questions answered." if room.lecture_finished
                             else "All questions answered — the teacher will resume the lecture.")
