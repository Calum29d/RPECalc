// The two graphs shown after a set, with no chart library, so it all works
// offline from the Pi.
//
//   Bar speed per rep  - the rep ladder: a row per rep, its speed written out
//                        and drawn as a bar, under how much it slowed overall
//   Bar velocity       - speed over the whole set, with each rep's lift shaded
//
// Both are a single series in Cool Steel, so neither needs a legend. The
// ladder writes out every value; on the velocity graph, tap (or hover, or
// focus with the keyboard) to read any point, and "Show values" opens a table.

const Charts = (() => {
  const SVG_NS = "http://www.w3.org/2000/svg";
  const HEIGHT = 176;
  const MARGIN = { top: 22, right: 14, bottom: 26, left: 34 };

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

  // --- Bar speed: the rep ladder --------------------------------------------

  function el(tag, className, content) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (content != null) node.textContent = content;   // textContent, never innerHTML
    return node;
  }

  // The big figure above the ladder: how much slower the last rep was.
  function ladderSummary(target, loss, n) {
    if (n < 2 || loss == null) {
      target.replaceChildren();
      return;
    }
    const figure = loss > 0 ? `−${loss}%` : loss < 0 ? `+${-loss}%` : "0%";
    const what = loss > 0 ? `slower by rep ${n} than rep 1`
      : loss < 0 ? `faster by rep ${n} than rep 1`
      : `no slower by rep ${n} than rep 1`;
    target.replaceChildren(el("span", "ladder-loss", figure), el("span", "ladder-what", what));
  }

  function ladder(container, values) {
    // Scale: 0 to a round number above the fastest rep, marked every step.
    const fastest = Math.max(...values);
    const step = fastest > 0.6 ? 0.2 : 0.1;
    const top = Math.max(step * 2, Math.ceil((fastest * 1.05) / step) * step);
    const marks = ticks(0, top - step, step);

    const list = el("ol", "ladder");
    values.forEach((v, i) => {
      const row = el("li");
      row.setAttribute("aria-label", `Rep ${i + 1}: ${v.toFixed(2)} metres per second`);
      const track = el("span", "ladder-track");
      track.style.setProperty("--ladder-step", `${(step / top) * 100}%`);
      track.setAttribute("aria-hidden", "true");
      const fill = el("span", "ladder-fill");
      fill.style.width = `${Math.max(0, v / top) * 100}%`;
      fill.style.setProperty("--i", i);
      track.append(fill);
      const rep = el("span", "ladder-rep", String(i + 1));
      const speed = el("span", "ladder-speed", v.toFixed(2));
      rep.setAttribute("aria-hidden", "true");
      speed.setAttribute("aria-hidden", "true");
      row.append(rep, track, speed);
      list.append(row);
    });

    const scale = el("div", "ladder-scale");
    scale.setAttribute("aria-hidden", "true");
    const tickRow = el("span", "ladder-ticks");
    for (const m of marks) {
      const label = el("span", null, m === 0 ? "0" : m.toFixed(1));
      label.style.left = `${(m / top) * 100}%`;
      tickRow.append(label);
    }
    scale.append(el("span"), tickRow, el("span"));

    container.replaceChildren(list, scale);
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
    ladderSummary(byId("speed-summary"), analysis.velocity_loss_pct, reps.length);
    ladder(byId("speed-chart"), speeds);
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
