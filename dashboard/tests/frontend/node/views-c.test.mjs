/**
 * Node wrapper for the shared Phase 2 views-c frontend cases (activity and
 * documents).
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/views-c.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as activity from "../../../static/js/views/activity.mjs";
import * as documents from "../../../static/js/views/documents.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as viewsCCases from "../cases/views-c.cases.mjs";

test("views-c modules export expected public helpers and stylesheet path", () => {
  assert.equal(typeof activity.buildActivityApiPath, "function");
  assert.equal(typeof activity.activityApiPath, "function");
  assert.equal(typeof activity.buildActivityViewModel, "function");
  assert.equal(typeof activity.renderActivityView, "function");
  assert.equal(typeof activity.renderActivityLoading, "function");
  assert.equal(typeof activity.renderActivityEmpty, "function");
  assert.equal(typeof activity.renderActivityError, "function");
  assert.equal(typeof activity.mergeActivityPage, "function");
  assert.equal(typeof activity.mergeActivityOlderPage, "function");
  assert.equal(typeof activity.capActivityEvents, "function");
  assert.equal(activity.MAX_RETAINED_EVENTS, 1000);
  assert.equal(activity.MAX_RENDERED_EVENT_NODES, 200);
  assert.equal(activity.ACTIVITY_RENDER_BUDGET_MS, 250);
  assert.equal(activity.ACTIVITY_REFRESH_BUDGET_MS, 100);
  assert.equal(typeof activity.createActivityAnnouncer, "function");
  assert.equal(typeof activity.ensureViewsCStylesheet, "function");
  assert.equal(typeof activity.mount, "function");
  assert.equal(typeof documents.validateDocumentId, "function");
  assert.equal(typeof documents.isAllowlistedDocumentId, "function");
  assert.equal(typeof documents.documentsApiPath, "function");
  assert.equal(typeof documents.documentApiPath, "function");
  assert.equal(typeof documents.buildDocumentsViewModel, "function");
  assert.equal(typeof documents.buildDocumentViewModel, "function");
  assert.equal(typeof documents.renderDocumentsView, "function");
  assert.equal(typeof documents.renderDocumentReader, "function");
  assert.equal(typeof documents.renderDocumentError, "function");
  assert.equal(typeof documents.renderDocumentsLoading, "function");
  assert.equal(typeof documents.renderDocumentsEmpty, "function");
  assert.equal(typeof documents.renderDocumentsError, "function");
  assert.equal(typeof documents.documentErrorPresentation, "function");
  assert.equal(typeof documents.mount, "function");
  assert.deepEqual(activity.styles, ["/static/css/views-c.css"]);
  assert.deepEqual(documents.styles, ["/static/css/views-c.css"]);
});

test("views-c: views-c.css keeps >=24px related-view link targets with spacing", async () => {
  const cssPath = fileURLToPath(new URL("../../../static/css/views-c.css", import.meta.url));
  const raw = await readFile(cssPath, "utf8");
  const css = raw.replace(/\/\*[\s\S]*?\*\//g, "");
  const viewLinkRule = /\.views-c\s+\.view-link\s*\{([^}]*)\}/.exec(css);
  assert.ok(viewLinkRule, "views-c.css must define a .views-c .view-link rule");
  const body = viewLinkRule[1];
  assert.match(body, /display\s*:\s*inline-flex/);
  assert.match(body, /align-items\s*:\s*center/);
  assert.match(body, /min-height\s*:\s*var\(--target-min\)/);
  assert.match(body, /min-width\s*:\s*var\(--target-min\)/);
  assert.match(body, /padding\s*:\s*var\(--space-1\)\s+var\(--space-2\)/);
  assert.match(body, /overflow-wrap\s*:\s*anywhere/);
  const linkListRule = /\.views-c\s+\.vc-links\s+\.link-list\s*\{([^}]*)\}/.exec(css);
  assert.ok(linkListRule, "views-c.css must define .vc-links .link-list spacing");
  assert.match(linkListRule[1], /display\s*:\s*flex/);
  assert.match(linkListRule[1], /gap\s*:\s*var\(--space-2\)/);
  // No .view-link rule may shrink min-height/min-width below 24px.
  assert.doesNotMatch(
    css,
    /\.view-link[^{}]*\{[^}]*min-(?:height|width)\s*:\s*(?:0|(?:[0-9]|1\d|2[0-3])(?:\.\d+)?(?:px|rem))\b/,
  );
});

const specs = collectExportedCases(viewsCCases, "views-c");
assert.ok(specs.length > 0, "views-c cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
