// 🧑‍🏫 The class board: section summaries and formulas that appear in time with the lecture.
//   BoardPanel  — what teacher and students see in class
//   BoardWriter — the teacher writes a formula or note on the board during class
//   BoardEditor — prepare / review / edit a lecture's board (saved query, admins)
// Backend: app/core/board.py, classroom.write_on_board.
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import katex from "katex";
import "katex/dist/katex.min.css";
import { api, pollJob } from "../api/client";

const muted = { color: "#7A8FA6", fontSize: "0.8rem" };
const chalk = { background: "#0F2A22", border: "1px solid #24503F", borderRadius: 10 };
const mmss = (s) => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };
const parseMmss = (v) => {
  const m = String(v).trim().match(/^(\d+):(\d{1,2})$/);
  if (m) return Number(m[1]) * 60 + Number(m[2]);
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};

export function Formula({ latex, inline = false }) {
  const html = useMemo(() => {
    try { return katex.renderToString(latex || "", { throwOnError: false, displayMode: !inline, strict: "ignore" }); }
    catch { return null; }
  }, [latex, inline]);
  if (html == null) return <code>{latex}</code>;
  return <span dangerouslySetInnerHTML={{ __html: html }} />;   // KaTeX output (it escapes its input)
}

const ytLink = (c) => `https://www.youtube.com/watch?v=${c.video_id}${c.start ? `&t=${Math.floor(c.start)}s` : ""}`;
const thumb = (id) => `https://i.ytimg.com/vi/${id}/mqdefault.jpg`;

function VideoLine({ c, onShow }) {
  return (
    <div style={{ display: "flex", gap: 10, alignItems: "center" }}>
      <img src={thumb(c.video_id)} alt="" style={{ width: 120, borderRadius: 6, flexShrink: 0 }} />
      <div style={{ minWidth: 0, fontSize: "0.82rem", color: "#CFE8DA" }}>
        {c.yt_title && c.yt_title !== c.title && <div style={{ color: "#E4EBE2" }}>{c.yt_title}</div>}
        <div style={{ color: "#7FB89E" }}>{[c.channel, c.seconds ? mmss(c.seconds) : ""].filter(Boolean).join(" · ")}</div>
        <div style={{ marginTop: 4, display: "flex", gap: 8, flexWrap: "wrap" }}>
          {onShow && <button className="btn" style={{ padding: "3px 12px", fontSize: "0.78rem" }} onClick={() => onShow(c)}>▶ Show to class</button>}
          <a href={ytLink(c)} target="_blank" rel="noopener noreferrer" style={{ color: "#9FD4BC" }}>Open on YouTube ↗</a>
        </div>
      </div>
    </div>
  );
}

// Lines of a derivation that the lecture has reached.
const stepsShown = (c, now) => (c.steps || []).filter((st, i) => i === 0 || (st.t ?? c.t) <= now + 0.5);

function Derivation({ c, now }) {
  return (
    <div style={{ color: "#F2F5EE" }}>
      {stepsShown(c, now).map((st, i) => (
        <div key={i} className="tight-katex" style={{ display: "flex", alignItems: "baseline", gap: 12, flexWrap: "wrap", fontSize: "1.05rem" }}>
          <span style={{ overflowX: "auto" }}><Formula latex={st.latex} /></span>
          {st.note && <span style={{ color: "#9FD4BC", fontSize: "0.8rem" }}>— {st.note}</span>}
        </div>
      ))}
      {stepsShown(c, now).length < (c.steps || []).length && (
        <div style={{ color: "#7FB89E", fontSize: "0.72rem" }}>
          {(c.steps || []).length - stepsShown(c, now).length} more line(s) to come…
        </div>
      )}
    </div>
  );
}

