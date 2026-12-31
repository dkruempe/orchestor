/**
 * Environment-neutral testkit for dashboard frontend cases.
 *
 * The same module runs in Node.js (via `run_node_tests.mjs`) and in the
 * restricted browser test harness (`browser_harness.html`). It provides:
 *   - case registration (`test`, `it`, `describe`, `registerCase`),
 *   - exported-case collection (`cases` / default export support),
 *   - small dependency-free assertions (including async rejections),
 *   - explicit pass/fail result summaries,
 *   - browser harness bootstrapping and DOM result rendering.
 *
 * When Node.js >= 20 is not available, the zero-dependency browser harness is
 * the documented fallback: start `python3 -B dashboard/tests/frontend/run_browser_harness.py`
 * and open the printed loopback URL. No external resources or third-party
 * dependencies are used by this module.
 */

// --------------------------------------------------------------------------- errors

export class AssertionError extends Error {
  constructor(message) {
    super(message || "assertion failed");
    this.name = "AssertionError";
  }
}

// --------------------------------------------------------------------------- deep equality

function isPlainObject(value) {
  if (value === null || typeof value !== "object") {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function isDeepEqual(left, right) {
  if (Object.is(left, right)) {
    return true;
  }
  if (left === null || right === null || typeof left !== "object" || typeof right !== "object") {
    return false;
  }
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
      return false;
    }
    for (let i = 0; i < left.length; i += 1) {
      if (!isDeepEqual(left[i], right[i])) {
        return false;
      }
    }
    return true;
  }
  if (left instanceof Date || right instanceof Date) {
    return left instanceof Date && right instanceof Date && Object.is(left.getTime(), right.getTime());
  }
  if (left instanceof RegExp || right instanceof RegExp) {
    return (
      left instanceof RegExp &&
      right instanceof RegExp &&
      left.source === right.source &&
      left.flags === right.flags
    );
  }
  if (isPlainObject(left) && isPlainObject(right)) {
    const leftKeys = Object.keys(left).sort();
    const rightKeys = Object.keys(right).sort();
    if (leftKeys.length !== rightKeys.length) {
      return false;
    }
    for (let i = 0; i < leftKeys.length; i += 1) {
      if (leftKeys[i] !== rightKeys[i]) {
        return false;
      }
      if (!isDeepEqual(left[leftKeys[i]], right[rightKeys[i]])) {
        return false;
      }
    }
    return true;
  }
  return false;
}

function styled(value) {
  if (typeof value === "string") {
    return JSON.stringify(value);
  }
  if (typeof value === "function") {
    return `[Function ${value.name || "anonymous"}]`;
  }
  if (typeof value === "undefined") {
    return "undefined";
  }
  try {
    const encoded = JSON.stringify(value);
    if (typeof encoded === "string") {
      return encoded.length > 240 ? `${encoded.slice(0, 237)}...` : encoded;
    }
  } catch {
    // Fall through to String() for circular or exotic values.
  }
  const text = String(value);
  return text.length > 240 ? `${text.slice(0, 237)}...` : text;
}

// --------------------------------------------------------------------------- assertions

export function assert(condition, message = "assertion failed") {
  if (!condition) {
    throw new AssertionError(message);
  }
}

export function assertTrue(value, message = "expected value to be truthy") {
  if (!value) {
    throw new AssertionError(`${message}: got ${styled(value)}`);
  }
}

export function assertFalse(value, message = "expected value to be falsy") {
  if (value) {
    throw new AssertionError(`${message}: got ${styled(value)}`);
  }
}

export function assertEqual(actual, expected, message = "values are not equal") {
  if (!isDeepEqual(actual, expected)) {
    throw new AssertionError(`${message}: expected ${styled(expected)}, got ${styled(actual)}`);
  }
}

export const assertDeepEqual = assertEqual;
export const assertDeepStrictEqual = assertEqual;

export function assertNotEqual(actual, expected, message = "values should differ") {
  if (isDeepEqual(actual, expected)) {
    throw new AssertionError(`${message}: both are ${styled(expected)}`);
  }
}

export function assertStrictEqual(actual, expected, message = "values are not strictly equal") {
  if (!Object.is(actual, expected)) {
    throw new AssertionError(`${message}: expected ${styled(expected)}, got ${styled(actual)}`);
  }
}

