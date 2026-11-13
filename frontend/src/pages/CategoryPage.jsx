import { useEffect, useState } from "react";
import { api } from "../api/client";

// Masters > Category — the admin-managed list that feeds the Category
// dropdown on Add Book and Book Details.
export default function CategoryPage() {
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);
  const [name, setName] = useState("");
  const [editId, setEditId] = useState(null);
  const [editName, setEditName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  async function load() {
    try {
      setItems(await api.listCategories());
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
    if (!name.trim()) return setError("Please enter a category name.");
    if (await run(() => api.createCategory(name.trim()), `Added "${name.trim()}".`)) setName("");
  }

  async function handleRename(c) {
    if (!editName.trim()) return setError("Category name cannot be empty.");
    if (await run(() => api.renameCategory(c.id, editName.trim()), `Renamed to "${editName.trim()}".`)) setEditId(null);
  }

  async function handleDelete(c) {
    if (!window.confirm(`Delete category "${c.name}"?`)) return;
    await run(() => api.deleteCategory(c.id), `Deleted "${c.name}".`);
  }

  return (
    <div>
      <p className="section-title">Category</p>
      <div className="embed-status-warn" style={{ marginBottom: 14 }}>
        📌 Categories appear in the <b>Category</b> dropdown on Add Book and Book Details. Renaming a
        category updates every book that uses it. A category that is in use cannot be deleted.
      </div>

      {error && <div className="embed-status-error" style={{ marginBottom: 10 }}>⚠️ {error}</div>}
      {msg && <div className="embed-status-ok" style={{ marginBottom: 10 }}>✅ {msg}</div>}

      <form onSubmit={handleAdd} style={{ display: "flex", gap: 8, marginBottom: 18 }}>
        <input
          type="text" placeholder="New category, e.g. Self Help" value={name}
          onChange={(e) => setName(e.target.value)} disabled={busy} maxLength={80} style={{ flex: 1 }}
        />
        <button className="btn" type="submit" disabled={busy}>➕ Add</button>
      </form>

      {loading ? (
        <div className="spinner">Loading…</div>
      ) : items.length === 0 ? (
        <div style={{ color: "#7A8FA6" }}>No categories yet.</div>
      ) : (
        items.map((c) => (
          <div key={c.id} style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}>
            {editId === c.id ? (
              <>
                <input
                  type="text" value={editName} autoFocus maxLength={80}
                  onChange={(e) => setEditName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleRename(c)}
                  disabled={busy} style={{ flex: 1 }}
                />
                <button className="btn" onClick={() => handleRename(c)} disabled={busy}>💾 Save</button>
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
                  onClick={() => { setEditId(c.id); setEditName(c.name); setError(""); setMsg(""); }}>
                  ✏️ Rename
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
        ))
      )}
    </div>
  );
}