function BoardItem({ c, current, onErase, onShowVideo, now }) {
  return (
    <div style={{ padding: "10px 14px", borderTop: "1px dashed #24503F",
                  background: current ? "rgba(255,255,255,0.04)" : "transparent", position: "relative" }}>
      <div style={{ fontSize: "0.72rem", color: "#7FB89E", marginBottom: 2 }}>
        {mmss(c.t)} · {{ formula: "Formula", note: "Teacher's note", video: "📺 Video", derivation: "Derivation" }[c.kind] || "Summary"}
        {c.live && " ✍️"}
        {onErase && c.live && (
          <button onClick={() => onErase(c.id)} title="Rub out"
                  style={{ marginLeft: 8, background: "none", border: "none", color: "#F87171", cursor: "pointer" }}>✖</button>
        )}
      </div>
      {c.title && <div style={{ fontWeight: 700, color: "#F2F5EE", marginBottom: 4 }}>{c.title}</div>}
      {c.kind === "formula" && <div style={{ color: "#F2F5EE", fontSize: "1.1rem", overflowX: "auto" }}><Formula latex={c.latex} /></div>}
      {c.kind === "video" && c.video_id && <VideoLine c={c} onShow={onShowVideo} />}
      {c.kind === "derivation" && <Derivation c={c} now={now} />}
      {c.points?.length > 0 && (
        <ul style={{ margin: "2px 0 0", paddingLeft: 20, color: "#E4EBE2", fontSize: "0.9rem" }}>
          {c.points.map((p, i) => <li key={i}>{p}</li>)}
        </ul>
      )}
    </div>
  );
}

// cues: [{id, kind, title, points|latex, t}]; now: seconds into the lecture.
export function BoardPanel({ cues, now, onErase, onShowVideo, emptyNote = true }) {
  const shown = (cues || []).filter((c) => (c.t || 0) <= now + 0.5);
  const scroller = useRef(null);
  useEffect(() => {
    const el = scroller.current;
    if (el) el.scrollTop = el.scrollHeight;             // newest item in view
  }, [shown.length]);
  if (!cues?.length && !emptyNote) return null;
  return (
    <div style={{ ...chalk, marginBottom: 14, overflow: "hidden" }}>
      <div style={{ padding: "8px 14px", fontWeight: 700, color: "#CFE8DA", display: "flex", justifyContent: "space-between" }}>
        <span>🧑‍🏫 Board</span>
        <span style={{ ...muted, color: "#7FB89E" }}>{shown.length} of {cues?.length || 0}</span>
      </div>
      <div ref={scroller} style={{ maxHeight: 380, overflowY: "auto" }}>
        {shown.length === 0 && (
          <div style={{ padding: "8px 14px 12px", ...muted, color: "#7FB89E" }}>
            {cues?.length ? "The board fills in as the lecture goes on." : "Nothing on the board yet."}
          </div>
        )}
        {shown.map((c, i) => <BoardItem key={c.id} c={c} current={i === shown.length - 1} onErase={onErase}
                                          onShowVideo={onShowVideo} now={now} />)}
      </div>
    </div>
  );
}

