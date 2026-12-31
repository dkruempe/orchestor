/**
 * Node wrapper for the shared SSE client frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/sse-client.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as sse from "../../../static/js/sse-client.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as sseCases from "../cases/sse-client.cases.mjs";

test("sse-client module exports expected public helpers", () => {
  assert.equal(typeof sse.createSseClient, "function");
  assert.equal(typeof sse.buildEventsUrl, "function");
  assert.equal(typeof sse.computeBackoffDelay, "function");
  assert.equal(typeof sse.parseEventId, "function");
  assert.equal(typeof sse.getConnectionStatusInfo, "function");
  assert.equal(typeof sse.renderSseStatusInto, "function");
  assert.equal(typeof sse.normalizeSseState, "function");
  assert.equal(Array.isArray(sse.SSE_STATES), true);
  assert.equal(sse.SSE_STATES.includes("polling"), true);
  assert.equal(sse.POLLING_MESSAGE, "Live stream unavailable; polling for updates automatically.");
  assert.equal(sse.SSE_PROJECTS_POLL_PATH, "/api/projects");
});

test("sse-client source uses no storage, credentials, eval or unsafe HTML sinks", async () => {
  const sourcePath = fileURLToPath(new URL("../../../static/js/sse-client.mjs", import.meta.url));
  const source = await readFile(sourcePath, "utf8");
  for (const forbidden of [
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
    "localStorage.",
    "sessionStorage.",
    "indexedDB.",
    "document.cookie",
    "sendBeacon",
    "withCredentials: true",
    "Authorization",
  ]) {
    assert.equal(source.includes(forbidden), false, `sse-client.mjs must not contain ${forbidden}`);
  }
  assert.equal(source.includes("/api/projects"), true);
  assert.equal(source.includes("/events"), true);
});

const specs = collectExportedCases(sseCases, "sse-client");
assert.ok(specs.length > 0, "sse-client cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
