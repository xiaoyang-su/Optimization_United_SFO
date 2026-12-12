"use strict";

const byId = (id) => document.getElementById(id);
const form = byId("scenario-form");
const formFields = byId("scenario-fields");
const runButton = byId("run-optimization");
const resetButton = byId("reset-settings");
const percentageFields = ["coverage", "load_factor", "freight_target", "freight_factor", "fleet_factor"];
const integerFields = ["top_routes", "min_flights"];
const fieldLabels = {
  top_routes: "Top routes", min_flights: "Minimum monthly flights", coverage: "Passenger target",
  load_factor: "Seat utilization cap", freight_target: "Freight target", freight_factor: "Freight per flight",
  fleet_factor: "Aircraft block-hour budget", mode: "Schedule mode",
};
const scenarios = [];
const countFormat = new Intl.NumberFormat("en-US", { maximumFractionDigits: 0 });
const moneyFormat = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const compactCost = new Intl.NumberFormat("en-US", {
  style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 2,
});
const percentFormat = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 2 });
const gapFormat = new Intl.NumberFormat("en-US", { style: "percent", maximumFractionDigits: 4 });
let config;
let selected;
let running = false;

function element(tag, content = "", className = "") {
  const node = document.createElement(tag);
  node.textContent = content;
  if (className) node.className = className;
  return node;
}

async function request(url, options) {
  const response = await fetch(url, options);
  const result = await response.json().catch(() => null);
  if (!response.ok || !result) {
    const error = new Error(result?.detail?.message || "The server did not return a result. Check that the dashboard is running.");
    error.fields = result?.detail?.fields || [];
    throw error;
  }
  return result;
}

function feedback(message, tone = "") {
  byId("run-feedback").textContent = message;
  byId("run-feedback").dataset.tone = tone;
}

function syncMode() {
  const fixed = form.elements.mode.value === "fixed";
  byId("min_flights").disabled = fixed;
  byId("mode-help").textContent = fixed
    ? "Keep historical flight counts on each route."
    : "Allow flight counts to change on each route.";
  byId("coverage-help").textContent = fixed
    ? "Passenger target applies to each selected route."
    : "Passenger target applies across the selected network.";
}

function clearFieldErrors() {
  for (const input of form.querySelectorAll("input")) {
    input.removeAttribute("aria-invalid");
    input.setCustomValidity("");
  }
}

function fillForm(settings) {
  clearFieldErrors();
  form.elements.mode.value = settings.mode;
  for (const name of integerFields) byId(name).value = settings[name];
  for (const name of percentageFields) byId(name).value = Number((settings[name] * 100).toPrecision(15));
  syncMode();
}

function readForm() {
  const mode = form.elements.mode.value;
  const parameters = {
    mode,
    top_routes: byId("top_routes").valueAsNumber,
    min_flights: mode === "fixed" ? config.defaults.min_flights : byId("min_flights").valueAsNumber,
  };
  for (const name of percentageFields) parameters[name] = byId(name).valueAsNumber / 100;
  return parameters;
}

function setRunning(active) {
  running = active;
  formFields.disabled = active;
  runButton.disabled = active;
  resetButton.disabled = active;
  runButton.classList.toggle("is-running", active);
  byId("run-label").textContent = active ? "Running optimization…" : "Run optimization";
  byId("comparison").querySelectorAll("button").forEach((button) => { button.disabled = active; });
}

function showFieldErrors(error) {
  const [first] = error.fields || [];
  if (!first) {
    feedback(error.message, "error");
    return;
  }
  const input = byId(first.field);
  if (input instanceof HTMLInputElement) {
    input.setAttribute("aria-invalid", "true");
    input.focus();
  }
  feedback(`${fieldLabels[first.field] || "Scenario"} — ${first.message}`, "error");
}

function updateMetric(name, value, note, tone = "") {
  byId(`metric-${name}`).textContent = value;
  const caption = byId(`metric-${name}-note`);
  caption.textContent = note;
  caption.dataset.tone = tone;
}

function renderMetrics(baseline, summary, infeasible) {
  byId("passenger-heading").textContent = summary || infeasible ? "Passenger coverage" : "Historical passengers";
  if (infeasible) {
    for (const name of ["cost", "passengers", "flights", "gap"]) updateMetric(name, "—", "No feasible schedule");
    return;
  }
  if (!summary) {
    updateMetric("cost", compactCost.format(baseline.cost_usd), "Estimated direct cost");
    updateMetric("passengers", countFormat.format(baseline.passengers), "Observed passenger trips");
    updateMetric("flights", countFormat.format(baseline.flights), "Scheduled departures");
    updateMetric("gap", "—", "Available after a solve");
    return;
  }
  const reduction = summary.cost_reduction;
  const costChange = reduction >= 0 ? "below" : "above";
  updateMetric("cost", compactCost.format(summary.cost_usd),
    `${percentFormat.format(Math.abs(reduction))} ${costChange} historical cost`, reduction >= 0 ? "positive" : "negative");
  updateMetric("passengers", percentFormat.format(summary.coverage), `${countFormat.format(summary.passengers)} passengers accommodated`);
  updateMetric("flights", countFormat.format(summary.flights), `${countFormat.format(baseline.flights)} historical flights`);
  updateMetric("gap", summary.mip_gap === null ? "—" : gapFormat.format(summary.mip_gap), "Reported by Gurobi");
}

