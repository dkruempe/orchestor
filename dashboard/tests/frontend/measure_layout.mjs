/**
 * Phase 3 pure-layout and integrated workflow render harness (T-030).
 *
 * Node CLI (Node >= 20):
 *   node dashboard/tests/frontend/measure_layout.mjs --json [--samples 20] [--warmup 1] [--quick]
 *
 * Browser harness page (served only by the restricted allowlist harness):
 *   /frontend/perf_harness.html -> imports this module and renders PASS/FAIL.
 *
 * The module:
 *   - loads the canonical 300-task/20-wave fixture through the public
 *     `fixture_loader.mjs` (`loadScaleFixture`);
 *   - imports the real `dag-layout.mjs` and `dag-render.mjs`
 *     (`layoutDag`, `renderIntegratedWorkflow`, `renderWorkflowGraph`,
 *     `countDomElements`, `countDomNodes`) and measures with
 *     `performance.now()`;
 *   - reports layout timings, integrated DOM/SVG render timings across
 *     expanded/collapsed/progressive modes, DOM node counts and render modes;
 *   - is read-only: no filesystem writes, no network beyond the same-origin
 *     allowlisted fixture fetch in a browser, no external resources and no
 *     third-party dependencies.
 */
import { loadScaleFixture } from "./fixture_loader.mjs";
import { buildDagModel } from "../../static/js/dag-model.mjs";
import {
  DAG_LAYOUT_BUDGET_MS,
  layoutDag,
} from "../../static/js/dag-layout.mjs";
import {
  DEFAULT_RENDER_BUDGET,
  RENDER_MODES,
  countDomElements,
  countDomNodes,
  renderIntegratedWorkflow,
  renderWorkflowGraph,
} from "../../static/js/dag-render.mjs";

export const MEASURE_LAYOUT_VERSION = 1;
export const MEASURE_LAYOUT_TOOL = "measure-layout";
export const WORKFLOW_FIXTURE_TASKS = 300;
export const WORKFLOW_FIXTURE_WAVES = 20;
export const GRAPH_DOM_ELEMENT_CAP = 1200;
export const INITIAL_RENDER_BUDGET_MS = 3000;
export const PROGRESSIVE_BUDGET = Object.freeze({
  maxRenderedNodes: 60,
  maxRenderedEdges: 40,
  maxRenderedLanes: 8,
  maxRenderedGroups: 2,
  maxDomElements: 300,
  batchSize: 20,
  largeGraphThreshold: 50,
});

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function nowMs() {
  if (
    typeof globalThis !== "undefined" &&
    globalThis.performance &&
    typeof globalThis.performance.now === "function"
  ) {
    return globalThis.performance.now();
  }
  return Date.now();
}

function roundMs(value) {
  return Math.round(Number(value || 0) * 1000) / 1000;
}

function positiveInt(value, fallback, min = 1, max = 100000) {
  const numeric = typeof value === "number" ? value : Number.parseFloat(value);
  if (!Number.isFinite(numeric)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, Math.floor(numeric)));
}

function p95NearestRank(sorted) {
  if (!sorted.length) {
    return null;
  }
  const index = Math.max(1, Math.ceil((95 / 100) * sorted.length)) - 1;
  return sorted[Math.min(index, sorted.length - 1)];
}

function statsFor(samples) {
  const values = (Array.isArray(samples) ? samples : [])
    .map((value) => Number(value))
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b);
  if (!values.length) {
    return { n: 0, mean_ms: null, p95_ms: null, max_ms: null, min_ms: null };
  }
  const sum = values.reduce((total, value) => total + value, 0);
  return {
    n: values.length,
    mean_ms: roundMs(sum / values.length),
    p95_ms: roundMs(p95NearestRank(values)),
    max_ms: roundMs(values[values.length - 1]),
    min_ms: roundMs(values[0]),
  };
}

