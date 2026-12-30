import { useEffect, useState } from "react";
import { api } from "../api/client";

// Masters > Board/University, Stream, Degree — admin-managed lists of names.
// kind is the list's key in config.LIST_MASTERS ("boards", "streams", "degrees").
export default function ListMasterPage({ kind, title, placeholder }) {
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
      setItems(await api.listMaster(kind));
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    setItems([]); setLoading(true); setName(""); setEditId(null); setError(""); setMsg("");
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind]);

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
    if (!name.trim()) return setError(`Please enter a ${title} name.`);
    if (await run(() => api.createMasterItem(kind, name.trim()), `Added "${name.trim()}".`)) setName("");
  }

  async function handleRename(item) {
    if (!editName.trim()) return setError(`${title} name cannot be empty.`);
    if (await run(() => api.renameMasterItem(kind, item.id, editName.trim()), `Renamed to "${editName.trim()}".`)) {
      setEditId(null);
    }
  }

  async function handleDelete(item) {
    if (!window.confirm(`Delete ${title} "${item.name}"?`)) return;
    await run(() => api.deleteMasterItem(kind, item.id), `Deleted "${item.name}".`);
  }

  return (
    <div>
      <p className="section-title">{title}</p>

      {error && <div className="embed-status-error" style={{ marginBottom: 10 }}>⚠️ {error}</div>}
      {msg && <div className="embed-status-ok" style={{ marginBottom: 10 }}>✅ {msg}</div>}

      <form onSubmit={handleAdd} style={{ display: "flex", gap: 8, marginBottom: 18 }}>
        <input
          type="text" placeholder={placeholder} value={name} aria-label={`New ${title}`}
          onChange={(e) => setName(e.target.value)} disabled={busy} maxLength={80} style={{ flex: 1 }}
        />
        <button className="btn" type="submit" disabled={busy}>➕ Add</button>
      </form>

      {loading ? (
        <div className="spinner">Loading…</div>
      ) : items.length === 0 ? (
        <div style={{ color: "#7A8FA6" }}>No {title} entries yet.</div>
      ) : (
        items.map((item) => (
          <div key={item.id} style={{ display: "flex", gap: 8, alignItems: "center", marginBottom: 8 }}>
            {editId === item.id ? (
              <>
                <input
                  type="text" value={editName} autoFocus maxLength={80} aria-label={`Rename ${item.name}`}
                  onChange={(e) => setEditName(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && handleRename(item)}
                  disabled={busy} style={{ flex: 1 }}
                />
                <button className="btn" onClick={() => handleRename(item)} disabled={busy}>💾 Save</button>
                <button className="btn btn-secondary" onClick={() => setEditId(null)} disabled={busy}>Cancel</button>
              </>
            ) : (
              <>
                <div style={{ flex: 1 }}>{item.name}</div>
                <button className="btn btn-secondary" disabled={busy}
                  onClick={() => { setEditId(item.id); setEditName(item.name); setError(""); setMsg(""); }}>
                  ✏️ Rename
                </button>
                <button className="btn btn-secondary" disabled={busy} style={{ color: "#F87171" }}
                  onClick={() => handleDelete(item)}>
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
