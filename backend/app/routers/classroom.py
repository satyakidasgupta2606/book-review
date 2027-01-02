"""
BookReview API — app/routers/classroom.py
──────────────────────────────────────────
Live classrooms (see app/core/classroom.py for how they work).

Teacher endpoints need the normal login. Student endpoints are public: the class
code in the link is the invitation, and joining returns a per-student token that
every later student call must carry.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response
from pydantic import BaseModel

from app.core import classroom as cls
from app.core import exam as exam_mod
from app.core import storage
from app.core.firebase_client import (get_analysis_record, get_model_pricing, init_firebase,
                                      save_classroom_session, update_analysis_record)
from app.deps import get_current_user, get_session_id

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/classroom", tags=["classroom"])


def _http(ex: cls.ClassroomError) -> HTTPException:
    return HTTPException(ex.status_code, str(ex))


def _teacher_room(code: str, user: dict) -> cls.Classroom:
    try:
        return cls.owned(code, user["email"], is_admin=False)
    except cls.ClassroomError as ex:
        raise _http(ex)


def _room(code: str) -> cls.Classroom:
    try:
        return cls.get(code)
    except cls.ClassroomError as ex:
        raise _http(ex)


# ─── Book material for saved queries made before prompts were stored ──────────

REBUILD_SEARCH_K = 24          # passages pulled for an ordinary question
REBUILD_MAX_CHARS = 60_000


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _named_chapter(record: dict) -> str:
    """For saved queries made before the chapter was stored: the book chapter the question names
    (e.g. an auto-filled Whole chapter lesson question), or "" when it names none."""
    from app.core.embedder import load_vectorstore
    file_name, question = record.get("book_file_name"), record.get("question") or ""
    if not file_name or not question:
        return ""
    try:
        vs = load_vectorstore(file_name)
    except Exception:
        return ""
    if vs is None:
        return ""
    from app.core.chapter_lesson import _docs_in_book_order
    chapters = {d.metadata.get("chapter") for d in _docs_in_book_order(vs) if d.metadata.get("chapter")}
    q = f" {_norm(question)} "
    named = [c for c in chapters if _norm(c) and f" {_norm(c)} " in q]
    return max(named, key=len) if named else ""


def _rebuild_prompts(record: dict) -> tuple[list[str], str]:
    """
    Rebuilds the book material for a saved query from the book's index:
      • if the question names one of the book's chapters (a whole-chapter lesson),
        the full text of that chapter, in book order;
      • otherwise the passages most similar to the question (like the original search).
    Returns (prompts, source) where source is "chapter", "search" or "".
    """
    from app.core.chapter_lesson import _docs_in_book_order, _join_chunks
    from app.core.embedder import load_vectorstore

    file_name = record.get("book_file_name")
    question = record.get("question") or ""
    if not file_name or not question:
        return [], ""
    try:
        vs = load_vectorstore(file_name)
    except Exception:
        logger.warning("Classroom: could not load the index for %s", file_name)
        return [], ""
    if vs is None:
        return [], ""

    docs = _docs_in_book_order(vs)
    chapters = {d.metadata.get("chapter") for d in docs if d.metadata.get("chapter")}
    q = f" {_norm(question)} "
    named = [c for c in chapters if _norm(c) and f" {_norm(c)} " in q]
    if named:
        chapter = max(named, key=len)                     # the most specific match
        text = _join_chunks([d.page_content for d in docs if d.metadata.get("chapter") == chapter])
        if len(text) > REBUILD_MAX_CHARS:
            text = text[:REBUILD_MAX_CHARS] + "\n[… chapter shortened …]"
        return [f'Full text of the chapter "{chapter}" from the book:\n\n{text}'], "chapter"
    try:
        from app.core.embedder import embed_query_paced   # same query embedding as Query Reviews
        hits = [d for d, _ in vs.similarity_search_with_score_by_vector(embed_query_paced(question),
                                                                         k=REBUILD_SEARCH_K)]
    except Exception:
        logger.warning("Classroom: passage search failed for %s", file_name)
        return [], ""
    if not hits:
        return [], ""
    passages = "\n\n---\n\n".join(h.page_content for h in hits)
    return [f"Book passages most related to the question:\n\n{passages[:REBUILD_MAX_CHARS]}"], "search"


# ─── Teacher ───────────────────────────────────────────────────────────────────

class StartRequest(BaseModel):
    record_id: str
    mode: str = "count"          # "end" | "count" | "manual"
    threshold: int = 5
    model_id: str | None = None  # chat model that answers questions; default = the lecture's model
    rerank_model: str | None = None  # side panel's "Rank passages with" model; None/"none" = no ranking


@router.post("/start")
def start_class(body: StartRequest, user: dict = Depends(get_current_user)):
    db = init_firebase()
    record = get_analysis_record(db, body.record_id)
    if not record:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "That saved query no longer exists.")
    audio_path = record.get("audio_path")
    if not audio_path or not storage.file_exists(audio_path):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Record the teacher voice for this saved query first (🎙️ Teacher), "
                            "then start the class.")
    chosen = (body.model_id or "").strip()
    model_id = chosen or record.get("model_id") or ""
    pricing = get_model_pricing(db, model_id) if model_id else None
    if not pricing or pricing.get("model_type", "model") != "model":
        if chosen:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"{chosen} isn't a chat model registered in Masters — pick another.")
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            f"The model this lecture was made with ({model_id or 'unknown'}) isn't available "
                            "as a chat model any more — pick another model for the class.")
    rerank_model = (body.rerank_model or "none").strip() or "none"
    if rerank_model != "none":
        from app.core.billing import MissingPriceError, get_service_prices, require_rank_price
        from app.core.reranker import availability
        try:
            require_rank_price(get_service_prices(db), rerank_model)
        except MissingPriceError as ex:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, str(ex))
        ok, why = availability(rerank_model)
        if not ok:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                f"The ranking model {rerank_model} can't run: {why}. Pick another in the side panel.")
    prompts: list[str] = []
    context_source = ""
    if record.get("context_path"):
        try:
            ctx = json.loads(storage.download_bytes(record["context_path"]).decode("utf-8"))
            prompts = ctx.get("prompts", [])
            context_source = ctx.get("source", "saved")
        except Exception:
            logger.warning("Could not read classroom context %s", record.get("context_path"))
    if not prompts:
        # Saved before prompts were stored: rebuild the material from the book's index once,
        # and keep it with the saved query so the next class doesn't have to.
        prompts, context_source = _rebuild_prompts(record)
        if prompts and record.get("pdf_path"):
            context_path = record["pdf_path"].rsplit(".", 1)[0] + "_context.json"
            try:
                storage.upload_bytes(json.dumps({"question": record.get("question"), "model": model_id,
                                                 "prompts": prompts, "source": context_source},
                                                ensure_ascii=False).encode("utf-8"), context_path)
                update_analysis_record(db, body.record_id, {"context_path": context_path})
            except Exception:
                logger.warning("Could not store rebuilt classroom context for %s", body.record_id)
    try:
        room = cls.create(
            record_id=body.record_id,
            title=record.get("question") or "Lecture",
            book_title=record.get("book_title") or record.get("book_file_name") or "",
            lecture_question=record.get("question") or "",
            lecture_text=record.get("answer") or "",
            prompts=prompts,
            audio_path=audio_path,
            duration=float(record.get("audio_seconds") or 0),
            model_id=model_id,
            max_tokens=int(pricing.get("max_tokens", 0) or 0),
            teacher_email=user["email"],
            teacher_name=user.get("display_name") or "Teacher",
            teacher_session=get_session_id(user),
            mode=body.mode,
            threshold=body.threshold,
            book_file=record.get("book_file_name") or "",
            chapter=record.get("chapter") or _named_chapter(record),
            rerank_model=rerank_model,
            lecture_index_path=record.get("lecture_index_path") or "",
            lecture_indexed_at=record.get("lecture_indexed_at") or "",
        )
    except cls.ClassroomError as ex:
        raise _http(ex)
    room.context_source = context_source
    try:                                          # 🧑‍🏫 the lecture's board, if one was prepared
        from app.core import board as board_mod
        board = board_mod.load(record)
        if board:
            strip = ("anchor", "pos", "found", "t_set")
            room.board = [{**{k: v for k, v in c.items() if k not in strip},
                           **({"steps": [{k: v for k, v in st.items() if k not in strip} for st in c["steps"]]}
                              if c.get("steps") else {})}
                          for c in board_mod.timed(board, record)]
            room.board_v = 1
    except Exception:
        logger.warning("Could not load the board for class %s", room.code)
    save_classroom_session(db, room.code, {
        "code": room.code, "record_id": body.record_id, "lecture_title": room.title,
        "book_title": room.book_title, "teacher_email": room.teacher_email,
        "teacher_name": room.teacher_name, "model_id": model_id, "mode": room.mode,
        "threshold": room.threshold, "context_source": context_source or "lecture_only",
        "lecture_model_id": record.get("model_id") or "",
        "thinking": room.thinking or "default", "batch": room.batch, "material": room.material,
        "material_effective": cls.effective_material(room),
        "rerank_model": rerank_model, "chapter": room.chapter, "lecture_indexed": bool(room.lecture_index_path),
        "status": "open", "created_at": datetime.now(timezone.utc).isoformat(),
        "answers": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0,
    })
    return {"code": room.code, "join_path": f"/class/{room.code}", "has_book_context": bool(prompts),
            "lecture_indexed": bool(room.lecture_index_path), "chapter": room.chapter,
            "context_source": context_source, "model_id": model_id}


@router.get("/mine")
def my_classes(user: dict = Depends(get_current_user)):
    return cls.list_for_teacher(user["email"])


@router.get("/{code}/teacher-state")
def teacher_state(code: str, since: int = 0, board_v: int = -1, user: dict = Depends(get_current_user)):
    return cls.state(_teacher_room(code, user), since, teacher=True, board_v=board_v)


class BoardWriteRequest(BaseModel):
    kind: str = "formula"        # formula (latex) | note (title and/or points)
    title: str = ""
    latex: str = ""
    points: list[str] = []


@router.post("/{code}/board")
def board_write(code: str, body: BoardWriteRequest, user: dict = Depends(get_current_user)):
    """The teacher writes on the board: everyone sees it from this point of the lecture."""
    try:
        return cls.write_on_board(_teacher_room(code, user), body.model_dump())
    except cls.ClassroomError as ex:
        raise _http(ex)


class VideoRequest(BaseModel):
    action: str                   # open | play | pause | seek | sync | close
    cue_id: str = ""              # the board's video item (open)
    position: float | None = None
    autoplay: bool = False        # open: start playing for everyone straight away


@router.post("/{code}/video")
def video(code: str, body: VideoRequest, user: dict = Depends(get_current_user)):
    """📺 The teacher shows a board video to everyone; students' players follow."""
    try:
        cls.video_control(_teacher_room(code, user), body.action, body.cue_id, body.position, body.autoplay)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