// Fields for one item (used by the in-class writer and the editor).
function ItemFields({ item, onChange }) {
  const set = (k, v) => onChange({ ...item, [k]: v });
  return (
    <>
      <input type="text" value={item.title || ""} onChange={(e) => set("title", e.target.value)}
             placeholder={item.kind === "formula" ? "Title (e.g. Time-dependent Schrödinger equation)" : "Title"}
             maxLength={200} style={{ marginBottom: 6 }} />
      {item.kind === "derivation" ? (
        <div>
          {(item.steps || []).map((st, n) => {
            const setStep = (patch) => set("steps", item.steps.map((x, j) => (j === n ? { ...x, ...patch } : x)));
            return (
              <div key={n} style={{ display: "flex", gap: 6, alignItems: "flex-start", marginBottom: 6 }}>
                <input type="text" value={st.tText ?? mmss(st.t ?? item.t ?? 0)} title="When this line is written (m:ss)"
                       onChange={(e) => setStep({ tText: e.target.value })} style={{ width: 64, padding: "4px 6px", fontSize: "0.78rem" }}
                       disabled={n === 0} />
                <div style={{ flex: 1, minWidth: 0 }}>
                  <input type="text" value={st.latex || ""} onChange={(e) => setStep({ latex: e.target.value })}
                         placeholder={`Line ${n + 1} (LaTeX)`} style={{ fontFamily: "monospace", marginBottom: 2 }} />
                  <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
                    <input type="text" value={st.note || ""} onChange={(e) => setStep({ note: e.target.value })}
                           placeholder="Note, e.g. divide by ψ (optional)" style={{ flex: 1, padding: "3px 6px", fontSize: "0.78rem" }} />
                    {st.latex && <span style={{ ...chalk, padding: "2px 8px", color: "#F2F5EE" }}><Formula latex={st.latex} inline /></span>}
                  </div>
                </div>
                <button type="button" className="btn btn-secondary" title="Delete this line" style={{ padding: "2px 7px", color: "#F87171" }}
                        onClick={() => set("steps", item.steps.filter((_, j) => j !== n))}>✖</button>
              </div>
            );
          })}
          <button type="button" className="btn btn-secondary" style={{ padding: "3px 10px", fontSize: "0.75rem" }}
                  onClick={() => set("steps", [...(item.steps || []), { latex: "", note: "", tText: mmss((item.steps || []).at(-1)?.t ?? item.t ?? 0) }])}>
            + Line
          </button>
          <span style={{ ...muted, marginLeft: 8 }}>The first line starts at the item's time; each line appears when the voice reaches it.</span>
        </div>
      ) : item.kind === "video" ? (
        <>
          {item.video_id && <VideoLine c={item} />}
          <div style={{ display: "flex", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
            <input type="text" value={item.url || ""} onChange={(e) => set("url", e.target.value)}
                   placeholder={item.video_id ? "Paste another YouTube link to change the video" : "Paste a YouTube link"}
                   style={{ flex: "1 1 260px" }} />
            <input type="text" value={item.startText ?? mmss(item.start || 0)} onChange={(e) => set("startText", e.target.value)}
                   title="Start the video at (m:ss)" style={{ width: 80 }} />
          </div>
          {item.search && <div style={{ ...muted, marginTop: 4 }}>Found by searching: “{item.search}”</div>}
        </>
      ) : item.kind === "formula" ? (
        <>
          <textarea rows={2} value={item.latex || ""} onChange={(e) => set("latex", e.target.value)}
                    placeholder="LaTeX, e.g. i\hbar \frac{\partial \psi}{\partial t} = \hat H \psi"
                    style={{ width: "100%", fontFamily: "monospace" }} maxLength={600} />
          {item.latex && <div style={{ ...chalk, padding: "6px 10px", marginTop: 4, color: "#F2F5EE" }}><Formula latex={item.latex} /></div>}
        </>
      ) : (
        <textarea rows={3} value={(item.points || []).join("\n")}
                  onChange={(e) => set("points", e.target.value.split("\n"))}
                  placeholder="One point per line" style={{ width: "100%" }} />
      )}
    </>
  );
}

const cleanPoints = (it) => ({ ...it, points: (it.points || []).map((p) => p.trim()).filter(Boolean) });

export function BoardWriter({ code }) {
  const [item, setItem] = useState({ kind: "formula", title: "", latex: "", points: [] });
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  async function send(e) {
    e.preventDefault();
    setBusy(true); setNote("");
    try {
      await api.classBoardWrite(code, cleanPoints(item));
      setItem({ kind: item.kind, title: "", latex: "", points: [] });
      setNote("On the board.");
    } catch (ex) { setNote(`⚠️ ${ex.message}`); }
    setBusy(false);
  }
  return (
    <form onSubmit={send} className="book-card" style={{ padding: 14, marginBottom: 14 }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 8 }}>
        <b style={{ color: "#C8B89A" }}>✍️ Write on the board</b>
        {["formula", "note"].map((k) => (
          <label key={k} style={{ display: "flex", gap: 4, alignItems: "center", margin: 0, fontWeight: 400 }}>
            <input type="radio" checked={item.kind === k} onChange={() => setItem({ ...item, kind: k })} style={{ width: "auto" }} />
            {k === "formula" ? "Formula" : "Note"}
          </label>
        ))}
      </div>
      <ItemFields item={item} onChange={setItem} />
      <button className="btn" style={{ marginTop: 8 }} disabled={busy || !(item.latex?.trim() || item.title?.trim() || item.points?.some((p) => p.trim()))}>
        {busy ? "Writing…" : "Show on board"}
      </button>
      <span style={{ ...muted, marginLeft: 10 }}>{note || "Everyone sees it from this point of the lecture."}</span>
    </form>
  );
}

// How the board was written: tokens and cost, the prompt, each AI call's passage, YouTube searches.
const num = (n) => Number(n || 0).toLocaleString();
const pre = { whiteSpace: "pre-wrap", background: "#07111B", border: "1px solid #1E3448", borderRadius: 6,
              padding: 10, maxHeight: 320, overflowY: "auto", fontSize: "0.76rem", color: "#C8D3DF", margin: "6px 0" };

function BoardRunDetails({ data }) {
  const [open, setOpen] = useState(false);
  const [show, setShow] = useState(null);         // "prompt" | part number
  const u = data.usage;
  if (!u) {
    return data.made_at ? <div style={{ ...muted, marginBottom: 6 }}>ⓘ Usage details are kept for boards written from now on — ↻ Write again to see them.</div> : null;
  }
  return (
    <div style={{ marginBottom: 8 }}>
      <div onClick={() => setOpen((v) => !v)} style={{ cursor: "pointer", ...muted }}>
        {open ? "▾" : "▸"} ⓘ AI usage: <b style={{ color: "#E6EDF5" }}>{num(u.input)}</b> input + <b style={{ color: "#E6EDF5" }}>{num(u.output)}</b> output tokens
        {u.reasoning ? ` (${num(u.reasoning)} thinking)` : ""} · <b style={{ color: "#E6EDF5" }}>${Number(u.cost_usd || 0).toFixed(4)}</b>
        {" "}· {u.calls} AI call{u.calls === 1 ? "" : "s"}{u.youtube_searches ? ` · ${u.youtube_searches} YouTube search${u.youtube_searches === 1 ? "" : "es"}` : ""}
        {u.estimated && " · some figures estimated"} — prompt and passages
      </div>
      {open && (
        <div style={{ marginTop: 6 }}>
          <button className="btn btn-secondary" style={{ padding: "2px 10px", fontSize: "0.74rem" }}
                  onClick={() => setShow(show === "prompt" ? null : "prompt")}>
            {show === "prompt" ? "Hide" : "Show"} prompt
          </button>
          <span style={{ ...muted, marginLeft: 8 }}>The same instructions go with every part; «the lecture passage of this part» is replaced by that part's text.</span>
          {show === "prompt" && <div style={pre}>{data.instructions}</div>}
          <table style={{ width: "100%", fontSize: "0.76rem", borderCollapse: "collapse", marginTop: 8 }}>
            <thead><tr style={{ color: "#7A8FA6", textAlign: "left" }}>
              <th>Part</th><th>Passage</th><th>Input</th><th>Output</th><th>Thinking</th><th>Cost</th><th>Time</th><th>Items</th><th></th>
            </tr></thead>
            <tbody>
              {data.calls.map((c) => (
                <Fragment key={c.part}>
                  <tr style={{ borderTop: "1px solid #1E3448" }}>
                    <td>{c.part}/{c.of}</td>
                    <td>{num(c.passage_chars)} chars</td>
                    <td>{num(c.input)}</td>
                    <td>{num(c.output)}</td>
                    <td>{num(c.reasoning)}</td>
                    <td>${Number(c.cost_usd || 0).toFixed(4)}</td>
                    <td>{c.seconds}s</td>
                    <td>{c.items}{c.cut_off && <span style={{ color: "#F87171" }} title="The reply was cut off by Max Token"> ✂</span>}</td>
                    <td><button className="btn btn-secondary" style={{ padding: "1px 8px", fontSize: "0.7rem" }}
                                onClick={() => setShow(show === c.part ? null : c.part)}>{show === c.part ? "Hide" : "Passage"}</button></td>
                  </tr>
                  {show === c.part && <tr><td colSpan={9}><div style={pre}>{c.passage}</div></td></tr>}
                </Fragment>
              ))}
            </tbody>
          </table>
          {data.video_searches?.length > 0 && (
            <div style={{ marginTop: 8 }}>
              <div style={{ ...muted, fontWeight: 600 }}>📺 YouTube searches (free; 100 of 10,000 daily quota units each)</div>
              {data.video_searches.map((v, i) => (
                <div key={i} style={{ fontSize: "0.76rem", padding: "2px 0" }}>
                  “{v.search}” → {v.found
                    ? <a href={`https://www.youtube.com/watch?v=${v.found.video_id}`} target="_blank" rel="noopener noreferrer"
                         style={{ color: "#9FD4BC" }}>{v.found.title}</a>
                    : <span style={{ color: "#FBBF24" }}>{v.note || "nothing suitable"}</span>}
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

// ── Prepare / edit a lecture's board (saved query) ──────────────────────────

export function BoardEditor({ record, model, onClose, onChanged }) {
  const [data, setData] = useState(null);       // {cues, audio_seconds, exact_timing, made_at, job_id?}
  const [cues, setCues] = useState([]);
  const [err, setErr] = useState("");
  const [progress, setProgress] = useState("");
  const [saving, setSaving] = useState(false);
  const [dirty, setDirty] = useState(false);

  function take(d) {
    setData(d);
    setCues((d.cues || []).map((c) => ({ ...c, tText: mmss(c.t), moved: c.t_set != null })));
    setDirty(false);
  }

  async function follow(jobId) {
    setProgress("Writing the board…");
    const job = await pollJob(jobId, (j) => j.progress?.label && setProgress(j.progress.label));
    setProgress("");
    if (job.status === "error") { setErr(job.error || "The board couldn't be written."); return; }
    take(job.result); onChanged?.();
  }

  useEffect(() => {
    api.getBoard(record.id).then((d) => { take(d); if (d.job_id) follow(d.job_id); }).catch((ex) => setErr(ex.message));
  }, [record.id]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function make() {
    if (cues.length && !window.confirm("Write the board again? Your edits to this board are replaced.")) return;
    setErr("");
    try { const { job_id } = await api.makeBoard(record.id, model); await follow(job_id); }
    catch (ex) { setErr(ex.message); setProgress(""); }
  }

  async function save() {
    setSaving(true); setErr("");
    const out = cues.map((c) => {
      const t = parseMmss(c.tText);
      const out = { ...cleanPoints(c), t: t ?? c.t, moved: c.moved || (t != null && Math.abs(t - c.t) >= 1) };
      if (c.kind === "derivation") {
        out.steps = (c.steps || []).filter((st) => st.latex?.trim()).map((st) => {
          const ts = st.tText != null ? parseMmss(st.tText) : null;
          return { latex: st.latex, note: st.note || "", t: ts ?? st.t,
                   moved: ts != null && (st.t == null || Math.abs(ts - st.t) >= 1) };
        });
      }
      if (c.kind === "video") {
        const st = c.startText != null ? parseMmss(c.startText) : c.start;
        out.start = st ?? 0;
        if (!c.url?.trim()) delete out.url;
      }
      return out;
    });
    try { take(await api.saveBoard(record.id, out)); onChanged?.(); } catch (ex) { setErr(ex.message); }
    setSaving(false);
  }

  const edit = (i, patch) => { setCues((cs) => cs.map((c, j) => (j === i ? { ...c, ...patch } : c))); setDirty(true); };
  const add = (kind) => {
    const last = cues[cues.length - 1];
    setCues((cs) => [...cs, { id: undefined, kind, title: "", latex: "", points: [], t: last?.t || 0,
                               steps: kind === "derivation" ? [{ latex: "", note: "" }] : undefined,
                               tText: mmss(last?.t || 0), moved: true }]);
    setDirty(true);
  };

  return (
    <div style={{ background: "#0B1622", border: "1px solid #1E3448", borderRadius: 8, padding: "10px 14px",
                  marginBottom: 10, fontSize: "0.82rem" }}>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
        <b style={{ color: "#C8B89A" }}>🧑‍🏫 Board for this lecture</b>
        <span style={{ marginLeft: "auto" }} />
        <button className="btn btn-secondary" style={{ padding: "3px 10px", fontSize: "0.75rem" }} onClick={onClose}>✖ Close</button>
      </div>
      <div style={{ ...muted, marginBottom: 8 }}>
        The AI writes a short summary for each section and every important formula, each at the point of the lecture
        where it belongs. In class they appear on every screen as the recording reaches them.
        {data && !record.audio_path && " Record the 🎙️ Teacher voice first to see the times."}
        {data?.audio_seconds && !data.exact_timing && " Times are estimated from the text (re-record the voice for exact times)."}
        {data && (data.youtube_ready
          ? " 📺 The AI also picks a few YouTube videos where a demonstration helps; in class you can show one to everyone."
          : " 📺 To add YouTube videos automatically, set YOUTUBE_API_KEY on the server (you can still paste links with + Video).")}
      </div>
      {data?.video_note && <div style={{ ...muted, marginBottom: 6 }}>📺 Last time: {data.video_note}</div>}
      {data && !progress && <BoardRunDetails data={data} />}
      {!data && !err && <div className="spinner">Loading…</div>}
      {progress && <div className="spinner">{progress}</div>}
      {err && <div className="embed-status-error">⚠️ {err}</div>}
      {data && !progress && (
        <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginBottom: 8 }}>
          <button className="btn" style={{ padding: "5px 14px", fontSize: "0.8rem" }} onClick={make} disabled={!model}>
            {cues.length ? "↻ Write again" : "✨ Write the board"}
          </button>
          <span style={muted}>with {model ? model.split(":").pop() : "— choose a Model in the side panel"} · charged to you</span>
          {cues.length > 0 && (
            <>
              <button className="btn btn-secondary" style={{ padding: "5px 12px", fontSize: "0.78rem", marginLeft: "auto" }} onClick={() => add("summary")}>+ Summary</button>
              <button className="btn btn-secondary" style={{ padding: "5px 12px", fontSize: "0.78rem" }} onClick={() => add("formula")}>+ Formula</button>
              <button className="btn btn-secondary" style={{ padding: "5px 12px", fontSize: "0.78rem" }} onClick={() => add("derivation")}>+ Derivation</button>
              <button className="btn btn-secondary" style={{ padding: "5px 12px", fontSize: "0.78rem" }} onClick={() => add("video")}>+ Video</button>
              <button className="btn" style={{ padding: "5px 14px", fontSize: "0.8rem" }} onClick={save} disabled={!dirty || saving}>
                {saving ? "Saving…" : "💾 Save board"}
              </button>
            </>
          )}
        </div>
      )}
      {cues.map((c, i) => (
        <div key={c.id || `new${i}`} style={{ display: "flex", gap: 10, padding: "8px 0", borderTop: "1px solid #1E3448" }}>
          <div style={{ width: 86, flexShrink: 0 }}>
            <input type="text" value={c.tText} title="When it appears (m:ss)"
                   onChange={(e) => edit(i, { tText: e.target.value })} style={{ padding: "4px 6px", fontSize: "0.8rem" }} />
            <div style={{ ...muted, fontSize: "0.68rem", marginTop: 2 }}>
              {{ formula: "Formula", video: "📺 Video", note: "Note", derivation: "Derivation" }[c.kind] || "Summary"}{c.moved ? " · set by you" : c.found === false ? " · place guessed" : ""}
            </div>
          </div>
          <div style={{ flex: 1, minWidth: 0 }}>
            <ItemFields item={c} onChange={(it) => edit(i, it)} />
          </div>
          <button className="btn btn-secondary" title="Delete" style={{ padding: "2px 8px", height: 28, color: "#F87171" }}
                  onClick={() => { setCues((cs) => cs.filter((_, j) => j !== i)); setDirty(true); }}>🗑️</button>
        </div>
      ))}
    </div>
  );
}
