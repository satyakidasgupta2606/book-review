import { useEffect, useState } from "react";
import { api, pollJob } from "../api/client";

// 🖨️ Read pages — Add Book only. Checks the picked PDF's pages for free, says how many need
// reading and roughly what that costs, then reads them with the chosen Read Pages model before
// the book is added. Adding the same file then embeds the read pages (core/page_reader.py).

/** Read Pages models from Masters: [{model_id, display_name, reasoning, levels: [level names]}].
 *  levels come from Masters → Thinking Levels, and only for models marked "Reasoning Model: Yes". */
export function useReadPagesModels() {
  const [models, setModels] = useState(null);
  useEffect(() => {
    Promise.all([api.getPricing(), api.listThinkingLevels().catch(() => ({ models: [] }))])
      .then(([all, th]) => {
        const levels = Object.fromEntries((th.models || []).map((m) => [m.model_id, m.levels || []]));
        setModels(all.filter((m) => m.model_type === "read_pages").map((m) => ({
          ...m,
          levels: m.reasoning === true
            ? [...(levels[m.model_id] || [])].sort((a, b) => (a.order ?? 0) - (b.order ?? 0)).map((l) => l.name)
            : [],
        })));
      })
      .catch(() => setModels([]));
  }, []);
  return models;
}

async function downloadCleaned(fileName) {
  const blob = await api.downloadCleanedPdf(fileName);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName.replace(/\.pdf$/i, "") + "_cleaned.pdf";
  a.click();
  URL.revokeObjectURL(url);
}

/** The 🖨️ Read pages button, for the file input's row. */
export function ReadPagesButton({ file, modelId, reading, onClick }) {
  const isPdf = !!file && file.name.toLowerCase().endsWith(".pdf");
  const title = !file ? "Choose a PDF first"
    : !isPdf ? "Only PDFs are read — a Word file already holds real text"
    : !modelId ? "Choose a model in “Read pages with” first"
    : "Check every page for free, then read the scanned, handwritten or garbled ones";
  return (
    <button type="button" className="btn btn-secondary" onClick={onClick}
            disabled={!isPdf || !modelId || reading} title={title}>
      {reading ? "⏳ Reading…" : "🖨️ Read pages"}
    </button>
  );
}

/**
 * State and results of reading the picked file. `run(confirm)`: confirm=false checks and
 * estimates (free); confirm=true reads the pages (charged).
 */
export function useReadPages(file, modelId, thinking = "") {
  const [job, setJob] = useState(null);
  const [estimate, setEstimate] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);

  useEffect(() => {          // a new file or model starts over
    setEstimate(null); setResult(null); setError(""); setJob(null);
  }, [file, modelId, thinking]);

  async function run(confirm) {
    setError(""); setResult(null);
    if (!confirm) setEstimate(null);
    setBusy(true);
    try {
      const started = await api.readPagesPreupload(file, modelId, confirm, thinking);
      const finished = await pollJob(started.id, setJob);
      setJob(null);
      if (finished.status === "error") return setError(finished.error);
      const r = finished.result || {};
      if (r.status === "estimate") return setEstimate(r);
      setEstimate(null);
      setResult(r);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setBusy(false);
    }
  }
  return { job, estimate, busy, error, result, run, cancel: () => setEstimate(null) };
}

/** Progress, estimate (with its confirm), result and errors, shown under the file row. */
export function ReadPagesStatus({ file, rp }) {
  const { job, estimate, busy, error, result, run, cancel } = rp;
  const p = job?.progress || {};
  const failed = Object.keys(result?.pages_failed || {});
  return (
    <>
      {job?.status === "running" && (
        <div className="embed-status-warn" style={{ marginTop: 10 }}>
          ⏳ 🖨️ {p.label || "Checking pages"}{p.total ? ` (${p.done}/${p.total})` : ""}
        </div>
      )}

      {estimate && (
        <div className="embed-status-warn" style={{ marginTop: 10, fontSize: "0.82rem" }}>
          <b>{estimate.pages_marked}</b> of {estimate.page_count} pages need reading
          {estimate.to_read < estimate.pages_marked ? ` (${estimate.pages_marked - estimate.to_read} already read)` : ""}.
          Reading <b>{estimate.to_read}</b> with {estimate.model} costs about <b>${estimate.cost_usd.toFixed(4)}</b>
          {" "}(charged per page at the real token count).
          <ul style={{ margin: "6px 0 0", paddingLeft: 18, maxHeight: 120, overflowY: "auto" }}>
            {estimate.needs.slice(0, 50).map((n) => <li key={n.page}>Page {n.page}: {n.reason}</li>)}
            {estimate.needs.length > 50 && <li>…and {estimate.needs.length - 50} more</li>}
          </ul>
          <div style={{ display: "flex", gap: 10, marginTop: 8 }}>
            <button type="button" className="btn" onClick={() => run(true)} disabled={busy}>
              {busy ? "Reading…" : `Read ${estimate.to_read} page(s)`}
            </button>
            <button type="button" className="btn btn-secondary" onClick={cancel} disabled={busy}>Cancel</button>
          </div>
        </div>
      )}

      {result && (
        <div className="embed-status-ok" style={{ marginTop: 10, fontSize: "0.82rem" }}>
          {result.status === "not_required"
            ? "✅ No page needs reading — cleaning not required, and nothing was charged."
            : <>✅ {result.pages_cleaned?.length ?? 0} of {result.pages_marked} page(s) read
                {result.characters != null ? ` · ${result.characters.toLocaleString()} characters` : ""}.
                {failed.length > 0 && ` Page ${failed.join(", ")} couldn't be read; click 🖨️ Read pages again to retry them.`}
                {" "}Click ⚡ Add &amp; Embed Book to embed the cleaned text.</>}
          {result.cleaned_pdf && (
            <div style={{ marginTop: 6 }}>
              <button type="button" className="btn btn-secondary"
                      onClick={() => downloadCleaned(file.name).catch(() => {})}>⬇️ Cleaned PDF</button>
            </div>
          )}
        </div>
      )}

      {error && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {error}</div>}
    </>
  );
}
