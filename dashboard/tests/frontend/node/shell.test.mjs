/**
 * Node wrapper for the shared shell frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/shell.test.mjs
 *
 * It uses only Node built-ins (node:test, node:assert/strict) and imports the
 * shared testkit cases so the same cases also run in the restricted browser
 * harness.
 */
import test from "node:test";
import assert from "node:assert/strict";
import * as routes from "../../../static/js/routes.mjs";
import * as routerModule from "../../../static/js/router.mjs";
import * as app from "../../../static/js/app.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as shellCases from "../cases/shell.cases.mjs";

test("shell modules export expected public helpers", () => {
  assert.equal(typeof routes.parseHashRoute, "function");
  assert.equal(typeof routes.serializeRoute, "function");
  assert.equal(typeof routes.validateRoute, "function");
  assert.equal(typeof routes.isValidProjectId, "function");
  assert.equal(typeof routerModule.createHashRouter, "function");
  assert.equal(typeof routerModule.isRouteHash, "function");
  assert.equal(typeof app.createShellApp, "function");
  assert.equal(typeof app.renderStatusLegend, "function");
  assert.equal(typeof app.CONNECTION_PRESENTATION.idle, "object");
  assert.equal(typeof app.CONNECTION_PRESENTATION.polling, "object");
  assert.equal(typeof app.renderProjectSwitcher, "function");
  assert.equal(typeof app.renderProjectTabs, "function");
  assert.equal(typeof app.renderBreadcrumb, "function");
  assert.equal(typeof app.renderStatePanel, "function");
  assert.equal(Array.isArray(app.STATUS_LEGEND), true);
});

const specs = collectExportedCases(shellCases, "shell");
assert.ok(specs.length > 0, "shell cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
