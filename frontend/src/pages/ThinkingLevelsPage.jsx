import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";

// Masters > Thinking Levels — pick a model, then list its thinking levels as line items.
// Each line: Order (1 = least thinking), Name (shown in every Thinking dropdown, and what
// config.py's THINKING_LEVELS refers to), Value (sent to the provider as-is).
// "Parameter sent" and the levels are typed as the provider documents them (the box offers
// the keywords already saved for other models; nothing is suggested from the model name).
// Nothing is hard-coded, so a future model with a new keyword or new level names needs no
// code change.

const PARAM_RE = /^[a-z_][a-z0-9_]{1,40}$/;
const RESERVED = ["auto", "default", "sidebar", "keep"];

const blankLine = (order) => ({ key: Math.random().toString(36).slice(2), order, name: "", value: "" });
const toLines = (levels) => (levels || []).map((l) => ({ key: Math.random().toString(36).slice(2), ...l }));
const snapshot = (param, lines) => JSON.stringify([param, lines.map(({ order, name, value }) => [Number(order), name.trim(), value.trim()])]);

export default function ThinkingLevelsPage({ onChanged }) {
  const [models, setModels] = useState([]);
  const [params, setParams] = useState([]);     // keywords already saved — suggestions only
  const [modelId, setModelId] = useState("");
  const [parameter, setParameter] = useState("");
  const [lines, setLines] = useState([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  const current = useMemo(() => models.find((m) => m.model_id === modelId), [models, modelId]);
  const paramValue = parameter.trim();
  const dirty = current && snapshot(paramValue, lines) !== snapshot(current.parameter, toLines(current.levels));

  async function load(keepId) {
    try {
      const r = await api.listThinkingLevels();
      setParams(r.parameters || []);
      // Only models marked "Reasoning Model: Yes" in Add / Update Model.
      const list = (r.models || []).filter((x) => x.reasoning_flag === true);
      setModels(list);
      const id = (list.some((x) => x.model_id === (keepId || modelId)) && (keepId || modelId)) || list[0]?.model_id || "";
      const m = list.find((x) => x.model_id === id);
      if (m) pick(m);
    } catch (ex) {
      setError(ex.message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => { load(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps

  function pick(m) {
    setModelId(m.model_id);
    setParameter(m.parameter || "");
    setLines(toLines(m.levels));
    setError(""); setMsg("");
  }

  function changeModel(id) {
    if (dirty && !window.confirm("Discard unsaved changes for this model?")) return;
    const m = models.find((x) => x.model_id === id);
    if (m) pick(m);
  }

  const setLine = (key, field, val) => setLines((ls) => ls.map((l) => (l.key === key ? { ...l, [field]: val } : l)));
  const addLine = () => setLines((ls) => [...ls, blankLine(ls.length ? Math.max(...ls.map((l) => Number(l.order) || 0)) + 1 : 1)]);
  const removeLine = (key) => setLines((ls) => ls.filter((l) => l.key !== key));

  function validate() {
    if (!paramValue) return "Enter the parameter the provider expects, e.g. thinking_level.";
    if (!PARAM_RE.test(paramValue) || paramValue === "auto")
      return "Parameter must be lower-case letters, digits and underscores, e.g. thinking_level.";
    if (!lines.length) return "Add at least one level, or use Remove to send no thinking setting.";
    const names = new Set();
    for (const l of lines) {
      const n = l.name.trim();
      if (!n) return "Every level needs a name.";
      if (RESERVED.includes(n.toLowerCase())) return `"${n}" is used by the dropdowns; choose another name.`;
      if (names.has(n.toLowerCase())) return `Level "${n}" is listed twice.`;
      names.add(n.toLowerCase());
      if (!Number.isInteger(Number(l.order))) return `Order for "${n}" must be a whole number.`;
    }
    return "";
  }

  async function save() {
    const problem = validate();
    if (problem) { setMsg(""); return setError(problem); }
    setError(""); setMsg(""); setBusy(true);
    try {
      const levels = lines.map((l) => ({ name: l.name.trim(), value: (l.value || "").trim(), order: Number(l.order) }));
      await api.saveThinkingLevels(modelId, paramValue, levels);
      setMsg(`Saved ${current.display_name}.`);
      await load(modelId);
      onChanged?.();
    } catch (ex) {
      setError(ex.message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!window.confirm(`Remove all thinking levels for "${current.display_name}"? Its calls will then use the model's own default.`)) return;
    setError(""); setMsg(""); setBusy(true);
    try {
      await api.deleteThinkingLevels(modelId);
      setMsg(`Removed ${current.display_name}.`);
      await load(modelId);
      onChanged?.();
    } catch (ex) {
      setError(ex.message);
    } finally {
      setBusy(false);
    }
  }

  const muted = { fontSize: "0.78rem", color: "#7A8FA6" };
  const cell = { padding: "6px 8px", verticalAlign: "middle" };
  const field = { height: 42, boxSizing: "border-box", marginTop: 4 };   // Model and Parameter boxes: same height

  return (
    <div>
      <p className="section-title">Thinking Levels</p>
      <p style={{ ...muted, marginTop: -4 }}>
        Pick a model and list the thinking levels its provider accepts. Every Thinking dropdown (side panel,
        lesson row, classroom) offers exactly these names, in this order. Background calls (rewrite, rerank,
        Auto) use the level named in <code>config.py</code>, or the nearest one this model has. A model with no
        levels gets no thinking setting: it uses its own default.
      </p>

      {error && <div className="embed-status-error">{error}</div>}
      {msg && <div className="embed-status-ok">{msg}</div>}

      {loading ? (
        <div className="spinner">Loading…</div>
      ) : !models.length ? (
        <div style={muted}>No reasoning models yet. Set "Reasoning Model" to Yes for a model in Masters → Add / Update Model.</div>
      ) : (
        <>
          <div style={{ display: "flex", gap: 16, flexWrap: "wrap", alignItems: "flex-start", marginTop: 6 }}>
            <label style={{ margin: 0, minWidth: 280, flex: "1 1 280px" }}>
              Model
              <select value={modelId} onChange={(e) => changeModel(e.target.value)} disabled={busy} style={field}>
                {models.map((m) => (
                  <option key={m.model_id} value={m.model_id}>
                    {m.display_name} — {m.configured ? `${m.levels.length} level(s)` : "not set"}
                  </option>
                ))}
              </select>
            </label>
            <label style={{ margin: 0, minWidth: 240 }}
                   title="The keyword the provider's API expects, exactly as in its documentation. Type a new one or pick one already used by another model.">
              Parameter sent
              <input type="text" list="thinking-params" style={field} value={parameter} onChange={(e) => setParameter(e.target.value)}
                     placeholder="e.g. thinking_level" disabled={busy} autoComplete="off" spellCheck={false} />
              <datalist id="thinking-params">
                {params.map((p) => <option key={p} value={p} />)}
              </datalist>
            </label>
          </div>
          {current && (
            <div style={{ ...muted, marginTop: 4 }}>
              <code>{current.model_id}</code>
              {" · "}
              <span title="From LangChain's model profile (model.profile.reasoning_output)">
                {current.reasons === true ? "🧠 LangChain: reasoning model"
                  : current.reasons === false ? "LangChain: not a reasoning model (levels have no effect)"
                  : "LangChain doesn't know this model; check the provider's documentation"}
              </span>
              {" · "}Sent as <code>{paramValue || "…"}</code>: a value of only digits (e.g. 512) goes as a number, anything else as text.
              {current.configured && current.updated_by && <> · last saved by {current.updated_by}</>}
            </div>
          )}

          <div style={{ overflowX: "auto", marginTop: 12 }}>
            <table style={{ width: "100%", borderCollapse: "collapse" }}>
              <thead>
                <tr style={{ textAlign: "left" }}>
                  <th style={{ ...cell, width: 90 }} title="1 = least thinking (cheapest). Sets the dropdown order and how the nearest level is found.">Order</th>
                  <th style={cell} title="Shown in the Thinking dropdowns">Level name</th>
                  <th style={cell} title="Sent to the provider exactly as written. Blank = the name in lower case.">Value sent</th>
                  <th style={{ ...cell, width: 60 }} />
                </tr>
              </thead>
              <tbody>
                {lines.map((l) => (
                  <tr key={l.key} style={{ borderTop: "1px solid #1E3448" }}>
                    <td style={cell}>
                      <input type="number" min={1} step={1} value={l.order} disabled={busy}
                             onChange={(e) => setLine(l.key, "order", e.target.value)} style={{ width: 70 }} />
                    </td>
                    <td style={cell}>
                      <input type="text" value={l.name} placeholder="e.g. Low" maxLength={40} disabled={busy}
                             onChange={(e) => setLine(l.key, "name", e.target.value)} />
                    </td>
                    <td style={cell}>
                      <input type="text" value={l.value} maxLength={40} disabled={busy}
                             placeholder={l.name.trim().toLowerCase() || "e.g. low or 512"}
                             onChange={(e) => setLine(l.key, "value", e.target.value)} />
                    </td>
                    <td style={cell}>
                      <button type="button" className="btn btn-secondary" disabled={busy}
                              onClick={() => removeLine(l.key)} title="Delete this level">✕</button>
                    </td>
                  </tr>
                ))}
                {!lines.length && (
                  <tr><td colSpan={4} style={{ ...cell, ...muted }}>
                    No levels: this model uses its own default.
                  </td></tr>
                )}
              </tbody>
            </table>
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 10, alignItems: "center" }}>
            <button type="button" className="btn btn-secondary" disabled={busy} onClick={addLine}>+ Add level</button>
            <span style={{ flex: 1 }} />
            {current?.configured && (
              <button type="button" className="btn btn-secondary" disabled={busy} onClick={remove}>Remove all</button>
            )}
            <button type="button" className="btn" disabled={busy || !dirty} onClick={save}>
              {busy ? "Saving…" : "Save"}
            </button>
          </div>
          {dirty && <div style={{ ...muted, marginTop: 4, textAlign: "right" }}>Unsaved changes</div>}
        </>
      )}
    </div>
  );
}
