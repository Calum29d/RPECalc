// The recorder on a lift page: enter weight and reps, Start recording / Stop,
// a running timer, then the saved set: rate how hard it felt, see its bar
// speed graphs, correct its weight and reps, or discard it. The Pi does the actual
// tracking (see /api/sets/*); this page only starts it, stops it and shows results.

const recorder = document.getElementById("recorder");
const LIFT = recorder.dataset.lift;               // "squat"
const LIFT_NAME = recorder.dataset.liftName;      // "Squat"

const $ = (id) => document.getElementById(id);
const el = {
  status: $("rec-status"),
  time: $("rec-time"),
  load: $("rec-load"),
  summary: $("rec-summary"),
  lastSet: $("last-set"),
  edit: $("rec-edit"),
  hint: $("rec-hint"),
  error: $("rec-error"),
  start: $("rec-start"),
  stop: $("rec-stop"),
  discard: $("rec-discard"),
  editSave: $("edit-save"),
  editCancel: $("edit-cancel"),
  undoBar: $("undo-bar"),
  undo: $("undo-discard"),
  details: $("set-details"),
  weight: $("weight"),
  reps: $("reps"),
  results: $("results"),
  ratingButtons: [...document.querySelectorAll(".rating-option")],
  ratingCompare: $("rating-compare"),
  fixReps: $("fix-reps"),
};

// --- Weight and reps ------------------------------------------------------------

// emptyStart: what + gives on an empty box (an empty bar, or 1 rep).
const LIMITS = {
  weight: { min: 0.5, max: 500, emptyStart: 20, message: "Weight must be between 0.5 and 500 kg." },
  reps: { min: 1, max: 30, emptyStart: 1, message: "Reps must be between 1 and 30." },
};
const storageKey = (field) => `rpecalc.${LIFT}.${field}`;

function fieldValid(field) {
  const value = Number(el[field].value);
  const { min, max } = LIMITS[field];
  const whole = field === "reps" ? Number.isInteger(value) : true;
  return el[field].value !== "" && whole && value >= min && value <= max;
}

function readDetails() {
  return {
    weight: parseFloat(el.weight.value),
    reps: parseInt(el.reps.value, 10),
    valid: fieldValid("weight") && fieldValid("reps"),
  };
}

// An empty box isn't an error (the placeholder shows it's empty); a value
// that can't be right is, and says why right under the box.
function showFieldErrors() {
  for (const field of ["weight", "reps"]) {
    const bad = el[field].value !== "" && !fieldValid(field);
    const message = $(`${field}-error`);
    message.textContent = bad ? LIMITS[field].message : "";
    message.hidden = !bad;
    el[field].closest(".stepper-control").classList.toggle("is-invalid", bad);
    el[field].setAttribute("aria-invalid", String(bad));
  }
}

function refreshButtons() {
  const { valid } = readDetails();
  if (recorder.dataset.state === "idle") el.start.disabled = !valid;
  el.editSave.disabled = !valid;
}

// Remember the last weight and reps for each lift, so the next set starts
// from them (most sets repeat the previous one).
for (const field of ["weight", "reps"]) {
  const saved = localStorage.getItem(storageKey(field));
  if (saved) el[field].value = saved;
  el[field].addEventListener("input", () => { showFieldErrors(); refreshButtons(); });
}

function applyStep(button, multiplier = 1) {
  const field = button.dataset.target;
  const input = el[field];
  const { min, max, emptyStart } = LIMITS[field];
  const step = parseFloat(button.dataset.step) * multiplier;
  const current = parseFloat(input.value);
  let next = Number.isNaN(current) ? emptyStart : current + step;
  next = Math.min(max, Math.max(min, next));
  input.value = String(Math.round(next * 10) / 10);
  showFieldErrors();
  refreshButtons();
}

// Tap to step once; hold to repeat, speeding up to 4 steps at a time
// (10 kg) so a big change doesn't take dozens of taps.
const HOLD_DELAY_MS = 400;
const REPEAT_MS = 90;
const SPEED_UP_AFTER = 8;

document.querySelectorAll(".step").forEach((button) => {
  let delay = null;
  let repeat = null;
  const release = () => {
    clearTimeout(delay);
    clearInterval(repeat);
    delay = repeat = null;
  };
  button.addEventListener("pointerdown", (event) => {
    if (event.button !== 0) return;
    applyStep(button);
    let count = 0;
    delay = setTimeout(() => {
      repeat = setInterval(() => {
        count += 1;
        const fast = button.dataset.target === "weight" && count > SPEED_UP_AFTER;
        applyStep(button, fast ? 4 : 1);
      }, REPEAT_MS);
    }, HOLD_DELAY_MS);
  });
  ["pointerup", "pointerleave", "pointercancel"].forEach((type) => button.addEventListener(type, release));
  // Keyboard (Enter/Space) clicks have detail 0; pointer taps were handled above.
  button.addEventListener("click", (event) => { if (event.detail === 0) applyStep(button); });
  button.addEventListener("contextmenu", (event) => event.preventDefault());
});

