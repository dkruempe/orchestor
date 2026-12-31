/**
 * Node wrapper for the shared Phase 2 views-a frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/views-a.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import * as projects from "../../../static/js/views/projects.mjs";
import * as project from "../../../static/js/views/project.mjs";
import * as health from "../../../static/js/views/health.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as viewsACases from "../cases/views-a.cases.mjs";

test("views-a modules export expected public helpers and stylesheet path", () => {
  assert.equal(typeof projects.buildProjectsViewModel, "function");
  assert.equal(typeof projects.renderProjectsView, "function");
  assert.equal(typeof projects.mount, "function");
  assert.equal(typeof projects.ensureViewStylesheet, "function");
  assert.equal(typeof projects.buildFreshnessSummaryRows, "function");
  assert.equal(typeof projects.renderFreshnessRow, "function");
  assert.equal(typeof projects.buildProjectApiPath, "function");
  assert.equal(typeof project.buildProjectViewModel, "function");
  assert.equal(typeof project.renderProjectView, "function");
  assert.equal(typeof project.mount, "function");
  assert.equal(typeof project.projectDetailApiPath, "function");
  assert.equal(typeof health.buildHealthViewModel, "function");
  assert.equal(typeof health.renderHealthView, "function");
  assert.equal(typeof health.mount, "function");
  assert.equal(typeof health.projectHealthApiPath, "function");
  assert.deepEqual(projects.styles, ["/static/css/views-a.css"]);
  assert.deepEqual(project.styles, ["/static/css/views-a.css"]);
  assert.deepEqual(health.styles, ["/static/css/views-a.css"]);
});

test("views-a: project freshness note uses shared Summary evaluated at wording and limitation", () => {
  const model = project.buildProjectViewModel(
    {
      project_id: "proj-alpha",
      updated_at: "2026-12-30T12:04:30+00:00",
      tasks: { total: 1, by_status: {}, freshness: { ACTIVE: 1 } },
    },
    { projectId: "proj-alpha", now: "2026-12-30T12:05:00+00:00" },
  );
  const note = model.rollups.freshnessNote;
  assert.match(note, /Summary evaluated at/);
  assert.match(note, /updated_at/);
  assert.match(note, /zero-count rows omit the timestamp/);
  assert.match(note, /workflow view for per-task evidence/);
  assert.doesNotMatch(note, /last-evidence timestamps use/);
  assert.match(model.rollups.freshnessLimitation, /not proven process liveness/);
  const activeRow = model.rollups.freshnessRows.find((row) => row.state === "ACTIVE");
  assert.match(activeRow.evidenceLabel, /Summary evaluated at: 2026-12-30 12:04:30 UTC/);
  const zeroRow = model.rollups.freshnessRows.find((row) => row.state === "UNKNOWN");
  assert.equal(zeroRow.count, 0);
  assert.equal(zeroRow.evidenceLabel, "No evidence timestamp");
  assert.equal(zeroRow.timestampIsSummary, false);
});

const specs = collectExportedCases(viewsACases, "views-a");
assert.ok(specs.length > 0, "views-a cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
