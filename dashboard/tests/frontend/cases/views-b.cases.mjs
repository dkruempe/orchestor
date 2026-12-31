/**
 * Shared Phase 2 views-b frontend cases (model lock, agents, delegations).
 *
 * Environment-neutral: uses only testkit assertions, pure modules, injected
 * DOM/API fakes and read-only static asset reads. No network, storage or
 * repository writes occur.
 */
import {
  assertEqual,
  assertFalse,
  assertIncludes,
  assertTrue,
} from "../testkit.mjs";
import * as app from "../../../static/js/app.mjs";
import * as stylesCore from "../../../static/js/styles.mjs";
import * as formatCore from "../../../static/js/format.mjs";
import * as modelLock from "../../../static/js/views/model-lock.mjs";
import * as agents from "../../../static/js/views/agents.mjs";
import * as delegations from "../../../static/js/views/delegations.mjs";

const NOW = "2026-12-30T12:05:00+00:00";
const EVALUATED_AT = "2026-12-30T12:04:30+00:00";
const REV_A = `sha256:${"a".repeat(64)}`;
const REV_B = `sha256:${"b".repeat(64)}`;
const PLUGIN_SHA = "b".repeat(64);
const THRESHOLDS = { active_ttl_seconds: 120, stale_ttl_seconds: 600 };

function modelLockData(overrides = {}) {
  return {
    project_id: "proj-alpha",
    status: "OK",
    degraded: false,
    degraded_reason: null,
    model_id: "provider/model#default",
    provider_id: "provider",
    model: "model",
    variant: "default",
    version: 1,
    source: "opencode-session-api",
    created_at: "2026-12-30T11:59:00+00:00",
    plugin_sha256: PLUGIN_SHA,
    runtime_enforcement: "local_plugin",
    migrations: [
      {
        version: 2,
        from_model_id: "provider/model#default",
        to_model_id: "provider/model2#default",
        approval_id: "AP-001",
        authorized_by: "human-approver",
        reason: "Scheduled model migration.",
        at: "2026-12-30T12:10:00+00:00",
        adr_id: "ADR-001",
        adr_file: "DECISIONS/ADR-001-model-migration.md",
      },
    ],
    consistency: {
      overall: "CONFIGURATION_VERIFIED",
      pass: true,
      configured_agents: 29,
      consistent_agents: 29,
      delegation_checks: 2,
      verified_delegations: 1,
      configuration_verified_delegations: 1,
      runtime_observations: 1,
      runtime_verified_tasks: 1,
      tasks_with_sessions: 2,
      runtime_verified_reviews: 1,
      reviews_with_sessions: 1,
      tasks_without_sessions: 1,
      runtime_coverage: "PARTIAL",
      mismatches: 0,
      historical_violations: 1,
      historical_mismatch_observations: 1,
      runtime_status: "AVAILABLE",
      runtime_evidence_source: "opencode experimental.model.resolve plugin hook (dispatch-level)",
      latest_mismatch: null,
      verification_levels: {
        configuration:
          "fails on role/fallback model config, agent model pins, plugin hash drift, opencode.json mismatch",
        delegation: "parent/child session-API resolved model checks (CONFIGURATION_VERIFIED); mismatch blocks",
        runtime: "matching plugin model-resolve observation required for tasks with session_id (VERIFIED)",
      },
      limitations: [
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "tasks without session_id (scripted harness) are CONFIGURATION_VERIFIED only.",
      ],
    },
    violations: {
      open: [
        {
          id: "MV-001",
          at: "2026-12-30T12:20:00+00:00",
          lock_version: 1,
          expected_model_id: "provider/model#default",
          actual_model_id: "provider/other#default",
          agent: "backend-engineer",
          task_id: "T-002",
          stage: "EXECUTING",
          delegation_depth: 1,
          kind: "delegation",
          reason: "Delegation resolved a different model.",
          status: "OPEN",
          remediation: "Regenerate the child session and retry the delegation.",
          session: "ses_<redacted>",
          resolution: null,
          evidence: null,
          resolved_at: null,
        },
      ],
      historical: [
        {
          id: "MV-002",
          at: "2026-12-30T11:20:00+00:00",
          lock_version: 1,
          expected_model_id: "provider/model#default",
          actual_model_id: "provider/other#default",
          agent: "testing-reviewer",
          task_id: null,
          stage: "REVIEWING",
          delegation_depth: 2,
          kind: "runtime",
          reason: "Historical runtime observation mismatch.",
          status: "RESOLVED",
          remediation: "Session re-dispatched on the locked model.",
          session: "<redacted-session>",
          resolution: "Resolved after human review.",
          evidence: "EVIDENCE-001",
          resolved_at: "2026-12-30T11:30:00+00:00",
        },
      ],
      open_count: 1,
      historical_count: 1,
    },
    delegation_checks: [],
    limitations: [
      "VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
      "Runtime coverage reflects plugin observations and session verification; review coverage is separate from task coverage.",
      "Tasks without a recorded session_id are CONFIGURATION_VERIFIED only.",
    ],
    ...overrides,
  };
}

function taskUsage(overrides = {}) {
  return {
    task_id: "T-001",
    title: "Inspect the model lock",
    wave: "W1",
    status: "IN_PROGRESS",
    freshness: {
      state: "ACTIVE",
      reason: "fresh_evidence_within_active_ttl",
      evidence_at: EVALUATED_AT,
      thresholds: THRESHOLDS,
    },
    agent_profile: "backend-engineer",
    assigned_agent: "backend-engineer",
    assignment_override: null,
    model_verification: "CONFIGURATION_VERIFIED",
    attempts: 1,
    ...overrides,
  };
}

function agentsData(overrides = {}) {
  const ids = ["autonomous-orchestrator", "backend-engineer", "zero-usage-agent"];
  for (let index = 4; index <= 29; index += 1) {
    ids.push(`catalog-agent-${String(index).padStart(2, "0")}`);
  }
  const emptyUsage = () => ({
    profile_tasks: [],
    assigned_tasks: [],
    assignment_overrides: [],
    reviews: [],
    planner_roles: [],
    delegation_checks: [],
    runtime_observations: [],
    verification_levels: {
      CONFIGURATION_VERIFIED: 0,
      VERIFIED: 0,
      UNVERIFIED: 0,
      MISMATCH: 0,
    },
    activity_count: 0,
  });
  const agentsList = ids.map((id) => ({
    id,
    kind: id === "autonomous-orchestrator" ? "primary" : "subagent",
    role: id === "autonomous-orchestrator" ? "Central lifecycle owner" : null,
    specialty: id === "backend-engineer" ? "backend" : null,
    dimension: null,
    allowed_delegates: [],
    usage: emptyUsage(),
  }));
  agentsList[0].allowed_delegates = [
    "backend-engineer",
    "frontend-engineer",
    "test-engineer",
  ];
  agentsList[1] = {
    id: "backend-engineer",
    kind: "subagent",
    role: null,
    specialty: "backend",
    dimension: null,
    allowed_delegates: ["test-engineer", "database-engineer"],
    usage: {
      profile_tasks: [
        taskUsage({
          title: "Task with a ses_CANARY_TITLE_1 in the title",
          status: "IN_PROGRESS",
          freshness: {
            state: "ACTIVE",
            reason: "fresh_evidence_within_active_ttl",
            evidence_at: EVALUATED_AT,
            thresholds: THRESHOLDS,
          },
          assigned_agent: "frontend-engineer",
          assignment_override: {
            from: "backend-engineer",
            to: "frontend-engineer",
            reason: "Profile override ses_CANARY_REASON_1",
          },
          model_verification: "CONFIGURATION_VERIFIED",
          attempts: 1,
        }),
        taskUsage({
          task_id: "T-002",
          title: "Pending task",
          status: "PENDING",
          freshness: {
            state: "WAITING",
            reason: "pending_task",
            evidence_at: null,
            thresholds: THRESHOLDS,
          },
          agent_profile: "backend-engineer",
          assigned_agent: "backend-engineer",
          model_verification: "UNVERIFIED",
          attempts: 0,
        }),
        taskUsage({
          task_id: "T-003",
          title: "Verified completed task",
          status: "COMPLETED",
          freshness: {
            state: "COMPLETED",
            reason: "task_completed_no_pending_gate",
            evidence_at: "2026-12-30T12:03:00+00:00",
            thresholds: THRESHOLDS,
          },
          agent_profile: "backend-engineer",
          assigned_agent: "backend-engineer",
          model_verification: "VERIFIED",
          attempts: 2,
        }),
      ],
      assigned_tasks: [
        taskUsage({
          title: "Task with a ses_CANARY_TITLE_1 in the title",
          status: "IN_PROGRESS",
          freshness: {
            state: "ACTIVE",
            reason: "fresh_evidence_within_active_ttl",
            evidence_at: EVALUATED_AT,
            thresholds: THRESHOLDS,
          },
          assigned_agent: "frontend-engineer",
          assignment_override: {
            from: "backend-engineer",
            to: "frontend-engineer",
            reason: "Profile override ses_CANARY_REASON_1",
          },
          model_verification: "CONFIGURATION_VERIFIED",
          attempts: 1,
        }),
      ],
      assignment_overrides: [
        {
          task_id: "T-001",
          agent_profile: "backend-engineer",
          assigned_agent: "frontend-engineer",
          reason: "Profile override ses_CANARY_REASON_1",
        },
      ],
      reviews: [
        {
          review_id: "RV-001",
          phase: "execution",
          wave: "W1",
          dimension: "code",
          verdict: "PASS",
          plan_version: 1,
          round: 1,
          wave_generation: 1,
        },
      ],
      planner_roles: [{ role: "planner", plan_version: 1 }],
      delegation_checks: [
        {
          id: "MD-001",
          at: "2026-12-30T12:00:00+00:00",
          stage: "pre-delegation",
          agent: "backend-engineer",
          task_id: "T-001",
          review_id: null,
          delegation_depth: 1,
          parent_session: "ses_CANARY_AGENT_PARENT_12345",
          child_session: "opaque-child-agent-42",
          parent_model_id: "provider/model#default",
          configured_model_id: "provider/model#default",
          resolved_model_id: null,
          runtime_model_id: null,
          verification_level: "VERIFIED",
          result: "MATCH",
          source: "configuration-inheritance+plugin-enforced",
          lock_version: 1,
          verified_at: "2026-12-30T12:00:05+00:00",
        },
      ],
      runtime_observations: [
        {
          id: "OBS-001",
          kind: "task_dispatch",
          matched: true,
          lock_version: 1,
          task_id: "T-001",
          observed_at: "2026-12-30T12:00:10+00:00",
        },
      ],
      verification_levels: {
        CONFIGURATION_VERIFIED: 1,
        VERIFIED: 1,
        UNVERIFIED: 0,
        MISMATCH: 0,
      },
      activity_count: 3,
    },
  };
  return {
    project_id: "proj-alpha",
    catalog: {
      schema_version: "1.0",
      primary: "autonomous-orchestrator",
      agent_count: 29,
    },
    agent_count: 29,
    agents: agentsList,
    ...overrides,
  };
}

