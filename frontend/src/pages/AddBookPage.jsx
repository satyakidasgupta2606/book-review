import { useEffect, useRef, useState } from "react";
import { api, pollJob } from "../api/client";

export default function AddBookPage({ onBooksChanged }) {
  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  const [date, setDate] = useState("");
  const [comment, setComment] = useState("");
  const [category, setCategory] = useState("");
  const [categories, setCategories] = useState([]);
  const [chapters, setChapters] = useState([""]);
  const [chapterError, setChapterError] = useState(null);  // {message, chapter_name, occurrences} | null
  const [file, setFile] = useState(null);
  const [forceReembed, setForceReembed] = useState(false);
  const [chunkMode, setChunkMode] = useState("fixed");
  const [chunkSize, setChunkSize] = useState(800);
  const [chunkOverlap, setChunkOverlap] = useState(Math.round(800 / 6));
  // Whether the admin has directly touched the Overlap slider — until they
  // do, it should keep tracking "1/6th of chunk size" as Chunk Size moves,
  // not just clamp downward when it would exceed the 50% ceiling. Once
  // they've manually set a specific value, moving Chunk Size again should
  // respect that choice (clamp only), not silently override it.
  const [overlapManuallySet, setOverlapManuallySet] = useState(false);
  const [docxPreviewStats, setDocxPreviewStats] = useState(null);
  const [docxPreviewLoading, setDocxPreviewLoading] = useState(false);
  const [docxPreviewError, setDocxPreviewError] = useState("");
  const [job, setJob] = useState(null);
  const [running, setRunning] = useState(false);
  const [validationMsg, setValidationMsg] = useState("");
  const fileInputRef = useRef(null);

  useEffect(() => {
    api.listCategories().then(setCategories).catch(() => {});
  }, []);

  async function handleFileChange(e) {
    const picked = e.target.files?.[0] || null;
    setFile(picked);
    setDocxPreviewStats(null);
    setDocxPreviewError("");
    if (!picked || !picked.name.toLowerCase().endsWith(".docx")) return;
    setDocxPreviewLoading(true);
    try {
      setDocxPreviewStats(await api.analyzeDocxPreupload(picked));
    } catch (ex) {
      setDocxPreviewError(ex.message);
    } finally {
      setDocxPreviewLoading(false);
    }
  }

  function updateChapterRow(index, value) {
    setChapters((prev) => prev.map((c, i) => (i === index ? value : c)));
  }

  function addChapterRow() {
    setChapters((prev) => [...prev, ""]);
  }

  function removeChapterRow(index) {
    setChapters((prev) => (prev.length === 1 ? [""] : prev.filter((_, i) => i !== index)));
  }

  function handleChunkSizeChange(newSize) {
    setChunkSize(newSize);
    const maxOverlap = Math.floor(newSize * 0.5);
    if (overlapManuallySet) {
      // Respect their explicit choice — only clamp if it's now invalid,
      // never silently recalculate it back to the 1/6th suggestion.
      setChunkOverlap((prev) => Math.min(prev, maxOverlap));
    } else {
      // Still on the default — keep it genuinely at 1/6th of the CURRENT
      // chunk size, not frozen at whatever it was calculated from originally.
      setChunkOverlap(Math.min(Math.round(newSize / 6), maxOverlap));
    }
  }

  function handleChunkOverlapChange(newOverlap) {
    setOverlapManuallySet(true);
    setChunkOverlap(newOverlap);
  }

  function resetForm() {
    setTitle("");
    setAuthor("");
    setDate("");
    setComment("");
    setCategory("");
    setChapters([""]);
    setChapterError(null);
    setFile(null);
    setDocxPreviewStats(null);
    setDocxPreviewError("");
    setChunkMode("fixed");
    setOverlapManuallySet(false);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setValidationMsg("");
    setChapterError(null);
    if (!title.trim()) return setValidationMsg("Please enter the book title.");
    if (!author.trim()) return setValidationMsg("Please enter the author's name.");
    if (!date.trim()) return setValidationMsg("Please enter the review date.");
    if (!file) return setValidationMsg("Please choose a PDF or DOCX to upload.");

    const chapterNames = chapters.map((c) => c.trim()).filter(Boolean);

    setRunning(true);
    setJob(null);
    try {
      const started = await api.addBook(
        file, title.trim(), author.trim(), date.trim(), forceReembed,
        chunkSize, chunkOverlap, chunkMode, comment.trim(), chapterNames, category
      );
      const finished = await pollJob(started.id, setJob);
      setJob(finished);
      if (finished.status === "done") {
        resetForm();
        onBooksChanged?.();
      }
    } catch (ex) {
      // A chapter-resolution failure (missing or ambiguous name) comes
      // back as structured detail (see client.js) — shown inline next to
      // the chapter fields, not just as a generic job error, so it's
      // clear which chapter name needs fixing.
      if (ex.detail?.chapter_name) {
        setChapterError(ex.detail);
      } else {
        setJob({ status: "error", error: ex.message });
      }
    } finally {
      setRunning(false);
    }
  }

  const result = job?.result?.results?.[0];

  return (
    <div>
      <p className="section-title">Add a Book Review</p>

      <form onSubmit={handleSubmit}>
        <label>Book Title</label>
        <input
          type="text"
          placeholder="e.g. The Midnight Library"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          disabled={running}
        />

        <div style={{ height: 10 }} />
        <label>Author</label>
        <input
          type="text"
          placeholder="e.g. Matt Haig"
          value={author}
          onChange={(e) => setAuthor(e.target.value)}
          disabled={running}
        />

        <div style={{ height: 10 }} />
        <label>Date</label>
        <input
          type="text"
          placeholder="e.g. March 3, 2023"
          value={date}
          onChange={(e) => setDate(e.target.value)}
          disabled={running}
        />

        <div style={{ height: 10 }} />
        <label>Category (optional)</label>
        <select value={category} onChange={(e) => setCategory(e.target.value)} disabled={running}>
          <option value="">— Select —</option>
          {categories.map((c) => <option key={c.id} value={c.name}>{c.name}</option>)}
        </select>

        <div style={{ height: 10 }} />
        <label>Comment (optional)</label>
        <textarea
          placeholder="Any notes about this book — e.g. edition, source, why it was added…"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          disabled={running}
          rows={2}
        />

        <div style={{ marginTop: 14 }}>
          <label style={{ margin: 0 }}>Chapters (optional)</label>
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", margin: "4px 0 8px" }}>
            Enter each chapter's exact name as it appears in the book — the name must appear exactly once
            in the extracted text to be usable as a chapter boundary. Leave empty if you don't need
            chapter-scoped queries for this book.
          </div>
          {chapters.map((name, i) => (
            <div key={i} style={{ display: "flex", gap: 8, marginBottom: 6, alignItems: "center" }}>
              <input
                type="text"
                placeholder={`e.g. Chapter ${i + 1}: Origins`}
                value={name}
                onChange={(e) => updateChapterRow(i, e.target.value)}
                disabled={running}
                style={{ flex: 1 }}
              />
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => removeChapterRow(i)}
                disabled={running}
                style={{ padding: "6px 12px", flexShrink: 0 }}
              >
                ✕
              </button>
            </div>
          ))}
          <button type="button" className="btn btn-secondary" onClick={addChapterRow} disabled={running}>
            + Add Chapter
          </button>

          {chapterError && (
            <div className="embed-status-error" style={{ marginTop: 10, fontSize: "0.82rem" }}>
              ⚠️ {chapterError.message}
              {chapterError.occurrences?.length > 0 && (
                <div style={{ marginTop: 6 }}>
                  Found at {chapterError.occurrences.length} places:
                  {chapterError.occurrences.map((occ, i) => (
                    <div key={i} style={{ marginTop: 4, color: "#7A8FA6", fontStyle: "italic" }}>
                      …{occ.context}…
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        <div style={{ height: 10 }} />
        <label>Review PDF or DOCX</label>
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.docx"
          onChange={handleFileChange}
          disabled={running}
        />

        {docxPreviewLoading && <div className="spinner" style={{ marginTop: 10 }}>Analyzing DOCX…</div>}
        {docxPreviewError && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {docxPreviewError}</div>}
        {docxPreviewStats && !docxPreviewLoading && (
          <div className="embed-status-ok" style={{ marginTop: 10, fontSize: "0.82rem" }}>
            📄 <b>{docxPreviewStats.total_paragraphs}</b> paragraphs extracted from this DOCX
            <br />
            Estimated tokens per paragraph: avg <b>{docxPreviewStats.avg_tokens_per_paragraph}</b>
            {" · "}max <b>{docxPreviewStats.max_tokens_in_paragraph}</b>
            {" · "}min <b>{docxPreviewStats.min_tokens_in_paragraph}</b>
            <div style={{ fontSize: "0.68rem", color: "#7A8FA6", marginTop: 4 }}>
              Estimated (~4 characters/token), not an exact count from any specific model's tokenizer.
            </div>
          </div>
        )}

        <div style={{ marginTop: 14 }}>
          <label style={{ margin: 0 }}>Chunking Strategy</label>
          <div style={{ display: "flex", gap: 14, marginTop: 6 }}>
            {[
              { value: "fixed", label: "Fixed chunk size" },
              { value: "verse", label: "Verse Numbering" },
              { value: "paragraph", label: "One chunk per paragraph" },
            ].map((opt) => (
              <label key={opt.value} style={{ margin: 0, display: "flex", alignItems: "center", gap: 6, fontWeight: 400 }}>
                <input
                  type="radio"
                  name="chunk-mode"
                  value={opt.value}
                  checked={chunkMode === opt.value}
                  onChange={() => setChunkMode(opt.value)}
                  disabled={running}
                />
                {opt.label}
              </label>
            ))}
          </div>
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
            {chunkMode === "fixed" && "Splits into fixed-size character chunks — the Chunk Size/Overlap sliders below apply."}
            {chunkMode === "verse" && "One chunk per \"N.N.\" verse marker (e.g. \"5.125.\") — for verse-numbered texts like Manusmriti. Any oversized segment (no verse markers found for a stretch of text) is safely split further."}
            {chunkMode === "paragraph" && "One chunk per detected paragraph — falls back to one chunk per line if the PDF didn't preserve real paragraph breaks. Any oversized piece is safely split further."}
          </div>
        </div>

        {chunkMode === "fixed" && (
          <>
            <div style={{ marginTop: 14 }}>
              <label style={{ margin: 0 }}>Chunk Size (characters)</label>
              <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
                {chunkSize}
              </div>
              <input
                type="range"
                min={50}
                max={1000}
                value={chunkSize}
                onChange={(e) => handleChunkSizeChange(Number(e.target.value))}
                disabled={running}
                style={{ width: "100%", accentColor: "#FF6B00" }}
              />
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
                <span>50</span>
                <span>1000</span>
              </div>
              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
                Smaller chunks (closer to one verse/paragraph) tend to give sharper, more focused retrieval —
                but produce many more chunks to embed, taking longer and using more of your embedding quota.
              </div>
            </div>

            <div style={{ marginTop: 14 }}>
              <label style={{ margin: 0 }}>Chunk Overlap (characters)</label>
              <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
                {chunkOverlap}
              </div>
              <input
                type="range"
                min={0}
                max={Math.floor(chunkSize * 0.5)}
                value={chunkOverlap}
                onChange={(e) => handleChunkOverlapChange(Number(e.target.value))}
                disabled={running}
                style={{ width: "100%", accentColor: "#FF6B00" }}
              />
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
                <span>0</span>
                <span>{Math.floor(chunkSize * 0.5)}</span>
              </div>
              <div style={{ fontSize: "0.72rem", color: "#FBBF24", marginTop: 4 }}>
                ⚠️ Set it to 1/6th of chunk size
              </div>
            </div>
          </>
        )}

        <div className="checkbox-row">
          <input
            type="checkbox"
            id="add-force-reembed"
            checked={forceReembed}
            onChange={(e) => setForceReembed(e.target.checked)}
            disabled={running}
          />
          <label htmlFor="add-force-reembed" style={{ margin: 0 }}>
            Re-embed if a file with this name is already indexed
          </label>
        </div>

        <button className="btn" type="submit" disabled={running}>
          {running ? "Embedding…" : "⚡ Add & Embed Book"}
        </button>
      </form>

      {validationMsg && <div className="embed-status-warn" style={{ marginTop: 10 }}>⚠️ {validationMsg}</div>}

      {job?.status === "running" && (
        <div className="embed-status-warn" style={{ marginTop: 10 }}>
          ⏳ Embedding <b>{job.progress?.current_file}</b>
          {job.progress?.chunk_total ? ` — chunk ${job.progress.chunk_done}/${job.progress.chunk_total}` : ""}
        </div>
      )}

      {job?.status === "error" && (
        <div className="embed-status-error" style={{ marginTop: 10 }}>❌ {job.error}</div>
      )}

      {job?.status === "done" && result && (
        <div
          className={`embed-status-${result.status === "ok" ? "ok" : result.status === "skipped" ? "warn" : "error"}`}
          style={{ marginTop: 10 }}
        >
          {result.status === "ok" ? "✅" : result.status === "skipped" ? "⏭️" : "❌"} <b>{result.file}</b> — {result.msg}
          {result.status === "ok" && (
            <div style={{ fontSize: 11, color: "#7A8FA6", marginTop: 4 }}>
              Title: {result.title} · Author: {result.author} · Date: {result.date}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
