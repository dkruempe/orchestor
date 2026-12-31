/**
 * Node wrapper for the shared Phase 2 views-b frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/views-b.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import * as modelLock from "../../../static/js/views/model-lock.mjs";
import * as agents from "../../../static/js/views/agents.mjs";
import * as delegations from "../../../static/js/views/delegations.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as viewsBCases from "../cases/views-b.cases.mjs";

test("views-b modules export expected public helpers and stylesheet path", () => {
  assert.equal(typeof modelLock.buildModelLockViewModel, "function");
  assert.equal(typeof modelLock.renderModelLockView, "function");
  assert.equal(typeof modelLock.renderModelLockLoading, "function");
  assert.equal(typeof modelLock.renderModelLockError, "function");
  assert.equal(typeof modelLock.modelLockApiPath, "function");
  assert.equal(typeof modelLock.mount, "function");
  assert.equal(typeof modelLock.ensureViewsBStylesheet, "function");
  assert.equal(typeof modelLock.renderFreshnessBlock, "function");
  assert.equal(typeof modelLock.renderVerificationSurface, "function");
  assert.equal(typeof modelLock.formatSessionRef, "function");
  assert.equal(typeof agents.buildAgentsViewModel, "function");
  assert.equal(typeof agents.renderAgentsView, "function");
  assert.equal(typeof agents.renderAgentsLoading, "function");
  assert.equal(typeof agents.renderAgentsEmpty, "function");
  assert.equal(typeof agents.renderAgentsError, "function");
  assert.equal(typeof agents.agentsApiPath, "function");
  assert.equal(typeof agents.mount, "function");
  assert.equal(agents.AGENTS_INITIAL_DOM_NODE_CAP, 3000);
  assert.equal(agents.AGENTS_LAZY_DISCLOSURE, true);
  assert.equal(agents.AGENTS_TASK_USAGE_INITIAL_RENDER_LIMIT, 0);
  assert.equal(typeof delegations.buildDelegationsViewModel, "function");
  assert.equal(typeof delegations.renderDelegationsView, "function");
  assert.equal(typeof delegations.renderDelegationsLoading, "function");
  assert.equal(typeof delegations.renderDelegationsEmpty, "function");
  assert.equal(typeof delegations.renderDelegationsError, "function");
  assert.equal(typeof delegations.delegationsApiPath, "function");
  assert.equal(typeof delegations.mount, "function");
  assert.deepEqual(modelLock.styles, ["/static/css/views-b.css"]);
  assert.deepEqual(agents.styles, ["/static/css/views-b.css"]);
  assert.deepEqual(delegations.styles, ["/static/css/views-b.css"]);
});

const specs = collectExportedCases(viewsBCases, "views-b");
assert.ok(specs.length > 0, "views-b cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