@router.delete("/{code}/board/{cue_id}")
def board_erase(code: str, cue_id: str, user: dict = Depends(get_current_user)):
    try:
        cls.remove_from_board(_teacher_room(code, user), cue_id)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


class ControlRequest(BaseModel):
    action: str                  # play | pause | seek | sync | ended
    position: float | None = None


@router.post("/{code}/control")
def control(code: str, body: ControlRequest, user: dict = Depends(get_current_user)):
    room = _teacher_room(code, user)
    try:
        cls.control(room, body.action, body.position)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


@router.post("/{code}/answer-now")
def answer_now(code: str, user: dict = Depends(get_current_user)):
    room = _teacher_room(code, user)
    if room.status == "answering":
        return {"started": False, "message": "Already answering."}
    if not room.queue:
        return {"started": False, "message": "No questions are waiting."}
    return {"started": cls.start_answering(room, reason="the teacher asked")}


class TeacherQuestionRequest(BaseModel):
    text: str


@router.post("/{code}/teacher-question")
def teacher_question(code: str, body: TeacherQuestionRequest, user: dict = Depends(get_current_user)):
    try:
        msg = cls.ask_as_teacher(_teacher_room(code, user), body.text)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"seq": msg["seq"]}


class SettingsRequest(BaseModel):
    thinking: str | None = "keep"   # "minimal"|"low"|"medium"|"high", None = model default, "keep" = unchanged
    batch: bool | None = None
    material: str | None = None     # "auto" | "relevant" | "full" (Advanced)
    focused: bool | None = None     # older clients: True = relevant, False = full


