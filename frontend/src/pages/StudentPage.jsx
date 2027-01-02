// Student menu (admin-only): add a student, or find an existing one to edit or delete.
// Backend: app/routers/students.py, app/core/students.py.
import { useState } from "react";
import { api } from "../api/client";
import { AcademicRow } from "../components/StreamSubjectPicker";
import { INDIAN_STATES } from "../constants/indianStates";

const EMPTY = { board: "", degree: "", stream: "", name: "", address: "", state: "",
                pin: "", roll_no: "", mobile: "", email: "" };
const row = { display: "flex", flexWrap: "wrap", gap: 14 };
const cell = (basis = 200) => ({ flex: `1 1 ${basis}px`, minWidth: 0 });
const muted = { color: "#7A8FA6", fontSize: "0.8rem" };

function StudentForm({ initial, onSaved, onCancel }) {
  const [f, setF] = useState(initial || EMPTY);
  const [msg, setMsg] = useState(null);
  const [saving, setSaving] = useState(false);
  const editing = Boolean(initial?.id);
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: typeof e === "string" ? e : e.target.value }));

  async function save(e) {
    e.preventDefault();
    setSaving(true); setMsg(null);
    const body = Object.fromEntries(Object.keys(EMPTY).map((k) => [k, f[k] || ""]));
    try {
      const saved = editing ? await api.updateStudent(initial.id, body) : await api.createStudent(body);
      setMsg({ ok: true, text: editing ? `Saved ${saved.name}.` : `Added ${saved.name} (Roll No ${saved.roll_no}).` });
      if (!editing) setF({ ...EMPTY, board: f.board, degree: f.degree, stream: f.stream }); // next student, same class
      onSaved?.(saved);
    } catch (ex) { setMsg({ ok: false, text: ex.message }); }
    setSaving(false);
  }

  return (
    <form onSubmit={save}>
      <AcademicRow required board={f.board} degree={f.degree} stream={f.stream}
                   onBoard={set("board")} onDegree={set("degree")} onStream={set("stream")} />
      <div style={row}>
        <div style={cell(260)}>
          <label>Student Name *</label>
          <input type="text" value={f.name} onChange={set("name")} maxLength={80} autoComplete="off" />
        </div>
        <div style={cell(160)}>
          <label>Roll No *</label>
          <input type="text" value={f.roll_no} onChange={set("roll_no")} maxLength={30} autoComplete="off" />
        </div>
      </div>
      <label>Address</label>
      <textarea rows={2} value={f.address} onChange={set("address")} maxLength={300} style={{ width: "100%" }} />
      <div style={row}>
        <div style={cell(220)}>
          <label>State</label>
          <input type="text" list="student-states" value={f.state} onChange={set("state")} maxLength={60} />
          <datalist id="student-states">{INDIAN_STATES.map((s) => <option key={s} value={s} />)}</datalist>
        </div>
        <div style={cell(120)}>
          <label>PIN</label>
          <input type="text" inputMode="numeric" value={f.pin} onChange={set("pin")} maxLength={6} placeholder="6 digits" />
        </div>
        <div style={cell(170)}>
          <label>Mobile No</label>
          <input type="text" inputMode="tel" value={f.mobile} onChange={set("mobile")} maxLength={16} placeholder="10 digits" />
        </div>
        <div style={cell(240)}>
          <label>Email</label>
          <input type="email" value={f.email} onChange={set("email")} maxLength={120} />
        </div>
      </div>
      <div style={{ display: "flex", gap: 10, marginTop: 16 }}>
        <button className="btn pill-btn" disabled={saving}>
          {saving ? "Saving…" : editing ? "💾 Save changes" : "➕ Add Student"}
        </button>
        {onCancel && <button type="button" className="btn btn-secondary pill-btn" onClick={onCancel}>Cancel</button>}
      </div>
      {msg && <div className={msg.ok ? "embed-status-ok" : "embed-status-error"} style={{ marginTop: 10 }}>
        {msg.ok ? "✅" : "⚠️"} {msg.text}</div>}
      <div style={{ ...muted, marginTop: 8 }}>* required. A Roll No can be used once per Board/University + Degree + Stream.</div>
    </form>
  );
}