export function assertIncludes(haystack, needle, message = "value does not include expected item") {
  if (typeof haystack === "string") {
    if (typeof needle !== "string" || !haystack.includes(needle)) {
      throw new AssertionError(`${message}: ${styled(haystack)} does not include ${styled(needle)}`);
    }
    return;
  }
  if (Array.isArray(haystack)) {
    if (!haystack.some((item) => isDeepEqual(item, needle))) {
      throw new AssertionError(`${message}: ${styled(haystack)} does not include ${styled(needle)}`);
    }
    return;
  }
  throw new AssertionError(`${message}: value is not a string or array`);
}

export function assertMatch(value, pattern, message = "value does not match pattern") {
  const regex = pattern instanceof RegExp ? pattern : new RegExp(String(pattern));
  if (typeof value !== "string" || !regex.test(value)) {
    throw new AssertionError(`${message}: ${styled(value)} does not match ${regex}`);
  }
}

function matchesError(error, matcher) {
  if (matcher === undefined || matcher === null) {
    return true;
  }
  const text = error instanceof Error ? error.message : String(error);
  if (typeof matcher === "string") {
    return text.includes(matcher);
  }
  if (matcher instanceof RegExp) {
    return matcher.test(text);
  }
  if (typeof matcher === "function") {
    return Boolean(matcher(error));
  }
  return true;
}

export function assertThrows(fn, matcher, message = "expected function to throw") {
  if (typeof fn !== "function") {
    throw new AssertionError("assertThrows requires a function");
  }
  let thrown;
  let didThrow = false;
  try {
    fn();
  } catch (error) {
    didThrow = true;
    thrown = error;
  }
  if (!didThrow) {
    throw new AssertionError(message);
  }
  if (!matchesError(thrown, matcher)) {
    const detail = thrown instanceof Error ? thrown.message : String(thrown);
    throw new AssertionError(`${message}: error ${styled(detail)} did not match ${styled(matcher)}`);
  }
  return thrown;
}

export async function assertRejects(fn, matcher, message = "expected async function to reject") {
  if (typeof fn !== "function") {
    throw new AssertionError("assertRejects requires a function");
  }
  let thrown;
  let didReject = false;
  try {
    await fn();
  } catch (error) {
    didReject = true;
    thrown = error;
  }
  if (!didReject) {
    throw new AssertionError(message);
  }
  if (!matchesError(thrown, matcher)) {
    const detail = thrown instanceof Error ? thrown.message : String(thrown);
    throw new AssertionError(`${message}: error ${styled(detail)} did not match ${styled(matcher)}`);
  }
  return thrown;
}

export function assertFail(message = "explicit failure") {
  throw new AssertionError(message);
}

// Support both `assert(condition, message)` and `assert.equal(...)` styles.
assert.ok = assertTrue;
assert.equal = assertEqual;
assert.deepEqual = assertEqual;
assert.deepStrictEqual = assertEqual;
assert.notEqual = assertNotEqual;
assert.strictEqual = assertStrictEqual;
assert.includes = assertIncludes;
assert.match = assertMatch;
assert.throws = assertThrows;
assert.rejects = assertRejects;
assert.fail = assertFail;

// --------------------------------------------------------------------------- registry

/** @type {Array<{name: string, fn: Function}>} */
const registry = [];
const suiteStack = [];

function suitePrefix() {
  return suiteStack.length > 0 ? `${suiteStack.join(" > ")} > ` : "";
}

function normalizeCaseName(name, fallback) {
  if (typeof name === "string" && name.trim()) {
    return name.trim();
  }
  return fallback;
}

export function describe(name, fn) {
  const label = normalizeCaseName(name, "suite");
  if (typeof fn !== "function") {
    throw new TypeError("describe requires a callback function");
  }
  suiteStack.push(label);
  try {
    fn();
  } finally {
    suiteStack.pop();
  }
}

export const suite = describe;

export function test(name, fn) {
  if (typeof fn !== "function") {
    throw new TypeError("test requires a function");
  }
  const label = `${suitePrefix()}${normalizeCaseName(name, "unnamed case")}`;
  registry.push({ name: label, fn });
  return { name: label, fn };
}

export const it = test;
export const registerCase = test;

export function resetRegistry() {
  registry.length = 0;
  suiteStack.length = 0;
}

export function getRegisteredCases() {
  return registry.map((entry) => ({ name: entry.name, fn: entry.fn }));
}

function makeCaseSpec(name, fn, moduleLabel) {
  return { name: normalizeCaseName(name, moduleLabel || "unnamed case"), fn };
}

/**
 * Collect case definitions exported by a module (`export const cases = [...]`
 * or `export default [...]`). Each entry may be a function, or an object with
 * `{ name, fn | test | run }`. An object map of name -> function is also
 * accepted.
 */
