// A past set's page: draw its graphs from the analysis the Pi put in the page.
// Read-only, so there's nothing else to wire up.

const analysis = JSON.parse(document.getElementById("set-analysis").textContent);
Charts.renderResults(analysis);
