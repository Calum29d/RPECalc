// The two graphs shown after a set, drawn as plain SVG (no chart library, so
// it all works offline from the Pi).
//
//   Bar speed per rep  - a column per rep (velocity loss reads at a glance)
//   Bar velocity       - speed over the whole set, with each rep's lift shaded
//
// Both are a single series in Cool Steel, so neither needs a legend. Tap (or
// hover, or focus with the keyboard) to read any value; "Show values" opens a
// table with every number, so nothing is only available by tapping.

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
  function frame(container, { yLo, yHi, yStep, yFormat, n, xCenter, xAxis = null }) {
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
    if (xAxis) {
      xAxis(svg, plot);
    } else {
      // Rep numbers: all of them when they fit, otherwise every other one.
      const every = n > 10 ? 2 : 1;
      for (let i = 0; i < n; i += every) {
        text(svg, xCenter(i, plot), HEIGHT - 8, String(i + 1), "c-axis");
      }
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


  // --- Bar velocity: speed over the whole set ---------------------------------------

  // The first of these steps that gives no more than `max` ticks across `range`.
  function niceStep(range, max, steps) {
    return steps.find((s) => range / s <= max) ?? steps[steps.length - 1];
  }

  function traceChart(container, trace, reps) {
    const { t, v } = trace;
    const tEnd = Math.max(t[t.length - 1], 1);
    const vTop = Math.max(0.2, ...v);
    const vBottom = Math.min(0, ...v);
    const yStep = niceStep(vTop - vBottom, 6, [0.1, 0.2, 0.25, 0.5, 1, 2]);
    const yHi = Math.ceil(vTop / yStep - 1e-9) * yStep;
    const yLo = Math.floor(vBottom / yStep + 1e-9) * yStep;
    const xStep = niceStep(tEnd, 6, [1, 2, 5, 10, 15, 30, 60, 120]);
    const xAt = (time, plot) => plot.x0 + (time / tEnd) * (plot.x1 - plot.x0);

    const { svg, plot, y, width } = frame(container, {
      yLo, yHi, yStep, yFormat: (value) => value.toFixed(yStep < 0.2 ? 2 : 1), n: 0,
      xCenter: () => 0,
      xAxis: (svg, plot) => {
        for (const time of ticks(0, tEnd, xStep)) {
          text(svg, xAt(time, plot), HEIGHT - 8, `${time}`, "c-axis");
        }
      },
    });
    // The zero line (bar still) is drawn heavier than the other gridlines.
    svgEl("line", { x1: plot.x0, x2: plot.x1, y1: y(0), y2: y(0), class: "c-zero" }, svg);

    // Each rep's lift, shaded and numbered.
    reps.forEach((rep, i) => {
      const x0 = xAt(rep.start_s, plot);
      const x1 = xAt(rep.end_s, plot);
      svgEl("rect", { x: x0, y: plot.y1, width: Math.max(1, x1 - x0), height: plot.y0 - plot.y1, class: "c-rep" }, svg);
      if (x1 - x0 >= 8) text(svg, (x0 + x1) / 2, plot.y1 - 6, String(i + 1), "c-axis");
    });

    const points = t.map((time, i) => [xAt(time, plot), y(v[i])]);
    svgEl("polyline", { points: points.map((p) => p.join(",")).join(" "), class: "c-line" }, svg);

    // Crosshair: finds the nearest reading, so there's no tiny dot to hit.
    const cross = svgEl("line", { y1: plot.y1, y2: plot.y0, class: "c-crosshair", visibility: "hidden" }, svg);
    const dot = svgEl("circle", { r: 4, class: "c-dot", visibility: "hidden" }, svg);
    const tip = tooltip(container);
    const overlay = svgEl("rect", {
      x: plot.x0, y: plot.y1, width: plot.x1 - plot.x0, height: plot.y0 - plot.y1,
      class: "c-hit", tabindex: 0,
      "aria-label": "Bar velocity over the set. Use the arrow keys to move along it.",
    }, svg);
    let active = 0;
    const showAt = (i) => {
      active = Math.min(t.length - 1, Math.max(0, i));
      const [cx, cy] = points[active];
      cross.setAttribute("x1", cx);
      cross.setAttribute("x2", cx);
      cross.setAttribute("visibility", "visible");
      dot.setAttribute("cx", cx);
      dot.setAttribute("cy", cy);
      dot.setAttribute("visibility", "visible");
      tip.show(cx, cy - 12, `${v[active].toFixed(2)} m/s`, `${t[active].toFixed(1)} s`, width);
      overlay.setAttribute("aria-label", `${t[active].toFixed(1)} seconds: ${v[active].toFixed(2)} metres per second`);
    };
    const nearest = (event) => {
      const box = svg.getBoundingClientRect();
      const x = ((event.clientX - box.left) / box.width) * width;
      const time = ((x - plot.x0) / (plot.x1 - plot.x0)) * tEnd;
      return Math.round((time / tEnd) * (t.length - 1));
    };
    const hide = () => {
      cross.setAttribute("visibility", "hidden");
      dot.setAttribute("visibility", "hidden");
      tip.hide();
    };
    overlay.addEventListener("pointermove", (e) => showAt(nearest(e)));
    overlay.addEventListener("pointerdown", (e) => showAt(nearest(e)));
    overlay.addEventListener("pointerleave", hide);
    overlay.addEventListener("focus", () => showAt(active));
    overlay.addEventListener("blur", hide);
    overlay.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight") showAt(active + 5);
      else if (e.key === "ArrowLeft") showAt(active - 5);
      else return;
      e.preventDefault();
    });
    svg.removeAttribute("aria-hidden");

    tableView(
      container,
      ["Rep", "Lift (s)", "Peak (m/s)", "Rise (cm)"],
      reps.map((r, i) => [i + 1, `${r.start_s.toFixed(1)}–${r.end_s.toFixed(1)}`, r.peak_m_s.toFixed(2), Math.round(r.rise_m * 100)]),
    );
  }

  // --- Both together ---------------------------------------------------------

  let lastAnalysis = null;
  const byId = (id) => document.getElementById(id);

  // Draws the graphs for a set's analysis (see rpecalc/velocity.py). When
  // there's nothing to draw, says why instead of showing empty graphs.
  function renderResults(analysis) {
    lastAnalysis = analysis;
    const note = byId("analysis-note");
    const cards = [byId("speed-card"), byId("trace-card")];
    const reps = (analysis && analysis.reps) || [];

    const messages = analysis && analysis.error ? [analysis.error] : (analysis && analysis.warnings) || [];
    note.replaceChildren(...messages.map((message) => {
      const line = document.createElement("p");
      line.textContent = message;   // textContent, never innerHTML
      return line;
    }));
    note.hidden = messages.length === 0;

    cards.forEach((card) => { card.hidden = reps.length === 0; });
    if (reps.length === 0) return;

    const speeds = reps.map((r) => r.mean_m_s);
    const loss = analysis.velocity_loss_pct;
    byId("speed-sub").textContent = reps.length > 1 && loss != null
      ? `Average lifting speed in m/s. ${loss > 0 ? `It dropped ${loss}%` : "It didn't drop"} between rep 1 and rep ${reps.length}.`
      : "Average lifting speed in m/s.";
    columnChart(byId("speed-chart"), speeds);
    traceChart(byId("trace-chart"), analysis.trace, reps);
  }

  // Redraw at the new width when the phone rotates.
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      const results = byId("results");
      if (lastAnalysis && results && !results.hidden) renderResults(lastAnalysis);
    }, 150);
  });

  return { renderResults };
})();
