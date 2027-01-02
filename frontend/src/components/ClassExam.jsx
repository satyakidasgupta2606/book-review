// 📝 Exam in a live class (backend: app/core/exam.py).
//   ExamTeacherPanel — pick a saved question set, start the exam, see who submitted, end it, see results.
//   ExamStudentPanel — answer and submit; after the exam, the correct answers and which of yours were wrong.
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";
import { AcademicRow } from "./StreamSubjectPicker";

const muted = { color: "#7A8FA6", fontSize: "0.8rem" };
const box = { background: "#0B1622", border: "1px solid #1E3448", borderRadius: 8, padding: "10px 14px" };
const RIGHT = "#34D399";
const WRONG = "#F87171";
const DRAFT_SAVE_MS = 3000;   // a student's answers are saved this long after they stop changing them
const letter = (i) => String.fromCharCode(65 + i);

// One question with the right answer, the student's answer (if any) and the verdict.
function ResultItem({ q, n, kind, given, result }) {
  const verdict = result?.correct;
  const color = verdict === true ? RIGHT : verdict === false ? WRONG : "#FBBF24";
  return (
    <div style={{ ...box, marginBottom: 8, borderColor: verdict === false ? "#7F1D1D" : "#1E3448" }}>
      <div style={{ fontWeight: 600 }}>
        <span style={{ color }}>{verdict === true ? "✓" : verdict === false ? "✗" : "?"}</span> {n}. {q.question}
      </div>
      {kind === "mcq" ? (
        <div style={{ marginTop: 6 }}>
          {q.options.map((o, i) => {
            const isAnswer = i === q.answer;
            const isGiven = i === given;
            return (
              <div key={i} style={{ fontSize: "0.85rem", color: isAnswer ? RIGHT : isGiven ? WRONG : "#C8D3DF" }}>
                {letter(i)}. {o} {isAnswer && "← correct"}{isGiven && !isAnswer && "← your answer"}
                {isGiven && isAnswer && " (your answer)"}
              </div>
            );
          })}
          {given === undefined && result && <div style={{ ...muted, color: WRONG }}>Not answered.</div>}
        </div>
      ) : (
        <div style={{ marginTop: 6, fontSize: "0.85rem" }}>
          {result && <div><b>Answer given:</b> {given || <span style={{ color: WRONG }}>not answered</span>}</div>}
          <div style={{ color: RIGHT }}><b>Model answer:</b> {q.answer}</div>
          {result?.feedback && <div style={{ color }}><b>Marking:</b> {result.feedback}</div>}
        </div>
      )}
      {q.explanation && <div style={{ ...muted, marginTop: 6 }}><b>Why:</b> {q.explanation}</div>}
    </div>
  );
}

function AnswerKey({ exam, answers = {}, results = null }) {
  return (
    <div>
      {exam.mcq.length > 0 && <div style={{ fontWeight: 700, color: "#C8B89A", margin: "8px 0" }}>Multiple choice</div>}
      {exam.mcq.map((q, i) => (
        <ResultItem key={q.id} q={q} n={i + 1} kind="mcq" given={answers[q.id]} result={results?.[q.id]} />
      ))}
      {exam.descriptive.length > 0 && <div style={{ fontWeight: 700, color: "#C8B89A", margin: "8px 0" }}>Descriptive</div>}
      {exam.descriptive.map((q, i) => (
        <ResultItem key={q.id} q={q} n={exam.mcq.length + i + 1} kind="desc" given={answers[q.id]}
                    result={results?.[q.id]} />
      ))}
    </div>
  );
}

const wrongList = (exam, results) =>
  [...exam.mcq, ...exam.descriptive]
    .map((q, i) => (results?.[q.id]?.correct === false ? i + 1 : null)).filter(Boolean);

// ── Teacher ─────────────────────────────────────────────────────────────────

