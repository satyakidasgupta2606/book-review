// 👩‍🏫 The animated teacher in a class: a drawn teacher beside a chalkboard who talks while the
// lecture plays and writes each board item (summary, formula, video) in chalk when the lecture
// reaches it — then turns back to the class. Everything follows the lecture's own audio clock,
// so it pauses, jumps and stays in step on every screen. No extra cost: it uses the board and
// voice the lecture already has.
//
// Each viewer can pick the look (woman / man) or hide the teacher; the choice is kept in this browser.
import { useEffect, useMemo, useRef, useState } from "react";
import { Formula } from "./Board";

const LOOK_KEY = "br_class_teacher";          // localStorage: "woman" | "man" | "hidden"
const FRAME_MS = 40;                          // redraw about 25 times a second
const WRITE_SECONDS_PER_CHAR = 0.06;          // how fast the chalk writes
const WRITE_MIN_SECONDS = 1.5;
const WRITE_MAX_SECONDS = 9;
const BLINK_EVERY = 3.7;                      // seconds between blinks
const BLINK_FOR = 0.13;
const CHALK = "#F4F1E8";
const DERIVATION_LINES_ON_BOARD = 5;          // newest lines of a long derivation kept in view
const CHALK_FONT = `"Segoe Print", "Bradley Hand", "Comic Sans MS", "Chalkboard SE", cursive`;

const SKIN = "#C68A5E";
const LOOKS = {
  woman: { hair: "#2B1B17", top: "#9E3B63", trim: "#E7B04A", glasses: false },
  man:   { hair: "#1F1A17", top: "#2F5D8A", trim: "#DDE6EE", glasses: true },
};

function useLook() {
  const [look, setLook] = useState(() => {
    try { return localStorage.getItem(LOOK_KEY) || "woman"; } catch { return "woman"; }
  });
  const save = (v) => { setLook(v); try { localStorage.setItem(LOOK_KEY, v); } catch { /* private mode */ } };
  return [look, save];
}

// Reads the lecture player every frame: where it is and whether it is playing.
function useClock(audioRef) {
  const [f, setF] = useState({ t: 0, playing: false, clock: 0 });
  useEffect(() => {
    let id, last = 0;
    const loop = (ts) => {
      if (ts - last >= FRAME_MS) {
        last = ts;
        const a = audioRef.current;
        setF({ t: a?.currentTime || 0, playing: Boolean(a && !a.paused && !a.ended), clock: ts / 1000 });
      }
      id = requestAnimationFrame(loop);
    };
    id = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(id);
  }, [audioRef]);
  return f;
}

// Mouth opening 0..1 while speaking: overlapping "syllable" waves with short breaths between phrases.
function mouthOpen(clock) {
  const phrase = (Math.sin(clock * 2 * Math.PI * 0.33) + 1) / 2;      // slow: phrases and pauses
  if (phrase < 0.12) return 0;
  const syl = Math.sin(clock * 2 * Math.PI * 4.2) * 0.6 + Math.sin(clock * 2 * Math.PI * 6.7 + 1.3) * 0.4;
  return Math.max(0, Math.min(1, syl));
}

const i0 = (a, b) => (a ?? b ?? 0);

const textLength = (c) =>
  c.kind === "formula" ? (c.latex || "").length * 0.6 + (c.title || "").length
    : c.kind === "video" ? (c.title || "").length
    : (c.title || "").length + (c.points || []).join(" ").length;

const writeSeconds = (c) =>
  Math.min(WRITE_MAX_SECONDS, Math.max(WRITE_MIN_SECONDS, textLength(c) * WRITE_SECONDS_PER_CHAR));

// ── the teacher (SVG) ──────────────────────────────────────────────────────

