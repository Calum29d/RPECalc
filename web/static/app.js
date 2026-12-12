// Behaviour shared by every page: the battery indicator, and the shut-down
// sheet on the dashboard.

// --- Battery -----------------------------------------------------------------

const LOW_BATTERY_PERCENT = 20;

async function refreshBattery() {
  const el = document.getElementById("battery");
  const text = el.querySelector(".battery-text");
  try {
    const response = await fetch("/api/battery");
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);

    el.style.setProperty("--level", data.percent);
    text.textContent = data.percent + "%";
    el.classList.remove("is-unknown");
    el.classList.toggle("is-low", data.percent <= LOW_BATTERY_PERCENT && !data.charging);
    el.classList.toggle("is-charging", data.charging);
    el.setAttribute("aria-label",
      `Pi battery: ${data.percent}%${data.charging ? ", charging" : ""}`);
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
  document.getElementById("demo-close").addEventListener("click", () => sheet.close());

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

      if (data.demo) {
        // Demo mode: nothing really shuts down, so pretend.
        await sleep(3000);
        document.getElementById("done-detail").textContent =
          "This is demo mode, so nothing was shut down.";
        document.getElementById("demo-close").hidden = false;
      } else {
        await waitUntilOffline();
      }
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
const EXTRA_WAIT_MS = 10_000;

async function waitUntilOffline() {
  for (;;) {
    await sleep(1000);
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 1500);
      await fetch("/api/status", { cache: "no-store", signal: controller.signal });
      clearTimeout(timer);
    } catch {
      break;  // no answer: the Pi is going down
    }
  }
  await sleep(EXTRA_WAIT_MS);
}