@router.post("/{code}/settings")
def class_settings(code: str, body: SettingsRequest, user: dict = Depends(get_current_user)):
    room = _teacher_room(code, user)
    try:
        material = body.material or ({True: "relevant", False: "full"}.get(body.focused) if body.focused is not None else None)
        out = cls.update_settings(room, body.thinking, body.batch, material)
    except cls.ClassroomError as ex:
        raise _http(ex)
    if out["changed"]:
        save_classroom_session(init_firebase(), code, {
            "thinking": room.thinking or "default", "batch": room.batch, "material": room.material})
    return out


class RemoveRequest(BaseModel):
    student_id: str


@router.post("/{code}/remove")
def remove(code: str, body: RemoveRequest, user: dict = Depends(get_current_user)):
    try:
        cls.remove_student(_teacher_room(code, user), body.student_id)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


@router.post("/{code}/end")
def end_class(code: str, user: dict = Depends(get_current_user)):
    room = _teacher_room(code, user)
    cls.end(room)
    save_classroom_session(init_firebase(), code, {
        "status": "ended", "ended_at": datetime.now(timezone.utc).isoformat(),
        "students": len(room.students), "questions": sum(1 for m in room.messages if m["kind"] == "question"),
    })
    return {"ok": True}


# ─── 📝 Exam (core/exam.py) ────────────────────────────────────────────────────