function Teacher({ look, pose, open, blink, bob, clock }) {
  const L = LOOKS[look] || LOOKS.woman;
  // Right arm (towards the board) angle around the shoulder: talking waves a little,
  // writing reaches up to the board, pointing reaches out.
  const arm = pose === "write" ? -112 + Math.sin(clock * 9) * 6
    : pose === "point" ? -68
    : -8 + Math.sin(clock * 1.7) * (open > 0 ? 7 : 2);
  const lookX = pose === "talk" ? 0 : 2.5;                // eyes towards the board
  const headTurn = pose === "talk" ? 0 : 3;
  const eyeRy = blink ? 0.4 : 4;
  return (
    <svg viewBox="0 0 200 300" width="100%" height="100%" role="img" aria-label="The teacher">
      {/* long hair behind the head (woman) */}
      {look === "woman" && (
        <path d="M60 108 Q58 60 100 58 Q142 60 140 108 L146 190 Q100 204 54 190 Z" fill={L.hair} />
      )}
      {/* body */}
      <path d="M64 176 Q100 160 136 176 L150 300 L50 300 Z" fill={L.top} />
      <path d="M88 168 L100 192 L112 168" fill="none" stroke={L.trim} strokeWidth="4" strokeLinejoin="round" />
      <rect x="90" y="142" width="20" height="26" rx="8" fill={SKIN} />
      {/* left arm, resting */}
      <path d="M66 180 Q50 228 60 270" stroke={L.top} strokeWidth="18" strokeLinecap="round" fill="none" />
      <circle cx="60" cy="272" r="9" fill={SKIN} />
      {/* right arm with chalk */}
      <g transform={`rotate(${arm} 134 182)`}>
        <path d="M134 182 L134 238" stroke={L.top} strokeWidth="18" strokeLinecap="round" />
        <circle cx="134" cy="244" r="9" fill={SKIN} />
        <rect x="131" y="250" width="6" height="14" rx="2" fill={CHALK} />
      </g>
      {/* head */}
      <g transform={`translate(${headTurn} ${bob})`}>
        <circle cx="100" cy="108" r="38" fill={SKIN} />
        <ellipse cx="62" cy="112" rx="5" ry="8" fill={SKIN} />
        <ellipse cx="138" cy="112" rx="5" ry="8" fill={SKIN} />
        {look === "woman" ? (
          <>
            <path d="M62 104 Q64 66 100 66 Q136 66 138 104 Q124 82 100 84 Q80 84 62 104 Z" fill={L.hair} />
            <circle cx="100" cy="66" r="13" fill={L.hair} />
          </>
        ) : (
          <path d="M63 100 Q62 68 100 66 Q138 68 137 100 Q130 84 112 82 Q96 88 78 84 Q68 88 63 100 Z" fill={L.hair} />
        )}
        {/* eyebrows */}
        <path d={`M${82 + lookX} 96 q6 -4 12 0`} stroke={L.hair} strokeWidth="2.5" fill="none" strokeLinecap="round" />
        <path d={`M${106 + lookX} 96 q6 -4 12 0`} stroke={L.hair} strokeWidth="2.5" fill="none" strokeLinecap="round" />
        {/* eyes */}
        <ellipse cx={88 + lookX} cy="106" rx="4" ry={eyeRy} fill="#1B1412" />
        <ellipse cx={112 + lookX} cy="106" rx="4" ry={eyeRy} fill="#1B1412" />
        {L.glasses && (
          <g stroke="#3B3B3B" strokeWidth="2" fill="none">
            <circle cx={88 + lookX} cy="106" r="9" />
            <circle cx={112 + lookX} cy="106" r="9" />
            <path d={`M${97 + lookX} 106 h6`} />
          </g>
        )}
        {/* nose */}
        <path d={`M${100 + lookX} 110 q-3 8 2 10`} stroke="#9C6A46" strokeWidth="2" fill="none" strokeLinecap="round" />
        {/* mouth: open while speaking, a smile when quiet */}
        {open > 0.05 ? (
          <ellipse cx={100 + lookX / 2} cy="128" rx={7 + open * 2} ry={1.5 + open * 6} fill="#6E2A2A" />
        ) : (
          <path d={`M${92 + lookX / 2} 126 q8 6 16 0`} stroke="#6E2A2A" strokeWidth="2.5" fill="none" strokeLinecap="round" />
        )}
      </g>
    </svg>
  );
}

// ── the chalkboard ─────────────────────────────────────────────────────────