function delegationsData(overrides = {}) {
  return {
    project_id: "proj-alpha",
    delegations: [
      {
        id: "MD-001",
        at: "2026-12-30T12:00:00+00:00",
        stage: "pre-delegation",
        agent: "backend-engineer",
        task_id: "T-001",
        review_id: null,
        delegation_depth: 1,
        parent_session: "ses_CANARY_DELEG_PARENT_111",
        child_session: "opaque-child-222",
        parent_model_id: "provider/model#default",
        configured_model_id: "provider/model#default",
        resolved_model_id: "provider/model#default",
        runtime_model_id: null,
        verification_level: "VERIFIED",
        result: "MATCH",
        source: "configuration-inheritance+plugin-enforced",
        lock_version: 1,
        verified_at: "2026-12-30T12:00:05+00:00",
      },
      {
        id: "MD-002",
        at: "2026-12-30T12:01:00+00:00",
        stage: "post-review /home/secret/reviewer .opencode/plugins/.runtime-token",
        agent: "testing-reviewer",
        task_id: null,
        review_id: "RV-001",
        delegation_depth: 2,
        parent_session: "ses_CANARY_DELEG_PARENT_111",
        child_session: "ses_CANARY_DELEG_CHILD_333",
        parent_model_id: "provider/model#default",
        configured_model_id: "provider/other#default",
        resolved_model_id: null,
        runtime_model_id: null,
        verification_level: "CONFIGURATION_VERIFIED",
        result: "MISMATCH",
        source: "configuration-inheritance",
        lock_version: 1,
        verified_at: null,
      },
    ],
    tree: [
      {
        session: "ses_CANARY_DELEG_PARENT_111",
        delegation_depth: 1,
        first_seen_at: "2026-12-30T12:00:00+00:00",
        check_ids: ["MD-001"],
        children: [
          {
            session: "opaque-child-222",
            delegation_depth: 2,
            first_seen_at: "2026-12-30T12:00:05+00:00",
            check_ids: ["MD-001", "MD-002"],
            children: [
              {
                session: "ses_CANARY_DELEG_CHILD_333",
                delegation_depth: 3,
                first_seen_at: "2026-12-30T12:01:00+00:00",
                check_ids: ["MD-002"],
                children: [],
              },
            ],
          },
        ],
      },
    ],
    count: 2,
    authoritative_source: "state.json project.model_lock.delegation_checks",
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

function expandAgentDisclosure(doc, view, agentId) {
  const detail = findByAttr(view, "data-role", "agent-detail").find(
    (el) => el.getAttribute("data-agent-id") === agentId,
  );
  assertTrue(Boolean(detail), `missing agent detail for ${agentId}`);
  const disclosure = findAll(
    detail,
    (el) =>
      el.tagName.toLowerCase() === "details" &&
      el.getAttribute("data-role") === "agent-disclosure",
  )[0];
  assertTrue(Boolean(disclosure), `missing disclosure for ${agentId}`);
  const summary = findAll(disclosure, (el) => el.tagName.toLowerCase() === "summary")[0];
  assertTrue(Boolean(summary), `missing summary for ${agentId}`);
  assertEqual(disclosure.getAttribute("data-rendered"), "false");
  summary.focus();
  assertEqual(doc.activeElement, summary, "native summary must receive focus");
  disclosure.setAttribute("open", "");
  disclosure.dispatch("toggle");
  const body = findAll(
    disclosure,
    (el) => el.getAttribute("data-role") === "agent-detail-body",
  )[0];
  assertTrue(Boolean(body), `missing disclosure body for ${agentId}`);
  assertEqual(body.getAttribute("data-rendered"), "true");
  return { detail, disclosure, summary, body };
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

function attrsText(root) {
  return walkElements(root)
    .flatMap((el) => Array.from(el._attrs.values()))
    .join(" ");
}

function allTextAndAttrs(root) {
  return `${textOf(root)} ${attrsText(root)}`;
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

function assertSafeTree(root) {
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
      assertFalse(attrName === "style", `unexpected inline style attribute ${attrName}`);
      assertFalse(
        attrName === "formaction" || attrName === "action" || attrName === "method",
        `unexpected action attribute ${attrName}`,
      );
    }
    if (tag === "a") {
      const href = el.getAttribute("href");
      assertTrue(
        typeof href === "string" && (href === "#/projects" || href.startsWith("#/projects/")),
        `unexpected link href ${href}`,
      );
      assertFalse(/javascript:|data:|vbscript:/i.test(href || ""), "dangerous link scheme");
    }
  }
  for (const button of elements.filter((el) => String(el.tagName).toLowerCase() === "button")) {
    assertEqual(button.getAttribute("type"), "button", "read-only action must be type=button");
    const role = button.getAttribute("data-role");
    assertTrue(role === "retry" || role === "refetch", `unexpected control role ${role}`);
  }
  for (const el of elements) {
    const tag = String(el.tagName || "").toLowerCase();
    assertFalse(
      tag === "form" || tag === "input" || tag === "select" || tag === "textarea",
      "no mutation/form controls may exist",
    );
  }
}

function assertUniqueIds(root) {
  const ids = [];
  for (const el of walkElements(root)) {
    const id = el.getAttribute("id");
    if (id) {
      ids.push(id);
    }
  }
  assertEqual(new Set(ids).size, ids.length, "element ids must be unique");
}

function assertSectionLabelsResolve(root) {
  const ids = new Set(
    walkElements(root)
      .map((el) => el.getAttribute("id"))
      .filter((id) => typeof id === "string" && id),
  );
  for (const el of walkElements(root)) {
    const labelledBy = el.getAttribute("aria-labelledby");
    if (labelledBy) {
      for (const token of labelledBy.split(/\s+/).filter(Boolean)) {
        assertTrue(ids.has(token), `aria-labelledby references missing id ${token}`);
      }
    }
  }
}

export const cases = [
  {
    name: "views-b: exports stylesheet loader and CSS is scoped, accessible and external-free",
    async fn() {
      for (const mod of [modelLock, agents, delegations]) {
        assertEqual(mod.VIEW_STYLESHEET, "/static/css/views-b.css");
        assertEqual(mod.VIEW_MODULE_STYLESHEET, "/static/css/views-b.css");
        assertTrue(mod.styles.includes("/static/css/views-b.css"));
      }
      assertTrue(stylesCore.isSafeStylesheetPath("/static/css/views-b.css"));
      for (const view of ["model-lock", "agents", "delegations"]) {
        assertTrue(app.resolveViewStylesheets(view).includes("/static/css/views-b.css"));
      }

      const doc = createFakeDocument();
      const calls = [];
      await modelLock.ensureViewsBStylesheet(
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
      assertEqual(calls[0].href, "/static/css/views-b.css");
      assertEqual(calls[0].doc, doc);

      const css = await loadStaticText("css/views-b.css");
      for (const needle of [
        ".views-b",
        ".vb-section",
        ".vb-table-wrap",
        ".vb-table",
        ".vb-freshness",
        ".vb-degraded",
        ".vb-tree",
        ".vb-tree-children",
        ".vb-tree-node",
        ".vb-action",
        ".vb-inline-limitation",
        ":focus-visible",
        "prefers-reduced-motion: reduce",
        "@media (max-width: 320px)",
        "overflow-wrap: anywhere",
        "min-width: 0",
        "overflow-x: auto",
      ]) {
        assertIncludes(css, needle, `views-b.css missing ${needle}`);
      }
      assertFalse(/@import\b/i.test(css), "no CSS imports");
      assertFalse(/@font-face\b/i.test(css), "no external fonts");
      assertFalse(/url\s*\(/i.test(css), "no CSS url() resources");
      assertFalse(/https?:\/\//i.test(css), "no external CSS URLs");
      assertFalse(/:root\s*\{/i.test(css), "views-b.css must not override base tokens");
      assertFalse(
        /\b(?:form|button|input|select|textarea)\b/i.test(css),
        "no form/control element selectors in CSS",
      );
      assertFalse(/expression\s*\(|javascript:/i.test(css), "no CSS script/expression vectors");

      for (const rel of [
        "js/views/model-lock.mjs",
        "js/views/agents.mjs",
        "js/views/delegations.mjs",
      ]) {
        const text = await loadStaticText(rel);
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
          /createElement\(\s*["'](?:form|input|select|textarea|script|style|iframe|img|svg)["']/i.test(
            text,
          ),
          `${rel} must not create unsafe or mutation elements`,
        );
        assertFalse(/["'](?:POST|PUT|PATCH|DELETE)["']/.test(text), `${rel} must not contain mutating HTTP methods`);
        assertTrue(text.includes("styles.mjs"), `${rel} must import the styles.mjs loader`);
        assertTrue(text.includes('"/static/css/views-b.css"'), `${rel} must declare views-b.css`);
      }
      for (const rel of ["js/views/agents.mjs", "js/views/delegations.mjs"]) {
        const text = await loadStaticText(rel);
        assertTrue(text.includes("ensureViewsBStylesheet"), `${rel} must load CSS via the styles loader`);
      }
    },
  },
  {
    name: "model-lock: view model maps identity, consistency, coverage, migrations, violations and limitations",
    async fn() {
      const data = modelLockData();
      data.violations.open[0].session = "ses_CANARY_VIOLATION_MODEL_123";
      const model = modelLock.buildModelLockViewModel(data, {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(model.kind, "model-lock");
      assertEqual(model.malformed, false);
      assertEqual(model.projectId, "proj-alpha");
      assertEqual(model.validId, true);
      assertEqual(model.status, "OK");
      assertEqual(model.degraded, false);
      assertEqual(model.missingLock, false);
      assertEqual(model.lock.modelId, "provider/model#default");
      assertEqual(model.lock.providerId, "provider");
      assertEqual(model.lock.model, "model");
      assertEqual(model.lock.variant, "default");
      assertEqual(model.lock.version, "1");
      assertEqual(model.lock.source, "opencode-session-api");
      assertEqual(model.lock.pluginSha256, PLUGIN_SHA);
      assertEqual(model.lock.runtimeEnforcement, "local_plugin");
      assertIncludes(model.lock.createdAt, "2026-12-30");
      assertEqual(model.consistency.present, true);
      assertEqual(model.consistency.overall, "CONFIGURATION_VERIFIED");
      assertEqual(model.consistency.label, "Configuration verified");
      assertEqual(model.consistency.tone, "verified");
      assertEqual(model.consistency.pass, true);
      assertEqual(model.consistency.passLabel, "Pass");
      assertEqual(model.consistency.configuredAgents, 29);
      assertEqual(model.consistency.consistentAgents, 29);
      assertEqual(model.consistency.delegationChecks, 2);
      assertEqual(model.consistency.runtimeCoverage, "PARTIAL");
      assertEqual(model.consistency.runtimeStatus, "AVAILABLE");
      assertEqual(model.consistency.mismatches, 0);
      assertEqual(model.consistency.latestMismatch, "None");
      assertEqual(model.consistency.verificationLevels.length, 3);
      assertEqual(model.consistency.verificationLevels[0].key, "configuration");
      assertIncludes(model.consistency.verificationLevels[2].value, "VERIFIED");
      assertEqual(model.consistency.limitations.length, 2);
      assertEqual(model.migrations.length, 1);
      assertEqual(model.migrations[0].version, "2");
      assertEqual(model.migrations[0].fromModelId, "provider/model#default");
      assertEqual(model.migrations[0].toModelId, "provider/model2#default");
      assertEqual(model.migrations[0].approvalId, "AP-001");
      assertEqual(model.migrations[0].adrId, "ADR-001");
      assertEqual(model.migrations[0].adrFile, "DECISIONS/ADR-001-model-migration.md");
      assertEqual(model.violations.open.length, 1);
      assertEqual(model.violations.openCount, 1);
      assertEqual(model.violations.historical.length, 1);
      assertEqual(model.violations.historicalCount, 1);
      assertEqual(model.violations.open[0].id, "MV-001");
      assertIncludes(model.violations.open[0].remediation, "Regenerate the child session");
      assertEqual(model.violations.open[0].session, "ses_<redacted>");
      assertEqual(model.violations.historical[0].session, "<redacted-session>");
      assertEqual(model.violations.historical[0].resolution, "Resolved after human review.");
      assertIncludes(model.verifiedLimitation, "not provider-side attestation");
      assertTrue(model.limitations.includes(formatCore.VERIFIED_LIMITATION));
      assertTrue(
        model.limitations.some((item) => item.includes("Runtime coverage reflects")),
      );
      assertFalse(JSON.stringify(model).includes("ses_CANARY"), "raw session ids must not appear in model");
    },
  },
  {
    name: "model-lock: missing lock renders degraded UNKNOWN with limitations and no crash",
    async fn() {
      const missing = {
        project_id: "proj-alpha",
        status: "UNKNOWN",
        degraded: true,
        degraded_reason: "model_lock_missing",
        model_id: null,
        provider_id: null,
        model: null,
        variant: null,
        version: null,
        source: null,
        created_at: null,
        plugin_sha256: null,
        runtime_enforcement: null,
        migrations: [],
        consistency: null,
        violations: { open: [], historical: [], open_count: 0, historical_count: 0 },
        delegation_checks: [],
        limitations: ["Model lock is missing from canonical state."],
      };
      const model = modelLock.buildModelLockViewModel(missing, {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(model.status, "UNKNOWN");
      assertEqual(model.degraded, true);
      assertEqual(model.degradedReason, "model_lock_missing");
      assertEqual(model.missingLock, true);
      assertEqual(model.lock.modelId, "Unavailable");
      assertEqual(model.consistency.present, false);
      assertEqual(model.migrations.length, 0);
      assertEqual(model.violations.open.length, 0);
      assertTrue(
        model.limitations.some((item) => item.includes("Model lock is missing")),
      );
      assertTrue(model.limitations.includes(formatCore.VERIFIED_LIMITATION));

      const doc = createFakeDocument();
      const view = modelLock.renderModelLockView(doc, model, { now: NOW });
      const text = textOf(view);
      assertIncludes(text, "Model lock");
      assertIncludes(text, "Status is UNKNOWN");
      assertIncludes(text, "model_lock_missing");
      assertIncludes(text, "Canonical consistency data is not available");
      assertIncludes(text, "No model migrations recorded.");
      assertIncludes(text, "No open model-lock violations.");
      assertIncludes(text, "No historical model-lock violations.");
      assertIncludes(text, formatCore.VERIFIED_LIMITATION);
      const degraded = findByAttr(view, "data-role", "degraded-indicator");
      assertEqual(degraded.length, 1);
      assertEqual(degraded[0].getAttribute("data-degraded-reason"), "model_lock_missing");
      assertEqual(view.getAttribute("data-state"), "degraded");
      assertEqual(view.getAttribute("data-lock-status"), "UNKNOWN");
      assertSafeTree(view);
      assertUniqueIds(view);
      assertSectionLabelsResolve(view);

      const malformedModel = modelLock.buildModelLockViewModel(null, {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(malformedModel.malformed, true);
      assertEqual(malformedModel.status, "UNKNOWN");
      assertEqual(malformedModel.degraded, true);
      const malformedView = modelLock.renderModelLockView(doc, malformedModel, { now: NOW });
      assertEqual(findByAttr(malformedView, "data-role", "degraded-indicator").length, 1);
      assertSafeTree(malformedView);
    },
  },
  {
    name: "model-lock: renders identity, consistency, coverage, migrations, violations and redacts token/session values",
    async fn() {
      const doc = createFakeDocument();
      const data = modelLockData({
        migrations: [
          {
            version: 2,
            from_model_id: "provider/model#default",
            to_model_id: "provider/model2#default",
            approval_id: "AP-001",
            authorized_by: "human /home/secret/user ses_CANARY_AUTH_1",
            reason: "token=CANARYTOKEN123 .opencode/plugins/.runtime-token ses_CANARY_REASON_2",
            at: "2026-12-30T12:10:00+00:00",
            adr_id: "ADR-001",
            adr_file: "DECISIONS/ADR-001-model-migration.md",
          },
        ],
        plugin_token_sha256: "CANARY_PLUGIN_TOKEN_HASH",
        token_path: ".opencode/plugins/.runtime-token",
        token_value: "CANARY_TOKEN_VALUE",
        token: "CANARY_TOKEN_FIELD",
      });
      data.violations.open[0].session = "ses_CANARY_VIOLATION_7";
      data.violations.open[0].reason = "Mismatch token=CANARYTOKEN456 /home/secret/evidence";
      const model = modelLock.buildModelLockViewModel(data, {
        projectId: "proj-alpha",
        now: NOW,
      });
      const view = modelLock.renderModelLockView(doc, model, { now: NOW });
      const text = textOf(view);
      const combined = allTextAndAttrs(view);
      for (const expected of [
        "Model lock",
        "proj-alpha",
        "Lock identity",
        "provider/model#default",
        "Provider",
        "Variant",
        "default",
        "Lock version",
        "Source",
        "opencode-session-api",
        "Plugin SHA-256 (integrity fingerprint)",
        PLUGIN_SHA,
        "Runtime enforcement",
        "local_plugin",
        "Canonical consistency and coverage",
        "Configuration verified",
        "Consistency summary",
        "Configured agents",
        "Consistent agents",
        "29",
        "Runtime coverage",
        "PARTIAL",
        "Runtime status",
        "AVAILABLE",
        "Mismatches",
        "Historical violations",
        "Latest mismatch",
        "Verification levels",
        "configuration",
        "delegation",
        "runtime",
        "Migrations",
        "Migration version 2",
        "AP-001",
        "ADR-001",
        "DECISIONS/ADR-001-model-migration.md",
        "Violations and remediation",
        "Open violations (1)",
        "Historical violations (1)",
        "MV-001",
        "Regenerate the child session and retry the delegation.",
        "MV-002",
        "Resolved after human review.",
        "Limitations",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "not provider-side attestation",
        "<token-path>",
        "ses_<redacted>",
        "<path>",
      ]) {
        assertIncludes(text, expected, `missing rendered model-lock text: ${expected}`);
      }
      for (const canary of [
        ".opencode/plugins/.runtime-token",
        "CANARYTOKEN123",
        "CANARYTOKEN456",
        "CANARY_TOKEN_VALUE",
        "CANARY_TOKEN_FIELD",
        "CANARY_PLUGIN_TOKEN_HASH",
        "plugin_token_sha256",
        "token_path",
        "CANARY_PLUGIN",
        "ses_CANARY_AUTH_1",
        "ses_CANARY_REASON_2",
        "ses_CANARY_VIOLATION_7",
        "/home/secret/user",
        "/home/secret/evidence",
      ]) {
        assertFalse(combined.includes(canary), `rendered output leaked ${canary}`);
      }
      assertFalse(JSON.stringify(model).includes("CANARY"), "model must not carry token canaries");
      assertEqual(findByAttr(view, "data-role", "model-lock-view").length, 1);
      const headings = findAll(view, (el) => /^h[2-5]$/.test(String(el.tagName).toLowerCase()));
      assertTrue(headings.length >= 8, "expected accessible section headings");
      assertTrue(findAll(view, (el) => el.tagName.toLowerCase() === "dl").length >= 5);
      const badges = findAll(view, (el) => el.getAttribute("role") === "img");
      assertTrue(badges.length >= 2);
      assertTrue(badges.every((badge) => typeof badge.getAttribute("aria-label") === "string"));
      assertEqual(findAll(view, (el) => el.tagName.toLowerCase() === "button").length, 0);
      const links = findAll(view, (el) => el.tagName.toLowerCase() === "a");
      assertTrue(links.some((link) => link.getAttribute("href") === "#/projects/proj-alpha/model-lock"));
      assertTrue(links.some((link) => link.getAttribute("aria-current") === "page" && link.getAttribute("data-view") === "model-lock"));
      assertSafeTree(view);
      assertUniqueIds(view);
      assertSectionLabelsResolve(view);
    },
  },
  {
    name: "model-lock: mount handles loading, refresh focus/state preservation, degraded errors and retry",
    async fn() {
      const doc = createFakeDocument();
      const updates = [];
      const container = createContainer(doc);
      const first = deferred();
      let calls = 0;
      let respond = () => first.promise;
      const mountPromise = modelLock.mount(container, {
        document: doc,
        projectId: "proj-alpha",
        now: NOW,
        revision: REV_A,
        updateViewState: (patch) => updates.push(patch),
        apiGet: (path) => {
          calls += 1;
          assertEqual(path, "/api/projects/proj-alpha/model-lock");
          return respond();
        },
      });
      assertEqual(container.childNodes[0].getAttribute("data-state"), "loading");
      first.resolve(modelLockData());
      const handle = await mountPromise;
      assertIncludes(textOf(container), "Model lock");
      assertTrue(updates.some((patch) => patch.revision === REV_A));

      const healthLink = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:model-lock:view:health")[0];
      assertTrue(Boolean(healthLink));
      healthLink.focus();
      assertEqual(doc.activeElement, healthLink);

      const updated = modelLockData({
        migrations: [],
        consistency: {
          ...modelLockData().consistency,
          runtime_coverage: "FULL",
        },
      });
      respond = () => Promise.resolve(updated);
      const refreshResult = await handle.refresh({ revision: REV_B });
      assertTrue(refreshResult.ok);
      assertTrue(updates.some((patch) => patch.revision === REV_B));
      assertIncludes(textOf(container), "FULL");
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:model-lock:view:health")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      respond = () => Promise.reject({
        code: "engine_timeout",
        message: "Timeout /home/secret/file ses_CANARY_M1",
        status: 503,
      });
      await handle.refresh({ revision: REV_B });
      assertIncludes(textOf(container), "Model lock refresh degraded");
      assertIncludes(textOf(container), "FULL");
      assertFalse(containsText(container, "/home/secret/file"));
      assertFalse(containsText(container, "ses_CANARY_M1"));
      assertTrue(findByAttr(container, "data-state", "degraded").length >= 1);

      // Error then retry.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      await modelLock.mount(errorContainer, {
        document: errorDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({
              code: "engine_timeout",
              message: "Timeout /home/secret/message ses_CANARY_M2",
              status: 503,
            });
          }
          return Promise.resolve(modelLockData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      const retry = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "refetch")[0];
      assertTrue(Boolean(retry));
      assertFalse(containsText(errorContainer, "/home/secret/message"));
      assertFalse(containsText(errorContainer, "ses_CANARY_M2"));
      retry.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Model lock");
      assertSafeTree(errorContainer);

      // Invalid project id never calls the API.
      const invalidDoc = createFakeDocument();
      let invalidCalls = 0;
      const invalidContainer = createContainer(invalidDoc);
      const invalidHandle = await modelLock.mount(invalidContainer, {
        document: invalidDoc,
        projectId: "../secrets.yaml",
        apiGet: () => {
          invalidCalls += 1;
          return Promise.resolve(modelLockData());
        },
      });
      assertEqual(invalidCalls, 0);
      assertEqual(invalidContainer.childNodes[0].getAttribute("data-error-code"), "invalid_project_id");
      assertTrue(Boolean(invalidHandle.unmount));
      assertTrue(calls > 0);
    },
  },
  {
    name: "agents: view model maps 29-agent catalog, allowed delegates, zero-usage, overrides, verification and freshness",
    async fn() {
      const model = agents.buildAgentsViewModel(agentsData(), {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(model.kind, "agents");
      assertEqual(model.malformed, false);
      assertEqual(model.projectId, "proj-alpha");
      assertEqual(model.validId, true);
      assertEqual(model.catalog.schemaVersion, "1.0");
      assertEqual(model.catalog.primary, "autonomous-orchestrator");
      assertEqual(model.catalog.agentCount, 29);
      assertEqual(model.agentCount, 29);
      assertEqual(model.agents.length, 29);
      assertTrue(model.zeroUsageCount >= 1);
      assertEqual(model.empty, false);
      assertTrue(model.limitations.includes(formatCore.VERIFIED_LIMITATION));

      const primary = model.agents.find((agent) => agent.id === "autonomous-orchestrator");
      assertTrue(Boolean(primary));
      assertEqual(primary.kind, "primary");
      assertTrue(primary.allowedDelegates.includes("backend-engineer"));
      assertEqual(primary.zeroUsage, true);

      const zero = model.agents.find((agent) => agent.id === "zero-usage-agent");
      assertTrue(Boolean(zero));
      assertEqual(zero.zeroUsage, true);
      assertEqual(zero.profileTasks.length, 0);
      assertEqual(zero.assignedTasks.length, 0);
      assertEqual(zero.verificationLevels.length, 4);
      assertTrue(zero.verificationLevels.every((level) => level.count === 0));
      assertEqual(zero.usage.activityCount, 0);

      const backend = model.agents.find((agent) => agent.id === "backend-engineer");
      assertTrue(Boolean(backend));
      assertEqual(backend.zeroUsage, false);
      assertEqual(backend.specialty, "backend");
      assertEqual(backend.usage.profileTaskCount, 3);
      assertEqual(backend.usage.assignedTaskCount, 1);
      assertEqual(backend.usage.overrideCount, 1);
      assertEqual(backend.usage.reviewCount, 1);
      assertEqual(backend.usage.plannerRoleCount, 1);
      assertEqual(backend.usage.delegationCheckCount, 1);
      assertEqual(backend.usage.runtimeObservationCount, 1);
      assertEqual(backend.usage.activityCount, 3);
      assertEqual(backend.verificationLevels.length, 4);
      assertEqual(
        backend.verificationLevels.find((level) => level.level === "VERIFIED").count,
        1,
      );
      assertEqual(
        backend.verificationLevels.find((level) => level.level === "CONFIGURATION_VERIFIED").count,
        1,
      );

      const activeTask = backend.profileTasks[0];
      assertEqual(activeTask.taskId, "T-001");
      assertIncludes(activeTask.title, "ses_<redacted>");
      assertFalse(activeTask.title.includes("ses_CANARY"));
      assertEqual(activeTask.status, "IN_PROGRESS");
      assertEqual(activeTask.statusLabel, "In progress");
      assertEqual(activeTask.hasOverride, true);
      assertEqual(activeTask.assignmentOverride.from, "backend-engineer");
      assertEqual(activeTask.assignmentOverride.to, "frontend-engineer");
      assertIncludes(activeTask.assignmentOverride.reason, "Profile override");
      assertFalse(activeTask.assignmentOverride.reason.includes("ses_CANARY"));
      assertEqual(activeTask.freshness.state, "ACTIVE");
      assertIncludes(activeTask.freshness.reason, "Fresh evidence within the active time window");
      assertIncludes(activeTask.freshness.evidenceLabel, "Last evidence: 2026-12-30 12:04:30 UTC");
      assertIncludes(activeTask.freshness.evidenceLabel, "30 seconds ago");
      assertIncludes(activeTask.freshness.limitation, "not proven process liveness");
      assertIncludes(activeTask.freshness.ariaLabel, "Freshness ACTIVE");
      assertEqual(activeTask.modelVerification, "CONFIGURATION_VERIFIED");

      const waitingTask = backend.profileTasks[1];
      assertEqual(waitingTask.freshness.state, "WAITING");
      assertIncludes(waitingTask.freshness.reason, "Task is pending");
      assertEqual(waitingTask.freshness.evidence_at, null);
      assertEqual(waitingTask.freshness.evidenceLabel, "No evidence timestamp");
      assertEqual(waitingTask.assignedTask, undefined);
      assertEqual(waitingTask.assignedAgent, "backend-engineer");
      assertEqual(waitingTask.hasOverride, false);

      const verifiedTask = backend.profileTasks[2];
      assertEqual(verifiedTask.modelVerification, "VERIFIED");
      assertIncludes(verifiedTask.modelVerificationLimit, "not provider-side attestation");

      const check = backend.delegationChecks[0];
      assertEqual(check.id, "MD-001");
      assertEqual(check.parentSession, "ses_<redacted>");
      assertEqual(check.childSession, "<redacted-session>");
      assertEqual(check.verificationLevel, "VERIFIED");
      assertFalse(JSON.stringify(model).includes("ses_CANARY"), "raw session ids must not appear in model");
      assertFalse(JSON.stringify(model).includes("opaque-child-agent-42"), "raw session ids must not appear in model");
    },
  },
  {
    name: "agents: renders bounded lazy disclosures, catalog table/details, usage freshness per surface, verification qualification and redaction",
    async fn() {
      const doc = createFakeDocument();
      const model = agents.buildAgentsViewModel(agentsData(), {
        projectId: "proj-alpha",
        now: NOW,
      });
      const view = agents.renderAgentsView(doc, model, { now: NOW });
      const initialText = textOf(view);
      const initialCombined = allTextAndAttrs(view);
      const initialNodeCount = walkElements(view).length;
      assertEqual(agents.AGENTS_LAZY_DISCLOSURE, true);
      assertEqual(agents.AGENTS_TASK_USAGE_INITIAL_RENDER_LIMIT, 0);
      assertEqual(agents.AGENTS_INITIAL_DOM_NODE_CAP, 3000);
      assertTrue(
        initialNodeCount <= agents.AGENTS_INITIAL_DOM_NODE_CAP,
        `initial agents DOM ${initialNodeCount} exceeds documented cap ${agents.AGENTS_INITIAL_DOM_NODE_CAP}`,
      );
      for (const expected of [
        "Agents",
        "proj-alpha",
        "29 agents",
        "zero-usage",
        "Catalog metadata",
        "Schema version",
        "1.0",
        "Primary agent",
        "autonomous-orchestrator",
        "Agent catalog overview",
        "Agent catalog summary (29 agents)",
        "Allowed delegates",
        "Usage",
        "Verification levels",
        "Agent details",
        "backend-engineer",
        "Zero usage recorded",
        "Usage details for backend-engineer",
        "Reason: Fresh evidence within the active time window.",
        "Last evidence: 2026-12-30 12:04:30 UTC (30 seconds ago)",
        "not proven process liveness",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
      ]) {
        assertIncludes(initialText, expected, `missing initial agents text: ${expected}`);
      }
      for (const canary of [
        "ses_CANARY_TITLE_1",
        "ses_CANARY_REASON_1",
        "ses_CANARY_AGENT_PARENT_12345",
        "opaque-child-agent-42",
      ]) {
        assertFalse(initialCombined.includes(canary), `initial agents output leaked ${canary}`);
      }

      const table = findByAttr(view, "data-role", "agent-catalog-table");
      assertEqual(table.length, 1);
      assertEqual(table[0].tagName.toLowerCase(), "table");
      const caption = findAll(table[0], (el) => el.tagName.toLowerCase() === "caption");
      assertEqual(caption.length, 1);
      assertIncludes(textOf(caption[0]), "29 agents");
      const columnHeaders = findAll(table[0], (el) => el.tagName.toLowerCase() === "th" && el.getAttribute("scope") === "col");
      assertTrue(columnHeaders.length >= 6);
      const rows = findAll(table[0], (el) => el.getAttribute("data-role") === "agent-row");
      assertEqual(rows.length, 29);
      const zeroRows = rows.filter((row) => row.getAttribute("data-usage") === "zero");
      assertTrue(zeroRows.length >= 1);
      const tableWrap = findByAttr(view, "data-role", "agents-overview")[0]
        ? findAll(view, (el) => el.getAttribute("role") === "region")[0]
        : null;
      assertTrue(Boolean(tableWrap));
      assertEqual(tableWrap.getAttribute("aria-label"), "Agent catalog table");
      assertEqual(tableWrap.getAttribute("tabindex"), "0");

      const details = findByAttr(view, "data-role", "agent-detail");
      assertEqual(details.length, 29);
      assertEqual(
        new Set(details.map((detail) => detail.getAttribute("data-agent-id"))).size,
        29,
        "all 29 catalog agents must remain present",
      );
      assertEqual(findByAttr(view, "data-role", "task-usage").length, 0, "task usage must be lazy initially");
      const disclosures = findByAttr(view, "data-role", "agent-disclosure");
      assertEqual(disclosures.length, 29);
      for (const disclosure of disclosures) {
        assertEqual(disclosure.tagName.toLowerCase(), "details");
        assertEqual(disclosure.hasAttribute("open"), false);
        assertEqual(disclosure.getAttribute("data-rendered"), "false");
        const summaries = findAll(disclosure, (el) => el.tagName.toLowerCase() === "summary");
        assertEqual(summaries.length, 1);
        assertIncludes(textOf(summaries[0]), "Usage details for");
        assertIncludes(textOf(summaries[0]), disclosure.getAttribute("data-agent-id"));
        assertEqual(summaries[0].getAttribute("tabindex"), null, "native summary is focusable without tabindex");
        const controls = summaries[0].getAttribute("aria-controls");
        assertTrue(typeof controls === "string" && controls.length > 0);
        assertEqual(findByAttr(view, "id", controls).length, 1);
        const body = findByAttr(disclosure, "data-role", "agent-detail-body")[0];
        assertTrue(Boolean(body));
        assertEqual(body.getAttribute("data-rendered"), "false");
        assertEqual(body.childNodes.length, 0);
      }
      const sampleFreshness = findByAttr(view, "data-role", "agent-freshness-sample");
      assertEqual(sampleFreshness.length, 1);
      assertEqual(sampleFreshness[0].getAttribute("data-freshness-state"), "ACTIVE");
      assertIncludes(textOf(sampleFreshness[0]), "Reason:");
      assertIncludes(textOf(sampleFreshness[0]), "Last evidence: 2026-12-30 12:04:30 UTC");
      assertIncludes(textOf(sampleFreshness[0]), "not proven process liveness");
      const sampleBadge = findAll(sampleFreshness[0], (el) => el.getAttribute("role") === "img")[0];
      assertTrue(Boolean(sampleBadge));
      assertIncludes(sampleBadge.getAttribute("aria-label"), "Freshness");
      assertIncludes(sampleBadge.getAttribute("aria-label"), "Reason:");

      const backendExpanded = expandAgentDisclosure(doc, view, "backend-engineer");
      assertTrue(backendExpanded.disclosure.hasAttribute("open"));
      const text = textOf(view);
      const combined = allTextAndAttrs(view);
      for (const expected of [
        "Profile tasks (3)",
        "Assigned tasks (1)",
        "Assignment overrides (1)",
        "Override reason: Profile override",
        "Reason: Fresh evidence within the active time window.",
        "Last evidence: 2026-12-30 12:04:30 UTC (30 seconds ago)",
        "No evidence timestamp",
        "not proven process liveness",
        "Reason: Task is pending.",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "Verified (dispatch-level)",
        "Reviews (1)",
        "Delegation checks (1)",
        "Runtime observations (1)",
        "<redacted-session>",
        "ses_<redacted>",
      ]) {
        assertIncludes(text, expected, `missing expanded agents text: ${expected}`);
      }
      for (const canary of [
        "ses_CANARY_TITLE_1",
        "ses_CANARY_REASON_1",
        "ses_CANARY_AGENT_PARENT_12345",
        "opaque-child-agent-42",
      ]) {
        assertFalse(combined.includes(canary), `expanded agents output leaked ${canary}`);
      }

      const usageCards = findByAttr(view, "data-role", "task-usage");
      assertEqual(usageCards.length, 4); // 3 profile tasks + 1 assigned task
      const profileCards = usageCards.filter((card) => card.getAttribute("data-surface") === "profile");
      const assignedCards = usageCards.filter((card) => card.getAttribute("data-surface") === "assigned");
      assertEqual(profileCards.length, 3);
      assertEqual(assignedCards.length, 1);
      for (const card of usageCards) {
        const freshness = findAll(card, (el) => el.getAttribute("data-role") === "task-freshness");
        assertEqual(freshness.length, 1, "each task usage surface must render freshness");
        assertTrue(typeof freshness[0].getAttribute("data-freshness-state") === "string");
        const badge = findAll(freshness[0], (el) => el.getAttribute("role") === "img")[0];
        assertTrue(Boolean(badge));
        const aria = badge.getAttribute("aria-label");
        assertIncludes(aria, "Freshness");
        assertIncludes(aria, "Reason:");
        assertTrue(
          aria.includes("Last evidence") || aria.includes("No evidence timestamp"),
          "freshness aria-label must include the last-evidence fact",
        );
        assertIncludes(textOf(freshness[0]), "not proven process liveness");
        assertIncludes(textOf(freshness[0]), "Reason:");
        assertTrue(
          containsText(freshness[0], "Last evidence:") ||
            containsText(freshness[0], "No evidence timestamp"),
          "freshness surface must render the last-evidence timestamp or explicit absence",
        );
        const icon = findAll(freshness[0], (el) => el.getAttribute("aria-hidden") === "true")[0];
        assertTrue(Boolean(icon));
      }
      const verifiedSurfaces = findAll(
        view,
        (el) =>
          el.getAttribute("data-verification-level") === "VERIFIED" &&
          (el.getAttribute("data-role") === "task-verification" ||
            el.getAttribute("data-role") === "delegation-verification"),
      );
      assertTrue(verifiedSurfaces.length >= 1);
      assertTrue(
        verifiedSurfaces.every((surface) =>
          textOf(surface).includes(formatCore.VERIFIED_LIMITATION),
        ),
        "VERIFIED surfaces must carry the dispatch-level limitation adjacent",
      );

      // Re-dispatching toggle must not duplicate lazily rendered content.
      backendExpanded.disclosure.dispatch("toggle");
      assertEqual(findByAttr(view, "data-role", "task-usage").length, 4);

      const zeroExpanded = expandAgentDisclosure(doc, view, "zero-usage-agent");
      assertIncludes(textOf(zeroExpanded.body), "Zero usage recorded");
      assertIncludes(textOf(zeroExpanded.body), "No tasks use this agent profile.");
      assertIncludes(textOf(zeroExpanded.body), "No allowed delegates.");
      assertIncludes(textOf(zeroExpanded.body), "0");
      const zeroDetail = details.find((detail) => detail.getAttribute("data-agent-id") === "zero-usage-agent");
      assertTrue(Boolean(zeroDetail));
      assertIncludes(textOf(zeroDetail), "Zero usage recorded");
      assertIncludes(textOf(zeroDetail), "0");
      assertEqual(findByAttr(view, "data-role", "task-usage").length, 4);
      assertEqual(findAll(view, (el) => el.tagName.toLowerCase() === "button").length, 0);
      assertEqual(findAll(view, (el) => el.tagName.toLowerCase() === "details").length, 29);
      const links = findAll(view, (el) => el.tagName.toLowerCase() === "a");
      assertTrue(links.some((link) => link.getAttribute("href") === "#/projects/proj-alpha/agents"));
      assertTrue(links.some((link) => link.getAttribute("aria-current") === "page" && link.getAttribute("data-view") === "agents"));
      assertSafeTree(view);
      assertUniqueIds(view);
      assertSectionLabelsResolve(view);
    },
  },
  {
    name: "agents: loading, empty, degraded/error states and mount refresh focus/state preservation",
    async fn() {
      const doc = createFakeDocument();
      const loading = agents.renderAgentsLoading(doc, "proj-alpha");
      assertEqual(loading.getAttribute("data-state"), "loading");
      const emptyData = agentsData({
        catalog: { schema_version: "1.0", primary: "autonomous-orchestrator", agent_count: 0 },
        agent_count: 0,
        agents: [],
      });
      const emptyPanel = agents.renderAgentsEmpty(doc, emptyData, { projectId: "proj-alpha" });
      assertEqual(emptyPanel.getAttribute("data-state"), "empty");
      assertIncludes(textOf(emptyPanel), "No agents available");
      const emptyView = agents.renderAgentsView(
        doc,
        agents.buildAgentsViewModel(emptyData, { projectId: "proj-alpha", now: NOW }),
        { now: NOW },
      );
      assertTrue(findByAttr(emptyView, "data-state", "empty").length >= 1);

      let retries = 0;
      const errorPanel = agents.renderAgentsError(
        doc,
        { code: "degraded", message: "Catalog missing /home/secret/catalog ses_CANARY_A1", status: 503 },
        { projectId: "proj-alpha", onRetry: () => { retries += 1; } },
      );
      assertEqual(errorPanel.getAttribute("data-state"), "degraded");
      assertFalse(containsText(errorPanel, "/home/secret/catalog"));
      assertFalse(containsText(errorPanel, "ses_CANARY_A1"));
      const retryButtons = findAll(errorPanel, (el) => el.tagName.toLowerCase() === "button");
      assertEqual(retryButtons.length, 1);
      assertEqual(retryButtons[0].getAttribute("type"), "button");
      assertEqual(retryButtons[0].getAttribute("data-role"), "refetch");
      retryButtons[0].click();
      assertEqual(retries, 1);
      assertSafeTree(errorPanel);

      const container = createContainer(doc);
      const updates = [];
      const first = deferred();
      let respond = () => first.promise;
      const mountPromise = agents.mount(container, {
        document: doc,
        projectId: "proj-alpha",
        now: NOW,
        revision: REV_A,
        updateViewState: (patch) => updates.push(patch),
        apiGet: (path) => {
          assertEqual(path, "/api/projects/proj-alpha/agents");
          return respond();
        },
      });
      assertEqual(container.childNodes[0].getAttribute("data-state"), "loading");
      first.resolve(agentsData());
      const handle = await mountPromise;
      assertIncludes(textOf(container), "Agents");
      assertTrue(updates.some((patch) => patch.revision === REV_A));

      const link = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:agents:view:model-lock")[0];
      assertTrue(Boolean(link));
      link.focus();
      assertEqual(doc.activeElement, link);
      const updated = agentsData();
      updated.agents[0].role = "Updated lifecycle owner";
      respond = () => Promise.resolve(updated);
      const refreshResult = await handle.refresh({ revision: REV_B });
      assertTrue(refreshResult.ok);
      assertTrue(updates.some((patch) => patch.revision === REV_B));
      assertIncludes(textOf(container), "Updated lifecycle owner");
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:agents:view:model-lock")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      respond = () => Promise.reject({
        code: "degraded",
        message: "Catalog error /home/secret/agents ses_CANARY_A2",
        status: 503,
      });
      await handle.refresh({ revision: REV_B });
      assertIncludes(textOf(container), "Agents refresh degraded");
      assertIncludes(textOf(container), "Updated lifecycle owner");
      assertFalse(containsText(container, "/home/secret/agents"));
      assertFalse(containsText(container, "ses_CANARY_A2"));

      // Empty payload mount shows the explicit empty state.
      const emptyDoc = createFakeDocument();
      const emptyContainer = createContainer(emptyDoc);
      await agents.mount(emptyContainer, {
        document: emptyDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => Promise.resolve(emptyData),
      });
      assertTrue(findByAttr(emptyContainer, "data-state", "empty").length >= 1);
      assertIncludes(textOf(emptyContainer), "No agents available");

      // Error then retry.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      await agents.mount(errorContainer, {
        document: errorDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({ code: "degraded", message: "Catalog missing", status: 503 });
          }
          return Promise.resolve(agentsData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      const retry = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "refetch")[0];
      assertTrue(Boolean(retry));
      retry.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Agents");

      const invalidDoc = createFakeDocument();
      let invalidCalls = 0;
      const invalidContainer = createContainer(invalidDoc);
      await agents.mount(invalidContainer, {
        document: invalidDoc,
        projectId: "../secrets.yaml",
        apiGet: () => {
          invalidCalls += 1;
          return Promise.resolve(agentsData());
        },
      });
      assertEqual(invalidCalls, 0);
      assertEqual(invalidContainer.childNodes[0].getAttribute("data-error-code"), "invalid_project_id");
    },
  },
  {
    name: "delegations: view model maps flat list and tree with depth, associations, verification and redaction",
    async fn() {
      const model = delegations.buildDelegationsViewModel(delegationsData(), {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(model.kind, "delegations");
      assertEqual(model.malformed, false);
      assertEqual(model.projectId, "proj-alpha");
      assertEqual(model.validId, true);
      assertEqual(model.count, 2);
      assertEqual(model.delegations.length, 2);
      assertEqual(model.mismatchCount, 1);
      assertEqual(model.empty, false);
      assertEqual(model.note, formatCore.PROTOCOL_PARENTAGE_LIMITATION);
      assertEqual(model.authoritativeSource, "state.json project.model_lock.delegation_checks");

      const first = model.delegations[0];
      assertEqual(first.id, "MD-001");
      assertEqual(first.taskId, "T-001");
      assertEqual(first.taskDisplay, "T-001");
      assertEqual(first.reviewId, null);
      assertEqual(first.delegationDepth, 1);
      assertEqual(first.parentSession, "ses_<redacted>");
      assertEqual(first.childSession, "<redacted-session>");
      assertEqual(first.verificationLevel, "VERIFIED");
      assertEqual(first.verificationLabel, "Verified (dispatch-level)");
      assertIncludes(first.verificationLimitation, "not provider-side attestation");
      assertEqual(first.result, "MATCH");
      assertEqual(first.resultTone, "pass");
      assertEqual(first.source, "configuration-inheritance+plugin-enforced");
      assertEqual(first.lockVersion, "1");
      assertIncludes(first.verifiedAt, "2026-12-30");
      assertIncludes(first.resolvedModelId, "provider/model#default");

      const second = model.delegations[1];
      assertEqual(second.id, "MD-002");
      assertEqual(second.taskId, null);
      assertEqual(second.reviewId, "RV-001");
      assertEqual(second.result, "MISMATCH");
      assertEqual(second.resultTone, "fail");
      assertEqual(second.verificationLevel, "CONFIGURATION_VERIFIED");
      assertEqual(second.childSession, "ses_<redacted>");
      assertIncludes(second.stage, "<path>");
      assertIncludes(second.stage, "<token-path>");
      assertFalse(second.stage.includes("/home/secret/reviewer"));
      assertFalse(second.stage.includes(".opencode/plugins/.runtime-token"));

      assertEqual(model.tree.length, 1);
      const root = model.tree[0];
      assertEqual(root.session, "ses_<redacted>");
      assertEqual(root.depth, 1);
      assertEqual(root.treeLevel, 1);
      assertEqual(root.checkIds.length, 1);
      assertEqual(root.children.length, 1);
      assertEqual(root.children[0].session, "<redacted-session>");
      assertEqual(root.children[0].depth, 2);
      assertEqual(root.children[0].children.length, 1);
      assertEqual(root.children[0].children[0].session, "ses_<redacted>");
      assertEqual(root.children[0].children[0].depth, 3);
      assertFalse(JSON.stringify(model).includes("ses_CANARY"), "raw session ids must not appear in model");
      assertFalse(JSON.stringify(model).includes("opaque-child-222"), "raw session ids must not appear in model");

      const empty = delegations.buildDelegationsViewModel(
        { project_id: "proj-alpha", delegations: [], tree: [], count: 0 },
        { projectId: "proj-alpha", now: NOW },
      );
      assertEqual(empty.empty, true);
      assertEqual(empty.delegations.length, 0);
      assertEqual(empty.tree.length, 0);
      assertEqual(empty.note, formatCore.PROTOCOL_PARENTAGE_LIMITATION);

      const withNote = delegations.buildDelegationsViewModel(
        delegationsData({ note: "Custom protocol evidence note." }),
        { projectId: "proj-alpha", now: NOW },
      );
      assertEqual(withNote.note, "Custom protocol evidence note.");
    },
  },
  {
    name: "delegations: renders flat list and nested tree, task/review links, protocol note and redaction",
    async fn() {
      const doc = createFakeDocument();
      const model = delegations.buildDelegationsViewModel(delegationsData(), {
        projectId: "proj-alpha",
        now: NOW,
      });
      const view = delegations.renderDelegationsView(doc, model, { now: NOW });
      const text = textOf(view);
      const combined = allTextAndAttrs(view);
      for (const expected of [
        "Delegations",
        "proj-alpha",
        "2 delegation checks",
        "1 mismatch",
        "Protocol evidence",
        formatCore.PROTOCOL_PARENTAGE_LIMITATION,
        "Authoritative source",
        "Delegation checks (chronological)",
        "Delegation checks: 2.",
        "MD-001",
        "MD-002",
        "Task T-001",
        "Review RV-001",
        "Depth 1",
        "Depth 2",
        "Depth 3",
        "First seen: 2026-12-30 12:00:00 UTC",
        "Check ids: MD-001, MD-002",
        "MATCH",
        "MISMATCH",
        "Verified (dispatch-level)",
        "Configuration verified",
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
        "Session parentage tree",
        "Parent session (redacted)",
        "Child session (redacted)",
        "ses_<redacted>",
        "<redacted-session>",
        "<path>",
        "<token-path>",
        "Related views",
      ]) {
        assertIncludes(text, expected, `missing rendered delegations text: ${expected}`);
      }
      for (const canary of [
        "ses_CANARY_DELEG_PARENT_111",
        "opaque-child-222",
        "ses_CANARY_DELEG_CHILD_333",
        "/home/secret/reviewer",
        ".opencode/plugins/.runtime-token",
      ]) {
        assertFalse(combined.includes(canary), `rendered delegations output leaked ${canary}`);
      }

      const protocolNote = findByAttr(view, "data-role", "protocol-note");
      assertEqual(protocolNote.length, 1);
      assertEqual(protocolNote[0].getAttribute("data-limitation"), "protocol-parentage");
      assertEqual(textOf(protocolNote[0]), formatCore.PROTOCOL_PARENTAGE_LIMITATION);

      const flatList = findByAttr(view, "data-role", "delegation-list");
      assertEqual(flatList.length, 1);
      assertEqual(flatList[0].tagName.toLowerCase(), "ul");
      const items = findAll(flatList[0], (el) => el.getAttribute("data-role") === "delegation-item");
      assertEqual(items.length, 2);
      const taskLinks = findAll(view, (el) => el.tagName.toLowerCase() === "a" && el.getAttribute("data-association") === "task");
      const reviewLinks = findAll(view, (el) => el.tagName.toLowerCase() === "a" && el.getAttribute("data-association") === "review");
      assertEqual(taskLinks.length, 1);
      assertEqual(taskLinks[0].getAttribute("href"), "#/projects/proj-alpha/workflow");
      assertEqual(taskLinks[0].getAttribute("data-target-id"), "T-001");
      assertIncludes(textOf(taskLinks[0]), "Task T-001");
      assertEqual(reviewLinks.length, 1);
      assertEqual(reviewLinks[0].getAttribute("href"), "#/projects/proj-alpha/workflow");
      assertEqual(reviewLinks[0].getAttribute("data-target-id"), "RV-001");
      assertIncludes(textOf(reviewLinks[0]), "Review RV-001");

      const tree = findByAttr(view, "data-role", "delegation-tree");
      assertEqual(tree.length, 1);
      assertEqual(tree[0].tagName.toLowerCase(), "ul");
      assertEqual(tree[0].getAttribute("aria-label"), "Delegation session tree");
      const treeNodes = findAll(tree[0], (el) => el.getAttribute("data-role") === "tree-node");
      assertEqual(treeNodes.length, 3);
      const depths = treeNodes.map((node) => node.getAttribute("data-depth"));
      assertEqual(depths.join(","), "1,2,3");
      const nestedLists = findAll(tree[0], (el) => String(el.getAttribute("class") || "").includes("vb-tree-children"));
      assertEqual(nestedLists.length, 2);

      const verified = findAll(view, (el) => el.getAttribute("data-verification-level") === "VERIFIED");
      assertTrue(verified.length >= 1);
      assertTrue(
        verified.every((surface) => textOf(surface).includes(formatCore.VERIFIED_LIMITATION)),
        "VERIFIED delegation surfaces must show the dispatch-level limitation adjacent",
      );
      assertEqual(findAll(view, (el) => el.tagName.toLowerCase() === "button").length, 0);
      const links = findAll(view, (el) => el.tagName.toLowerCase() === "a");
      assertTrue(links.some((link) => link.getAttribute("href") === "#/projects/proj-alpha/delegations"));
      assertTrue(links.some((link) => link.getAttribute("aria-current") === "page" && link.getAttribute("data-view") === "delegations"));
      assertSafeTree(view);
      assertUniqueIds(view);
      assertSectionLabelsResolve(view);
    },
  },
  {
    name: "delegations: empty/loading/error/degraded states and mount refresh focus/state preservation",
    async fn() {
      const doc = createFakeDocument();
      const loading = delegations.renderDelegationsLoading(doc, "proj-alpha");
      assertEqual(loading.getAttribute("data-state"), "loading");
      const emptyData = {
        project_id: "proj-alpha",
        delegations: [],
        tree: [],
        count: 0,
        authoritative_source: "state.json project.model_lock.delegation_checks",
      };
      const emptyPanel = delegations.renderDelegationsEmpty(doc, emptyData, { projectId: "proj-alpha" });
      assertEqual(emptyPanel.getAttribute("data-state"), "empty");
      assertIncludes(textOf(emptyPanel), "No delegations recorded");
      assertIncludes(textOf(emptyPanel), formatCore.PROTOCOL_PARENTAGE_LIMITATION);
      const emptyView = delegations.renderDelegationsView(
        doc,
        delegations.buildDelegationsViewModel(emptyData, { projectId: "proj-alpha", now: NOW }),
        { now: NOW },
      );
      assertTrue(findByAttr(emptyView, "data-state", "empty").length >= 1);
      assertIncludes(textOf(emptyView), formatCore.PROTOCOL_PARENTAGE_LIMITATION);
      assertIncludes(textOf(emptyView), "No delegation checks recorded.");
      assertIncludes(textOf(emptyView), "No parent/child session evidence recorded.");

      let retries = 0;
      const errorPanel = delegations.renderDelegationsError(
        doc,
        { code: "degraded", message: "Delegations error /home/secret/delegations ses_CANARY_D1", status: 503 },
        { projectId: "proj-alpha", onRetry: () => { retries += 1; } },
      );
      assertEqual(errorPanel.getAttribute("data-state"), "degraded");
      assertFalse(containsText(errorPanel, "/home/secret/delegations"));
      assertFalse(containsText(errorPanel, "ses_CANARY_D1"));
      const retryButtons = findAll(errorPanel, (el) => el.tagName.toLowerCase() === "button");
      assertEqual(retryButtons.length, 1);
      assertEqual(retryButtons[0].getAttribute("type"), "button");
      assertEqual(retryButtons[0].getAttribute("data-role"), "refetch");
      retryButtons[0].click();
      assertEqual(retries, 1);
      assertSafeTree(errorPanel);

      const container = createContainer(doc);
      const updates = [];
      const first = deferred();
      let respond = () => first.promise;
      const mountPromise = delegations.mount(container, {
        document: doc,
        projectId: "proj-alpha",
        now: NOW,
        revision: REV_A,
        updateViewState: (patch) => updates.push(patch),
        apiGet: (path) => {
          assertEqual(path, "/api/projects/proj-alpha/delegations");
          return respond();
        },
      });
      assertEqual(container.childNodes[0].getAttribute("data-state"), "loading");
      first.resolve(delegationsData());
      const handle = await mountPromise;
      assertIncludes(textOf(container), "Delegations");
      assertTrue(updates.some((patch) => patch.revision === REV_A));

      const link = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:delegations:view:workflow")[0];
      assertTrue(Boolean(link));
      link.focus();
      assertEqual(doc.activeElement, link);
      const updated = delegationsData();
      updated.delegations[0].source = "updated-source";
      respond = () => Promise.resolve(updated);
      const refreshResult = await handle.refresh({ revision: REV_B });
      assertTrue(refreshResult.ok);
      assertTrue(updates.some((patch) => patch.revision === REV_B));
      assertIncludes(textOf(container), "updated-source");
      const focusedAfter = findAll(container, (el) => el.getAttribute("data-focus-key") === "vb:delegations:view:workflow")[0];
      assertTrue(Boolean(focusedAfter));
      assertEqual(doc.activeElement, focusedAfter);

      respond = () => Promise.reject({
        code: "degraded",
        message: "Delegations error /home/secret/refresh ses_CANARY_D2",
        status: 503,
      });
      await handle.refresh({ revision: REV_B });
      assertIncludes(textOf(container), "Delegations refresh degraded");
      assertIncludes(textOf(container), "updated-source");
      assertFalse(containsText(container, "/home/secret/refresh"));
      assertFalse(containsText(container, "ses_CANARY_D2"));

      // Empty payload mount shows explicit empty state + protocol note.
      const emptyDoc = createFakeDocument();
      const emptyContainer = createContainer(emptyDoc);
      await delegations.mount(emptyContainer, {
        document: emptyDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => Promise.resolve(emptyData),
      });
      assertTrue(findByAttr(emptyContainer, "data-state", "empty").length >= 1);
      assertIncludes(textOf(emptyContainer), formatCore.PROTOCOL_PARENTAGE_LIMITATION);

      // Error then retry.
      const errorDoc = createFakeDocument();
      const errorContainer = createContainer(errorDoc);
      let attempts = 0;
      await delegations.mount(errorContainer, {
        document: errorDoc,
        projectId: "proj-alpha",
        now: NOW,
        apiGet: () => {
          attempts += 1;
          if (attempts === 1) {
            return Promise.reject({ code: "degraded", message: "Delegations unavailable", status: 503 });
          }
          return Promise.resolve(delegationsData());
        },
      });
      assertEqual(errorContainer.childNodes[0].getAttribute("data-state"), "degraded");
      const retry = findAll(errorContainer, (el) => el.tagName.toLowerCase() === "button" && el.getAttribute("data-role") === "refetch")[0];
      assertTrue(Boolean(retry));
      retry.click();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      await Promise.resolve();
      assertEqual(attempts, 2);
      assertIncludes(textOf(errorContainer), "Delegations");

      const invalidDoc = createFakeDocument();
      let invalidCalls = 0;
      const invalidContainer = createContainer(invalidDoc);
      await delegations.mount(invalidContainer, {
        document: invalidDoc,
        projectId: "../secrets.yaml",
        apiGet: () => {
          invalidCalls += 1;
          return Promise.resolve(delegationsData());
        },
      });
      assertEqual(invalidCalls, 0);
      assertEqual(invalidContainer.childNodes[0].getAttribute("data-error-code"), "invalid_project_id");
    },
  },
  {
    name: "views-b: malicious payloads stay inert text with no unsafe sinks or mutation controls",
    async fn() {
      const xss = '<script>alert(1)</script><img src=x onerror=alert(2)>';
      const xss2 = '"><svg onload=alert(3)><iframe src="javascript:alert(4)"></iframe>';
      const canary = "CANARY_SECRET_LEAK_9";

      const doc = createFakeDocument();
      const lockModel = modelLock.buildModelLockViewModel(
        modelLockData({
          model_id: xss,
          provider_id: xss2,
          model: `model token=${canary} .opencode/plugins/.runtime-token ses_CANARY_XSS_1`,
          variant: "/home/secret/variant ses_CANARY_XSS_2",
          source: "javascript:alert(5)",
          plugin_token_sha256: canary,
          token_path: ".opencode/plugins/.runtime-token",
          token_value: canary,
          migrations: [
            {
              version: xss,
              from_model_id: xss2,
              to_model_id: xss,
              approval_id: xss,
              authorized_by: `human ses_CANARY_XSS_3`,
              reason: `token=${canary} <script>alert(6)</script>`,
              at: EVALUATED_AT,
              adr_id: xss,
              adr_file: xss2,
            },
          ],
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      const lockView = modelLock.renderModelLockView(doc, lockModel, { now: NOW });
      assertTrue(containsText(lockView, "<script>"));
      assertFalse(allTextAndAttrs(lockView).includes(canary));
      assertSafeTree(lockView);
      assertUniqueIds(lockView);

      const agentsModel = agents.buildAgentsViewModel(
        agentsData({
          catalog: { schema_version: xss, primary: xss2, agent_count: 1 },
          agents: [
            {
              id: "backend-engineer",
              kind: "subagent",
              role: xss,
              specialty: xss2,
              dimension: `dimension /home/secret/agents ses_CANARY_XSS_4`,
              allowed_delegates: [xss, xss2],
              usage: {
                profile_tasks: [
                  taskUsage({
                    title: xss,
                    agent_profile: xss2,
                    assigned_agent: xss,
                    assignment_override: {
                      from: xss,
                      to: xss2,
                      reason: `override token=${canary} <svg onload=alert(7)>`,
                    },
                    freshness: {
                      state: "ACTIVE",
                      reason: xss,
                      evidence_at: "not-a-timestamp",
                    },
                  }),
                ],
                assigned_tasks: [],
                assignment_overrides: [
                  {
                    task_id: xss,
                    agent_profile: xss2,
                    assigned_agent: xss,
                    reason: `token=${canary}`,
                  },
                ],
                reviews: [],
                planner_roles: [],
                delegation_checks: [
                  {
                    id: xss,
                    at: "not-a-timestamp",
                    stage: xss2,
                    parent_session: xss,
                    child_session: `opaque-child-${canary}`,
                    verification_level: "VERIFIED",
                    result: xss,
                    source: `.opencode/plugins/.runtime-token /home/secret/agents`,
                  },
                ],
                runtime_observations: [],
                verification_levels: { CONFIGURATION_VERIFIED: 0, VERIFIED: 1, UNVERIFIED: 0, MISMATCH: 0 },
                activity_count: 0,
              },
            },
          ],
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      const agentsView = agents.renderAgentsView(doc, agentsModel, { now: NOW });
      assertTrue(containsText(agentsView, "<script>"));
      const expandedAgents = expandAgentDisclosure(doc, agentsView, "backend-engineer");
      assertTrue(
        containsText(expandedAgents.body, "<script>"),
        "lazily expanded usage surfaces must keep malicious payloads as inert text",
      );
      assertFalse(allTextAndAttrs(agentsView).includes(canary));
      assertFalse(allTextAndAttrs(agentsView).includes("ses_CANARY_XSS_4"));
      assertSafeTree(agentsView);
      assertUniqueIds(agentsView);
      assertSectionLabelsResolve(agentsView);

      const delegationsModel = delegations.buildDelegationsViewModel(
        delegationsData({
          note: `protocol note ${xss} token=${canary}`,
          authoritative_source: xss2,
          delegations: [
            {
              id: xss,
              at: "not-a-timestamp",
              stage: xss2,
              agent: xss,
              task_id: xss2,
              review_id: xss,
              delegation_depth: 1,
              parent_session: xss,
              child_session: `opaque-child-${canary}`,
              parent_model_id: xss,
              configured_model_id: xss2,
              resolved_model_id: xss,
              runtime_model_id: `token=${canary}`,
              verification_level: "VERIFIED",
              result: "MATCH",
              source: `.opencode/plugins/.runtime-token /home/secret/delegations`,
              lock_version: 1,
              verified_at: EVALUATED_AT,
            },
          ],
          tree: [
            {
              session: `opaque-child-${canary}`,
              delegation_depth: 1,
              first_seen_at: EVALUATED_AT,
              check_ids: [xss],
              children: [],
            },
          ],
          count: 1,
        }),
        { projectId: "proj-alpha", now: NOW },
      );
      const delegationsView = delegations.renderDelegationsView(doc, delegationsModel, { now: NOW });
      assertTrue(containsText(delegationsView, "<script>"));
      assertFalse(allTextAndAttrs(delegationsView).includes(canary));
      assertFalse(allTextAndAttrs(delegationsView).includes(".opencode/plugins/.runtime-token"));
      assertFalse(allTextAndAttrs(delegationsView).includes("/home/secret/delegations"));
      assertSafeTree(delegationsView);
      assertUniqueIds(delegationsView);

      for (const view of [lockView, agentsView, delegationsView]) {
        const nonInert = findAll(view, (el) => {
          const tag = String(el.tagName || "").toLowerCase();
          return ["script", "img", "svg", "iframe", "form", "input", "select", "textarea"].includes(tag);
        });
        assertEqual(nonInert.length, 0, "no unsafe elements may be constructed from payloads");
        for (const anchor of findAll(view, (el) => el.tagName.toLowerCase() === "a")) {
          assertTrue(
            String(anchor.getAttribute("href") || "").startsWith("#/projects"),
            "only safe same-origin hash links may exist",
          );
        }
        const buttons = findAll(view, (el) => el.tagName.toLowerCase() === "button");
        assertEqual(buttons.length, 0, "normal views have no action controls");
      }
    },
  },
  {
    name: "agents: bounded initial DOM and lazy disclosure keep a large task payload capped per expansion",
    async fn() {
      const ids = Array.from({ length: 29 }, (_, index) =>
        index === 0 ? "autonomous-orchestrator" : `agent-${index + 1}`,
      );
      const agentsList = ids.map((id, index) => {
        const profileTasks = [];
        const assignedTasks = [];
        for (let taskIndex = 0; taskIndex < 10; taskIndex += 1) {
          const task = taskUsage({
            task_id: `T-${index + 1}-${taskIndex + 1}`,
            title: `Generated task ${index + 1}-${taskIndex + 1}`,
            agent_profile: id,
            assigned_agent: id,
          });
          profileTasks.push(task);
          assignedTasks.push(task);
        }
        return {
          id,
          kind: index === 0 ? "primary" : "subagent",
          role: null,
          specialty: null,
          dimension: null,
          allowed_delegates: [],
          usage: {
            profile_tasks: profileTasks,
            assigned_tasks: assignedTasks,
            assignment_overrides: [],
            reviews: [],
            planner_roles: [],
            delegation_checks: [],
            runtime_observations: [],
            verification_levels: {
              CONFIGURATION_VERIFIED: 0,
              VERIFIED: 0,
              UNVERIFIED: 0,
              MISMATCH: 0,
            },
            activity_count: 0,
          },
        };
      });
      const payload = {
        project_id: "proj-alpha",
        catalog: {
          schema_version: "1.0",
          primary: "autonomous-orchestrator",
          agent_count: 29,
        },
        agent_count: 29,
        agents: agentsList,
      };
      const doc = createFakeDocument();
      const model = agents.buildAgentsViewModel(payload, {
        projectId: "proj-alpha",
        now: NOW,
      });
      assertEqual(model.agents.length, 29);
      assertEqual(
        model.agents.reduce((total, agent) => total + agent.profileTasks.length, 0),
        290,
      );
      assertEqual(
        model.agents.reduce((total, agent) => total + agent.assignedTasks.length, 0),
        290,
      );
      const view = agents.renderAgentsView(doc, model, { now: NOW });
      const initialNodes = walkElements(view).length;
      assertTrue(
        initialNodes <= agents.AGENTS_INITIAL_DOM_NODE_CAP,
        `initial DOM ${initialNodes} exceeds documented cap ${agents.AGENTS_INITIAL_DOM_NODE_CAP}`,
      );
      assertEqual(findByAttr(view, "data-role", "task-usage").length, 0);
      assertEqual(findByAttr(view, "data-role", "agent-disclosure").length, 29);
      assertEqual(
        findAll(
          view,
          (el) => el.tagName.toLowerCase() === "details" && !el.hasAttribute("open"),
        ).length,
        29,
      );
      const expanded = expandAgentDisclosure(doc, view, "agent-2");
      assertEqual(findByAttr(view, "data-role", "task-usage").length, 20);
      assertEqual(
        findAll(
          view,
          (el) =>
            el.getAttribute("data-role") === "task-usage" &&
            el.getAttribute("data-surface") === "profile",
        ).length,
        10,
      );
      assertEqual(
        findAll(
          view,
          (el) =>
            el.getAttribute("data-role") === "task-usage" &&
            el.getAttribute("data-surface") === "assigned",
        ).length,
        10,
      );
      assertIncludes(textOf(expanded.body), "Profile tasks (10)");
      assertIncludes(textOf(expanded.body), "Assigned tasks (10)");
      assertSafeTree(view);
      assertUniqueIds(view);
    },
  },
];
