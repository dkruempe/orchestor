/**
 * Node wrapper and static-safety checks for the integrated Phase 3 workflow
 * view cases (T-028).
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/workflow-view.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as dagRender from "../../../static/js/dag-render.mjs";
import * as workflowView from "../../../static/js/views/workflow.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as workflowViewCases from "../cases/workflow-view.cases.mjs";

const WORKFLOW_PATH = "../../../static/js/views/workflow.mjs";
const DAG_RENDER_PATH = "../../../static/js/dag-render.mjs";
const CASES_PATH = "../cases/workflow-view.cases.mjs";
const CSS_PATH = "../../../static/css/workflow.css";

async function readOwned(relativePath) {
  return readFile(fileURLToPath(new URL(relativePath, import.meta.url)), "utf8");
}

test("T-028 workflow modules export expected public helpers and constants", () => {
  for (const name of [
    "renderWorkflowGraph",
    "renderWorkflowGraphSvg",
    "renderWorkflowDAG",
    "renderIntegratedWorkflow",
    "renderIntegratedWorkflowGraph",
    "buildRenderState",
    "buildNodeAccessibleLabel",
    "buildNodeTooltip",
    "buildNodeVisualLabel",
    "buildRenderState",
    "countDomElements",
    "countDomNodes",
    "normalizeRenderBudget",
    "attributeText",
    "truncateLabel",
  ]) {
    assert.equal(typeof dagRender[name], "function", `dag-render exports ${name}`);
  }
  assert.equal(dagRender.DAG_RENDER_VERSION, "1.0");
  assert.equal(dagRender.RENDER_MODES.FULL, "full");
  assert.equal(dagRender.RENDER_MODES.PROGRESSIVE, "progressive");
  assert.equal(dagRender.RENDER_MODES.EMPTY, "empty");
  assert.equal(dagRender.DEFAULT_RENDER_BUDGET.maxRenderedNodes, 320);
  assert.equal(dagRender.DEFAULT_RENDER_BUDGET.maxRenderedEdges, 320);
  assert.equal(dagRender.DEFAULT_RENDER_BUDGET.maxDomElements, 1200);
  assert.equal(dagRender.GRAPH_LABEL_LIMITS.detail > dagRender.GRAPH_LABEL_LIMITS.overview, true);

  for (const name of [
    "mount",
    "mountWorkflowView",
    "ensureWorkflowStylesheet",
    "normalizeWorkflowError",
    "renderWorkflowLoading",
    "renderWorkflowError",
    "renderWorkflowEmpty",
    "collectChildNodes",
    "countDomElements",
    "countDomNodes",
  ]) {
    assert.equal(typeof workflowView[name], "function", `workflow view exports ${name}`);
  }
  assert.deepEqual(workflowView.WORKFLOW_DOM_CAPS, {
    graph: 1200,
    table: 3000,
    taskWindowRows: 20,
    waveWindowRows: 20,
  });
  assert.equal(workflowView.WORKFLOW_VIEW_VERSION, "1.0");
  assert.equal(workflowView.WORKFLOW_STYLESHEET, "/static/css/workflow.css");
  assert.equal(workflowView.WORKFLOW_MODULE_STYLESHEET, "/static/css/workflow.css");
  assert.deepEqual(workflowView.styles, ["/static/css/workflow.css"]);
  assert.equal(workflowView.WORKFLOW_TABLE_ID, "workflow-task-table");
  assert.match(workflowView.WORKFLOW_READONLY_NOTE, /cannot schedule or parallelize work/);
  assert.match(workflowView.WORKFLOW_LIMITATIONS.activeNotLiveness, /not proven process liveness/);
  assert.match(workflowView.WORKFLOW_LIMITATIONS.verifiedDispatch, /not provider-side attestation/);
});

test("T-028 JS sources contain no unsafe DOM sinks, external URLs, mutation controls or hidden storage", async () => {
  for (const relativePath of [WORKFLOW_PATH, DAG_RENDER_PATH, CASES_PATH]) {
    const source = await readOwned(relativePath);
    for (const forbidden of [
      "innerHTML",
      "outerHTML",
      "insertAdjacentHTML",
      "document.write",
      "eval(",
      "new Function",
      "fetch(",
      "XMLHttpRequest",
      "localStorage",
      "sessionStorage",
      "WebSocket",
      "sendBeacon",
      "setAttribute(\"style\"",
      "setAttribute('style'",
    ]) {
      assert.equal(
        source.includes(forbidden),
        false,
        `${relativePath} must not contain ${forbidden}`,
      );
    }
    assert.equal(/https?:\/\//i.test(source), false, `${relativePath} must not contain external URLs`);
    assert.equal(
      /["'](?:POST|PUT|PATCH|DELETE)["']/.test(source),
      false,
      `${relativePath} must not reference mutating HTTP methods`,
    );
    assert.equal(
      /\b(?:Approve|Delete|Submit|Abort|Replan|Start workflow|Stop workflow)\b/.test(source),
      false,
      `${relativePath} must not contain mutation action labels`,
    );
  }
  for (const relativePath of [WORKFLOW_PATH, DAG_RENDER_PATH]) {
    const source = await readOwned(relativePath);
    assert.equal(
      /createElement\(\s*["'](?:form|input|select|textarea)["']/i.test(source),
      false,
      `${relativePath} must not create form controls directly`,
    );
  }

  const workflowSource = await readOwned(WORKFLOW_PATH);
  for (const expected of [
    'from "../styles.mjs"',
    'from "../dom.mjs"',
    'from "../dag-render.mjs"',
    'from "../task-drawer.mjs"',
    'from "./workflow-filters.mjs"',
    'from "../viewport.mjs"',
    'from "../collapse.mjs"',
    'from "../filters.mjs"',
    'from "../dag-model.mjs"',
    'from "../sse-client.mjs"',
    "workflow.css",
    "createSseClient",
    "setupSse",
    "setConnectionState",
    "getConnectionState",
    "loadStylesheet",
    "ensureWorkflowStylesheet",
    "apiGetEnvelope",
    "apiGet",
    "/workflow",
    "/reviews",
    "/tasks/",
    "aria-busy",
    "aria-live",
    "aria-describedby",
    "role: \"region\"",
    "aria-keyshortcuts",
    "aria-activedescendant",
    "aria-expanded",
    "aria-controls",
    "aria-selected",
    "data-focus-key",
    "reducedMotion",
    "prefersReducedMotion",
    "renderWorkflowGraph",
    "renderReviewsContent",
    "renderTaskTable",
    "renderWaveTable",
    "handleCollapseToggle",
    "handleViewportControlAction",
    "selectTask",
    "handleDrawerClose",
    "collectChildNodes",
    "countDomElements",
    "countDomNodes",
    "wf-cell-stack",
    "workflow:table-target",
    "focusTableTarget",
    "handleViewportNodeKeydown",
    "syncViewportControls",
    "createViewportPersistenceScheduler",
    "coalesceInput",
    "scheduleFilter",
    "flushFilters",
    "cancelFilters",
    "getFilterScheduleState",
    "wf-table-pager",
    "page-prev",
    "page-next",
    "WORKFLOW_DOM_CAPS",
    "getDomStats",
    "getPerformanceStats",
  ]) {
    assert.equal(
      workflowSource.includes(expected),
      true,
      `workflow.mjs implements ${expected}`,
    );
  }
  assert.equal(workflowSource.includes("TABLE_DOM_ELEMENT_CAP = 3000"), true, "table DOM cap declared as 3000");
  assert.equal(workflowSource.includes("GRAPH_DOM_ELEMENT_CAP = 1200"), true, "graph DOM cap declared as 1200");
  assert.equal(workflowSource.includes("wf-table-row"), true, "table skip target coordinates existing workflow.css focus-visible class");
  assert.equal(workflowSource.includes("mutationControls"), false, "workflow view declares no mutation controls");

  const renderSource = await readOwned(DAG_RENDER_PATH);
  for (const expected of [
    "renderIntegratedWorkflow",
    "renderWorkflowGraph",
    "buildRenderState",
    "countDomElements",
    "countDomNodes",
    "DEFAULT_RENDER_BUDGET",
    "RENDER_MODES",
    "viewBox",
    "aria-activedescendant",
    "aria-pressed",
    "aria-label",
    "aria-hidden",
    "role: \"button\"",
    "data-render-mode",
    "marker-end",
    "semanticLevel",
    "renderMode",
    "timings",
    "omittedNodes",
    "domElementCount",
    "ACTIVE_NOT_LIVENESS_LIMITATION",
    "VERIFIED_LIMITATION",
    "planProgressiveRender",
    "recomputeCollapseLayout",
    "filterWorkflow",
    "createViewportState",
  ]) {
    assert.equal(
      renderSource.includes(expected),
      true,
      `dag-render.mjs implements ${expected}`,
    );
  }
  assert.equal(renderSource.includes('from "./dom.mjs"'), true, "dag-render uses safe DOM helpers");
  assert.equal(renderSource.includes('from "./format.mjs"'), true, "dag-render uses format/limitation helpers");

  const caseSource = await readOwned(CASES_PATH);
  assert.equal(caseSource.includes('from "../fixture_loader.mjs"'), true, "cases import public fixture_loader");
  assert.equal(caseSource.includes("loadScaleFixture"), true, "cases use loadScaleFixture");
  assert.equal(caseSource.includes("readFile"), false, "cases must not read fixture files directly");
  assert.equal(caseSource.includes("node:fs"), false, "cases stay browser-harness compatible");
  for (const expected of [
    "<script>",
    "javascript:",
    "data:",
    "vbscript:",
    "file:",
    "onerror",
    "onclick",
    "iframe",
    "WORKFLOW_RENDER_PERF",
    "WORKFLOW_FILTER_INTEGRATION_PERF",
    "collectChildNodes",
    "NonArrayNodeList",
    "workflow:table-target",
    "Common objective",
    "objective",
    "handleViewportNodeKeydown",
    "300",
    "20",
  ]) {
    assert.equal(caseSource.includes(expected), true, `cases cover ${expected}`);
  }
});

test("workflow.css styles SVG graph, table, drawer, legends, focus, reduced motion, targets and 320px reflow without external references", async () => {
  const raw = await readOwned(CSS_PATH);
  const css = raw.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const expected of [
    ".wf-workflow-view",
    ".wf-header",
    ".wf-summary",
    ".wf-graph-toolbar",
    ".wf-graph-viewport",
    ".wf-graph-svg",
    ".wf-graph-empty",
    ".wf-lane",
    ".wf-lane.is-current",
    ".wf-lane-label",
    ".wf-group",
    ".wf-collapsed-placeholder",
    ".wf-edge",
    ".wf-edge.is-selected",
    ".wf-wave-edge",
    ".wf-node",
    ".wf-node.is-selected",
    ".wf-node.in-current-wave",
    ".wf-node.has-override",
    ".wf-node-label",
    ".wf-selection-status",
    ".wf-limitation",
    ".freshness-limitation",
    ".wf-verified-limitation",
    ".wf-legend-section",
    ".wf-reviews-section",
    ".wf-review-item",
    ".wf-finding-item",
    ".wf-table-section",
    ".wf-table-wrap",
    ".wf-table",
    ".wf-table-row.is-selected",
    ".wf-wave-row.is-current",
    ".wf-cell-freshness",
    ".wf-cell-gate",
    ".wf-cell-stack",
    ".wf-table-row:focus-visible",
    ".wf-drawer",
    ".wf-drawer-dialog",
    ".wf-drawer-close",
    ".wf-drawer-dependency-link",
    "position: fixed",
    "width: 100%",
    "max-width: 100%",
    "flex-wrap: wrap",
    "min-height: var(--target-min, 24px)",
    "min-width: var(--target-min, 24px)",
    ":focus-visible",
    "outline: 3px solid",
    "prefers-reduced-motion: reduce",
    "prefers-reduced-motion: no-preference",
    "max-width: 320px",
    "overflow-wrap: anywhere",
    "min-width: 0",
    "overflow-x: auto",
  ]) {
    assert.equal(css.includes(expected), true, `workflow.css includes ${expected}`);
  }
  assert.equal(/url\s*\(/i.test(css), false, "no CSS url() references");
  assert.equal(css.includes("@import"), false, "no CSS imports");
  assert.equal(/https?:\/\//i.test(css), false, "no external URLs");
  assert.equal(/@font-face/i.test(css), false, "no external fonts");
  assert.equal(/@keyframes/i.test(css), false, "no concurrency-implying/keyframe animations");
  assert.equal(/<(?:form|button|input|select|textarea)\b/i.test(css), false, "class-only selectors, no form control elements");
  assert.equal(
    /\.wf-cell(?:-freshness|-gate|-verification)\b[^{}]*\{[^}]*display\s*:\s*flex/.test(css),
    false,
    "table cell selectors never override display:table-cell with flex",
  );
  assert.match(css, /\.wf-cell\s*\{[^}]*display:\s*table-cell/, "table cells remain table-cell");
  assert.match(css, /\.wf-cell-stack\s*\{[^}]*display:\s*flex/, ".wf-cell-stack inner wrapper carries flex layout");
  assert.match(css, /\.wf-table-row:focus-visible[\s\S]*?outline:\s*3px solid/, "focused table skip target has visible focus outline");
  assert.equal(
    /\.wf-drawer-close[^{}]*\{[^}]*min-height\s*:\s*(?:0|(?:[0-9]|1\d|2[0-3])(?:\.\d+)?(?:px|rem))\b/.test(css),
    false,
    "drawer close target never shrinks below 24px",
  );
  assert.equal(
    /\.wf-control[^{}]*\{[^}]*min-height\s*:\s*(?:0|(?:[0-9]|1\d|2[0-3])(?:\.\d+)?(?:px|rem))\b/.test(css),
    false,
    "view controls never shrink below 24px",
  );
  assert.match(css, /@media\s*\(max-width:\s*768px\)/);
  assert.match(css, /@media\s*\(max-width:\s*480px\)/);
  assert.match(css, /@media\s*\(max-width:\s*320px\)/);
  const reflowBlock = /@media\s*\(max-width:\s*320px\)\s*\{([\s\S]*?)\n\}/.exec(css);
  assert.ok(reflowBlock, "320px reflow breakpoint present");
  assert.match(reflowBlock[1], /width:\s*100%/);
  assert.match(reflowBlock[1], /overflow-x:\s*auto/);
  assert.match(reflowBlock[1], /max-width:\s*100%/);
});

const specs = collectExportedCases(workflowViewCases, "workflow-view");
assert.ok(specs.length > 0, "workflow-view cases must be exported for testkit discovery");
assert.ok(specs.length >= 10, "workflow-view cases cover rendering, keyboard, filters, viewport, collapse, refresh, states, escaping and scale");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