/**
 * Minimal deterministic fake DOM used only by the Node CLI so real
 * `dag-render.mjs` DOM creation/counting code runs without a browser.
 * Browser mode always uses the real page document.
 */
function createFakeDocument() {
  const registry = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    defaultView: null,
  };

  function makeElement(tagName) {
    const el = {
      nodeType: 1,
      tagName: String(tagName),
      namespaceURI: null,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
      value: "",
      disabled: false,
      clientWidth: 1280,
      clientHeight: 800,
    };
    Object.defineProperty(el, "textContent", {
      get() {
        if (el.childNodes.length > 0) {
          return el.childNodes.map((child) => child.textContent || "").join("");
        }
        return el._text;
      },
      set(value) {
        el.childNodes = [];
        el._text = value === null || value === undefined ? "" : String(value);
      },
    });
    Object.defineProperty(el, "hidden", {
      get() {
        return el._attrs.has("hidden");
      },
      set(value) {
        if (value) {
          el._attrs.set("hidden", "");
        } else {
          el._attrs.delete("hidden");
        }
      },
    });
    Object.defineProperty(el, "className", {
      get() {
        return el._attrs.get("class") || "";
      },
      set(value) {
        el._attrs.set("class", String(value));
      },
    });
    el.setAttribute = (name, value) => {
      const key = String(name);
      el._attrs.set(key, String(value));
      if (key === "id") {
        registry.set(String(value), el);
      }
      if (key === "disabled") {
        el.disabled = true;
      }
    };
    el.getAttribute = (name) =>
      el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null;
    el.hasAttribute = (name) => el._attrs.has(String(name));
    el.removeAttribute = (name) => {
      const key = String(name);
      el._attrs.delete(key);
      if (key === "disabled") {
        el.disabled = false;
      }
    };
    el.appendChild = (child) => {
      if (!child) {
        return child;
      }
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      child.parentNode = el;
      el.childNodes.push(child);
      el._text = "";
      return child;
    };
    el.insertBefore = (child, reference) => {
      if (!reference) {
        return el.appendChild(child);
      }
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      const index = el.childNodes.indexOf(reference);
      if (index < 0) {
        return el.appendChild(child);
      }
      el.childNodes.splice(index, 0, child);
      child.parentNode = el;
      el._text = "";
      return child;
    };
    el.removeChild = (child) => {
      const index = el.childNodes.indexOf(child);
      if (index >= 0) {
        el.childNodes.splice(index, 1);
      }
      child.parentNode = null;
      return child;
    };
    el.replaceChild = (newChild, oldChild) => {
      const index = el.childNodes.indexOf(oldChild);
      if (index < 0) {
        return oldChild;
      }
      oldChild.parentNode = null;
      el.childNodes[index] = newChild;
      newChild.parentNode = el;
      el._text = "";
      return oldChild;
    };
    el.replaceChildren = (...nodes) => {
      for (const child of el.childNodes.slice()) {
        el.removeChild(child);
      }
      el._text = "";
      for (const node of nodes) {
        el.appendChild(node);
      }
    };
    el.addEventListener = (type, handler) => {
      if (!el._listeners.has(type)) {
        el._listeners.set(type, []);
      }
      el._listeners.get(type).push(handler);
    };
    el.removeEventListener = (type, handler) => {
      const list = el._listeners.get(type);
      if (!list) {
        return;
      }
      const index = list.indexOf(handler);
      if (index >= 0) {
        list.splice(index, 1);
      }
    };
    el.focus = () => {
      doc.activeElement = el;
    };
    el.contains = (node) => {
      if (node === el) {
        return true;
      }
      return el.childNodes.some((child) =>
        child && typeof child.contains === "function" ? child.contains(node) : child === node,
      );
    };
    el.querySelectorAll = () => [];
    return el;
  }

  doc.createElement = (tagName) => makeElement(tagName);
  doc.createElementNS = (namespaceURI, tagName) => {
    const el = makeElement(tagName);
    el.namespaceURI = namespaceURI;
    return el;
  };
  doc.createTextNode = (text) => ({
    nodeType: 3,
    textContent: String(text),
    parentNode: null,
  });
  doc.getElementById = (id) => registry.get(String(id)) || null;
  doc.querySelector = (selector) => {
    if (typeof selector === "string" && selector.startsWith("#")) {
      return registry.get(selector.slice(1)) || null;
    }
    if (typeof selector === "string" && (selector.includes("main") || selector.includes("body"))) {
      return doc.body;
    }
    return null;
  };
  doc.querySelectorAll = () => [];
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  doc.body.parentNode = doc.documentElement;
  doc.documentElement.parentNode = doc;
  return doc;
}