function ExistingStudents() {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [editing, setEditing] = useState(null);
  const [lastQuery, setLastQuery] = useState(null);

  async function run(query) {
    setLoading(true); setErr(""); setEditing(null);
    try { setRows(await api.listStudents(query)); setLastQuery(query); }
    catch (ex) { setErr(ex.message); }
    setLoading(false);
  }

  async function remove(s) {
    if (!window.confirm(`Delete ${s.name} (Roll No ${s.roll_no})? This can't be undone.`)) return;
    try { await api.deleteStudent(s.id); setRows((r) => r.filter((x) => x.id !== s.id)); }
    catch (ex) { setErr(ex.message); }
  }

  return (
    <>
      <div className="caps-heading">Search Students</div>
      <form className="search-row" onSubmit={(e) => { e.preventDefault(); if (q.trim()) run(q.trim()); }}>
        <div className="search-pill">
          <span style={{ fontSize: "1.05rem" }}>🔍</span>
          <input type="text" value={q} onChange={(e) => setQ(e.target.value)}
                 placeholder="Name, roll no, mobile, email, board, degree, stream or state…" />
        </div>
        <button className="btn pill-btn" disabled={loading || !q.trim()}>🔍 Search</button>
        <button type="button" className="btn pill-btn pill-soft" disabled={loading} onClick={() => { setQ(""); run(""); }}>
          Show All
        </button>
      </form>
      {rows === null && !err && <div style={{ ...muted, marginTop: 10 }}>Search for a student, or click Show All to browse every student.</div>}
      {loading && <div className="spinner">Searching…</div>}
      {err && <div className="embed-status-error" style={{ marginTop: 10 }}>⚠️ {err}</div>}

      {editing && (
        <div className="book-card" style={{ padding: 16, marginTop: 14 }}>
          <div className="caps-heading">Edit student</div>
          <StudentForm key={editing.id} initial={editing} onCancel={() => setEditing(null)}
                       onSaved={(s) => { setRows((r) => r.map((x) => (x.id === s.id ? s : x))); setEditing(null); }} />
        </div>
      )}

      {rows && !loading && (
        <>
          <div style={{ ...muted, margin: "14px 0 8px" }}>
            <b style={{ color: "#E6EDF5" }}>{rows.length}</b> student(s) found{lastQuery ? ` for “${lastQuery}”` : ""}
          </div>
          {rows.map((s) => (
            <div key={s.id} className="book-card" style={{ padding: "10px 14px", marginBottom: 8, display: "flex",
                                                           gap: 12, alignItems: "center", flexWrap: "wrap", fontSize: "0.85rem" }}>
              <span style={{ color: "#FF6B00", fontWeight: 600 }}>🎓 {s.name}</span>
              <span style={muted}>Roll {s.roll_no}</span>
              <span style={muted}>{s.board} · {s.degree} · {s.stream}</span>
              {s.mobile && <span style={muted}>📱 {s.mobile}</span>}
              {s.email && <span style={muted}>✉️ {s.email}</span>}
              {(s.state || s.pin) && <span style={muted}>📍 {[s.state, s.pin].filter(Boolean).join(" ")}</span>}
              <span style={{ marginLeft: "auto", display: "flex", gap: 6 }}>
                <button className="btn btn-secondary" style={{ padding: "3px 12px", fontSize: "0.75rem" }}
                        onClick={() => setEditing(s)}>✏️ Edit</button>
                <button className="btn btn-secondary" style={{ padding: "3px 12px", fontSize: "0.75rem", color: "#F87171" }}
                        onClick={() => remove(s)}>🗑️</button>
              </span>
            </div>
          ))}
        </>
      )}
    </>
  );
}

export default function StudentPage() {
  const [mode, setMode] = useState("new");
  return (
    <div>
      <p className="section-title">Student</p>
      <div className="seg-toggle" role="tablist">
        <button type="button" className={`seg-btn ${mode === "new" ? "active" : ""}`} onClick={() => setMode("new")}>
          {mode === "new" ? "✓" : "+"} New Student
        </button>
        <button type="button" className={`seg-btn ${mode === "existing" ? "active" : ""}`} onClick={() => setMode("existing")}>
          {mode === "existing" ? "✓" : "🔍"} Existing Student
        </button>
      </div>
      {mode === "new" ? (
        <>
          <div className="caps-heading">Add Student</div>
          <StudentForm />
        </>
      ) : <ExistingStudents />}
    </div>
  );
}
