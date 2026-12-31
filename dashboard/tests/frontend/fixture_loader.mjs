/**
 * Public read-only fixture loader shared by Node wrappers and the restricted
 * browser test harness.
 *
 * Browser environments fetch the explicit allowlisted route
 * `/fixtures/scale-300.json` from the same origin. Node environments read the
 * exact same JSON file (`dashboard/tests/fixtures/scale-300.json`) via the
 * standard `node:fs/promises` module. No writes or external network requests
 * are performed, and no third-party dependencies are used.
 *
 * Usage:
 *   import { loadScaleFixture } from "../fixture_loader.mjs";
 *   const fixture = await loadScaleFixture();
 */

export const SCALE_FIXTURE_URL = "/fixtures/scale-300.json";
export const SCALE_FIXTURE_FILENAME = "scale-300.json";
/** Path relative to this module (dashboard/tests/frontend -> dashboard/tests/fixtures). */
export const SCALE_FIXTURE_RELATIVE_PATH = "../fixtures/scale-300.json";

function isBrowserFetchEnvironment() {
  return (
    typeof globalThis !== "undefined" &&
    typeof globalThis.window !== "undefined" &&
    typeof globalThis.fetch === "function"
  );
}

/**
 * Load the canonical 300-task/20-wave scale fixture.
 *
 * @returns {Promise<object>} Parsed fixture JSON (a fresh object per call).
 */
export async function loadScaleFixture() {
  if (isBrowserFetchEnvironment()) {
    const response = await globalThis.fetch(SCALE_FIXTURE_URL, {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    if (!response || typeof response.ok !== "boolean" || !response.ok) {
      const status = response && typeof response.status === "number" ? response.status : "unknown";
      throw new Error(`Unable to load scale fixture from ${SCALE_FIXTURE_URL} (HTTP ${status})`);
    }
    return await response.json();
  }

  if (
    typeof process !== "undefined" &&
    process.versions &&
    typeof process.versions.node === "string"
  ) {
    const [{ readFile }, { fileURLToPath }] = await Promise.all([
      import("node:fs/promises"),
      import("node:url"),
    ]);
    const fixturePath = fileURLToPath(new URL(SCALE_FIXTURE_RELATIVE_PATH, import.meta.url));
    const text = await readFile(fixturePath, "utf8");
    return JSON.parse(text);
  }

  throw new Error(
    "loadScaleFixture requires a browser fetch environment or Node.js filesystem access",
  );
}

export default loadScaleFixture;
