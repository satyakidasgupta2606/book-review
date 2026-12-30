import { useEffect, useRef, useState } from "react";
import { api, pollJob } from "../api/client";
import { AcademicRow, SubjectSelect } from "../components/StreamSubjectPicker";

const PAGE_SIZE = 50;
const SUGGESTION_LIMIT = 25;
const DEBOUNCE_MS = 250;

export default function BookDetailsPage({ onBooksChanged }) {
  const [query, setQuery] = useState("");
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(null);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [suggestions, setSuggestions] = useState([]);
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const [suggestionsLoading, setSuggestionsLoading] = useState(false);
  const searchBoxRef = useRef(null);
  const debounceRef = useRef(null);

  const [loadingMore, setLoadingMore] = useState(false);
  const sentinelRef = useRef(null);
  // The query the CURRENTLY DISPLAYED list was fetched with — kept
  // separate from the search box's live `query` state, since the user
  // could be mid-typing a new search while infinite-scroll is still
  // paginating through the PREVIOUS result set. Using the search box's
  // query directly here would load more pages of results the user
  // hasn't actually asked to see yet.
  const [listQuery, setListQuery] = useState("");

  const [expandedFile, setExpandedFile] = useState(null);
  const [editTitle, setEditTitle] = useState("");
  const [editAuthor, setEditAuthor] = useState("");
  const [editDate, setEditDate] = useState("");
  const [editComment, setEditComment] = useState("");
  const [editCategory, setEditCategory] = useState("");   // the Subject
  const [editBoard, setEditBoard] = useState("");
  const [editDegree, setEditDegree] = useState("");
  const [editStream, setEditStream] = useState("");
  const [editChapters, setEditChapters] = useState([""]);
  const [chapterError, setChapterError] = useState(null);
  const [reembedding, setReembedding] = useState(false);
  const [reembedJob, setReembedJob] = useState(null);
  const [rowBusy, setRowBusy] = useState(false);
  const [embedJob, setEmbedJob] = useState(null);
  const [embedding, setEmbedding] = useState(false);
  const [rowError, setRowError] = useState("");
  const [rowMessage, setRowMessage] = useState("");

  // "Show All" and pressing Enter to search both start a FRESH list —
  // replaces whatever's currently shown. Infinite-scroll loading (below)
  // appends instead, for the "scroll near the bottom, more appears"
  // behavior, distinct from this reset behavior.
  async function runSearch(q, targetPage = 1) {
    setLoading(true);
    setError("");
    try {
      const res = await api.searchBooks(q, targetPage, PAGE_SIZE);
      setItems(res.items);
      setTotal(res.total);
      setPage(res.page);
      setTotalPages(res.total_pages);
      setListQuery(q);
      setExpandedFile(null);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  function handleShowAll() {
    setQuery("");
    setSuggestionsOpen(false);
    runSearch("", 1);
  }

  // Infinite-scroll continuation — APPENDS the next 50 to whatever's
  // already shown, unlike runSearch above which replaces the list
  // outright. Uses listQuery (what the visible list was actually fetched
  // with), not the search box's live query, so mid-typing a new search
  // can't accidentally trigger loading more pages of the OLD result set.
  async function loadMoreBooks() {
    if (loadingMore || loading || page >= totalPages) return;
    setLoadingMore(true);
    try {
      const res = await api.searchBooks(listQuery, page + 1, PAGE_SIZE);
      setItems((prev) => [...prev, ...res.items]);
      setPage(res.page);
      setTotalPages(res.total_pages);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoadingMore(false);
    }
  }

  // Fires loadMoreBooks once the sentinel div at the bottom of the list
  // scrolls near into view — the standard, efficient way to do infinite
  // scroll (no manual scroll-position math, no polling). rootMargin
  // triggers the load a bit BEFORE the sentinel is actually on screen,
  // so the next batch is ready by the time the user actually reaches the
  // bottom, not after.

  useEffect(() => {
    if (!sentinelRef.current) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0].isIntersecting) loadMoreBooks();
      },
      { rootMargin: "300px" }
    );
    observer.observe(sentinelRef.current);
    return () => observer.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, totalPages, loadingMore, loading, listQuery]);

  // Debounced live suggestions as the user types — fires a lightweight
  // search a short pause after typing stops, not on every keystroke, to
  // avoid spamming the backend while someone is still mid-word.
  useEffect(() => {
    if (debounceRef.current) clearTimeout(debounceRef.current);
    if (!query.trim()) {
      setSuggestions([]);
      setSuggestionsLoading(false);
      return;
    }
    setSuggestionsLoading(true);
    debounceRef.current = setTimeout(async () => {
      try {
        const res = await api.searchBooks(query, 1, SUGGESTION_LIMIT);
        setSuggestions(res.items);
        setSuggestionsOpen(true);
      } catch {
        setSuggestions([]);
      } finally {
        setSuggestionsLoading(false);
      }
    }, DEBOUNCE_MS);
    return () => clearTimeout(debounceRef.current);
  }, [query]);

  // Closes the suggestions dropdown on an outside click — matches the
  // same pattern BookPicker already uses for its own dropdown.
  useEffect(() => {
    function handleClickOutside(e) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target)) {
        setSuggestionsOpen(false);
      }
    }
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, []);

  function selectSuggestion(book) {
    // Jumps straight to the picked book's expanded details — shows it as
    // the only item in the results area, regardless of which page it
    // would otherwise have been on, so the user never has to hunt through
    // pagination for the thing they just searched for.
    setItems([book]);
    setTotal(1);
    setPage(1);
    setTotalPages(1);
    setQuery("");
    setSuggestions([]);
    setSuggestionsOpen(false);
    toggleExpand(book);
  }

  function clearQuery() {
    setQuery("");
    setSuggestions([]);
    setSuggestionsOpen(false);
  }

  function handleSearch() {
    setSuggestionsOpen(false);
    runSearch(query, 1);
  }

  function toggleExpand(book) {
    setRowError("");
    setRowMessage("");
    setEmbedJob(null);
    setChapterError(null);
    setReembedJob(null);
    if (expandedFile === book.file_name) {
      setExpandedFile(null);
      return;
    }
    setExpandedFile(book.file_name);
    setEditTitle(book.title || "");
    setEditAuthor(book.author || "");
    setEditDate(book.date || "");
    setEditComment(book.comment || "");
    setEditCategory(book.category || "");
    setEditBoard(book.board || "");
    setEditDegree(book.degree || "");
    setEditStream(book.stream || "");
    // book.chapters is [{name, start_pos}, ...] (see save_chapters) —
    // only the names are editable here; start_pos gets recomputed fresh
    // against the actual text every time chapters are re-validated.
    setEditChapters(book.chapters?.length ? book.chapters.map((c) => c.name) : [""]);
  }

  async function handleSave(fileName) {
    setRowError("");
    setRowMessage("");
    if (!editTitle.trim()) return setRowError("Title cannot be empty.");
    if (!editAuthor.trim()) return setRowError("Author cannot be empty.");
    if (!editDate.trim()) return setRowError("Date cannot be empty.");

    setRowBusy(true);
    try {
      const updated = await api.updateBook(fileName, editTitle.trim(), editAuthor.trim(), editDate.trim(), editComment.trim(), editCategory,
        { board: editBoard, degree: editDegree, stream: editStream });
      setItems((prev) => prev.map((b) => (b.file_name === fileName ? { ...b, ...updated } : b)));
      setRowMessage("Saved.");
      onBooksChanged?.();
    } catch (ex) {
      setRowError(ex.message);
    } finally {
      setRowBusy(false);
    }
  }

  function updateChapterRow(index, value) {
    setEditChapters((prev) => prev.map((c, i) => (i === index ? value : c)));
  }

  function addChapterRow() {
    setEditChapters((prev) => [...prev, ""]);
  }

  function removeChapterRow(index) {
    setEditChapters((prev) => (prev.length === 1 ? [""] : prev.filter((_, i) => i !== index)));
  }

  async function handleSaveChaptersAndReembed(fileName) {
    setChapterError(null);
    setRowError("");
    setRowMessage("");
    setReembedJob(null);
    const chapterNames = editChapters.map((c) => c.trim()).filter(Boolean);

    setReembedding(true);
    try {
      const started = await api.updateChapters(fileName, chapterNames);
      const finished = await pollJob(started.id, setReembedJob);
      setReembedJob(finished);
      if (finished.status === "done") {
        // Re-fetch this book's fresh details (chapters, chunk_count, etc.)
        // rather than trying to patch fields locally — a full re-embed can
        // change more than just the chapters array (chunk_count, embedded_at).
        // search_books only matches against title/author, NOT file_name —
        // so this fetches everything and filters by file_name client-side,
        // rather than searching by file_name directly (which would silently
        // match nothing).
        const res = await api.searchBooks("", 1, 200);
        const refreshed = res.items.find((b) => b.file_name === fileName);
        if (refreshed) {
          setItems((prev) => prev.map((b) => (b.file_name === fileName ? refreshed : b)));
        }
        onBooksChanged?.();
      }
    } catch (ex) {
      if (ex.detail?.chapter_name) {
        setChapterError(ex.detail);
      } else {
        setRowError(ex.message);
      }
    } finally {
      setReembedding(false);
    }
  }

  async function handleDelete(fileName) {
    if (!window.confirm(`Delete "${fileName}"? This removes the book and its search index permanently.`)) {
      return;
    }
    setRowBusy(true);
    setRowError("");
    try {
      await api.deleteBook(fileName);
      setItems((prev) => prev.filter((b) => b.file_name !== fileName));
      setTotal((t) => (t !== null ? t - 1 : t));
      setExpandedFile(null);
      onBooksChanged?.();
    } catch (ex) {
      setRowError(ex.message);
    } finally {
      setRowBusy(false);
    }
  }

  async function handleEmbedNow(fileName) {
    // For a book whose title/author/date/comment/chapters were already
    // saved (see /books/add's upfront save) but whose embed never
    // completed — e.g. it failed partway through on a large book hitting
    // sustained rate limits. embed_pdf's title/author/date resolution
    // now correctly falls back to this already-saved metadata rather
    // than generic filename-derived defaults, and per-chunk checkpointing
    // means this genuinely resumes rather than starting over from chunk 0.
    setRowError("");
    setEmbedJob(null);
    setEmbedding(true);
    try {
      const started = await api.startEmbed(false, [fileName]);
      const finished = await pollJob(started.id, setEmbedJob);
      setEmbedJob(finished);
      if (finished.status === "done") {
        onBooksChanged?.();
        await runSearch(query, page);
      }
    } catch (ex) {
      setRowError(ex.message);
    } finally {
      setEmbedding(false);
    }
  }

  return (
    <div>
      <p className="section-title">Book Details</p>

      <div style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
        <div ref={searchBoxRef} style={{ position: "relative", flex: 1 }}>
          <div style={{ display: "flex", alignItems: "center", position: "relative" }}>
            <input
            type="text"
            placeholder="Search by title or author…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onFocus={() => query.trim() && setSuggestionsOpen(true)}
            onKeyDown={(e) => e.key === "Enter" && handleSearch()}
            style={{ flex: 1, paddingRight: 32 }}
          />
          {query && (
            <button
              type="button"
              onClick={clearQuery}
              aria-label="Clear search"
              style={{
                position: "absolute", right: 8, background: "none", border: "none",
                color: "#7A8FA6", cursor: "pointer", fontSize: "1rem", padding: 4,
              }}
            >
              ✕
            </button>
          )}
        </div>

        {suggestionsOpen && query.trim() && (
          <div
            className="book-card"
            style={{
              position: "absolute", top: "calc(100% + 4px)", left: 0, right: 0,
              zIndex: 20, padding: 0, maxHeight: 320, overflowY: "auto",
            }}
          >
            {suggestionsLoading && (
              <div style={{ padding: "10px 14px", fontSize: "0.82rem", color: "#7A8FA6" }}>Searching…</div>
            )}
            {!suggestionsLoading && suggestions.length === 0 && (
              <div style={{ padding: "10px 14px", fontSize: "0.82rem", color: "#7A8FA6" }}>
                No matching books.
              </div>
            )}
            {!suggestionsLoading && suggestions.map((b) => (
              <div
                key={b.file_name}
                onClick={() => selectSuggestion(b)}
                style={{
                  padding: "10px 14px", cursor: "pointer", fontSize: "0.85rem",
                  borderBottom: "1px solid #1E3448",
                }}
                onMouseDown={(e) => e.preventDefault()}  // keep focus on the input, avoid a blur-before-click race
              >
                <span style={{ color: "#F0EAD6" }}>{b.title || b.file_name}</span>
                {b.author && <span style={{ color: "#7A8FA6" }}> — {b.author}</span>}
              </div>
            ))}
          </div>
        )}
      </div>

        <button className="btn btn-secondary" onClick={handleShowAll} disabled={loading}>
          📖 Show All
        </button>
      </div>

      {loading && <div className="spinner" style={{ marginTop: 12 }}>Loading…</div>}
      {error && <div className="embed-status-error" style={{ marginTop: 12 }}>⚠️ {error}</div>}

      {total !== null && !loading && (
        <>
          <div style={{ fontSize: "0.82rem", color: "#7A8FA6", margin: "12px 0",
                       display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span><b style={{ color: "#F0EAD6" }}>{total}</b> record(s) found</span>
            {totalPages === 1 && total === 1 && (
              <button type="button" className="btn btn-secondary" style={{ padding: "4px 10px", fontSize: "0.75rem" }}
                      onClick={handleShowAll}>
                ← Show all books
              </button>
            )}
          </div>

          {items.length === 0 && (
            <div className="embed-status-warn">No books match your search.</div>
          )}

          {items.map((b) => {
            const isOpen = expandedFile === b.file_name;
            return (
              <div className="book-card" key={b.file_name} style={{ padding: 0, overflow: "hidden" }}>
                <div
                  onClick={() => toggleExpand(b)}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: 10,
                    padding: "10px 14px",
                    cursor: "pointer",
                    fontSize: "0.85rem",
                  }}
                >
                  <span style={{ color: "#7A8FA6", width: 12 }}>{isOpen ? "▾" : "▸"}</span>
                  <span style={{ color: "#FF6B00", fontWeight: 600 }}>📖 {b.title || b.file_name}</span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span>✍️ {b.author || "Unknown"}</span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span style={{ color: "#7A8FA6" }}>📅 {b.date || "Unknown"}</span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span style={{ color: "#7A8FA6" }}>📄 {b.file_name}</span>
                  <span style={{ color: "#4A5568" }}>|</span>
                  <span style={{ color: "#7A8FA6" }}>🧩 {b.chunk_count ?? 0} chunk(s)</span>
                </div>

                {isOpen && (
                  <div style={{ borderTop: "1px solid #1E3448", padding: "14px 16px" }}>
                    <AcademicRow board={editBoard} degree={editDegree} stream={editStream}
                                 onBoard={setEditBoard} onDegree={setEditDegree} onStream={setEditStream}
                                 disabled={rowBusy} />
                    <div style={{ height: 10 }} />
                    <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: 14 }}>
                      <div>
                        <label>Book Title</label>
                        <input
                          type="text"
                          value={editTitle}
                          onChange={(e) => setEditTitle(e.target.value)}
                          disabled={rowBusy}
                        />
                      </div>
                      <div>
                        <label>Author</label>
                        <input
                          type="text"
                          value={editAuthor}
                          onChange={(e) => setEditAuthor(e.target.value)}
                          disabled={rowBusy}
                        />
                      </div>
                      <div>
                        <label>Date</label>
                        <input
                          type="text"
                          value={editDate}
                          onChange={(e) => setEditDate(e.target.value)}
                          disabled={rowBusy}
                        />
                      </div>
                    </div>

                    <div style={{ marginTop: 14 }}>
                      <SubjectSelect stream={editStream} value={editCategory} onChange={setEditCategory}
                                     disabled={rowBusy} noneLabel="— None —" />
                    </div>

                    <div style={{ marginTop: 14 }}>
                      <label>Comment (optional)</label>
                      <textarea
                        value={editComment}
                        onChange={(e) => setEditComment(e.target.value)}
                        disabled={rowBusy}
                        rows={2}
                        placeholder="Any notes about this book — e.g. edition, source, why it was added…"
                      />
                    </div>

                    <div style={{ marginTop: 14 }}>
                      <label style={{ margin: 0 }}>Chapters</label>
                      <div style={{ fontSize: "0.72rem", color: "#7A8FA6", margin: "4px 0 8px" }}>
                        Add, edit, or remove chapters — each name must appear exactly once in this
                        book's extracted text. Saving triggers a full re-embed so chunk-to-chapter
                        tagging reflects the change, which can take a while for a large book.
                      </div>
                      {editChapters.map((name, i) => (
                        <div key={i} style={{ display: "flex", gap: 8, marginBottom: 6, alignItems: "center" }}>
                          <input
                            type="text"
                            placeholder={`e.g. Chapter ${i + 1}: Origins`}
                            value={name}
                            onChange={(e) => updateChapterRow(i, e.target.value)}
                            disabled={reembedding}
                            style={{ flex: 1 }}
                          />
                          <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => removeChapterRow(i)}
                            disabled={reembedding}
                            style={{ padding: "6px 12px", flexShrink: 0 }}
                          >
                            ✕
                          </button>
                        </div>
                      ))}
                      <div style={{ display: "flex", gap: 8 }}>
                        <button type="button" className="btn btn-secondary" onClick={addChapterRow} disabled={reembedding}>
                          + Add Chapter
                        </button>
                        <button
                          type="button"
                          className="btn"
                          onClick={() => handleSaveChaptersAndReembed(b.file_name)}
                          disabled={reembedding}
                        >
                          {reembedding ? "Working…" : "💾 Save Chapters & Re-embed"}
                        </button>
                      </div>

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

                      {reembedJob?.status === "running" && (
                        <div className="embed-status-warn" style={{ marginTop: 10 }}>
                          ⏳ Re-embedding <b>{reembedJob.progress?.current_file}</b>
                          {reembedJob.progress?.chunk_total
                            ? ` — chunk ${reembedJob.progress.chunk_done}/${reembedJob.progress.chunk_total}`
                            : ""}
                        </div>
                      )}
                      {reembedJob?.status === "done" && (
                        <div className="embed-status-ok" style={{ marginTop: 10 }}>
                          ✅ Chapters saved and book re-embedded.
                        </div>
                      )}
                      {reembedJob?.status === "error" && (
                        <div className="embed-status-error" style={{ marginTop: 10 }}>
                          ❌ {reembedJob.error}
                        </div>
                      )}
                    </div>

                    <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginTop: 12 }}>
                      File: {b.file_name} &nbsp;·&nbsp; Chunks: {b.chunk_count ?? 0} &nbsp;·&nbsp;
                      Embedded: {b.embedded_at ? b.embedded_at.slice(0, 19).replace("T", " ") + " UTC" : "—"}
                    </div>

                    {(b.board || b.degree || b.stream || b.category) && (
                      <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginTop: 6 }}>
                        {[b.board && <>🎓 <b>{b.board}</b></>, b.degree && <>Degree: <b>{b.degree}</b></>,
                          b.stream && <>Stream: <b>{b.stream}</b></>, b.category && <>🏷️ Subject: <b>{b.category}</b></>]
                          .filter(Boolean)
                          .map((part, i) => <span key={i}>{i > 0 && " · "}{part}</span>)}
                      </div>
                    )}

                    {b.comment && (
                      <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginTop: 6, fontStyle: "italic" }}>
                        💬 {b.comment}
                      </div>
                    )}

                    {b.total_paragraphs != null && (
                      <div style={{ fontSize: "0.78rem", color: "#7A8FA6", marginTop: 6 }}>
                        📄 Paragraphs extracted: <b>{b.total_paragraphs}</b>
                        &nbsp;·&nbsp; Estimated tokens/paragraph — avg <b>{b.avg_tokens_per_paragraph}</b>
                        {" · "}max <b>{b.max_tokens_in_paragraph}</b>
                        {" · "}min <b>{b.min_tokens_in_paragraph}</b>
                      </div>
                    )}

                    {rowError && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {rowError}</div>}
                    {rowMessage && <div className="embed-status-ok" style={{ marginTop: 10 }}>✅ {rowMessage}</div>}

                    <div style={{ display: "flex", gap: 10, marginTop: 14 }}>
                      <button className="btn" onClick={() => handleSave(b.file_name)} disabled={rowBusy}>
                        💾 Save Changes
                      </button>
                      {!b.is_embedded && (
                        <button
                          className="btn btn-secondary"
                          onClick={() => handleEmbedNow(b.file_name)}
                          disabled={embedding || rowBusy}
                        >
                          {embedding ? "Embedding…" : "🚀 Embed Now"}
                        </button>
                      )}
                      <button
                        className="btn btn-secondary"
                        onClick={() => handleDelete(b.file_name)}
                        disabled={rowBusy}
                        style={{ color: "#F87171" }}
                      >
                        🗑️ Delete Book
                      </button>
                    </div>

                    {!b.is_embedded && (
                      <div className="embed-status-warn" style={{ marginTop: 10, fontSize: "0.78rem" }}>
                        ⚠️ Not yet embedded — this book's title/author/date/comment/chapters are already
                        saved, but the search index was never completed (or is still in progress
                        elsewhere). Click Embed Now to build it — already-embedded chunks from a previous
                        attempt won't be redone.
                      </div>
                    )}

                    {embedJob?.status === "running" && (
                      <div className="embed-status-warn" style={{ marginTop: 10 }}>
                        ⏳ Embedding <b>{embedJob.progress?.current_file}</b>
                        {embedJob.progress?.chunk_total
                          ? ` — chunk ${embedJob.progress.chunk_done}/${embedJob.progress.chunk_total}`
                          : ""}
                      </div>
                    )}
                    {embedJob?.status === "done" && (
                      <div className="embed-status-ok" style={{ marginTop: 10 }}>
                        ✅ Embedding complete.
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}

          {/* Infinite-scroll sentinel — invisible, just a trigger point for
             the IntersectionObserver above. rootMargin fires loadMoreBooks
             a bit before this actually scrolls into view. */}
          {page < totalPages && <div ref={sentinelRef} style={{ height: 1 }} />}
          {loadingMore && (
            <div className="spinner" style={{ marginTop: 12, textAlign: "center" }}>
              Loading more…
            </div>
          )}
        </>
      )}
    </div>
  );
}
