#!/usr/bin/env node
/**
 * Node.js runner for dashboard frontend tests.
 *
 * Requires Node.js >= 20 when executed (matching dashboard/tests/preflight.py).
 * When Node.js >= 20 exists, this runner either:
 *   - executes discovered `node/*.test.mjs` wrappers with `node --test`, or
 *   - directly discovers and runs `cases/*.cases.mjs` through testkit.mjs.
 *
 * Explicit fallback when Node.js is unavailable (or older than 20):
 *   python3 -B dashboard/tests/frontend/run_browser_harness.py
 * then open the printed loopback URL in a modern browser. The fallback uses no
 * Node.js, npm, third-party packages or external network resources.
 *
 * Usage:
 *   node dashboard/tests/frontend/run_node_tests.mjs [--frontend-root DIR]
 *   node --test dashboard/tests/frontend/node/*.test.mjs
 *
 * This runner is read-only: it never writes repository files.
 */
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath, pathToFileURL } from "node:url";

const CASE_FILE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*\.cases\.mjs$/;
const WRAPPER_FILE_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*\.test\.mjs$/;

function parseArgs(argv) {
  const options = {
    frontendRoot: path.dirname(fileURLToPath(import.meta.url)),
    nodeTest: false,
    help: false,
  };
  for (let index = 0; index < argv.length; index += 1) {
    const arg = argv[index];
    if (arg === "--help" || arg === "-h") {
      options.help = true;
    } else if (arg === "--node-test") {
      options.nodeTest = true;
    } else if (arg === "--frontend-root") {
      const value = argv[index + 1];
      if (!value) {
        throw new Error("--frontend-root requires a directory argument");
      }
      options.frontendRoot = value;
      index += 1;
    } else if (arg.startsWith("--frontend-root=")) {
      const value = arg.slice("--frontend-root=".length);
      if (!value) {
        throw new Error("--frontend-root requires a directory argument");
      }
      options.frontendRoot = value;
    } else {
      throw new Error(`unknown argument: ${arg}`);
    }
  }
  options.frontendRoot = path.resolve(options.frontendRoot);
  return options;
}

function usage() {
  return [
    "Usage: node run_node_tests.mjs [--frontend-root DIR] [--node-test]",
    "",
    "Discovers frontend cases under <frontend-root>/cases/*.cases.mjs and",
    "optional Node wrappers under <frontend-root>/node/*.test.mjs.",
    "Requires Node.js >= 20; otherwise use the restricted browser harness fallback:",
    "  python3 -B dashboard/tests/frontend/run_browser_harness.py",
  ].join("\n");
}

function lstatSafe(filePath) {
  try {
    return fs.lstatSync(filePath);
  } catch {
    return null;
  }
}

function isRealDirectory(dirPath) {
  const stat = lstatSafe(dirPath);
  return Boolean(stat && stat.isDirectory() && !stat.isSymbolicLink());
}

function isRegularFileNoSymlink(filePath) {
  const stat = lstatSafe(filePath);
  return Boolean(stat && stat.isFile() && !stat.isSymbolicLink());
}

function isWithinDirectory(rootDir, candidatePath) {
  const relative = path.relative(rootDir, candidatePath);
  return relative !== "" && !relative.startsWith("..") && !path.isAbsolute(relative);
}

function discoverNamedFiles(frontendRoot, subdirName, pattern) {
  const directory = path.join(frontendRoot, subdirName);
  if (!isRealDirectory(directory)) {
    return [];
  }
  const directoryReal = fs.realpathSync(directory);
  let entries;
  try {
    entries = fs.readdirSync(directory, { withFileTypes: true });
  } catch {
    return [];
  }
  const names = entries
    .filter((entry) => !entry.isSymbolicLink() && pattern.test(entry.name))
    .map((entry) => entry.name)
    .sort();
  const files = [];
  for (const name of names) {
    const candidate = path.join(directory, name);
    if (!isRegularFileNoSymlink(candidate)) {
      continue;
    }
    let realCandidate;
    try {
      realCandidate = fs.realpathSync(candidate);
    } catch {
      continue;
    }
    if (!isWithinDirectory(directoryReal, realCandidate)) {
      continue;
    }
    files.push(candidate);
  }
  return files;
}

async function loadTestkit(frontendRoot) {
  const testkitPath = path.join(frontendRoot, "testkit.mjs");
  if (!isRegularFileNoSymlink(testkitPath)) {
    throw new Error("testkit.mjs not found or is not a regular file under frontend root");
  }
  return await import(pathToFileURL(testkitPath).href);
}

function runWrapperTests(wrapperFiles) {
  console.log(
    `Running ${wrapperFiles.length} Node wrapper test file(s) with node --test...`,
  );
  const result = spawnSync(process.execPath, ["--test", ...wrapperFiles], {
    stdio: "inherit",
    shell: false,
  });
  if (result.error) {
    console.error(`Unable to start node --test: ${result.error.message}`);
    return 1;
  }
  const code = typeof result.status === "number" ? result.status : 1;
  console.log(`RESULT wrappers=${wrapperFiles.length} exit=${code}`);
  return code;
}

async function runDiscoveredCases(frontendRoot, caseFiles) {
  const kit = await loadTestkit(frontendRoot);
  kit.resetRegistry();
  for (const file of caseFiles) {
    const displayName = path.relative(frontendRoot, file);
    try {
      const moduleNamespace = await import(pathToFileURL(file).href);
      kit.registerExportedCases(moduleNamespace, displayName);
    } catch (error) {
      kit.test(`import ${displayName}`, () => {
        throw error;
      });
    }
  }
  const summary = await kit.runRegisteredCases({
    onResult(result) {
      if (result.status === "PASS") {
        console.log(`PASS: ${result.name}`);
      } else {
        console.log(`FAIL: ${result.name}`);
        if (result.error) {
          console.log(`  ${result.error}`);
        }
      }
    },
  });
  console.log(`RESULT total=${summary.total} passed=${summary.passed} failed=${summary.failed}`);
  return summary.failed === 0 ? 0 : 1;
}

async function main(argv) {
  const options = parseArgs(argv);
  if (options.help) {
    console.log(usage());
    return 0;
  }
  const nodeMajor = Number.parseInt(process.versions.node.split(".")[0], 10);
  if (!Number.isInteger(nodeMajor) || nodeMajor < 20) {
    console.error(
      `Node.js >= 20 is required (found ${process.versions.node}). ` +
        "Do not install packages; use the restricted browser harness fallback: " +
        "python3 -B dashboard/tests/frontend/run_browser_harness.py",
    );
    return 2;
  }
  if (!isRealDirectory(options.frontendRoot)) {
    console.error("frontend root directory does not exist or is not a regular directory");
    return 2;
  }

  const caseFiles = discoverNamedFiles(options.frontendRoot, "cases", CASE_FILE_RE);
  const wrapperFiles = discoverNamedFiles(options.frontendRoot, "node", WRAPPER_FILE_RE);

  if (wrapperFiles.length > 0) {
    return runWrapperTests(wrapperFiles);
  }
  if (caseFiles.length > 0) {
    return await runDiscoveredCases(options.frontendRoot, caseFiles);
  }
  if (options.nodeTest) {
    console.log("PASS: no Node wrapper tests discovered under node/*.test.mjs");
  }
  console.log("RESULT total=0 passed=0 failed=0");
  return 0;
}

try {
  process.exitCode = await main(process.argv.slice(2));
} catch (error) {
  console.error(`ERROR: ${error instanceof Error ? error.message : String(error)}`);
  process.exitCode = 1;
}
