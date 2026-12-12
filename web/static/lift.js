// The recorder on a lift page: Start recording / Stop, a running timer, and
// what happened to the set. The Pi does the actual tracking (see
// /api/sets/*); this page only starts it, stops it and shows its progress.

const recorder = document.getElementById("recorder");
const LIFT = recorder.dataset.lift;               // "squat"
const LIFT_NAME = recorder.dataset.liftName;      // "Squat"

const el = {
  status: document.getElementById("rec-status"),
  time: document.getElementById("rec-time"),
  hint: document.getElementById("rec-hint"),
  error: document.getElementById("rec-error"),
  start: document.getElementById("rec-start"),
  stop: document.getElementById("rec-stop"),
};

const HINTS = {
  idle: "Start recording, then open your camera to film the set. Tracking carries on while you film.",
  tracking: "Film the set with your camera, then come back and tap Stop.",
};

// --- Showing each state ------------------------------------------------------

let timerStart = null;   // performance.now() value at which the set began
let ticker = null;

function setState(state) {
  recorder.dataset.state = state;
  el.start.hidden = state === "tracking";
  el.stop.hidden = state !== "tracking";
  el.start.disabled = state === "starting";
}

function showError(message) {
  el.error.textContent = message || "";
  el.error.hidden = !message;
}

function formatDuration(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function startTimer(elapsedS) {
  timerStart = performance.now() - elapsedS * 1000;
  const render = () => {
    el.time.textContent = formatDuration((performance.now() - timerStart) / 1000);
  };
  render();
  clearInterval(ticker);
  ticker = setInterval(render, 250);
}

function stopTimer() {
  clearInterval(ticker);
  ticker = null;
}

function showIdle() {
  stopTimer();
  setState("idle");
  el.status.textContent = "Ready to record";
  el.time.textContent = "0:00";
  el.hint.textContent = HINTS.idle;
  el.start.textContent = "Start recording";
}

function showTracking(status) {
  setState("tracking");
  if (status.lift === LIFT) {
    el.status.textContent = "Recording";
    el.hint.textContent = HINTS.tracking;
  } else {
    // A set for another lift is running (started from another page or phone).
    el.status.textContent = `Recording a ${status.lift} set`;
    el.hint.textContent = `Stop it before recording ${LIFT_NAME.toLowerCase()}.`;
  }
  startTimer(status.elapsed_s);
  showError(null);
}

// "2026-12-12_16-48-33.csv" -> "16:48:33"
function timeFromFile(file) {
  const match = /_(\d{2})-(\d{2})-(\d{2})/.exec(file || "");
  return match ? `${match[1]}:${match[2]}:${match[3]}` : null;
}

function showFinished(set) {
  stopTimer();
  if (!set.file) {
    // Nothing was saved, e.g. the sensor stopped answering.
    showIdle();
    showError(set.error || "The set wasn't saved.");
    return;
  }
  setState("saved");
  el.status.textContent = "Set saved";
  el.time.textContent = formatDuration(set.duration_s);
  const started = timeFromFile(set.file);
  const why = {
    "time limit": "Stopped automatically after 5 minutes.",
    "sensor error": "Stopped early: the sensor stopped answering.",
  }[set.stopped_by];
  el.hint.textContent = [started && `Started at ${started}.`, why].filter(Boolean).join(" ");
  el.start.textContent = "Record another set";
  showError(null);
}

// --- Talking to the Pi --------------------------------------------------------

async function api(path, options = {}) {
  const response = await fetch(path, {
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  return { ok: response.ok, status: response.status, data };
}

const CANT_REACH = "Can't reach the Pi. Check your phone is on its Wi-Fi.";

el.start.addEventListener("click", async () => {
  setState("starting");
  el.status.textContent = "Starting…";
  showError(null);
  try {
    const { ok, status, data } = await api("/api/sets/start", {
      method: "POST",
      body: JSON.stringify({ lift: LIFT }),
    });
    if (ok || status === 409) {
      showTracking(data);   // 409: a set was already running; show that one
      if (!ok) showError(data.error);
    } else {
      showIdle();
      showError(data.error || "Couldn't start recording.");
    }
  } catch {
    showIdle();
    showError(CANT_REACH);
  }
});

el.stop.addEventListener("click", async () => {
  el.stop.disabled = true;
  try {
    const { ok, status, data } = await api("/api/sets/stop", { method: "POST" });
    if (ok) {
      showFinished(data);
    } else if (status === 409 && data.last_set) {
      showFinished(data.last_set);   // it had already stopped on its own
    } else {
      showError(data.error || "Couldn't stop recording.");
    }
  } catch {
    showError(CANT_REACH);
  } finally {
    el.stop.disabled = false;
  }
});

// Keep in step with the Pi: it may stop a set on its own (time limit, sensor
// error), and the phone pauses this page while you're in the camera app.
let wasTracking = false;

async function sync() {
  try {
    const { data } = await api("/api/sets/status");
    if (data.tracking) {
      if (!wasTracking || recorder.dataset.state !== "tracking") showTracking(data);
      else startTimer(data.elapsed_s);   // correct any drift
    } else if (wasTracking && data.last_set) {
      showFinished(data.last_set);
    }
    wasTracking = !!data.tracking;
  } catch {
    // Leave the screen as it is; the next sync will try again.
  }
}

sync();
setInterval(sync, 2000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) sync();
});
