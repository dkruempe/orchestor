/**
 * Shared Phase 2 views-a frontend cases (projects, project detail, health).
 *
 * Environment-neutral: uses only testkit assertions, pure modules, injected
 * DOM/API fakes and read-only static asset reads. No network, storage or
 * repository writes occur.
 */
import {
  assertEqual,
  assertFalse,
  assertIncludes,
  assertThrows,
  assertTrue,
} from "../testkit.mjs";
import * as app from "../../../static/js/app.mjs";
import * as stylesCore from "../../../static/js/styles.mjs";
import * as projects from "../../../static/js/views/projects.mjs";
import * as project from "../../../static/js/views/project.mjs";
import * as health from "../../../static/js/views/health.mjs";

const NOW = "2026-12-30T12:05:00+00:00";
const EVALUATED_AT = "2026-12-30T12:04:30+00:00";
const REV_A = `sha256:${"a".repeat(64)}`;
const REV_B = `sha256:${"b".repeat(64)}`;

function fullFreshnessCounts(overrides = {}) {
  return {
    ACTIVE: 0,
    WAITING: 0,
    IDLE: 0,
    COMPLETED: 0,
    FAILED: 0,
    BLOCKED: 0,
    REVIEWING: 0,
    STALE: 0,
    UNKNOWN: 0,
    ...overrides,
  };
}

function projectListData() {
  return {
    projects: [
      {
        project_id: "proj-alpha",
        degraded: false,
        error_code: null,
        error_message: null,
        revision: REV_A,
        title: "Alpha orchestration",
        idea_summary: "Build the alpha feature.",
        stage: "EXECUTING",
        profile: "standard",
        plan_version: 3,
        approved_plan_version: 3,
        current_wave: "W2",
        created_at: "2026-12-30T11:00:00+00:00",
        updated_at: EVALUATED_AT,
        task_count: 5,
        wave_count: 2,
        counts: {
          tasks: 5,
          tasks_pending: 2,
          tasks_in_progress: 1,
          tasks_completed: 2,
          tasks_failed: 0,
          tasks_blocked: 0,
          waves: 2,
          waves_pending: 1,
          waves_in_progress: 1,
          waves_accepted: 0,
          reviews: 3,
          findings: 2,
        },
        readiness: {
          lightweight: true,
          source: "state.json-only",
          health: "ATTENTION",
          open_blockers: 1,
          pending_approvals: 2,
          open_blocking_findings: 1,
          open_model_violations: 0,
          model_consistency_overall: "CONFIGURATION_VERIFIED",
          freshness_counts: fullFreshnessCounts({ ACTIVE: 1, WAITING: 2, COMPLETED: 2 }),
        },
        model_lock: {
          model_id: "provider/model#default",
          version: 2,
          runtime_enforcement: "local_plugin",
        },
      },
      {
        project_id: "proj-beta",
        degraded: true,
        error_code: "corrupt_state",
        error_message: "state.json could not be parsed.",
        revision: null,
        title: null,
        idea_summary: null,
        stage: null,
        profile: null,
        plan_version: null,
        approved_plan_version: null,
        current_wave: null,
        created_at: null,
        updated_at: null,
        task_count: 0,
        wave_count: 0,
        counts: {},
        readiness: {
          lightweight: true,
          source: "state.json-only",
          health: "DEGRADED",
          open_blockers: 0,
          pending_approvals: 0,
          open_blocking_findings: 0,
          open_model_violations: 0,
          model_consistency_overall: "UNKNOWN",
          freshness_counts: fullFreshnessCounts(),
        },
        model_lock: { model_id: null, version: null, runtime_enforcement: null },
      },
    ],
    count: 2,
    empty: false,
    empty_message: null,
    lightweight_note:
      "Overview indicators are derived from canonical state without spawning orchctl validate; use /api/projects/{projectId}/health for authoritative validation output.",
  };
}

function projectDetailData(overrides = {}) {
  return {
    project_id: "proj-alpha",
    idea: "Build the alpha feature with a safe read-only dashboard.",
    stage: "EXECUTING",
    profile: "standard",
    plan_version: 3,
    approved_plan_version: 3,
    current_wave: "W2",
    created_at: "2026-12-30T11:00:00+00:00",
    updated_at: EVALUATED_AT,
    accepted_at: null,
    tasks: {
      total: 5,
      by_status: { PENDING: 2, IN_PROGRESS: 1, COMPLETED: 2, FAILED: 0, BLOCKED: 0 },
      freshness: fullFreshnessCounts({ ACTIVE: 1, WAITING: 2, COMPLETED: 2 }),
    },
    waves: {
      total: 2,
      by_status: { PENDING: 1, IN_PROGRESS: 1, ACCEPTED: 0 },
      current: "W2",
    },
    metrics: {
      tasks_completed: 2,
      tasks_failed: 0,
      retries: 1,
      reviews: 3,
      findings_total: 2,
      blocking_findings_resolved: 1,
    },
    blockers: [
      {
        id: "B-001",
        type: "human_approval",
        description: "Awaiting human approval for model migration.",
        status: "OPEN",
        created_at: "2026-12-30T11:30:00+00:00",
        resolution: null,
        resolved_at: null,
      },
    ],
    approvals: [
      {
        id: "AP-001",
        action: "model_migration",
        details: "Requested migration to provider/model2#default.",
        status: "REQUESTED",
        requested_at: "2026-12-30T11:31:00+00:00",
        granted_by: null,
        new_model: "provider/model2#default",
        decided_at: null,
      },
    ],
    decisions: [
      {
        id: "ADR-001",
        title: "Use dependency-free static ES modules",
        status: "ACCEPTED",
        file: "DECISIONS/ADR-001-static-frontend.md",
      },
    ],
    failures: {
      count: 1,
      items: [
        {
          id: "FAIL-001",
          task_id: "T-002",
          type: "task_failed",
          reason: "Test assertion failed in T-002.",
          attempt: 1,
          at: "2026-12-30T11:40:00+00:00",
        },
      ],
    },
    open_blocking_findings: 1,
    model_lock: {
      model_id: "provider/model#default",
      provider_id: "provider",
      model: "model",
      variant: "default",
      version: 1,
      source: "opencode-session-api",
      created_at: "2026-12-30T10:59:00+00:00",
      plugin_sha256: "a".repeat(64),
      runtime_enforcement: "local_plugin",
      migration_count: 0,
      consistency_overall: "CONFIGURATION_VERIFIED",
      consistency_pass: true,
      runtime_coverage: "UNAVAILABLE",
      open_violations: 0,
    },
    next_actions: ["Monitor in-progress tasks and verify deliverables: T-002."],
    ...overrides,
  };
}

