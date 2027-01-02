import { MAX_CHAPTER_BOOKS } from "../constants/retrieval";
import { QUESTION_SET_MIN_TOKENS, questionSetPrompt } from "../constants/questions";
import { BoardEditor } from "../components/Board";
import { LectureVideoPanel } from "../components/LectureVideo";
import { useEffect, useRef, useState } from "react";
import { effectiveMaxPassages } from "../constants/rerank";
import { api, pollJob } from "../api/client";
import { pollDelay } from "../constants/polling";
import { useAuth } from "../context/AuthContext";
import BookPicker from "../components/BookPicker";
import AnswerBlocks from "../components/AnswerBlocks";

// Earlier answers sent back with "Remember earlier questions" (the backend keeps the newest
// HISTORY_TURNS_IN_FULL in full and shortens older ones to one line — config.py).
const HISTORY_SENT = 20;

/** Footnote under the question box: what happens to the question, and what each option changes. */
function PromptFootnote({ lesson, chapter, webSearch, remember }) {
  const li = { marginBottom: 6 };
  return (
    <details style={{ marginTop: 8, fontSize: "0.74rem", color: "#7A8FA6", lineHeight: 1.5 }}>
      <summary style={{ cursor: "pointer" }}>ⓘ How your question is answered</summary>
      <div style={{ marginTop: 6 }}>
        <p style={{ margin: "0 0 6px" }}>
          {lesson
            ? <>Now: a <b>whole chapter lesson</b> on “{chapter}”.</>
            : <>Now: an ordinary question{chapter ? <> on {chapter.includes(";") ? "the chapters" : "the chapter"} “{chapter}”</> : " across the selected books"}
                {webSearch ? ", with web search" : ""}{remember ? ", remembering this conversation" : ""}.</>}
        </p>
        <ul style={{ margin: 0, paddingLeft: 18 }}>
          <li style={li}>
            <b>An ordinary question.</b> The app searches the selected books for the passages that match your
            question (how many, and how they are searched and ranked, is set in Retrieval settings). It sends
            those passages and your question to the model chosen in the side panel, which answers from them
            and lists them as Sources. Choosing a chapter limits the search to that chapter and makes the
            answer explain like a teacher; with up to 3 books, each book can have its own chapter.
          </li>
          <li style={li}>
            <b>Whole chapter lesson (every section, in book order).</b> No search and no ranking: the app
            takes every chunk of the chapter from the book’s index, in book order, and joins them back into
            the chapter’s full text. It splits that text at the chapter’s own section headings (2.1, 2.1.1 …)
            and writes the lesson one section at a time: each AI call gets one section’s text, so every
            section is covered and no single answer runs too long. Length sets the spoken length, shared
            between sections by how much text each has. The book’s exercises / self-examination sections are
            left out unless “Include exercises / self-examination” is ticked. The text in the box is the
            instruction each part follows, and you can edit it. Max Token applies to each part; earlier
            questions and web search are not sent.
          </li>
          <li style={li}>
            <b>Include external sources (web search).</b> Offered to admins for a chapter question, not a
            whole lesson, with a Gemini model. The model may also search Google and cite web pages next to
            the book’s passages. Google bills that search separately; it is not taken from your balance and
            this app doesn’t track its cost.
          </li>
          <li style={li}>
            <b>Remember earlier questions.</b> Sends this conversation’s earlier questions and answers with
            the new one (the latest in full, older ones shortened), so a follow-up like “explain that more”
            makes sense. For a follow-up, the app first turns it into a stand-alone search (one small extra
            AI call), so the right passages are found. It uses more tokens; New conversation clears it.
            Not used for whole chapter lessons.
          </li>
        </ul>
      </div>
    </details>
  );
}