function modeOptionsFor(label, waveIds) {
  const base = {
    selection: "T-287",
    viewportSize: { width: 1280, height: 800 },
    reducedMotion: true,
  };
  if (label === "collapsed") {
    return {
      ...base,
      collapsed: waveIds.slice(),
    };
  }
  if (label === "progressive") {
    return {
      ...base,
      budget: { ...PROGRESSIVE_BUDGET },
    };
  }
  return base;
}

function renderModeResult(result, label, samplesMs) {
  const stats = result && result.stats ? result.stats : {};
  const timings = result && result.timings ? result.timings : {};
  const statsForSamples = statsFor(samplesMs);
  const mode = {
    label,
    samples_ms: samplesMs,
    stats: statsForSamples,
    render_mode: result ? result.renderMode : null,
    node_count: stats.nodeCount !== undefined ? stats.nodeCount : null,
    total_node_count: stats.totalNodeCount !== undefined ? stats.totalNodeCount : null,
    edge_count: stats.edgeCount !== undefined ? stats.edgeCount : null,
    lane_count: stats.laneCount !== undefined ? stats.laneCount : null,
    dom_elements: stats.domElementCount !== undefined ? stats.domElementCount : null,
    dom_total_nodes: stats.domTotalNodes !== undefined ? stats.domTotalNodes : null,
    omitted_nodes: stats.omittedNodes !== undefined ? stats.omittedNodes : null,
    omitted_edges: stats.omittedEdges !== undefined ? stats.omittedEdges : null,
    omitted_lanes: stats.omittedLanes !== undefined ? stats.omittedLanes : null,
    bounded: stats.bounded === true,
    within_budget: stats.withinBudget === true,
    semantic_level: result ? result.semanticLevel : null,
    timings_ms: {
      model_ms: roundMs(timings.modelMs),
      filter_ms: roundMs(timings.filterMs),
      layout_ms: roundMs(timings.layoutMs),
      render_ms: roundMs(timings.renderMs),
      integrated_render_ms: roundMs(timings.integratedRenderMs),
      total_ms: roundMs(timings.totalMs),
    },
    graph_dom_cap: GRAPH_DOM_ELEMENT_CAP,
    threshold_ms: INITIAL_RENDER_BUDGET_MS,
    status:
      statsForSamples.p95_ms !== null && statsForSamples.p95_ms < INITIAL_RENDER_BUDGET_MS
        ? "pass"
        : "miss",
    passed:
      statsForSamples.p95_ms !== null && statsForSamples.p95_ms < INITIAL_RENDER_BUDGET_MS,
  };
  if (mode.dom_elements !== null && mode.dom_elements > GRAPH_DOM_ELEMENT_CAP) {
    mode.status = "miss";
    mode.passed = false;
  }
  return mode;
}

/**
 * Run the layout + integrated render measurements.
 *
 * @param {object} [options] `{samples, warmup, fixture, document, mode}`.
 * @returns {Promise<object>} deterministic report object (no writes).
 */