function healthData(overrides = {}) {
  return {
    project_id: "proj-alpha",
    status: "DEGRADED",
    degraded: true,
    validation: {
      ok: false,
      errors: ["Validation error: missing task dependency target T-999."],
      warnings: ["Warning: derived docs may lag state.json."],
      counts: { errors: 1, warnings: 1 },
    },
    model_lock: {
      model_id: "provider/model#default",
      version: 1,
      runtime_enforcement: "local_plugin",
      migrations: 0,
    },
    model_consistency: {
      overall: "CONFIGURATION_VERIFIED",
      pass: true,
      configured_agents: 29,
      consistent_agents: 29,
      delegation_checks: 2,
      verified_delegations: 1,
      runtime_observations: 1,
      runtime_verified_tasks: 1,
      tasks_with_sessions: 2,
      runtime_verified_reviews: 1,
      reviews_with_sessions: 1,
      tasks_without_sessions: 1,
      runtime_coverage: "PARTIAL",
      mismatches: 0,
      historical_violations: 0,
      historical_mismatch_observations: 0,
      runtime_status: "AVAILABLE",
      runtime_evidence_source: "opencode experimental.model.resolve plugin hook (dispatch-level)",
      latest_mismatch: null,
      verification_levels: {
        configuration: "fails on role/fallback model config, agent model pins, plugin hash drift",
        delegation: "parent/child session-API resolved model checks",
        runtime: "matching plugin model-resolve observation required for tasks with session_id",
      },
      limitations: [
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "tasks without session_id (scripted harness) are CONFIGURATION_VERIFIED only.",
      ],
    },
    open_blockers: {
      count: 1,
      items: [
        {
          id: "B-001",
          type: "human_approval",
          description: "Awaiting human approval.",
          status: "OPEN",
          created_at: "2026-12-30T11:30:00+00:00",
          resolution: null,
          resolved_at: null,
        },
      ],
    },
    pending_approvals: {
      count: 1,
      items: [
        {
          id: "AP-001",
          action: "model_migration",
          details: "Requested migration.",
          status: "REQUESTED",
          requested_at: "2026-12-30T11:31:00+00:00",
          granted_by: null,
          new_model: "provider/model2#default",
          decided_at: null,
        },
      ],
    },
    open_blocking_findings: {
      count: 1,
      items: [
        {
          id: "F-001",
          review_id: "RV-001",
          severity: "Mid",
          status: "OPEN",
          component: "dashboard",
          description: "Missing negative test case.",
        },
      ],
    },
    freshness: {
      evaluated_at: EVALUATED_AT,
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      total_tasks: 5,
      counts: fullFreshnessCounts({ ACTIVE: 1, WAITING: 2, COMPLETED: 2 }),
    },
    next_actions: ["Resolve validation errors before proceeding."],
    engine: {
      cached_at: "2026-12-30T12:04:29+00:00",
      fingerprint: "f".repeat(64),
      revision: REV_A,
      refreshing: false,
      cache_status: "hit",
      cache_ttl_seconds: 10.0,
      debounce_seconds: 5.0,
      combined_deadline_seconds: 3.0,
      semaphore_max: 2,
    },
    limitations: [
      "Validation and model consistency are read-only orchctl output; authoritative gate enforcement remains in orchestrator/orchctl.py.",
      "VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
      "Freshness is evidence-age based, not live process liveness.",
    ],
    ...overrides,
  };
}

function createFakeDocument() {
  const registry = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    _createdTags: [],
  };

  function makeElement(tagName) {
    const el = {
      nodeType: 1,
      tagName: String(tagName),
      namespaceURI: null,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
    };
    Object.defineProperty(el, "textContent", {
      get() {
        if (el.childNodes.length > 0) {
          return el.childNodes.map((child) => child.textContent || "").join("");
        }
        return el._text;
      },
      set(value) {
        el.childNodes = [];
        el._text = value === null || value === undefined ? "" : String(value);
      },
    });
    Object.defineProperty(el, "hidden", {
      get() {
        return el._attrs.has("hidden");
      },
      set(value) {
        if (value) {
          el._attrs.set("hidden", "");
        } else {
          el._attrs.delete("hidden");
        }
      },
    });
    el.setAttribute = (name, value) => {
      el._attrs.set(String(name), String(value));
    };
    el.getAttribute = (name) => (el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null);
    el.hasAttribute = (name) => el._attrs.has(String(name));
    el.removeAttribute = (name) => {
      el._attrs.delete(String(name));
    };
    el.appendChild = (child) => {
      if (child.parentNode) {
        child.parentNode.removeChild(child);
      }
      child.parentNode = el;
      el.childNodes.push(child);
      el._text = "";
      return child;
    };
    el.removeChild = (child) => {
      const index = el.childNodes.indexOf(child);
      if (index >= 0) {
        el.childNodes.splice(index, 1);
      }
      child.parentNode = null;
      return child;
    };
    el.replaceChildren = (...nodes) => {
      for (const child of el.childNodes.slice()) {
        el.removeChild(child);
      }
      el._text = "";
      for (const node of nodes) {
        el.appendChild(node);
      }
    };
    el.addEventListener = (type, handler) => {
      if (!el._listeners.has(type)) {
        el._listeners.set(type, []);
      }
      el._listeners.get(type).push(handler);
    };
    el.removeEventListener = (type, handler) => {
      const list = el._listeners.get(type);
      if (!list) {
        return;
      }
      const index = list.indexOf(handler);
      if (index >= 0) {
        list.splice(index, 1);
      }
    };
    el.dispatch = (type) => {
      for (const handler of (el._listeners.get(type) || []).slice()) {
        handler({ type, target: el, preventDefault() {} });
      }
    };
    el.click = () => el.dispatch("click");
    el.focus = () => {
      doc.activeElement = el;
    };
    el.contains = (node) => {
      if (node === el) {
        return true;
      }
      return el.childNodes.some((child) => (child.contains ? child.contains(node) : false));
    };
    el.querySelectorAll = () => [];
    return el;
  }

  doc.createElement = (tagName) => {
    doc._createdTags.push(String(tagName));
    return makeElement(tagName);
  };
  doc.createElementNS = (namespaceURI, tagName) => {
    const el = makeElement(tagName);
    el.namespaceURI = namespaceURI;
    return el;
  };
  doc.createTextNode = (text) => ({
    nodeType: 3,
    textContent: String(text),
    parentNode: null,
  });
  doc.getElementById = (id) => registry.get(String(id)) || null;
  doc.querySelector = (selector) => {
    if (typeof selector === "string" && selector.startsWith("#")) {
      return registry.get(selector.slice(1)) || null;
    }
    return null;
  };
  doc.querySelectorAll = () => [];
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  return doc;
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of root.childNodes || []) {
    walkElements(child, out);
  }
  return out;
}

function findAll(root, predicate) {
  return walkElements(root).filter(predicate);
}

function findByAttr(root, name, value) {
  return findAll(root, (el) => el.getAttribute(name) === value);
}

function textOf(root) {
  if (!root) {
    return "";
  }
  if (root.nodeType === 3) {
    return root.textContent || "";
  }
  if (root.childNodes && root.childNodes.length > 0) {
    return root.childNodes.map(textOf).join("");
  }
  return root.textContent || "";
}

function containsText(root, text) {
  return textOf(root).includes(text);
}

function createContainer(doc) {
  return doc.createElement("div");
}

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function loadStaticText(relativePath) {
  if (typeof globalThis.window !== "undefined" && typeof globalThis.fetch === "function") {
    const response = await globalThis.fetch(`/static/${relativePath}`, {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "text/plain" },
    });
    if (!response || !response.ok) {
      throw new Error(`Unable to load /static/${relativePath}`);
    }
    return await response.text();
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
    const path = fileURLToPath(new URL(`../../../static/${relativePath}`, import.meta.url));
    return await readFile(path, "utf8");
  }
  throw new Error("Unable to load static asset in this environment.");
}

function findCssRuleBody(cssText, expectedSelectors) {
  const stripped = String(cssText || "").replace(/\/\*[\s\S]*?\*\//g, "");
  for (const chunk of stripped.split("}")) {
    const brace = chunk.indexOf("{");
    if (brace < 0) {
      continue;
    }
    const selectors = chunk
      .slice(0, brace)
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);
    if (
      Array.isArray(expectedSelectors) &&
      expectedSelectors.every((selector) => selectors.includes(selector))
    ) {
      return chunk.slice(brace + 1);
    }
  }
  return null;
}

function assertSafeTree(root, options = {}) {
  const elements = walkElements(root);
  const forbiddenTags = new Set([
    "script",
    "img",
    "svg",
    "iframe",
    "object",
    "embed",
    "style",
    "link",
    "form",
    "input",
    "select",
    "textarea",
  ]);
  for (const el of elements) {
    const tag = String(el.tagName || "").toLowerCase();
    assertFalse(forbiddenTags.has(tag), `unexpected unsafe element <${tag}>`);
    for (const attrName of el._attrs.keys()) {
      assertFalse(/^on/i.test(attrName), `unexpected event handler attribute ${attrName}`);
      assertFalse(attrName === "formaction" || attrName === "action" || attrName === "method", `unexpected action attribute ${attrName}`);
    }
    if (tag === "a") {
      const href = el.getAttribute("href");
      assertTrue(typeof href === "string" && (href === "#/projects" || href.startsWith("#/projects/")), `unexpected link href ${href}`);
      assertFalse(/javascript:|data:|vbscript:/i.test(href || ""), "dangerous link scheme");
    }
  }
  if (options.allowRetry !== false) {
    const buttons = elements.filter((el) => String(el.tagName).toLowerCase() === "button");
    for (const button of buttons) {
      assertEqual(button.getAttribute("type"), "button", "retry controls must be type=button");
      const role = button.getAttribute("data-role");
      assertTrue(role === "retry" || role === "refetch", `unexpected control role ${role}`);
    }
  }
}

