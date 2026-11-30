// Polling pauses when nobody is looking, so a forgotten tab doesn't keep the Cloud Run
// instance alive (it is billed for as long as requests keep arriving) or use up Firestore reads.
//
//   Tab hidden            → polling stops; it refreshes straight away when the tab is shown again.
//   No activity for       → polling stops and a "Paused" bar appears; any mouse move, key or
//   POLL_IDLE_MINUTES       click resumes it.
//   Audio/video playing   → never paused (someone is listening); only slowed when the tab is hidden.
//   keepGoing() true      → never paused, only slowed (the teacher's live class).
// Background jobs keep running on the server either way; only the progress checks pause.

export const POLL_IDLE_MINUTES = 30;
export const POLL_SLOW_MS = 10_000;   // poll interval while slowed (hidden tab that must keep going)

const ACTIVITY_EVENTS = ["pointerdown", "pointermove", "keydown", "wheel", "touchstart", "scroll"];

let lastActivity = Date.now();
let started = false;
const wakeWaiters = new Set();      // resolve functions waiting for the user to come back
const pausedListeners = new Set();  // banner subscribers
let pausedCount = 0;                 // polls currently paused

function wakeAll() {
  for (const w of [...wakeWaiters]) w();
}

function noteActivity() {
  const wasIdle = isIdle();
  lastActivity = Date.now();
  if (wasIdle || wakeWaiters.size) wakeAll();
}

function start() {
  if (started || typeof window === "undefined") return;
  started = true;
  let last = 0;
  const onActivity = () => {
    const now = Date.now();
    if (now - last < 1000 && !wakeWaiters.size) return;   // throttle pointermove/scroll
    last = now;
    noteActivity();
  };
  ACTIVITY_EVENTS.forEach((e) => window.addEventListener(e, onActivity, { passive: true, capture: true }));
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) noteActivity();
  });
}

export function isHidden() {
  return typeof document !== "undefined" && document.hidden;
}

export function isIdle() {
  return Date.now() - lastActivity > POLL_IDLE_MINUTES * 60_000;
}

/** True while any audio or video element on the page is playing. */
export function mediaPlaying() {
  if (typeof document === "undefined") return false;
  return [...document.querySelectorAll("audio, video")].some((m) => !m.paused && !m.ended);
}

/** "run" | "slow" | "paused" for the next poll. */
export function pollMode({ keepGoing } = {}) {
  start();
  const mustContinue = mediaPlaying() || (keepGoing ? keepGoing() : false);
  if (mustContinue) return isHidden() || isIdle() ? "slow" : "run";
  if (isHidden() || isIdle()) return "paused";
  return "run";
}

function sleep(ms, signal) {
  return new Promise((resolve) => {
    if (signal?.aborted) return resolve();
    const t = setTimeout(done, ms);
    function done() {
      clearTimeout(t);
      signal?.removeEventListener("abort", done);
      resolve();
    }
    signal?.addEventListener("abort", done, { once: true });
  });
}

function setPaused(delta) {
  pausedCount = Math.max(0, pausedCount + delta);
  pausedListeners.forEach((fn) => fn(pausedCount > 0));
}

// Waits until the tab is visible and the user is active again (or the signal aborts).
function waitForWake(opts, signal) {
  return new Promise((resolve) => {
    let finished = false;
    let timer;
    const finish = () => {
      if (finished) return;
      finished = true;
      wakeWaiters.delete(check);
      clearInterval(timer);
      signal?.removeEventListener("abort", finish);
      setPaused(-1);
      resolve();
    };
    const check = () => { if (pollMode(opts) !== "paused") finish(); };
    setPaused(+1);
    wakeWaiters.add(check);
    signal?.addEventListener("abort", finish, { once: true });
    // Also re-check now and then: audio may start playing, or keepGoing() may change.
    timer = setInterval(check, 5000);
    check();
  });
}

/**
 * Wait before the next poll: the normal interval, longer while slowed, and for as long as it
 * takes the user to come back while paused. Resolves early (without waiting) if signal aborts.
 *   opts.keepGoing — () => boolean; while true the poll is slowed but never paused.
 */
export async function pollDelay(ms, opts = {}, signal) {
  await sleep(ms, signal);
  if (signal?.aborted) return;
  const mode = pollMode(opts);
  if (mode === "slow") await sleep(Math.max(0, POLL_SLOW_MS - ms), signal);
  else if (mode === "paused") await waitForWake(opts, signal);
}

/** Subscribe to "is any poll paused?" — returns an unsubscribe function. */
export function onPausedChange(fn) {
  pausedListeners.add(fn);
  fn(pausedCount > 0);
  return () => pausedListeners.delete(fn);
}

/** Resume paused polls now (the banner's button). */
export function resumePolling() {
  noteActivity();
}