export async function runMeasureLayout(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const samples = positiveInt(opts.samples, 20, 1, 1000);
  const warmup = positiveInt(opts.warmup, 1, 0, 100);
  const fixture = opts.fixture || (await loadScaleFixture());
  const isBrowser =
    opts.mode === "browser" ||
    (opts.mode === undefined &&
      typeof window !== "undefined" &&
      typeof document !== "undefined" &&
      typeof opts.document !== "object");
  const doc =
    opts.document ||
    (isBrowser && typeof document !== "undefined" && document
      ? document
      : createFakeDocument());

  const model = buildDagModel(fixture);
  const fixtureNodes = Array.isArray(fixture && fixture.nodes) ? fixture.nodes : [];
  const fixtureWaves = Array.isArray(fixture && fixture.waves) ? fixture.waves : [];
  const waveIds = fixtureWaves
    .map((wave) => (wave && typeof wave.id === "string" ? wave.id : null))
    .filter(Boolean);

  // Layout warmup + measured samples.
  for (let index = 0; index < warmup; index += 1) {
    layoutDag(model);
  }
  const layoutSamples = [];
  let lastLayout = null;
  for (let index = 0; index < samples; index += 1) {
    const started = nowMs();
    lastLayout = layoutDag(model);
    layoutSamples.push(roundMs(nowMs() - started));
  }
  const layoutStats = statsFor(layoutSamples);
  const layoutPassed =
    layoutStats.p95_ms !== null && layoutStats.p95_ms < DAG_LAYOUT_BUDGET_MS;

  // Integrated render modes (expanded/full, collapsed, progressive).
  const modeLabels = ["expanded", "collapsed", "progressive"];
  const modes = {};
  for (const label of modeLabels) {
    const modeOpts = modeOptionsFor(label, waveIds);
    const warmupCount = label === "expanded" ? 0 : Math.min(1, warmup);
    for (let index = 0; index < warmupCount; index += 1) {
      renderIntegratedWorkflow(doc, { model, ...modeOpts });
    }
    const samplesMs = [];
    let lastResult = null;
    for (let index = 0; index < samples; index += 1) {
      const started = nowMs();
      lastResult = renderIntegratedWorkflow(doc, { model, ...modeOpts });
      samplesMs.push(roundMs(nowMs() - started));
    }
    modes[label] = renderModeResult(lastResult, label, samplesMs);
  }

  const modeP95s = modeLabels
    .map((label) => modes[label].stats.p95_ms)
    .filter((value) => typeof value === "number");
  const worstModeP95 = modeP95s.length ? Math.max(...modeP95s) : null;
  const worstModeP95Passed =
    worstModeP95 !== null && worstModeP95 < INITIAL_RENDER_BUDGET_MS;
  const domCapFailures = modeLabels.filter(
    (label) =>
      typeof modes[label].dom_elements !== "number" ||
      modes[label].dom_elements > GRAPH_DOM_ELEMENT_CAP,
  );
  const expanded = modes.expanded;
  const collapsed = modes.collapsed;
  const progressive = modes.progressive;

  const checks = [
    {
      name: "fixture_300_tasks_20_waves",
      passed:
        model.nodes.length === WORKFLOW_FIXTURE_TASKS &&
        model.waves.length === WORKFLOW_FIXTURE_WAVES &&
        fixtureNodes.length === WORKFLOW_FIXTURE_TASKS &&
        fixtureWaves.length === WORKFLOW_FIXTURE_WAVES,
      detail:
        `model nodes=${model.nodes.length} waves=${model.waves.length}; ` +
        `fixture nodes=${fixtureNodes.length} waves=${fixtureWaves.length}`,
    },
    {
      name: "layout_300_nodes_p95_under_150ms",
      passed: layoutPassed,
      detail: `p95=${layoutStats.p95_ms} ms budget=${DAG_LAYOUT_BUDGET_MS} ms`,
    },
    {
      name: "integrated_render_p95_under_3000ms",
      passed: worstModeP95Passed,
      detail: `worst mode p95=${worstModeP95} ms budget=${INITIAL_RENDER_BUDGET_MS} ms`,
    },
    {
      name: "expanded_render_mode_full_300_nodes",
      passed:
        expanded.render_mode === RENDER_MODES.FULL &&
        expanded.node_count === WORKFLOW_FIXTURE_TASKS,
      detail: `render_mode=${expanded.render_mode} node_count=${expanded.node_count}`,
    },
    {
      name: "collapsed_render_mode_present",
      passed:
        collapsed.render_mode !== null &&
        collapsed.lane_count !== null &&
        collapsed.dom_elements !== null,
      detail:
        `render_mode=${collapsed.render_mode} node_count=${collapsed.node_count} ` +
        `lane_count=${collapsed.lane_count} dom_elements=${collapsed.dom_elements}`,
    },
    {
      name: "progressive_render_mode_bounded",
      passed:
        progressive.render_mode === RENDER_MODES.PROGRESSIVE &&
        progressive.omitted_nodes !== null &&
        progressive.omitted_nodes > 0,
      detail:
        `render_mode=${progressive.render_mode} node_count=${progressive.node_count} ` +
        `omitted_nodes=${progressive.omitted_nodes} dom_elements=${progressive.dom_elements}`,
    },
    {
      name: "graph_dom_cap_1200_all_modes",
      passed: domCapFailures.length === 0,
      detail:
        domCapFailures.length === 0
          ? `max dom_elements=${Math.max(
              ...modeLabels.map((label) => modes[label].dom_elements || 0),
            )} cap=${GRAPH_DOM_ELEMENT_CAP}`
          : `modes over/missing cap: ${domCapFailures.join(",")}`,
    },
  ];

  const passed = checks.every((check) => check.passed === true);
  const method = isBrowser
    ? "Real browser DOM; renderIntegratedWorkflow/countDomElements from dag-render.mjs; layoutDag from dag-layout.mjs; fixture via public fixture_loader.mjs; performance.now()"
    : "Node fake DOM; renderIntegratedWorkflow/countDomElements from dag-render.mjs; layoutDag from dag-layout.mjs; fixture via public fixture_loader.mjs; performance.now()";

  return {
    schema_version: MEASURE_LAYOUT_VERSION,
    tool: MEASURE_LAYOUT_TOOL,
    mode: isBrowser ? "browser" : "node",
    node_version:
      !isBrowser && typeof process !== "undefined" && process.version
        ? process.version
        : null,
    fixture: {
      name: "scale-300",
      tasks: fixtureNodes.length,
      waves: fixtureWaves.length,
      model_nodes: model.nodes.length,
      model_waves: model.waves.length,
      model_edges: model.edges.length,
      layout_nodes: lastLayout && Array.isArray(lastLayout.nodes) ? lastLayout.nodes.length : null,
    },
    samples: { warmup, samples },
    budgets: {
      layout_ms: DAG_LAYOUT_BUDGET_MS,
      integrated_render_ms: INITIAL_RENDER_BUDGET_MS,
      graph_dom_elements: GRAPH_DOM_ELEMENT_CAP,
      default_render_budget: { ...DEFAULT_RENDER_BUDGET },
      progressive_budget: { ...PROGRESSIVE_BUDGET },
    },
    layout: {
      samples_ms: layoutSamples,
      stats: layoutStats,
      threshold_ms: DAG_LAYOUT_BUDGET_MS,
      status: layoutPassed ? "pass" : "miss",
      passed: layoutPassed,
    },
    render_modes: modes,
    render_modes_summary: {
      worst_mode_p95_ms: worstModeP95,
      threshold_ms: INITIAL_RENDER_BUDGET_MS,
      status: worstModeP95Passed && domCapFailures.length === 0 ? "pass" : "miss",
      passed: worstModeP95Passed && domCapFailures.length === 0,
    },
    checks,
    overall_status: passed ? "pass" : "miss",
    passed,
    method,
    read_only: true,
    writes_performed: false,
  };
}