function renderChart(routes, solved) {
  byId("chart-title").textContent = solved ? "Passenger coverage by route" : "Top routes by demand";
  byId("chart-description").textContent = solved ? "Share of historical passenger demand accommodated" : "Historical passenger trips from SFO";
  const key = byId("chart-key");
  const mark = element("span");
  mark.setAttribute("aria-hidden", "true");
  key.replaceChildren(mark, solved ? "Achieved coverage" : "Historical demand");

  const top = routes.slice(0, 5);
  const highest = Math.max(1, ...top.map((route) => (solved ? route.baseline : route).passengers));
  byId("demand-chart").replaceChildren(...top.map((route) => {
    const row = element("div", "", "chart-row");
    const track = element("div", "", "chart-track");
    track.setAttribute("aria-hidden", "true");
    const bar = element("div", "", "chart-bar");
    const ratio = solved ? route.recommended.passengers / route.baseline.passengers : route.passengers / highest;
    bar.style.width = `${ratio * 100}%`;
    track.append(bar);
    const value = solved ? percentFormat.format(ratio) : countFormat.format(route.passengers);
    row.append(element("span", route.destination, "chart-route"), track, element("span", value, "chart-value"));
    return row;
  }));
}

function tableHeader(labels) {
  const row = element("tr");
  labels.forEach((label, index) => {
    const cell = element("th", label, index ? "numeric" : "");
    cell.scope = "col";
    row.append(cell);
  });
  return row;
}

function rowLabel(content) {
  const cell = element("th");
  cell.scope = "row";
  cell.append(content);
  return cell;
}

function numericCell(value, note) {
  const cell = element("td", value, "numeric");
  if (note) cell.append(element("span", note, "cell-note"));
  return cell;
}

function routeAssignments(route) {
  const table = element("table");
  const caption = element("caption", `SFO–${route.destination} aircraft assignments`);
  const head = element("thead");
  head.append(tableHeader(["Aircraft type code", "Historical flights", "Recommended flights", "Block hours", "Estimated cost"]));
  const body = element("tbody");
  for (const assignment of route.assignments) {
    const row = element("tr");
    row.append(rowLabel(String(assignment.aircraft_type)), numericCell(countFormat.format(assignment.baseline_flights)),
      numericCell(countFormat.format(assignment.flights)), numericCell(countFormat.format(assignment.block_hours)),
      numericCell(moneyFormat.format(assignment.cost_usd)));
    body.append(row);
  }
  table.append(caption, head, body);
  return table;
}

function renderRoutes(routes, solved) {
  const labels = ["Route", "Historical flights"];
  if (solved) labels.push("Recommended flights");
  labels.push(solved ? "Passengers accommodated" : "Historical passengers", "Freight (lb)", "Estimated cost");
  byId("route-head").replaceChildren(tableHeader(labels));
  byId("routes-description").textContent = solved
    ? "Expand a route to see its aircraft assignments."
    : "Historical flights, passenger trips, freight, and cost";

  const body = byId("route-body");
  body.replaceChildren();
  for (const route of routes) {
    const label = `SFO–${route.destination}`;
    const row = element("tr");
    const history = solved ? route.baseline : route;
    const schedule = solved ? route.recommended : history;
    if (solved) {
      const button = element("button", label, "row-button");
      const chevron = element("span", "", "chevron");
      chevron.setAttribute("aria-hidden", "true");
      button.prepend(chevron);
      const expanded = element("tr", "", "expanded-row");
      expanded.id = `aircraft-${route.destination}`;
      expanded.hidden = true;
      const detail = element("td");
      detail.colSpan = labels.length;
      detail.append(routeAssignments(route));
      expanded.append(detail);
      button.setAttribute("aria-controls", expanded.id);
      button.setAttribute("aria-expanded", "false");
      button.addEventListener("click", () => {
        expanded.hidden = !expanded.hidden;
        button.setAttribute("aria-expanded", String(!expanded.hidden));
      });
      row.append(rowLabel(button), numericCell(countFormat.format(history.flights)), numericCell(countFormat.format(schedule.flights)));
      body.append(row, expanded);
    } else {
      row.append(rowLabel(label), numericCell(countFormat.format(history.flights)));
      body.append(row);
    }
    row.append(numericCell(countFormat.format(schedule.passengers)), numericCell(countFormat.format(schedule.freight_lb)),
      numericCell(moneyFormat.format(schedule.cost_usd)));
  }
}

