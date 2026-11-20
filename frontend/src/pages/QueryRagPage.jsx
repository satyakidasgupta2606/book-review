import { useEffect, useRef, useState } from "react";
import { effectiveMaxPassages } from "../constants/rerank";
import { api, pollJob } from "../api/client";
import { useAuth } from "../context/AuthContext";
import BookPicker from "../components/BookPicker";
import AnswerBlocks from "../components/AnswerBlocks";

export default function QueryRagPage({ selectedModel, retrievalK, maxPassages, onSelectedCountChange, maxTokens, rerankModel, onQueryComplete }) {
  const { user } = useAuth();
  const isAdmin = user?.admin === "Y";
  const [books, setBooks] = useState([]);
  const [selected, setSelected] = useState([]);
  useEffect(() => { onSelectedCountChange?.(selected.length); }, [selected.length]);  // eslint-disable-line react-hooks/exhaustive-deps
  const [chapter, setChapter] = useState("");
  // The conversation, oldest first: [{id, question, status: running|done|error, progress, lastProgress,
  // result, error, chapter, books}]. With "Remember earlier questions" on, the last 5 answered turns
  // are sent back with each new question.
  const [messages, setMessages] = useState([]);
  const [remember, setRemember] = useState(true);
  const [debugView, setDebugView] = useState(null);   // null | {id, type: "prompt" | "passages"}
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

  // Chapters are per-book — only meaningful (and only shown) when exactly
  // one book is selected and it actually has chapters defined (see Part 1's
  // Add Book "Chapters" fields). Reset whenever the book selection changes,
  // since a different book has entirely different (or no) chapters.
  useEffect(() => {
    setChapter("");
    setUseGoogleSearch(false);
    setHistoryExpanded(false);
  }, [selected]);

  // External sourcing only ever applies alongside a chapter selection (the
  // "AI teacher" experience specifically) AND a Gemini model — the option
  // is hidden entirely rather than shown-and-silently-ignored otherwise.
  useEffect(() => {
    if (!chapter) { setUseGoogleSearch(false); setWholeChapter(false); }
  }, [chapter]);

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

  const selectedBookChapters =
    selected.length === 1 ? books.find((b) => b.file_name === selected[0])?.chapters || [] : [];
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
          .slice(-20).map((m) => ({ question: m.question, answer: m.result.answer }))
      : null;
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
    setMessages((prev) => [...prev, { id, question: q, status: "running", progress: null, lastProgress: null,
                                      chapter: chapter || "", books: [...selected] }]);
    setQuestion("");
    try {
      const lesson = Boolean(chapter && wholeChapter);
      const started = await api.startRagQuery(
        q, selected, selectedModel, retrievalK, maxTokens, chapter || null, lesson ? false : useGoogleSearch, rerankModel,
        selected.length > 1 ? effectiveMaxPassages(maxPassages, retrievalK, selected.length) : null,
        lesson ? null : history,
        lesson ? { whole_chapter: true, lesson_minutes: Number(lessonMinutes) || 30,
                   include_exercises: includeExercises } : null
      );
      const finished = await pollJob(started.id, (j) => {
        // lastProgress survives the switch to a terminal (error/done) status — otherwise the
        // "which batch was it on" context disappears right when an error most wants it.
        if (j.status === "running" && j.progress) patchMessage(id, { progress: j.progress, lastProgress: j.progress });
      });
      patchMessage(id, { status: finished.status, result: finished.result, error: finished.error });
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
    const blob = await api.exportPdf(m.question, m.result.answer, "book_review_analysis.pdf", selectedModel);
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
      const result = await api.saveAnalysis(m.question, m.result.answer, m.books, selectedModel);
      setSaveMsg(`Saved to Book Review/${result.book_title}/${result.model_name}/`);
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
    if (!window.confirm(`Delete the saved query "${record.question}"? This removes the PDF permanently.`)) {
      return;
    }
    try {
      await api.deleteAnalysis(record.id);
      setAnalysisHistory((prev) => prev.filter((r) => r.id !== record.id));
    } catch (ex) {
      setSaveMsg(`⚠️ ${ex.message}`);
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
        <div style={{ marginTop: 10 }}>
          {historyLoading && <div className="spinner">Loading saved queries…</div>}
          {!historyLoading && analysisHistory.length > 0 && (
            <div className="book-card" style={{ padding: 0, overflow: "hidden" }}>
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
                    ({analysisHistory.length})
                  </span>
                </span>
              </div>

              {historyExpanded && (
                <div style={{ padding: "0 14px 10px", borderTop: "1px solid #1E3448" }}>
                  {analysisHistory.map((r) => (
                    <div key={r.id}>
                    <div style={{ display: "flex", justifyContent: "space-between",
                                  alignItems: "center", padding: "10px 0", fontSize: "0.82rem" }}>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                          {r.question}
                        </div>
                        <div style={{ fontSize: "0.68rem", color: "#7A8FA6" }}>
                          {r.book_title} · {r.model_name} · {r.created_at?.slice(0, 19).replace("T", " ")} UTC
                        </div>
                      </div>
                      {r.answer && (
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
        </div>
      )}

      {selectedBookChapters.length > 0 && (
        <div style={{ marginTop: 10 }}>
          <label style={{ margin: 0 }}>Chapter (optional)</label>
          <select value={chapter} onChange={(e) => setChapter(e.target.value)}>
            <option value="">— Whole book (no chapter scoping) —</option>
            {selectedBookChapters.map((c) => (
              <option key={c.name} value={c.name}>{c.name}</option>
            ))}
          </select>
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
            Leave unselected for today's usual whole-book search. Pick a chapter to confine retrieval to just
            that chapter's content, and switch to an explanatory teaching style.
          </div>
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

      {chapter && !wholeChapter && isGeminiModel && isAdmin && (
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
      {chapter && !wholeChapter && isAdmin && useGoogleSearch && (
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
                        ⚠️ Some batches did not complete:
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
                      {m.chapter && (
                        <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                          onClick={() => handleListen(m.id, m.result.answer)}>
                          {speakingId === m.id ? "⏹️ Stop" : "🔊 Listen"}
                        </button>
                      )}
                      {isAdmin && (
                        <button className="btn btn-secondary" style={{ padding: "4px 12px", fontSize: "0.78rem" }}
                          onClick={() => handleSaveAnalysis(m)} disabled={saving}>
                          {saving ? "Saving…" : "💾 Save Analysis"}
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
                   title="When on, the AI is shown your earlier questions and its answers (last 5 turns) so follow-ups like 'explain that more' work. Uses more tokens.">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} disabled={running} />
              Remember earlier questions
            </label>
            {remember && messages.filter((m) => m.status === "done").length > 0 && (
              <span style={{ fontSize: "0.75rem", color: "#7A8FA6" }}>
                🧠 Remembering {Math.min(messages.filter((m) => m.status === "done").length, 5)} earlier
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
                  {debugView.type === "prompt" ? "Prompt sent to the AI" : "Passages"}
                </p>
                <button className="btn btn-secondary" onClick={() => setDebugView(null)}>✕ Close</button>
              </div>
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
