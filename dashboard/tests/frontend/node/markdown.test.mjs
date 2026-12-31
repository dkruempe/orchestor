/**
 * Node wrapper for the shared safe-Markdown frontend cases.
 *
 * Run with:
 *   node --test dashboard/tests/frontend/node/markdown.test.mjs
 */
import test from "node:test";
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import * as markdown from "../../../static/js/markdown.mjs";
import { collectExportedCases } from "../testkit.mjs";
import * as markdownCases from "../cases/markdown.cases.mjs";

test("markdown module exports expected safe public helpers", () => {
  assert.equal(typeof markdown.renderMarkdown, "function");
  assert.equal(typeof markdown.renderMarkdownHtml, "function");
  assert.equal(typeof markdown.renderMarkdownInto, "function");
  assert.equal(typeof markdown.renderStateTextInto, "function");
  assert.equal(typeof markdown.escapeHtml, "function");
  assert.equal(typeof markdown.escapeAttr, "function");
  assert.equal(typeof markdown.sanitizeMarkdownUrl, "function");
  assert.equal(typeof markdown.isSafeMarkdownUrl, "function");
  assert.equal(typeof markdown.decodeHtmlEntities, "function");
  assert.equal(Array.isArray(markdown.BLOCKED_URL_SCHEMES), true);
});

test("markdown source uses no unsafe HTML sink or eval", async () => {
  const sourcePath = fileURLToPath(new URL("../../../static/js/markdown.mjs", import.meta.url));
  const source = await readFile(sourcePath, "utf8");
  for (const forbidden of [
    "innerHTML",
    "outerHTML",
    "insertAdjacentHTML",
    "document.write",
    "eval(",
    "new Function",
  ]) {
    assert.equal(source.includes(forbidden), false, `markdown.mjs must not contain ${forbidden}`);
  }
  // F-223: the private setLinkAttribute bypass is removed and DOM attribute
  // writes go through dom.mjs validation helpers (with a narrow validated
  // external-link allowance only for sanitized http(s) href/rel/target).
  assert.equal(
    source.includes("setLinkAttribute"),
    false,
    "markdown.mjs must not contain the private setLinkAttribute bypass",
  );
  assert.equal(
    source.includes("setAttributeSafe"),
    true,
    "markdown.mjs must use dom.mjs setAttributeSafe for validated attributes",
  );
  assert.equal(
    source.includes("isSafeAttributeName"),
    true,
    "markdown.mjs must validate attribute names through dom.mjs",
  );
  assert.equal(
    source.includes("applyValidatedExternalLinkAttribute"),
    true,
    "markdown.mjs must keep a narrow validated external-link helper",
  );
});

const specs = collectExportedCases(markdownCases, "markdown");
assert.ok(specs.length > 0, "markdown cases must be exported for testkit discovery");

for (const spec of specs) {
  test(spec.name, async () => {
    await spec.fn();
  });
}
