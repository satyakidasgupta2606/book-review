// Small bar shown while polling is paused because the user has been away (see constants/polling.js).
import { useEffect, useState } from "react";
import { POLL_IDLE_MINUTES, onPausedChange, resumePolling } from "../constants/polling";

export default function PollPausedBar() {
  const [paused, setPaused] = useState(false);
  useEffect(() => onPausedChange(setPaused), []);
  if (!paused || document.hidden) return null;
  return (
    <div
      role="status"
      style={{
        position: "fixed", left: "50%", bottom: 16, transform: "translateX(-50%)", zIndex: 1000,
        background: "#1F2A37", color: "#fff", borderRadius: 8, padding: "8px 14px",
        boxShadow: "0 4px 14px rgba(0,0,0,0.25)", fontSize: "0.85rem",
        display: "flex", alignItems: "center", gap: 12,
      }}
    >
      <span>⏸ Updates paused after {POLL_IDLE_MINUTES} minutes without activity.</span>
      <button className="btn" style={{ padding: "4px 12px" }} onClick={resumePolling}>
        Resume
      </button>
    </div>
  );
}