export function ExamTeacherPanel({ code, state, onStart }) {
  const exam = state.exam;
  const [sets, setSets] = useState(null);
  const [pick, setPick] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [openStudent, setOpenStudent] = useState(null);
  const [showKey, setShowKey] = useState(false);
  const canStart = !exam || ["closed", "failed"].includes(exam.status);
  const ended = state.status === "ended";

  // 📧 Email the exam link to the students of a Board/University · Degree · Stream (Student menu).
  const [inviteOpts, setInviteOpts] = useState(null);
  const [emailOn, setEmailOn] = useState(true);
  const [acad, setAcad] = useState(null);      // {board, degree, stream}
  const [counts, setCounts] = useState(null);  // {students, with_email}
  useEffect(() => {
    if (!canStart || inviteOpts) return;
    api.classExamInviteOptions(code).then((o) => {
      setInviteOpts(o); setAcad(o.defaults);
      setCounts(o.students !== undefined ? { students: o.students, with_email: o.with_email } : null);
    }).catch(() => setInviteOpts({ allowed: false }));
  }, [code, canStart, inviteOpts]);
  useEffect(() => {
    if (!inviteOpts?.allowed || !acad) return;
    if (!acad.board || !acad.degree || !acad.stream) { setCounts(null); return; }
    api.classExamInviteOptions(code, acad)
      .then((o) => setCounts({ students: o.students || 0, with_email: o.with_email || 0 })).catch(() => {});
  }, [code, acad, inviteOpts?.allowed]);
  const canEmail = inviteOpts?.allowed && inviteOpts?.mail_ready;
  const sendEmails = canEmail && emailOn && acad?.board && acad?.degree && acad?.stream;

  useEffect(() => {
    if (!canStart || sets) return;
    api.classQuestionSets(code)
      .then((rows) => { setSets(rows); if (rows[0]) setPick(rows[0].id); })
      .catch((ex) => setErr(ex.message));
  }, [code, canStart, sets]);

  async function start() {
    setBusy(true); setErr("");
    onStart?.();    // pause the teacher's player
    try {
      await api.classExamStart(code, pick, sendEmails ? acad : null);
      setSets(null); setInviteOpts(null);
    } catch (ex) { setErr(ex.message); }
    setBusy(false);
  }
  async function close() {
    const waiting = (exam.submissions || []).filter((s) => !s.submitted).length;
    if (!window.confirm(`End the exam${waiting ? ` (${waiting} student${waiting === 1 ? " hasn't" : "s haven't"} submitted — their saved answers are marked)` : ""}?`)) return;
    setBusy(true); setErr("");
    try { await api.classExamClose(code); } catch (ex) { setErr(ex.message); }
    setBusy(false);
  }

  const subs = exam?.submissions || [];
  return (
    <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
      <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6 }}>📝 Exam{exam ? ` — ${exam.title}` : ""}</div>

      {exam?.status === "preparing" && <div className="spinner">Preparing the questions (the first time for this set only)…</div>}
      {exam?.status === "failed" && <div className="embed-status-error">⚠️ {exam.error}</div>}

      {exam?.status === "open" && (
        <>
          <div style={muted}>
            {exam.mcq.length} multiple-choice and {exam.descriptive.length} descriptive questions are on every student's
            screen. {subs.filter((s) => s.submitted).length} of {state.student_count} submitted.
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, margin: "8px 0" }}>
            {subs.map((s) => (
              <span key={s.student_id} style={{ fontSize: "0.8rem" }}>
                {s.submitted ? "✅" : "✏️"} {s.name} ({s.answered}/{exam.total})
              </span>
            ))}
          </div>
          <button className="btn" onClick={close} disabled={busy}>⏹ End exam and show answers</button>
          <button className="btn btn-secondary" style={{ marginLeft: 8 }} onClick={() => setShowKey((v) => !v)}>
            {showKey ? "Hide" : "Show"} answer key
          </button>
        </>
      )}

      {exam?.invite && (
        <div style={{ ...muted, marginTop: 8 }}>
          📧 {exam.invite.board} · {exam.invite.degree} · {exam.invite.stream}:{" "}
          {exam.invite.status === "sending" ? `sending… ${exam.invite.sent} of ${exam.invite.total - exam.invite.no_email} sent`
            : `link emailed to ${exam.invite.sent} student(s)`}
          {exam.invite.failed > 0 && <span style={{ color: WRONG }}> · {exam.invite.failed} failed</span>}
          {exam.invite.no_email > 0 && ` · ${exam.invite.no_email} without an email address`}
          {(exam.invite.errors || []).map((e, i) => <div key={i} style={{ color: WRONG }}>{e}</div>)}
        </div>
      )}
      {exam?.status === "grading" && <div className="spinner">Marking the answers…</div>}

      {exam?.status === "closed" && (
        <>
          <div style={{ ...muted, marginBottom: 8 }}>
            Students now see the correct answers and their marks. Marking cost {`$${Number(exam.cost_usd || 0).toFixed(4)}`} (in the class total).
          </div>
          {subs.length === 0 && <div style={muted}>Nobody answered.</div>}
          {subs.length > 0 && (
            <table style={{ width: "100%", fontSize: "0.82rem", borderCollapse: "collapse" }}>
              <thead><tr style={{ color: "#7A8FA6", textAlign: "left" }}>
                <th>Student</th><th>Score</th><th>Wrong / not answered</th><th></th>
              </tr></thead>
              <tbody>
                {[...subs].sort((a, b) => b.score - a.score).map((s) => (
                  <tr key={s.student_id} style={{ borderTop: "1px solid #1E3448" }}>
                    <td style={{ padding: "4px 0" }}>{s.name}{!s.submitted && <span style={muted}> (not submitted)</span>}</td>
                    <td><b>{s.score}</b> / {exam.total}</td>
                    <td style={{ color: WRONG }}>{wrongList(exam, s.results).join(", ") || <span style={{ color: RIGHT }}>none</span>}</td>
                    <td><button className="btn btn-secondary" style={{ padding: "1px 8px", fontSize: "0.72rem" }}
                          onClick={() => setOpenStudent(openStudent === s.student_id ? null : s.student_id)}>
                      {openStudent === s.student_id ? "Hide" : "Details"}</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {openStudent && (() => {
            const s = subs.find((x) => x.student_id === openStudent);
            return s ? <div style={{ marginTop: 10 }}><b>{s.name}</b><AnswerKey exam={exam} answers={s.answers} results={s.results} /></div> : null;
          })()}
          <button className="btn btn-secondary" style={{ marginTop: 10 }} onClick={() => setShowKey((v) => !v)}>
            {showKey ? "Hide" : "Show"} answer key
          </button>
        </>
      )}
      {showKey && exam && ["open", "closed"].includes(exam.status) && <AnswerKey exam={exam} />}

      {canStart && !ended && (
        <div style={{ marginTop: exam ? 12 : 0 }}>
          {!sets && !err && <div className="spinner">Loading saved question sets…</div>}
          {sets && sets.length === 0 && (
            <div style={muted}>
              No saved question sets for this book yet. On the Ask page, choose a chapter, click ❓ Question and
              ask — the result is saved under Saved Questions.
            </div>
          )}
          {sets && sets.length > 0 && (
            <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
              <select value={pick} onChange={(e) => setPick(e.target.value)} style={{ flex: 1, minWidth: 260 }}>
                {sets.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.same_chapter ? "★ " : ""}{r.chapter || r.question.slice(0, 60)} · {r.model_name} · {r.created_at.slice(0, 10)}
                  </option>
                ))}
              </select>
              <button className="btn" onClick={start} disabled={busy || !pick}>
                {busy ? "Starting…" : exam ? "Start another exam" : "▶ Start exam"}
              </button>
            </div>
          )}
          {sets && sets.length > 0 && inviteOpts && (
            <div style={{ ...box, marginTop: 10 }}>
              {!inviteOpts.allowed ? (
                <div style={muted}>📧 Only admins can email the exam link to students — share the student link above instead.</div>
              ) : !inviteOpts.mail_ready ? (
                <div style={muted}>📧 Email isn't set up on the server yet (SMTP_HOST, SMTP_USER, SMTP_PASSWORD and
                  FRONTEND_BASE_URL) — share the student link above instead.</div>
              ) : (
                <>
                  <div className="checkbox-row" style={{ margin: "0 0 6px" }}>
                    <input type="checkbox" id="exam-email" checked={emailOn} onChange={(e) => setEmailOn(e.target.checked)} />
                    <label htmlFor="exam-email" style={{ margin: 0 }}>📧 Email the exam link to the students of</label>
                  </div>
                  {emailOn && acad && (
                    <>
                      <AcademicRow required board={acad.board} degree={acad.degree} stream={acad.stream}
                                   onBoard={(v) => setAcad((a) => ({ ...a, board: v }))}
                                   onDegree={(v) => setAcad((a) => ({ ...a, degree: v }))}
                                   onStream={(v) => setAcad((a) => ({ ...a, stream: v }))} />
                      <div style={{ ...muted, marginTop: 4 }}>
                        {!(acad.board && acad.degree && acad.stream) ? "Choose all three to email the students (Student menu)."
                          : counts ? `${counts.students} student(s) — ${counts.with_email} with an email address will get their own link when the exam opens.`
                          : "Counting students…"}
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          )}
          {sets && sets.length > 0 && (
            <div style={{ ...muted, marginTop: 6 }}>
              ★ = the lecture's chapter. Starting pauses the lecture. The first time a set is used, the AI turns it into
              exam questions (charged to you); descriptive answers are marked by the AI when you end the exam.
            </div>
          )}
        </div>
      )}
      {err && <div className="embed-status-error" style={{ marginTop: 8 }}>⚠️ {err}</div>}
    </div>
  );
}

// ── Student ─────────────────────────────────────────────────────────────────

export function ExamStudentPanel({ code, token, exam }) {
  const [answers, setAnswers] = useState({});
  const [note, setNote] = useState("");
  const [sending, setSending] = useState(false);
  const seeded = useRef("");
  const dirty = useRef(false);
  const mine = exam?.mine;
  const submitted = Boolean(mine?.submitted);

  // Start from what the server has (e.g. after a page reload), once per exam.
  useEffect(() => {
    const key = `${exam?.record_id}|${exam?.status === "preparing" ? "p" : "o"}`;
    if (exam && exam.status !== "preparing" && seeded.current !== key) {
      seeded.current = key;
      setAnswers(mine?.answers || {});
    }
  }, [exam, mine]);

  // Save a draft a moment after the student stops changing answers.
  useEffect(() => {
    if (!dirty.current || submitted || exam?.status !== "open") return;
    const id = setTimeout(() => {
      dirty.current = false;
      api.classExamAnswer(code, token, answers, false).catch(() => {});
    }, DRAFT_SAVE_MS);
    return () => clearTimeout(id);
  }, [answers, code, token, submitted, exam?.status]);

  if (!exam || exam.status === "failed") return null;

  function set(id, value) { dirty.current = true; setAnswers((a) => ({ ...a, [id]: value })); }

  async function submit() {
    const left = exam.total - Object.values(answers).filter((v) => v !== "" && v !== undefined).length;
    if (!window.confirm(left ? `${left} question${left === 1 ? " is" : "s are"} not answered. Submit anyway? You can't change answers afterwards.`
                             : "Submit your answers? You can't change them afterwards.")) return;
    setSending(true);
    try { await api.classExamAnswer(code, token, answers, true); dirty.current = false; setNote(""); }
    catch (ex) { setNote(`⚠️ ${ex.message}`); }
    setSending(false);
  }

  return (
    <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
      <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 6 }}>📝 Exam — {exam.title}</div>
      {exam.status === "preparing" && <div className="spinner">The teacher is preparing the exam…</div>}
      {exam.status === "grading" && <div className="spinner">The exam is over. Marking the answers…</div>}

      {exam.status === "closed" && (
        mine?.results ? (
          <>
            <div style={{ fontSize: "1rem", marginBottom: 8 }}>
              Your score: <b>{mine.score}</b> / {exam.total}
              {wrongList(exam, mine.results).length > 0 &&
                <span style={{ ...muted, color: WRONG }}> · wrong or not answered: {wrongList(exam, mine.results).join(", ")}</span>}
            </div>
            <AnswerKey exam={exam} answers={mine.answers} results={mine.results} />
          </>
        ) : (
          <>
            <div style={{ ...muted, marginBottom: 8 }}>You didn't take part in this exam. Here are the answers:</div>
            <AnswerKey exam={exam} />
          </>
        )
      )}

      {exam.status === "open" && (
        <>
          <div style={{ ...muted, marginBottom: 8 }}>
            {submitted ? "✅ Submitted — the answers are shown when the teacher ends the exam."
              : "Your answers are saved as you go. Press Submit when you're done."}
          </div>
          {exam.mcq.map((q, i) => (
            <div key={q.id} style={{ ...box, marginBottom: 8 }}>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>{i + 1}. {q.question}</div>
              {q.options.map((o, j) => (
                <label key={j} style={{ display: "flex", gap: 8, alignItems: "flex-start", fontWeight: 400, margin: "2px 0" }}>
                  <input type="radio" name={q.id} checked={answers[q.id] === j} disabled={submitted}
                         onChange={() => set(q.id, j)} style={{ width: "auto", marginTop: 3 }} />
                  <span>{letter(j)}. {o}</span>
                </label>
              ))}
            </div>
          ))}
          {exam.descriptive.map((q, i) => (
            <div key={q.id} style={{ ...box, marginBottom: 8 }}>
              <div style={{ fontWeight: 600, marginBottom: 4 }}>{exam.mcq.length + i + 1}. {q.question}</div>
              <textarea rows={4} value={answers[q.id] || ""} disabled={submitted} maxLength={3000}
                        onChange={(e) => set(q.id, e.target.value)} placeholder="Your answer…" style={{ width: "100%" }} />
            </div>
          ))}
          {!submitted && <button className="btn" onClick={submit} disabled={sending}>{sending ? "Submitting…" : "✅ Submit"}</button>}
          {note && <div style={{ ...muted, marginTop: 6 }}>{note}</div>}
        </>
      )}
    </div>
  );
}