// Text written so far: the first `n` characters across the title and the points.
function ChalkText({ c, progress }) {
  const lines = [c.title, ...(c.points || []).map((p) => `• ${p}`)].filter(Boolean);
  let left = Math.floor(progress * lines.join("").length);
  return (
    <div>
      {lines.map((ln, i) => {
        const shown = ln.slice(0, Math.max(0, left));
        left -= ln.length;
        if (!shown) return null;
        return (
          <div key={i} style={{ fontSize: i === 0 && c.title ? "1.35rem" : "1.08rem", fontWeight: i === 0 && c.title ? 700 : 400,
                                margin: i === 0 ? "0 0 8px" : "3px 0", textDecoration: i === 0 && c.title ? "underline" : "none",
                                textUnderlineOffset: 6 }}>
            {shown}{shown.length < ln.length && <Chalk />}
          </div>
        );
      })}
    </div>
  );
}

const Chalk = () => (
  <span aria-hidden style={{ display: "inline-block", width: 7, height: 18, background: CHALK, borderRadius: 2,
                             transform: "rotate(28deg) translateY(3px)", marginLeft: 3, boxShadow: "0 0 4px #fff8" }} />
);

// A derivation: finished lines stay; the newest is being written (`progress`).
function DerivationContent({ c, shown, progress }) {
  return (
    <div>
      {c.title && <div style={{ fontSize: "1.2rem", fontWeight: 700, marginBottom: 10, textDecoration: "underline",
                                textUnderlineOffset: 6 }}>{c.title}</div>}
      {shown > DERIVATION_LINES_ON_BOARD && (
        <div style={{ fontSize: "0.8rem", opacity: 0.6 }}>… {shown - DERIVATION_LINES_ON_BOARD} line(s) above — see the board list below</div>
      )}
      {c.steps.slice(0, shown).map((st, i) => {
        if (i < shown - DERIVATION_LINES_ON_BOARD) return null;
        const last = i === shown - 1;
        const p = last ? progress : 1;
        return (
          <div key={i} className="tight-katex" style={{ display: "flex", alignItems: "center", gap: 16, margin: "2px 0", fontSize: "1.2rem" }}>
            <div style={{ position: "relative", display: "inline-block", maxWidth: "80%" }}>
              <div style={{ clipPath: `inset(0 ${100 - p * 100}% 0 0)`, overflowX: "auto", color: CHALK }}>
                <Formula latex={st.latex} />
              </div>
              {p < 1 && <span style={{ position: "absolute", left: `${p * 100}%`, top: "30%" }}><Chalk /></span>}
            </div>
            {st.note && p >= 1 && <span style={{ fontSize: "0.9rem", opacity: 0.85 }}>← {st.note}</span>}
          </div>
        );
      })}
    </div>
  );
}

function BoardContent({ c, progress, title, shown }) {
  if (!c) {
    return <div style={{ fontSize: "1.3rem", opacity: 0.9 }}>Today: {title}</div>;
  }
  if (c.kind === "derivation") return <DerivationContent c={c} shown={shown} progress={progress} />;
  if (c.kind === "formula") {
    const titleShare = c.title ? 0.25 : 0;
    const tp = Math.min(1, progress / (titleShare || 1));
    const fp = Math.max(0, (progress - titleShare) / (1 - titleShare));
    return (
      <div>
        {c.title && <div style={{ fontSize: "1.2rem", fontWeight: 700, marginBottom: 14 }}>
          {c.title.slice(0, Math.ceil(tp * c.title.length))}</div>}
        {fp > 0 && (
          <div style={{ position: "relative", display: "inline-block", maxWidth: "100%", fontSize: "1.45rem" }}>
            <div style={{ clipPath: `inset(0 ${100 - fp * 100}% 0 0)`, overflowX: "auto", color: CHALK }}>
              <Formula latex={c.latex} />
            </div>
            {fp < 1 && <span style={{ position: "absolute", left: `${fp * 100}%`, top: "30%" }}><Chalk /></span>}
          </div>
        )}
      </div>
    );
  }
  if (c.kind === "video") {
    return (
      <div>
        <div style={{ fontSize: "1.15rem", marginBottom: 10 }}>📺 {c.title.slice(0, Math.ceil(progress * c.title.length))}</div>
        {progress >= 1 && c.video_id && (
          <img src={`https://i.ytimg.com/vi/${c.video_id}/mqdefault.jpg`} alt=""
               style={{ width: 200, borderRadius: 6, border: `2px solid ${CHALK}55` }} />
        )}
      </div>
    );
  }
  return <ChalkText c={c} progress={progress} />;
}