// --------------------------------------------------------------------------- browser harness rendering

function setText(element, text) {
  if (element) {
    element.textContent = String(text);
  }
}

function clearNode(element) {
  if (!element) {
    return;
  }
  if (typeof element.replaceChildren === "function") {
    element.replaceChildren();
  } else {
    while (element.firstChild) {
      element.removeChild(element.firstChild);
    }
    element.textContent = "";
  }
}

function appendLine(doc, parent, text, tagName = "p") {
  const node = doc.createElement(tagName);
  node.textContent = String(text);
  parent.appendChild(node);
  return node;
}

function renderBrowserReport(report) {
  if (typeof document === "undefined" || !document) {
    return;
  }
  const results = document.getElementById("perf-results");
  const summary = document.getElementById("perf-summary");
  const status = document.getElementById("perf-status");
  const label = report && report.passed === true ? "PASS" : "FAIL";
  if (summary) {
    summary.textContent = `${label} — fixture ${report.fixture.tasks} tasks / ${report.fixture.waves} waves; layout p95 ${report.layout.stats.p95_ms} ms; render worst mode p95 ${report.render_modes_summary.worst_mode_p95_ms} ms`;
    summary.setAttribute("data-perf-summary", label);
  }
  if (status) {
    status.textContent =
      label === "PASS"
        ? "PASS: all measured workflow layout/render budgets and DOM caps are within budget."
        : "FAIL: one or more workflow layout/render budgets or DOM caps failed; see details.";
    status.setAttribute("data-perf-status", label.toLowerCase());
  }
  const harnessRoot = document.querySelector("[data-perf-harness]");
  if (harnessRoot && typeof harnessRoot.setAttribute === "function") {
    harnessRoot.setAttribute("data-perf-status", label.toLowerCase());
  }
  if (!results) {
    return;
  }
  clearNode(results);
  appendLine(
    document,
    results,
    `Method: ${report.method}`,
    "p",
  );
  appendLine(
    document,
    results,
    `Samples: ${report.samples.samples} measured after ${report.samples.warmup} warmup; percentile nearest-rank.`,
    "p",
  );
  const layoutLine = appendLine(
    document,
    results,
    `Pure layout: n=${report.layout.stats.n} mean=${report.layout.stats.mean_ms} ms p95=${report.layout.stats.p95_ms} ms max=${report.layout.stats.max_ms} ms (budget < ${report.layout.threshold_ms} ms) — ${report.layout.passed ? "PASS" : "FAIL"}`,
    "p",
  );
  layoutLine.setAttribute("data-metric", "workflow_layout_300_nodes");
  const list = document.createElement("ul");
  list.setAttribute("data-role", "perf-mode-results");
  for (const modeLabel of ["expanded", "collapsed", "progressive"]) {
    const mode = report.render_modes[modeLabel];
    const item = document.createElement("li");
    item.setAttribute("data-mode", modeLabel);
    item.textContent =
      `${modeLabel}: renderMode=${mode.render_mode} nodes=${mode.node_count} ` +
      `lanes=${mode.lane_count} omittedNodes=${mode.omitted_nodes} ` +
      `DOM elements=${mode.dom_elements} (cap ${GRAPH_DOM_ELEMENT_CAP}) ` +
      `p95=${mode.stats.p95_ms} ms max=${mode.stats.max_ms} ms — ${mode.passed ? "PASS" : "FAIL"}`;
    list.appendChild(item);
  }
  results.appendChild(list);
  const checksList = document.createElement("ul");
  checksList.setAttribute("data-role", "perf-checks");
  for (const check of report.checks) {
    const item = document.createElement("li");
    item.setAttribute("data-check", check.name);
    item.textContent = `${check.passed ? "PASS" : "FAIL"} ${check.name}: ${check.detail}`;
    checksList.appendChild(item);
  }
  results.appendChild(checksList);
}

