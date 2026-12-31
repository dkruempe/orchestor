/**
 * Node wrapper for the shared client-core frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/client-core.test.mjs
 *
 * It uses only Node built-ins (node:test, node:assert/strict) and imports the
 * shared testkit cases so the same cases also run in the restricted browser
 * harness.
 */
import test from "node:test";
import assert from "node:assert/strict";
import * as api from "../../../static/js/api.mjs";
import * as state from "../../../static/js/state.mjs";
import * as dom from "../../../static/js/dom.mjs";
import * as format from "../../../static/js/format.mjs";
import * as styles from "../../../static/js/styles.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as clientCoreCases from "../cases/client-core.cases.mjs";

test("client core modules export expected public helpers", () => {
  assert.equal(typeof api.fetchEnvelope, "function");
  assert.equal(typeof api.parseEnvelope, "function");
  assert.equal(typeof api.ApiError, "function");
  assert.equal(typeof state.createViewStateStore, "function");
  assert.equal(typeof state.createAnnouncementQueue, "function");
  assert.equal(typeof dom.createElement, "function");
  assert.equal(typeof dom.createSvgElement, "function");
  assert.equal(typeof format.escapeHtml, "function");
  assert.equal(typeof format.formatFreshness, "function");
  assert.equal(typeof styles.loadStylesheet, "function");
});

const specs = collectExportedCases(clientCoreCases, "client-core");
assert.ok(specs.length > 0, "client-core cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
