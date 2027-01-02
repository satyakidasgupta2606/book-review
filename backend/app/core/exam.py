"""
BookReview API — app/core/exam.py
──────────────────────────────────
📝 Exam in a live class. The teacher picks a saved question set (made with ❓ Question on the
Ask page: 10 multiple-choice and 10 descriptive questions with answers and explanations) and
starts an exam; every student answers in their class page and submits. When the teacher ends
the exam, everyone sees the correct answers and explanations, and which of their answers were
wrong.

  preparing — the saved question set (plain text) is turned into exam questions by the class's
              model, once per saved set (kept next to its PDF as <pdf>_exam.json)
  open      — students answer; a submitted exam can't be changed
  grading   — multiple-choice answers are marked at once; descriptive answers by the model,
              one call per student (charged to the teacher, like the class's answers)
  closed    — answers, explanations and results are shown
  failed    — preparing failed; the teacher can try again

State lives on the Classroom (memory), like the rest of the class.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from app.config import (EXAM_EMAIL_CONCURRENCY, EXAM_GRADE_CONCURRENCY, EXAM_GRADE_MAX_TOKENS, EXAM_INVITE_MAX,
                        EXAM_MAX_ANSWER_CHARS, EXAM_MCQ_OPTIONS, EXAM_PREP_MAX_TOKENS)
from app.core.classroom import (Classroom, ClassroomError, Student, _add_message, _lock, _now,
                                _set_playback, _usage_of)

logger = logging.getLogger(__name__)

BUSY = ("preparing", "open", "grading")

_MCQ_PROMPT = """Below is a set of exam questions with their answers and explanations.
Return ONLY a JSON object, with no code fences and nothing before or after it:
{{"mcq": [{{"question": "...", "options": ["...", "...", "...", "..."], "answer": 0, "explanation": "..."}}]}}
with every MULTIPLE-CHOICE question, in order. "options" has the {n} answer choices as written, without
labels such as "A)" or "(b)"; "answer" is the position (0 to {last}) of the correct choice. Copy the
wording faithfully. Skip descriptive questions.

{text}"""

_DESC_PROMPT = """Below is a set of exam questions with their answers and explanations.
Return ONLY a JSON object, with no code fences and nothing before or after it:
{{"descriptive": [{{"question": "...", "answer": "...", "explanation": "..."}}]}}
with every DESCRIPTIVE (written-answer) question, in order, with its model answer and explanation.
Copy the wording faithfully. Skip multiple-choice questions.

{text}"""

_GRADE_PROMPT = """You are marking a student's written exam answers. For each question, compare the
student's answer with the model answer. Mark it correct when it gets the main points right, even in
different words; otherwise mark it wrong. Give one short sentence of feedback for each.
Return ONLY a JSON object, with no code fences, keyed by question id:
{{"d1": {{"correct": true, "feedback": "..."}}}}