// ── the stage ──────────────────────────────────────────────────────────────

export function TeacherStage({ audioRef, cues, title, videoOpen }) {
  const [look, setLook] = useLook();
  const f = useClock(audioRef);
  const sorted = useMemo(() => [...(cues || [])].sort((a, b) => (a.t || 0) - (b.t || 0)), [cues]);
  const current = useMemo(() => {
    let cur = null;
    for (const c of sorted) { if ((c.t || 0) <= f.t + 0.25) cur = c; else break; }
    return cur;
  }, [sorted, f.t]);
  // A derivation is written line by line: the newest line reached is the one being written.
  let shown = 0, progress = 1;
  if (current?.kind === "derivation") {
    const steps = current.steps || [];
    shown = Math.max(1, steps.filter((st, i) => i === 0 || (st.t ?? current.t) <= f.t + 0.25).length);
    const st = steps[shown - 1] || {};
    const from = i0(st.t, current.t);
    progress = Math.max(0, Math.min(1, (f.t - from) / writeSeconds({ kind: "formula", latex: st.latex || "", title: "" })));
  } else if (current) {
    progress = Math.max(0, Math.min(1, (f.t - (current.t || 0)) / writeSeconds(current)));
  }
  const writing = Boolean(current) && progress < 1;
  const pose = videoOpen ? "point" : writing ? "write" : "talk";
  const open = f.playing && !videoOpen ? mouthOpen(f.clock) : 0;
  const blink = f.clock % BLINK_EVERY < BLINK_FOR;
  const bob = f.playing ? Math.sin(f.clock * 1.6) * 1.3 : 0;
  const count = sorted.filter((c) => (c.t || 0) <= f.t + 0.25).length;

  const picker = (
    <select value={look} onChange={(e) => setLook(e.target.value)} title="How the teacher looks on your screen"
            style={{ width: "auto", padding: "2px 6px", fontSize: "0.75rem" }}>
      <option value="woman">👩‍🏫 Woman teacher</option>
      <option value="man">👨‍🏫 Man teacher</option>
      <option value="hidden">Hide teacher</option>
    </select>
  );
  if (look === "hidden") {
    return <div style={{ textAlign: "right", marginBottom: 8 }}>{picker}</div>;
  }
  return (
    <div className="book-card" style={{ padding: 12, marginBottom: 14 }}>
      <div style={{ display: "flex", gap: 12, alignItems: "stretch", flexWrap: "wrap" }}>
        <div style={{ flex: "0 0 150px", height: 225, alignSelf: "flex-end" }}>
          <Teacher look={look} pose={pose} open={open} blink={blink} bob={bob} clock={f.clock} />
        </div>
        <div style={{ flex: "1 1 320px", minHeight: 225, position: "relative", borderRadius: 10,
                      border: "10px solid #6B4A2B", background: "radial-gradient(ellipse at 30% 30%, #2E5A46, #1C3B2E 75%)",
                      boxShadow: "inset 0 0 40px #0008", color: CHALK, fontFamily: CHALK_FONT,
                      padding: "18px 22px", overflow: "hidden", textShadow: "0 0 1px #fff9" }}>
          <BoardContent key={current?.id || "title"} c={current} progress={progress} title={title} shown={shown} />
          <div style={{ position: "absolute", right: 10, bottom: 6, fontSize: "0.72rem", opacity: 0.6, fontFamily: "inherit" }}>
            {sorted.length ? `${count} / ${sorted.length}` : ""}
          </div>
        </div>
      </div>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginTop: 6 }}>
        <span style={{ color: "#7A8FA6", fontSize: "0.75rem" }}>
          {videoOpen ? "The teacher is showing a video." : writing ? "Writing on the board…" : f.playing ? "Teaching…" : "Paused."}
          {" "}Earlier board items are listed below.
        </span>
        {picker}
      </div>
    </div>
  );
}