function formatWeight(kg) {
  return `${Number(kg).toLocaleString(undefined, { maximumFractionDigits: 1 })} kg`;
}
function describeLoad(set) {
  if (set.weight_kg == null || set.reps == null) return "";
  return `${formatWeight(set.weight_kg)} × ${set.reps}`;
}

// RPE is in half points, so "8" or "8.5", never "8.0".
function formatRpe(value) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

// --- Showing each state ------------------------------------------------------

let timerStart = null;   // performance.now() value at which the set began
let ticker = null;
let currentSet = null;   // the saved set on screen, as the Pi described it
let discardedSet = null; // the set an Undo would bring back

function setState(state) {
  recorder.dataset.state = state;
  recorder.dataset.editing = "false";
  el.start.hidden = state === "tracking";
  el.stop.hidden = state !== "tracking";
  el.discard.hidden = state !== "saved";
  el.edit.hidden = state !== "saved";
  el.editSave.hidden = el.editCancel.hidden = true;
  el.details.hidden = state === "tracking" || state === "saved";
  el.results.hidden = state !== "saved";
  el.start.disabled = state === "starting" || (state === "idle" && !readDetails().valid);
  if (state !== "idle") el.undoBar.hidden = true;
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
  currentSet = null;
  setState("idle");
  el.start.textContent = "Start recording";
  showFieldErrors();
}

function showTracking(status) {
  setState("tracking");
  if (status.lift === LIFT) {
    el.status.textContent = "Recording";
    el.load.textContent = describeLoad(status);
    el.summary.textContent =
      "Film the set in your camera app, then come back and tap Stop. " +
      "If you forget, it stops on its own after 5 minutes.";
  } else {
    // A set for another lift is running (started from another page or phone).
    el.status.textContent = `Recording a ${status.lift} set`;
    el.load.textContent = describeLoad(status);
    el.summary.textContent = `Stop it before recording ${LIFT_NAME.toLowerCase()}.`;
  }
  startTimer(status.elapsed_s);
  showError(null);
}

// "2026-12-12_16-48-33.csv" -> "16:48"
function timeFromFile(file) {
  const match = /_(\d{2})-(\d{2})-\d{2}/.exec(file || "");
  return match ? `${match[1]}:${match[2]}` : null;
}

function renderSummary(set) {
  const started = timeFromFile(set.file);
  const why = {
    "time limit": "Stopped automatically after 5 minutes.",
    "sensor error": "Stopped early because the sensor stopped answering.",
  }[set.stopped_by];
  el.load.textContent = describeLoad(set) || "No weight or reps";
  const timing = [
    set.duration_s != null && `Took ${formatDuration(set.duration_s)}`,
    started && `started ${started}`,
  ].filter(Boolean).join(", ");
  el.summary.textContent = [
    timing && `${timing.charAt(0).toUpperCase()}${timing.slice(1)}.`,
    why,
  ].filter(Boolean).join(" ");
}

// The "Last set" line under the lift's name, kept up to date for the next set.
// lastSetBefore is what it said before the set on screen, for a discard.
let lastSetFile = null;
let lastSetBefore = el.lastSet ? el.lastSet.textContent : "";
function renderLastSet(set) {
  const load = describeLoad(set);
  if (!el.lastSet || !load) return;
  if (set.file !== lastSetFile) {
    lastSetBefore = el.lastSet.textContent;
    lastSetFile = set.file;
  }
  const rpe = set.reported_rpe != null ? `RPE ${formatRpe(set.reported_rpe)}` : "not rated";
  el.lastSet.textContent = `Last set ${load}, ${rpe}`;
}

function renderRating(set) {
  const rated = set.reported_rpe;
  el.ratingButtons.forEach((button) => {
    button.setAttribute("aria-pressed", String(Number(button.dataset.rpe) === rated));
  });
  el.ratingCompare.textContent = rated != null
    ? `You said ${formatRpe(rated)}.`
    : "You haven't rated this set.";
}

function showFinished(set, status = "Set saved") {
  stopTimer();
  if (!set.file) {
    // Nothing was saved, e.g. the sensor stopped answering.
    showIdle();
    showError(set.error || "The set wasn't saved.");
    return;
  }
  currentSet = set;
  setState("saved");
  el.status.textContent = status;
  renderSummary(set);
  renderRating(set);
  renderLastSet(set);
  el.start.textContent = "Record another set";
  showError(null);
  Charts.renderResults(set.analysis);
  renderFixReps(set);
}

// More reps found than entered: offer to correct the count in one tap, so
// the saved set is right. Only offered this way round: when fewer are found,
// the sensor may have missed some, so the lifter checks it with Edit instead.
function repsFound(set) {
  return set.analysis && set.analysis.reps ? set.analysis.reps.length : 0;
}
function renderFixReps(set) {
  const found = repsFound(set);
  const offer = set.reps != null && found > set.reps && found <= LIMITS.reps.max;
  el.fixReps.hidden = !offer;
  if (offer) el.fixReps.textContent = `Change to ${found} reps`;
}