{items}"""


# ── JSON from a model reply ────────────────────────────────────────────────

def _json_from(text: str) -> dict:
    from app.core.llm_json import json_from
    return json_from(text)


def _call(room: Classroom, prompt: str, label: str, max_tokens: int) -> tuple[str, bool]:
    """One model call charged to the teacher; returns (text, was cut off). Adds its cost to the class."""
    from app.core.billing import token_cost_usd
    from app.core.firebase_client import get_llm, get_model_pricing, init_firebase
    from app.core.llm_response import extract_text
    from app.core.token_tracker import invoke_tracked, truncation_of
    db = init_firebase()
    pricing = get_model_pricing(db, room.model_id) or {}
    llm = get_llm(room.model_id, max_tokens=int(pricing.get("max_tokens", 0) or room.max_tokens or 0))
    t0 = time.time()
    resp = invoke_tracked(llm, prompt, room.teacher_session, label=label, db=db, email=room.teacher_email,
                          model_id=room.model_id, user_max_tokens=max_tokens, thinking=room.thinking)
    text = (extract_text(resp.content) or "").strip()
    used = _usage_of(resp, prompt, text, pricing, token_cost_usd, time.time() - t0)
    with _lock:
        u = room.usage
        u["calls"] += 1
        u["input"] += used["input"]
        u["output"] += used["output"]
        u["cost_usd"] = round(u["cost_usd"] + used["cost_usd"], 6)
        room.exam["cost_usd"] = round(room.exam.get("cost_usd", 0.0) + used["cost_usd"], 6)
    return text, bool(truncation_of(resp))


# ── the saved question sets ────────────────────────────────────────────────

def question_sets(room: Classroom) -> list[dict]:
    """Saved question sets of this class's book, the lecture's chapter first."""
    from app.core.firebase_client import get_analysis_records, init_firebase
    if not room.book_file:
        return []
    rows = [r for r in get_analysis_records(init_firebase(), [room.book_file]) if r.get("kind") == "questions"]
    rows.sort(key=lambda r: r.get("created_at", ""), reverse=True)          # newest first…
    rows.sort(key=lambda r: not (room.chapter and r.get("chapter") == room.chapter))   # …the lecture's chapter on top
    return [{"id": r["id"], "chapter": r.get("chapter") or "", "question": r.get("question") or "",
             "created_at": r.get("created_at") or "", "model_name": r.get("model_name") or "",
             "ready": bool(r.get("exam_json_path")), "same_chapter": bool(room.chapter) and r.get("chapter") == room.chapter}
            for r in rows]


def _clean_mcq(items) -> list[dict]:
    out = []
    for q in items or []:
        opts = [str(o).strip() for o in (q.get("options") or []) if str(o).strip()]
        try:
            ans = int(q.get("answer"))
        except (TypeError, ValueError):
            continue
        if str(q.get("question", "")).strip() and len(opts) >= 2 and 0 <= ans < len(opts):
            out.append({"id": f"m{len(out) + 1}", "question": str(q["question"]).strip(), "options": opts,
                        "answer": ans, "explanation": str(q.get("explanation") or "").strip()})
    return out


def _clean_desc(items) -> list[dict]:
    out = []
    for q in items or []:
        if str(q.get("question", "")).strip():
            out.append({"id": f"d{len(out) + 1}", "question": str(q["question"]).strip(),
                        "answer": str(q.get("answer") or "").strip(),
                        "explanation": str(q.get("explanation") or "").strip()})
    return out


def _prepare(room: Classroom, record: dict) -> dict:
    """The exam questions of a saved set: from its cached JSON, or made once by the model."""
    from app.core import storage
    from app.core.firebase_client import init_firebase, update_analysis_record
    cached = record.get("exam_json_path")
    if cached:
        try:
            data = json.loads(storage.download_bytes(cached).decode("utf-8"))
            if data.get("mcq") or data.get("descriptive"):
                return data
        except Exception:
            logger.warning("Exam questions %s could not be read; making them again", cached)
    text = record.get("answer") or ""
    if not text.strip():
        raise ClassroomError("This saved question set has no text.")
    parts = {}
    for key, tmpl, clean in (("mcq", _MCQ_PROMPT, _clean_mcq), ("descriptive", _DESC_PROMPT, _clean_desc)):
        reply, cut = _call(room, tmpl.format(text=text, n=EXAM_MCQ_OPTIONS, last=EXAM_MCQ_OPTIONS - 1),
                           f"Exam questions ({'multiple choice' if key == 'mcq' else 'descriptive'})",
                           EXAM_PREP_MAX_TOKENS)
        try:
            parts[key] = clean(_json_from(reply).get(key))
        except (ValueError, json.JSONDecodeError) as ex:
            raise ClassroomError(
                "The model's reply was cut off before all the questions were written — raise this model's "
                "Max Token in Masters → Update Model and try again." if cut
                else f"Couldn't read the questions from the model's reply ({ex}). Try again.")
    if not parts["mcq"] and not parts["descriptive"]:
        raise ClassroomError("No questions were found in this saved question set.")
    data = {"mcq": parts["mcq"], "descriptive": parts["descriptive"],
            "made_at": datetime.now(timezone.utc).isoformat(), "model_id": room.model_id}
    if record.get("pdf_path"):
        path = record["pdf_path"].rsplit(".", 1)[0] + "_exam.json"
        try:
            storage.upload_bytes(json.dumps(data, ensure_ascii=False).encode("utf-8"), path)
            update_analysis_record(init_firebase(), record["id"], {"exam_json_path": path})
        except Exception:
            logger.warning("Could not keep the exam questions for %s", record.get("id"))
    return data


# ── teacher ────────────────────────────────────────────────────────────────

def matching_students(board: str, degree: str, stream: str) -> list[dict]:
    """Students (Student menu) of this Board/University + Degree + Stream."""
    from app.core.firebase_client import init_firebase
    from app.core.students import _all
    key = lambda v: (v or "").strip().lower()
    return [r for r in _all(init_firebase())
            if key(r.get("board")) == key(board) and key(r.get("degree")) == key(degree)
            and key(r.get("stream")) == key(stream)]


def _send_invites(room: Classroom, students: list[dict], join_base: str) -> None:
    """Emails every student their own join link (their name filled in). Progress in exam["invite"]."""
    from urllib.parse import quote
    from app.core import mailer
    inv = room.exam["invite"]
    title, book, teacher = room.exam["title"], room.book_title, room.teacher_name
    with_email = [s for s in students if s.get("email")]
    lock = threading.Lock()

    def batch(chunk: list[dict]):
        try:
            server = mailer.connect()
        except Exception as ex:
            logger.warning("Exam %s: couldn't connect to the mail server: %s", room.code, ex)
            with lock:
                inv["failed"] += len(chunk)
                inv["errors"].append(f"Couldn't connect to the mail server: {str(ex)[:160]}")
            return
        try:
            for s in chunk:
                link = f"{join_base}/class/{room.code}?name={quote(s.get('name', ''))}"
                text = (f"Dear {s.get('name')},\n\n{teacher} has started an exam on “{title}” ({book}).\n\n"
                        f"Open this link to join the class and take the exam:\n{link}\n\n"
                        f"Join with your name as it appears above. The exam closes when the teacher ends it.\n")
                html = (f"<p>Dear {_esc(s.get('name'))},</p><p>{_esc(teacher)} has started an exam on "
                        f"<b>{_esc(title)}</b> ({_esc(book)}).</p>"
                        f'<p><a href="{_esc(link)}" style="background:#FF6B00;color:#fff;padding:10px 18px;'
                        f'border-radius:6px;text-decoration:none">📝 Join the exam</a></p>'
                        f"<p style=\"color:#666\">Or open: {_esc(link)}<br>The exam closes when the teacher ends it.</p>")
                try:
                    mailer.send(server, s["email"], f"📝 Exam: {title}", text, html)
                    logger.info("Exam %s: link emailed to student %s", room.code, s.get("id", "?"))
                    with lock:
                        inv["sent"] += 1
                except Exception as ex:
                    logger.warning("Exam %s: email to student %s failed: %s", room.code, s.get("id", "?"), ex)
                    with lock:
                        inv["failed"] += 1
                        if len(inv["errors"]) < 5:
                            inv["errors"].append(f"{s.get('name')}: {str(ex)[:120]}")
        finally:
            try:
                server.quit()
            except Exception:
                pass

    n = max(1, EXAM_EMAIL_CONCURRENCY)
    chunks = [with_email[i::n] for i in range(n) if with_email[i::n]]
    with ThreadPoolExecutor(max_workers=n) as pool:
        list(pool.map(batch, chunks))
    inv["status"] = "done"
    with _lock:
        _add_message(room, "system", f"📧 Exam link emailed to {inv['sent']} student(s)"
                                     + (f"; {inv['failed']} failed" if inv["failed"] else "") + ".")


def _invite(room: Classroom, invite: dict, join_base: str) -> None:
    """Emails the exam link; a problem here is reported in the panel but never stops the exam."""
    room.exam["invite"] = {**invite, "status": "sending", "total": 0, "no_email": 0,
                           "sent": 0, "failed": 0, "errors": []}
    try:
        students = matching_students(invite["board"], invite["degree"], invite["stream"])[:EXAM_INVITE_MAX]
        room.exam["invite"].update(total=len(students), no_email=sum(1 for x in students if not x.get("email")))
        logger.info("Exam %s: emailing the link to %d student(s) of %s · %s · %s", room.code,
                    len(students) - room.exam["invite"]["no_email"], invite["board"], invite["degree"], invite["stream"])
        _send_invites(room, students, join_base)
    except Exception as ex:
        logger.exception("Exam %s: emailing the link failed", room.code)
        inv = room.exam["invite"]
        inv.update(status="done", errors=inv["errors"] + [f"Emailing stopped: {str(ex)[:160]}"])
        with _lock:
            _add_message(room, "system", "📧 The exam link couldn't be emailed.")


def _esc(v) -> str:
    import html as _h
    return _h.escape(str(v or ""), quote=True)


def start(room: Classroom, record_id: str, invite: dict | None = None, join_base: str = "") -> None:
    from app.core.firebase_client import get_analysis_record, init_firebase
    record = get_analysis_record(init_firebase(), record_id)
    if not record or record.get("kind") != "questions":
        raise ClassroomError("That saved question set no longer exists.", 404)
    record["id"] = record_id
    with _lock:
        if room.status == "ended":
            raise ClassroomError("The class has ended.")
        if room.exam and room.exam["status"] in BUSY:
            raise ClassroomError("An exam is already running — end it first.", 409)
        if room.playing:
            _set_playback(room, False)
        room.exam = {"status": "preparing", "record_id": record_id,
                     "title": record.get("chapter") or record.get("question") or "Exam",
                     "mcq": [], "descriptive": [], "submissions": {}, "error": "", "cost_usd": 0.0,
                     "started_at": _now(), "closed_at": None, "invite": None}
        _add_message(room, "system", f"📝 The teacher is starting an exam: {room.exam['title']}. "
                                     "The lecture is paused.")

    def work():
        try:
            data = _prepare(room, record)
            with _lock:
                room.exam.update(mcq=data.get("mcq", []), descriptive=data.get("descriptive", []),
                                 status="open", opened_at=_now())
                _add_message(room, "system",
                             f"📝 Exam started: {len(room.exam['mcq'])} multiple-choice and "
                             f"{len(room.exam['descriptive'])} descriptive questions. Answer them and press Submit.")
            if invite:   # email the link only once the questions are ready
                _invite(room, invite, join_base)
        except Exception as ex:
            logger.exception("Exam preparation failed in %s", room.code)
            msg = str(ex) if isinstance(ex, ClassroomError) else f"Couldn't prepare the exam: {str(ex)[:200]}"
            with _lock:
                room.exam.update(status="failed", error=msg)
                _add_message(room, "system", "📝 The exam couldn't be started.")
    threading.Thread(target=work, daemon=True, name=f"exam-{room.code}").start()


def close(room: Classroom) -> None:
    """Ends the exam: nothing more can be submitted; answers are marked in the background."""
    with _lock:
        ex = room.exam
        if not ex or ex["status"] != "open":
            raise ClassroomError("No exam is open.")
        ex["status"] = "grading"
        ex["closed_at"] = _now()
        for st in room.students.values():      # students who joined but sent nothing score 0
            if not st.removed:
                ex["submissions"].setdefault(st.id, {"name": st.name, "answers": {}, "submitted": False})
        _add_message(room, "system", "📝 The exam is over. Marking the answers…")
        subs = {sid: dict(s) for sid, s in ex["submissions"].items()}
    threading.Thread(target=_grade_all, args=(room, subs), daemon=True, name=f"exam-grade-{room.code}").start()


def _grade_mcq(ex: dict, answers: dict) -> dict:
    return {q["id"]: {"correct": answers.get(q["id"]) == q["answer"]} for q in ex["mcq"]}


def _grade_desc(room: Classroom, ex: dict, answers: dict) -> dict:
    out, items = {}, []
    for q in ex["descriptive"]:
        given = str(answers.get(q["id"]) or "").strip()
        if not given:
            out[q["id"]] = {"correct": False, "feedback": "Not answered."}
        else:
            items.append(f"[{q['id']}] Question: {q['question']}\nModel answer: {q['answer']}\n"
                         f"Student's answer: {given}")
    if items:
        try:
            reply, _ = _call(room, _GRADE_PROMPT.format(items="\n\n".join(items)),
                             "Exam marking (descriptive)", EXAM_GRADE_MAX_TOKENS)
            marks = _json_from(reply)
        except Exception as e:
            logger.warning("Exam marking failed in %s: %s", room.code, e)
            marks = {}
        for q in ex["descriptive"]:
            if q["id"] in out:
                continue
            m = marks.get(q["id"]) if isinstance(marks, dict) else None
            out[q["id"]] = ({"correct": bool(m.get("correct")), "feedback": str(m.get("feedback") or "")}
                            if isinstance(m, dict) else {"correct": None, "feedback": "Couldn't be marked."})
    return out


def _grade_all(room: Classroom, subs: dict) -> None:
    ex = room.exam

    def one(item):
        sid, sub = item
        answers = sub.get("answers", {})
        results = {**_grade_mcq(ex, answers), **_grade_desc(room, ex, answers)}
        return sid, results

    try:
        with ThreadPoolExecutor(max_workers=EXAM_GRADE_CONCURRENCY) as pool:
            for sid, results in pool.map(one, subs.items()):
                with _lock:
                    sub = ex["submissions"][sid]
                    sub["results"] = results
                    sub["score"] = sum(1 for r in results.values() if r.get("correct"))
    except Exception:
        logger.exception("Exam marking crashed in %s", room.code)
    total = len(ex["mcq"]) + len(ex["descriptive"])
    with _lock:
        ex["status"] = "closed"
        _add_message(room, "system", "📝 Answers are ready: see the correct answers and your marks below.")
        summary = [{"name": s["name"], "score": s.get("score", 0), "total": total,
                    "submitted": s.get("submitted", False)} for s in ex["submissions"].values()]
    try:
        from app.core.firebase_client import init_firebase, save_classroom_session
        save_classroom_session(init_firebase(), room.code, {
            "exam_record_id": ex["record_id"], "exam_title": ex["title"], "exam_results": summary,
            "exam_cost_usd": ex.get("cost_usd", 0.0), "exam_closed_at": datetime.now(timezone.utc).isoformat()})
    except Exception:
        logger.warning("Could not save the exam results of %s", room.code)


# ── students ───────────────────────────────────────────────────────────────

def answer(room: Classroom, student: Student, answers: dict, submit: bool) -> dict:
    with _lock:
        ex = room.exam
        if not ex or ex["status"] != "open":
            raise ClassroomError("The exam isn't open.", 409)
        sub = ex["submissions"].setdefault(student.id, {"name": student.name, "answers": {}, "submitted": False})
        if sub["submitted"]:
            raise ClassroomError("You have already submitted your answers.", 409)
        clean = {}
        for q in ex["mcq"]:
            v = answers.get(q["id"])
            if isinstance(v, int) and 0 <= v < len(q["options"]):
                clean[q["id"]] = v
        for q in ex["descriptive"]:
            v = answers.get(q["id"])
            if isinstance(v, str) and v.strip():
                clean[q["id"]] = v.strip()[:EXAM_MAX_ANSWER_CHARS]
        sub["answers"] = clean
        sub["updated_at"] = _now()
        if submit:
            sub["submitted"] = True
            sub["submitted_at"] = _now()
        return {"submitted": sub["submitted"], "answered": len(clean)}


# ── what each side sees ────────────────────────────────────────────────────

def view(room: Classroom, student_id: str = "", teacher: bool = False) -> dict | None:
    """The exam for the class state (call with the class lock held). Answers and explanations only
    once it's closed (the teacher sees them all along)."""
    ex = room.exam
    if not ex:
        return None
    reveal = teacher or ex["status"] == "closed"
    mcq = [{k: v for k, v in q.items() if reveal or k not in ("answer", "explanation")} for q in ex["mcq"]]
    desc = [{k: v for k, v in q.items() if reveal or k not in ("answer", "explanation")} for q in ex["descriptive"]]
    out = {"status": ex["status"], "title": ex["title"], "error": ex.get("error", ""),
           "record_id": ex["record_id"], "mcq": mcq, "descriptive": desc,
           "total": len(ex["mcq"]) + len(ex["descriptive"])}
    graded = ex["status"] == "closed"
    if teacher:
        out["cost_usd"] = ex.get("cost_usd", 0.0)
        out["invite"] = ex.get("invite")
        out["submissions"] = [{"student_id": sid, "name": s["name"], "submitted": s["submitted"],
                               "answered": len(s.get("answers", {})),
                               **({"answers": s.get("answers", {}), "results": s.get("results", {}),
                                   "score": s.get("score", 0)} if graded else {})}
                              for sid, s in ex["submissions"].items()]
    elif student_id:
        s = ex["submissions"].get(student_id)
        out["mine"] = ({"answers": s.get("answers", {}), "submitted": s["submitted"],
                        **({"results": s.get("results", {}), "score": s.get("score", 0)} if graded else {})}
                       if s else None)
    return out
