// 📺 A board video shown to the whole class (backend: classroom.video_control).
//   TeacherVideo — the teacher's YouTube player; play, pause and jumps are sent to everyone
//   StudentVideo — follows the teacher's player (no controls of its own, except sound)
import { useEffect, useRef, useState } from "react";
import { api } from "../api/client";

const muted = { color: "#7A8FA6", fontSize: "0.8rem" };
const SYNC_MS = 3000;          // teacher: heartbeat while playing (and to notice jumps)
const FOLLOW_MS = 1000;        // student: how often the player is checked against the teacher's
const DRIFT_PLAYING = 2;       // seconds a student's video may drift before it jumps
const DRIFT_PAUSED = 0.75;
const YT_PLAYING = 1, YT_PAUSED = 2, YT_ENDED = 0;

let ytReady = null;            // loads the YouTube IFrame API once per page
function loadYouTube() {
  if (window.YT?.Player) return Promise.resolve(window.YT);
  if (!ytReady) {
    ytReady = new Promise((resolve) => {
      const prev = window.onYouTubeIframeAPIReady;
      window.onYouTubeIframeAPIReady = () => { prev?.(); resolve(window.YT); };
      const s = document.createElement("script");
      s.src = "https://www.youtube.com/iframe_api";
      document.head.appendChild(s);
    });
  }
  return ytReady;
}

// A YouTube player in a 16:9 box. onReady(player), onState(code, player).
function YouTubeBox({ videoId, start = 0, controls, onReady, onState }) {
  const holder = useRef(null);
  const cb = useRef({ onReady, onState });
  cb.current = { onReady, onState };
  useEffect(() => {
    let player, alive = true;
    loadYouTube().then((YT) => {
      if (!alive || !holder.current) return;
      const el = document.createElement("div");
      holder.current.innerHTML = "";
      holder.current.appendChild(el);
      player = new YT.Player(el, {
        videoId, host: "https://www.youtube-nocookie.com", width: "100%", height: "100%",
        playerVars: { start: Math.floor(start), controls: controls ? 1 : 0, disablekb: controls ? 0 : 1,
                      rel: 0, modestbranding: 1, playsinline: 1, fs: 1 },
        events: {
          onReady: () => cb.current.onReady?.(player),
          onStateChange: (e) => cb.current.onState?.(e.data, player),
        },
      });
    });
    return () => { alive = false; try { player?.destroy(); } catch { /* already gone */ } };
  }, [videoId]);  // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <div style={{ position: "relative", paddingTop: "56.25%", background: "#000", borderRadius: 8, overflow: "hidden" }}>
      <div ref={holder} style={{ position: "absolute", inset: 0 }} />
    </div>
  );
}

const Frame = ({ video, children }) => (
  <div className="book-card" style={{ padding: 14, marginBottom: 14 }}>
    <div style={{ fontWeight: 700, color: "#C8B89A", marginBottom: 8 }}>
      📺 {video.title}{video.channel && <span style={muted}> · {video.channel}</span>}
    </div>
    {children}
  </div>
);

export function TeacherVideo({ code, video, onResumeLecture, onError }) {
  const player = useRef(null);
  const last = useRef({ t: video.position, playing: false });
  const send = (action) => {
    const t = player.current?.getCurrentTime?.() ?? 0;
    last.current = { t, playing: action === "play" || (action !== "pause" && last.current.playing) };
    api.classVideo(code, action, "", t).catch((ex) => onError?.(ex.message));
  };
  useEffect(() => {
    const id = setInterval(() => {
      const p = player.current;
      if (!p?.getPlayerState) return;
      const st = p.getPlayerState(), t = p.getCurrentTime();
      if (st === YT_PLAYING) send("sync");
      else if (Math.abs(t - last.current.t) > 1) send("seek");     // moved while paused
    }, SYNC_MS);
    return () => clearInterval(id);
  }, [code]);  // eslint-disable-line react-hooks/exhaustive-deps

  async function close(resume) {
    try { await api.classVideo(code, "close"); if (resume) onResumeLecture?.(); }
    catch (ex) { onError?.(ex.message); }
  }
  return (
    <Frame video={video}>
      <YouTubeBox videoId={video.video_id} start={video.position} controls
        onReady={(p) => { player.current = p; if (video.playing) p.playVideo(); }}
        onState={(st) => {
          if (st === YT_PLAYING) send("play");
          else if (st === YT_PAUSED) send("pause");
          else if (st === YT_ENDED) close(true);       // finished: back to the lecture for everyone
        }} />
      <div style={{ ...muted, margin: "8px 0" }}>
        Everyone sees this video — play, pause and jumps are mirrored to all students. When it ends, the lecture carries on.
      </div>
      <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
        <button className="btn" onClick={() => close(true)}>▶ Close video and resume the lecture</button>
        <button className="btn btn-secondary" onClick={() => close(false)}>⏹ Close video</button>
      </div>
    </Frame>
  );
}

export function StudentVideo({ video, clockOffset }) {
  const player = useRef(null);
  const [needsTap, setNeedsTap] = useState(false);
  const [mutedOn, setMutedOn] = useState(false);
  const vref = useRef(video);
  vref.current = video;

  useEffect(() => {
    const id = setInterval(() => {
      const p = player.current, v = vref.current;
      if (!p?.getPlayerState || !v) return;
      const now = Date.now() / 1000 + clockOffset;
      const target = Math.max(0, v.position + (v.playing ? now - v.updated_at : 0));
      const cur = p.getCurrentTime(), st = p.getPlayerState();
      if (v.playing) {
        if (Math.abs(cur - target) > DRIFT_PLAYING) p.seekTo(target, true);
        if (st !== YT_PLAYING) {
          p.playVideo();
          setTimeout(() => setNeedsTap(p.getPlayerState?.() !== YT_PLAYING && vref.current?.playing), 1500);
        } else setNeedsTap(false);
      } else {
        if (st === YT_PLAYING) p.pauseVideo();
        if (Math.abs(cur - target) > DRIFT_PAUSED) p.seekTo(target, true);
      }
    }, FOLLOW_MS);
    return () => clearInterval(id);
  }, [clockOffset]);

  return (
    <Frame video={video}>
      {/* No controls: the teacher's player leads. Clicks on the video are blocked so it can't be paused here. */}
      <div style={{ position: "relative" }}>
        <YouTubeBox videoId={video.video_id} start={video.position} controls={false}
          onReady={(p) => { player.current = p; }} />
        <div style={{ position: "absolute", inset: 0 }} />
      </div>
      <div style={{ display: "flex", gap: 10, alignItems: "center", marginTop: 8 }}>
        {needsTap && (
          <button className="btn" onClick={() => { player.current?.playVideo(); setNeedsTap(false); }}>▶ Tap to play the video</button>
        )}
        <button className="btn btn-secondary" onClick={() => {
          const p = player.current; if (!p) return;
          if (mutedOn) p.unMute(); else p.mute();
          setMutedOn(!mutedOn);
        }}>{mutedOn ? "🔇 Sound off" : "🔊 Sound on"}</button>
        <span style={muted}>The teacher controls the video.</span>
      </div>
    </Frame>
  );
}
