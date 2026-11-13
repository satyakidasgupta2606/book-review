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
  const [question, setQuestion] = useState("");
  const [running, setRunning] = useState(false);
  const [validationMsg, setValidationMsg] = useState("");
  const [analysisHistory, setAnalysisHistory] = useState([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [speakingId, setSpeakingId] = useState(null);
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
    if (!chapter) setUseGoogleSearch(false);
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

    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    setSpeakingId(null);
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
      const started = await api.startRagQuery(
        q, selected, selectedModel, retrievalK, maxTokens, chapter || null, useGoogleSearch, rerankModel,
        selected.length > 1 ? effectiveMaxPassages(maxPassages, retrievalK, selected.length) : null,
        history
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

  // Keep the newest message in view.
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages]);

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

  function handleListen(id, text) {
    if (!("speechSynthesis" in window)) {
      setSaveMsg("⚠️ Voice isn't supported in this browser.");
      return;
    }
    if (speakingId === id) {
      // Clicking Listen again on the SAME item stops it
      window.speechSynthesis.cancel();
      setSpeakingId(null);
      return;
    }
    // Reads the already markdown-stripped answer text (see backend's
    // strip_markdown_syntax) — not the raw block structure, which would
    // read out numbers/punctuation from headings awkwardly.
    if (!text) return;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.onend = () => setSpeakingId(null);
    utterance.onerror = () => setSpeakingId(null);
    window.speechSynthesis.cancel();  // clear anything queued/stale first — including a DIFFERENT item's speech
    window.speechSynthesis.speak(utterance);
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
                    <div key={r.id} style={{ display: "flex", justifyContent: "space-between",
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
                        >
                          {speakingId === r.id ? "⏹️" : "🔊"}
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

      {chapter && isGeminiModel && isAdmin && (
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
      {chapter && isAdmin && useGoogleSearch && (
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
                        🔎 Searching batch {m.progress.batch}/{m.progress.total}: {(m.progress.books || []).join(", ")}
                      </div>
                    )}
                  </div>
                )}

                {m.status === "error" && (
                  <>
                    {m.lastProgress && (
                      <div className="embed-status-warn">
                        🔎 Was searching batch {m.lastProgress.batch}/{m.lastProgress.total}: {(m.lastProgress.books || []).join(", ")}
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
                          Batch {pr.batch}: {pr.books.join(", ")}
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
                    {r.pulled_count} passages retrieved, {(r.passages || []).length} sent to the AI.
                    Similarity = distance (lower is closer){r.rerank_used && r.rerank_used !== "none"
                      ? `; Rank score = ${r.rerank_label} (0–1, higher is better).` : "."}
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
                          {" "}· Similarity {ps.similarity_score}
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
