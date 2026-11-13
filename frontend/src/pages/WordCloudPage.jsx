import { useEffect, useState } from "react";
import { api } from "../api/client";
import BookPicker from "../components/BookPicker";

export default function WordCloudPage() {
  const [books, setBooks] = useState([]);
  const [selected, setSelected] = useState([]);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    refreshBooks();
  }, []);

  async function refreshBooks() {
    try {
      setBooks(await api.listBooks());
    } catch {
      /* book picker just stays empty */
    }
  }

  async function load(refresh, fileNames) {
    setLoading(true);
    setError("");
    try {
      setData(await api.getWordcloud(refresh, fileNames));
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }

  function handleGenerate() {
    if (selected.length === 0) {
      setError("Select at least one book first.");
      return;
    }
    load(false, selected);
  }

  function handleRegenerate() {
    if (selected.length === 0) {
      setError("Select at least one book first.");
      return;
    }
    load(true, selected);
  }

  return (
    <div>
      <p className="section-title">Word Cloud</p>
      <div className="embed-status-warn" style={{ marginBottom: 14 }}>
        📌 Select one or more books below, then Generate. Built from their combined text — common English
        words and generic review vocabulary are filtered out. Cached per selection after first generation —
        use Regenerate to refresh if you've re-embedded or edited a selected book since.
      </div>

      <label>Books</label>
      <BookPicker books={books} selected={selected} onChange={setSelected} />

      <div style={{ display: "flex", gap: 10, marginTop: 12 }}>
        <button className="btn" onClick={handleGenerate} disabled={loading}>
          🔤 Generate Word Cloud
        </button>
        <button className="btn btn-secondary" onClick={handleRegenerate} disabled={loading}>
          🔄 Regenerate
        </button>
      </div>

      {loading && <div className="spinner" style={{ marginTop: 12 }}>Building word cloud…</div>}
      {error && <div className="embed-status-error" style={{ marginTop: 12 }}>❌ {error}</div>}

      {data && !loading && (
        <>
          {data.n_total === 0 ? (
            <div className="embed-status-warn" style={{ marginTop: 12 }}>⚠️ No PDF files found.</div>
          ) : !data.image_base64 ? (
            <div className="embed-status-error" style={{ marginTop: 12 }}>
              ❌ Could not extract any usable text from the selected PDF(s) (they may be scanned/image-only).
            </div>
          ) : (
            <>
              <div className="embed-status-ok" style={{ marginTop: 12 }}>
                ✅ Built from {data.n_with_text} of {data.n_total} book review PDF(s).
              </div>
              <img
                src={`data:image/png;base64,${data.image_base64}`}
                alt="Word cloud"
                style={{ width: "100%", borderRadius: 10, marginTop: 10 }}
              />
              <a
                className="btn"
                style={{ display: "inline-block", marginTop: 10, textDecoration: "none" }}
                href={`data:image/png;base64,${data.image_base64}`}
                download="book_review_wordcloud.png"
              >
                📄 Save Word Cloud as PNG
              </a>

              {data.top_words && Object.keys(data.top_words).length > 0 && (
                <>
                  <p className="section-title" style={{ marginTop: 22 }}>Top Words</p>
                  <div>
                    {Object.entries(data.top_words).map(([word, count]) => (
                      <span className="result-source-chip" key={word}>{word} · {count}</span>
                    ))}
                  </div>
                </>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}