function renderBrowserError(error) {
  if (typeof document === "undefined" || !document) {
    return;
  }
  const message = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  const summary = document.getElementById("perf-summary");
  const status = document.getElementById("perf-status");
  const results = document.getElementById("perf-results");
  if (summary) {
    summary.textContent = `FAIL — harness error`;
    summary.setAttribute("data-perf-summary", "FAIL");
  }
  if (status) {
    status.textContent = `FAIL: ${message}`;
    status.setAttribute("data-perf-status", "fail");
  }
  const harnessRoot = document.querySelector("[data-perf-harness]");
  if (harnessRoot && typeof harnessRoot.setAttribute === "function") {
    harnessRoot.setAttribute("data-perf-status", "fail");
  }
  if (results) {
    clearNode(results);
    appendLine(document, results, message, "p");
  }
}

export async function runBrowserHarness(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const report = await runMeasureLayout({
    mode: "browser",
    samples: positiveInt(opts.samples, 20, 1, 1000),
    warmup: positiveInt(opts.warmup, 1, 0, 100),
  });
  renderBrowserReport(report);
  return report;
}

function isBrowserHarnessPage() {
  return (
    typeof window !== "undefined" &&
    typeof document !== "undefined" &&
    Boolean(document) &&
    typeof document.querySelector === "function" &&
    Boolean(document.querySelector("[data-perf-harness]"))
  );
}