@router.get("/{code}/question-sets")
def question_sets(code: str, user: dict = Depends(get_current_user)):
    """Saved question sets (❓ Question on the Ask page) of this class's book, the lecture's chapter first."""
    return exam_mod.question_sets(_teacher_room(code, user))


def _is_admin(user: dict) -> bool:
    from app.core.firebase_client import load_user_profile
    return (load_user_profile(init_firebase(), user["email"]) or {}).get("admin", "N") == "Y"


def _join_base(origin: str) -> str:
    """Where emailed links point: FRONTEND_BASE_URL, else the teacher's page address if CORS allows it."""
    import os
    from app.config import FRONTEND_BASE_URL
    if FRONTEND_BASE_URL:
        return FRONTEND_BASE_URL
    allowed = [o.strip().rstrip("/") for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    origin = (origin or "").rstrip("/")
    if origin in allowed:
        return origin
    raise HTTPException(status.HTTP_400_BAD_REQUEST,
                        "Set FRONTEND_BASE_URL on the server (the app's address, for links in emails).")


@router.get("/{code}/exam/invite-options")
def exam_invite_options(code: str, board: str | None = None, degree: str | None = None,
                        stream: str | None = None, user: dict = Depends(get_current_user)):
    """For the exam panel: may this teacher email students (admins only — students are personal
    data), is email set up, the book's Board/University · Degree · Stream (the default), and how
    many students match the chosen three."""
    from app.core import mailer
    from app.core.firebase_client import get_review_meta
    room = _teacher_room(code, user)
    meta = get_review_meta(init_firebase(), room.book_file) or {} if room.book_file else {}
    defaults = {k: meta.get(k) or "" for k in ("board", "degree", "stream")}
    allowed = _is_admin(user)
    out = {"allowed": allowed, "mail_ready": mailer.is_configured(), "defaults": defaults}
    b, d, s_ = (board if board is not None else defaults["board"], degree if degree is not None else defaults["degree"],
                stream if stream is not None else defaults["stream"])
    if allowed and b and d and s_:
        rows = exam_mod.matching_students(b, d, s_)
        out.update(students=len(rows), with_email=sum(1 for r in rows if r.get("email")))
    return out


class ExamInvite(BaseModel):
    board: str
    degree: str
    stream: str


class ExamStartRequest(BaseModel):
    record_id: str
    invite: ExamInvite | None = None   # email the class link to these students (admins only)
    origin: str = ""                   # the teacher's page address (for the links), see _join_base


@router.post("/{code}/exam/start")
def exam_start(code: str, body: ExamStartRequest, user: dict = Depends(get_current_user)):
    room = _teacher_room(code, user)
    invite, join_base = None, ""
    if body.invite:
        from app.core import mailer
        if not _is_admin(user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can email students.")
        if not mailer.is_configured():
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Email isn't set up on the server (SMTP_HOST, SMTP_USER, SMTP_PASSWORD).")
        invite = body.invite.model_dump()
        if not all(v.strip() for v in invite.values()):
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose Board/University, Degree and Stream.")
        join_base = _join_base(body.origin)
    try:
        exam_mod.start(room, body.record_id, invite=invite, join_base=join_base)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


@router.post("/{code}/exam/close")
def exam_close(code: str, user: dict = Depends(get_current_user)):
    try:
        exam_mod.close(_teacher_room(code, user))
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"ok": True}


class ExamAnswerRequest(BaseModel):
    token: str
    answers: dict           # {"m1": 2, "d1": "text", ...}
    submit: bool = False    # False: save a draft; True: hand in (can't be changed afterwards)


@router.post("/{code}/exam/answer")
def exam_answer(code: str, body: ExamAnswerRequest):
    room = _room(code)
    st = _student(room, body.token)
    try:
        return exam_mod.answer(room, st, body.answers or {}, body.submit)
    except cls.ClassroomError as ex:
        raise _http(ex)


# ─── Students (public: the link is the invitation) ────────────────────────────

@router.get("/{code}/info")
def info(code: str):
    room = _room(code)
    return {"title": room.title, "book_title": room.book_title, "teacher_name": room.teacher_name,
            "status": room.status}


class JoinRequest(BaseModel):
    name: str


@router.post("/{code}/join")
def join(code: str, body: JoinRequest):
    try:
        st = cls.join(_room(code), body.name)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"student_id": st.id, "name": st.name, "token": st.token}


