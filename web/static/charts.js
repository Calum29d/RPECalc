// The two graphs shown after a set, drawn as plain SVG (no chart library, so
// it all works offline from the Pi).
//
//   Bar speed per rep  - a column per rep (velocity loss reads at a glance)
//   Estimated RPE      - a line across the reps, ending at the set's RPE
//
// Both are a single series in Cool Steel, so neither needs a legend. Tap (or
// hover, or focus with the keyboard) to read any value; "Show values" opens a
// table with every number, so nothing is only available by tapping.

// RPE is in half points, so "8" or "8.5", never "8.0".
function formatRpe(value) {
  return Number.isInteger(value) ? String(value) : value.toFixed(1);
}

const Charts = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const HEIGHT = 176;
  const MARGIN = { top: 22, right: 14, bottom: 26, left: 34 };
  const MAX_BAR_WIDTH = 24;   // thin columns: never fill the slot
  const CORNER = 4;           // rounded data end, square at the baseline

  function svgEl(tag, attrs = {}, parent = null) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (parent) parent.appendChild(node);
    return node;
  }

  function text(parent, x, y, content, cls, anchor = "middle") {
    const t = svgEl("text", { x, y, class: cls, "text-anchor": anchor }, parent);
    t.textContent = content;   // textContent, never innerHTML
    return t;
  }

  // Clean tick values from lo to hi.
  function ticks(lo, hi, step) {
    const out = [];
    for (let v = lo; v <= hi + step / 1000; v += step) out.push(Math.round(v * 1000) / 1000);
    return out;
  }

  // Shared frame: an SVG sized to its container, horizontal gridlines with
  // y-axis labels, and rep numbers along the bottom.
  function frame(container, { yLo, yHi, yStep, yFormat, n, xCenter }) {
    container.replaceChildren();
    const width = Math.max(240, container.clientWidth || 320);
    const svg = svgEl("svg", {
      viewBox: `0 0 ${width} ${HEIGHT}`, width: "100%", height: HEIGHT,
      role: "img", "aria-hidden": "true",
    }, container);
    const plot = {
      x0: MARGIN.left, x1: width - MARGIN.right,
      y0: HEIGHT - MARGIN.bottom, y1: MARGIN.top,
    };
    const y = (v) => plot.y0 - ((v - yLo) / (yHi - yLo)) * (plot.y0 - plot.y1);

    for (const v of ticks(yLo, yHi, yStep)) {
      svgEl("line", { x1: plot.x0, x2: plot.x1, y1: y(v), y2: y(v), class: "c-grid" }, svg);
      text(svg, plot.x0 - 8, y(v) + 4, yFormat(v), "c-axis", "end");
    }
    // Rep numbers: all of them when they fit, otherwise every other one.
    const every = n > 10 ? 2 : 1;
    for (let i = 0; i < n; i += every) {
      text(svg, xCenter(i, plot), HEIGHT - 8, String(i + 1), "c-axis");
    }
    return { svg, plot, y, width };
  }

  // One tooltip per chart, positioned over the chart.
  function tooltip(container) {
    const tip = document.createElement("div");
    tip.className = "c-tooltip";
    tip.hidden = true;
    const value = document.createElement("strong");
    const label = document.createElement("span");
    tip.append(value, label);
    container.appendChild(tip);
    return {
      show(x, yTop, valueText, labelText, width) {
        value.textContent = valueText;
        label.textContent = labelText;
        tip.hidden = false;
        const half = tip.offsetWidth / 2;
        tip.style.left = `${Math.min(Math.max(x, half), width - half)}px`;
        tip.style.top = `${yTop}px`;
      },
      hide() { tip.hidden = true; },
    };
  }

  // "Show values": every number in a plain table.
  function tableView(container, header, rows) {
    const details = document.createElement("details");
    details.className = "c-table";
    const summary = document.createElement("summary");
    summary.textContent = "Show values";
    const table = document.createElement("table");
    const head = table.createTHead().insertRow();
    for (const h of header) {
      const th = document.createElement("th");
      th.textContent = h;
      head.appendChild(th);
    }
    const body = table.createTBody();
    for (const row of rows) {
      const tr = body.insertRow();
      for (const cell of row) tr.insertCell().textContent = cell;
    }
    details.append(summary, table);
    container.appendChild(details);
  }

  // --- Bar speed: a column per rep ------------------------------------------

  function columnChart(container, values) {
    const n = values.length;
    const top = Math.max(...values) * 1.15;
    const yStep = top > 0.6 ? 0.2 : 0.1;
    const yHi = Math.max(yStep, Math.ceil(top / yStep) * yStep);
    const band = (plot) => (plot.x1 - plot.x0) / n;
    const xCenter = (i, plot) => plot.x0 + band(plot) * (i + 0.5);

    const { svg, plot, y, width } = frame(container, {
      yLo: 0, yHi, yStep, yFormat: (v) => v.toFixed(1), n, xCenter,
    });
    const barWidth = Math.min(MAX_BAR_WIDTH, band(plot) * 0.6);
    const tip = tooltip(container);
    const bars = [];

    values.forEach((v, i) => {
      const cx = xCenter(i, plot);
      const x = cx - barWidth / 2;
      const yTop = y(v);
      const r = Math.min(CORNER, (plot.y0 - yTop) / 2, barWidth / 2);
      const d = `M${x},${plot.y0} V${yTop + r} Q${x},${yTop} ${x + r},${yTop} `
        + `H${x + barWidth - r} Q${x + barWidth},${yTop} ${x + barWidth},${yTop + r} V${plot.y0} Z`;
      bars.push(svgEl("path", { d, class: "c-bar" }, svg));

      // Label only the first and last reps: the start and end of the fade.
      if (i === 0 || i === n - 1) text(svg, cx, yTop - 6, v.toFixed(2), "c-value");
    });

    // Hit areas: the whole column slot, bigger than the bar, focusable.
    values.forEach((v, i) => {
      const hit = svgEl("rect", {
        x: plot.x0 + band(plot) * i, y: plot.y1, width: band(plot), height: plot.y0 - plot.y1,
        class: "c-hit", tabindex: 0,
        "aria-label": `Rep ${i + 1}: ${v.toFixed(2)} metres per second`,
      }, svg);
      const show = () => {
        bars.forEach((b, j) => b.classList.toggle("is-active", j === i));
        tip.show(xCenter(i, plot), y(v) - 8, `${v.toFixed(2)} m/s`, `Rep ${i + 1}`, width);
      };
      const hide = () => { bars[i].classList.remove("is-active"); tip.hide(); };
      hit.addEventListener("pointerenter", show);
      hit.addEventListener("pointerdown", show);
      hit.addEventListener("focus", show);
      hit.addEventListener("pointerleave", hide);
      hit.addEventListener("blur", hide);
    });
    svg.removeAttribute("aria-hidden");   // the hit areas carry the values

    tableView(container, ["Rep", "Speed (m/s)"], values.map((v, i) => [i + 1, v.toFixed(2)]));
  }

  // --- Estimated RPE: a line across the reps ----------------------------------

  function lineChart(container, values) {
    const n = values.length;
    const yHi = 10;
    const yLo = Math.max(1, Math.min(6, Math.floor(Math.min(...values)) - 1));
    const yStep = yHi - yLo > 5 ? 2 : 1;
    const xCenter = (i, plot) =>
      n === 1 ? (plot.x0 + plot.x1) / 2 : plot.x0 + 8 + ((plot.x1 - plot.x0 - 16) * i) / (n - 1);

    const { svg, plot, y, width } = frame(container, {
      yLo, yHi, yStep, yFormat: (v) => String(v), n, xCenter,
    });
    const points = values.map((v, i) => [xCenter(i, plot), y(v)]);

    // Crosshair under the data.
    const cross = svgEl("line", { y1: plot.y1, y2: plot.y0, class: "c-crosshair", visibility: "hidden" }, svg);
    if (n > 1) {
      svgEl("polyline", { points: points.map((p) => p.join(",")).join(" "), class: "c-line" }, svg);
    }
    const dots = points.map(([cx, cy]) => svgEl("circle", { cx, cy, r: 4, class: "c-dot" }, svg));

    // Label the end: the set's RPE.
    const [ex, ey] = points[n - 1];
    text(svg, ex, ey - 10, formatRpe(values[n - 1]), "c-value", n === 1 ? "middle" : "end");

    // The crosshair finds the nearest rep, so you don't have to hit a dot.
    const tip = tooltip(container);
    const overlay = svgEl("rect", {
      x: plot.x0, y: plot.y1, width: plot.x1 - plot.x0, height: plot.y0 - plot.y1,
      class: "c-hit", tabindex: 0, "aria-label": "Estimated RPE per rep. Use the arrow keys to read each rep.",
    }, svg);
    let active = n - 1;
    const showAt = (i) => {
      active = i;
      const [cx, cy] = points[i];
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.setAttribute("visibility", "visible");
      dots.forEach((d, j) => d.classList.toggle("is-active", j === i));
      tip.show(cx, cy - 12, `RPE ${formatRpe(values[i])}`, `Rep ${i + 1}`, width);
      overlay.setAttribute("aria-label", `Rep ${i + 1}: RPE ${formatRpe(values[i])}`);
    };
    const nearest = (event) => {
      const box = svg.getBoundingClientRect();
      const x = ((event.clientX - box.left) / box.width) * width;
      let best = 0;
      points.forEach(([px], i) => { if (Math.abs(px - x) < Math.abs(points[best][0] - x)) best = i; });
      return best;
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden");
      dots.forEach((d) => d.classList.remove("is-active"));
      tip.hide();
    };
    overlay.addEventListener("pointermove", (e) => showAt(nearest(e)));
    overlay.addEventListener("pointerdown", (e) => showAt(nearest(e)));
    overlay.addEventListener("pointerleave", hide);
    overlay.addEventListener("focus", () => showAt(active));
    overlay.addEventListener("blur", hide);
    overlay.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight") showAt(Math.min(n - 1, active + 1));
      else if (e.key === "ArrowLeft") showAt(Math.max(0, active - 1));
      else return;
      e.preventDefault();
    });
    svg.removeAttribute("aria-hidden");

    tableView(container, ["Rep", "Estimated RPE"], values.map((v, i) => [i + 1, formatRpe(v)]));
  }

  // --- Both together ---------------------------------------------------------

  let lastAnalysis = null;

  function renderResults(analysis) {
    lastAnalysis = analysis;
    document.querySelectorAll("[data-example]").forEach((tag) => { tag.hidden = !analysis.example; });

    const v = analysis.velocity_m_s;
    document.getElementById("velocity-sub").textContent = v.length > 1
      ? `Average lifting speed in m/s. It dropped ${analysis.velocity_loss_pct}% between rep 1 and rep ${v.length}.`
      : "Average lifting speed in m/s.";
    columnChart(document.getElementById("velocity-chart"), v);

    document.getElementById("rpe-value").textContent = formatRpe(analysis.estimated_rpe);
    lineChart(document.getElementById("rpe-chart"), analysis.rpe);
  }

  // Redraw at the new width when the phone rotates.
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      const results = document.getElementById("results");
      if (lastAnalysis && results && !results.hidden) renderResults(lastAnalysis);
    }, 150);
  });

  return { renderResults };
})();
