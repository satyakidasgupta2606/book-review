import { useEffect, useState } from "react";
import { api } from "../api/client";

// Dropdowns fed by Masters: Board/University, Degree and Stream (MasterSelect) and Subject
// (SubjectSelect, narrowed to the chosen stream). Books store the chosen NAMES.

/** One Masters list: kind "boards" | "degrees" | "streams". value / onChange: the name ("" = none). */
export function MasterSelect({ kind, label, value, onChange, disabled, required = false }) {
  const [items, setItems] = useState([]);
  useEffect(() => { api.listMaster(kind).then(setItems).catch(() => setItems([])); }, [kind]);
  return (
    <>
      <label>{label} {required ? "*" : "(optional)"}</label>
      <select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        <option value="">— Select —</option>
        {items.map((i) => <option key={i.id} value={i.name}>{i.name}</option>)}
        {value && !items.some((i) => i.name === value) && <option value={value}>{value}</option>}
      </select>
    </>
  );
}

/** Board/University, Degree and Stream in one row. */
export function AcademicRow({ board, degree, stream, onBoard, onDegree, onStream, disabled, required = false }) {
  const cell = { flex: "1 1 200px", minWidth: 0 };
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 14 }}>
      <div style={cell}><MasterSelect kind="boards" label="Board/University" value={board} onChange={onBoard} disabled={disabled} required={required} /></div>
      <div style={cell}><MasterSelect kind="degrees" label="Degree" value={degree} onChange={onDegree} disabled={disabled} required={required} /></div>
      <div style={cell}><MasterSelect kind="streams" label="Stream" value={stream} onChange={onStream} disabled={disabled} required={required} /></div>
    </div>
  );
}

/**
 * Subject (Masters → Subject), showing only the chosen stream's subjects (all of them when no
 * stream is chosen). A subject that isn't in a newly chosen stream is cleared.
 */
export function SubjectSelect({ stream, value, onChange, disabled, noneLabel = "— Select —" }) {
  const [streams, setStreams] = useState([]);
  const [subjects, setSubjects] = useState(null);

  useEffect(() => {
    Promise.all([api.listMaster("streams"), api.listCategories()])
      .then(([s, c]) => { setStreams(s); setSubjects(c); })
      .catch(() => setSubjects([]));
  }, []);

  const streamId = streams.find((s) => s.name === stream)?.id;
  const shown = (subjects || []).filter((c) => !stream || c.stream_id === streamId);

  useEffect(() => {
    if (!subjects || !value || !stream) return;
    const current = subjects.find((c) => c.name === value);
    if (current && current.stream_id && current.stream_id !== streamId) onChange("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stream, streamId, subjects]);

  return (
    <>
      <label>Subject (optional)</label>
      <select value={value} onChange={(e) => onChange(e.target.value)} disabled={disabled}>
        <option value="">{stream && shown.length === 0 ? `No subjects in ${stream} yet` : noneLabel}</option>
        {shown.map((c) => <option key={c.id} value={c.name}>{c.name}</option>)}
        {value && !shown.some((c) => c.name === value) && <option value={value}>{value}</option>}
      </select>
    </>
  );
}
