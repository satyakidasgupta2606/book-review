// 🎬 Make / download a lecture video (MP4): the 🧑‍🏫 board written in chalk, in time with the
// 🎙️ teacher voice. Backend: app/core/lecture_video.py (no AI cost).
import { useState } from "react";
import { api, pollJob } from "../api/client";

const muted = { color: "#7A8FA6", fontSize: "0.8rem" };
const mmss = (s) => { s = Math.round(s || 0); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`; };

export function LectureVideoPanel({ record, onClose, onChanged }) {
  const [progress, setProgress] = useState("");
  const [err, setErr] = useState("");
  const [made, setMade] = useState(record.video_path ? record : null);
  const [downloading, setDownloading] = useState(false);
  const stale = made?.video_made_at && record.board_path && made.video_made_at < (record.board_edited_at || "");

  async function make() {
    setErr(""); setProgress("Starting…");
    try {
      const { job_id } = await api.makeLectureVideo(record.id);
      const job = await pollJob(job_id, (j) => j.progress?.label && setProgress(j.progress.label));
      if (job.status === "error") setErr(job.error || "The video couldn't be made.");
      else { setMade({ ...record, ...job.result }); onChanged?.(); }
    } catch (ex) { setErr(ex.message); }
    setProgress("");
  }

  async function download() {
    setDownloading(true); setErr("");
    try {
      const blob = await api.downloadLectureVideo(made.video_path);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = made.video_path.split("/").pop();
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (ex) { setErr(ex.message); }
    setDownloading(false);
  }

  return (
    <div style={{ background: "#0B1622", border: "1px solid #1E3448", borderRadius: 8, padding: "10px 14px",
                  marginBottom: 10, fontSize: "0.82rem" }}>
      <div style={{ display: "flex", alignItems: "center", marginBottom: 6 }}>
        <b style={{ color: "#C8B89A" }}>🎬 Lecture video</b>
        <button className="btn btn-secondary" style={{ padding: "3px 10px", fontSize: "0.75rem", marginLeft: "auto" }}
                onClick={onClose}>✖ Close</button>
      </div>
      <div style={{ ...muted, marginBottom: 8 }}>
        An MP4 of this lecture: the board written in chalk, item by item, while the teacher's voice plays — to share
        with students who missed class or upload to YouTube. No AI cost; it takes a few minutes for a long lecture.
        {!record.board_path && " Write the 🧑‍🏫 Board first."}
        {!record.audio_path && " Record the 🎙️ Teacher voice first."}
      </div>
      {progress && <div className="spinner">{progress}</div>}
      {err && <div className="embed-status-error" style={{ marginBottom: 6 }}>⚠️ {err}</div>}
      {!progress && (
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          {made?.video_path && (
            <button className="btn" onClick={download} disabled={downloading}>
              {downloading ? "Downloading…" : `⬇ Download MP4 (${(made.video_bytes / 1048576).toFixed(1)} MB · ${mmss(made.video_seconds)})`}
            </button>
          )}
          <button className={made?.video_path ? "btn btn-secondary" : "btn"} onClick={make}
                  disabled={!record.board_path || !record.audio_path}>
            {made?.video_path ? "↻ Make again" : "🎬 Make the video"}
          </button>
          {made?.video_made_at && <span style={muted}>Made {made.video_made_at.slice(0, 16).replace("T", " ")} UTC
            {stale ? " — the board has changed since: make it again to include the changes." : ""}</span>}
        </div>
      )}
    </div>
  );
}
