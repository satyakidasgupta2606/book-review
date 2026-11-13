import { useEffect, useState } from "react";
import { api, pollJob } from "../api/client";
import BookPicker from "../components/BookPicker";

export default function QueryDirectPage({ selectedModel, onQueryComplete }) {
  const [books, setBooks] = useState([]);
  const [selected, setSelected] = useState([]);
  const [question, setQuestion] = useState("");
  const [job, setJob] = useState(null);
  const [lastProgress, setLastProgress] = useState(null);
  const [running, setRunning] = useState(false);
  const [validationMsg, setValidationMsg] = useState("");

  useEffect(() => {
    api.listBooks().then(setBooks).catch(() => {});
  }, []);

  // Leaving the picker's selection empty means "query every book" — same
  // fallback pattern as the RAG tab, no separate "select all" toggle needed.
  const chosenFiles = selected.length ? selected : books.map((b) => b.file_name);

  async function ask() {
    setValidationMsg("");
    if (!question.trim()) return setValidationMsg("Please enter a question first.");
    if (!chosenFiles.length) return setValidationMsg("No PDF files available yet — upload a book first.");
    setRunning(true);
    setJob(null);
    setLastProgress(null);
    try {
      const started = await api.startDirectQuery(question.trim(), chosenFiles, selectedModel);
      const finished = await pollJob(started.id, (j) => {
        setJob(j);
        if (j.status === "running" && j.progress) setLastProgress(j.progress);
      });
      setJob(finished);
    } catch (ex) {
      setJob({ status: "error", error: ex.message });
    } finally {
      setRunning(false);
      onQueryComplete?.();
    }
  }

  async function downloadPdf() {
    if (!job?.result?.plain_text) return;
    const blob = await api.exportPdf(question, job.result.plain_text, "book_review_direct_query.pdf");
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "book_review_direct_query.pdf";
    a.click();
    URL.revokeObjectURL(url);
  }

  const results = job?.result?.results || [];
  const found = results.filter((r) => !r.error && !r.skipped && r.answer);
  const skipped = results.filter((r) => r.skipped);
  const errors = results.filter((r) => r.error);

  return (
    <div>
      <p className="section-title">Query Reviews Directly (No Vector Search)</p>
      <div className="embed-status-warn">
        📌 Each PDF is sent in full to the LLM one at a time. Reviews with no relevant answer are silently skipped.
      </div>

      {books.length === 0 ? (
        <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ No PDF files found. Upload some via the sidebar.</div>
      ) : (
        <>
          <div style={{ marginTop: 10 }}>
            <BookPicker books={books} selected={selected} onChange={setSelected} />
          </div>

          <textarea
            rows={4}
            placeholder={"e.g. What did reviewers say about the character development?\nDid any reviews mention the plot twist?"}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            style={{ marginTop: 10 }}
          />
          <div style={{ marginTop: 8 }}>
            <button className="btn" onClick={ask} disabled={!chosenFiles.length || running}>
              {running ? "Querying…" : "🔍 Query All"}
            </button>
          </div>
        </>
      )}

      {validationMsg && <div className="embed-status-warn" style={{ marginTop: 6 }}>⚠️ {validationMsg}</div>}

      {job?.status === "running" && (
        <div className="embed-status-warn" style={{ marginTop: 10 }}>
          ⏳ Processing <b>{job.progress?.current_file}</b> ({job.progress?.done}/{job.progress?.total})
        </div>
      )}

      {job?.status === "error" && (
        <>
          {lastProgress && (
            <div className="embed-status-warn" style={{ marginTop: 10 }}>
              ⏳ Was processing <b>{lastProgress.current_file}</b> ({lastProgress.done}/{lastProgress.total})
            </div>
          )}
          <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {job.error}</div>
        </>
      )}

      {job?.status === "done" && (
        <>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 18 }}>
            <div>
              <p className="section-title" style={{ margin: 0 }}>Results</p>
              <div style={{ fontSize: "0.82rem", color: "#7A8FA6" }}>
                ✅ {found.length} with relevant content &nbsp;·&nbsp; ⏭️ {skipped.length} skipped &nbsp;·&nbsp; ❌ {errors.length} error(s)
              </div>
            </div>
            {found.length > 0 && <button className="btn" onClick={downloadPdf}>📄 Save as PDF</button>}
          </div>

          {results.map((r, i) => {
            if (r.error) {
              return (
                <div key={i} className="embed-status-error" style={{ marginBottom: 8 }}>
                  ❌ <b>{r.title}</b> ({r.file_name}) — {r.error}
                </div>
              );
            }
            if (r.skipped) {
              return (
                <div key={i} className="embed-status-warn" style={{ marginBottom: 8, fontSize: "0.82rem" }}>
                  ⏭️ <b>{r.title}</b> — {r.date} (no relevant content found)
                </div>
              );
            }
            return (
              <div key={i} className="result-card" style={{ marginBottom: 12 }}>
                <div className="block-title">
                  <span className="title">{r.title}</span>
                  <span style={{ fontSize: "0.78rem", color: "#7A8FA6", marginLeft: 8 }}>by {r.author}</span>
                  <span className="date">— {r.date}</span>
                </div>
                {r.answer.split("\n").map((line, j) => line.trim() ? <div className="block-text" key={j}>{line}</div> : <div key={j} style={{ height: 4 }} />)}
              </div>
            );
          })}
        </>
      )}
    </div>
  );
}
