import { useEffect, useState } from "react";
import { api } from "../api/client";

// Masters > Subject — the admin-managed list that feeds the Subject dropdown on Add Book and
// Book Details. Every subject belongs to a Stream (Masters > Stream). Stored as "categories".
export default function CategoryPage() {
  const [items, setItems] = useState([]);
  const [streams, setStreams] = useState([]);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [streamId, setStreamId] = useState("");
  const [editId, setEditId] = useState(null);
  const [editName, setEditName] = useState("");
  const [editStream, setEditStream] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  async function load() {
    try {
      const [subjects, streamList] = await Promise.all([api.listCategories(), api.listMaster("streams")]);
      setItems(subjects);
      setStreams(streamList);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => { load(); }, []);

  async function run(fn, okMsg) {
    setError(""); setMsg(""); setBusy(true);
    try {
      await fn();
      setMsg(okMsg);
      await load();
      return true;
    } catch (ex) {
      setError(ex.message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function handleAdd(e) {
    e.preventDefault();
    if (!streamId) return setError("Choose the subject's Stream.");
    if (!name.trim()) return setError("Please enter a subject name.");
    if (await run(() => api.createCategory(name.trim(), streamId), `Added "${name.trim()}".`)) setName("");
  }

  async function handleSave(c) {
    if (!editName.trim()) return setError("Subject name cannot be empty.");
    if (!editStream) return setError("Choose the subject's Stream.");
    if (await run(() => api.renameCategory(c.id, editName.trim(), editStream), `Saved "${editName.trim()}".`)) {
      setEditId(null);
    }
  }

  async function handleDelete(c) {
    if (!window.confirm(`Delete subject "${c.name}"?`)) return;
    await run(() => api.deleteCategory(c.id), `Deleted "${c.name}".`);
  }

  // Subjects grouped by stream, in stream order; subjects saved before streams existed come last.
  const groups = [
    ...streams.map((s) => ({ key: s.id, title: s.name, list: items.filter((c) => c.stream_id === s.id) })),
    { key: "", title: "No stream yet — click Edit to choose one", list: items.filter((c) => !streams.some((s) => s.id === c.stream_id)) },
  ].filter((g) => g.list.length > 0);

  function row(c) {
    return (
      <div key={c.id} style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8, flexWrap: "wrap" }}>
        {editId === c.id ? (
          <>
            <select value={editStream} onChange={(e) => setEditStream(e.target.value)} disabled={busy}
                    aria-label="Stream" style={{ flex: "0 1 220px" }}>
              <option value="">— choose stream —</option>
              {streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
            </select>
            <input
              type="text" value={editName} autoFocus maxLength={80} aria-label="Subject name"
              onChange={(e) => setEditName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && handleSave(c)}
              disabled={busy} style={{ flex: "1 1 220px" }}
            />
            <button className="btn" onClick={() => handleSave(c)} disabled={busy}>💾 Save</button>
            <button className="btn btn-secondary" onClick={() => setEditId(null)} disabled={busy}>Cancel</button>
          </>
        ) : (
          <>
            <div style={{ flex: 1 }}>
              {c.name}
              <span style={{ color: "#7A8FA6", fontSize: "0.78rem", marginLeft: 10 }}>
                {c.book_count} book{c.book_count === 1 ? "" : "s"}
              </span>
            </div>
            <button className="btn btn-secondary" disabled={busy}
              onClick={() => { setEditId(c.id); setEditName(c.name); setEditStream(c.stream_id || ""); setError(""); setMsg(""); }}>
              ✏️ Edit
            </button>
            <button className="btn btn-secondary" disabled={busy || c.book_count > 0}
              title={c.book_count > 0 ? "In use by books" : ""}
              style={{ color: c.book_count > 0 ? undefined : "#F87171" }}
              onClick={() => handleDelete(c)}>
              🗑️ Delete
            </button>
          </>
        )}
      </div>
    );
  }

  return (
    <div>
      <p className="section-title">Subject</p>
      <div className="embed-status-warn" style={{ marginBottom: 14 }}>
        📌 Subjects appear in the <b>Subject</b> dropdown on Add Book and Book Details, under their
        <b> Stream</b>. Every subject belongs to one stream (Masters → Stream). Renaming a subject updates
        every book that uses it. A subject that is in use cannot be deleted.
      </div>

      {error && <div className="embed-status-error" style={{ marginBottom: 10 }}>⚠️ {error}</div>}
      {msg && <div className="embed-status-ok" style={{ marginBottom: 10 }}>✅ {msg}</div>}

      {!loading && streams.length === 0 ? (
        <div className="embed-status-warn" style={{ marginBottom: 18 }}>
          Add a stream in Masters → Stream first; every subject needs one.
        </div>
      ) : (
        <form onSubmit={handleAdd} style={{ display: "flex", gap: 8, marginBottom: 18, flexWrap: "wrap" }}>
          <select value={streamId} onChange={(e) => setStreamId(e.target.value)} disabled={busy}
                  aria-label="Stream" style={{ flex: "0 1 220px" }}>
            <option value="">— choose stream —</option>
            {streams.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </select>
          <input
            type="text" placeholder="New subject, e.g. Physics" value={name} aria-label="New subject"
            onChange={(e) => setName(e.target.value)} disabled={busy} maxLength={80} style={{ flex: "1 1 220px" }}
          />
          <button className="btn" type="submit" disabled={busy}>➕ Add</button>
        </form>
      )}

      {loading ? (
        <div className="spinner">Loading…</div>
      ) : items.length === 0 ? (
        <div style={{ color: "#7A8FA6" }}>No subjects yet.</div>
      ) : (
        groups.map((g) => (
          <div key={g.key || "none"} style={{ marginBottom: 14 }}>
            <div style={{ fontSize: "0.8rem", fontWeight: 700, color: "#E8A33D", margin: "6px 0 8px" }}>{g.title}</div>
            {g.list.map(row)}
          </div>
        ))
      )}
    </div>
  );
}
