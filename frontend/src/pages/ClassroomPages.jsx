// Live classroom pages (see backend/app/core/classroom.py).
//   /teach/<code>  — TeacherClassPage: plays the lecture; play/pause/seek are sent to the class
//   /class/<code>  — StudentClassPage: guests join with a name, hear the lecture in step with
//                    the teacher, and type questions that the AI answers in order.
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { pollDelay } from "../constants/polling";
import { ExamStudentPanel, ExamTeacherPanel } from "../components/ClassExam";
import { BoardPanel, BoardWriter } from "../components/Board";
import { StudentVideo, TeacherVideo } from "../components/ClassVideo";
import { TeacherStage } from "../components/ClassTeacher";

const POLL_MS = 1500;
const DRIFT_PLAYING = 1.5;   // seconds a student's audio may drift before it is corrected
const DRIFT_PAUSED = 0.5;

const shell = { maxWidth: 980, margin: "0 auto", padding: "24px 20px 60px" };
const muted = { color: "#7A8FA6", fontSize: "0.8rem" };

function mmss(sec) {
  const s = Math.max(0, Math.floor(sec || 0));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

const fmtInt = (n) => Number(n || 0).toLocaleString();
const fmtUsd = (n) => `$${Number(n || 0).toFixed(Number(n || 0) < 0.01 ? 4 : 3)}`;

const STATUS_TEXT = {
  waiting: "Waiting for the teacher to start the lecture",
  lecture: "Lecture in progress",
  answering: "⏸ The AI is answering questions",
  finished: "The lecture has finished",
  ended: "Class ended",
};

// Where the lecture should be "now", from the server's last playback report.
function targetPosition(pb, clockOffset) {
  if (!pb) return 0;
  const serverNow = Date.now() / 1000 + clockOffset;
  const pos = pb.position + (pb.playing ? serverNow - pb.updated_at : 0);
  return Math.max(0, pb.duration ? Math.min(pos, pb.duration) : pos);
}

// Polls a state endpoint, keeping every message seen so far.
// Polling pauses while the tab is hidden or the user is idle (constants/polling.js), except
// while the lecture audio is playing, and — with keepLive — while the class is running
// (the teacher's console: they often switch tabs to show slides), where it only slows down.
const LIVE_STATUSES = new Set(["waiting", "lecture", "answering"]);

function useClassPolling(fetchState, enabled, { keepLive = false } = {}) {
  const [state, setState] = useState(null);
  const [messages, setMessages] = useState([]);
  const [error, setError] = useState("");
  const [clockOffset, setClockOffset] = useState(0);
  const lastSeq = useRef(0);
  const fetchRef = useRef(fetchState);
  fetchRef.current = fetchState;

  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    const stop = new AbortController();
    let status = null;
    const opts = { keepGoing: () => keepLive && LIVE_STATUSES.has(status) };
    async function tick() {
      try {
        const t0 = Date.now() / 1000;
        const s = await fetchRef.current(lastSeq.current);
        const t1 = Date.now() / 1000;
        if (!alive) return;
        setClockOffset(s.server_now - (t0 + t1) / 2);
        // Work out the new messages NOW, against the current last seq. (The old code filtered
        // inside the setMessages updater, which React may run later — after lastSeq had
        // already moved on — so new questions and answers were silently dropped.)
        const fresh = (s.messages || []).filter((m) => m.seq > lastSeq.current);
        if (fresh.length) {
          lastSeq.current = Math.max(lastSeq.current, ...fresh.map((m) => m.seq));
          setMessages((prev) => {
            const have = new Set(prev.map((m) => m.seq));
            return [...prev, ...fresh.filter((m) => !have.has(m.seq))];
          });
        }
        status = s.status;
        setState(s);
        setError("");
        if (s.status === "ended") return;            // stop polling
      } catch (ex) {
        if (!alive) return;
        setError(ex.message);
        if (/ended|wrong|removed/i.test(ex.message)) return;
      }
      await pollDelay(POLL_MS, opts, stop.signal);
      if (alive) tick();
    }
    tick();
    return () => { alive = false; stop.abort(); };
  }, [enabled, keepLive]);

  return { state, messages, error, clockOffset };
}