export function collectExportedCases(moduleNamespace, moduleLabel = "module") {
  const specs = [];
  const seen = new Set();
  const candidates = [];
  if (moduleNamespace && Object.prototype.hasOwnProperty.call(moduleNamespace, "cases")) {
    candidates.push(moduleNamespace.cases);
  }
  if (moduleNamespace && Object.prototype.hasOwnProperty.call(moduleNamespace, "default")) {
    candidates.push(moduleNamespace.default);
  }

  const addCandidate = (candidate) => {
    if (Array.isArray(candidate)) {
      candidate.forEach((entry, index) => {
        if (typeof entry === "function") {
          specs.push(makeCaseSpec(entry.name || `${moduleLabel} case ${index + 1}`, entry, moduleLabel));
          return;
        }
        if (entry && typeof entry === "object") {
          const fn = entry.fn || entry.test || entry.run;
          if (typeof fn === "function") {
            specs.push(makeCaseSpec(entry.name || entry.title || `${moduleLabel} case ${index + 1}`, fn, moduleLabel));
            return;
          }
        }
        specs.push(
          makeCaseSpec(`${moduleLabel} case ${index + 1}`, () => {
            throw new AssertionError("invalid exported case entry; expected function or {name, fn}");
          }, moduleLabel),
        );
      });
      return;
    }
    if (typeof candidate === "function") {
      specs.push(makeCaseSpec(candidate.name || moduleLabel, candidate, moduleLabel));
      return;
    }
    if (candidate && typeof candidate === "object") {
      if (typeof (candidate.fn || candidate.test || candidate.run) === "function") {
        specs.push(
          makeCaseSpec(
            candidate.name || candidate.title || moduleLabel,
            candidate.fn || candidate.test || candidate.run,
            moduleLabel,
          ),
        );
        return;
      }
      for (const [key, value] of Object.entries(candidate)) {
        if (typeof value === "function") {
          specs.push(makeCaseSpec(key, value, moduleLabel));
        }
      }
    }
  };

  for (const candidate of candidates) {
    const before = specs.length;
    addCandidate(candidate);
    if (specs.length === before && Array.isArray(candidate) && candidate.length === 0) {
      // Explicit empty case array is valid and simply contributes nothing.
    }
  }

  // De-duplicate exact (name, fn) pairs in case a module both registers and exports.
  return specs.filter((spec) => {
    const key = `${spec.name}`;
    if (seen.has(key) && registry.some((entry) => entry.name === spec.name && entry.fn === spec.fn)) {
      return false;
    }
    seen.add(key);
    return true;
  });
}

export function registerExportedCases(moduleNamespace, moduleLabel = "module") {
  const specs = collectExportedCases(moduleNamespace, moduleLabel);
  for (const spec of specs) {
    if (!registry.some((entry) => entry.name === spec.name && entry.fn === spec.fn)) {
      registry.push(spec);
    }
  }
  return specs;
}

export async function importCaseModule(specifier) {
  const namespace = await import(specifier);
  registerExportedCases(namespace, specifier);
  return namespace;
}

function errorMessage(error) {
  if (error instanceof Error) {
    return error.message || error.name || "error";
  }
  return String(error);
}

export async function runRegisteredCases(options = {}) {
  const { onResult } = options;
  const cases = getRegisteredCases();
  const results = [];
  let passed = 0;
  let failed = 0;
  for (const entry of cases) {
    let status = "PASS";
    let message = null;
    try {
      await entry.fn();
      passed += 1;
    } catch (error) {
      status = "FAIL";
      message = errorMessage(error);
      failed += 1;
    }
    const result = { name: entry.name, status, error: message };
    results.push(result);
    if (typeof onResult === "function") {
      try {
        onResult(result);
      } catch {
        // Rendering callbacks must never break test execution.
      }
    }
  }
  return {
    total: cases.length,
    passed,
    failed,
    ok: failed === 0,
    pass: passed,
    fail: failed,
    results,
    failures: results.filter((result) => result.status === "FAIL"),
  };
}

// --------------------------------------------------------------------------- browser harness

const CASE_PATH_RE = /^\/frontend\/cases\/[A-Za-z0-9][A-Za-z0-9._-]*\.cases\.mjs$/;

function setText(doc, id, text) {
  const element = doc.getElementById(id);
  if (element) {
    element.textContent = text;
  }
  return element;
}

function clearElement(element) {
  if (!element) {
    return;
  }
  if (typeof element.replaceChildren === "function") {
    element.replaceChildren();
  } else {
    while (element.firstChild) {
      element.removeChild(element.firstChild);
    }
  }
}