def _student(room: cls.Classroom, token: str) -> cls.Student:
    try:
        return cls.student_by_token(room, token)
    except cls.ClassroomError as ex:
        raise _http(ex)


@router.get("/{code}/state")
def student_state(code: str, token: str = Query(...), since: int = 0, board_v: int = -1):
    room = _room(code)
    st = _student(room, token)
    return cls.state(room, since, student_id=st.id, board_v=board_v)


class QuestionRequest(BaseModel):
    token: str
    text: str


@router.post("/{code}/question")
def ask(code: str, body: QuestionRequest):
    room = _room(code)
    st = _student(room, body.token)
    try:
        msg = cls.ask(room, st, body.text)
    except cls.ClassroomError as ex:
        raise _http(ex)
    return {"seq": msg["seq"]}


@router.get("/{code}/audio")
def audio(code: str, token: str = Query(...)):
    """The lecture MP3, for students (token) — the teacher uses /teacher-audio below."""
    room = _room(code)
    _student(room, token)
    return _mp3(room)


@router.get("/{code}/teacher-audio")
def teacher_audio(code: str, user: dict = Depends(get_current_user)):
    return _mp3(_teacher_room(code, user))


def _mp3(room: cls.Classroom) -> Response:
    try:
        data = storage.download_bytes(room.audio_path)
    except FileNotFoundError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "The lecture recording is missing.")
    return Response(content=data, media_type="audio/mpeg",
                    headers={"Cache-Control": "private, max-age=3600"})