function setStatus(node, status) {
  const labels = { baseline: "Historical baseline", solved: "Feasible schedule", infeasible: "Infeasible" };
  node.dataset.status = status;
  node.textContent = labels[status];
}

function renderOverview(scenario) {
  const baseline = scenario?.baseline || config.baseline;
  const summary = scenario?.summary;
  const infeasible = scenario?.status === "infeasible";
  const countLabel = `${baseline.route_count} ${baseline.route_count === 1 ? "route" : "routes"}`;
  const mode = scenario?.parameters.mode === "flexible" ? "Flexible" : "Fixed";
  byId("overview-caption").textContent = scenario
    ? `Scenario ${scenario.number} · ${mode} frequency · ${countLabel}`
    : `Historical schedule for the top ${countLabel}`;
  setStatus(byId("overview-status"), scenario?.status || "baseline");
  byId("infeasible-message").hidden = !infeasible;
  renderMetrics(baseline, summary, infeasible);

  const routes = scenario?.routes || config.routes;
  byId("chart-panel").hidden = infeasible;
  byId("route-panel").hidden = infeasible;
  if (!infeasible) {
    renderChart(routes, Boolean(summary));
    renderRoutes(routes, Boolean(summary));
  }
}

function renderComparison() {
  byId("compare-scroll").hidden = false;
  byId("compare-subtitle").textContent = "Select a scenario to reopen its settings and results. Savings use each scenario’s historical baseline.";
  byId("compare-body").replaceChildren(...scenarios.map((scenario) => {
    const { parameters, baseline, summary } = scenario;
    const row = element("tr");
    const button = element("button", `Scenario ${scenario.number}`, "row-button");
    row.dataset.selected = String(scenario === selected);
    if (scenario === selected) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => {
      selected = scenario;
      fillForm(parameters);
      feedback(`Scenario ${scenario.number} loaded.`);
      renderOverview(selected);
      renderComparison();
      const heading = byId("overview-title");
      heading.tabIndex = -1;
      heading.focus({ preventScroll: true });
      byId("results").scrollIntoView({ block: "start" });
    });
    const status = element("span", "", "status-pill");
    setStatus(status, scenario.status);
    const statusCell = element("td");
    statusCell.append(status);
    const mode = parameters.mode === "fixed" ? "Fixed" : "Flexible";
    row.append(rowLabel(button), element("td", `${mode} · ${baseline.route_count}`),
      element("td", percentFormat.format(parameters.coverage)), element("td", percentFormat.format(parameters.freight_target)), statusCell,
      element("td", summary ? compactCost.format(summary.cost_usd) : "—"),
      element("td", summary ? percentFormat.format(summary.cost_reduction) : "—"),
      element("td", summary ? percentFormat.format(summary.coverage) : "—"),
      element("td", summary ? countFormat.format(summary.flights) : "—"));
    return row;
  }));
}

form.addEventListener("input", (event) => {
  const input = event.target;
  if (input instanceof HTMLInputElement) {
    input.setCustomValidity("");
    input.removeAttribute("aria-invalid");
  }
});
form.addEventListener("change", (event) => {
  if (event.target.name === "mode") syncMode();
});
resetButton.addEventListener("click", () => {
  fillForm(config.defaults);
  feedback("Default settings restored.");
});

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (running || !config) return;
  clearFieldErrors();
  for (const name of ["coverage", "load_factor", "freight_factor", "fleet_factor"]) {
    const input = byId(name);
    if (input.valueAsNumber <= 0) input.setCustomValidity("Enter a percentage greater than zero.");
  }
  if (!form.reportValidity()) return;

  const parameters = readForm();
  setRunning(true);
  feedback("Gurobi is solving this scenario. The solve may take up to 25 seconds.");
  try {
    const scenario = await request("/api/optimize", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(parameters),
    });
    scenario.number = scenarios.length + 1;
    scenarios.push(scenario);
    selected = scenario;
    renderOverview(selected);
    renderComparison();
    const result = scenario.status === "solved" ? "Feasible schedule found" : "No feasible schedule";
    feedback(`${result}. Scenario ${scenario.number} added to comparison.`);
  } catch (error) {
    setRunning(false);
    showFieldErrors(error);
  } finally {
    setRunning(false);
  }
});

function updateNavigation() {
  const target = location.hash === "#comparison" ? "#comparison" : "#workspace";
  for (const link of document.querySelectorAll(".navigation a")) {
    if (link.getAttribute("href") === target) link.setAttribute("aria-current", "location");
    else link.removeAttribute("aria-current");
  }
}

async function start() {
  try {
    config = await request("/api/config");
    byId("top_routes").max = config.max_routes;
    fillForm(config.defaults);
    renderOverview();
    setRunning(false);
    feedback("Gurobi uses a 25-second solve limit.");
  } catch (error) {
    feedback(error.message, "error");
  }
}

window.addEventListener("hashchange", updateNavigation);
updateNavigation();
start();
