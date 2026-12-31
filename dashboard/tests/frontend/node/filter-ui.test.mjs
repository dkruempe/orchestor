/**
 * Node wrapper and static-safety checks for the shared workflow filter UI
 * cases (T-026).
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/filter-ui.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as filterState from "../../../static/js/filter-state.mjs";
import * as workflowFilters from "../../../static/js/views/workflow-filters.mjs";
import { FILTER_BUDGET_MS } from "../../../static/js/filters.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as filterUiCases from "../cases/filter-ui.cases.mjs";

const FILTER_STATE_PATH = "../../../static/js/filter-state.mjs";
const WORKFLOW_FILTERS_PATH = "../../../static/js/views/workflow-filters.mjs";
const FILTER_CSS_PATH = "../../../static/css/filters.css";
const FILTER_CASES_PATH = "../cases/filter-ui.cases.mjs";

async function readOwned(relativePath) {
  return readFile(fileURLToPath(new URL(relativePath, import.meta.url)), "utf8");
}

test("filter UI modules export expected public helpers and metadata", () => {
  for (const name of [
    "createFilterUiState",
    "updateFilterUiValue",
    "removeFilterUiValue",
    "clearAllFilterValues",
    "refreshFilterUiState",
    "parseFilterUrl",
    "serializeFilterUrl",
    "buildFilterControlOptions",
    "buildFilterAnnouncementText",
    "announceFilterState",
    "buildFilterUiChips",
    "toFilterViewState",
    "createFilterInputScheduler",
    "schedule",
    "scheduleFilter",
    "applyNow",
    "flush",
    "cancel",
    "canonicalFilterKey",
  ]) {
    assert.equal(typeof filterState[name], "function", `filter-state exports ${name}`);
  }
  assert.equal(filterState.FILTER_UI_UPDATE_BUDGET_MS, 100);
  assert.equal(filterState.FILTER_UI_BUDGET.tasks, 300);
  assert.equal(filterState.FILTER_UI_BUDGET.inputCoalesceMs, 120);
  assert.equal(filterState.FILTER_INPUT_COALESCE_MS, 120);
  assert.equal(filterState.DEFAULT_FILTER_INPUT_DEBOUNCE_MS, 120);
  assert.equal(filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY, "workflow-filters");
  assert.deepEqual(filterState.FILTER_SEARCH_FIELDS, ["id", "title", "objective"]);
  assert.equal(filterState.FILTER_CONTROL_DEFINITIONS.length, 7);
  assert.deepEqual(
    filterState.FILTER_CONTROL_DEFINITIONS.map((definition) => definition.key),
    ["query", "status", "freshness", "wave", "agent", "agentProfile", "reviewGate"],
  );

  for (const name of [
    "mount",
    "update",
    "unmount",
    "ensureFiltersStylesheet",
    "getHandle",
    "schedule",
    "scheduleFilter",
    "applyNow",
    "flush",
    "cancel",
  ]) {
    assert.equal(typeof workflowFilters[name], "function", `workflow-filters exports ${name}`);
  }
  assert.equal(workflowFilters.FILTERS_STYLESHEET, "/static/css/filters.css");
  assert.equal(workflowFilters.FILTERS_MODULE_STYLESHEET, "/static/css/filters.css");
  assert.deepEqual(workflowFilters.styles, ["/static/css/filters.css"]);
  assert.equal(workflowFilters.FILTER_TARGET_SIZE_PX, 24);
  assert.equal(workflowFilters.FILTER_UI_BUDGET_MS, 100);
  assert.equal(workflowFilters.FILTER_INPUT_COALESCE_MS, 120);
  assert.deepEqual(workflowFilters.FILTER_SEARCH_FIELDS, ["id", "title", "objective"]);
  assert.equal(FILTER_BUDGET_MS, 50);
});

test("filter UI JS sources contain no unsafe HTML sink, eval, storage or network access", async () => {
  for (const relativePath of [FILTER_STATE_PATH, WORKFLOW_FILTERS_PATH, FILTER_CASES_PATH]) {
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
    ]) {
      assert.equal(
        source.includes(forbidden),
        false,
        `${relativePath} must not contain ${forbidden}`,
      );
    }
    assert.equal(/https?:\/\//i.test(source), false, `${relativePath} must not contain external URLs`);
  }

  const stateSource = await readOwned(FILTER_STATE_PATH);
  assert.equal(stateSource.includes('from "./filters.mjs"'), true, "filter-state reuses filters.mjs");
  for (const expected of [
    "filterWorkflow",
    "parseFilters",
    "serializeFilters",
    "preserveStateAcrossRefresh",
    "createFilterInputScheduler",
    "scheduleFilter",
    "applyNow",
    "flush",
    "cancel",
    "FILTER_INPUT_COALESCE_MS",
  ]) {
    assert.equal(stateSource.includes(expected), true, `filter-state uses ${expected}`);
  }
  assert.equal(/document\.|window\.|querySelector|getElementById/.test(stateSource), false, "filter-state is DOM-agnostic");

  const viewSource = await readOwned(WORKFLOW_FILTERS_PATH);
  assert.equal(viewSource.includes('from "../styles.mjs"'), true, "workflow-filters imports styles.mjs");
  assert.equal(viewSource.includes('from "../filter-state.mjs"'), true, "workflow-filters imports filter-state");
  assert.equal(viewSource.includes("loadStylesheet"), true, "workflow-filters uses styles loader");
  assert.equal(viewSource.includes("filters.css"), true, "workflow-filters references filters.css");
  assert.equal(viewSource.includes("role: \"search\""), true, "controls use search landmark");
  assert.equal(viewSource.includes("aria-live"), true, "live region present");
  assert.equal(viewSource.includes("aria-label"), true, "accessible names provided");
  assert.equal(viewSource.includes("data-focus-key"), true, "focus keys present");
  for (const expected of [
    "collectChildNodes",
    "typeof collection.length === \"number\"",
    "typeof collection.item === \"function\"",
    "coalesceInput",
    "scheduleFilter",
    "applyNow",
    "flush",
    "cancel",
    "data-filter-pending",
    "objective",
  ]) {
    assert.equal(viewSource.includes(expected), true, `workflow-filters implements ${expected}`);
  }
  assert.equal(viewSource.includes("Array.isArray(root.childNodes)"), false, "workflow-filters traversal is not Array.isArray-only");

  const caseSource = await readOwned(FILTER_CASES_PATH);
  assert.equal(caseSource.includes('from "../fixture_loader.mjs"'), true, "cases import public fixture_loader");
  assert.equal(caseSource.includes("loadScaleFixture"), true, "cases use loadScaleFixture");
  assert.equal(caseSource.includes("readFile"), false, "cases must not read fixture files directly");
  assert.equal(caseSource.includes("node:fs"), false, "cases stay browser-harness compatible");
  for (const expected of [
    "objectiveonlytermzqx7391",
    "createManualTimerAndClock",
    "FILTER_COALESCE_PERF",
    "makeArrayLikeCollection",
    "Array.isArray(root.childNodes)",
    "FILTER_SEARCH_FIELDS",
  ]) {
    assert.equal(caseSource.includes(expected), true, `filter-ui cases cover ${expected}`);
  }
});

test("filters.css is scoped, target-size >=24px, focus-visible, reduced-motion, 320px reflow and external-URL free", async () => {
  const css = await readOwned(FILTER_CSS_PATH);
  assert.equal(css.includes(".wf-filters"), true, "scoped root selector");
  assert.equal(css.includes("min-height: var(--target-min, 24px)"), true, "min-height target >=24px");
  assert.equal(css.includes("min-width: var(--target-min, 24px)"), true, "min-width target >=24px");
  assert.equal(css.includes('.wf-filters[data-filter-pending="true"]'), true, "coalesced pending indicator styling");
  assert.equal(css.includes(":focus-visible"), true, "visible keyboard focus rules");
  assert.equal(css.includes("outline: 3px solid"), true, "focus outline present");
  assert.equal(css.includes("prefers-reduced-motion: reduce"), true, "reduced-motion support");
  assert.equal(css.includes("prefers-reduced-motion: no-preference"), true, "transitions gated by motion preference");
  assert.equal(css.includes("max-width: 320px"), true, "320px reflow media query");
  assert.equal(css.includes(".wf-filter-chip-remove"), true, "chip remove button styles");
  assert.equal(css.includes(".wf-filter-empty"), true, "empty-state styles");
  assert.equal(css.includes(".wf-filter-input") && css.includes(".wf-filter-select"), true, "control styles");
  assert.equal(css.includes("overflow-wrap: anywhere"), true, "long text wraps at narrow widths");
  assert.equal(/url\s*\(/i.test(css), false, "no url() references");
  assert.equal(css.includes("@import"), false, "no CSS imports");
  assert.equal(/https?:\/\//i.test(css), false, "no external URLs");
  assert.equal(/@font-face/i.test(css), false, "no external fonts");
});

const specs = collectExportedCases(filterUiCases, "filter-ui");
assert.ok(specs.length > 0, "filter-ui cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