const AUTO_VIDEO_KEY = "br_class_auto_video";   // teacher's choice: "off" = don't auto-play board videos
const AUTO_VIDEO_WINDOW = 3;                   // seconds after a video's time in which it still opens itself

// 🧑‍🏫 The class board: kept from the state, which carries it only when it changed (board_v).
function useBoard(state, boardVRef) {
  const [board, setBoard] = useState([]);
  useEffect(() => {
    if (state?.board) { setBoard(state.board); boardVRef.current = state.board_v; }
  }, [state, boardVRef]);
  return board;
}

// Saves the class's questions and answers as a text file on this device.
function downloadQA(state, messages) {
  const qs = messages.filter((m) => m.kind === "question");
  const answers = new Map(messages.filter((m) => m.kind === "answer").map((a) => [a.question_seq, a]));
  const when = new Date();
  const lines = [
    `Class questions and answers`,
    `${state?.title || ""}`,
    `${state?.book_title || ""} · Teacher: ${state?.teacher_name || ""}`,
    `Saved ${when.toLocaleString()}`,
    "",
  ];
  if (state?.usage) {
    const u = state.usage;
    lines.push(`AI usage: ${u.answers ?? u.calls} answers in ${u.calls} AI calls · ${u.input} input tokens · ${u.output} output tokens` +
               `${u.reasoning ? ` (${u.reasoning} thinking)` : ""} · ` +
               `US$ ${Number(u.cost_usd).toFixed(4)}${u.estimated ? " (partly estimated)" : ""}`, "");
  }
  if (!qs.length) lines.push("No questions were asked.");
  qs.forEach((q, i) => {
    const a = answers.get(q.seq);
    lines.push("─".repeat(60));
    lines.push(`Q${i + 1}. ${q.name} (at ${mmss(q.at_position)} into the lecture)`);
    lines.push(q.text, "");
    lines.push(a ? `Answer:\n${a.text}` : "Answer: (not answered yet)");
    if (a?.usage) lines.push(`[${a.usage.input} in · ${a.usage.output} out${a.usage.reasoning ? ` (${a.usage.reasoning} thinking)` : ""} · US$ ${Number(a.usage.cost_usd).toFixed(4)}]`);
    lines.push("");
  });
  const blob = new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  const safe = (state?.title || "class").replace(/[^\w\s-]/g, "").trim().slice(0, 50).replace(/\s+/g, "_");
  link.href = url;
  link.download = `Class_QA_${safe}_${when.toISOString().slice(0, 10)}.txt`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function SaveQAButton({ state, messages }) {
  const count = messages.filter((m) => m.kind === "question").length;
  return (
    <button type="button" className="btn btn-secondary" style={{ flexShrink: 0 }} disabled={!count}
      title="Download every question and answer from this class as a text file"
      onClick={() => downloadQA(state, messages)}>
      ⬇ Save Q&amp;A{count ? ` (${count})` : ""}
    </button>
  );
}

function Feed({ messages, highlightName, showUsage = false }) {
  const endRef = useRef(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [messages.length]);
  return (
    <div className="book-card" style={{ padding: 14, maxHeight: 460, overflowY: "auto" }}>
      {messages.length === 0 && <div style={muted}>No messages yet.</div>}
      {messages.map((m) => {
        if (m.kind === "system") {
          return <div key={m.seq} style={{ ...muted, margin: "6px 0", fontStyle: "italic" }}>{m.text}</div>;
        }
        if (m.kind === "question") {
          const mine = highlightName && m.name === highlightName;
          const color = m.from_teacher ? "#D4A017" : mine ? "#FF6B00" : "#7DB7F0";
          return (
            <div key={m.seq} style={{ margin: "10px 0" }}>
              <span style={{ color, fontWeight: 700, fontSize: "0.82rem" }}>
                {m.from_teacher ? "🧑‍🏫" : "❓"} {m.name}{mine ? " (you)" : ""}
              </span>
              <span style={{ ...muted, marginLeft: 8 }}>at {mmss(m.at_position)}</span>
              <div style={{ color: "#E2E8F0", fontSize: "0.9rem", marginTop: 2 }}>{m.text}</div>
            </div>
          );
        }
        return (
          <div key={m.seq} style={{ margin: "10px 0 14px", borderLeft: "3px solid #FF6B00", paddingLeft: 12 }}>
            <div style={{ color: "#FF6B00", fontWeight: 700, fontSize: "0.82rem" }}>
              🧑‍🏫 Answer to {m.to_name}: <span style={{ color: "#C8B89A", fontWeight: 400 }}>“{m.question_text}”</span>
            </div>
            <div style={{ color: "#C8B89A", fontSize: "0.9rem", lineHeight: 1.7, whiteSpace: "pre-wrap", marginTop: 4 }}>
              {m.text}
            </div>
            {showUsage && m.usage && (
              <div style={{ ...muted, fontSize: "0.72rem", marginTop: 4 }}>
                🔢 {fmtInt(m.usage.input)} in · {fmtInt(m.usage.output)} out
                {m.usage.reasoning ? ` (${fmtInt(m.usage.reasoning)} thinking)` : ""} · {fmtUsd(m.usage.cost_usd)}
                {" · "}{m.usage.seconds}s{m.usage.estimated ? " · estimated" : ""}
                {m.usage.shared_by > 1 ? ` · share of one call answering ${m.usage.shared_by} questions` : ""}
              </div>
            )}
          </div>
        );
      })}
      <div ref={endRef} />
    </div>
  );
}

function Header({ state }) {
  if (!state) return null;
  return (
    <div style={{ marginBottom: 14 }}>
      <div style={{ color: "#FF6B00", fontWeight: 700, fontSize: "1.15rem" }}>🏫 {state.title}</div>
      <div style={muted}>
        {state.book_title} · Teacher: {state.teacher_name} · {state.student_count} student
        {state.student_count === 1 ? "" : "s"} · <b style={{ color: "#C8B89A" }}>{STATUS_TEXT[state.status]}</b>
      </div>
    </div>
  );
}

const MODE_TEXT = (s) =>
  s.mode === "end" ? "Questions are answered at the end of the lecture."
    : s.mode === "count" ? `Questions are answered whenever ${s.threshold} are waiting.`
      : "Questions are answered when the teacher clicks “Answer questions now”.";

// Teacher-only: what the AI answers in this class have used and cost so far.
function UsagePanel({ state, code }) {
  const u = state?.usage;
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [advanced, setAdvanced] = useState(false);   // shows the material override
  if (!u) return null;
  const st = state.settings || {};
  const ended = state.status === "ended";

  async function change(settings) {
    setSaving(true);
    setMsg("");
    try {
      const r = await api.classSettings(code, settings);
      if (r.changed?.length) setMsg(`Saved: ${r.changed.join(", ")} — applies from the next answer.`);
    } catch (ex) { setMsg(`⚠️ ${ex.message}`); }
    setSaving(false);
  }
  const cell = (label, value) => (
    <div style={{ minWidth: 110 }}>
      <div style={{ ...muted, fontSize: "0.72rem" }}>{label}</div>
      <div style={{ color: "#E2E8F0", fontWeight: 700, fontSize: "1rem" }}>{value}</div>
    </div>
  );
  return (
    <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
      <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 8 }}>
        🔢 AI usage this class <span style={{ ...muted, fontWeight: 400 }}>· {state.model_id} · charged to your balance</span>
      </div>
      <div style={{ display: "flex", gap: 18, flexWrap: "wrap" }}>
        {cell("Answers", fmtInt(u.answers ?? u.calls))}
        {cell("AI calls", fmtInt(u.calls))}
        {cell("Input tokens", fmtInt(u.input))}
        {cell("Output tokens", fmtInt(u.output))}
        {cell("of which thinking", fmtInt(u.reasoning || 0))}
        {cell("Cost", fmtUsd(u.cost_usd))}
        {cell("of which search & ranking", fmtUsd(u.retrieval_usd || 0))}
        {cell("Avg per answer", (u.answers ?? u.calls) ? fmtUsd(u.cost_usd / (u.answers ?? u.calls)) : "—")}
      </div>
      {u.estimated && (
        <div style={{ ...muted, marginTop: 6 }}>
          Some figures are estimated (~4 characters per token) because the model didn't report its usage.
        </div>
      )}

      <div style={{ borderTop: "1px solid #1E3448", marginTop: 12, paddingTop: 10 }}>
        <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6, fontSize: "0.88rem" }}>
          How questions are answered
        </div>
        <div style={{ display: "flex", gap: 22, flexWrap: "wrap", alignItems: "center", fontSize: "0.85rem" }}>
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 400 }}
                 title="How much the model reasons before answering. Thinking tokens are billed as output.">
            Thinking
            <select value={st.thinking ?? ""} disabled={saving || ended || !(st.thinking_choices || []).length}
              style={{ width: "auto", padding: "2px 8px" }}
              onChange={(e) => change({ thinking: e.target.value || null })}>
              <option value="">Model default</option>
              {(st.thinking_choices || []).map((t) => (
                <option key={t} value={t}>{t}</option>
              ))}
            </select>
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 400, cursor: "pointer" }}
                 title="Answer all waiting questions together in one AI call (cheaper) instead of one call each">
            <input type="checkbox" checked={!!st.batch} disabled={saving || ended} style={{ width: "auto" }}
              onChange={(e) => change({ batch: e.target.checked })} />
            One AI call per round of questions
          </label>
        </div>
        <div style={{ ...muted, marginTop: 8 }}>
          {st.material_effective === "full"
            ? `Material: sending everything (${fmtInt(st.material_size)} characters)`
              + (st.material === "auto" ? ` — chosen automatically, as it's under ${fmtInt(st.send_all_under)}.` : " — set under Advanced.")
            : `Material: searching for the relevant parts (${st.retrieval || "book and lecture"})`
              + (st.material === "auto" ? ` — chosen automatically, as the material (${fmtInt(st.material_size)} characters) is over ${fmtInt(st.send_all_under)}.` : " — set under Advanced.")}
          {st.retrieval_note ? ` ${st.retrieval_note}` : ""}
          {" "}
          <a href="#" onClick={(e) => { e.preventDefault(); setAdvanced((v) => !v); }}>
            {advanced ? "Hide advanced" : "Advanced"}
          </a>
        </div>
        {advanced && (
          <label style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 400, marginTop: 6, fontSize: "0.85rem" }}
                 title="Automatic sends everything for short material and searches for long material. Override only if answers miss context (send everything) or cost too much (search).">
            Material sent with each round
            <select value={st.material || "auto"} disabled={saving || ended} style={{ width: "auto", padding: "2px 8px" }}
              onChange={(e) => change({ material: e.target.value })}>
              <option value="auto">Automatic (recommended)</option>
              <option value="relevant">Always search for the relevant parts</option>
              <option value="full">Always send everything (≈3× the cost on long material)</option>
            </select>
          </label>
        )}
        <div style={{ ...muted, marginTop: 6 }}>
          {msg || "Lower thinking and \u201cOne AI call per round\u201d cost least. Thinking levels come from Masters → Thinking Levels for this class's model."}
        </div>
      </div>
    </div>
  );
}