export const cases = [
  {
    name: "views-a: exports stylesheet loaders and CSS is scoped, accessible and external-free",
    async fn() {
      assertEqual(projects.VIEW_STYLESHEET, "/static/css/views-a.css");
      assertEqual(project.VIEW_MODULE_STYLESHEET, "/static/css/views-a.css");
      assertEqual(health.VIEW_MODULE_STYLESHEET, "/static/css/views-a.css");
      assertTrue(projects.styles.includes("/static/css/views-a.css"));
      assertTrue(project.styles.includes("/static/css/views-a.css"));
      assertTrue(health.styles.includes("/static/css/views-a.css"));
      assertTrue(stylesCore.isSafeStylesheetPath("/static/css/views-a.css"));
      for (const view of ["projects", "overview", "health"]) {
        assertTrue(app.resolveViewStylesheets(view).includes("/static/css/views-a.css"));
      }

      const doc = createFakeDocument();
      const calls = [];
      await projects.ensureViewStylesheet(
        {
          styles: {
            loadStylesheet(href, options) {
              calls.push({ href, doc: options.doc });
              return Promise.resolve({ href });
            },
          },
        },
        doc,
      );
      assertEqual(calls.length, 1);
      assertEqual(calls[0].href, "/static/css/views-a.css");
      assertEqual(calls[0].doc, doc);

      const css = await loadStaticText("css/views-a.css");
      for (const needle of [
        ".views-a",
        ".card-grid",
        ".project-card",
        ".freshness-row",
        ".freshness-limitation",
        ".degraded-banner",
        ".engine-section",
        ".va-retry",
        ".view-links",
        ":focus-visible",
        "prefers-reduced-motion: reduce",
        "@media (max-width: 320px)",
        "overflow-wrap: anywhere",
        "min-width: 0",
      ]) {
        assertIncludes(css, needle, `views-a.css missing ${needle}`);
      }
      assertFalse(/@import\b/i.test(css), "no CSS imports");
      assertFalse(/@font-face\b/i.test(css), "no external fonts");
      assertFalse(/url\s*\(/i.test(css), "no CSS url() resources");
      assertFalse(/https?:\/\//i.test(css), "no external CSS URLs");
      assertFalse(/:root\s*\{/i.test(css), "views-a.css must not override base tokens");
      assertFalse(/\b(?:form|button|input|select|textarea)\b/i.test(css), "no form/control selectors in CSS");

      // Target-size regression: shared views-a view links keep a >=24px hit
      // height with padding so NFR-005 cannot silently regress.
      const viewLinkBody = findCssRuleBody(css, [".views-a .view-link"]);
      assertTrue(Boolean(viewLinkBody), "views-a.css must define .views-a .view-link");
      assertTrue(
        /min-height\s*:\s*(?:var\(--target-min\)|[2-9]\d(?:\d+)?px)/.test(viewLinkBody),
        "views-a .view-link min-height must be >= 24px",
      );
      assertTrue(/padding\s*:/.test(viewLinkBody), "views-a .view-link must define padding");

      const jsFiles = {};
      for (const [name, rel] of [
        ["projects", "js/views/projects.mjs"],
        ["project", "js/views/project.mjs"],
        ["health", "js/views/health.mjs"],
      ]) {
        jsFiles[name] = await loadStaticText(rel);
        const text = jsFiles[name];
        assertFalse(/https?:\/\//i.test(text), `${rel} must not reference external URLs`);
        for (const forbidden of [
          "innerHTML",
          "outerHTML",
          "insertAdjacentHTML",
          "document.write",
          "eval(",
          "new Function",
          'setAttribute("style"',
          "setAttribute('style'",
        ]) {
          assertFalse(text.includes(forbidden), `${rel} must not contain ${forbidden}`);
        }
        assertFalse(
          /createElement\(\s*["'](?:form|input|select|textarea|script|style|iframe|img|svg)["']/i.test(text),
          `${rel} must not create unsafe or mutation elements`,
        );
        assertFalse(/["'](?:POST|PUT|PATCH|DELETE)["']/.test(text), `${rel} must not contain mutating HTTP methods`);
      }
      assertTrue(jsFiles.projects.includes('"/static/css/views-a.css"'));
      assertTrue(jsFiles.project.includes("VIEW_STYLESHEET"));
      assertTrue(jsFiles.health.includes("VIEW_STYLESHEET"));
      assertTrue(jsFiles.projects.includes("styles.mjs"));
      assertTrue(jsFiles.project.includes("styles.mjs"));
      assertTrue(jsFiles.health.includes("styles.mjs"));
    },
  },
  {
    name: "projects: view-model transforms cards, degraded flags, lightweight labels and freshness rows",
    async fn() {
      const data = projectListData();
      const model = projects.buildProjectsViewModel(data, { now: NOW });
      assertEqual(model.kind, "projects");
      assertEqual(model.malformed, false);
      assertEqual(model.empty, false);
      assertEqual(model.count, 2);
      assertEqual(model.lightweight, true);
      assertEqual(model.lightweightLabel, "Lightweight overview");
      assertIncludes(model.lightweightNote, "without spawning orchctl validate");
      assertIncludes(model.limitation, "orchctl validate");
      assertEqual(model.degradedCount, 1);
      assertEqual(model.projects.length, 2);

      const alpha = model.projects[0];
      assertEqual(alpha.projectId, "proj-alpha");
      assertEqual(alpha.validId, true);
      assertEqual(alpha.degraded, false);
      assertEqual(alpha.title, "Alpha orchestration");
      assertEqual(alpha.stageLabel, "Executing");
      assertEqual(alpha.planVersion, "3");
      assertEqual(alpha.currentWave, "W2");
      assertEqual(alpha.counts.tasks, 5);
      assertEqual(alpha.modelLock.modelId, "provider/model#default");
      assertEqual(alpha.modelLock.version, "2");
      assertEqual(alpha.modelLock.runtimeEnforcement, "local_plugin");
      assertEqual(alpha.href, "#/projects/proj-alpha/overview");
      assertEqual(alpha.healthHref, "#/projects/proj-alpha/health");
      assertEqual(alpha.readiness.lightweight, true);
      assertEqual(alpha.readiness.health, "ATTENTION");
      assertEqual(alpha.readiness.healthLabel, "Attention");
      assertEqual(alpha.readiness.openBlockers, 1);
      assertEqual(alpha.readiness.pendingApprovals, 2);
      assertEqual(alpha.readiness.openBlockingFindings, 1);
      assertEqual(alpha.readiness.modelConsistencyOverall, "CONFIGURATION_VERIFIED");
      assertEqual(alpha.readiness.modelConsistencyLabel, "Configuration verified");
      assertTrue(alpha.readiness.freshnessRows.length >= 3);
      const activeRow = alpha.readiness.freshnessRows.find((row) => row.state === "ACTIVE");
      assertTrue(Boolean(activeRow));
      assertEqual(activeRow.count, 1);
      assertEqual(activeRow.icon, "●");
      assertIncludes(activeRow.reason, "Fresh evidence within the active time window");
      assertIncludes(activeRow.evidenceLabel, "Summary evaluated at:");
      assertIncludes(activeRow.evidenceLabel, "2026-12-30 12:04:30 UTC");
      assertIncludes(activeRow.evidenceLabel, "30 seconds ago");
      assertFalse(activeRow.evidenceLabel.includes("Last evidence:"));
      assertTrue(activeRow.timestampIsSummary);
      assertIncludes(activeRow.ariaLabel, "Freshness ACTIVE");
      assertIncludes(activeRow.ariaLabel, "Summary evaluated at:");
      assertIncludes(activeRow.ariaLabel, "not proven process liveness");
      assertIncludes(activeRow.limitation, "not proven process liveness");

      const beta = model.projects[1];
      assertEqual(beta.projectId, "proj-beta");
      assertEqual(beta.degraded, true);
      assertEqual(beta.errorCode, "corrupt_state");
      assertIncludes(beta.errorMessage, "could not be parsed");
      assertEqual(beta.readiness.health, "DEGRADED");
      assertTrue(beta.links.some((link) => link.href.endsWith("/health")));

      const emptyModel = projects.buildProjectsViewModel(
        { projects: [], count: 0, empty: true, empty_message: "No orchestration projects found under .autonomous/projects." },
        { now: NOW },
      );
      assertEqual(emptyModel.empty, true);
      assertEqual(emptyModel.projects.length, 0);
      assertIncludes(emptyModel.emptyMessage, "No orchestration projects");

      const malformed = projects.buildProjectsViewModel([], { now: NOW });
      assertEqual(malformed.malformed, true);

      // Invalid/secret project identifiers never become links.
      const invalidModel = projects.buildProjectsViewModel(
        { projects: [{ project_id: "../secret", title: "bad" }], count: 1, empty: false },
        { now: NOW },
      );
      assertEqual(invalidModel.projects[0].validId, false);
      assertEqual(invalidModel.projects[0].invalid, true);
      assertEqual(invalidModel.projects[0].href, null);
      assertEqual(invalidModel.projectLinks.length, 0);
    },
  },
  {
    name: "projects: renders cards, lightweight-vs-full-health links, freshness and state panels safely",
    async fn() {
      const doc = createFakeDocument();
      const model = projects.buildProjectsViewModel(projectListData(), { now: NOW });
      const view = projects.renderProjectsView(doc, model, { now: NOW });
      assertIncludes(textOf(view), "Projects");
      assertIncludes(textOf(view), "Lightweight overview");
      assertIncludes(textOf(view), "without spawning orchctl validate");
      assertIncludes(textOf(view), "Alpha orchestration");
      assertIncludes(textOf(view), "proj-alpha");
      assertIncludes(textOf(view), "provider/model#default");
      assertIncludes(textOf(view), "Degraded");
      assertIncludes(textOf(view), "state.json could not be parsed.");
      assertIncludes(textOf(view), "Freshness summary");
      assertIncludes(textOf(view), "Reason: Fresh evidence within the active time window");
      assertIncludes(textOf(view), "Summary evaluated at: 2026-12-30 12:04:30 UTC (30 seconds ago)");
      assertFalse(textOf(view).includes("Last evidence:"));
      assertIncludes(textOf(view), "not proven process liveness");
      const freshnessSection = findByAttr(view, "data-role", "freshness-summary")[0];
      assertTrue(Boolean(freshnessSection));
      const freshnessList = findAll(freshnessSection, (el) => el.getAttribute("class") === "freshness-summary")[0];
      const freshnessLimitation = findAll(
        freshnessSection,
        (el) => el.getAttribute("data-role") === "freshness-limitation",
      )[0];
      assertTrue(Boolean(freshnessList));
      assertTrue(Boolean(freshnessLimitation));
      assertIncludes(textOf(freshnessLimitation), "not proven process liveness");
      const sectionChildren = freshnessSection.childNodes;
      const listIndex = sectionChildren.indexOf(freshnessList);
      assertTrue(listIndex >= 0);
      assertEqual(sectionChildren[listIndex + 1], freshnessLimitation, "limitation must be adjacent to freshness rows");
      const activeRowElement = findAll(
        freshnessSection,
        (el) => el.getAttribute("data-freshness-state") === "ACTIVE",
      )[0];
      assertTrue(Boolean(activeRowElement));
      assertIncludes(textOf(activeRowElement), "Summary evaluated at:");
      assertFalse(textOf(activeRowElement).includes("Last evidence:"));
      const activeRowBadge = findAll(
        activeRowElement,
        (el) => el.getAttribute("role") === "img" && typeof el.getAttribute("aria-label") === "string",
      )[0];
      assertTrue(Boolean(activeRowBadge));
      assertIncludes(activeRowBadge.getAttribute("aria-label"), "not proven process liveness");
      const links = findAll(view, (el) => el.tagName.toLowerCase() === "a");
      const hrefs = links.map((link) => link.getAttribute("href"));
      assertTrue(hrefs.includes("#/projects/proj-alpha/overview"));
      assertTrue(hrefs.includes("#/projects/proj-alpha/health"));
      assertTrue(hrefs.includes("#/projects/proj-beta/overview"));
      const lightweightBadge = findByAttr(view, "data-role", "lightweight-indicator");
      assertTrue(lightweightBadge.length >= 1);
      assertIncludes(textOf(lightweightBadge[0]), "Lightweight overview");
      const degradedIndicator = findByAttr(view, "data-role", "degraded-indicator");
      assertTrue(degradedIndicator.length === 1);
      assertIncludes(textOf(degradedIndicator[0]), "1 project entry is degraded");
      assertSafeTree(view);

      const loading = projects.renderProjectsLoading(doc);
      assertEqual(loading.getAttribute("data-state"), "loading");

      const empty = projects.renderProjectsEmpty(doc, {
        projects: [],
        count: 0,
        empty: true,
        empty_message: "No orchestration projects found under .autonomous/projects.",
      });
      assertEqual(empty.getAttribute("data-state"), "empty");
      assertIncludes(textOf(empty), "No orchestration projects found");

      let retries = 0;
      const errorPanel = projects.renderProjectsError(
        doc,
        { code: "degraded", message: "Network error /home/secret ses_CANARY123", status: 503 },
        { onRetry: () => { retries += 1; } },
      );
      assertEqual(errorPanel.getAttribute("data-state"), "degraded");
      assertIncludes(textOf(errorPanel), "Projects unavailable (degraded)");
      assertFalse(containsText(errorPanel, "/home/secret"));
      assertFalse(containsText(errorPanel, "ses_CANARY123"));
      const retryButtons = findAll(errorPanel, (el) => el.tagName.toLowerCase() === "button");
      assertEqual(retryButtons.length, 1);
      assertEqual(retryButtons[0].getAttribute("type"), "button");
      assertEqual(retryButtons[0].getAttribute("data-role"), "retry");
      retryButtons[0].click();
      assertEqual(retries, 1);
      assertSafeTree(errorPanel);
    },
  },
  {
    name: "projects: mount loads API, supports empty/error/degraded, retry and focus-preserving refresh",
    async fn() {
      const doc = createFakeDocument();
      const container = createContainer(doc);
      const first = deferred();
      let calls = 0;
      let respond = () => first.promise;
      const paths = [];
      const mountPromise = projects.mount(container, {
        document: doc,
        now: NOW,
        apiGet: (path) => {
          calls += 1;
          paths.push(path);
          return respond();
        },
      });
      const loadingPanel = container.childNodes.find((node) => node.nodeType === 1);
      assertEqual(loadingPanel.getAttribute("data-state"), "loading");
      first.resolve(projectListData());
      const handle = await mountPromise;
      assertEqual(paths[0], "/api/projects");
      assertEqual(calls, 1);
      assertIncludes(textOf(container), "Alpha orchestration");
      assertIncludes(textOf(container), "Freshness summary");

      // Focus preservation across SSE refresh.
      const targetLink = findAll(container, (el) => el.getAttribute("data-focus-key") === "projects:open:proj-alpha")[0];
      assertTrue(Boolean(targetLink));
      targetLink.focus();
      assertEqual(doc.activeElement, targetLink);
      const updated = projectListData();
      updated.projects[0].title = "Alpha orchestration updated";
      respond = () => Promise.resolve(updated);
      const refreshResult = await handle.refresh({ revision: REV_B });
      assertTrue(refreshResult.ok);
      assertIncludes(textOf(container), "Alpha orchestration updated");
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "projects:open:proj-alpha")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      // Empty list renders the empty state panel.
      const emptyDoc = createFakeDocument();
      const emptyContainer = createContainer(emptyDoc);
      await projects.mount(emptyContainer, {
        document: emptyDoc,
        now: NOW,
        apiGet: () => Promise.resolve({ projects: [], count: 0, empty: true, empty_message: "No orchestration projects found under .autonomous/projects." }),
      });
      assertEqual(emptyContainer.childNodes[0].getAttribute("data-state"), "empty");
      assertIncludes(textOf(emptyContainer), "No orchestration projects found");

      // Error then retry via the safe retry control.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      await projects.mount(errorContainer, {
        document: errorDoc,
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({ code: "degraded", message: "Network error /home/secret ses_CANARY1", status: 503 });
          }
          return Promise.resolve(projectListData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      assertFalse(containsText(errorContainer, "/home/secret"));
      assertFalse(containsText(errorContainer, "ses_CANARY1"));
      const retryButton = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "retry")[0];
      assertTrue(Boolean(retryButton));
      retryButton.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Alpha orchestration");
    },
  },
  {
    name: "project: view-model transforms rollups, records, model lock, freshness and limitations",
    async fn() {
      const model = project.buildProjectViewModel(projectDetailData(), { projectId: "proj-alpha", now: NOW });
      assertEqual(model.kind, "project");
      assertEqual(model.malformed, false);
      assertEqual(model.projectId, "proj-alpha");
      assertEqual(model.validId, true);
      assertIncludes(model.idea, "safe read-only dashboard");
      assertEqual(model.stageLabel, "Executing");
      assertEqual(model.planVersion, "3");
      assertEqual(model.approvedPlanVersion, "3");
      assertEqual(model.currentWave, "W2");
      assertEqual(model.rollups.taskTotal, 5);
      assertEqual(model.rollups.taskStatusRows.length, 5);
      assertEqual(model.rollups.taskStatusRows.find((row) => row.key === "IN_PROGRESS").value, 1);
      assertEqual(model.rollups.waveTotal, 2);
      assertEqual(model.rollups.waveStatusRows.find((row) => row.key === "ACCEPTED").value, 0);
      assertEqual(model.rollups.freshnessRows.length, 9);
      const activeRow = model.rollups.freshnessRows.find((row) => row.state === "ACTIVE");
      assertEqual(activeRow.count, 1);
      assertIncludes(activeRow.reason, "Fresh evidence within the active time window");
      assertIncludes(activeRow.evidenceLabel, "Summary evaluated at:");
      assertFalse(activeRow.evidenceLabel.includes("Last evidence:"));
      assertIncludes(activeRow.ariaLabel, "Freshness ACTIVE");
      assertIncludes(activeRow.ariaLabel, "Summary evaluated at:");
      assertIncludes(activeRow.limitation, "not proven process liveness");
      assertIncludes(model.rollups.freshnessLimitation, "not proven process liveness");
      assertIncludes(model.rollups.freshnessNote, '"Summary evaluated at"');
      assertIncludes(model.rollups.freshnessNote, "updated_at");
      assertIncludes(model.rollups.freshnessNote, "when per-task evidence is unavailable");
      assertIncludes(model.rollups.freshnessNote, "zero-count rows omit the timestamp");
      assertIncludes(model.rollups.freshnessNote, "Open the workflow view for per-task evidence.");
      assertFalse(model.rollups.freshnessNote.includes("last-evidence timestamps use"));
      const zeroCountRow = model.rollups.freshnessRows.find((row) => row.state === "UNKNOWN");
      assertEqual(zeroCountRow.count, 0);
      assertEqual(zeroCountRow.evidenceLabel, "No evidence timestamp");
      assertFalse(zeroCountRow.evidenceLabel.includes("Summary evaluated at"));
      assertEqual(zeroCountRow.timestampIsSummary, false);
      assertEqual(zeroCountRow.sourceTimestamp, null);

      assertEqual(model.blockers.length, 1);
      assertEqual(model.blockers[0].id, "B-001");
      assertEqual(model.blockers[0].statusLabel, "Open");
      assertEqual(model.approvals.length, 1);
      assertEqual(model.approvals[0].action, "model_migration");
      assertEqual(model.approvals[0].statusLabel, "Requested");
      assertEqual(model.decisions.length, 1);
      assertEqual(model.decisions[0].title, "Use dependency-free static ES modules");
      assertEqual(model.failures.count, 1);
      assertEqual(model.failures.items.length, 1);
      assertIncludes(model.failures.items[0].reason, "Test assertion failed");
      assertEqual(model.openBlockingFindings, 1);
      assertTrue(model.viewLinks.length === 8);
      for (const link of model.viewLinks) {
        assertTrue(link.href.startsWith("#/projects/proj-alpha/"));
      }
      assertEqual(model.viewLinks.find((link) => link.view === "overview").isActive, true);
      assertEqual(model.viewLinks.find((link) => link.view === "workflow").isPhase3, true);
      assertEqual(model.modelLock.modelId, "provider/model#default");
      assertEqual(model.modelLock.consistencyOverall, "CONFIGURATION_VERIFIED");
      assertEqual(model.modelLock.consistencyLabel, "Configuration verified");
      assertEqual(model.modelLock.consistencyTone, "verified");
      assertIncludes(model.modelLock.verifiedLimitation, "not provider-side attestation");
      assertIncludes(model.modelLock.authorityLimitation, "orchestration/orchctl.py");
      assertEqual(model.nextActions.length, 1);
      assertIncludes(model.nextActions[0], "Monitor in-progress tasks");
      assertTrue(model.limitations.some((item) => item.includes("not provider-side attestation")));
      assertTrue(model.limitations.some((item) => item.includes("not proven process liveness")));

      const mismatch = project.buildProjectViewModel(
        projectDetailData({
          model_lock: {
            ...projectDetailData().model_lock,
            consistency_overall: "MISMATCH",
            consistency_pass: false,
            open_violations: 2,
          },
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      assertEqual(mismatch.modelLock.attention, true);
      assertEqual(mismatch.modelLock.consistencyLabel, "Model mismatch");
      assertEqual(mismatch.modelLock.consistencyTone, "fail");
      assertEqual(mismatch.modelLock.openViolations, 2);

      const empty = project.buildProjectViewModel({}, { projectId: "proj-empty", now: NOW });
      assertEqual(empty.blockers.length, 0);
      assertEqual(empty.approvals.length, 0);
      assertEqual(empty.decisions.length, 0);
      assertEqual(empty.failures.items.length, 0);
      assertEqual(empty.nextActions.length, 0);
      assertEqual(empty.rollups.freshnessRows.length, 9);
      assertTrue(empty.rollups.freshnessRows.every((row) => row.count === 0));
    },
  },
  {
    name: "project: renders detail sections, freshness, verified limitation and project-scoped links",
    async fn() {
      const doc = createFakeDocument();
      const model = project.buildProjectViewModel(projectDetailData(), { projectId: "proj-alpha", now: NOW });
      const view = project.renderProjectView(doc, model, { now: NOW });
      for (const expected of [
        "Project overview",
        "proj-alpha",
        "safe read-only dashboard",
        "Project summary",
        "Task rollups",
        "Wave rollups",
        "Task freshness summary",
        "Metrics",
        "Blockers",
        "B-001",
        "Awaiting human approval for model migration.",
        "Approvals",
        "AP-001",
        "model_migration",
        "Decisions",
        "ADR-001",
        "Use dependency-free static ES modules",
        "Failures",
        "FAIL-001",
        "Test assertion failed in T-002.",
        "Open blocking findings",
        "Model lock summary",
        "provider/model#default",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "Next actions",
        "Monitor in-progress tasks and verify deliverables: T-002.",
        "Limitations",
        "Summary evaluated at: 2026-12-30 12:04:30 UTC (30 seconds ago)",
        "not proven process liveness",
        '"Summary evaluated at" timestamps use the project update timestamp (updated_at)',
        "zero-count rows omit the timestamp",
        "Open the workflow view for per-task evidence.",
      ]) {
        assertIncludes(textOf(view), expected, `missing rendered project text: ${expected}`);
      }
      const freshnessSection = findByAttr(view, "data-role", "freshness-summary")[0];
      assertTrue(Boolean(freshnessSection));
      const freshnessList = findAll(
        freshnessSection,
        (el) => el.getAttribute("class") === "freshness-summary",
      )[0];
      const freshnessLimitation = findAll(
        freshnessSection,
        (el) => el.getAttribute("data-role") === "freshness-limitation",
      )[0];
      assertTrue(Boolean(freshnessList));
      assertTrue(Boolean(freshnessLimitation));
      assertIncludes(textOf(freshnessLimitation), "not proven process liveness");
      const freshnessChildren = freshnessSection.childNodes;
      const freshnessListIndex = freshnessChildren.indexOf(freshnessList);
      assertTrue(freshnessListIndex >= 0);
      assertEqual(
        freshnessChildren[freshnessListIndex + 1],
        freshnessLimitation,
        "limitation must be adjacent to freshness rows",
      );
      const freshnessNoteElement = freshnessChildren[freshnessChildren.length - 1];
      assertIncludes(textOf(freshnessNoteElement), "Open the workflow view for per-task evidence.");
      assertFalse(textOf(freshnessNoteElement).includes("last-evidence timestamps use"));
      const zeroRowElement = findAll(
        freshnessSection,
        (el) => el.getAttribute("data-freshness-state") === "UNKNOWN",
      )[0];
      assertTrue(Boolean(zeroRowElement));
      assertIncludes(textOf(zeroRowElement), "No evidence timestamp");
      assertFalse(textOf(zeroRowElement).includes("Summary evaluated at:"));
      const links = findAll(view, (el) => el.tagName.toLowerCase() === "a");
      assertTrue(links.length >= 8);
      for (const link of links) {
        const href = link.getAttribute("href");
        assertTrue(href.startsWith("#/projects/proj-alpha/"), `unexpected link ${href}`);
      }
      assertTrue(links.some((link) => link.getAttribute("aria-current") === "page" && link.getAttribute("data-view") === "overview"));
      assertSafeTree(view);
      assertEqual(findAll(view, (el) => el.tagName.toLowerCase() === "button").length, 0);

      const loading = project.renderProjectLoading(doc, "proj-alpha");
      assertEqual(loading.getAttribute("data-state"), "loading");

      let retries = 0;
      const errorPanel = project.renderProjectError(
        doc,
        { code: "engine_timeout", message: "Engine error /home/secret ses_CANARY999", status: 503 },
        { projectId: "proj-alpha", onRetry: () => { retries += 1; } },
      );
      assertEqual(errorPanel.getAttribute("data-state"), "degraded");
      assertFalse(containsText(errorPanel, "/home/secret"));
      assertFalse(containsText(errorPanel, "ses_CANARY999"));
      const retryButton = findAll(errorPanel, (el) => el.tagName.toLowerCase() === "button")[0];
      assertEqual(retryButton.getAttribute("data-role"), "retry");
      retryButton.click();
      assertEqual(retries, 1);
      assertSafeTree(errorPanel);
    },
  },
  {
    name: "project: mount handles loading, invalid id, degraded errors, retry and refresh focus/error retention",
    async fn () {
      const doc = createFakeDocument();
      const invalidContainer = createContainer(doc);
      let invalidCalls = 0;
      const invalidHandle = await project.mount(invalidContainer, {
        document: doc,
        projectId: "../secrets.yaml",
        apiGet: () => {
          invalidCalls += 1;
          return Promise.resolve(projectDetailData());
        },
      });
      assertEqual(invalidCalls, 0);
      const invalidPanel = invalidContainer.childNodes.find((node) => node.nodeType === 1);
      assertEqual(invalidPanel.getAttribute("data-state"), "error");
      assertEqual(invalidPanel.getAttribute("data-error-code"), "invalid_project_id");
      assertTrue(invalidHandle.unmount);

      const container = createContainer(doc);
      const first = deferred();
      let calls = 0;
      let respond = () => first.promise;
      const mountPromise = project.mount(container, {
        document: doc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: (path) => {
          calls += 1;
          assertEqual(path, "/api/projects/proj-alpha");
          return respond();
        },
      });
      const loadingPanel = container.childNodes.find((node) => node.nodeType === 1);
      assertEqual(loadingPanel.getAttribute("data-state"), "loading");
      first.resolve(projectDetailData());
      const handle = await mountPromise;
      assertIncludes(textOf(container), "Project overview");
      assertIncludes(textOf(container), "B-001");

      const viewLink = findAll(container, (el) => el.getAttribute("data-view") === "health")[0];
      assertTrue(Boolean(viewLink));
      viewLink.focus();
      assertEqual(doc.activeElement, viewLink);

      const second = deferred();
      respond = () => second.promise;
      const refreshPromise = handle.refresh({ revision: REV_B });
      // Focus is preserved while the previous model remains rendered.
      assertEqual(doc.activeElement.getAttribute("data-view"), "health");
      second.resolve(projectDetailData({ idea: "Updated project idea.", blockers: [] }));
      await refreshPromise;
      assertIncludes(textOf(container), "Updated project idea.");
      assertIncludes(textOf(container), "No blockers recorded.");
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "project:view:health")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      // Error refresh keeps previous content and shows an accessible notice.
      respond = () => Promise.reject({ code: "engine_degraded", message: "Refresh error /home/secret ses_CANARY1", status: 503 });
      await handle.refresh({ revision: REV_A });
      assertIncludes(textOf(container), "Updated project idea.");
      assertIncludes(textOf(container), "Project refresh degraded");
      assertFalse(containsText(container, "/home/secret"));
      assertFalse(containsText(container, "ses_CANARY1"));

      // Initial error renders structured error/degraded panel with a working retry.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      const errorMount = await project.mount(errorContainer, {
        document: errorDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({ code: "engine_timeout", message: "timed out", status: 503 });
          }
          return Promise.resolve(projectDetailData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      const retryButton = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "retry")[0];
      assertTrue(Boolean(retryButton));
      retryButton.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Project overview");
      assertTrue(Boolean(errorMount.unmount));
    },
  },
  {
    name: "health: view-model transforms validation, consistency, freshness rows and engine metadata",
    async fn() {
      const model = health.buildHealthViewModel(healthData(), { projectId: "proj-alpha", now: NOW });
      assertEqual(model.kind, "health");
      assertEqual(model.malformed, false);
      assertEqual(model.projectId, "proj-alpha");
      assertEqual(model.validId, true);
      assertEqual(model.degraded, true);
      assertEqual(model.status, "DEGRADED");
      assertIncludes(model.degradedMessage, "validation reported errors");
      assertEqual(model.validation.ok, false);
      assertEqual(model.validation.errorCount, 1);
      assertEqual(model.validation.warningCount, 1);
      assertEqual(model.validation.errors.length, 1);
      assertIncludes(model.validation.errors[0], "missing task dependency target T-999");
      assertIncludes(model.validation.warnings[0], "derived docs may lag");
      assertEqual(model.modelLock.modelId, "provider/model#default");
      assertEqual(model.modelLock.version, "1");
      assertEqual(model.modelLock.migrations, 0);
      assertEqual(model.modelConsistency.overall, "CONFIGURATION_VERIFIED");
      assertEqual(model.modelConsistency.label, "Configuration verified");
      assertEqual(model.modelConsistency.tone, "verified");
      assertEqual(model.modelConsistency.pass, true);
      assertEqual(model.modelConsistency.configuredAgents, 29);
      assertEqual(model.modelConsistency.verificationLevels.length, 3);
      assertIncludes(model.modelConsistency.verifiedLimitation, "not provider-side attestation");
      assertEqual(model.modelConsistency.limitations.length, 2);
      assertEqual(model.openBlockers.count, 1);
      assertEqual(model.openBlockers.items.length, 1);
      assertEqual(model.pendingApprovals.count, 1);
      assertEqual(model.openBlockingFindings.count, 1);
      assertEqual(model.openBlockingFindings.items[0].severity, "Mid");
      assertEqual(model.freshness.rows.length, 9);
      assertEqual(model.freshness.totalTasks, 5);
      assertEqual(model.freshness.activeTtl, "120");
      assertEqual(model.freshness.staleTtl, "600");
      const activeRow = model.freshness.rows.find((row) => row.state === "ACTIVE");
      assertEqual(activeRow.count, 1);
      assertIncludes(activeRow.reason, "Fresh evidence within the active time window");
      assertIncludes(activeRow.evidenceLabel, "Summary evaluated at: 2026-12-30 12:04:30 UTC (30 seconds ago)");
      assertFalse(activeRow.evidenceLabel.includes("Last evidence:"));
      assertIncludes(activeRow.ariaLabel, "Freshness ACTIVE");
      assertIncludes(activeRow.ariaLabel, "Reason:");
      assertIncludes(activeRow.ariaLabel, "Summary evaluated at:");
      assertIncludes(activeRow.ariaLabel, "not proven process liveness");
      assertIncludes(activeRow.limitation, "not proven process liveness");
      assertEqual(activeRow.timestampIsSummary, true);
      assertIncludes(model.freshness.note, "evaluated_at");
      const zeroRow = model.freshness.rows.find((row) => row.state === "UNKNOWN");
      assertEqual(zeroRow.count, 0);
      assertEqual(zeroRow.evidenceLabel, "No evidence timestamp");
      assertFalse(zeroRow.evidenceLabel.includes("Summary evaluated at"));
      assertEqual(zeroRow.timestampIsSummary, false);
      assertEqual(zeroRow.sourceTimestamp, null);
      assertEqual(model.nextActions.length, 1);
      assertIncludes(model.engine.revision, "sha256:");
      assertEqual(model.engine.fingerprint, "f".repeat(64));
      assertEqual(model.engine.refreshing, false);
      assertEqual(model.engine.cacheStatus, "hit");
      assertEqual(model.retryLabel, "Refetch health");
      assertEqual(model.retryRole, "refetch");
      assertTrue(model.limitations.some((item) => item.includes("not provider-side attestation")));
      assertTrue(model.limitations.some((item) => item.includes("not proven process liveness")));

      const detailed = health.buildHealthViewModel(
        healthData({
          freshness: {
            ...healthData().freshness,
            details: {
              ACTIVE: {
                reason: "fresh_evidence_within_active_ttl",
                evidence_at: "2026-12-30T12:04:55+00:00",
              },
            },
          },
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      const detailedRow = detailed.freshness.rows.find((row) => row.state === "ACTIVE");
      assertEqual(detailedRow.timestampIsSummary, false);
      assertIncludes(detailedRow.evidenceLabel, "Last evidence: 2026-12-30 12:04:55 UTC (5 seconds ago)");
      assertFalse(detailedRow.evidenceLabel.includes("Summary evaluated at"));

      const inconsistent = health.buildHealthViewModel(
        healthData({
          status: "OK",
          degraded: false,
          validation: { ok: true, errors: [], warnings: [], counts: { errors: 0, warnings: 0 } },
          model_consistency: { ...healthData().model_consistency, overall: "CONFIGURATION_INCONSISTENT", pass: false },
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      assertEqual(inconsistent.degraded, true);
      assertEqual(inconsistent.modelConsistency.label, "Configuration inconsistent");
      assertEqual(inconsistent.modelConsistency.tone, "degraded");

      const empty = health.buildHealthViewModel({}, { projectId: "proj-empty", now: NOW });
      assertEqual(empty.openBlockers.items.length, 0);
      assertEqual(empty.pendingApprovals.items.length, 0);
      assertEqual(empty.openBlockingFindings.items.length, 0);
      assertEqual(empty.nextActions.length, 0);
      assertEqual(empty.validation.errors.length, 0);
      assertEqual(empty.freshness.rows.length, 9);
      assertTrue(empty.freshness.rows.every((row) => row.count === 0));
    },
  },
  {
    name: "health: renders validation, dispatch VERIFIED limitation, freshness rows, engine cache and safe refetch",
    async fn() {
      const doc = createFakeDocument();
      const model = health.buildHealthViewModel(healthData(), { projectId: "proj-alpha", now: NOW });
      let refetches = 0;
      const view = health.renderHealthView(doc, model, { now: NOW, onRetry: () => { refetches += 1; } });
      for (const expected of [
        "Project health",
        "proj-alpha",
        "Degraded",
        "Health is degraded: validation reported errors.",
        "Validation errors and warnings",
        "Validation error: missing task dependency target T-999.",
        "Warning: derived docs may lag state.json.",
        "Model consistency",
        "Configuration verified",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "Open blockers",
        "B-001",
        "Pending approvals",
        "AP-001",
        "Open blocking findings",
        "F-001",
        "Freshness summary",
        "Reason: Fresh evidence within the active time window",
        "Summary evaluated at: 2026-12-30 12:04:30 UTC (30 seconds ago)",
        "No evidence timestamp",
        "not proven process liveness",
        "Engine status and cache",
        "sha256:",
        "f".repeat(64),
        "Cached revision",
        "Input fingerprint",
        "Cache status",
        "hit",
        "Refetch health",
        "Next actions",
        "Resolve validation errors before proceeding.",
        "Limitations",
      ]) {
        assertIncludes(textOf(view), expected, `missing rendered health text: ${expected}`);
      }
      const healthFreshnessSection = findByAttr(view, "data-role", "freshness-summary")[0];
      assertTrue(Boolean(healthFreshnessSection));
      const healthFreshnessList = findAll(
        healthFreshnessSection,
        (el) => el.getAttribute("class") === "freshness-summary",
      )[0];
      const healthFreshnessLimitation = findAll(
        healthFreshnessSection,
        (el) => el.getAttribute("data-role") === "freshness-limitation",
      )[0];
      assertTrue(Boolean(healthFreshnessList));
      assertTrue(Boolean(healthFreshnessLimitation));
      assertIncludes(textOf(healthFreshnessLimitation), "not proven process liveness");
      const healthChildren = healthFreshnessSection.childNodes;
      const healthListIndex = healthChildren.indexOf(healthFreshnessList);
      assertTrue(healthListIndex >= 0);
      assertEqual(
        healthChildren[healthListIndex + 1],
        healthFreshnessLimitation,
        "limitation must be adjacent to freshness rows",
      );
      const healthZeroRow = findAll(
        healthFreshnessSection,
        (el) => el.getAttribute("data-freshness-state") === "UNKNOWN",
      )[0];
      assertTrue(Boolean(healthZeroRow));
      assertIncludes(textOf(healthZeroRow), "No evidence timestamp");
      assertFalse(textOf(healthZeroRow).includes("Summary evaluated at"));
      const healthActiveRow = findAll(
        healthFreshnessSection,
        (el) => el.getAttribute("data-freshness-state") === "ACTIVE",
      )[0];
      assertTrue(Boolean(healthActiveRow));
      assertIncludes(textOf(healthActiveRow), "Summary evaluated at:");
      assertFalse(textOf(healthActiveRow).includes("Last evidence:"));

      const engine = findByAttr(view, "data-role", "engine-status")[0];
      assertEqual(engine.getAttribute("data-refreshing"), "false");
      const refetchButtons = findAll(view, (el) => el.tagName.toLowerCase() === "button");
      assertEqual(refetchButtons.length, 1);
      assertEqual(refetchButtons[0].getAttribute("type"), "button");
      assertEqual(refetchButtons[0].getAttribute("data-role"), "refetch");
      assertEqual(refetchButtons[0].textContent, "Refetch health");
      refetchButtons[0].click();
      assertEqual(refetches, 1);
      assertSafeTree(view);

      const refreshingView = health.renderHealthView(doc, model, { now: NOW, refreshing: true });
      assertIncludes(textOf(refreshingView), "Refreshing");
      assertIncludes(textOf(refreshingView), "Refreshing health data from the read-only API...");
      const refreshingIndicator = findByAttr(refreshingView, "data-role", "refreshing-indicator");
      assertTrue(refreshingIndicator.length === 1);
      assertEqual(findByAttr(refreshingView, "data-role", "engine-status")[0].getAttribute("data-refreshing"), "true");

      const loading = health.renderHealthLoading(doc, "proj-alpha");
      assertEqual(loading.getAttribute("data-state"), "loading");

      let retries = 0;
      const errorPanel = health.renderHealthError(
        doc,
        { code: "engine_timeout", message: "Timeout error /home/secret ses_CANARY777", status: 503 },
        { projectId: "proj-alpha", onRetry: () => { retries += 1; } },
      );
      assertEqual(errorPanel.getAttribute("data-state"), "degraded");
      assertFalse(containsText(errorPanel, "/home/secret"));
      assertFalse(containsText(errorPanel, "ses_CANARY777"));
      const retryButton = findAll(errorPanel, (el) => el.tagName.toLowerCase() === "button")[0];
      assertEqual(retryButton.getAttribute("data-role"), "refetch");
      retryButton.click();
      assertEqual(retries, 1);
      assertSafeTree(errorPanel);
    },
  },
  {
    name: "health: mount handles loading, degraded error, refresh indicator, refetch update and focus",
    async fn() {
      const doc = createFakeDocument();
      const invalidContainer = createContainer(doc);
      let invalidCalls = 0;
      const invalidHandle = await health.mount(invalidContainer, {
        document: doc,
        projectId: "secrets.yaml",
        apiGet: () => {
          invalidCalls += 1;
          return Promise.resolve(healthData());
        },
      });
      assertEqual(invalidCalls, 0);
      assertEqual(invalidContainer.childNodes[0].getAttribute("data-error-code"), "invalid_project_id");
      assertTrue(Boolean(invalidHandle.unmount));

      const container = createContainer(doc);
      const first = deferred();
      let calls = 0;
      let respond = () => first.promise;
      const mountPromise = health.mount(container, {
        document: doc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: (path) => {
          calls += 1;
          assertEqual(path, "/api/projects/proj-alpha/health");
          return respond();
        },
      });
      assertEqual(container.childNodes[0].getAttribute("data-state"), "loading");
      first.resolve(healthData());
      const handle = await mountPromise;
      assertIncludes(textOf(container), "Project health");
      assertIncludes(textOf(container), "Validation error: missing task dependency target T-999.");

      const second = deferred();
      respond = () => second.promise;
      const refetchButton = findAll(container, (el) => el.getAttribute("data-role") === "refetch" && el.tagName.toLowerCase() === "button")[0];
      assertTrue(Boolean(refetchButton));
      refetchButton.focus();
      assertEqual(doc.activeElement, refetchButton);
      refetchButton.click();
      // While the refetch is pending the refreshing indicator is rendered.
      assertIncludes(textOf(container), "Refreshing health data from the read-only API...");
      assertEqual(findByAttr(container, "data-role", "engine-status")[0].getAttribute("data-refreshing"), "true");
      const updated = healthData({
        status: "OK",
        degraded: false,
        validation: { ok: true, errors: [], warnings: [], counts: { errors: 0, warnings: 0 } },
        freshness: {
          ...healthData().freshness,
          counts: fullFreshnessCounts({ ACTIVE: 2, WAITING: 1, COMPLETED: 2 }),
        },
        engine: { ...healthData().engine, revision: REV_B, fingerprint: "e".repeat(64), refreshing: false },
      });
      second.resolve(updated);
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(calls, 2);
      assertIncludes(textOf(container), "Validation passed");
      assertIncludes(textOf(container), "No validation errors.");
      assertIncludes(textOf(container), "e".repeat(64));
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "health:refetch")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      // Error panel retry works and refreshes data.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      const errorMount = await health.mount(errorContainer, {
        document: errorDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({ code: "engine_timeout", message: "Engine timed out /home/secret ses_CANARY55", status: 503 });
          }
          return Promise.resolve(healthData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      assertIncludes(textOf(errorContainer), "Health unavailable (degraded)");
      assertFalse(containsText(errorContainer, "/home/secret"));
      assertFalse(containsText(errorContainer, "ses_CANARY55"));
      const retry = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "refetch")[0];
      assertTrue(Boolean(retry));
      retry.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Project health");
      assertTrue(Boolean(errorMount.unmount));
    },
  },
  {
    name: "views-a: malicious titles, ideas and field values stay inert text with no injection",
    async fn() {
      const payload = '<script>alert(1)</script><img src=x onerror=alert(2)>';
      const payload2 = '"><svg onload=alert(3)><iframe src="javascript:alert(4)"></iframe>';
      const doc = createFakeDocument();
      const maliciousList = {
        projects: [
          {
            ...projectListData().projects[0],
            title: payload,
            idea_summary: payload2,
            project_id: "proj-unsafe",
            readiness: {
              ...projectListData().projects[0].readiness,
              freshness_counts: fullFreshnessCounts({ ACTIVE: 1 }),
            },
          },
        ],
        count: 1,
        empty: false,
        lightweight_note: payload,
      };
      const listModel = projects.buildProjectsViewModel(maliciousList, { now: NOW });
      const listView = projects.renderProjectsView(doc, listModel, { now: NOW });
      assertTrue(containsText(listView, "<script>"));
      assertFalse(findAll(listView, (el) => ["script", "img", "svg", "iframe"].includes(String(el.tagName).toLowerCase())).length > 0);
      assertSafeTree(listView);

      const maliciousDetail = projectDetailData({
        idea: payload2,
        blockers: [
          {
            id: "B-XSS",
            type: "xss",
            description: payload,
            status: "OPEN",
            created_at: EVALUATED_AT,
            resolution: null,
            resolved_at: null,
          },
        ],
        approvals: [
          {
            id: "AP-XSS",
            action: payload2,
            details: payload,
            status: "REQUESTED",
            requested_at: EVALUATED_AT,
            granted_by: payload,
            new_model: payload2,
            decided_at: null,
          },
        ],
        decisions: [
          { id: "ADR-XSS", title: payload, status: "ACCEPTED", file: payload2 },
        ],
        failures: {
          count: 1,
          items: [
            { id: "FAIL-XSS", task_id: "T-X", type: payload2, reason: payload, attempt: 1, at: EVALUATED_AT },
          ],
        },
        next_actions: [payload, payload2],
        model_lock: { ...projectDetailData().model_lock, model_id: payload },
      });
      const detailModel = project.buildProjectViewModel(maliciousDetail, { projectId: "proj-unsafe", now: NOW });
      const detailView = project.renderProjectView(doc, detailModel, { now: NOW });
      assertFalse(findAll(detailView, (el) => ["script", "img", "svg", "iframe"].includes(String(el.tagName).toLowerCase())).length > 0);
      assertSafeTree(detailView);

      const maliciousHealth = healthData({
        validation: {
          ok: false,
          errors: [payload],
          warnings: [payload2],
          counts: { errors: 1, warnings: 1 },
        },
        model_consistency: {
          ...healthData().model_consistency,
          runtime_evidence_source: payload,
          latest_mismatch: payload2,
        },
        next_actions: [payload],
        limitations: [payload2],
        engine: {
          ...healthData().engine,
          fingerprint: payload,
        },
      });
      const healthModel = health.buildHealthViewModel(maliciousHealth, { projectId: "proj-unsafe", now: NOW });
      const healthView = health.renderHealthView(doc, healthModel, { now: NOW });
      assertFalse(findAll(healthView, (el) => ["script", "img", "svg", "iframe"].includes(String(el.tagName).toLowerCase())).length > 0);
      assertSafeTree(healthView);
      // No attribute may contain a raw event handler or unsafe URL.
      for (const el of walkElements(healthView)) {
        for (const [name, value] of el._attrs.entries()) {
          assertFalse(/^on/i.test(name), `event handler attribute ${name}`);
          if (name === "href") {
            assertFalse(/javascript:|data:|vbscript:/i.test(value), "unsafe href");
          }
          assertFalse(/<script/i.test(value), "raw markup in attribute");
        }
      }
    },
  },
  {
    name: "views-a: only safe retry/refetch controls exist with no mutation controls or external links",
    async fn() {
      const doc = createFakeDocument();
      const panels = [
        projects.renderProjectsError(doc, { code: "engine_degraded", message: "degraded", status: 503 }, { onRetry: () => {} }),
        project.renderProjectError(doc, { code: "engine_degraded", message: "degraded", status: 503 }, { projectId: "proj-alpha", onRetry: () => {} }),
        health.renderHealthError(doc, { code: "engine_degraded", message: "degraded", status: 503 }, { projectId: "proj-alpha", onRetry: () => {} }),
      ];
      for (const panel of panels) {
        assertSafeTree(panel);
        const buttons = findAll(panel, (el) => String(el.tagName).toLowerCase() === "button");
        assertEqual(buttons.length, 1);
        assertEqual(buttons[0].getAttribute("type"), "button");
        assertTrue(["retry", "refetch"].includes(buttons[0].getAttribute("data-role")));
        assertEqual(findAll(panel, (el) => ["form", "input", "select", "textarea", "submit"].includes(String(el.tagName).toLowerCase())).length, 0);
        assertFalse(/\b(?:Approve|Delete|Submit|Abort|Replan|Start|Stop)\b/.test(textOf(panel)));
      }

      assertThrows(
        () => project.projectDetailApiPath("../evil"),
        (error) => error && error.code === "invalid_project_id",
      );
      assertThrows(
        () => health.projectHealthApiPath("secrets.yaml"),
        (error) => error && error.code === "invalid_project_id",
      );
      assertEqual(project.projectDetailApiPath("proj-alpha"), "/api/projects/proj-alpha");
      assertEqual(health.projectHealthApiPath("proj-alpha"), "/api/projects/proj-alpha/health");
    },
  },
];
