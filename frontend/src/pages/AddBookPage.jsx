import { useEffect, useRef, useState } from "react";
import { api, pollJob } from "../api/client";
import { AcademicRow, SubjectSelect } from "../components/StreamSubjectPicker";
import { ReadPagesButton, ReadPagesStatus, useReadPages, useReadPagesModels } from "../components/ReadPagesPanel";

export default function AddBookPage({ onBooksChanged }) {
  const [title, setTitle] = useState("");
  const [author, setAuthor] = useState("");
  const [date, setDate] = useState("");
  const [comment, setComment] = useState("");
  const [category, setCategory] = useState("");   // the Subject
  const [board, setBoard] = useState("");
  const [degree, setDegree] = useState("");
  const [stream, setStream] = useState("");
  const [chapters, setChapters] = useState([""]);
  const [chapterError, setChapterError] = useState(null);  // {message, chapter_name, occurrences} | null
  const [file, setFile] = useState(null);
  const [forceReembed, setForceReembed] = useState(false);
  const [chunkMode, setChunkMode] = useState("fixed");
  // 🖨️ Read pages: the model that reads scanned/handwritten pages of the picked PDF before it is added.
  const [readPagesModel, setReadPagesModel] = useState("");
  const [readThinking, setReadThinking] = useState("");      // "" = the default level (Low)
  const readPagesModels = useReadPagesModels();
  const readModel = (readPagesModels || []).find((m) => m.model_id === readPagesModel);
  const readPages = useReadPages(file, readPagesModel, readThinking);
  // Slider limits and default come from config.py (GET /books/chunk-settings).
  const [chunkCfg, setChunkCfg] = useState(null);
  const [chunkSize, setChunkSize] = useState(null);
  const [chunkOverlap, setChunkOverlap] = useState(null);
  // Whether the admin has directly touched the Overlap slider — until they
  // do, it should keep tracking "1/6th of chunk size" as Chunk Size moves,
  // not just clamp downward when it would exceed the 50% ceiling. Once
  // they've manually set a specific value, moving Chunk Size again should
  // respect that choice (clamp only), not silently override it.
  const [overlapManuallySet, setOverlapManuallySet] = useState(false);
  // Preview of the picked file: {characters, docx?} — characters of extracted text, plus DOCX paragraph stats.
  const [filePreview, setFilePreview] = useState(null);
  const [filePreviewLoading, setFilePreviewLoading] = useState(false);
  const [filePreviewError, setFilePreviewError] = useState("");
  const [job, setJob] = useState(null);
  const [running, setRunning] = useState(false);
  const [validationMsg, setValidationMsg] = useState("");
  const fileInputRef = useRef(null);

  useEffect(() => {
    api.bookChunkSettings().then((cfg) => {
      setChunkCfg(cfg);
      setChunkSize(cfg.default);
      setChunkOverlap(Math.round(cfg.default / 6));
    }).catch((ex) => setValidationMsg(`Couldn't load the chunk settings: ${ex.message}`));
  }, []);

  async function handleFileChange(e) {
    const picked = e.target.files?.[0] || null;
    setFile(picked);
    setFilePreview(null);
    setFilePreviewError("");
    if (!picked) return;
    setFilePreviewLoading(true);
    try {
      setFilePreview(await api.analyzeFilePreupload(picked));
    } catch (ex) {
      setFilePreviewError(ex.message);
    } finally {
      setFilePreviewLoading(false);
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
    const maxOverlap = Math.floor(newSize * chunkCfg.overlap_max_share);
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
    setBoard("");
    setDegree("");
    setStream("");
    setChapters([""]);
    setChapterError(null);
    setFile(null);
    setFilePreview(null);
    setFilePreviewError("");
    setChunkMode("fixed");
    setReadPagesModel("");
    setReadThinking("");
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
        chunkSize, chunkOverlap, chunkMode, comment.trim(), chapterNames, category,
        { board, degree, stream }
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
        <AcademicRow board={board} degree={degree} stream={stream}
                     onBoard={setBoard} onDegree={setDegree} onStream={setStream} disabled={running} />

        <div style={{ height: 10 }} />
        {/* Title, author and date in one row; they wrap onto separate lines on a narrow screen. */}
        <div style={{ display: "flex", flexWrap: "wrap", gap: 14 }}>
          <div style={{ flex: "2 1 240px", minWidth: 0 }}>
            <label>Book Title</label>
            <input
              type="text"
              placeholder="e.g. The Midnight Library"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              disabled={running}
            />
          </div>
          <div style={{ flex: "2 1 220px", minWidth: 0 }}>
            <label>Author</label>
            <input
              type="text"
              placeholder="e.g. Matt Haig"
              value={author}
              onChange={(e) => setAuthor(e.target.value)}
              disabled={running}
            />
          </div>
          <div style={{ flex: "1 1 160px", minWidth: 0 }}>
            <label>Date</label>
            <input
              type="text"
              placeholder="e.g. March 3, 2023"
              value={date}
              onChange={(e) => setDate(e.target.value)}
              disabled={running}
            />
          </div>
        </div>

        <div style={{ height: 10 }} />
        <SubjectSelect stream={stream} value={category} onChange={setCategory} disabled={running} />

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
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx"
            onChange={handleFileChange}
            disabled={running || readPages.busy}
          />
          <ReadPagesButton file={file} modelId={readPagesModel} reading={readPages.busy}
                           onClick={() => readPages.run(false)} />
        </div>
        {readPagesModels && readPagesModels.length > 0 ? (
          <div style={{ marginTop: 10 }}>
            <label style={{ margin: 0 }}>Read pages with</label>
            <div style={{ display: "grid", gridTemplateColumns: readModel?.reasoning ? "1fr 1fr" : "1fr", gap: 14 }}>
              <select value={readPagesModel} onChange={(e) => { setReadPagesModel(e.target.value); setReadThinking(""); }}
                      disabled={running || readPages.busy}>
                <option value="">— choose a model —</option>
                {readPagesModels.map((m) => (
                  <option key={m.model_id} value={m.model_id}>{m.display_name || m.model_id}</option>
                ))}
              </select>
              {readModel?.reasoning && (
                <select value={readThinking} onChange={(e) => setReadThinking(e.target.value)}
                        disabled={running || readPages.busy || readModel.levels.length === 0}
                        aria-label="Thinking for reading">
                  <option value="">{readModel.levels.length ? "Thinking: Low (default)" : "Thinking: no levels set up"}</option>
                  {readModel.levels.map((n) => <option key={n} value={n}>Thinking: {n}</option>)}
                </select>
              )}
            </div>
            {readModel?.reasoning && (
              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
                {readModel.levels.length
                  ? `How much ${readModel.display_name || readModel.model_id} reasons before writing out each page. Thinking uses the same output allowance as the page text, so more thinking leaves less room and a long page may be cut short. Low is the default.`
                  : "This is a reasoning model with no thinking levels yet: set them in Masters → Thinking Levels, or it reads with the provider's default."}
              </div>
            )}
            <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
              🖨️ Read pages checks every page of the PDF for free, then shows how many need reading and the
              cost before reading anything. Scanned or photographed pages, handwritten or stamped notes, and
              garbled or old-Hindi-font text are written out by this model, charged per page read; only those
              pages change. Then click ⚡ Add &amp; Embed Book to embed the cleaned text.
            </div>
          </div>
        ) : readPagesModels && (
          <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 6 }}>
            🖨️ Read pages needs a Read Pages model: add one in Masters → Add Model (Model Type: Read Pages).
          </div>
        )}
        <ReadPagesStatus file={file} rp={readPages} />

        {filePreviewLoading && <div className="spinner" style={{ marginTop: 10 }}>Reading the file…</div>}
        {filePreviewError && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {filePreviewError}</div>}
        {filePreview && !filePreviewLoading && (
          <div className={filePreview.characters ? "embed-status-ok" : "embed-status-error"}
               style={{ marginTop: 10, fontSize: "0.82rem" }}>
            {filePreview.characters
              ? <>📄 <b>{filePreview.characters.toLocaleString()}</b> characters of text to embed
                  {chunkMode === "fixed" && chunkSize && (
                    <> · ≈ <b>{Math.max(1, Math.ceil((filePreview.characters - chunkOverlap)
                        / Math.max(1, chunkSize - chunkOverlap))).toLocaleString()}</b> chunks at the size below</>
                  )}</>
              : "⚠️ No text could be extracted — the PDF may be scanned images. It can't be searched until it has a text layer (run OCR first)."}
            {filePreview.removed && (filePreview.removed.references > 0 || filePreview.removed.index > 0) && (
              <div style={{ fontSize: "0.72rem", color: "#7A8FA6", marginTop: 4 }}>
                Removed before embedding:
                {filePreview.removed.references > 0 && <> {filePreview.removed.citations.toLocaleString()} references
                  ({filePreview.removed.references.toLocaleString()} characters)</>}
                {filePreview.removed.references > 0 && filePreview.removed.index > 0 && " ·"}
                {filePreview.removed.index > 0 && <> the index ({filePreview.removed.index.toLocaleString()} characters)</>}
              </div>
            )}
            {filePreview.docx && (
              <>
                <br />
                <b>{filePreview.docx.total_paragraphs}</b> paragraphs · estimated tokens per paragraph:
                avg <b>{filePreview.docx.avg_tokens_per_paragraph}</b>
                {" · "}max <b>{filePreview.docx.max_tokens_in_paragraph}</b>
                {" · "}min <b>{filePreview.docx.min_tokens_in_paragraph}</b>
                <div style={{ fontSize: "0.68rem", color: "#7A8FA6", marginTop: 4 }}>
                  Estimated (~4 characters/token), not an exact count from any specific model's tokenizer.
                </div>
              </>
            )}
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

        {chunkMode === "fixed" && chunkCfg && chunkSize != null && (
          <>
            <div style={{ marginTop: 14 }}>
              <label style={{ margin: 0 }}>Chunk Size (characters)</label>
              <div style={{ textAlign: "center", color: "#FF6B00", fontWeight: 700, fontSize: "1.05rem", margin: "4px 0" }}>
                {chunkSize}
              </div>
              <input
                type="range"
                min={chunkCfg.min}
                max={chunkCfg.max}
                step={chunkCfg.step}
                value={chunkSize}
                onChange={(e) => handleChunkSizeChange(Number(e.target.value))}
                disabled={running}
                style={{ width: "100%", accentColor: "#FF6B00" }}
              />
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
                <span>{chunkCfg.min.toLocaleString()}</span>
                <span>{chunkCfg.max.toLocaleString()}</span>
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
                max={Math.floor(chunkSize * chunkCfg.overlap_max_share)}
                value={chunkOverlap}
                onChange={(e) => handleChunkOverlapChange(Number(e.target.value))}
                disabled={running}
                style={{ width: "100%", accentColor: "#FF6B00" }}
              />
              <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.62rem", color: "#4A5568" }}>
                <span>0</span>
                <span>{Math.floor(chunkSize * chunkCfg.overlap_max_share).toLocaleString()}</span>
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

        <button className="btn" type="submit" disabled={running || readPages.busy}>
          {running ? "Embedding…" : "⚡ Add & Embed Book"}
        </button>
      </form>

      {validationMsg && <div className="embed-status-warn" style={{ marginTop: 10 }}>⚠️ {validationMsg}</div>}

      {job?.status === "running" && job.progress?.stage === "read_pages" && (
        <div className="embed-status-warn" style={{ marginTop: 10 }}>
          ⏳ 🖨️ {job.progress.read_label}
        </div>
      )}
      {job?.status === "running" && job.progress?.stage !== "read_pages" && (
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
          {result.read_pages && (
            <div style={{ fontSize: 11, color: "#7A8FA6", marginTop: 4 }}>
              🖨️ {result.read_pages.message
                || (result.read_pages.status === "not_required"
                  ? "Pages checked: none needed reading."
                  : `Pages read: ${result.read_pages.pages_cleaned?.length ?? 0} of ${result.read_pages.pages_marked}`
                    + (Object.keys(result.read_pages.pages_failed || {}).length
                      ? ` (not read: page ${Object.keys(result.read_pages.pages_failed).join(", ")} — retry with 🖨️ Read pages in Book Details)`
                      : ""))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