// Correcting a saved set: show the weight and reps again, filled in.
function startEditing() {
  recorder.dataset.editing = "true";
  el.status.textContent = "Edit this set";
  el.weight.value = currentSet.weight_kg ?? "";
  el.reps.value = currentSet.reps ?? "";
  showFieldErrors();
  el.details.hidden = false;
  el.results.hidden = true;
  el.fixReps.hidden = true;
  el.edit.hidden = el.start.hidden = el.discard.hidden = true;
  el.editSave.hidden = el.editCancel.hidden = false;
  refreshButtons();
  el.weight.focus();
}

function stopEditing() {
  showFinished(currentSet);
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

const CANT_REACH = "Can't reach the Pi. Check that your phone is on the Pi's Wi-Fi.";
const setUrl = (set, action = "") =>
  `/api/sets/${encodeURIComponent(set.lift)}/${encodeURIComponent(set.file)}${action}`;

el.start.addEventListener("click", async () => {
  if (recorder.dataset.state === "saved") {   // "Record another set"
    if (currentSet && currentSet.reported_rpe == null) {
      localStorage.setItem(storageKey("leftUnrated"), currentSet.file);
    }
    showIdle();
    return;
  }
  const { weight, reps, valid } = readDetails();
  if (!valid) {
    showFieldErrors();
    return;
  }
  localStorage.setItem(storageKey("weight"), String(weight));
  localStorage.setItem(storageKey("reps"), String(reps));

  setState("starting");
  el.status.textContent = "Starting…";
  showError(null);
  try {
    const { ok, status, data } = await api("/api/sets/start", {
      method: "POST",
      body: JSON.stringify({ lift: LIFT, weight_kg: weight, reps, ...phoneTime() }),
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

// Saves a change to the set on screen and shows the Pi's updated copy.
async function patchSet(changes) {
  try {
    const { ok, data } = await api(setUrl(currentSet), {
      method: "PATCH",
      body: JSON.stringify(changes),
    });
    if (!ok) {
      showError(data.error || "Couldn't save that change.");
      return false;
    }
    // Keep the timing details the Pi only reports right after a set.
    showFinished({ ...currentSet, ...data });
    return true;
  } catch {
    showError(CANT_REACH);
    return false;
  }
}

el.ratingButtons.forEach((button) => {
  button.addEventListener("click", () => {
    const value = Number(button.dataset.rpe);
    const clear = currentSet.reported_rpe === value;   // tap again to clear
    renderRating({ ...currentSet, reported_rpe: clear ? null : value });   // instant feedback
    patchSet({ reported_rpe: clear ? null : value }).then((saved) => {
      if (!saved) renderRating(currentSet);   // show what's actually saved
    });
  });
});

el.fixReps.addEventListener("click", async () => {
  el.fixReps.disabled = true;
  await patchSet({ reps: repsFound(currentSet) });
  el.fixReps.disabled = false;
});

el.edit.addEventListener("click", startEditing);
el.editCancel.addEventListener("click", stopEditing);
el.editSave.addEventListener("click", async () => {
  const { weight, reps, valid } = readDetails();
  if (!valid) return;
  el.editSave.disabled = true;
  if (await patchSet({ weight_kg: weight, reps })) {
    localStorage.setItem(storageKey("weight"), String(weight));
    localStorage.setItem(storageKey("reps"), String(reps));
  }
  el.editSave.disabled = false;
});

el.discard.addEventListener("click", async () => {
  const set = currentSet;
  try {
    const { ok, data } = await api(setUrl(set, "/discard"), { method: "POST" });
    if (!ok) {
      showError(data.error || "Couldn't discard the set.");
      return;
    }
    discardedSet = set;
    if (el.lastSet) el.lastSet.textContent = lastSetBefore;
    lastSetFile = null;
    showIdle();
    el.undoBar.hidden = false;
    el.undo.focus();
  } catch {
    showError(CANT_REACH);
  }
});

el.undo.addEventListener("click", async () => {
  if (!discardedSet) return;
  try {
    const { ok, data } = await api(setUrl(discardedSet, "/restore"), { method: "POST" });
    if (!ok) {
      showError(data.error || "Couldn't bring the set back.");
      return;
    }
    showFinished({ ...discardedSet, ...data });
    discardedSet = null;
  } catch {
    showError(CANT_REACH);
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

// Reopen today's latest set if it hasn't been rated, so a reload or the
// phone closing the page after Stop doesn't lose the chance to rate it.
// A set left unrated on purpose (Record another set) isn't reopened.
async function reopenUnrated() {
  if (recorder.dataset.state !== "idle") return;
  try {
    const { ok, data } = await api(`/api/sets/${LIFT}/unrated`);
    const set = ok && data.set;
    if (!set || set.file === localStorage.getItem(storageKey("leftUnrated"))) return;
    if (recorder.dataset.state === "idle") showFinished(set, "Your last set");
  } catch {
    // Not worth an error: the page works without it.
  }
}

showIdle();
sync().then(reopenUnrated);
setInterval(sync, 2000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) sync();
});