if (isBrowserHarnessPage()) {
  const marker = "__t030PerfHarnessStarted";
  if (!globalThis[marker]) {
    globalThis[marker] = true;
    runBrowserHarness().catch((error) => {
      renderBrowserError(error);
    });
  }
}

// --------------------------------------------------------------------------- Node CLI

async function maybeRunNodeCli() {
  if (
    typeof window !== "undefined" ||
    typeof process === "undefined" ||
    !process.versions ||
    typeof process.versions.node !== "string" ||
    !process.argv ||
    !process.argv[1]
  ) {
    return;
  }
  const [{ resolve }, { fileURLToPath }] = await Promise.all([
    import("node:path"),
    import("node:url"),
  ]);
  if (resolve(process.argv[1]) !== resolve(fileURLToPath(import.meta.url))) {
    return;
  }
  const args = process.argv.slice(2);
  const parsed = { json: false, quick: false, samples: null, warmup: null };
  for (let index = 0; index < args.length; index += 1) {
    const arg = args[index];
    if (arg === "--json") {
      parsed.json = true;
    } else if (arg === "--quick") {
      parsed.quick = true;
    } else if (arg === "--samples") {
      parsed.samples = Number.parseInt(args[index + 1], 10);
      index += 1;
    } else if (arg === "--warmup") {
      parsed.warmup = Number.parseInt(args[index + 1], 10);
      index += 1;
    }
  }
  const samples = Number.isFinite(parsed.samples)
    ? parsed.samples
    : parsed.quick
      ? 3
      : 20;
  const warmup = Number.isFinite(parsed.warmup)
    ? parsed.warmup
    : parsed.quick
      ? 1
      : 1;
  try {
    const report = await runMeasureLayout({ mode: "node", samples, warmup });
    report.quick = parsed.quick;
    report.invoked_argv = process.argv.slice(1);
    process.stdout.write(`${JSON.stringify(report)}\n`);
    process.exitCode = 0;
  } catch (error) {
    const payload = {
      schema_version: MEASURE_LAYOUT_VERSION,
      tool: MEASURE_LAYOUT_TOOL,
      mode: "node",
      status: "error",
      error: error instanceof Error ? `${error.name}: ${error.message}` : String(error),
    };
    process.stdout.write(`${JSON.stringify(payload)}\n`);
    process.exitCode = 1;
  }
}

await maybeRunNodeCli();

export default {
  GRAPH_DOM_ELEMENT_CAP,
  INITIAL_RENDER_BUDGET_MS,
  MEASURE_LAYOUT_TOOL,
  MEASURE_LAYOUT_VERSION,
  PROGRESSIVE_BUDGET,
  WORKFLOW_FIXTURE_TASKS,
  WORKFLOW_FIXTURE_WAVES,
  runBrowserHarness,
  runMeasureLayout,
};
