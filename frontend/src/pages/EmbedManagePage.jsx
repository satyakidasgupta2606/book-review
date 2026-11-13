import { useEffect, useState } from "react";
import { api, pollJob } from "../api/client";

export default function EmbedManagePage() {
  const [books, setBooks] = useState([]);
  const [loading, setLoading] = useState(true);
  const [job, setJob] = useState(null);
  const [running, setRunning] = useState(false);

  useEffect(() => {
    refresh();
  }, []);

  async function refresh() {
    setLoading(true);
    try {
      setBooks(await api.listBooks());
    } finally {
      setLoading(false);
    }
  }

  async function startEmbed(force) {
    setRunning(true);
    setJob(null);
    try {
      const started = await api.startEmbed(force, null); // null = all pending, or all (forced)
      const finished = await pollJob(started.id, setJob);
      setJob(finished);
      await refresh();
    } catch (ex) {
      setJob({ status: "error", error: ex.message });
    } finally {
      setRunning(false);
    }
  }

  const nTotal = books.length;
  const nEmbedded = books.filter((b) => b.is_embedded).length;
  const nPending = nTotal - nEmbedded;
  const results = job?.result?.results || [];

  return (
    <div>
      <p className="section-title">Embed Book Review PDFs</p>

      {loading ? (
        <div className="spinner">Loading…</div>
      ) : nTotal === 0 ? (
        <div className="embed-status-warn">⚠️ No PDF files found. Upload some via the sidebar.</div>
      ) : (
        <>
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 12, margin: "12px 0" }}>
            <Metric label="Total PDFs" value={nTotal} />
            <Metric label="Embedded" value={nEmbedded} />
            <Metric label="Pending" value={nPending} />
          </div>

          <div className="md-divider" />

          <div style={{ display: "flex", gap: 10 }}>
            <button className="btn" onClick={() => startEmbed(false)} disabled={running || nPending === 0}>
              ⚡ Embed New PDFs
            </button>
            <button className="btn btn-secondary" onClick={() => startEmbed(true)} disabled={running}>
              🔄 Re-embed All PDFs
            </button>
          </div>

          {job?.status === "running" && (
            <div className="embed-status-warn" style={{ marginTop: 10 }}>
              ⏳ Embedding <b>{job.progress?.current_file}</b>
              {job.progress?.chunk_total ? ` — chunk ${job.progress.chunk_done}/${job.progress.chunk_total}` : ""}
              {job.progress?.file_total ? ` (file ${job.progress.file_index}/${job.progress.file_total})` : ""}
            </div>
          )}

          {job?.status === "error" && <div className="embed-status-error" style={{ marginTop: 10 }}>❌ {job.error}</div>}

          {results.map((r, i) => (
            <div key={i} className={`embed-status-${r.status === "ok" ? "ok" : r.status === "skipped" ? "warn" : "error"}`}>
              {r.status === "ok" ? "✅" : r.status === "skipped" ? "⏭️" : "❌"} <b>{r.file}</b> — {r.msg}
              <br />
              <span style={{ fontSize: 10, color: "#7A8FA6" }}>
                {r.title ? `Title: ${r.title} · Author: ${r.author || "Unknown"} · Date: ${r.date}` : ""}
              </span>
            </div>
          ))}

          <div className="md-divider" />
          <p className="section-title">Indexed Reviews</p>

          {books.map((b) => (
            <div className="book-card" key={b.file_name}>
              <div className="book-card-top">
                <div className="result-header" style={{ margin: 0 }}>{b.title || "Not yet embedded"}</div>
                <span className={`status-badge ${b.is_embedded ? "status-badge-indexed" : "status-badge-pending"}`}>
                  {b.is_embedded ? "● Indexed" : "○ Pending"}
                </span>
              </div>
              <div className="result-date">
                ✍️ {b.author || "—"} &nbsp;·&nbsp; 📅 {b.date || "—"} &nbsp;·&nbsp; 📄 {b.file_name}
                {b.embedded_at ? <> &nbsp;·&nbsp; 🧩 {b.chunk_count} chunks &nbsp;·&nbsp; 🕐 {b.embedded_at.slice(0, 19).replace("T", " ")} UTC</> : null}
              </div>
            </div>
          ))}
        </>
      )}
    </div>
  );
}

function Metric({ label, value }) {
  return (
    <div style={{ background: "#0A1520", border: "1px solid #1E3448", borderRadius: 10, padding: "10px 14px", textAlign: "center" }}>
      <div style={{ fontSize: 11, color: "#7A8FA6" }}>{label}</div>
      <div style={{ fontSize: 20, fontWeight: 700, color: "#F0EAD6" }}>{value}</div>
    </div>
  );
}