export function renderBrowserSummary(doc, summary) {
  if (!doc) {
    return;
  }
  setText(doc, "harness-total", String(summary.total));
  setText(doc, "harness-passed", String(summary.passed));
  setText(doc, "harness-failed", String(summary.failed));
  const statusText =
    summary.failed === 0
      ? summary.total === 0
        ? "PASS (0 cases discovered)"
        : `PASS (${summary.passed}/${summary.total})`
      : `FAIL (${summary.failed} failed of ${summary.total})`;
  setText(doc, "harness-status", statusText);
  setText(
    doc,
    "harness-summary",
    `Total: ${summary.total} | PASS: ${summary.passed} | FAIL: ${summary.failed}`,
  );

  const container = doc.getElementById("harness-results");
  clearElement(container);
  if (container) {
    for (const result of summary.results || []) {
      const item = doc.createElement("li");
      item.className = result.status === "PASS" ? "case-result case-pass" : "case-result case-fail";
      item.textContent = `${result.status} — ${result.name}`;
      if (result.error) {
        const detail = doc.createElement("div");
        detail.className = "case-error";
        detail.textContent = `Error: ${result.error}`;
        item.appendChild(detail);
      }
      container.appendChild(item);
    }
    if (!summary.results || summary.results.length === 0) {
      const item = doc.createElement("li");
      item.className = "case-result case-empty";
      item.textContent = "No frontend cases discovered.";
      container.appendChild(item);
    }
  }
  if (doc.body && doc.body.dataset) {
    doc.body.dataset.harnessStatus = summary.failed === 0 ? "pass" : "fail";
    doc.body.dataset.harnessTotal = String(summary.total);
    doc.body.dataset.harnessPassed = String(summary.passed);
    doc.body.dataset.harnessFailed = String(summary.failed);
  }
}

export async function bootBrowserHarness(options = {}) {
  const doc = options.document || (typeof document !== "undefined" ? document : null);
  const fetchImpl = options.fetch || (typeof globalThis.fetch === "function" ? globalThis.fetch.bind(globalThis) : null);
  if (!doc) {
    throw new Error("bootBrowserHarness requires a document");
  }
  resetRegistry();
  setText(doc, "harness-status", "Running...");

  let summary;
  try {
    if (!fetchImpl) {
      throw new Error("fetch is unavailable in this browser");
    }
    const manifestResponse = await fetchImpl("/frontend/manifest.json", {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!manifestResponse || !manifestResponse.ok) {
      const status = manifestResponse && typeof manifestResponse.status === "number" ? manifestResponse.status : "unknown";
      throw new Error(`Unable to load /frontend/manifest.json (HTTP ${status})`);
    }
    const manifest = await manifestResponse.json();
    const casePaths = manifest && Array.isArray(manifest.cases) ? manifest.cases : [];
    for (const casePath of casePaths) {
      if (typeof casePath !== "string" || !CASE_PATH_RE.test(casePath)) {
        test(`invalid manifest case path: ${String(casePath)}`, () => {
          throw new AssertionError("manifest contained an invalid case path");
        });
        continue;
      }
      try {
        await importCaseModule(casePath);
      } catch (error) {
        test(`import ${casePath}`, () => {
          throw error;
        });
      }
    }
    summary = await runRegisteredCases();
  } catch (error) {
    summary = {
      total: 0,
      passed: 0,
      failed: 1,
      ok: false,
      pass: 0,
      fail: 1,
      results: [{ name: "browser harness boot", status: "FAIL", error: errorMessage(error) }],
      failures: [{ name: "browser harness boot", status: "FAIL", error: errorMessage(error) }],
    };
  }
  renderBrowserSummary(doc, summary);
  return summary;
}

function maybeAutoBoot() {
  if (typeof document === "undefined") {
    return;
  }
  const body = document.body;
  if (!body || !body.dataset || body.dataset.testkitBoot !== "browser-harness") {
    return;
  }
  if (globalThis.__dashboardTestkitBooted) {
    return;
  }
  globalThis.__dashboardTestkitBooted = true;
  const start = () => {
    void bootBrowserHarness().catch((error) => {
      renderBrowserSummary(document, {
        total: 0,
        passed: 0,
        failed: 1,
        ok: false,
        results: [{ name: "browser harness boot", status: "FAIL", error: errorMessage(error) }],
      });
    });
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start, { once: true });
  } else {
    start();
  }
}

maybeAutoBoot();

export default {
  assert,
  assertEqual,
  assertRejects,
  assertThrows,
  bootBrowserHarness,
  describe,
  importCaseModule,
  registerCase,
  resetRegistry,
  runRegisteredCases,
  test,
};
