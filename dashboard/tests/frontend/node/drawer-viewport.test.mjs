/**
 * Node wrapper and static-safety checks for the shared T-027 task drawer,
 * viewport and collapse/large-graph cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/drawer-viewport.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as taskDrawer from "../../../static/js/task-drawer.mjs";
import * as viewport from "../../../static/js/viewport.mjs";
import * as collapse from "../../../static/js/collapse.mjs";
import * as dagRender from "../../../static/js/dag-render.mjs";
import { SEMANTIC_ZOOM } from "../../../static/js/dag-layout.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as drawerViewportCases from "../cases/drawer-viewport.cases.mjs";

const DRAWER_PATH = "../../../static/js/task-drawer.mjs";
const VIEWPORT_PATH = "../../../static/js/viewport.mjs";
const COLLAPSE_PATH = "../../../static/js/collapse.mjs";
const DAG_RENDER_PATH = "../../../static/js/dag-render.mjs";
const CASE_PATH = "../cases/drawer-viewport.cases.mjs";
const CSS_PATH = "../../../static/css/workflow-controls.css";
const WORKFLOW_CSS_PATH = "../../../static/css/workflow.css";

async function readOwned(relativePath) {
  return readFile(fileURLToPath(new URL(relativePath, import.meta.url)), "utf8");
}

test("T-027 modules export expected public helpers and bounded constants", () => {
  for (const name of [
    "buildTaskDrawerSemantics",
    "getDrawerAriaAttributes",
    "createTaskDrawerState",
    "reduceTaskDrawerState",
    "normalizeTaskDetail",
    "buildTaskFreshness",
    "classifyTaskError",
    "resolveSelectedTaskError",
    "isUnknownTaskError",
    "isStaleTaskError",
    "isValidTaskId",
    "mountTaskDrawer",
    "createTaskDrawer",
    "renderTaskDrawerShell",
    "renderTaskDrawerLoading",
    "renderTaskDrawerError",
    "renderTaskDetailContent",
    "renderTaskDrawerBody",
    "renderTaskDrawer",
    "getDrawerFocusableElements",
    "moveFocusIntoDrawer",
    "trapFocusKeydown",
    "handleDrawerKeydown",
    "applyDrawerBackgroundInert",
    "restoreDrawerBackgroundInert",
    "collectBackgroundElements",
    "isFocusContainedInDrawer",
    "ensureWorkflowControlsStylesheet",
  ]) {
    assert.equal(typeof taskDrawer[name], "function", `task-drawer exports ${name}`);
  }
  assert.equal(taskDrawer.TASK_DRAWER_VERSION, "1.0");
  assert.equal(taskDrawer.TASK_DRAWER_ROLE, "dialog");
  assert.equal(taskDrawer.WORKFLOW_CONTROLS_STYLESHEET, "/static/css/workflow-controls.css");
  assert.deepEqual(taskDrawer.styles, ["/static/css/workflow-controls.css"]);
  assert.equal(taskDrawer.TASK_DRAWER_STATES.UNKNOWN_TASK, "unknown_task");
  assert.equal(taskDrawer.TASK_DRAWER_STATES.STALE_TASK, "stale_task");

  for (const name of [
    "createViewportState",
    "clampZoom",
    "clampPan",
    "zoomAtPoint",
    "zoomBy",
    "zoomIn",
    "zoomOut",
    "panBy",
    "panTo",
    "panDirection",
    "fitToBounds",
    "resetViewport",
    "extractLayoutBounds",
    "extractViewportSize",
    "formatViewportTransform",
    "toSvgViewBox",
    "getMotionPreference",
    "prefersReducedMotion",
    "getViewportControls",
    "getViewportControlState",
    "getViewportStateDescription",
    "getViewportKeyAction",
    "shouldHandleViewportKey",
    "handleViewportKeydown",
    "handleViewportNodeKeydown",
    "handleViewportWheel",
    "preventWheelPageScroll",
    "createPanGesture",
    "createViewportPersistenceScheduler",
    "shouldSuppressNodeActivation",
    "suppressAccidentalNodeActivation",
    "panFromGesture",
    "renderViewportControls",
    "syncViewportControls",
  ]) {
    assert.equal(typeof viewport[name], "function", `viewport exports ${name}`);
  }
  assert.equal(viewport.VIEWPORT_VERSION, "1.0");
  assert.equal(viewport.ZOOM_MIN, 0.25);
  assert.equal(viewport.ZOOM_MAX, 3);
  assert.equal(viewport.ZOOM_MIN, SEMANTIC_ZOOM.minZoom);
  assert.equal(viewport.ZOOM_MAX, SEMANTIC_ZOOM.maxZoom);
  assert.equal(viewport.PAN_STEP_PX, 80);
  assert.equal(viewport.VIEWPORT_WHEEL_LISTENER_OPTIONS.passive, false);
  assert.equal(viewport.VIEWPORT_KEYBOARD_MAP["+"] , "zoom-in");
  assert.equal(viewport.VIEWPORT_KEYBOARD_MAP.ArrowLeft, "pan-left");
  assert.equal(viewport.VIEWPORT_NODE_KEY_MAP["+"] , "zoom-in");
  assert.equal(viewport.VIEWPORT_NODE_KEY_MAP.ArrowLeft, undefined);
  assert.equal(viewport.VIEWPORT_NODE_KEY_MAP.Home, undefined);
  assert.match(viewport.VIEWPORT_KEYBOARD_HELP, /\+ or = zoom in/);
  assert.match(viewport.VIEWPORT_KEYBOARD_HELP, /Arrow keys pan/);
  assert.match(viewport.VIEWPORT_KEYBOARD_HELP, /focused task node/);

  for (const name of [
    "getChildNodes",
    "estimateLabelWidthPx",
    "countDomElements",
    "countDomNodes",
    "buildNodeVisualLabel",
    "buildNodeAccessibleLabel",
    "buildNodeTooltip",
  ]) {
    assert.equal(typeof dagRender[name], "function", `dag-render exports ${name}`);
  }
  assert.equal(dagRender.GRAPH_LABEL_LIMITS.overview <= dagRender.GRAPH_LABEL_LIMITS.compact, true);
  assert.equal(dagRender.GRAPH_LABEL_LIMITS.compact <= dagRender.GRAPH_LABEL_LIMITS.detail, true);
  assert.equal(
    dagRender.GRAPH_NODE_LABEL_MAX_WIDTH < dagRender.DEFAULT_RENDER_LAYOUT_OPTIONS.nodeWidth,
    true,
    "label budget fits within 196px node rect",
  );
  assert.equal(dagRender.GRAPH_NODE_LABEL_FONT_SIZE >= 10.5, true, "label font size readable");

  for (const name of [
    "createCollapseState",
    "collapseStateFromLayout",
    "toggleWaveCollapse",
    "setWaveCollapsed",
    "collapseWave",
    "expandWave",
    "toggleGroupCollapse",
    "collapseAllWaves",
    "expandAllWaves",
    "preserveCollapseAcrossRefresh",
    "updateCollapseContext",
    "applyCollapseStateToLayoutOptions",
    "recomputeCollapseLayout",
    "getSemanticZoomMode",
    "simplifyNodeLabel",
    "simplifyNodeLabels",
    "computeLargeGraphBudget",
    "estimateDomElements",
    "planProgressiveRender",
    "getWaveToggleControls",
    "getGroupToggleControls",
    "getCollapseSummary",
  ]) {
    assert.equal(typeof collapse[name], "function", `collapse exports ${name}`);
  }
  assert.equal(collapse.COLLAPSE_VERSION, "1.0");
  assert.equal(collapse.LARGE_GRAPH_TASK_THRESHOLD, 150);
  assert.equal(collapse.DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedNodes, 320);
  assert.equal(collapse.DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedEdges, 320);
  assert.equal(collapse.DEFAULT_LARGE_GRAPH_BUDGET.maxDomElements, 1200);
  assert.equal(collapse.SEMANTIC_ZOOM_THRESHOLDS.overviewMax, SEMANTIC_ZOOM.thresholds.overviewMax);
});

test("T-027 JS sources have no unsafe sinks, external URLs, storage/network access or mutation controls", async () => {
  for (const relativePath of [DRAWER_PATH, VIEWPORT_PATH, COLLAPSE_PATH, DAG_RENDER_PATH, CASE_PATH]) {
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
      /createElement\(\s*["'](?:form|input|select|textarea)["']/i.test(source),
      false,
      `${relativePath} must not create form controls`,
    );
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

  const drawerSource = await readOwned(DRAWER_PATH);
  assert.equal(drawerSource.includes('from "./dom.mjs"'), true, "task-drawer uses safe dom helpers");
  assert.equal(drawerSource.includes('from "./format.mjs"'), true, "task-drawer uses format helpers");
  assert.equal(drawerSource.includes('from "./styles.mjs"'), true, "task-drawer uses styles loader");
  for (const expected of [
    "TASK_DRAWER_ROLE",
    "aria-modal",
    "aria-labelledby",
    "aria-describedby",
    "inert",
    "Escape",
    "drawer-close",
    "drawer-retry",
    "drawer-error",
    "dependency-link",
    "drawer-freshness",
    "drawer-limitations",
    "READONLY",
  ]) {
    assert.equal(drawerSource.includes(expected), true, `task-drawer implements ${expected}`);
  }
  assert.equal(
    drawerSource.includes("mutationControls: []"),
    true,
    "drawer detail model declares no mutation controls",
  );
  assert.equal(drawerSource.includes("tabindex: \"-1\""), true, "drawer container focus fallback tabindex");

  const viewportSource = await readOwned(VIEWPORT_PATH);
  assert.equal(viewportSource.includes('from "./dag-layout.mjs"'), true, "viewport reuses dag-layout semantic zoom bounds");
  for (const expected of [
    "VIEWPORT_KEYBOARD_MAP",
    "ArrowLeft",
    "ArrowUp",
    "prefers-reduced-motion",
    "aria-label",
    "aria-keyshortcuts",
    "role\", \"toolbar\"",
    "passive: false",
    "DRAG_THRESHOLD_PX",
    "shouldSuppressNodeActivation",
    "preventDefault",
  ]) {
    assert.equal(viewportSource.includes(expected), true, `viewport implements ${expected}`);
  }

  const collapseSource = await readOwned(COLLAPSE_PATH);
  assert.equal(collapseSource.includes('from "./dag-layout.mjs"'), true, "collapse reuses dag-layout");
  assert.equal(/document\.|window\.|querySelector|getElementById/.test(collapseSource), false, "collapse is DOM-agnostic");
  for (const expected of [
    "maxRenderedNodes",
    "maxDomElements",
    "planProgressiveRender",
    "getSemanticZoomMode",
    "simplifyNodeLabel",
    "selectionPreserved",
    "filtersPreserved",
    "ariaExpanded",
    "recomputeCollapseLayout",
  ]) {
    assert.equal(collapseSource.includes(expected), true, `collapse implements ${expected}`);
  }
  assert.equal(collapseSource.includes("priorityOnly"), true, "collapse exposes priority-only pagination metadata");
  assert.equal(/selectionEdgePriority\.includes|priorityLanes\.includes/.test(collapseSource), false, "collapse uses Sets for priority membership");

  // Array.isArray-only childNodes guards must stay removed in owned helpers.
  for (const relativePath of [DRAWER_PATH, DAG_RENDER_PATH, VIEWPORT_PATH]) {
    const source = await readOwned(relativePath);
    assert.equal(
      /Array\.isArray\(\s*(?:root|parent|node|el|element)\.childNodes\s*\)/.test(source),
      false,
      `${relativePath} must not use Array.isArray(root.childNodes)-only traversal`,
    );
  }

  const caseSource = await readOwned(CASE_PATH);
  assert.equal(caseSource.includes('from "../fixture_loader.mjs"'), true, "cases import public fixture_loader");
  assert.equal(caseSource.includes("loadScaleFixture"), true, "cases use loadScaleFixture");
  assert.equal(caseSource.includes("readFile"), false, "cases must not read files directly");
  assert.equal(caseSource.includes("node:fs"), false, "cases stay browser-harness compatible");
});

test("workflow-controls.css supports full-width narrow drawer, wrapping, >=24px targets, focus-visible, reduced-motion and 320px reflow", async () => {
  const raw = await readOwned(CSS_PATH);
  const css = raw.replace(/\/\*[\s\S]*?\*\//g, "");
  for (const expected of [
    ".wf-drawer",
    ".wf-drawer-dialog",
    ".wf-drawer-panel",
    ".wf-drawer-close",
    ".wf-drawer-retry",
    ".wf-drawer-dependency-link",
    ".wf-drawer-error",
    ".wf-drawer-freshness",
    ".wf-viewport-controls",
    ".wf-viewport-control",
    ".wf-collapse-controls",
    ".wf-collapse-control",
    "position: fixed",
    "max-width: 100%",
    "width: 100%",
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
  ]) {
    assert.equal(css.includes(expected), true, `workflow-controls.css includes ${expected}`);
  }
  assert.equal(/url\s*\(/i.test(css), false, "no CSS url() references");
  assert.equal(css.includes("@import"), false, "no CSS imports");
  assert.equal(/https?:\/\//i.test(css), false, "no external URLs");
  assert.equal(/@font-face/i.test(css), false, "no external fonts");
  assert.equal(/<(?:form|button|input|select|textarea)\b/i.test(css), false, "class-only selectors, no form control elements");
  assert.equal(
    /\.wf-drawer-close[^{}]*\{[^}]*min-height\s*:\s*(?:0|(?:[0-9]|1\d|2[0-3])(?:\.\d+)?(?:px|rem))\b/.test(css),
    false,
    "close targets never shrink below 24px",
  );
  // Narrow breakpoint makes the drawer full width and stacks controls without horizontal scroll.
  const narrowBlock = /@media\s*\(max-width:\s*768px\)\s*\{([\s\S]*?)\n\}/.exec(css);
  assert.ok(narrowBlock, "768px narrow breakpoint present");
  assert.match(narrowBlock[1], /\.wf-drawer-dialog[\s\S]*width:\s*100%/);
  const reflowBlock = /@media\s*\(max-width:\s*320px\)\s*\{([\s\S]*?)\n\}/.exec(css);
  assert.ok(reflowBlock, "320px reflow breakpoint present");
  assert.match(reflowBlock[1], /width:\s*100%/);
});

test("workflow.css keeps table-cell layout with .wf-cell-stack, clamped readable labels and compact scrollable 20-wave/320px toolbars with targets, focus and reduced motion", async () => {
  const workflowCss = (await readOwned(WORKFLOW_CSS_PATH)).replace(/\/\*[\s\S]*?\*\//g, "");
  const controlsCss = (await readOwned(CSS_PATH)).replace(/\/\*[\s\S]*?\*\//g, "");
  const rules = [];
  for (const css of [workflowCss, controlsCss]) {
    const ruleRe = /([^{}]+)\{([^{}]*)\}/g;
    let match;
    while ((match = ruleRe.exec(css))) {
      rules.push({ source: css === workflowCss ? "workflow" : "controls", selector: match[1].trim(), declarations: match[2] });
    }
  }
  const cellStackRule = rules.find((rule) => /\.wf-cell-stack\b/.test(rule.selector));
  assert.ok(cellStackRule, ".wf-cell-stack rule present");
  assert.match(cellStackRule.declarations, /display\s*:\s*flex/);
  assert.match(cellStackRule.declarations, /flex-direction\s*:\s*column/);
  assert.match(cellStackRule.declarations, /min-width\s*:\s*0/);
  for (const selector of [".wf-cell-freshness", ".wf-cell-gate", ".wf-cell-verification"]) {
    const hasFlex = rules.some(
      (rule) =>
        new RegExp(`${selector.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}\\b`).test(rule.selector) &&
        /display\s*:\s*flex/.test(rule.declarations),
    );
    assert.equal(hasFlex, false, `${selector} must not override table-cell display with flex`);
  }
  for (const selector of [".wf-th", ".wf-cell"]) {
    const rule = rules.find((item) => item.selector.split(",").map((part) => part.trim()).includes(selector));
    assert.ok(rule, `${selector} rule present`);
    assert.match(rule.declarations, /display\s*:\s*table-cell/, `${selector} stays table-cell`);
  }

  const labelRule = rules.find(
    (rule) => rule.source === "workflow" && rule.selector.split(",").map((part) => part.trim()).includes(".wf-node-label"),
  );
  assert.ok(labelRule, ".wf-node-label rule present");
  const labelFont = /font-size\s*:\s*([0-9.]+)px/.exec(labelRule.declarations);
  assert.ok(labelFont, ".wf-node-label font-size declared");
  assert.ok(Number(labelFont[1]) >= 10.5, "node label font size is readable (>=10.5px)");
  assert.ok(Number(labelFont[1]) === dagRender.GRAPH_NODE_LABEL_FONT_SIZE, "CSS font size matches dag-render label metric");
  assert.match(labelRule.declarations, /text-overflow\s*:\s*ellipsis/);
  assert.match(labelRule.declarations, /white-space\s*:\s*nowrap/);
  assert.match(labelRule.declarations, /overflow\s*:\s*hidden/);

  const workflowRulesText = workflowCss;
  const controlsRulesText = controlsCss;
  for (const [name, css] of [["workflow.css", workflowRulesText], ["workflow-controls.css", controlsRulesText]]) {
    assert.match(css, /\.wf-collapse-controls\s*\{[\s\S]*?max-height\s*:/, `${name} collapse toolbar scroll cap`);
    assert.match(css, /\.wf-collapse-controls\s*\{[\s\S]*?overflow-y\s*:\s*auto/, `${name} collapse toolbar scrollable`);
    assert.match(css, /flex-wrap\s*:\s*wrap/, `${name} controls wrap`);
    assert.match(css, /min-height\s*:\s*var\(--target-min,\s*24px\)/, `${name} 24px targets`);
    assert.match(css, /min-width\s*:\s*var\(--target-min,\s*24px\)/, `${name} 24px target width`);
    assert.match(css, /:focus-visible/, `${name} focus-visible`);
    assert.match(css, /outline\s*:\s*3px\s+solid/, `${name} visible focus outline`);
    assert.match(css, /prefers-reduced-motion:\s*reduce/, `${name} reduced motion`);
    assert.match(css, /prefers-reduced-motion:\s*no-preference/, `${name} no-preference motion`);
    assert.match(css, /max-width\s*:\s*320px/, `${name} 320px breakpoint`);
    assert.equal(/url\s*\(/i.test(css), false, `${name} has no CSS url()`);
    assert.equal(css.includes("@import"), false, `${name} has no CSS imports`);
    assert.equal(/https?:\/\//i.test(css), false, `${name} has no external URLs`);
    assert.equal(/@font-face/i.test(css), false, `${name} has no external fonts`);
    assert.equal(/<(?:form|button|input|select|textarea)\b/i.test(css), false, `${name} has class-only selectors`);
  }
  const workflowReflow = /@media\s*\(max-width:\s*320px\)\s*\{([\s\S]*?)\n\}/.exec(workflowCss);
  const controlsReflow = /@media\s*\(max-width:\s*320px\)\s*\{([\s\S]*?)\n\}/.exec(controlsCss);
  assert.ok(workflowReflow, "workflow.css 320px block present");
  assert.ok(controlsReflow, "workflow-controls.css 320px block present");
  for (const [name, block] of [["workflow.css", workflowReflow[1]], ["workflow-controls.css", controlsReflow[1]]]) {
    assert.match(block, /\.wf-collapse-controls\s*\{[\s\S]*?flex-direction\s*:\s*row/, `${name} compact row toolbar at 320px`);
    assert.match(block, /\.wf-collapse-controls\s*\{[\s\S]*?flex-wrap\s*:\s*wrap/, `${name} toolbar wraps at 320px`);
    assert.match(block, /\.wf-collapse-controls\s*\{[\s\S]*?max-height\s*:[^}]*overflow-y\s*:\s*auto/, `${name} toolbar scrollable at 320px`);
    assert.match(block, /\.wf-collapse-control\s*\{[\s\S]*?flex\s*:\s*1\s+1/, `${name} collapse chips share row at 320px`);
  }
  const fullWidthCollapseRules = rules.filter(
    (rule) =>
      /\.wf-collapse-control\b/.test(rule.selector) &&
      /(?:^|[;\s])width\s*:\s*100%/.test(rule.declarations),
  );
  assert.equal(
    fullWidthCollapseRules.length,
    0,
    `20-wave collapse controls never become full-width stacked buttons: ${fullWidthCollapseRules
      .map((rule) => rule.selector.replace(/\s+/g, " "))
      .join(" | ")}`,
  );
});

const specs = collectExportedCases(drawerViewportCases, "drawer-viewport");
assert.ok(specs.length > 0, "drawer-viewport cases must be exported for testkit discovery");
assert.ok(specs.length >= 10, "drawer-viewport cases cover drawer, viewport and collapse behavior");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