export default function QueryRagPage({ selectedModel, lessonModel, thinkingMaster = {}, retrievalK, maxPassages, onSelectedCountChange, maxTokens, rerankModel, searchType = "similarity", variety = 50, thinking = "auto", thinkingLevels = [], onQueryComplete }) {
  const { user } = useAuth();
  const isAdmin = user?.admin === "Y";
  const [books, setBooks] = useState([]);
  const [selected, setSelected] = useState([]);
  useEffect(() => { onSelectedCountChange?.(selected.length); }, [selected.length]);  // eslint-disable-line react-hooks/exhaustive-deps
  // Chapter per selected book ({file_name: chapter name}); chosen for up to MAX_CHAPTER_BOOKS books.
  const [chapters, setChapters] = useState({});
  // The conversation, oldest first: [{id, question, status: running|done|error, progress, lastProgress,
  // result, error, chapter, books}]. With "Remember earlier questions" on, the last 5 answered turns
  // are sent back with each new question.
  const [messages, setMessages] = useState([]);
  const [remember, setRemember] = useState(true);
  const [debugView, setDebugView] = useState(null);   // null | {id, type: "prompt" | "passages" | "reasoning"}
  const endRef = useRef(null);
  useEffect(() => {
    if (!debugView) return;
    const onKey = (e) => e.key === "Escape" && setDebugView(null);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [debugView]);
  const [useGoogleSearch, setUseGoogleSearch] = useState(false);
  // "Whole chapter lesson": teach every section of the chosen chapter in book order,
  // one AI call per section, sized to a target length (see backend chapter_lesson.py).
  const [wholeChapter, setWholeChapter] = useState(false);
  const [lessonMinutes, setLessonMinutes] = useState(30);
  const [includeExercises, setIncludeExercises] = useState(false);
  // Thinking level for lesson parts only. "sidebar" = follow the side-panel setting.
  const [lessonThinking, setLessonThinking] = useState("sidebar");
  // ❓ Questions: the prompt the button last filled in; asking exactly that text makes a question set.
  const questionPromptRef = useRef("");
  const [questionsExpanded, setQuestionsExpanded] = useState(false);
  const [boardFor, setBoardFor] = useState(null);   // saved query whose 🧑‍🏫 board editor is open
  const [videoFor, setVideoFor] = useState(null);   // saved query whose 🎬 lecture video panel is open
  useEffect(() => {   // a level the selected model doesn't allow → back to the side panel's setting
    if (!["sidebar", "auto", "default"].includes(lessonThinking) && !thinkingLevels.includes(lessonThinking))
      setLessonThinking("sidebar");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [thinkingLevels.join(",")]);
  const [question, setQuestion] = useState("");
  const [running, setRunning] = useState(false);
  const [validationMsg, setValidationMsg] = useState("");
  const [analysisHistory, setAnalysisHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [speakingId, setSpeakingId] = useState(null);
  // Teacher voice (Gemini TTS): per saved query, {status: "working"|"error", text} while busy,
  // and the one player currently open: {id, url}.
  const [teacherState, setTeacherState] = useState({});
  const [teacherPlayer, setTeacherPlayer] = useState(null);
  // Classroom setup panel for one saved query: {id, mode, threshold, busy, error}
  const [classSetup, setClassSetup] = useState(null);
  const [chatModels, setChatModels] = useState([]);   // chat models from Masters, for the class's model picker
  // 🧩 Embed lecture panel for one saved query: {id, size, status, busy, error}
  const [lectureIdx, setLectureIdx] = useState(null);
  const [lectureCfg, setLectureCfg] = useState(null);   // slider limits, speaking rate and embed price (config.py, Masters)
  // While an embedding runs, poll its progress; refresh the saved list when it finishes.
  useEffect(() => {
    if (!lectureIdx || lectureIdx.status?.state !== "running") return undefined;
    const stop = new AbortController();
    (async () => {
      await pollDelay(2000, {}, stop.signal);   // pauses while the tab is hidden or idle
      if (stop.signal.aborted) return;
      try {
        const st = await api.lectureIndexStatus(lectureIdx.id);
        setLectureIdx((cur) => (cur && cur.id === lectureIdx.id ? { ...cur, status: st } : cur));
        if (st.state !== "running") api.getAnalysisHistory(selected).then(setAnalysisHistory).catch(() => {});
      } catch (ex) {
        if (stop.signal.aborted) return;
        setLectureIdx((cur) => (cur ? { ...cur, error: ex.message, status: { state: "failed" } } : cur));
      }
    })();
    return () => stop.abort();
  }, [lectureIdx]);

  async function openLectureIndex(r) {
    if (lectureIdx?.id === r.id) { setLectureIdx(null); return; }
    // Read the settings on every open, so a price changed in Masters shows straight away.
    let cfg;
    try {
      cfg = await api.lectureIndexSettings();
      setLectureCfg(cfg);
    } catch (e) {
      setTeacherState((s) => ({ ...s, [r.id]: { status: "error", text: `Couldn't open lecture embedding: ${e.message}` } }));
      return;
    }
    setLectureIdx({ id: r.id, size: r.lecture_chunk_size || cfg.default, chars: (r.answer || "").length,
                    status: null, busy: false, error: "" });
    try {
      const st = await api.lectureIndexStatus(r.id);
      setLectureIdx((cur) => (cur && cur.id === r.id ? { ...cur, status: st } : cur));
    } catch { /* shown as "not embedded" */ }
  }

  async function buildLectureIndex() {
    const cur = lectureIdx;
    setLectureIdx({ ...cur, busy: true, error: "" });
    try {
      const st = await api.buildLectureIndex(cur.id, Number(cur.size));
      setLectureIdx((c) => ({ ...c, busy: false, status: st }));
    } catch (ex) {
      setLectureIdx((c) => ({ ...c, busy: false, error: ex.message }));
    }
  }

  function openClassSetup(r) {
    if (classSetup?.id === r.id) { setClassSetup(null); return; }
    setClassSetup({ id: r.id, mode: "count", threshold: 5, model_id: r.model_id || "", lecture_model: r.model_id || "",
                    busy: false, error: "" });
    if (!chatModels.length) {
      api.getPricing()
        .then((all) => setChatModels(all.filter((m) => (m.model_type || "model") === "model")))
        .catch(() => {});
    }
  }
  const [historyExpanded, setHistoryExpanded] = useState(false);
  const [saveMsg, setSaveMsg] = useState("");

  useEffect(() => {
    refreshBooks();
  }, []);

  // Stop any in-progress speech if the user navigates away from this page
  // — otherwise it would keep reading in the background with no visible
  // way to stop it.
  useEffect(() => {
    return () => {
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    };
  }, []);

  // Chapters are per book (Add Book's "Chapters"), so each selected book has its own dropdown,
  // for up to MAX_CHAPTER_BOOKS books. When the selection changes, keep the chapters of books
  // that are still selected and drop the rest.
  useEffect(() => {
    setChapters((prev) => Object.fromEntries(Object.entries(prev).filter(([f]) => selected.includes(f))));
    setHistoryExpanded(false);
  }, [selected]);

  // The single book's chapter (Whole chapter lesson needs exactly one book and one chapter).
  const chapter = selected.length === 1 ? (chapters[selected[0]] || "") : "";
  const chapterBooks = selected.length <= MAX_CHAPTER_BOOKS
    ? selected.map((f) => books.find((b) => b.file_name === f)).filter((b) => b?.chapters?.length) : [];
  const chosenChapters = Object.fromEntries(
    Object.entries(chapters).filter(([f, c]) => c && chapterBooks.some((b) => b.file_name === f)));
  const anyChapter = Object.keys(chosenChapters).length > 0;
  const chapterLabel = Object.entries(chosenChapters).map(([f, c]) => {
    const b = books.find((x) => x.file_name === f);
    return selected.length > 1 ? `${c} (${b?.title || f})` : c;
  }).join("; ");

  // External sourcing only ever applies alongside a chapter selection (the
  // "AI teacher" experience specifically) AND a Gemini model — the option
  // is hidden entirely rather than shown-and-silently-ignored otherwise.
  useEffect(() => {
    if (!anyChapter) setUseGoogleSearch(false);
    if (!chapter) setWholeChapter(false);
  }, [chapter, anyChapter]);

  // Saved analyses for whichever book(s) are currently selected — shown
  // regardless of admin status (anyone can see past questions + PDFs),
  // even though only an admin can create new ones via Save Analysis below.
  useEffect(() => {
    if (!selected.length) {
      setAnalysisHistory([]);
      return;
    }
    let cancelled = false;
    setHistoryLoading(true);
    api.getAnalysisHistory(selected)
      .then((records) => { if (!cancelled) setAnalysisHistory(records); })
      .catch(() => { if (!cancelled) setAnalysisHistory([]); })
      .finally(() => { if (!cancelled) setHistoryLoading(false); });
    return () => { cancelled = true; };
  }, [selected]);

  // Saved answers split by kind: question sets (❓ Question) go to Saved Questions, listed under Saved Queries.
  const savedQueries = analysisHistory.filter((r) => r.kind !== "questions");
  const savedQuestions = analysisHistory.filter((r) => r.kind === "questions");

  const isGeminiModel = (selectedModel || "").startsWith("google_genai:");

  // Whole chapter lesson: fill the question box with a ready-made teaching prompt.
  // Only replaces the box when it's empty or still holds the text we filled in last time,
  // so anything the user typed themselves is never overwritten.
  const autoQuestionRef = useRef("");
  useEffect(() => {
    const current = question.trim();
    const ours = current === "" || current === autoQuestionRef.current;
    if (wholeChapter && chapter) {
      const book = books.find((b) => b.file_name === selected[0]);
      const bookName = book?.title || book?.file_name || "this book";
      const text =
        `Teach the chapter '${chapter}' from '${bookName}' like an experienced teacher, ` +
        `section by section in book order. Explain every concept in minute detail, derive each ` +
        `equation step by step, say what every symbol means, and connect each section to the next.`;
      if (ours) setQuestion(text);
      autoQuestionRef.current = text;
    } else {
      if (ours && current !== "") setQuestion("");
      autoQuestionRef.current = "";
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wholeChapter, chapter]);

  async function refreshBooks() {
    try {
      const list = await api.listBooks();
      setBooks(list.filter((b) => b.is_embedded));
    } catch {
      /* shown via the "no reviews indexed" banner below */
    }
  }

  // ❓ Questions: fill the box with a question-set prompt for the chosen chapter. It searches the
  // chapter's passages (not a section-by-section lesson), so the lesson tick is cleared.
  function makeQuestionPrompt() {
    const book = books.find((b) => b.file_name === selected[0]);
    const text = questionSetPrompt(chapter, book?.title || book?.file_name || "this book");
    setWholeChapter(false);
    setQuestion(text);
    questionPromptRef.current = text;
  }

  function patchMessage(id, patch) {
    setMessages((prev) => prev.map((m) => (m.id === id ? { ...m, ...patch } : m)));
  }

  async function ask() {
    setValidationMsg("");
    const q = question.trim();
    if (!q) return setValidationMsg("Please enter a question first.");
    if (!selected.length) return setValidationMsg("Select at least one book first.");
    if (running) return;

    stopSpeaking();
    setRunning(true);
    setDebugView(null);
    setSaveMsg("");
    const history = remember
      ? messages.filter((m) => m.status === "done" && m.result?.answer)
          .slice(-HISTORY_SENT).map((m) => ({ question: m.question, answer: m.result.answer }))
      : null;
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    const kind = q === questionPromptRef.current ? "questions" : "query";
    setMessages((prev) => [...prev, { id, kind, question: q, status: "running", progress: null, lastProgress: null,
                                      chapter: chosenChapters[selected[0]] || "", chapterLabel,
                                      hasChapter: anyChapter, books: [...selected] }]);
    setQuestion("");
    try {
      const lesson = Boolean(chapter && wholeChapter);
      // Lessons → reasoning model (or the only one chosen); questions → non-reasoning (or the only one).
      const modelForCall = lesson ? (lessonModel || selectedModel) : selectedModel;
      const levelsForCall = thinkingMaster[modelForCall] || [];
      const wanted = lesson && lessonThinking !== "sidebar" ? lessonThinking : thinking;
      const started = await api.startRagQuery(
        q, selected, modelForCall, retrievalK,
        kind === "questions" ? Math.max(maxTokens, QUESTION_SET_MIN_TOKENS) : maxTokens, chapter || null,
        lesson ? false : (anyChapter && useGoogleSearch), rerankModel,
        selected.length > 1 ? effectiveMaxPassages(maxPassages, retrievalK, selected.length) : null,
        lesson ? null : history,
        lesson ? { whole_chapter: true, lesson_minutes: Number(lessonMinutes) || 30,
                   include_exercises: includeExercises } : null,
        // A level this model doesn't have (e.g. side-panel "High" on a non-reasoning model) → Auto.
        ["auto", "default"].includes(wanted) || levelsForCall.includes(wanted) ? wanted : "auto",
        searchType, variety, anyChapter ? chosenChapters : null,
      );
      const finished = await pollJob(started.id, (j) => {
        // lastProgress survives the switch to a terminal (error/done) status — otherwise the
        // "which batch was it on" context disappears right when an error most wants it.
        if (j.status === "running" && j.progress) patchMessage(id, { progress: j.progress, lastProgress: j.progress });
      });
      patchMessage(id, { status: finished.status, result: finished.result, error: finished.error, model: modelForCall });
      // A question set is saved straight to Saved Questions (saving is for admins).
      if (kind === "questions" && isAdmin && finished.status === "done" && finished.result?.answer) {
        handleSaveAnalysis({ id, kind, question: q, result: finished.result, books: [...selected],
                             model: modelForCall, chapter: chosenChapters[selected[0]] || "" });
      }
    } catch (ex) {
      patchMessage(id, { status: "error", error: ex.message });
    } finally {
      setRunning(false);
      // Every query (success or error) may have debited the user's balance before failing —
      // refresh the sidebar either way rather than only on success.
      onQueryComplete?.();
    }
  }

  // Keep the newest message in view — but only when a question is added or a reply finishes.
  // Progress polls (every couple of seconds, e.g. "Writing part 5/14") also replace `messages`;
  // scrolling on those yanked the page around while the user was reading or scrolling.
  const scrollKey = messages.map((m) => `${m.id}:${m.status}`).join("|");
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [scrollKey]);

  async function downloadPdf(m) {
    if (!m?.result?.answer) return;
    const blob = await api.exportPdf(m.question, m.result.answer, "book_review_analysis.pdf", m.model || selectedModel);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "book_review_analysis.pdf";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleSaveAnalysis(m) {
    if (!m?.result?.answer) return;
    setSaving(true);
    setSaveMsg("");
    try {
      // selected may have more than one book — the backend saves against
      // ONLY the first one, matching Book Add/other multi-book behavior
      // elsewhere in this app rather than trying to save against every
      // selected book.
      // The prompts (book passages + instructions) are saved too, so a classroom
      // started from this saved query can answer students from the same material.
      const prompts = (m.result.prompts || []).map((p) => p.prompt).filter(Boolean);
      const result = await api.saveAnalysis(m.question, m.result.answer, m.books, m.model || selectedModel, prompts,
                                              m.chapter || null, m.kind || "query");
      setSaveMsg(m.kind === "questions"
        ? `Saved to Saved Questions (Book Review/${result.book_title}/${result.model_name}/)`
        : `Saved to Book Review/${result.book_title}/${result.model_name}/`);
      patchMessage(m.id, { saved: true });
      const records = await api.getAnalysisHistory(selected);
      setAnalysisHistory(records);
    } catch (ex) {
      setSaveMsg(`⚠️ ${ex.message}`);
    } finally {
      setSaving(false);
    }
  }

  async function handleDownloadAnalysis(path) {
    const blob = await api.downloadAnalysis(path);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = path.split("/").pop() || "book_review_analysis.pdf";
    a.click();
    URL.revokeObjectURL(url);
  }

  async function handleDeleteAnalysis(record) {
    if (!window.confirm(`Delete the saved ${record.kind === "questions" ? "question set" : "query"} "${record.chapter || record.question}"? This removes the PDF permanently.`)) {
      return;
    }
    try {
      await api.deleteAnalysis(record.id);
      setAnalysisHistory((prev) => prev.filter((r) => r.id !== record.id));
    } catch (ex) {
      setSaveMsg(`⚠️ ${ex.message}`);
    }
  }

  async function startClassroom() {
    const cfg = classSetup;
    // Open the tab now (inside the click) so pop-up blockers allow it; fill it in after.
    const win = window.open("", "_blank");
    setClassSetup({ ...cfg, busy: true, error: "" });
    try {
      const r = await api.startClass(cfg.id, cfg.mode, Number(cfg.threshold) || 5, cfg.model_id || null,
                                     rerankModel || null);
      const url = `/teach/${r.code}`;
      if (win) win.location.href = url; else window.location.href = url;
      setClassSetup(null);
    } catch (ex) {
      win?.close();
      setClassSetup({ ...cfg, busy: false, error: ex.message });
    }
  }

  // Frees the current MP3's object URL when the player closes or switches to another query.
  useEffect(() => () => { if (teacherPlayer?.url) URL.revokeObjectURL(teacherPlayer.url); }, [teacherPlayer]);

  function setTeacher(id, value) {
    setTeacherState((prev) => {
      const next = { ...prev };
      if (value) next[id] = value; else delete next[id];
      return next;
    });
  }

  async function openTeacherAudio(id, path) {
    setTeacher(id, { status: "working", text: "Loading audio…" });
    const blob = await api.downloadTeacherAudio(path);
    stopSpeaking();
    setTeacherPlayer({ id, url: URL.createObjectURL(blob) });
    setTeacher(id, null);
  }

  async function handleTeacherVoice(record) {
    const id = record.id;
    if (teacherPlayer?.id === id) { setTeacherPlayer(null); return; }   // second click closes it
    if (teacherState[id]?.status === "working") return;
    try {
      setTeacher(id, { status: "working", text: "Checking…" });
      let res = await api.teacherAudio(id, false);
      if (res.status === "estimate") {
        const resuming = res.parts_saved > 0;
        const ok = window.confirm(resuming
          ? `Continue the teacher-voice recording?\n\n` +
            `${res.parts_saved} of ${res.parts_total} parts are already saved and won't be charged again. ` +
            `The remaining ${res.parts_total - res.parts_saved} parts (about ${res.minutes} minutes of audio) ` +
            `cost about $${Number(res.cost_usd).toFixed(2)} from your balance.`
          : `Create a teacher-voice recording of this answer?\n\n` +
            `About ${res.minutes} minutes of audio with ${res.model}, costing about ` +
            `$${Number(res.cost_usd).toFixed(2)} from your balance. It's made once and saved, ` +
            `so playing it again later is free. If it stops part-way, clicking again continues ` +
            `from where it stopped.`);
        if (!ok) { setTeacher(id, null); return; }
        res = await api.teacherAudio(id, true);
      }
      if (res.status === "running") {
        setTeacher(id, { status: "working", text: "Recording…" });
        const job = await pollJob(res.job_id, (j) => {
          if (j.progress?.label) setTeacher(id, { status: "working", text: `🎙️ ${j.progress.label}` });
        }, 2000);
        onQueryComplete?.();                     // refresh the sidebar balance
        if (job.status === "error") throw new Error(job.error || "The recording failed.");
        res = { status: "ready", audio_path: job.result.audio_path };
        setAnalysisHistory((prev) => prev.map((r) => (r.id === id ? { ...r, audio_path: res.audio_path } : r)));
      }
      await openTeacherAudio(id, res.audio_path);
    } catch (ex) {
      setTeacher(id, { status: "error", text: `⚠️ ${ex.message}` });
    }
  }

  // ── Browser read-aloud ("🔊 Listen") ────────────────────────────────────
  // The text is spoken as a queue of short pieces (a sentence or two each), because
  // Chrome stops long utterances after ~15 s or rejects very long text, and its
  // cancel()/speak() pair can fire a stale "end"/"error" that used to reset the button
  // to "Listen" while the voice kept talking — leaving no way to stop it.
  // speakRunRef numbers each run, so events from an old run are ignored.
  const speakRunRef = useRef(0);
  const utterancesRef = useRef([]);   // held so Chrome doesn't garbage-collect them mid-speech

  // Chrome loads its voice list asynchronously; ask for it early so the first Listen
  // click can already pick a good voice.
  useEffect(() => {
    if (!("speechSynthesis" in window)) return;
    const load = () => window.speechSynthesis.getVoices();
    load();
    window.speechSynthesis.addEventListener?.("voiceschanged", load);
    return () => window.speechSynthesis.removeEventListener?.("voiceschanged", load);
  }, []);

  function pickVoice() {
    const voices = window.speechSynthesis.getVoices() || [];
    const en = voices.filter((v) => /^en[-_]/i.test(v.lang));
    const score = (v) =>
      (/natural|neural|online/i.test(v.name) ? 4 : 0) +    // Edge's neural voices
      (/google/i.test(v.name) ? 2 : 0) +                    // Chrome's network voices
      (/en[-_]in/i.test(v.lang) ? 1 : 0);                   // Indian English if available
    return en.sort((a, b) => score(b) - score(a))[0] || null;
  }

  function speechPieces(text) {
    const pieces = [];
    for (const para of text.split(/\n\s*\n|\n/).map((p) => p.trim()).filter(Boolean)) {
      let cur = "";
      for (const sent of para.split(/(?<=[.!?])\s+/)) {
        if (cur && (cur + " " + sent).length > 220) { pieces.push({ text: cur }); cur = sent; }
        else cur = cur ? `${cur} ${sent}` : sent;
      }
      if (cur) pieces.push({ text: cur, paraEnd: true });
    }
    return pieces;
  }

  function stopSpeaking() {
    speakRunRef.current += 1;               // any late events from the old run are now ignored
    utterancesRef.current = [];
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    setSpeakingId(null);
  }

  function handleListen(id, text) {
    if (!("speechSynthesis" in window)) {
      setSaveMsg("⚠️ Voice isn't supported in this browser.");
      return;
    }
    if (speakingId === id) { stopSpeaking(); return; }   // second click = Stop
    if (!text) return;
    stopSpeaking();
    const run = speakRunRef.current;
    const voice = pickVoice();
    const pieces = speechPieces(text);
    utterancesRef.current = pieces.map((p, i) => {
      const u = new SpeechSynthesisUtterance(p.text);
      if (voice) { u.voice = voice; u.lang = voice.lang; }
      u.rate = 0.95;                        // a touch slower, closer to lecturing pace
      const last = i === pieces.length - 1;
      u.onend = () => { if (last && speakRunRef.current === run) setSpeakingId(null); };
      u.onerror = (e) => {
        if (speakRunRef.current !== run) return;
        if (e.error === "interrupted" || e.error === "canceled") return;
        stopSpeaking();
      };
      return u;
    });
    utterancesRef.current.forEach((u) => window.speechSynthesis.speak(u));
    setSpeakingId(id);
  }

  return (
    <div>
      <p className="section-title">Ask a Question</p>

      <BookPicker books={books} selected={selected} onChange={setSelected} />

      {selected.length > 0 && (
        <div style={{ marginTop: 10, display: "flex", flexDirection: "column", gap: 10 }}>
          {historyLoading && <div className="spinner">Loading saved queries…</div>}
          {!historyLoading && savedQueries.length > 0 && (
            <div className="book-card" style={{ padding: 0, overflow: "hidden", margin: 0 }}>
              <div
                onClick={() => setHistoryExpanded((v) => !v)}
                style={{
                  display: "flex", justifyContent: "space-between", alignItems: "center",
                  padding: "10px 14px", cursor: "pointer", fontSize: "0.82rem",
                }}
              >
                <span>
                  <span style={{ color: "#7A8FA6", marginRight: 8 }}>{historyExpanded ? "▾" : "▸"}</span>
                  <b>Saved Queries</b>
                  <span style={{ color: "#7A8FA6", marginLeft: 8 }}>
                    ({savedQueries.length})
                  </span>
                </span>
              </div>

              {historyExpanded && (
                <div style={{ padding: "0 14px 10px", borderTop: "1px solid #1E3448" }}>
                  {savedQueries.map((r) => (
                    <div key={r.id}>
                    <div style={{ display: "flex", justifyContent: "space-between",
                                  alignItems: "center", padding: "10px 0", fontSize: "0.82rem" }}>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {r.question}
                        </div>
                        <div style={{ fontSize: "0.68rem", color: "#7A8FA6" }}>
                          {r.book_title} · {r.model_name} · {r.created_at?.slice(0, 19).replace("T", " ")} UTC
                          {r.answer ? ` · ${r.answer.length.toLocaleString()} characters` : ""}
                        </div>
                      </div>
                      {/* Free browser read-aloud — only until a teacher-voice recording exists;
                          after that 🎙️ Play does the same job, better. */}
                      {r.answer && !r.audio_path && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 10 }}
                          onClick={() => handleListen(r.id, r.answer)}
                          title="Read aloud with the browser's own voice (free)"
                        >
                          {speakingId === r.id ? "⏹️" : "🔊"}
                        </button>
                      )}
                      {r.answer && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6 }}
                          onClick={() => handleTeacherVoice(r)}
                          disabled={teacherState[r.id]?.status === "working"}
                          title={r.audio_path
                            ? "Play the saved teacher-voice recording"
                            : "Record this answer in a teacher's voice (Gemini TTS) — made once, charged once"}
                        >
                          {teacherPlayer?.id === r.id ? "✖ Close" : r.audio_path ? "🎙️ Play" : "🎙️ Teacher"}
                        </button>
                      )}
                      {r.audio_path && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6 }}
                          onClick={() => openClassSetup(r)}
                          title="Start a live class: students join from a link, hear this lecture with you and ask questions"
                        >
                          🏫 Class
                        </button>
                      )}
                      {isAdmin && r.answer && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6 }}
                          onClick={() => openLectureIndex(r)}
                          title={r.lecture_index_path
                            ? `Lecture embedded in ${r.lecture_chunks} chunks of ${r.lecture_chunk_size} characters — click to re-embed`
                            : "Embed the lecture so a class can find the part a question is about, wherever it was in the recording"}
                        >
                          {r.lecture_index_path ? "🧩 Lecture ✓" : "🧩 Embed lecture"}
                        </button>
                      )}
                      {isAdmin && r.answer && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6 }}
                          onClick={() => setBoardFor(boardFor === r.id ? null : r.id)}
                          title="Section summaries and formulas that appear on the class board as the lecture plays"
                        >
                          {boardFor === r.id ? "✖ Board" : r.board_path ? `🧑‍🏫 Board ✓${r.board_items ? ` (${r.board_items})` : ""}` : "🧑‍🏫 Board"}
                        </button>
                      )}
                      {isAdmin && r.audio_path && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6 }}
                          onClick={() => setVideoFor(videoFor === r.id ? null : r.id)}
                          title="An MP4 of the lecture: the board in chalk with the teacher's voice"
                        >
                          {videoFor === r.id ? "✖ Video" : r.video_path ? "🎬 Video ✓" : "🎬 Video"}
                        </button>
                      )}
                      <button
                        className="btn btn-secondary"
                        style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 10 }}
                        onClick={() => handleDownloadAnalysis(r.pdf_path)}
                      >
                        📄 PDF
                      </button>
                      {isAdmin && (
                        <button
                          className="btn btn-secondary"
                          style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0,
                                  marginLeft: 6, color: "#F87171" }}
                          onClick={() => handleDeleteAnalysis(r)}
                        >
                          🗑️
                        </button>
                      )}
                    </div>
                    {teacherState[r.id] && (
                      <div style={{ fontSize: "0.74rem", marginTop: -4, paddingBottom: 8,
                                    color: teacherState[r.id].status === "error" ? "#F87171" : "#7A8FA6" }}>
                        {teacherState[r.id].text}
                      </div>
                    )}
                    {videoFor === r.id && (
                      <LectureVideoPanel record={r} onClose={() => setVideoFor(null)}
                                         onChanged={() => api.getAnalysisHistory(selected).then(setAnalysisHistory).catch(() => {})} />
                    )}
                    {boardFor === r.id && (
                      <BoardEditor record={r} model={selectedModel} onClose={() => setBoardFor(null)}
                                   onChanged={() => api.getAnalysisHistory(selected).then(setAnalysisHistory).catch(() => {})} />
                    )}
                    {lectureIdx?.id === r.id && lectureCfg && (() => {
                      const st = lectureIdx.status || {};
                      const running = st.state === "running";
                      const size = lectureIdx.size;
                      const chunks = Math.max(1, Math.ceil(lectureIdx.chars / (size * (1 - lectureCfg.overlap))));
                      // Text embedded = the lecture plus the overlapping parts that are embedded twice.
                      const embeddedChars = lectureIdx.chars + (chunks - 1) * size * lectureCfg.overlap;
                      const price = lectureCfg.embed_price_per_1m;
                      const cost = price == null ? null : (embeddedChars / lectureCfg.chars_per_token) * price / 1_000_000;
                      const costText = cost == null ? "no Embed price set in Masters"
                        : cost < 0.0001 ? "under $0.0001" : `≈ $${cost.toFixed(4)}`;
                      return (
                        <div style={{ background: "#0B1622", border: "1px solid #1E3448", borderRadius: 8,
                                      padding: "10px 14px", marginBottom: 10, fontSize: "0.82rem" }}>
                          <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6 }}>
                            🧩 Embed this lecture for classes
                          </div>
                          <div style={{ color: "#7A8FA6", marginBottom: 8 }}>
                            Lets a class find the part of the lecture a student's question is about, wherever it was in
                            the recording, not only around the moment they asked. Book passages are searched in the
                            book's existing index. Charged once to your balance (embedding price in Masters).
                          </div>
                          <label style={{ display: "flex", alignItems: "center", gap: 10, fontWeight: 400 }}>
                            Chunk size
                            <input type="range" min={lectureCfg.min} max={lectureCfg.max} step={lectureCfg.step}
                              value={lectureIdx.size} disabled={running || lectureIdx.busy}
                              onChange={(e) => setLectureIdx({ ...lectureIdx, size: Number(e.target.value) })}
                              style={{ flex: 1, maxWidth: 320 }}
                              aria-label="Lecture chunk size in characters" />
                            <b style={{ minWidth: 120 }}>{lectureIdx.size.toLocaleString()} characters</b>
                          </label>
                          <div style={{ color: "#7A8FA6", margin: "4px 0 8px" }}>
                            Chunk size {size.toLocaleString()} characters ≈ {Math.round(size / lectureCfg.speech_chars_per_minute * 60)} s
                            of speech per chunk · estimated cost {costText} · default {lectureCfg.default.toLocaleString()}.
                            Smaller chunks match one idea precisely; larger ones keep a whole explanation together.
                          </div>
                          <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                            <button className="btn" style={{ padding: "4px 14px", fontSize: "0.8rem" }}
                              onClick={buildLectureIndex} disabled={running || lectureIdx.busy}>
                              {running ? "Embedding…" : lectureIdx.busy ? "Starting…"
                                : st.state === "failed" ? "Retry" : r.lecture_index_path ? "Re-embed" : "Embed lecture"}
                            </button>
                            <button className="btn btn-secondary" style={{ padding: "4px 14px", fontSize: "0.8rem" }}
                              onClick={() => setLectureIdx(null)}>Close</button>
                            <span style={{ color: st.state === "failed" ? "#F87171" : "#7A8FA6" }}>
                              {running ? `Embedding ${st.done || 0} of ${st.total || "…"} chunks…`
                                : st.state === "ready" ? `✓ Embedded: ${st.chunks} chunks of ${st.chunk_size} characters`
                                  + (st.indexed_at ? ` (${st.indexed_at.slice(0, 16).replace("T", " ")} UTC)` : "")
                                  + (st.error ? ` · the last re-embed failed: ${st.error}` : "")
                                : st.state === "failed" ? `⚠️ Embedding failed: ${st.error || "unknown error"}. Click Retry.`
                                : "Not embedded yet: classes use the lecture around each question's time only."}
                            </span>
                          </div>
                          {lectureIdx.error && <div style={{ color: "#F87171", marginTop: 6 }}>⚠️ {lectureIdx.error}</div>}
                        </div>
                      );
                    })()}
                    {classSetup?.id === r.id && (
                      <div style={{ background: "#0B1622", border: "1px solid #1E3448", borderRadius: 8,
                                    padding: "10px 14px", marginBottom: 10, fontSize: "0.82rem" }}>
                        <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6 }}>
                          Start a live class — when should the AI answer students' questions?
                        </div>
                        {[["end", "At the end of the lecture"],
                          ["count", "When this many questions are waiting:"],
                          ["manual", "Only when I click “Answer questions now”"]].map(([value, label]) => (
                          <label key={value} style={{ display: "flex", alignItems: "center", gap: 8, margin: "4px 0",
                                                      fontWeight: 400, cursor: "pointer" }}>
                            <input type="radio" name={`mode-${r.id}`} checked={classSetup.mode === value}
                              onChange={() => setClassSetup({ ...classSetup, mode: value })} style={{ width: "auto" }} />
                            {label}
                            {value === "count" && (
                              <input type="number" min="1" max="50" value={classSetup.threshold}
                                onChange={(e) => setClassSetup({ ...classSetup, threshold: e.target.value })}
                                style={{ width: 70, padding: "2px 6px" }} disabled={classSetup.mode !== "count"} />
                            )}
                          </label>
                        ))}
                        <label style={{ display: "flex", alignItems: "center", gap: 8, margin: "8px 0 4px",
                                        fontWeight: 400 }}>
                          Model that answers questions:
                          <select value={classSetup.model_id}
                            onChange={(e) => setClassSetup({ ...classSetup, model_id: e.target.value })}
                            style={{ width: "auto", padding: "2px 8px" }}>
                            {classSetup.lecture_model && !chatModels.some((m) => m.model_id === classSetup.lecture_model) && (
                              <option value={classSetup.lecture_model}>{classSetup.lecture_model} (lecture's model)</option>
                            )}
                            {chatModels.map((m) => (
                              <option key={m.model_id} value={m.model_id}>
                                {m.display_name || m.model_id}
                                {m.model_id === classSetup.lecture_model ? " (lecture's model)" : ""}
                              </option>
                            ))}
                          </select>
                        </label>
                        <div style={{ color: "#7A8FA6", margin: "6px 0 2px" }}>
                          Finding material for answers: the book's index{r.chapter ? ` (chapter “${r.chapter}”)` : ""}
                          {r.lecture_index_path ? " + the embedded lecture" : " + the lecture around each question's time"}
                          {rerankModel && rerankModel !== "none" ? `, ranked by the side panel's “Rank passages with” model.` : ", no ranking (side panel: Rank passages with = none)."}
                          {!r.lecture_index_path && (
                            <> <a href="#" onClick={(e) => { e.preventDefault(); openLectureIndex(r); }}>🧩 Embed the lecture</a> so
                              questions about earlier parts find them.</>
                          )}
                        </div>
                        <div style={{ color: "#7A8FA6", margin: "6px 0 8px" }}>
                          You can also click “Answer questions now” at any time. The lecture pauses for everyone
                          while the AI answers (charged to your balance), and you resume it.
                        </div>
                        <div style={{ display: "flex", gap: 8 }}>
                          <button className="btn" style={{ padding: "4px 14px", fontSize: "0.8rem" }}
                            onClick={startClassroom} disabled={classSetup.busy}>
                            {classSetup.busy ? "Starting…" : "Start class"}
                          </button>
                          <button className="btn btn-secondary" style={{ padding: "4px 14px", fontSize: "0.8rem" }}
                            onClick={() => setClassSetup(null)}>Cancel</button>
                        </div>
                        {classSetup.error && <div style={{ color: "#F87171", marginTop: 6 }}>⚠️ {classSetup.error}</div>}
                      </div>
                    )}
                    {teacherPlayer?.id === r.id && (
                      <audio controls autoPlay src={teacherPlayer.url}
                             style={{ width: "100%", marginTop: -2, marginBottom: 10 }} />
                    )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
          {!historyLoading && savedQuestions.length > 0 && (
            <div className="book-card" style={{ padding: 0, overflow: "hidden", margin: 0 }}>
              <div onClick={() => setQuestionsExpanded((v) => !v)}
                   style={{ padding: "10px 14px", cursor: "pointer", fontSize: "0.82rem" }}>
                <span style={{ color: "#7A8FA6", marginRight: 8 }}>{questionsExpanded ? "▾" : "▸"}</span>
                <b>Saved Questions</b>
                <span style={{ color: "#7A8FA6", marginLeft: 8 }}>({savedQuestions.length})</span>
              </div>
              {questionsExpanded && (
                <div style={{ padding: "0 14px 10px", borderTop: "1px solid #1E3448" }}>
                  {savedQuestions.map((r) => (
                    <div key={r.id} style={{ display: "flex", alignItems: "center", padding: "10px 0", fontSize: "0.82rem" }}>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
                             title={r.question}>
                          ❓ {r.chapter || r.question}
                        </div>
                        <div style={{ fontSize: "0.68rem", color: "#7A8FA6" }}>
                          {r.book_title} · {r.model_name} · {r.created_at?.slice(0, 19).replace("T", " ")} UTC
                          {r.answer ? ` · ${r.answer.length.toLocaleString()} characters` : ""}
                        </div>
                      </div>
                      <button className="btn btn-secondary"
                              style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 10 }}
                              onClick={() => handleDownloadAnalysis(r.pdf_path)}>📄 PDF</button>
                      {isAdmin && (
                        <button className="btn btn-secondary"
                                style={{ padding: "4px 10px", fontSize: "0.75rem", flexShrink: 0, marginLeft: 6, color: "#F87171" }}
                                onClick={() => handleDeleteAnalysis(r)}>🗑️</button>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {chapterBooks.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 14 }}>
            {chapterBooks.map((b) => (
              <div key={b.file_name} style={{ flex: "1 1 260px", minWidth: 0 }}>
                <label style={{ margin: 0 }}>
                  {selected.length > 1 ? <>Chapter — {b.title || b.file_name} (optional)</> : "Chapter (optional)"}
                </label>
                <select value={chapters[b.file_name] || ""}
                        onChange={(e) => setChapters((prev) => ({ ...prev, [b.file_name]: e.target.value }))}>
                  <option value="">— Whole book (no chapter scoping) —</option>
                  {b.chapters.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                </select>
              </div>
            ))}
          </div>
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
            Leave unselected for today's usual whole-book search. Pick a chapter to confine that book's search
            to the chapter's content, and switch to an explanatory teaching style.
            {selected.length > 1 && " With several books, each book is searched in its own chosen chapter (or whole, if none)."}
          </div>
        </div>
      )}
      {selected.length > MAX_CHAPTER_BOOKS && selected.some((f) => books.find((b) => b.file_name === f)?.chapters?.length) && (
        <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 10 }}>
          Chapters can be chosen when up to {MAX_CHAPTER_BOOKS} books are selected.
        </div>
      )}

      {chapter && (
        <div style={{ marginTop: 10 }}>
          <div className="checkbox-row">
            <input type="checkbox" id="whole-chapter" checked={wholeChapter}
                   onChange={(e) => setWholeChapter(e.target.checked)} />
            <label htmlFor="whole-chapter" style={{ margin: 0 }}>
              Whole chapter lesson (every section, in book order)
            </label>
            {/* Without the lesson row, the ❓ Question button sits here instead. */}
            {!wholeChapter && <span style={{ marginLeft: 14 }}>
              <button type="button" className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.8rem" }}
                      onClick={makeQuestionPrompt}
                      title="Write a prompt for 10 multiple-choice and 10 descriptive questions, with answers and explanations, from this chapter. The result is saved under Saved Questions.">
                ❓ Question
              </button>
            </span>}
          </div>
          {wholeChapter && (
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 14, marginTop: 6 }}>
              <label style={{ margin: 0, display: "flex", alignItems: "center", gap: 6 }}>
                Length
                <input type="number" min={5} max={120} step={5} value={lessonMinutes}
                       onChange={(e) => setLessonMinutes(e.target.value)} style={{ width: 70 }} />
                minutes (spoken)
              </label>
              <div className="checkbox-row" style={{ margin: 0 }}>
                <input type="checkbox" id="include-exercises" checked={includeExercises}
                       onChange={(e) => setIncludeExercises(e.target.checked)} />
                <label htmlFor="include-exercises" style={{ margin: 0 }}>Include exercises / self-examination</label>
              </div>
              {(() => {
                const hasLevels = thinkingLevels.length > 0;
                return (
                  <label style={{ margin: 0, display: "flex", alignItems: "center", gap: 6 }}
                         title={hasLevels
                           ? "Thinking level for every lesson part. Thinking tokens are billed as output, so a lower level is cheaper and faster; raise it for chapters with long derivations."
                           : "No thinking levels set up for this model (Masters → Thinking Levels)."}>
                    Thinking
                    <select value={hasLevels ? lessonThinking : "sidebar"} onChange={(e) => setLessonThinking(e.target.value)}
                            disabled={!hasLevels} style={{ width: "auto" }}>
                      <option value="sidebar">Same as side panel</option>
                      <option value="auto">Auto (app setting for lessons)</option>
                      <option value="default">Model default</option>
                      {thinkingLevels.map((l) => <option key={l} value={l}>{l}</option>)}
                    </select>
                  </label>
                );
              })()}
              <button type="button" className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.8rem" }}
                      onClick={makeQuestionPrompt}
                      title="Write a prompt for 10 multiple-choice and 10 descriptive questions, with answers and explanations, from this chapter. The result is saved under Saved Questions.">
                ❓ Question
              </button>
            </div>
          )}
          {wholeChapter && (
            <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
              Uses all of the chapter's text instead of searching for passages, and writes one part per section
              (about {Math.round((Number(lessonMinutes) || 30) * 140).toLocaleString()} words in total). Chunks pulled and
              ranking are not used; Max Token applies to each part. Takes one AI call per section.
            </div>
          )}
        </div>
      )}

      {anyChapter && !wholeChapter && isGeminiModel && isAdmin && (
        <div className="checkbox-row" style={{ marginTop: 10 }}>
          <input
            type="checkbox"
            id="use-google-search"
            checked={useGoogleSearch}
            onChange={(e) => setUseGoogleSearch(e.target.checked)}
          />
          <label htmlFor="use-google-search" style={{ margin: 0 }}>
            Include external sources (web search)
          </label>
        </div>
      )}
      {anyChapter && !wholeChapter && isAdmin && useGoogleSearch && (
        <div className="embed-status-warn" style={{ marginTop: 6, fontSize: "0.75rem" }}>
          ⚠️ This uses Google Search grounding, billed separately by Google on top of normal token costs.
          This is NOT deducted from your credit balance — the cost isn't tracked by this app. It can find
          and reference external pages, but it doesn't watch videos or listen to audio directly.
        </div>
      )}

      {/* ── The conversation ─────────────────────────────────────────── */}
      <div style={{ marginTop: 22, display: "flex", flexDirection: "column", gap: 22 }}>
        {messages.map((m) => (
          <div key={m.id} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
            {/* the user's question */}
            <div style={{ alignSelf: "flex-end", maxWidth: "78%", background: "#16283A", border: "1px solid #1E3448",
                          borderRadius: 18, padding: "10px 16px", whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
              {m.question}
            </div>

            {/* the answer */}
            <div style={{ display: "flex", gap: 12, alignItems: "flex-start" }}>
              <div style={{ width: 28, height: 28, borderRadius: "50%", background: "#FF6B00", color: "#0D1B2A",
                            display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0,
                            fontSize: "0.9rem", fontWeight: 700 }}>✦</div>
              <div style={{ flex: 1, minWidth: 0 }}>
                {m.status === "running" && (
                  <div style={{ color: "#7A8FA6", fontSize: "0.85rem" }}>
                    <span className="spinner">Thinking…</span>
                    {m.progress && (
                      <div style={{ fontSize: "0.75rem", marginTop: 4 }}>
                        {m.progress.mode === "lesson"
                          ? `✍️ Writing part ${m.progress.section}/${m.progress.total}: ${m.progress.title}`
                          : `🔎 Searching batch ${m.progress.batch}/${m.progress.total}: ${(m.progress.books || []).join(", ")}`}
                      </div>
                    )}
                  </div>
                )}

                {m.status === "error" && (
                  <>
                    {m.lastProgress && (
                      <div className="embed-status-warn">
                        {m.lastProgress.mode === "lesson"
                          ? `✍️ Was writing part ${m.lastProgress.section}/${m.lastProgress.total}: ${m.lastProgress.title}`
                          : `🔎 Was searching batch ${m.lastProgress.batch}/${m.lastProgress.total}: ${(m.lastProgress.books || []).join(", ")}`}
                      </div>
                    )}
                    <div className="embed-status-error">⚠️ {m.error}</div>
                  </>
                )}

                {m.status === "done" && m.result && (
                  <>
                    {m.result.external_sources_used && (
                      <div className="embed-status-warn" style={{ fontSize: "0.75rem" }}>
                        🌐 This answer used Google Search grounding — a real, separately-billed cost not reflected in
                        your credit balance.
                      </div>
                    )}
                    {m.result.warnings?.length > 0 && (
                      <div className="embed-status-warn">
                        ⚠️ Please note:
                        <br />
                        {m.result.warnings.map((w, i) => <div key={i}>• {w}</div>)}
                      </div>
                    )}
                    {m.result.lesson && (
                      <div style={{ fontSize: "0.75rem", color: "#7A8FA6", marginBottom: 8 }}>
                        📚 Whole chapter lesson: {m.result.lesson.sections.length} parts ·{" "}
                        {m.result.lesson.words_written.toLocaleString()} words ≈ {m.result.lesson.spoken_minutes} min spoken
                        (target {m.result.lesson.target_minutes} min)
                        {m.result.lesson.skipped?.length > 0 && <> · left out: {m.result.lesson.skipped.join(", ")}</>}
                      </div>
                    )}
                    <AnswerBlocks blocks={m.result.blocks} />
                    {m.result.web_citations?.length > 0 && (
                      <div className="book-card" style={{ padding: "10px 14px", marginTop: 8 }}>
                        <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 6 }}>
                          🌐 External web sources referenced in this answer:
                        </div>
                        {m.result.web_citations.map((c, i) => (
                          <div key={i} style={{ marginBottom: 8, fontSize: "0.8rem" }}>
                            <a href={c.url} target="_blank" rel="noopener noreferrer"
                               style={{ color: "#F5A623", textDecoration: "none" }}>
                              {c.title}
                            </a>
                            {c.cited_text && (
                              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", fontStyle: "italic", marginTop: 2 }}>
                                "{c.cited_text}"
                              </div>
                            )}
                          </div>
                        ))}
                      </div>
                    )}
                    {m.result.rerank_used && m.result.rerank_used !== "none" && (
                      <div style={{ fontSize: "0.75rem", color: "#7A8FA6", marginTop: 6 }}>
                        🎯 Passages ranked with {m.result.rerank_label}
                      </div>
                    )}
                    {m.result.rerank_note && (
                      <div className="embed-status-warn" style={{ fontSize: "0.75rem" }}>
                        ℹ️ {m.result.rerank_note}
                      </div>
                    )}

                    {/* actions under the answer */}
                    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 10 }}>
                      <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                        onClick={() => setDebugView({ id: m.id, type: "prompt" })}>Prompt</button>
                      <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                        onClick={() => setDebugView({ id: m.id, type: "passages" })}>Passage</button>
                      {m.result.reasoning?.length > 0 && (
                        <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                          title="A summary of how the model reasoned (written by the model; not its full internal thinking)"
                          onClick={() => setDebugView({ id: m.id, type: "reasoning" })}>🧠 Reasoning</button>
                      )}
                      {(m.hasChapter || m.chapter) && (
                        <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                          onClick={() => handleListen(m.id, m.result.answer)}>
                          {speakingId === m.id ? "⏹️ Stop" : "🔊 Listen"}
                        </button>
                      )}
                      {isAdmin && (
                        <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                          onClick={() => handleSaveAnalysis(m)} disabled={saving || (m.kind === "questions" && m.saved)}>
                          {saving ? "Saving…" : m.kind === "questions"
                            ? (m.saved ? "✓ In Saved Questions" : "💾 Save Questions") : "💾 Save Analysis"}
                        </button>
                      )}
                      <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                        onClick={() => downloadPdf(m)}>📄 Save as PDF</button>
                    </div>
                  </>
                )}
              </div>
            </div>
          </div>
        ))}
        <div ref={endRef} />
      </div>

      {/* ── The message box, pinned to the bottom ───────────────────── */}
      <div style={{ position: "sticky", bottom: 0, background: "#0D1B2A", paddingTop: 12, paddingBottom: 16, marginTop: 16, zIndex: 5 }}>
        {validationMsg && <div className="embed-status-warn" style={{ marginBottom: 6 }}>⚠️ {validationMsg}</div>}
        {saveMsg && (
          <div className={saveMsg.startsWith("⚠️") ? "embed-status-error" : "embed-status-ok"}
               style={{ fontSize: "0.78rem", marginBottom: 6 }}>
            {saveMsg}
          </div>
        )}
        <div style={{ border: "1px solid #1E3448", borderRadius: 18, background: "#0F1E2E", padding: "10px 12px" }}>
          <textarea
            rows={2}
            placeholder={messages.length ? "Ask a follow-up…" : "e.g. What did reviewers like about the book's pacing?"}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault();
                ask();
              }
            }}
            style={{ border: "none", background: "transparent", resize: "none", outline: "none", boxShadow: "none",
                     width: "100%", padding: "4px 4px" }}
          />
          <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap", marginTop: 6 }}>
            <label style={{ margin: 0, display: "flex", alignItems: "center", gap: 6, fontSize: "0.8rem", cursor: "pointer" }}
                   title="When on, the AI is shown your earlier questions and its answers in this conversation, so follow-ups like 'explain that more' work. Uses more tokens. See “How your question is answered” below.">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} disabled={running} />
              Remember earlier questions
            </label>
            {remember && messages.filter((m) => m.status === "done").length > 0 && (
              <span style={{ fontSize: "0.75rem", color: "#7A8FA6" }}>
                🧠 Remembering {Math.min(messages.filter((m) => m.status === "done").length, HISTORY_SENT)} earlier
                {" "}question{messages.filter((m) => m.status === "done").length === 1 ? "" : "s"}
              </span>
            )}
            <div style={{ flex: 1 }} />
            {messages.length > 0 && (
              <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                onClick={() => { setMessages([]); setDebugView(null); setSaveMsg(""); }} disabled={running}>
                New conversation
              </button>
            )}
            <button className="btn" onClick={ask} disabled={!books.length || running || !question.trim()}
              title="Send (Enter)"
              style={{ borderRadius: "50%", width: 38, height: 38, padding: 0, fontSize: "1.1rem", lineHeight: 1 }}>
              {running ? "…" : "↑"}
            </button>
          </div>
        </div>
        <PromptFootnote lesson={Boolean(chapter && wholeChapter)} chapter={chapterLabel}
                        webSearch={Boolean(anyChapter && !wholeChapter && useGoogleSearch)} remember={remember} />
      </div>

      {/* ── Prompt / Passages popup ─────────────────────────────────── */}
      {debugView && (() => {
        const dm = messages.find((m) => m.id === debugView.id);
        const r = dm?.result;
        if (!r) return null;
        return (
          <div
            onClick={() => setDebugView(null)}
            style={{ position: "fixed", inset: 0, background: "rgba(0,0,0,0.6)",
                     display: "flex", alignItems: "center", justifyContent: "center", zIndex: 1000 }}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={{ background: "#0F1E2E", border: "1px solid #1E3448", borderRadius: 12,
                       padding: 24, width: 900, maxWidth: "92vw", maxHeight: "85vh", overflowY: "auto" }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
                <p className="section-title" style={{ margin: 0 }}>
                  {debugView.type === "prompt" ? "Prompt sent to the AI"
                    : debugView.type === "reasoning" ? "Reasoning summary" : "Passages"}
                </p>
                <button className="btn btn-secondary" onClick={() => setDebugView(null)}>✕ Close</button>
              </div>
              {debugView.type === "reasoning" && (
                <div>
                  <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 10 }}>
                    The model's own summary of how it worked out the answer. It is a summary, not the full
                    internal reasoning, and like the answer it can be wrong.
                  </div>
                  {(r.reasoning || []).map((x) => (
                    <div key={x.batch} style={{ marginBottom: 14 }}>
                      {r.reasoning.length > 1 || r.lesson ? (
                        <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 4 }}>
                          {r.lesson ? "Part" : "Batch"} {x.batch}: {x.books.join(", ")}
                        </div>
                      ) : null}
                      <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: "0.85rem", lineHeight: 1.5 }}>
                        {x.text}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              {debugView.type === "prompt" && (
                <div>
                  {r.search_question && (
                    <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 10 }}>
                      🔎 Passages were searched with: <b>{r.search_question}</b>
                    </div>
                  )}
                  {(r.prompts || []).length === 0 && <div style={{ color: "#7A8FA6" }}>Prompt not available.</div>}
                  {(r.prompts || []).map((pr) => (
                    <div key={pr.batch} style={{ marginBottom: 12 }}>
                      {r.prompts.length > 1 && (
                        <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 4 }}>
                          {r.lesson ? "Part" : "Batch"} {pr.batch}: {pr.books.join(", ")}
                        </div>
                      )}
                      <pre style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", fontSize: "0.78rem", margin: 0 }}>
                        {pr.prompt}
                      </pre>
                    </div>
                  ))}
                </div>
              )}
              {debugView.type === "passages" && (
                <div>
                  <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginBottom: 8 }}>
                    {r.lesson
                      ? `${r.pulled_count} chapter chunks joined in book order into ${(r.passages || []).length} sections (one per AI call).`
                      : <>{r.pulled_count} passages retrieved, {(r.passages || []).length} sent to the AI.
                    Similarity = distance (lower is closer){r.rerank_used && r.rerank_used !== "none"
                      ? `; Rank score = ${r.rerank_label} (0–1, higher is better).` : "."}</>}
                  </div>
                  {r.rerank_raw && (
                    <details style={{ marginBottom: 10, fontSize: "0.78rem", color: "#7A8FA6" }}>
                      <summary style={{ cursor: "pointer" }}>Ranker reply ({r.rerank_label})</summary>
                      <pre style={{ whiteSpace: "pre-wrap", wordBreak: "break-word", margin: "6px 0 0" }}>{r.rerank_raw}</pre>
                    </details>
                  )}
                  {(r.passages || []).map((ps) => (
                    <div key={`${ps.batch}-${ps.order}`} style={{ marginBottom: 10, fontSize: "0.8rem" }}>
                      <div style={{ color: "#F5A623" }}>
                        #{ps.order} · {ps.book}
                        <span style={{ color: "#7A8FA6" }}>
                          {" "}· {(ps.chars ?? ps.text.length).toLocaleString()} chars{ps.ranker_truncated ? " (cut for the ranker)" : ""}
                          {ps.similarity_score != null ? ` · Similarity ${ps.similarity_score}` : ""}
                          {ps.rerank_score != null ? ` · Rank score ${ps.rerank_score === 0 ? "0" : ps.rerank_score < 0.001 ? ps.rerank_score.toExponential(1) : ps.rerank_score}` : ""}
                        </span>
                      </div>
                      <div style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{ps.text}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        );
      })()}
    </div>
  );
}
