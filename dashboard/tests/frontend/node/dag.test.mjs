/**
 * Node wrapper for the shared Phase 3 DAG/layout/filter frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/dag.test.mjs
 *
 * The cases load the canonical 300-task/20-wave fixture read-only through
 * T-007's public fixture_loader.mjs `loadScaleFixture`.
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as dagModel from "../../../static/js/dag-model.mjs";
import * as dagLayout from "../../../static/js/dag-layout.mjs";
import * as filters from "../../../static/js/filters.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as dagCases from "../cases/dag.cases.mjs";

test("dag modules export expected public helpers and constants", () => {
  assert.equal(typeof dagModel.buildDagModel, "function");
  assert.equal(typeof dagModel.buildWorkflowModel, "function");
  assert.equal(typeof dagModel.normalizeWorkflow, "function");
  assert.equal(typeof dagModel.buildSearchText, "function");
  assert.equal(typeof dagModel.escapeHtml, "function");
  assert.equal(dagModel.DAG_MODEL_VERSION, "1.0");
  assert.equal(typeof dagModel.NO_PLAN_MESSAGE, "string");
  assert.equal(Array.isArray(dagModel.TASK_STATUSES), true);
  assert.equal(Array.isArray(dagModel.GATE_STATUSES), true);

  assert.equal(typeof dagLayout.layoutDag, "function");
  assert.equal(typeof dagLayout.buildDagLayout, "function");
  assert.equal(typeof dagLayout.computeDagLayout, "function");
  assert.equal(typeof dagLayout.getSemanticZoomLevel, "function");
  assert.equal(typeof dagLayout.normalizeCollapseState, "function");
  assert.equal(dagLayout.DAG_LAYOUT_VERSION, "1.0");
  assert.equal(dagLayout.DAG_LAYOUT_BUDGET_MS, 150);
  assert.equal(dagLayout.SEMANTIC_ZOOM.minZoom, 0.25);
  assert.equal(dagLayout.SEMANTIC_ZOOM.maxZoom, 3);

  assert.equal(typeof filters.filterWorkflow, "function");
  assert.equal(typeof filters.applyFilters, "function");
  assert.equal(typeof filters.createFilters, "function");
  assert.equal(typeof filters.normalizeFilters, "function");
  assert.equal(typeof filters.serializeFilters, "function");
  assert.equal(typeof filters.parseFilters, "function");
  assert.equal(typeof filters.buildFilterChips, "function");
  assert.equal(typeof filters.buildFilterFacets, "function");
  assert.equal(typeof filters.buildNodeSearchText, "function");
  assert.equal(typeof filters.normalizeSearchText, "function");
  assert.deepEqual(filters.FILTER_SEARCH_FIELDS, ["id", "title", "objective"]);
  assert.equal(typeof filters.clearFilters, "function");
  assert.equal(typeof filters.preserveStateAcrossRefresh, "function");
  assert.equal(filters.FILTER_BUDGET_MS, 50);
  assert.deepEqual(
    Object.keys(filters.DEFAULT_FILTERS),
    ["query", "status", "freshness", "wave", "agent", "agentProfile", "reviewGate"],
  );
});

test("dag pure modules contain no unsafe HTML sink or eval and import fixture_loader read-only", async () => {
  const modulePaths = [
    "../../../static/js/dag-model.mjs",
    "../../../static/js/dag-layout.mjs",
    "../../../static/js/filters.mjs",
  ];
  for (const relativePath of modulePaths) {
    const sourcePath = fileURLToPath(new URL(relativePath, import.meta.url));
    const source = await readFile(sourcePath, "utf8");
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
    ]) {
      assert.equal(
        source.includes(forbidden),
        false,
        `${relativePath} must not contain ${forbidden}`,
      );
    }
  }
  const filtersPath = fileURLToPath(new URL("../../../static/js/filters.mjs", import.meta.url));
  const filtersSource = await readFile(filtersPath, "utf8");
  assert.equal(filtersSource.includes("new Set(visibleTaskIds)"), true, "filters builds per-wave matched-ID Sets");
  assert.equal(filtersSource.includes("visibleTaskIds.includes"), false, "filters hiddenTaskIds avoids includes scans");
  assert.equal(filtersSource.includes("hiddenTaskIds"), true, "filters computes hiddenTaskIds set difference");
  assert.equal(filtersSource.includes("buildNodeSearchText"), true, "filters builds deterministic normalized searchText");
  assert.equal(filtersSource.includes("objective"), true, "filters search includes objective");
  assert.equal(/https?:\/\//i.test(filtersSource), false, "filters.mjs has no external URLs");

  const modelPath = fileURLToPath(new URL("../../../static/js/dag-model.mjs", import.meta.url));
  const modelSource = await readFile(modelPath, "utf8");
  assert.equal(modelSource.includes("missingWaveDependenciesByWave"), true, "dag-model pre-indexes missingWaveDependencies by wave");
  assert.equal(/missingWaveDependencies\s*\.filter\s*\(/.test(modelSource), false, "dag-model avoids O(W*M) missing wave dependency filtering");
  assert.equal(modelSource.includes('typeof src.objective === "string"'), true, "dag-model preserves canonical string objective");
  assert.equal(modelSource.includes("buildSearchText"), true, "dag-model normalizes searchText deterministically");
  assert.equal(/https?:\/\//i.test(modelSource), false, "dag-model.mjs has no external URLs");

  const casesPath = fileURLToPath(new URL("../cases/dag.cases.mjs", import.meta.url));
  const caseSource = await readFile(casesPath, "utf8");
  assert.equal(caseSource.includes('from "../fixture_loader.mjs"'), true, "cases import public fixture_loader");
  assert.equal(caseSource.includes("loadScaleFixture"), true, "cases use loadScaleFixture");
  assert.equal(caseSource.includes("readFile"), false, "cases must not read fixture files directly");
  assert.equal(caseSource.includes("node:fs"), false, "cases must stay browser-harness compatible");
  for (const expected of [
    "objectiveonlytermzqx7391",
    "DAG_FILTER_SET_PERF",
    "hiddenTaskIds",
    "objective",
  ]) {
    assert.equal(caseSource.includes(expected), true, `dag cases cover ${expected}`);
  }
});

const specs = collectExportedCases(dagCases, "dag");
assert.ok(specs.length > 0, "dag cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
