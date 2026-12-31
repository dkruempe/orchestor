/**
 * Node wrapper for T-052 owned views-d frontend integration cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/views-d.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import * as projects from "../../../static/js/views/projects.mjs";
import * as documents from "../../../static/js/views/documents.mjs";
import * as markdown from "../../../static/js/markdown.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as viewsDCases from "../cases/views-d.cases.mjs";

test("views-d modules export T-052 shell-context and heading helpers", () => {
  assert.equal(typeof projects.mount, "function");
  assert.equal(typeof projects.buildFreshnessSummaryRows, "function");
  assert.equal(typeof projects.renderFreshnessSummarySection, "function");
  assert.equal(typeof documents.mount, "function");
  assert.equal(typeof documents.renderDocumentReader, "function");
  assert.equal(documents.DOCUMENT_READER_HEADING_OFFSET, 3);
  assert.equal(typeof markdown.renderMarkdown, "function");
  assert.equal(typeof markdown.renderMarkdownInto, "function");
});

const specs = collectExportedCases(viewsDCases, "views-d");
assert.ok(specs.length > 0, "views-d cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
