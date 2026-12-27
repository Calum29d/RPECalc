// Behaviour shared by every page: giving the Pi the time, the battery
// indicator, and the shut-down sheet on the dashboard.

// --- Time ----------------------------------------------------------------------

// Without internet the Pi doesn't know the time, so sets are dated by the phone.
function phoneTime() {
  // getTimezoneOffset() counts backwards: it's -60 when you're an hour ahead.
  return { epoch_ms: Date.now(), utc_offset_min: -new Date().getTimezoneOffset() };
}

async function sendTime() {
  try {
    const response = await fetch("/api/time", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(phoneTime()),
    });
    const { changed } = await response.json();
    // This page was built with the wrong date, so "today" may be wrong on it.
    if (changed) location.reload();
  } catch {
    // Starting a set sends the time again, so nothing is lost.
  }
}
sendTime();

// --- Battery -----------------------------------------------------------------

const LOW_BATTERY_PERCENT = 20;

async function refreshBattery() {
  const el = document.getElementById("battery");
  const text = el.querySelector(".battery-text");
  try {
    const response = await fetch("/api/battery");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);

    // The percentage comes from the battery's voltage, and the charger pushes
    // that voltage up, so while charging the number would read too high
    // (75% shows as 95%). Show only the charging bolt instead.
    el.classList.remove("is-unknown");
    el.classList.toggle("is-charging", data.charging);
    if (data.charging) {
      text.textContent = "";
      el.classList.remove("is-low");
      el.setAttribute("aria-label", "Pi battery: charging");
    } else {
      el.style.setProperty("--level", data.percent);
      text.textContent = data.percent + "%";
      el.classList.toggle("is-low", data.percent <= LOW_BATTERY_PERCENT);
      el.setAttribute("aria-label", `Pi battery: ${data.percent}%`);
    }
  } catch (err) {
    el.style.setProperty("--level", 0);
    text.textContent = "–";
    el.classList.add("is-unknown");
    el.classList.remove("is-low", "is-charging");
    el.setAttribute("aria-label", "Pi battery: unknown");
  }
}

refreshBattery();
setInterval(refreshBattery, 30_000);
// Phones pause pages in the background; refresh as soon as it's looked at again.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) refreshBattery();
});

// --- Shut down -----------------------------------------------------------------

const sheet = document.getElementById("shutdown-sheet");

if (sheet) {
  const showStep = (name) => {
    sheet.querySelectorAll(".sheet-step").forEach((step) => {
      step.hidden = step.dataset.step !== name;
    });
  };

  document.getElementById("shutdown-open").addEventListener("click", () => {
    showStep("confirm");
    sheet.showModal();
  });
  document.getElementById("shutdown-cancel").addEventListener("click", () => sheet.close());
  document.getElementById("shutdown-close").addEventListener("click", () => sheet.close());

  // Tapping the dimmed area outside the sheet closes it, but only while
  // nothing is happening yet.
  sheet.addEventListener("click", (event) => {
    const onBackdrop = event.target === sheet;
    const confirming = !sheet.querySelector('[data-step="confirm"]').hidden;
    if (onBackdrop && confirming) sheet.close();
  });
  // Don't let Esc hide the progress once shut-down has started.
  sheet.addEventListener("cancel", (event) => {
    if (sheet.querySelector('[data-step="confirm"]').hidden) event.preventDefault();
  });

  document.getElementById("shutdown-confirm").addEventListener("click", async () => {
    showStep("working");
    try {
      const response = await fetch("/api/shutdown", { method: "POST" });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);

      await waitUntilOffline();
      document.getElementById("done-detail").textContent =
        "The Pi has shut down. Once its green light is off, you can switch off the battery." +
        (data.saved_set ? " Your set was saved first." : "");
      showStep("done");
    } catch (err) {
      document.getElementById("error-detail").textContent =
        err.message || "Couldn't reach the Pi. Check that your phone is on the Pi's Wi-Fi.";
      showStep("error");
    }
  });
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

// The Pi stops answering when its network shuts down, which happens part way
// through shutting down. Wait for that, then allow extra time for the rest
// (the memory card is the last thing to finish).
const EXTRA_WAIT_MS = 15_000;
// One missed check could just be a Wi-Fi blip, so the Pi only counts as off
// after this many misses in a row.
const MISSES_NEEDED = 3;
const GIVE_UP_MS = 60_000;

async function waitUntilOffline() {
  const started = Date.now();
  let misses = 0;
  while (misses < MISSES_NEEDED) {
    if (Date.now() - started > GIVE_UP_MS) {
      throw new Error(
        "The Pi didn't shut down. Try again. Only switch off the battery once the Pi's green light is off."
      );
    }
    await sleep(1000);
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 1500);
      await fetch("/api/status", { cache: "no-store", signal: controller.signal });
      clearTimeout(timer);
      misses = 0;  // it answered, so it's still on
    } catch {
      misses += 1;
    }
  }
  await sleep(EXTRA_WAIT_MS);
}