// ── Teacher ──────────────────────────────────────────────────────────────────

export function TeacherClassPage({ code }) {
  const boardV = useRef(-1);
  const { state, messages, error } = useClassPolling(
    (since) => api.classTeacherState(code, since, boardV.current), true, { keepLive: true });
  const board = useBoard(state, boardV);
  const [now, setNow] = useState(0);             // lecture position, for the board
  const [showWriter, setShowWriter] = useState(false);
  // 📺 Board videos open and play by themselves when the lecture reaches them (once each).
  const [autoVideos, setAutoVideos] = useState(() => {
    try { return localStorage.getItem(AUTO_VIDEO_KEY) !== "off"; } catch { return true; }
  });
  const opening = useRef(false);
  const audioRef = useRef(null);
  const [audioUrl, setAudioUrl] = useState(null);
  const [audioErr, setAudioErr] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const suppress = useRef(false);   // true while WE pause the player (don't echo as a teacher action)
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [showExam, setShowExam] = useState(false);

  useEffect(() => {
    const a = audioRef.current;
    if (!autoVideos || !state || state.video || state.status === "answering" || state.status === "ended"
        || !a || a.paused || opening.current) return;
    const shown = new Set(state.videos_shown || []);
    const due = board.find((c) => c.kind === "video" && c.video_id && !shown.has(c.id)
                                 && c.t <= now && now - c.t < AUTO_VIDEO_WINDOW);
    if (!due) return;
    opening.current = true;
    a.pause();
    api.classVideo(code, "open", due.id, null, true)
      .catch((ex) => setNote(`⚠️ ${ex.message}`))
      .finally(() => { opening.current = false; });
  }, [now, board, state, autoVideos, code]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function askAsTeacher(e) {
    e.preventDefault();
    if (!question.trim()) return;
    setSending(true);
    try {
      await api.classTeacherAsk(code, question);
      setQuestion("");
      setNote("Your question is queued with the students' — click “Answer questions now” to answer it straight away.");
    } catch (ex) { setNote(`⚠️ ${ex.message}`); }
    setSending(false);
  }

  useEffect(() => {
    let url;
    api.classTeacherAudio(code)
      .then((blob) => { url = URL.createObjectURL(blob); setAudioUrl(url); })
      .catch((ex) => setAudioErr(ex.message));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [code]);

  // The class pauses itself while the AI answers — make the teacher's player follow.
  useEffect(() => {
    const a = audioRef.current;
    if (a && state?.status === "answering" && !a.paused) {
      suppress.current = true;
      a.pause();
    }
  }, [state?.status]);

  // Heartbeat while playing, so students correct any drift.
  useEffect(() => {
    const id = setInterval(() => {
      const a = audioRef.current;
      if (a && !a.paused) api.classControl(code, "sync", a.currentTime).catch(() => {});
    }, 5000);
    return () => clearInterval(id);
  }, [code]);

  async function send(action) {
    const a = audioRef.current;
    try {
      await api.classControl(code, action, a ? a.currentTime : null);
    } catch (ex) {
      setNote(`⚠️ ${ex.message}`);
      if (action === "play" && a) { suppress.current = true; a.pause(); }
    }
  }

  async function answerNow() {
    setBusy(true);
    try {
      const r = await api.classAnswerNow(code);
      setNote(r.started ? "" : r.message);
    } catch (ex) { setNote(`⚠️ ${ex.message}`); }
    setBusy(false);
  }

  async function endClass() {
    if (!window.confirm("End the class for everyone?")) return;
    audioRef.current?.pause();
    try { await api.classEnd(code); } catch (ex) { setNote(`⚠️ ${ex.message}`); }
  }

  const joinUrl = `${window.location.origin}/class/${code}`;
  if (error && !state) return <div style={shell}><div className="embed-status-error">⚠️ {error}</div></div>;
  if (!state) return <div style={shell}><div className="spinner">Opening the class…</div></div>;
  const ended = state.status === "ended";

  return (
    <div style={shell}>
      <Header state={state} />

      <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
        <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6 }}>Student link</div>
        <div style={{ display: "flex", gap: 8 }}>
          <input type="text" readOnly value={joinUrl} onFocus={(e) => e.target.select()} />
          <button className="btn btn-secondary" style={{ flexShrink: 0 }}
            onClick={() => navigator.clipboard?.writeText(joinUrl).then(() => setNote("Link copied."))}>
            Copy
          </button>
        </div>
        <div style={{ ...muted, marginTop: 6 }}>
          Anyone with this link can join as a guest. {MODE_TEXT(state)} Answers are charged to your balance.
          {state.context_source === "chapter" && " (This lecture was saved before prompts were stored; the AI uses the chapter's full text from the book instead.)"}
          {state.context_source === "search" && " (This lecture was saved before prompts were stored; the AI uses the book passages that best match the original question instead.)"}
          {!state.has_book_context && " The AI answers from the lecture text only — the book's index couldn't be loaded."}
        </div>
      </div>

      <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
        {audioErr && <div className="embed-status-error">⚠️ {audioErr}</div>}
        {!audioUrl && !audioErr && <div className="spinner">Loading the lecture…</div>}
        {audioUrl && (
          <audio
            ref={audioRef} src={audioUrl} controls preload="auto" style={{ width: "100%" }}
            onPlay={() => send("play")}
            onPause={() => {
              if (suppress.current) { suppress.current = false; return; }
              const a = audioRef.current;
              if (a && !a.ended) send("pause");
            }}
            onSeeked={() => { send("seek"); setNow(audioRef.current?.currentTime || 0); }}
            onEnded={() => send("ended")}
            onTimeUpdate={(e) => { const t = e.currentTarget.currentTime; if (Math.abs(t - now) >= 0.5) setNow(t); }}
          />
        )}
        <div style={{ ...muted, marginTop: 6 }}>
          Everyone hears what you play here — play, pause and jumps are mirrored to all students.
        </div>
        <div style={{ display: "flex", gap: 10, marginTop: 12, flexWrap: "wrap" }}>
          <button className="btn" onClick={answerNow}
            disabled={busy || ended || state.status === "answering" || state.queue_count === 0}>
            {state.status === "answering" ? "AI is answering…" : `💬 Answer questions now (${state.queue_count})`}
          </button>
          <SaveQAButton state={state} messages={messages} />
          <button className="btn btn-secondary" onClick={endClass} disabled={ended}>⏹ End class</button>
          <button className="btn btn-secondary" onClick={() => setShowExam((v) => !v)}
            title="Give the class an exam from a saved question set (❓ Question on the Ask page)">
            📝 Exam{state.exam && ["preparing", "open", "grading"].includes(state.exam.status) ? " (running)" : ""}
          </button>
          <label style={{ display: "flex", alignItems: "center", gap: 6, margin: 0, fontWeight: 400, fontSize: "0.82rem" }}
                 title="When the lecture reaches a 📺 video on the board, pause the lecture and play the video for everyone">
            <input type="checkbox" checked={autoVideos} style={{ width: "auto" }}
                   onChange={(e) => { setAutoVideos(e.target.checked);
                                      try { localStorage.setItem(AUTO_VIDEO_KEY, e.target.checked ? "on" : "off"); } catch { /* ignore */ } }} />
            📺 Auto-play videos
          </label>
          <button className="btn btn-secondary" onClick={() => setShowWriter((v) => !v)} disabled={ended}
            title="Write a formula or a note on everyone's board">
            ✍️ Board
          </button>
        </div>
        {note && <div style={{ ...muted, marginTop: 8 }}>{note}</div>}
      </div>

      {showWriter && !ended && <BoardWriter code={code} />}
      {state.video && (
        <TeacherVideo key={state.video.cue_id} code={code} video={state.video} onError={(m) => setNote(`⚠️ ${m}`)}
                      onResumeLecture={() => audioRef.current?.play().catch(() => {})} />
      )}
      {audioUrl && <TeacherStage audioRef={audioRef} cues={board} title={state.title} videoOpen={Boolean(state.video)} />}
      <BoardPanel cues={board} now={now} emptyNote={showWriter}
                  onErase={(id) => api.classBoardErase(code, id).catch((ex) => setNote(`⚠️ ${ex.message}`))}
                  onShowVideo={ended ? null : (c) => {
                    audioRef.current?.pause();
                    api.classVideo(code, "open", c.id, null, true).catch((ex) => setNote(`⚠️ ${ex.message}`));
                  }} />

      {(showExam || (state.exam && state.exam.status !== "closed")) && (
        <ExamTeacherPanel code={code} state={state} onStart={() => audioRef.current?.pause()} />
      )}

      <UsagePanel state={state} code={code} />

      <div style={{ display: "grid", gridTemplateColumns: "minmax(0, 1fr) 240px", gap: 14 }}>
        <div>
          <Feed messages={messages} showUsage />
          <form onSubmit={askAsTeacher} style={{ display: "flex", gap: 8, marginTop: 12 }}>
            <input type="text" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={600}
              placeholder={ended ? "The class has ended." : "Ask the AI a question for the class…"}
              disabled={ended || sending} />
            <button className="btn" style={{ flexShrink: 0 }} disabled={ended || sending || !question.trim()}>
              {sending ? "Sending…" : "Ask"}
            </button>
          </form>
        </div>
        <div className="book-card" style={{ padding: 14, alignSelf: "start" }}>
          <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 8 }}>
            Students ({state.students?.length || 0})
          </div>
          {(state.students || []).length === 0 && <div style={muted}>Nobody has joined yet.</div>}
          {(state.students || []).map((s) => (
            <div key={s.id} style={{ display: "flex", justifyContent: "space-between", alignItems: "center",
                                     fontSize: "0.85rem", padding: "3px 0" }}>
              <span>{s.online ? "🟢" : "⚪"} {s.name}</span>
              <button className="btn btn-secondary" style={{ padding: "1px 8px", fontSize: "0.7rem" }}
                title="Remove from class" disabled={ended}
                onClick={() => window.confirm(`Remove ${s.name}?`) &&
                  api.classRemove(code, s.id).catch((ex) => setNote(`⚠️ ${ex.message}`))}>
                ✕
              </button>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}

// ── Student ──────────────────────────────────────────────────────────────────

export function StudentClassPage({ code }) {
  const storeKey = `class_${code}`;
  const saved = (() => { try { return JSON.parse(sessionStorage.getItem(storeKey) || "null"); } catch { return null; } })();
  const [me, setMe] = useState(saved);               // {student_id, name, token}
  const [info, setInfo] = useState(null);
  const [infoErr, setInfoErr] = useState("");
  // An emailed exam link carries ?name=… — fill it in (the student can still change it).
  const [name, setName] = useState(() => {
    try { return (new URLSearchParams(window.location.search).get("name") || "").slice(0, 40); } catch { return ""; }
  });
  const [joining, setJoining] = useState(false);

  useEffect(() => {
    api.classInfo(code).then(setInfo).catch((ex) => setInfoErr(ex.message));
  }, [code]);

  async function join(e) {
    e.preventDefault();
    setJoining(true);
    try {
      const r = await api.classJoin(code, name);
      try { sessionStorage.setItem(storeKey, JSON.stringify(r)); } catch { /* private mode */ }
      setMe(r);
    } catch (ex) { setInfoErr(ex.message); }
    setJoining(false);
  }

  if (infoErr && !me) return <div style={shell}><div className="embed-status-error">⚠️ {infoErr}</div></div>;
  if (!me) {
    return (
      <div style={{ ...shell, maxWidth: 520 }}>
        {!info ? <div className="spinner">Opening the class…</div> : (
          <form className="book-card" style={{ padding: 20 }} onSubmit={join}>
            <div style={{ color: "#FF6B00", fontWeight: 700, fontSize: "1.1rem" }}>🏫 {info.title}</div>
            <div style={{ ...muted, margin: "4px 0 16px" }}>{info.book_title} · Teacher: {info.teacher_name}</div>
            <label>Your name</label>
            <input type="text" value={name} onChange={(e) => setName(e.target.value)} maxLength={40} autoFocus />
            <button className="btn btn-block" style={{ marginTop: 14 }} disabled={joining || !name.trim()}>
              {joining ? "Joining…" : "Join the class"}
            </button>
          </form>
        )}
      </div>
    );
  }
  return <StudentRoom code={code} me={me} onLeave={() => { sessionStorage.removeItem(storeKey); setMe(null); }} />;
}

function StudentRoom({ code, me, onLeave }) {
  const boardV = useRef(-1);
  const { state, messages, error, clockOffset } = useClassPolling(
    (since) => api.classState(code, me.token, since, boardV.current), true);
  const board = useBoard(state, boardV);
  const audioRef = useRef(null);
  const [audioUrl, setAudioUrl] = useState(null);
  const [audioErr, setAudioErr] = useState("");
  const [needsTap, setNeedsTap] = useState(false);
  const [volume, setVolume] = useState(1);
  const [question, setQuestion] = useState("");
  const [sending, setSending] = useState(false);
  const [note, setNote] = useState("");
  const [, force] = useState(0);

  useEffect(() => {
    let url;
    api.classAudio(code, me.token)
      .then((blob) => { url = URL.createObjectURL(blob); setAudioUrl(url); })
      .catch((ex) => setAudioErr(ex.message));
    return () => { if (url) URL.revokeObjectURL(url); };
  }, [code, me.token]);

  useEffect(() => { if (audioRef.current) audioRef.current.volume = volume; }, [volume, audioUrl]);

  // Follow the teacher: every poll, put the player where the lecture should be.
  useEffect(() => {
    const a = audioRef.current;
    const pb = state?.playback;
    if (!a || !pb || !audioUrl) return;
    const target = targetPosition(pb, clockOffset);
    if (pb.playing && state.status !== "answering") {
      if (Math.abs(a.currentTime - target) > DRIFT_PLAYING) a.currentTime = target;
      if (a.paused) a.play().then(() => setNeedsTap(false)).catch(() => setNeedsTap(true));
    } else {
      if (!a.paused) a.pause();
      if (Math.abs(a.currentTime - target) > DRIFT_PAUSED) a.currentTime = target;
    }
  }, [state, clockOffset, audioUrl]);

  // Progress bar refresh.
  useEffect(() => { const id = setInterval(() => force((n) => n + 1), 1000); return () => clearInterval(id); }, []);

  async function ask(e) {
    e.preventDefault();
    if (!question.trim()) return;
    setSending(true);
    try {
      await api.classAsk(code, me.token, question);
      setQuestion("");
      setNote("Question sent — it will be answered in order.");
    } catch (ex) { setNote(`⚠️ ${ex.message}`); }
    setSending(false);
  }

  // The server forgot this student (e.g. it restarted): go back to the join form.
  const forgotten = /join the class first/i.test(error);
  useEffect(() => { if (forgotten) onLeave(); }, [forgotten]);  // eslint-disable-line react-hooks/exhaustive-deps

  const removed = /removed/i.test(error);
  if (removed) return <div style={shell}><div className="embed-status-error">⚠️ {error}</div></div>;
  if (forgotten) return null;
  if (!state) return <div style={shell}><div className="spinner">Connecting…</div></div>;
  const ended = state.status === "ended";
  const dur = state.playback?.duration || 0;
  const pos = audioRef.current ? audioRef.current.currentTime : 0;

  return (
    <div style={shell}>
      <Header state={state} />
      <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
        {audioErr && <div className="embed-status-error">⚠️ {audioErr}</div>}
        {audioUrl && <audio ref={audioRef} src={audioUrl} preload="auto" />}
        {!audioUrl && !audioErr && <div className="spinner">Loading the lecture…</div>}
        {needsTap && (
          <button className="btn" style={{ marginBottom: 10 }}
            onClick={() => audioRef.current?.play().then(() => setNeedsTap(false)).catch(() => {})}>
            🔊 Tap to turn on the sound
          </button>
        )}
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          <span style={{ fontSize: "1.2rem" }}>{state.playback?.playing ? "▶️" : "⏸"}</span>
          <div style={{ flex: 1, height: 6, background: "#1E3448", borderRadius: 3, overflow: "hidden" }}>
            <div style={{ width: dur ? `${Math.min(100, (pos / dur) * 100)}%` : 0, height: "100%", background: "#FF6B00" }} />
          </div>
          <span style={muted}>{mmss(pos)} / {mmss(dur)}</span>
          <span style={muted}>🔉</span>
          <input type="range" min="0" max="1" step="0.05" value={volume}
            onChange={(e) => setVolume(Number(e.target.value))} style={{ width: 90 }} />
        </div>
        <div style={{ ...muted, marginTop: 8 }}>
          The teacher controls the lecture. {MODE_TEXT(state)}
          {state.queue_count > 0 && ` ${state.queue_count} question${state.queue_count === 1 ? "" : "s"} waiting.`}
        </div>
      </div>

      {state.video && <StudentVideo key={state.video.cue_id} video={state.video} clockOffset={clockOffset} />}
      {audioUrl && <TeacherStage audioRef={audioRef} cues={board} title={state.title} videoOpen={Boolean(state.video)} />}
      <BoardPanel cues={board} now={pos} emptyNote={false} />

      <ExamStudentPanel code={code} token={me.token} exam={state.exam} />

      <Feed messages={messages} highlightName={me.name} />

      <form onSubmit={ask} style={{ display: "flex", gap: 8, marginTop: 12 }}>
        <input type="text" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={600}
          placeholder={ended ? "The class has ended." : `Ask a question, ${me.name}…`} disabled={ended || sending} />
        <button className="btn" style={{ flexShrink: 0 }} disabled={ended || sending || !question.trim()}>
          {sending ? "Sending…" : "Ask"}
        </button>
        <SaveQAButton state={state} messages={messages} />
      </form>
      {note && <div style={{ ...muted, marginTop: 6 }}>{note}</div>}
      {error && !removed && <div style={{ ...muted, marginTop: 6 }}>⚠️ {error}</div>}
    </div>
  );
}
