/**
 * Shared Phase 3 integrated workflow view cases (T-028).
 *
 * Environment-neutral: runs in Node via `node --test` and in the restricted
 * browser test harness. Uses only testkit assertions, the real modules,
 * T-007's public `fixture_loader.mjs` (read-only), and injected fake DOM/API
 * objects. No repository writes, network access or third-party dependencies
 * are used.
 */
import {
  assertDeepEqual,
  assertEqual,
  assertFalse,
  assertIncludes,
  assertTrue,
} from "../testkit.mjs";
import { loadScaleFixture } from "../fixture_loader.mjs";
import { buildDagModel } from "../../../static/js/dag-model.mjs";
import { layoutDag } from "../../../static/js/dag-layout.mjs";
import {
  DEFAULT_RENDER_BUDGET,
  RENDER_MODES,
  buildRenderState,
  renderIntegratedWorkflow,
  renderWorkflowGraph,
} from "../../../static/js/dag-render.mjs";
import {
  WORKFLOW_DOM_CAPS,
  WORKFLOW_STYLESHEET,
  WORKFLOW_TABLE_ID,
  collectChildNodes,
  countDomElements,
  countDomNodes,
  ensureWorkflowStylesheet,
  mount,
  styles as workflowStyles,
} from "../../../static/js/views/workflow.mjs";

// --------------------------------------------------------------------------- fake DOM

function createFakeDocument() {
  const registry = new Map();
  const docListeners = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    defaultView: null,
  };

  function buildEvent(type, target, extra = {}) {
    const event = {
      type,
      target,
      defaultPrevented: false,
      propagationStopped: false,
      button: 0,
      ...extra,
    };
    event.preventDefault = () => {
      event.defaultPrevented = true;
    };
    event.stopPropagation = () => {
      event.propagationStopped = true;
    };
    return event;
  }

  function makeElement(tagName) {
    const el = {
      nodeType: 1,
      tagName: String(tagName).toUpperCase(),
      namespaceURI: null,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
      value: "",
      disabled: false,
      clientWidth: 960,
      clientHeight: 600,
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
    Object.defineProperty(el, "inert", {
      get() {
        return el._attrs.has("inert");
      },
      set(value) {
        if (value) {
          el._attrs.set("inert", "true");
        } else {
          el._attrs.delete("inert");
        }
      },
    });
    Object.defineProperty(el, "className", {
      get() {
        return el._attrs.get("class") || "";
      },
      set(value) {
        el._attrs.set("class", String(value));
      },
    });
    el.setAttribute = (name, value) => {
      const key = String(name);
      el._attrs.set(key, String(value));
      if (key === "id") {
        registry.set(String(value), el);
      }
      if (key === "disabled") {
        el.disabled = true;
      }
    };
    el.getAttribute = (name) => (el._attrs.has(String(name)) ? el._attrs.get(String(name)) : null);
    el.hasAttribute = (name) => el._attrs.has(String(name));
    el.removeAttribute = (name) => {
      const key = String(name);
      el._attrs.delete(key);
      if (key === "disabled") {
        el.disabled = false;
      }
    };
    el.appendChild = (child) => {
      if (!child) {
        return child;
      }
      if (child.parentNode && typeof child.parentNode.removeChild === "function") {
        child.parentNode.removeChild(child);
      }
      child.parentNode = el;
      el.childNodes.push(child);
      el._text = "";
      return child;
    };
    el.insertBefore = (child, reference) => {
      if (!reference) {
        return el.appendChild(child);
      }
      const existing = el.childNodes.indexOf(child);
      if (existing >= 0) {
        el.childNodes.splice(existing, 1);
        child.parentNode = null;
      }
      const index = el.childNodes.indexOf(reference);
      if (index < 0) {
        return el.appendChild(child);
      }
      el.childNodes.splice(index, 0, child);
      child.parentNode = el;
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
    el.dispatch = (type, extra = {}) => {
      const event = buildEvent(type, el, extra);
      let node = el;
      let guard = 0;
      while (node && !event.propagationStopped && guard < 64) {
        guard += 1;
        if (node === doc) {
          for (const handler of (docListeners.get(type) || []).slice()) {
            handler(event);
          }
          break;
        }
        if (node._listeners && typeof node._listeners.get === "function") {
          for (const handler of (node._listeners.get(type) || []).slice()) {
            handler(event);
            if (event.propagationStopped) {
              break;
            }
          }
        }
        node = node.parentNode || null;
      }
      return event;
    };
    el.focus = () => {
      doc.activeElement = el;
    };
    el.click = () => {
      el.focus();
      return el.dispatch("click");
    };
    el.contains = (node) => {
      if (node === el) {
        return true;
      }
      return el.childNodes.some((child) =>
        child && typeof child.contains === "function" ? child.contains(node) : child === node,
      );
    };
    el.querySelectorAll = () => [];
    return el;
  }

  doc.createElement = (tagName) => makeElement(tagName);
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
    if (typeof selector === "string" && (selector.includes("main") || selector.includes("body"))) {
      return doc.body;
    }
    return null;
  };
  doc.querySelectorAll = () => [];
  doc.addEventListener = (type, handler) => {
    if (!docListeners.has(type)) {
      docListeners.set(type, []);
    }
    docListeners.get(type).push(handler);
  };
  doc.removeEventListener = (type, handler) => {
    const list = docListeners.get(type);
    if (!list) {
      return;
    }
    const index = list.indexOf(handler);
    if (index >= 0) {
      list.splice(index, 1);
    }
  };
  doc.dispatch = (type, extra = {}) => {
    const event = buildEvent(type, extra.target || doc.body, extra);
    for (const handler of (docListeners.get(type) || []).slice()) {
      handler(event);
    }
    return event;
  };
  doc.listenerCount = (type) => (docListeners.get(type) || []).length;
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  doc.body.parentNode = doc.documentElement;
  doc.documentElement.parentNode = doc;
  return doc;
}

function collectChildren(root) {
  if (!root || !root.childNodes) {
    return [];
  }
  const collection = root.childNodes;
  if (Array.isArray(collection)) {
    return collection;
  }
  if (typeof collection === "string") {
    return [];
  }
  const out = [];
  if (typeof collection.length === "number" && Number.isFinite(collection.length)) {
    for (let index = 0; index < Math.max(0, Math.floor(collection.length)); index += 1) {
      let child = null;
      if (typeof collection.item === "function") {
        try {
          child = collection.item(index);
        } catch {
          child = null;
        }
      }
      if (child === null || child === undefined) {
        try {
          child = collection[index];
        } catch {
          child = null;
        }
      }
      if (child !== null && child !== undefined) {
        out.push(child);
      }
    }
    return out;
  }
  if (typeof Symbol !== "undefined" && typeof collection[Symbol.iterator] === "function") {
    try {
      return Array.from(collection);
    } catch {
      return out;
    }
  }
  return out;
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of collectChildren(root)) {
    walkElements(child, out);
  }
  return out;
}

function findAll(root, predicate) {
  return walkElements(root).filter(predicate);
}

function findByAttr(root, name, value) {
  return findAll(
    root,
    (el) => typeof el.getAttribute === "function" && el.getAttribute(name) === value,
  );
}

function findByRole(root, role) {
  return findByAttr(root, "data-role", role);
}

function findOneByRole(root, role) {
  return findByRole(root, role)[0] || null;
}

function collectByTag(root, tagName) {
  const target = String(tagName).toUpperCase();
  return findAll(root, (el) => el.tagName === target);
}

function textOf(root) {
  if (!root) {
    return "";
  }
  if (root.nodeType === 3) {
    return root.textContent || "";
  }
  const children = collectChildren(root);
  if (children.length > 0) {
    return children.map((child) => textOf(child)).join("");
  }
  return root.textContent || "";
}

/**
 * Non-Array array-like NodeList fake (length + item + numeric indexes) used to
 * exercise DOM traversal on real-browser-like NodeLists. It is not an Array,
 * has no Symbol.iterator, and still supports the array operations the fake DOM
 * helpers rely on for mutation.
 */
class NonArrayNodeList {
  constructor(items = []) {
    this._items = items;
  }
  get length() {
    return this._items.length;
  }
  item(index) {
    return index >= 0 && index < this._items.length ? this._items[index] : null;
  }
  push(value) {
    return this._items.push(value);
  }
  splice(...args) {
    return this._items.splice(...args);
  }
  indexOf(value) {
    return this._items.indexOf(value);
  }
  some(predicate) {
    return this._items.some(predicate);
  }
  map(mapper) {
    return this._items.map(mapper);
  }
  slice(...args) {
    return this._items.slice(...args);
  }
  filter(predicate) {
    return this._items.filter(predicate);
  }
}

function getIndexedChild(collection, index) {
  if (!collection) {
    return undefined;
  }
  if (typeof collection.item === "function") {
    try {
      return collection.item(index);
    } catch {
      // fall through
    }
  }
  try {
    return collection[index];
  } catch {
    return undefined;
  }
}

function wrapChildNodesNonArray(root, visited = new Set()) {
  if (!root || !root.childNodes || visited.has(root)) {
    return;
  }
  visited.add(root);
  const current = root.childNodes;
  const items = [];
  const length = typeof current.length === "number" ? Math.floor(current.length) : 0;
  for (let index = 0; index < length; index += 1) {
    const child = getIndexedChild(current, index);
    if (child !== null && child !== undefined) {
      items.push(child);
    }
  }
  if (!Array.isArray(current) && !(current instanceof NonArrayNodeList)) {
    // Already a non-array NodeList-like; still recurse into its children.
    for (const child of items) {
      wrapChildNodesNonArray(child, visited);
    }
    return;
  }
  const wrapper = new Proxy(new NonArrayNodeList(items), {
    get(target, prop, receiver) {
      if (typeof prop === "string" && /^\d+$/.test(prop)) {
        return target._items[Number(prop)];
      }
      return Reflect.get(target, prop, receiver);
    },
  });
  root.childNodes = wrapper;
  for (const child of items) {
    wrapChildNodesNonArray(child, visited);
  }
}

async function applySearchInput(handle, search, value, options = {}) {
  const opts = options && typeof options === "object" ? options : {};
  const before = handle.getState ? handle.getState() : null;
  if (opts.focus !== false) {
    search.focus();
  }
  search.value = value;
  search.dispatch("input");
  const filterHandle = handle.getFilterHandle ? handle.getFilterHandle() : null;
  if (filterHandle && typeof filterHandle.isScheduled === "function" && filterHandle.isScheduled()) {
    if (opts.flush === false) {
      return { pending: true, before };
    }
    filterHandle.flush();
    return { pending: false, before };
  }
  return { pending: false, before };
}

function regionText(root, role) {
  return findByRole(root, role).map((el) => textOf(el)).join(" ");
}

async function settle(rounds = 12) {
  for (let index = 0; index < rounds; index += 1) {
    await Promise.resolve();
  }
}

// --------------------------------------------------------------------------- fixtures

function freshness(state, reason, evidenceAt = null) {
  return {
    state,
    reason,
    evidence_at: evidenceAt,
    thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
  };
}

function makeNode(id, wave, status, freshnessValue, options = {}) {
  const gate =
    options.review_gate_summary || {
      wave_id: wave,
      gate_status: "PENDING",
      required_dimensions: ["code"],
      missing_dimensions: ["code"],
      failed_dimensions: [],
      effective_open_blocking_findings_count: 0,
    };
  return {
    id,
    title: options.title || `Task ${id}`,
    objective: options.objective !== undefined ? options.objective : "",
    wave,
    status,
    freshness: freshnessValue,
    agent_profile: options.agent_profile || "frontend-engineer",
    agent: options.agent !== undefined ? options.agent : "frontend-engineer",
    assignment_override: options.assignment_override || null,
    model: options.model !== undefined ? options.model : "provider/model#default",
    model_lock_version: options.model_lock_version !== undefined ? options.model_lock_version : 1,
    model_verification:
      options.model_verification !== undefined
        ? options.model_verification
        : "CONFIGURATION_VERIFIED",
    complexity: options.complexity || "medium",
    risk: options.risk || "medium",
    owned_paths: options.owned_paths || [`src/${id}.js`],
    depends_on: options.depends_on || [],
    dependents: options.dependents || [],
    testing_required: options.testing_required !== false,
    review_required: options.review_required !== false,
    attempts: options.attempts !== undefined ? options.attempts : status === "PENDING" ? 0 : 1,
    started_at: options.started_at || null,
    completed_at: options.completed_at || null,
    review_gate_summary: gate,
  };
}

function makeWorkflowData(options = {}) {
  const payload = options.payload || "";
  const suffix = payload ? ` ${payload}` : "";
  const nodes = [
    makeNode("T-001", "W1", "COMPLETED", freshness("COMPLETED", "task_completed_no_pending_gate", "2026-12-30T12:01:00+00:00"), {
      title: `Task T-001${suffix}`,
      objective: options.objectivePayload ? `Objective ${options.objectivePayload}` : "Objective for T-001",
      owned_paths: [`src/T-001.js${options.payload ? `?${options.payload}` : ""}`],
      depends_on: [],
      model_verification: "CONFIGURATION_VERIFIED",
      review_gate_summary: {
        wave_id: "W1",
        gate_status: "PASS",
        required_dimensions: ["code"],
        missing_dimensions: [],
        failed_dimensions: [],
        effective_open_blocking_findings_count: 0,
      },
    }),
    makeNode("T-002", "W1", "PENDING", freshness("WAITING", "pending_task"), {
      title: `Task T-002${suffix}`,
      agent_profile: "frontend-engineer",
      agent: "test-engineer",
      assignment_override: {
        from: "frontend-engineer",
        to: "test-engineer",
        reason: `Fixture profile substitution${suffix}`,
      },
      depends_on: ["T-001"],
    }),
    makeNode(
      "T-003",
      "W2",
      "IN_PROGRESS",
      freshness("ACTIVE", "fresh_evidence_within_active_ttl", "2026-12-30T12:04:52+00:00"),
      {
        title: `Task T-003${suffix}`,
        objective: "Implement active workflow work",
        model_verification: "VERIFIED",
        depends_on: ["T-001"],
        review_gate_summary: {
          wave_id: "W2",
          gate_status: "PENDING",
          required_dimensions: ["code", "testing"],
          missing_dimensions: ["testing"],
          failed_dimensions: [],
          effective_open_blocking_findings_count: 0,
        },
      },
    ),
    makeNode("T-004", "W2", "FAILED", freshness("FAILED", "task_failed", "2026-12-30T12:03:00+00:00"), {
      title: `Task T-004${suffix}`,
      model_verification: "UNVERIFIED",
      depends_on: ["T-003"],
      review_gate_summary: {
        wave_id: "W2",
        gate_status: "FAIL",
        required_dimensions: ["code", "testing"],
        missing_dimensions: ["testing"],
        failed_dimensions: ["code"],
        effective_open_blocking_findings_count: 1,
      },
    }),
  ];
  return {
    project_id: "demo",
    stage: "EXECUTING",
    plan_version: 2,
    approved_plan_version: 2,
    current_wave: "W2",
    has_plan: true,
    plan_status: "LOADED",
    empty_message: null,
    wave_order: ["W1", "W2"],
    nodes,
    edges: [
      { id: "task_dependency:T-001->T-002", source: "T-001", target: "T-002", kind: "task_dependency" },
      { id: "task_dependency:T-001->T-003", source: "T-001", target: "T-003", kind: "task_dependency" },
      { id: "task_dependency:T-003->T-004", source: "T-003", target: "T-004", kind: "task_dependency" },
    ],
    wave_edges: [{ source: "W1", target: "W2", kind: "wave_dependency" }],
    waves: [
      {
        id: "W1",
        objective: `Wave one foundation${suffix}`,
        status: "ACCEPTED",
        depends_on: [],
        task_ids: ["T-001", "T-002"],
        generation: 1,
        plan_review_gates: ["code"],
        required_dimensions: ["code"],
        gate_summary: {
          scope: "execution",
          plan_version: 2,
          wave: "W1",
          wave_generation: 1,
          round: null,
          required_dimensions: ["code"],
          dimensions: { code: { verdict: "PASS", review_ids: ["RV-001"] } },
          present_dimensions: ["code"],
          missing_dimensions: [],
          failed_dimensions: [],
          gate_status: "PASS",
          scoped_review_ids: ["RV-001"],
          scoped_open_findings: [],
          scoped_open_findings_count: 0,
          effective_open_blocking_findings: [],
          effective_open_blocking_findings_count: 0,
          effective_scope: "wave_id_wide_across_generations",
          derived: true,
        },
        is_current: false,
        started_at: "2026-12-30T12:00:00+00:00",
        accepted_at: "2026-12-30T12:01:00+00:00",
        agent_assignment_summary: {
          by_agent: { "frontend-engineer": 1, "test-engineer": 1 },
          by_profile: { "frontend-engineer": 2 },
          overrides: 1,
        },
      },
      {
        id: "W2",
        objective: `Wave two active work${suffix}`,
        status: "IN_PROGRESS",
        depends_on: ["W1"],
        task_ids: ["T-003", "T-004"],
        generation: 1,
        plan_review_gates: ["code", "testing"],
        required_dimensions: ["code", "testing"],
        gate_summary: {
          scope: "execution",
          plan_version: 2,
          wave: "W2",
          wave_generation: 1,
          round: null,
          required_dimensions: ["code", "testing"],
          dimensions: {
            code: { verdict: "FAIL", review_ids: ["RV-002"] },
            testing: { verdict: "MISSING", review_ids: [] },
          },
          present_dimensions: ["code"],
          missing_dimensions: ["testing"],
          failed_dimensions: ["code"],
          gate_status: "FAIL",
          scoped_review_ids: ["RV-002"],
          scoped_open_findings: [],
          scoped_open_findings_count: 1,
          effective_open_blocking_findings: [],
          effective_open_blocking_findings_count: 1,
          effective_scope: "wave_id_wide_across_generations",
          derived: true,
        },
        is_current: true,
        started_at: "2026-12-30T12:02:00+00:00",
        accepted_at: null,
        agent_assignment_summary: {
          by_agent: { "frontend-engineer": 1 },
          by_profile: { "frontend-engineer": 2 },
          overrides: 0,
        },
      },
    ],
    agent_assignments: [
      {
        task_id: "T-001",
        wave: "W1",
        agent_profile: "frontend-engineer",
        agent: "frontend-engineer",
        assignment_override: null,
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "CONFIGURATION_VERIFIED",
        status: "COMPLETED",
      },
      {
        task_id: "T-002",
        wave: "W1",
        agent_profile: "frontend-engineer",
        agent: "test-engineer",
        assignment_override: {
          from: "frontend-engineer",
          to: "test-engineer",
          reason: `Fixture profile substitution${suffix}`,
        },
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "CONFIGURATION_VERIFIED",
        status: "PENDING",
      },
      {
        task_id: "T-003",
        wave: "W2",
        agent_profile: "frontend-engineer",
        agent: "frontend-engineer",
        assignment_override: null,
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "VERIFIED",
        status: "IN_PROGRESS",
      },
      {
        task_id: "T-004",
        wave: "W2",
        agent_profile: "frontend-engineer",
        agent: "frontend-engineer",
        assignment_override: null,
        model: "provider/model#default",
        model_lock_version: 1,
        model_verification: "UNVERIFIED",
        status: "FAILED",
      },
    ],
    freshness_summary: {
      evaluated_at: "2026-12-30T12:05:00+00:00",
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      total_tasks: 4,
      counts: {
        ACTIVE: 1,
        WAITING: 1,
        IDLE: 0,
        COMPLETED: 1,
        FAILED: 1,
        BLOCKED: 0,
        REVIEWING: 0,
        STALE: 0,
        UNKNOWN: 0,
      },
    },
    derived: true,
    authority_note:
      "Derived workflow view from state.json and project config; authoritative lifecycle and gate enforcement remain in orchestration/orchctl.py.",
  };
}

function makeNoPlanWorkflow() {
  return {
    project_id: "demo",
    stage: "DISCOVERY",
    plan_version: 0,
    approved_plan_version: null,
    current_wave: null,
    has_plan: false,
    plan_status: "NO_PLAN",
    empty_message: "No plan is loaded for this project.",
    wave_order: [],
    nodes: [],
    edges: [],
    wave_edges: [],
    waves: [],
    agent_assignments: [],
    freshness_summary: {
      evaluated_at: "2026-12-30T12:05:00+00:00",
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
      total_tasks: 0,
      counts: {
        ACTIVE: 0,
        WAITING: 0,
        IDLE: 0,
        COMPLETED: 0,
        FAILED: 0,
        BLOCKED: 0,
        REVIEWING: 0,
        STALE: 0,
        UNKNOWN: 0,
      },
    },
    derived: true,
    authority_note:
      "Derived workflow view from state.json and project config; authoritative lifecycle and gate enforcement remain in orchestration/orchctl.py.",
  };
}

function makeReviewsData(options = {}) {
  const payload = options.payload || "";
  const suffix = payload ? ` ${payload}` : "";
  if (options.noReviews) {
    return {
      project_id: "demo",
      filters: { phase: null, wave: null, dimension: null, reviewer: null, verdict: null },
      reviews: [],
      review_count: 0,
      gate_summary: {
        planning: { gate_status: "PENDING", missing_dimensions: ["architecture"], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
        execution: [],
        final: { gate_status: "PENDING", missing_dimensions: ["user_acceptance"], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
      },
      derived: true,
      authoritative: false,
      authority_note:
        "Derived view; authoritative gate enforcement remains in orchestration/orchctl.py.",
      blocking_severities: ["Blocker", "High", "Mid"],
    };
  }
  return {
    project_id: "demo",
    filters: { phase: null, wave: null, dimension: null, reviewer: null, verdict: null },
    reviews: [
      {
        id: "RV-001",
        phase: "execution",
        reviewer: "ux-reviewer",
        dimension: "ux-ui",
        verdict: "PASS",
        summary: `Execution review summary${suffix}`,
        file: "REVIEWS/execution/ux-review.json",
        created_at: "2026-12-30T12:03:00+00:00",
        plan_version: 2,
        wave: "W1",
        wave_generation: 1,
        round: 1,
        findings: [],
      },
      {
        id: "RV-002",
        phase: "execution",
        reviewer: "code-reviewer",
        dimension: "code",
        verdict: "FAIL",
        summary: `Code review summary${suffix}`,
        file: "REVIEWS/execution/code-review.json",
        created_at: "2026-12-30T12:04:00+00:00",
        plan_version: 2,
        wave: "W2",
        wave_generation: 1,
        round: 1,
        findings: [
          {
            id: "F-001",
            review_id: "RV-002",
            severity: "High",
            category: "ux",
            description: `Finding description text${suffix}`,
            evidence: "drawer-viewport.cases.mjs",
            component: `T-003${suffix}`,
            fix: "Fix the issue.",
            acceptance: "Verified in tests.",
            status: "OPEN",
            resolution: null,
            resolved_at: null,
          },
        ],
      },
    ],
    review_count: 2,
    gate_summary: {
      planning: {
        gate_status: "PASS",
        required_dimensions: ["architecture"],
        missing_dimensions: [],
        failed_dimensions: [],
        effective_open_blocking_findings_count: 0,
      },
      execution: [
        { wave: "W1", gate_status: "PASS", missing_dimensions: [], failed_dimensions: [], effective_open_blocking_findings_count: 0 },
        { wave: "W2", gate_status: "FAIL", missing_dimensions: ["testing"], failed_dimensions: ["code"], effective_open_blocking_findings_count: 1 },
      ],
      final: {
        gate_status: "PENDING",
        required_dimensions: ["user_acceptance"],
        missing_dimensions: ["user_acceptance"],
        failed_dimensions: [],
        effective_open_blocking_findings_count: 1,
      },
    },
    derived: true,
    authoritative: false,
    authority_note:
      "Derived view; authoritative gate enforcement remains in orchestration/orchctl.py.",
    blocking_severities: ["Blocker", "High", "Mid"],
  };
}

function makeTaskDetail(taskId, options = {}) {
  const payload = options.payload || "";
  const suffix = payload ? ` ${payload}` : "";
  const isT002 = taskId === "T-002";
  const isT003 = taskId === "T-003";
  const detail = {
    id: taskId,
    title: `Fixture task ${taskId}${suffix}`,
    objective: `Implement ${taskId} behavior${suffix}`,
    description: `Detailed description for ${taskId}${suffix}`,
    expected_output: `Expected output ${taskId}${suffix}`,
    inputs: [`dashboard/static/js/dom.mjs`, `Input ${taskId}${suffix}`],
    acceptance_criteria: [`Acceptance criterion for ${taskId}`, `Payload remains inert${suffix}`],
    covers: ["FR-018", "FR-019", "NFR-005"],
    owned_paths: [`dashboard/static/js/views/workflow.mjs`, `generated/${payload || "safe"}/file.js`],
    depends_on: isT002 || isT003 ? ["T-001"] : [],
    dependents: taskId === "T-001" ? ["T-002", "T-003"] : taskId === "T-003" ? ["T-004"] : [],
    wave: taskId.startsWith("T-00") && Number(taskId.slice(2)) <= 2 ? "W1" : "W2",
    agent_profile: "frontend-engineer",
    agent: isT002 ? "test-engineer" : "frontend-engineer",
    assignment_override: isT002
      ? {
          from: "frontend-engineer",
          to: "test-engineer",
          reason: `Override reason${suffix}`,
        }
      : null,
    model: "provider/model#default",
    model_lock_version: 1,
    model_verification: isT003 ? "VERIFIED" : "CONFIGURATION_VERIFIED",
    complexity: "high",
    risk: "medium",
    testing_required: true,
    review_required: true,
    status: taskId === "T-004" ? "FAILED" : taskId === "T-001" ? "COMPLETED" : taskId === "T-002" ? "PENDING" : "IN_PROGRESS",
    freshness: isT003
      ? freshness("ACTIVE", "fresh_evidence_within_active_ttl", "2026-12-30T12:04:52+00:00")
      : taskId === "T-001"
        ? freshness("COMPLETED", "task_completed_no_pending_gate", "2026-12-30T12:01:00+00:00")
        : freshness("WAITING", "pending_task"),
    attempts: 1,
    started_at: "2026-12-30T12:00:00+00:00",
    completed_at: null,
    files_changed: [`dashboard/static/js/views/workflow.mjs`],
    deliverables: [`dashboard/static/js/views/workflow.mjs`],
    tests: [
      {
        command: "node --test dashboard/tests/frontend/node/workflow-view.test.mjs",
        exit_code: 0,
        summary: "Passed.",
        output: `Workflow output${suffix}`,
      },
    ],
    failure: null,
    summary: `Task delivery summary${suffix}`,
    notes: {
      findings: [`Finding note${suffix}`],
      risks: [`Risk note${suffix}`],
      assumptions: ["Node and browser test environments remain available."],
      dependencies: ["T-025", "T-026", "T-027"],
      recommended_next_actions: [`Review integration${suffix}`],
    },
    related_reviews: [
      {
        id: "RV-002",
        phase: "execution",
        reviewer: "code-reviewer",
        dimension: "code",
        verdict: "FAIL",
        summary: `Related review summary${suffix}`,
        file: "REVIEWS/execution/code-review.json",
        created_at: "2026-12-30T12:04:00+00:00",
        plan_version: 2,
        wave: "W2",
        wave_generation: 1,
        round: 1,
        findings: [
          {
            id: "F-001",
            review_id: "RV-002",
            severity: "High",
            category: "ux",
            description: `Related finding description${suffix}`,
            evidence: "workflow-view.cases.mjs",
            component: `T-003${suffix}`,
            fix: "Fix it.",
            acceptance: "Verified.",
            status: "OPEN",
            resolution: null,
            resolved_at: null,
          },
        ],
      },
    ],
    related_findings: [
      {
        id: "F-001",
        review_id: "RV-002",
        severity: "High",
        category: "ux",
        description: `Related finding description${suffix}`,
        evidence: "workflow-view.cases.mjs",
        component: `T-003${suffix}`,
        fix: "Fix it.",
        acceptance: "Verified.",
        status: "OPEN",
        resolution: null,
        resolved_at: null,
      },
    ],
    derived: true,
    authority_note:
      "Freshness and related scopes are derived views; canonical task state and orchctl gates remain authoritative.",
  };
  return { ...detail, ...(options.overrides || {}) };
}

function makeMockContext(options = {}) {
  const calls = { workflow: 0, reviews: 0, tasks: [] };
  let workflowData = options.workflowData || makeWorkflowData();
  let reviewsData = options.reviewsData || makeReviewsData();
  let workflowError = options.workflowError || null;
  let reviewsError = options.reviewsError || null;
  let taskDetails = options.taskDetails || {};
  let taskErrorOnce = options.taskErrorOnce === true;
  let firstTaskErrorCode = options.firstTaskErrorCode || "engine_degraded";
  let firstTaskErrorMessage = options.firstTaskErrorMessage || "Task detail unavailable";
  let revision = options.revision || `sha256:${"a".repeat(64)}`;
  const failedTasks = new Set();
  const stored = {};
  const loadedStyles = [];
  const announcements = [];

  const apiGetEnvelope = async (path) => {
    if (path === "/api/projects/demo/workflow") {
      calls.workflow += 1;
      if (workflowError) {
        throw workflowError;
      }
      const data = typeof workflowData === "function" ? workflowData() : workflowData;
      return {
        ok: true,
        data,
        error: null,
        generated_at: "2026-12-30T12:05:00+00:00",
        revision,
        status: 200,
      };
    }
    if (path === "/api/projects/demo/reviews") {
      calls.reviews += 1;
      if (reviewsError) {
        throw reviewsError;
      }
      const data = typeof reviewsData === "function" ? reviewsData() : reviewsData;
      return {
        ok: true,
        data,
        error: null,
        generated_at: "2026-12-30T12:05:00+00:00",
        revision,
        status: 200,
      };
    }
    throw new Error(`Unexpected envelope path: ${path}`);
  };

  const apiGet = async (path) => {
    calls.tasks.push(path);
    const match = /\/tasks\/([^/]+)$/.exec(path);
    const taskId = match ? match[1] : "";
    if (taskErrorOnce && !failedTasks.has(taskId)) {
      failedTasks.add(taskId);
      const error = new Error(firstTaskErrorMessage);
      error.code = firstTaskErrorCode;
      error.status = 503;
      throw error;
    }
    if (Object.prototype.hasOwnProperty.call(taskDetails, taskId)) {
      const entry = taskDetails[taskId];
      if (entry instanceof Error) {
        throw entry;
      }
      return typeof entry === "function" ? entry() : entry;
    }
    return makeTaskDetail(taskId);
  };

  const context = {
    projectId: "demo",
    revision,
    apiGet,
    apiGetEnvelope,
    loadStylesheet(href) {
      loadedStyles.push(href);
      return Promise.resolve(null);
    },
    getViewState() {
      return stored;
    },
    updateViewState(patch) {
      if (patch && typeof patch === "object") {
        Object.assign(stored, patch);
      }
    },
    announce(message) {
      announcements.push(String(message));
      return true;
    },
    viewportSize: options.viewportSize || { width: 1280, height: 800 },
    waveGroups: options.waveGroups,
    reducedMotion: typeof options.reducedMotion === "boolean" ? options.reducedMotion : true,
    renderBudget: options.renderBudget,
  };

  return {
    context,
    calls,
    loadedStyles,
    announcements,
    stored,
    setWorkflowData(next) {
      workflowData = next;
    },
    setReviewsData(next) {
      reviewsData = next;
    },
    setWorkflowError(next) {
      workflowError = next;
    },
    setReviewsError(next) {
      reviewsError = next;
    },
    setTaskDetails(next) {
      taskDetails = next;
    },
    setTaskErrorOnce(value, code, message) {
      taskErrorOnce = Boolean(value);
      if (code) {
        firstTaskErrorCode = code;
      }
      if (message) {
        firstTaskErrorMessage = message;
      }
    },
    setRevision(next) {
      revision = next;
      context.revision = next;
    },
  };
}

async function mountView(options = {}) {
  const doc = createFakeDocument();
  const container = doc.createElement("div");
  container.setAttribute("data-test", "workflow-container");
  doc.body.appendChild(container);
  const mock = makeMockContext(options);
  const context = { ...mock.context, ...(options.contextOverrides || {}) };
  const handle = await mount(container, context);
  return { doc, container, handle, mock };
}

function graphNodes(root) {
  return findByRole(root, "dag-node");
}

function graphEdges(root) {
  return findByRole(root, "dag-edge");
}

function taskRows(root) {
  return findByRole(root, "workflow-task-row");
}

function waveRows(root) {
  return findByRole(root, "workflow-wave-row");
}

function findNode(root, taskId) {
  return graphNodes(root).find((node) => node.getAttribute("data-task-id") === taskId) || null;
}

function findRow(root, taskId) {
  return taskRows(root).find((row) => row.getAttribute("data-task-id") === taskId) || null;
}

function findCollapseControl(root, id) {
  return (
    findByRole(root, "collapse-control").find(
      (el) =>
        el.getAttribute("data-wave-id") === id || el.getAttribute("data-group-id") === id,
    ) || null
  );
}

function perfNow() {
  return typeof globalThis !== "undefined" &&
    globalThis.performance &&
    typeof globalThis.performance.now === "function"
    ? globalThis.performance.now()
    : Date.now();
}

function roundMs(value) {
  return Math.round(Number(value || 0) * 1000) / 1000;
}

function medianMs(samples) {
  const sorted = samples.slice().sort((left, right) => left - right);
  if (sorted.length === 0) {
    return 0;
  }
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

// --------------------------------------------------------------------------- cases

export const cases = [
  {
    name: "workflow-view: mounts via shell API and renders SVG DAG, indicators, current wave, synchronized tables, legends and review summaries",
    async fn() {
      const { doc, container, handle, mock } = await mountView();
      assertEqual(mock.calls.workflow, 1, "workflow endpoint consumed through apiGetEnvelope");
      assertEqual(mock.calls.reviews, 1, "reviews endpoint consumed through apiGetEnvelope");
      assertIncludes(mock.loadedStyles, WORKFLOW_STYLESHEET, "workflow.css loaded through styles helper");
      assertIncludes(mock.loadedStyles, "/static/css/filters.css", "filters.css requested");
      assertIncludes(mock.loadedStyles, "/static/css/workflow-controls.css", "workflow-controls.css requested");
      assertDeepEqual(workflowStyles, [WORKFLOW_STYLESHEET], "view styles export");
      const ensurePromise = ensureWorkflowStylesheet(
        { loadStylesheet: (href) => { mock.loadedStyles.push(`ensure:${href}`); return Promise.resolve(null); } },
        doc,
      );
      await ensurePromise;
      assertIncludes(mock.loadedStyles, `ensure:${WORKFLOW_STYLESHEET}`, "ensureWorkflowStylesheet loads workflow.css");

      const root = handle.element;
      assertEqual(root.getAttribute("data-role"), "workflow-view", "view root role");
      assertEqual(root.getAttribute("aria-busy"), "false", "view not busy after load");
      assertEqual(container.getAttribute("aria-busy"), "false", "container aria-busy false");
      assertEqual(findByRole(root, "workflow-loading").length, 0, "loading panel removed after load");
      assertEqual(findByRole(root, "workflow-error").length, 0, "no error state");

      const svg = findOneByRole(root, "workflow-graph-svg");
      assertTrue(Boolean(svg), "native SVG graph rendered");
      assertEqual(svg.getAttribute("role"), "group", "svg group role");
      assertTrue(svg.getAttribute("aria-label") === null, "svg labelled by title/desc ids");
      assertTrue(Boolean(svg.getAttribute("aria-labelledby")), "svg aria-labelledby present");
      assertTrue(Boolean(svg.getAttribute("aria-describedby")), "svg aria-describedby present");
      assertIncludes(svg.getAttribute("viewBox"), "0", "viewBox set");
      assertEqual(svg.getAttribute("data-render-mode"), "full", "render mode full");
      assertEqual(svg.getAttribute("data-node-count"), "4", "node count attr");
      assertEqual(svg.getAttribute("data-edge-count"), "3", "edge count attr");
      assertEqual(svg.getAttribute("data-lane-count"), "2", "lane count attr");
      assertEqual(svg.getAttribute("data-semantic-zoom"), "detail", "semantic zoom detail at 100%");
      assertEqual(svg.getAttribute("data-current-wave"), "W2", "current wave attr");
      const svgTitle = collectByTag(svg, "title")[0];
      const svgDesc = collectByTag(svg, "desc")[0];
      assertIncludes(textOf(svgTitle), "current wave W2", "svg title carries current wave");
      assertIncludes(textOf(svgDesc), "not proof of parallel execution", "svg desc serialization note");
      assertIncludes(textOf(svgDesc), "not proven process liveness", "svg desc ACTIVE-not-liveness note");
      assertIncludes(textOf(svgDesc), "not provider-side attestation", "svg desc VERIFIED limitation");

      const lanes = findByRole(root, "dag-lane");
      assertEqual(lanes.length, 2, "two wave lanes");
      const w2Lane = lanes.find((lane) => lane.getAttribute("data-wave-id") === "W2");
      const w1Lane = lanes.find((lane) => lane.getAttribute("data-wave-id") === "W1");
      assertEqual(w2Lane.getAttribute("data-current"), "true", "current wave lane highlighted");
      assertEqual(w1Lane.getAttribute("data-current"), "false", "non-current lane not current");
      const laneLabels = findByRole(root, "dag-lane-label");
      assertEqual(laneLabels.length, 2, "lane labels rendered");
      const w2LaneLabel = laneLabels.find((el) => el.getAttribute("data-wave-id") === "W2");
      assertIncludes(textOf(w2LaneLabel), "CURRENT WAVE", "current wave textual marker");
      assertIncludes(regionText(root, "dag-lane-label"), "CURRENT WAVE", "visible current wave text");
      assertIncludes(regionText(root, "dag-lane-label"), "Gate failed", "visible wave gate text/icon");

      const nodes = graphNodes(root);
      assertEqual(nodes.length, 4, "four task nodes");
      const t001 = findNode(root, "T-001");
      const t002 = findNode(root, "T-002");
      const t003 = findNode(root, "T-003");
      const t004 = findNode(root, "T-004");
      for (const node of [t001, t002, t003, t004]) {
        assertTrue(Boolean(node), "expected node present");
        assertEqual(node.tagName, "RECT", "SVG node is native rect");
        assertEqual(node.getAttribute("role"), "button", "node button role");
        assertEqual(node.getAttribute("aria-roledescription"), "task node", "node role description");
        assertIncludes(node.getAttribute("data-focus-key"), "workflow:graph-node:", "node focus key");
        assertTrue(Boolean(node.getAttribute("title")), "node tooltip attribute present");
      }
      const t003Aria = t003.getAttribute("aria-label");
      assertIncludes(t003Aria, "Task T-003", "accessibility includes id/title");
      assertIncludes(t003Aria, "Freshness ACTIVE", "accessibility includes freshness state");
      assertIncludes(t003Aria, "fresh_evidence_within_active_ttl", "accessibility includes freshness reason code");
      assertIncludes(t003Aria, "Last evidence: 2026-12-30 12:04:52 UTC", "accessibility includes last evidence timestamp");
      assertIncludes(t003Aria, "not proven process liveness", "accessibility includes ACTIVE-not-liveness label");
      assertIncludes(t003Aria, "VERIFIED", "accessibility includes model verification");
      assertIncludes(t003Aria, "not provider-side attestation", "accessibility includes VERIFIED limitation");
      assertIncludes(t003Aria, "Review gate", "accessibility includes gate indicator");
      assertIncludes(t003Aria, "Agent profile frontend-engineer", "accessibility includes agent profile");
      assertIncludes(t003Aria, "Wave W2 (current wave)", "accessibility includes current wave");
      assertEqual(t003.getAttribute("data-freshness-state"), "ACTIVE", "node freshness data attr");
      assertEqual(t003.getAttribute("data-last-evidence"), "2026-12-30T12:04:52+00:00", "node last evidence data attr");
      assertIncludes(t003.getAttribute("title"), "Reason:", "tooltip includes freshness reason");
      assertIncludes(t003.getAttribute("title"), "Last evidence:", "tooltip includes last evidence");
      assertIncludes(t003.getAttribute("title"), "not proven process liveness", "tooltip includes limitation");
      const t002Aria = t002.getAttribute("aria-label");
      assertIncludes(t002Aria, "Override frontend-engineer → test-engineer", "override profile and assigned agent in aria");
      assertIncludes(t002Aria, "Fixture profile substitution", "override reason in aria");
      const t002Label = collectByTag(t002.parentNode, "text").find((el) => el.getAttribute("data-task-id") === "T-002");
      assertIncludes(textOf(t002Label), "override", "visual label marks override");
      const t003Label = collectByTag(svg, "text").find((el) => el.getAttribute("data-task-id") === "T-003");
      assertIncludes(textOf(t003Label), "◐", "visual label includes status icon");
      assertIncludes(textOf(t003Label), "ACTIVE", "visual label includes freshness state text");
      assertIncludes(textOf(t003Label), "gate", "visual label includes gate text");
      const t001Label = collectByTag(svg, "text").find((el) => el.getAttribute("data-task-id") === "T-001");
      assertIncludes(textOf(t001Label), "Task T-001", "detail visual label includes title");

      const edges = graphEdges(root);
      assertEqual(edges.length, 3, "three dependency edges");
      assertTrue(edges.every((edge) => edge.tagName === "PATH"), "edges are SVG path elements");
      assertEqual(findByRole(root, "dag-wave-edge").length, 1, "one wave dependency edge");

      const legend = findOneByRole(root, "workflow-legend");
      assertTrue(Boolean(legend), "legend rendered");
      const legendText = textOf(legend);
      assertIncludes(legendText, "not proof of parallel execution", "no false parallelism legend");
      assertIncludes(legendText, "Ownership mode serializes shared-tree writers", "shared-tree writer serialization legend");
      assertIncludes(legendText, "not proven process liveness", "ACTIVE-not-liveness legend");
      assertIncludes(legendText, "not provider-side attestation", "VERIFIED dispatch limitation legend");
      assertIncludes(legendText, "cannot schedule", "dashboard cannot schedule legend");
      assertIncludes(legendText, "Freshness states", "freshness legend heading");
      assertEqual(findByRole(root, "workflow-freshness-limitation").length, 1, "adjacent freshness limitation in graph section");
      assertIncludes(textOf(findOneByRole(root, "workflow-freshness-limitation")), "not proven process liveness", "graph limitation text");

      const table = root.ownerDocument.getElementById(WORKFLOW_TABLE_ID);
      assertTrue(Boolean(table), "accessible task table exists");
      assertEqual(table.getAttribute("data-role"), "workflow-task-table", "table role attr");
      assertEqual(table.getAttribute("role"), "grid", "table grid role");
      const caption = collectByTag(table, "caption")[0];
      assertIncludes(textOf(caption), "Accessible task table", "table caption");
      assertIncludes(textOf(caption), "Arrow keys", "table keyboard instructions in caption");
      const headers = collectByTag(table, "th").filter((cell) => cell.getAttribute("scope") === "col");
      assertEqual(headers.length, 13, "13 scoped column headers");
      assertTrue(headers.every((th) => th.getAttribute("role") === "columnheader"), "header roles");
      const rows = taskRows(root);
      assertEqual(rows.length, 4, "four synchronized table rows");
      const rowT001 = findRow(root, "T-001");
      const rowT002 = findRow(root, "T-002");
      const rowT003 = findRow(root, "T-003");
      const rowT004 = findRow(root, "T-004");
      assertEqual(rowT001.tagName, "TR", "row is table row");
      assertEqual(rowT001.getAttribute("role"), "row", "row role");
      assertEqual(rowT001.getAttribute("tabindex"), "0", "first row roving tabindex 0");
      assertEqual(rowT002.getAttribute("tabindex"), "-1", "other row roving tabindex -1");
      assertEqual(rowT001.getAttribute("aria-selected"), "false", "initial row selection false");
      const rowT003Text = textOf(rowT003);
      assertIncludes(rowT003Text, "T-003", "row task id");
      assertIncludes(rowT003Text, "Task T-003", "row title");
      assertIncludes(rowT003Text, "W2 (current wave)", "row wave current marker");
      assertIncludes(rowT003Text, "Active (fresh evidence)", "row freshness state text");
      assertIncludes(rowT003Text, "Reason: Fresh evidence within the active time window. (fresh_evidence_within_active_ttl)", "row freshness reason");
      assertIncludes(rowT003Text, "Last evidence: 2026-12-30 12:04:52 UTC", "row last evidence");
      const freshnessTd = collectByTag(rowT003, "td").find((td) => td.getAttribute("data-field") === "freshness");
      assertTrue(Boolean(freshnessTd), "freshness cell is a td");
      assertEqual(freshnessTd.getAttribute("role"), "gridcell", "freshness cell retains gridcell table-cell semantics");
      const freshnessStack = collectChildren(freshnessTd)[0];
      assertTrue(Boolean(freshnessStack), "freshness td has inner content wrapper");
      assertEqual(freshnessStack.getAttribute("class"), "wf-cell-stack", "td content wrapped in .wf-cell-stack");
      assertIncludes(rowT003Text, "not proven process liveness", "row adjacent ACTIVE-not-liveness limitation");
      assertIncludes(rowT003Text, "Verified (dispatch-level)", "row verification label");
      assertIncludes(rowT003Text, "not provider-side attestation", "row verification limitation");
      assertIncludes(rowT003Text, "Gate pending", "row gate label");
      assertIncludes(rowT003Text, "Missing: testing", "row gate missing dimension text");
      assertIncludes(rowT003Text, "Effective open blocking findings: 0", "row gate effective findings count");
      assertIncludes(rowT003Text, "Depends on: T-001", "row dependency edge column");
      assertIncludes(rowT003Text, "Dependents: T-004", "row dependents column");
      assertIncludes(rowT003Text, "Attempts: 1", "row flags column");
      const rowT004Text = textOf(rowT004);
      assertIncludes(rowT004Text, "Gate failed", "failed gate text/icon cue");
      assertIncludes(rowT004Text, "Failed: code", "failed dimension text");
      assertIncludes(rowT004Text, "Effective open blocking findings: 1", "blocking findings count");
      const rowT002Text = textOf(rowT002);
      assertIncludes(rowT002Text, "frontend-engineer → test-engineer", "override profile label");
      assertIncludes(rowT002Text, "Fixture profile substitution", "override reason text");
      const waveTable = root.ownerDocument.getElementById("workflow-wave-table");
      assertTrue(Boolean(waveTable), "wave table exists");
      const waveRowsAll = waveRows(root);
      assertEqual(waveRowsAll.length, 2, "two wave table rows");
      const waveW2 = waveRowsAll.find((row) => row.getAttribute("data-wave-id") === "W2");
      assertIncludes(textOf(waveW2), "W2 (current wave)", "wave table current wave text");
      assertIncludes(textOf(waveW2), "Depends on: W1", "wave dependency edge text");
      assertIncludes(textOf(waveW2), "Gate failed", "wave gate status text/icon");
      assertIncludes(textOf(waveW2), "Missing: testing", "wave missing dims");
      assertIncludes(textOf(waveW2), "Failed: code", "wave failed dims");
      assertIncludes(textOf(waveW2), "By profile:", "wave agent assignment summary");
      assertIncludes(textOf(findOneByRole(root, "workflow-table-limitations")), "not provider-side attestation", "verified limitation adjacent to table");
      assertIncludes(textOf(findOneByRole(root, "workflow-table-limitations")), "not proven process liveness", "freshness limitation adjacent to table");

      const reviewsText = textOf(findOneByRole(root, "workflow-reviews-section"));
      assertIncludes(reviewsText, "Reviews recorded: 2", "reviews count");
      assertIncludes(reviewsText, "Execution review summary", "review summary rendered");
      assertIncludes(reviewsText, "Code review summary", "second review rendered");
      assertIncludes(reviewsText, "Finding description text", "finding description rendered");
      assertIncludes(reviewsText, "Component: T-003", "finding component rendered");
      assertIncludes(reviewsText, "Derived review-gate summary", "derived gate label");
      assertIncludes(reviewsText, "authoritative gate enforcement remains in orchestration/orchctl.py", "authority note");
      assertIncludes(reviewsText, "Execution wave gates", "execution gate summary");

      const summaryText = textOf(findOneByRole(root, "workflow-summary-host"));
      assertIncludes(summaryText, "Current wave: W2", "summary current wave badge");
      assertIncludes(summaryText, "Task dependency edges", "summary edge count label");
      assertIncludes(summaryText, "Freshness counts", "summary freshness counts label");
      const graphRegion = findOneByRole(root, "workflow-graph-region");
      assertEqual(graphRegion.getAttribute("role"), "region", "graph region role");
      assertIncludes(graphRegion.getAttribute("aria-label"), "Scrollable workflow dependency graph", "graph region label");
      const skipLink = findOneByRole(root, "workflow-table-link");
      assertEqual(skipLink.getAttribute("href"), `#${WORKFLOW_TABLE_ID}`, "table skip link target");
      assertTrue(Boolean(handle.getRenderStats()), "render stats exposed");
      assertEqual(handle.getRenderStats().nodeCount, 4, "render stats node count");
      assertEqual(handle.getState().selection, null, "no initial selection");
      assertEqual(doc.listenerCount("keydown"), 0, "no document keydown listener before drawer opens");
    },
  },
  {
    name: "workflow-view: graph roving tabindex, Enter/Space selection, drawer details and focus containment/return at desktop and 320px",
    async fn() {
      for (const viewportSize of [{ width: 1280, height: 800 }, { width: 320, height: 800 }]) {
        const { doc, handle } = await mountView({ viewportSize });
        const root = handle.element;
        const svg = findOneByRole(root, "workflow-graph-svg");
        const nodes = graphNodes(root);
        assertEqual(nodes.length, 4, "nodes available for roving focus");
        assertEqual(nodes[0].getAttribute("tabindex"), "0", "first node roving tabindex 0");
        assertEqual(nodes[1].getAttribute("tabindex"), "-1", "other nodes tabindex -1");
        assertTrue(Boolean(svg.getAttribute("aria-activedescendant")), "aria-activedescendant set");
        assertEqual(svg.getAttribute("aria-activedescendant"), nodes[0].getAttribute("id"), "active descendant matches first node");
        nodes[0].focus();
        let keyEvent = nodes[0].dispatch("keydown", { key: "ArrowRight" });
        assertTrue(keyEvent.defaultPrevented, "ArrowRight handled on node");
        assertEqual(doc.activeElement, nodes[1], "ArrowRight moves roving focus to next node");
        assertEqual(nodes[1].getAttribute("tabindex"), "0", "next node tabindex 0");
        assertEqual(nodes[0].getAttribute("tabindex"), "-1", "previous node tabindex -1");
        assertEqual(svg.getAttribute("aria-activedescendant"), nodes[1].getAttribute("id"), "active descendant updates");
        nodes[1].dispatch("keydown", { key: "End" });
        assertEqual(doc.activeElement, nodes[3], "End focuses last node");
        nodes[3].dispatch("keydown", { key: "Home" });
        assertEqual(doc.activeElement, nodes[0], "Home focuses first node");
        nodes[0].dispatch("keydown", { key: "ArrowLeft" });
        assertEqual(doc.activeElement, nodes[0], "ArrowLeft clamps at first node");
        nodes[0].dispatch("keydown", { key: "ArrowUp" });
        assertEqual(doc.activeElement, nodes[0], "ArrowUp clamps at first node");
        nodes[0].dispatch("keydown", { key: "ArrowDown" });
        assertEqual(doc.activeElement, nodes[1], "ArrowDown moves next");
        nodes[0].focus();

        const openPromise = nodes[0].dispatch("keydown", { key: "Enter" });
        assertTrue(openPromise.defaultPrevented, "Enter handled on graph node");
        await settle();
        const drawer = findOneByRole(root, "task-drawer");
        const drawerShell = findByRole(root, "task-drawer")[0];
        assertTrue(Boolean(drawerShell), "drawer shell mounted");
        assertEqual(drawerShell.getAttribute("role"), "dialog", "drawer dialog role");
        assertEqual(drawerShell.getAttribute("aria-modal"), "true", "drawer aria-modal");
        assertEqual(drawerShell.hidden, false, "drawer visible after selection");
        assertEqual(handle.getState().drawerOpen, true, "drawer open state");
        assertEqual(handle.getState().selection, "T-001", "selection recorded");
        assertEqual(nodes[0].getAttribute("aria-pressed"), "true", "selected node aria-pressed");
        assertTrue(nodes[0].getAttribute("class").includes("is-selected"), "selected node class");
        const selectedEdges = graphEdges(root).filter((edge) => edge.getAttribute("data-selected") === "true");
        assertTrue(selectedEdges.length >= 2, "edges connected to selected node highlighted");
        const rowT001 = findRow(root, "T-001");
        assertEqual(rowT001.getAttribute("aria-selected"), "true", "selected node row synchronized");
        assertIncludes(textOf(findOneByRole(root, "workflow-selection-status")), "Selected task T-001", "selection status text");
        const detail = findOneByRole(root, "drawer-detail");
        assertTrue(Boolean(detail), "drawer detail rendered");
        const detailText = textOf(detail);
        assertIncludes(detailText, "Fixture task T-001", "drawer task title");
        assertIncludes(detailText, "Implement T-001 behavior", "drawer objective");
        assertIncludes(detailText, "Detailed description for T-001", "drawer description");
        assertIncludes(detailText, "Acceptance criterion for T-001", "drawer acceptance criteria");
        assertIncludes(detailText, "FR-018", "drawer covered requirements");
        assertIncludes(detailText, "dashboard/static/js/views/workflow.mjs", "drawer owned paths");
        assertIncludes(detailText, "Depends on", "drawer dependencies section");
        assertIncludes(detailText, "Dependents", "drawer dependents section");
        assertIncludes(detailText, "Agent profile", "drawer agent profile");
        assertIncludes(detailText, "Assignment override", "drawer override field");
        assertIncludes(detailText, "Model verification", "drawer model verification");
        assertIncludes(detailText, "Configuration and delegation checks matched the lock", "drawer configuration verification limitation");
        assertIncludes(detailText, "Freshness", "drawer freshness section");
        assertIncludes(detailText, "Reason:", "drawer freshness reason");
        assertIncludes(detailText, "Last evidence:", "drawer last evidence");
        assertIncludes(detailText, "not proven process liveness", "drawer freshness limitation");
        assertIncludes(detailText, "Related reviews and findings", "drawer related reviews/findings");
        assertIncludes(detailText, "Related review summary", "drawer related review summary");
        assertIncludes(detailText, "Related finding description", "drawer related finding description");
        assertIncludes(detailText, "Tests and failures", "drawer test results section");
        assertIncludes(detailText, "Files changed", "drawer files section");
        assertTrue(handle.getState().drawerOpen, "drawer remains open after details loaded");

        const graphSection = findOneByRole(root, "workflow-graph-section");
        assertEqual(graphSection.getAttribute("inert"), "true", "background graph inert while drawer open");
        assertEqual(graphSection.getAttribute("aria-hidden"), "true", "background graph aria-hidden while drawer open");
        assertEqual(doc.activeElement, handle.getDrawerHandle().getCloseButton(), "focus moved into drawer close button");
        const focusables = handle.getDrawerHandle().element
          ? Array.from(handle.getDrawerHandle().body.childNodes)
          : [];
        assertTrue(focusables.length > 0, "drawer body has content");
        const closeButton = handle.getDrawerHandle().getCloseButton();
        const depButtons = findByRole(findOneByRole(root, "drawer-detail") || root, "dependency-link");
        assertTrue(depButtons.length > 0, "dependency navigation controls present");
        assertEqual(doc.activeElement, closeButton, "initial focus on close button");
        const shiftTabEvent = doc.dispatch("keydown", { key: "Tab", shiftKey: true });
        assertTrue(shiftTabEvent.defaultPrevented, "Shift+Tab from first control is contained within drawer");
        assertTrue(drawerShell.contains(doc.activeElement), "focus stays inside drawer after Shift+Tab wrap");
        const tabEvent = doc.dispatch("keydown", { key: "Tab", shiftKey: false });
        assertTrue(tabEvent.defaultPrevented, "Tab from last control wraps within drawer");
        assertTrue(drawerShell.contains(doc.activeElement), "focus stays inside drawer after Tab wrap");
        const escapeEvent = doc.dispatch("keydown", { key: "Escape" });
        assertTrue(escapeEvent.defaultPrevented, "Escape handled by drawer");
        assertEqual(handle.getState().drawerOpen, false, "Escape closes drawer");
        assertEqual(drawerShell.hidden, true, "drawer hidden after Escape");
        assertEqual(graphSection.getAttribute("inert"), null, "background inert removed");
        assertEqual(doc.activeElement, findNode(root, "T-001"), "Escape returns focus to originating graph node");
        assertEqual(doc.listenerCount("keydown"), 0, "document keydown listener removed after close");

        // Dependency navigation opens the related task inside the drawer and updates selection.
        const t003 = findNode(root, "T-003");
        t003.focus();
        t003.dispatch("keydown", { key: " " });
        await settle();
        const detailT003 = findOneByRole(root, "drawer-detail");
        assertIncludes(textOf(detailT003), "Fixture task T-003", "Space selects T-003 and opens drawer");
        assertIncludes(textOf(detailT003), "not provider-side attestation", "drawer VERIFIED dispatch-level limitation");
        const t003Dep = findByRole(detailT003, "dependency-link").find((el) => el.getAttribute("data-task-id") === "T-001");
        assertTrue(Boolean(t003Dep), "T-003 dependency button navigates to T-001");
        t003Dep.click();
        await settle();
        const detailAfterNav = findOneByRole(root, "drawer-detail");
        assertIncludes(textOf(detailAfterNav), "Fixture task T-001", "dependency navigation loads T-001 in drawer");
        assertEqual(handle.getState().selection, "T-001", "dependency navigation updates selection");
        const closeControl = handle.getDrawerHandle().getCloseButton();
        closeControl.click();
        assertEqual(handle.getState().drawerOpen, false, "close control closes drawer");
        assertTrue(
          doc.activeElement === findNode(root, "T-003") || doc.activeElement === findRow(root, "T-003"),
          "close control returns focus to the originating task element",
        );
        handle.unmount();
        assertEqual(root.parentNode, null, "unmount removes view root");
      }
    },
  },
  {
    name: "workflow-view: table roving-tabindex/Arrow/Home/End/Enter/Space navigation and synchronized selection",
    async fn() {
      const { doc, handle } = await mountView();
      const root = handle.element;
      const table = root.ownerDocument.getElementById(WORKFLOW_TABLE_ID);
      assertEqual(table.getAttribute("role"), "grid", "table grid role");
      const rows = taskRows(root);
      assertEqual(rows.length, 4, "four rows");
      assertEqual(rows[0].getAttribute("tabindex"), "0", "first row roving tabindex");
      assertTrue(Boolean(table.getAttribute("aria-activedescendant")), "table aria-activedescendant set");
      const firstId = rows[0].getAttribute("id");
      assertEqual(table.getAttribute("aria-activedescendant"), firstId, "active descendant starts at first row");
      rows[0].focus();
      rows[0].dispatch("keydown", { key: "ArrowDown" });
      assertEqual(doc.activeElement, rows[1], "ArrowDown moves table focus");
      assertEqual(rows[1].getAttribute("tabindex"), "0", "row 2 tabindex 0");
      assertEqual(rows[0].getAttribute("tabindex"), "-1", "row 1 tabindex -1");
      assertEqual(table.getAttribute("aria-activedescendant"), rows[1].getAttribute("id"), "table active descendant updates");
      rows[1].dispatch("keydown", { key: "End" });
      assertEqual(doc.activeElement, rows[3], "End moves to last row");
      rows[3].dispatch("keydown", { key: "Home" });
      assertEqual(doc.activeElement, rows[0], "Home moves to first row");
      rows[0].dispatch("keydown", { key: "ArrowUp" });
      assertEqual(doc.activeElement, rows[0], "ArrowUp clamps at first row");
      rows[0].dispatch("keydown", { key: "ArrowLeft" });
      assertEqual(doc.activeElement, rows[0], "ArrowLeft clamps at first row");
      rows[0].dispatch("keydown", { key: "ArrowRight" });
      assertEqual(doc.activeElement, rows[1], "ArrowRight moves to next row");

      rows[0].focus();
      const spaceEvent = rows[0].dispatch("keydown", { key: " " });
      assertTrue(spaceEvent.defaultPrevented, "Space handled on table row");
      await settle();
      assertEqual(handle.getState().selection, "T-001", "Space selects table row task");
      assertEqual(handle.getState().drawerOpen, true, "Space opens task drawer");
      assertEqual(findNode(root, "T-001").getAttribute("aria-pressed"), "true", "graph node synchronized selected");
      assertEqual(findRow(root, "T-001").getAttribute("aria-selected"), "true", "table row selected");
      const drawer = handle.getDrawerHandle();
      assertIncludes(textOf(findOneByRole(root, "drawer-detail")), "Fixture task T-001", "drawer loaded T-001");
      doc.dispatch("keydown", { key: "Escape" });
      assertEqual(handle.getState().drawerOpen, false, "Escape closes table-opened drawer");
      assertEqual(doc.activeElement, findRow(root, "T-001"), "Escape returns focus to originating table row");

      const rowT002 = findRow(root, "T-002");
      rowT002.focus();
      const enterEvent = rowT002.dispatch("keydown", { key: "Enter" });
      assertTrue(enterEvent.defaultPrevented, "Enter handled on table row");
      await settle();
      assertEqual(handle.getState().selection, "T-002", "Enter selects T-002");
      assertIncludes(textOf(findOneByRole(root, "drawer-detail")), "Fixture task T-002", "drawer loaded T-002");
      assertIncludes(textOf(findOneByRole(root, "drawer-detail")), "frontend-engineer → test-engineer", "drawer shows override");
      doc.dispatch("keydown", { key: "Escape" });
      assertEqual(doc.activeElement, rowT002, "focus returns to T-002 row after Escape");

      const rowT003 = findRow(root, "T-003");
      rowT003.click();
      await settle();
      assertEqual(handle.getState().selection, "T-003", "row click selects T-003");
      assertEqual(handle.getState().drawerOpen, true, "row click opens drawer");
      doc.dispatch("keydown", { key: "Escape" });
      assertEqual(doc.activeElement, rowT003, "row click focus return");
      assertEqual(drawer.isOpen(), false, "drawer closed");
    },
  },
  {
    name: "workflow-view: filters synchronize graph/table counts, chips, clear and empty-result messaging and persist view state",
    async fn() {
      const { doc, handle, mock } = await mountView();
      const root = handle.element;
      const filtersHost = findOneByRole(root, "workflow-filters-host");
      assertTrue(Boolean(findOneByRole(root, "workflow-filters")), "filter component mounted");
      const search = findByAttr(filtersHost, "data-role", "filter-search")[0];
      assertTrue(Boolean(search), "search input present");
      await applySearchInput(handle, search, "T-003");
      assertEqual(graphNodes(root).length, 1, "graph filtered to matching node");
      assertEqual(taskRows(root).length, 1, "table filtered to matching node");
      assertEqual(findNode(root, "T-003") !== null, true, "matching node T-003 visible");
      assertIncludes(regionText(root, "filter-counts"), "1 of 4", "filter count text");
      assertIncludes(regionText(root, "filter-chip"), "Search: \"T-003\"", "active chip rendered");
      assertIncludes(JSON.stringify(mock.stored.filters), "T-003", "filters persisted to view state");

      const statusSelect = findByAttr(filtersHost, "data-role", "filter-select").find((el) => el.getAttribute("data-filter-key") === "status");
      assertTrue(Boolean(statusSelect), "status select present");
      statusSelect.value = "FAILED";
      statusSelect.dispatch("change");
      assertEqual(graphNodes(root).length, 0, "combined filters graph empty");
      assertEqual(taskRows(root).length, 0, "combined filters table empty");
      const graphEmpty = findOneByRole(root, "workflow-graph-empty");
      assertTrue(Boolean(graphEmpty), "graph filtered empty message");
      assertIncludes(textOf(graphEmpty), "No tasks match the active filters.", "graph filtered empty text");
      const tableEmpty = findOneByRole(root, "workflow-table-empty");
      assertTrue(Boolean(tableEmpty), "table filtered empty message");
      assertIncludes(textOf(tableEmpty), "No tasks match the active filters.", "table filtered empty text");
      assertTrue(Boolean(findOneByRole(root, "filter-empty-state")), "filter component empty message");
      assertIncludes(textOf(findOneByRole(root, "filter-empty-state")), "No tasks match the active filters.", "filter empty text");
      assertIncludes(JSON.stringify(mock.stored.filters), "FAILED", "status filter persisted");

      const clearAll = findOneByRole(filtersHost, "filter-clear-all");
      assertTrue(Boolean(clearAll), "clear all control present");
      clearAll.click();
      assertEqual(graphNodes(root).length, 4, "clear restores complete graph");
      assertEqual(taskRows(root).length, 4, "clear restores complete table");
      assertEqual(findByRole(root, "workflow-graph-empty").length, 0, "empty message removed");
      assertIncludes(regionText(root, "filter-counts"), "4 tasks", "counts restored");
      assertIncludes(JSON.stringify(mock.stored.filters), "\"query\":\"\"", "cleared filters persisted");

      // Chip removal restores just that filter dimension.
      await applySearchInput(handle, search, "T-00");
      assertEqual(taskRows(root).length, 4, "query matches all fixture tasks");
      const chipRemove = findOneByRole(filtersHost, "filter-chip-remove");
      assertTrue(Boolean(chipRemove), "chip remove control present");
      chipRemove.click();
      assertEqual(taskRows(root).length, 4, "all rows remain after removing query chip");
      assertEqual(findByRole(filtersHost, "filter-chip").length, 0, "chip removed");
      assertEqual(doc.activeElement, search, "focus returns to search control after chip removal");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "filter result synchronized in state");
      assertEqual(handle.getState().selection, null, "selection unchanged");
    },
  },
  {
    name: "workflow-view: viewport mouse/keyboard zoom, pan, fit and reset are bounded and preserve selection/filters",
    async fn() {
      const { doc, handle, mock } = await mountView({ viewportSize: { width: 960, height: 600 } });
      const root = handle.element;
      const svgNow = () => findOneByRole(root, "workflow-graph-svg");
      assertEqual(svgNow().getAttribute("data-zoom"), "1", "initial zoom 100%");
      const graphRegion = findOneByRole(root, "workflow-graph-region");
      const getToolbar = () => findOneByRole(root, "viewport-controls");
      const getViewportButton = (action) =>
        findByRole(getToolbar(), "viewport-control").find((btn) => btn.getAttribute("data-viewport-action") === action);

      // Select a task first; viewport changes must preserve selection and filters.
      const rowT003 = findRow(root, "T-003");
      rowT003.click();
      await settle();
      doc.dispatch("keydown", { key: "Escape" });
      assertEqual(handle.getState().selection, "T-003", "selection set before viewport operations");
      const search = findByAttr(findOneByRole(root, "workflow-filters-host"), "data-role", "filter-search")[0];
      await applySearchInput(handle, search, "T-00");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "filter applied before viewport operations");

      getViewportButton("zoom-in").click();
      assertTrue(Number(svgNow().getAttribute("data-zoom")) > 1, "zoom-in button increases zoom");
      assertIncludes(regionText(root, "viewport-status"), "Zoom", "viewport status updates");
      getViewportButton("zoom-out").click();
      getViewportButton("fit").click();
      const fitZoom = Number(svgNow().getAttribute("data-zoom"));
      assertTrue(fitZoom >= 0.25 && fitZoom <= 3, "fit zoom within bounds");
      getViewportButton("reset").click();
      assertEqual(svgNow().getAttribute("data-zoom"), "1", "reset restores 100% zoom");
      assertEqual(svgNow().getAttribute("data-pan-x"), "0", "reset restores pan x 0");
      assertEqual(svgNow().getAttribute("data-pan-y"), "0", "reset restores pan y 0");

      // Keyboard shortcuts on the viewport toolbar.
      const toolbar = getToolbar();
      const plus = toolbar.dispatch("keydown", { key: "+", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      assertTrue(plus.defaultPrevented, "toolbar + shortcut handled");
      assertTrue(Number(svgNow().getAttribute("data-zoom")) > 1, "keyboard + zooms in");
      getToolbar().dispatch("keydown", { key: "-", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      getToolbar().dispatch("keydown", { key: "F", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      assertTrue(Number(svgNow().getAttribute("data-zoom")) >= 0.25 && Number(svgNow().getAttribute("data-zoom")) <= 3, "keyboard F fit bounded");
      getToolbar().dispatch("keydown", { key: "0", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      assertEqual(handle.getState().viewport.zoom, 1, "keyboard 0 resets zoom");
      const beforePan = Number(svgNow().getAttribute("data-pan-x"));
      getToolbar().dispatch("keydown", { key: "ArrowLeft", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      const afterPan = Number(svgNow().getAttribute("data-pan-x"));
      assertTrue(afterPan !== beforePan, "keyboard ArrowLeft pans viewport");

      // Graph region keyboard shortcuts also work when the region itself is focused.
      graphRegion.focus();
      const zoomBeforeRegionKey = Number(svgNow().getAttribute("data-zoom"));
      graphRegion.dispatch("keydown", { key: "+", shiftKey: false, ctrlKey: false, metaKey: false, altKey: false });
      assertTrue(Number(svgNow().getAttribute("data-zoom")) > zoomBeforeRegionKey, "graph-region + zooms");

      // Repeated zoom clamps at 0.25x..3x.
      for (let index = 0; index < 25; index += 1) {
        const zoomIn = getViewportButton("zoom-in");
        if (zoomIn && zoomIn.getAttribute("aria-disabled") !== "true") {
          zoomIn.click();
        }
      }
      assertEqual(handle.getState().viewport.zoom, 3, "zoom clamps at 3x");
      const maxZoomButton = getViewportButton("zoom-in");
      assertEqual(maxZoomButton.getAttribute("aria-disabled"), "true", "zoom-in disabled at max");
      for (let index = 0; index < 30; index += 1) {
        const zoomOut = getViewportButton("zoom-out");
        if (zoomOut && zoomOut.getAttribute("aria-disabled") !== "true") {
          zoomOut.click();
        }
      }
      assertEqual(handle.getState().viewport.zoom, 0.25, "zoom clamps at 0.25x");
      const minZoomButton = getViewportButton("zoom-out");
      assertEqual(minZoomButton.getAttribute("aria-disabled"), "true", "zoom-out disabled at min");
      getViewportButton("reset").click();

      // Wheel zoom prevents page scroll and preserves selection/filters.
      const wheelEvent = {
        deltaY: -100,
        clientX: 200,
        clientY: 150,
        defaultPrevented: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
      };
      const wheelResult = graphRegion.dispatch("wheel", wheelEvent);
      assertTrue(wheelResult.defaultPrevented, "wheel event prevents page scroll");
      assertEqual(handle.getState().viewport.selection, "T-003", "wheel preserves selection");
      assertTrue(Number(svgNow().getAttribute("data-zoom")) > 1, "wheel zoom changes viewport");

      // Drag pan updates bounded pan and suppresses accidental node activation.
      const beforeDragPan = handle.getState().viewport.panX;
      const down = graphRegion.dispatch("pointerdown", { clientX: 100, clientY: 100, pointerId: 1, button: 0 });
      down.preventDefault();
      graphRegion.dispatch("pointermove", { clientX: 140, clientY: 130, pointerId: 1 });
      graphRegion.dispatch("pointerup", { clientX: 140, clientY: 130, pointerId: 1 });
      assertTrue(handle.getState().viewport.panX !== beforeDragPan, "drag pan changes pan");
      assertEqual(handle.getState().viewport.selection, "T-003", "drag pan preserves selection");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "drag pan preserves filters");
      const t001 = findNode(root, "T-001");
      t001.click();
      await settle();
      assertEqual(handle.getState().selection, "T-003", "post-drag click does not activate a node");
      graphRegion.dispatch("pointerdown", { clientX: 50, clientY: 50, pointerId: 2, button: 0 });
      graphRegion.dispatch("pointerup", { clientX: 50, clientY: 50, pointerId: 2 });
      t001.click();
      await settle();
      assertEqual(handle.getState().selection, "T-001", "click activates node after fresh non-drag gesture");
      doc.dispatch("keydown", { key: "Escape" });
      assertTrue(handle.getState().viewport.zoom >= 0.25 && handle.getState().viewport.zoom <= 3, "viewport zoom bounded");
      assertTrue(Boolean(mock.stored.viewport) && Number.isFinite(mock.stored.viewport.zoom), "viewport persisted in view state");
    },
  },
  {
    name: "workflow-view: collapse/expand waves and groups preserves selection/filters and renders placeholders",
    async fn() {
      const { handle } = await mountView({
        waveGroups: [{ id: "G1", label: "Foundation", waveIds: ["W1", "W2"] }],
      });
      const root = handle.element;
      assertEqual(graphNodes(root).length, 4, "all nodes initially");
      assertEqual(taskRows(root).length, 4, "complete table remains available");
      const groupControl = findCollapseControl(root, "G1");
      assertTrue(Boolean(groupControl), "group collapse control present");
      assertEqual(groupControl.getAttribute("aria-expanded"), "true", "group expanded initially");
      assertEqual(groupControl.getAttribute("aria-controls"), "dag-group-G1", "group aria-controls");

      const w1Control = findCollapseControl(root, "W1");
      assertTrue(Boolean(w1Control), "wave W1 collapse control present");
      assertEqual(w1Control.getAttribute("aria-expanded"), "true", "W1 expanded initially");
      w1Control.click();
      assertEqual(graphNodes(root).length, 2, "collapsing W1 hides its two nodes");
      assertEqual(findNode(root, "T-001"), null, "T-001 hidden in collapsed wave");
      assertEqual(findNode(root, "T-003") !== null, true, "W2 nodes remain visible");
      assertEqual(taskRows(root).length, 4, "table remains complete while graph collapses");
      const collapsedW1 = findCollapseControl(root, "W1");
      assertEqual(collapsedW1.getAttribute("aria-expanded"), "false", "W1 aria-expanded false");
      assertIncludes(textOf(collapsedW1), "Expand wave W1", "W1 control label switches to expand");
      const placeholders = findByRole(root, "dag-collapsed-placeholder");
      assertTrue(placeholders.length >= 1, "collapsed placeholder rendered");
      assertIncludes(regionText(root, "dag-collapsed-placeholder-label"), "2 tasks collapsed", "placeholder task count");
      assertEqual(handle.getState().selection, null, "selection remains empty");
      assertTrue(Boolean(handle.getState().collapse.waves.includes("W1")), "collapse state tracks W1");

      // Selecting a task then collapsing its wave keeps selection, notes hidden status, table still shows row.
      findRow(root, "T-002").click();
      await settle();
      const drawer = handle.getDrawerHandle();
      drawer.close({ restoreFocus: false });
      assertEqual(handle.getState().selection, "T-002", "selection preserved before collapse");
      const w1Expanded = findCollapseControl(root, "W1");
      w1Expanded.click();
      assertEqual(graphNodes(root).length, 4, "W1 expanded again");
      assertEqual(findByRole(root, "dag-collapsed-placeholder").length, 0, "placeholder removed on expand");
      assertEqual(handle.getState().selection, "T-002", "expand preserves selection");
      const w1Again = findCollapseControl(root, "W1");
      w1Again.click();
      assertEqual(handle.getState().selection, "T-002", "collapse preserves selection");
      assertIncludes(textOf(findOneByRole(root, "workflow-selection-status")), "hidden in the graph", "selection status notes collapse hiding");
      assertEqual(findRow(root, "T-002").getAttribute("aria-selected"), "true", "selected table row still highlighted");

      // Collapse the whole group to render the group placeholder and remove wave buttons for hidden lanes.
      const groupCollapse = findCollapseControl(root, "G1");
      groupCollapse.click();
      assertEqual(graphNodes(root).length, 0, "collapsed group hides all nodes");
      assertEqual(findByRole(root, "dag-collapsed-placeholder").length >= 1, true, "group placeholder rendered");
      assertIncludes(regionText(root, "dag-collapsed-placeholder-label"), "2 waves collapsed", "group placeholder text");
      const collapsedGroupControl = findCollapseControl(root, "G1");
      assertEqual(collapsedGroupControl.getAttribute("aria-expanded"), "false", "group aria-expanded false");
      assertEqual(findCollapseControl(root, "W1"), null, "wave controls inside collapsed group omitted");
      assertEqual(taskRows(root).length, 4, "table still complete under group collapse");
      collapsedGroupControl.click();
      assertEqual(graphNodes(root).length, 2, "expanding group restores W1 collapsed graph state");
      const groupAfterExpand = findCollapseControl(root, "G1");
      assertEqual(groupAfterExpand.getAttribute("aria-expanded"), "true", "group expanded again");
      assertEqual(handle.getState().collapse.groups.length, 0, "group collapse cleared");
    },
  },
  {
    name: "workflow-view: SSE refresh preserves selection, filters, positions, focus and open drawer; updates statuses in place",
    async fn() {
      const { doc, handle, mock } = await mountView();
      const root = handle.element;
      const search = findByAttr(findOneByRole(root, "workflow-filters-host"), "data-role", "filter-search")[0];
      await applySearchInput(handle, search, "T-00");
      search.focus();
      assertEqual(doc.activeElement, search, "filter input focused");
      const nodeBefore = findNode(root, "T-003");
      const posBefore = {
        x: nodeBefore.getAttribute("x"),
        y: nodeBefore.getAttribute("y"),
        width: nodeBefore.getAttribute("width"),
        height: nodeBefore.getAttribute("height"),
      };
      findRow(root, "T-003").click();
      await settle();
      assertEqual(handle.getState().selection, "T-003", "T-003 selected");
      assertEqual(handle.getState().drawerOpen, true, "drawer open before refresh");
      const closeButton = handle.getDrawerHandle().getCloseButton();
      assertEqual(doc.activeElement, closeButton, "focus in drawer before refresh");
      const revisionBefore = handle.getState().revision;
      assertIncludes(revisionBefore, "sha256:", "initial revision tracked");

      const nextWorkflow = makeWorkflowData();
      const t003 = nextWorkflow.nodes.find((node) => node.id === "T-003");
      t003.status = "COMPLETED";
      t003.freshness = freshness("COMPLETED", "task_completed_no_pending_gate", "2026-12-30T12:04:59+00:00");
      t003.title = "Task T-003 updated";
      mock.setWorkflowData(nextWorkflow);
      const nextRevision = `sha256:${"b".repeat(64)}`;
      mock.setRevision(nextRevision);
      const refreshResult = await handle.refresh({ revision: nextRevision, changedDomains: ["tasks"] });
      assertEqual(refreshResult.ok, true, "refresh succeeded");
      assertEqual(mock.calls.workflow, 2, "refresh refetched workflow");
      assertEqual(mock.calls.reviews, 2, "refresh refetched reviews");
      const nodeAfter = findNode(root, "T-003");
      assertTrue(Boolean(nodeAfter), "T-003 still visible after refresh");
      assertEqual(nodeAfter.getAttribute("data-status"), "COMPLETED", "status updated in graph");
      assertEqual(nodeAfter.getAttribute("data-freshness-state"), "COMPLETED", "freshness updated in graph");
      assertEqual(nodeAfter.getAttribute("x"), posBefore.x, "x position stable across refresh");
      assertEqual(nodeAfter.getAttribute("y"), posBefore.y, "y position stable across refresh");
      assertEqual(nodeAfter.getAttribute("width"), posBefore.width, "width stable across refresh");
      assertEqual(nodeAfter.getAttribute("height"), posBefore.height, "height stable across refresh");
      assertIncludes(textOf(findRow(root, "T-003")), "Task T-003 updated", "table updated in place");
      assertEqual(handle.getState().selection, "T-003", "selection preserved across refresh");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "filters preserved across refresh");
      assertEqual(search.value, "T-00", "filter control value preserved");
      assertEqual(handle.getState().drawerOpen, true, "drawer stays open across refresh");
      assertEqual(findByRole(root, "task-drawer")[0].hidden, false, "drawer remains visible");
      assertEqual(doc.activeElement, closeButton, "focus not stolen from drawer during refresh");
      assertEqual(handle.getState().revision, nextRevision, "revision updated");
      assertIncludes(JSON.stringify(mock.stored), nextRevision, "revision persisted to view state");

      // Close drawer and verify focus restoration for graph node during a later refresh.
      doc.dispatch("keydown", { key: "Escape" });
      await settle();
      const nodeForFocus = findNode(root, "T-001");
      nodeForFocus.focus();
      assertEqual(doc.activeElement, nodeForFocus, "node focused before refresh");
      const nextNextRevision = `sha256:${"c".repeat(64)}`;
      mock.setRevision(nextNextRevision);
      const refreshed = await handle.refresh({ revision: nextNextRevision, changedDomains: ["tasks"] });
      assertEqual(refreshed.ok, true, "second refresh succeeded");
      const nodeAfterFocus = findNode(root, "T-001");
      assertTrue(nodeAfterFocus !== null, "T-001 visible after second refresh");
      assertEqual(doc.activeElement, nodeAfterFocus, "focus restored to rebuilt graph node without focus steal");
      assertTrue(handle.getState().selection === "T-003", "selection still preserved after second refresh");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "filters still preserved after second refresh");

      // Filter input focus survives a refresh triggered while typing.
      search.focus();
      const thirdRevision = `sha256:${"d".repeat(64)}`;
      mock.setRevision(thirdRevision);
      await handle.refresh({ revision: thirdRevision, changedDomains: ["tasks"] });
      assertEqual(doc.activeElement, search, "filter input focus preserved across refresh");
      assertEqual(search.value, "T-00", "filter input value unchanged");
      assertEqual(handle.getState().selection, "T-003", "selection preserved after filter-focused refresh");
    },
  },
  {
    name: "workflow-view: optional SSE client refetch updates data, preserves selection/filters/focus and cleans up on unmount",
    async fn() {
      let capturedFactory = null;
      let started = false;
      let stopped = false;
      const connectionStates = [];
      const { doc, handle, mock } = await mountView({
        contextOverrides: {
          enableSse: true,
          setConnectionState(next) {
            connectionStates.push(next);
          },
          createSseClient(projectId, options) {
            capturedFactory = { projectId, options };
            return {
              start() {
                started = true;
                if (typeof options.onStatusChange === "function") {
                  options.onStatusChange({ state: "connected" });
                }
              },
              stop() {
                stopped = true;
              },
              getStatus() {
                return "connected";
              },
            };
          },
        },
      });
      assertEqual(started, true, "SSE client started");
      assertTrue(Boolean(capturedFactory), "SSE factory invoked");
      assertEqual(capturedFactory.projectId, "demo", "SSE scoped to project");
      assertEqual(typeof capturedFactory.options.onRefetch, "function", "onRefetch wired");
      assertEqual(typeof capturedFactory.options.onStatusChange, "function", "onStatusChange wired");
      assertEqual(handle.getConnectionState(), "connected", "connection status reflected");
      assertTrue(connectionStates.includes("connected"), "shell connection state updated");

      const root = handle.element;
      const search = findByAttr(findOneByRole(root, "workflow-filters-host"), "data-role", "filter-search")[0];
      await applySearchInput(handle, search, "T-00");
      findRow(root, "T-003").click();
      await settle();
      assertEqual(handle.getState().selection, "T-003", "SSE test selection set");
      assertEqual(handle.getState().drawerOpen, true, "SSE test drawer open");
      const closeButton = handle.getDrawerHandle().getCloseButton();
      assertEqual(doc.activeElement, closeButton, "focus inside drawer before SSE refetch");
      const nextWorkflow = makeWorkflowData();
      const t003 = nextWorkflow.nodes.find((node) => node.id === "T-003");
      t003.status = "COMPLETED";
      t003.freshness = freshness("COMPLETED", "task_completed_no_pending_gate", "2026-12-30T12:04:59+00:00");
      mock.setWorkflowData(nextWorkflow);
      const nextRevision = `sha256:${"8".repeat(64)}`;
      mock.setRevision(nextRevision);
      const sseRefreshCallback = capturedFactory.options.onRefetch;
      const refreshResult = await sseRefreshCallback({
        reason: "state_changed",
        revision: nextRevision,
        changedDomains: ["tasks"],
      });
      assertEqual(refreshResult.ok, true, "SSE refetch succeeded");
      assertEqual(findNode(root, "T-003").getAttribute("data-status"), "COMPLETED", "SSE refetch updates graph");
      assertEqual(handle.getState().selection, "T-003", "SSE refetch preserves selection");
      assertEqual(handle.getState().filterResult.matchedCount, 4, "SSE refetch preserves filters");
      assertEqual(handle.getState().drawerOpen, true, "SSE refetch keeps drawer open");
      assertEqual(doc.activeElement, closeButton, "SSE refetch does not steal focus");
      assertEqual(handle.getState().revision, nextRevision, "SSE refetch updates revision");

      handle.unmount();
      assertEqual(stopped, true, "SSE client stopped on unmount");
      assertTrue(connectionStates.includes("idle"), "shell connection reset to idle on unmount");
    },
  },
  {
    name: "workflow-view: loading/aria-busy, initial error/retry, refresh error notice and no-plan empty state",
    async fn() {
      // Deferred initial loading state.
      const docLoading = createFakeDocument();
      const containerLoading = docLoading.createElement("div");
      docLoading.body.appendChild(containerLoading);
      let resolveWorkflow = null;
      let resolveReviews = null;
      const deferredWorkflow = new Promise((resolve) => {
        resolveWorkflow = resolve;
      });
      const deferredReviews = new Promise((resolve) => {
        resolveReviews = resolve;
      });
      const loadingContext = {
        projectId: "demo",
        apiGetEnvelope(path) {
          if (path.endsWith("/workflow")) {
            return deferredWorkflow;
          }
          return deferredReviews;
        },
        apiGet: async () => makeTaskDetail("T-001"),
        loadStylesheet: () => Promise.resolve(null),
        viewportSize: { width: 960, height: 600 },
      };
      const mountPromise = mount(containerLoading, loadingContext);
      await Promise.resolve();
      await Promise.resolve();
      const loadingRoot = containerLoading.childNodes[0];
      assertTrue(Boolean(loadingRoot), "root mounted before data resolves");
      assertEqual(loadingRoot.getAttribute("aria-busy"), "true", "aria-busy true while loading");
      assertTrue(Boolean(findOneByRole(loadingRoot, "workflow-loading")), "loading panel visible");
      assertEqual(findOneByRole(loadingRoot, "workflow-loading").getAttribute("role"), "status", "loading status role");
      assertIncludes(textOf(findOneByRole(loadingRoot, "workflow-loading")), "Loading workflow", "loading text");
      resolveWorkflow({
        ok: true,
        data: makeWorkflowData(),
        error: null,
        generated_at: "2026-12-30T12:05:00+00:00",
        revision: `sha256:${"e".repeat(64)}`,
        status: 200,
      });
      resolveReviews({
        ok: true,
        data: makeReviewsData(),
        error: null,
        generated_at: "2026-12-30T12:05:00+00:00",
        revision: `sha256:${"e".repeat(64)}`,
        status: 200,
      });
      const loadingHandle = await mountPromise;
      assertEqual(loadingRoot.getAttribute("aria-busy"), "false", "aria-busy false after load");
      assertEqual(findByRole(loadingRoot, "workflow-loading").length, 0, "loading state removed");
      loadingHandle.unmount();

      // Initial error with sanitized message, retry control and successful retry.
      const failing = Object.assign(new Error("Engine unavailable /home/secret ses_CANARY token=abc"), {
        code: "engine_degraded",
        status: 503,
      });
      const first = await mountView({ workflowError: failing, reviewsError: failing });
      const rootFirst = first.handle.element;
      const errorPanel = findOneByRole(rootFirst, "workflow-error");
      assertTrue(Boolean(errorPanel), "initial error panel rendered");
      assertEqual(errorPanel.getAttribute("role"), "alert", "error role alert");
      assertEqual(errorPanel.getAttribute("data-error-code"), "engine_degraded", "error code preserved");
      assertIncludes(textOf(errorPanel), "Workflow unavailable", "error title");
      assertFalse(textOf(errorPanel).includes("/home/secret"), "absolute path sanitized");
      assertFalse(textOf(errorPanel).includes("ses_CANARY"), "session id sanitized");
      assertIncludes(textOf(errorPanel), "token=<redacted>", "token assignment redacted");
      assertEqual(first.handle.getState().bodyHidden, true, "body hidden on initial error");
      assertEqual(rootFirst.getAttribute("aria-busy"), "false", "aria-busy false after error");
      const retryButton = findByRole(errorPanel, "workflow-retry")[0];
      assertTrue(Boolean(retryButton), "error retry control present");
      assertEqual(retryButton.tagName, "BUTTON", "retry is a button");
      assertEqual(retryButton.getAttribute("type"), "button", "retry type button");
      first.mock.setWorkflowError(null);
      first.mock.setReviewsError(null);
      first.mock.setRevision(`sha256:${"f".repeat(64)}`);
      retryButton.click();
      await settle(20);
      assertEqual(first.mock.calls.workflow, 2, "retry refetched workflow");
      assertEqual(first.mock.calls.reviews, 2, "retry refetched reviews");
      assertEqual(findByRole(rootFirst, "workflow-error").length, 0, "error removed after retry success");
      assertEqual(graphNodes(rootFirst).length, 4, "graph rendered after retry");
      assertEqual(findOneByRole(rootFirst, "workflow-body").hidden, false, "body visible after retry");
      assertEqual(rootFirst.getAttribute("aria-busy"), "false", "aria-busy false after retry");

      // Refresh error keeps existing data and offers retry that clears the error.
      first.mock.setWorkflowError(Object.assign(new Error("refresh failed with token=abc"), { code: "engine_timeout", status: 503 }));
      const refreshFail = await first.handle.refresh({ revision: `sha256:${"1".repeat(64)}` });
      assertEqual(refreshFail.ok, false, "refresh error reported");
      assertEqual(refreshFail.preserved, true, "refresh error preserves previous data");
      assertEqual(graphNodes(rootFirst).length, 4, "graph remains after refresh error");
      const notice = findOneByRole(rootFirst, "workflow-error");
      assertTrue(Boolean(notice), "refresh error notice rendered");
      assertFalse(textOf(notice).includes("token=abc"), "refresh error sanitized");
      first.mock.setWorkflowError(null);
      first.mock.setRevision(`sha256:${"2".repeat(64)}`);
      const refreshRetry = findByRole(notice, "workflow-retry")[0];
      refreshRetry.click();
      await settle(20);
      assertEqual(findByRole(rootFirst, "workflow-error").length, 0, "refresh error cleared after retry");
      first.handle.unmount();

      // Reviews failure does not block workflow rendering.
      const reviewsFail = await mountView({
        reviewsError: Object.assign(new Error("reviews unavailable"), { code: "degraded", status: 503 }),
      });
      assertEqual(graphNodes(reviewsFail.handle.element).length, 4, "workflow graph still renders with reviews error");
      assertIncludes(textOf(findOneByRole(reviewsFail.handle.element, "workflow-reviews-section")), "Review summary unavailable", "reviews error note visible");
      reviewsFail.handle.unmount();

      // No-plan empty state.
      const empty = await mountView({ workflowData: makeNoPlanWorkflow(), reviewsData: makeReviewsData({ noReviews: true }) });
      const rootEmpty = empty.handle.element;
      assertEqual(rootEmpty.getAttribute("data-workflow-state"), "no-plan", "no-plan state attribute");
      const graphEmpty = findOneByRole(rootEmpty, "workflow-graph-empty");
      assertTrue(Boolean(graphEmpty), "no-plan graph empty state");
      assertEqual(graphEmpty.getAttribute("data-empty-kind"), "no-plan", "no-plan empty kind");
      assertIncludes(textOf(graphEmpty), "No plan is loaded for this project.", "no-plan graph message");
      assertIncludes(textOf(findOneByRole(rootEmpty, "workflow-table-empty")), "No plan is loaded for this project.", "no-plan table message");
      assertTrue(Boolean(findOneByRole(rootEmpty, "workflow-legend")), "legend remains available in no-plan state");
      assertEqual(findByRole(rootEmpty, "workflow-error").length, 0, "no-plan is not an error");
      assertEqual(findByRole(rootEmpty, "workflow-loading").length, 0, "no-plan not loading");
      assertEqual(rootEmpty.getAttribute("aria-busy"), "false", "no-plan not busy");
      empty.handle.unmount();
    },
  },
  {
    name: "workflow-view: drawer loading/error/retry and unknown/stale task id structured errors preserve graph",
    async fn() {
      const { doc, handle, mock } = await mountView({
        taskErrorOnce: true,
        firstTaskErrorCode: "engine_degraded",
        firstTaskErrorMessage: "Task detail unavailable /home/secret ses_CANARY",
      });
      const root = handle.element;
      const nodeT001 = findNode(root, "T-001");
      const openResult = nodeT001.dispatch("click");
      assertTrue(Boolean(openResult), "node click event dispatched");
      assertEqual(handle.getState().drawerOpen, true, "drawer open during loading");
      const loading = findOneByRole(root, "drawer-loading");
      assertTrue(Boolean(loading), "drawer loading state rendered");
      assertIncludes(textOf(loading), "Loading task T-001", "drawer loading text");
      await settle(16);
      const error = findOneByRole(root, "drawer-error");
      assertTrue(Boolean(error), "drawer error state rendered after failed load");
      assertEqual(error.getAttribute("data-error-kind"), "error", "drawer error kind");
      assertIncludes(textOf(error), "Task details could not be loaded", "drawer error message");
      assertFalse(textOf(error).includes("/home/secret"), "drawer error sanitizes path");
      assertFalse(textOf(error).includes("ses_CANARY"), "drawer error sanitizes session");
      const retry = findByRole(error, "drawer-retry")[0];
      assertTrue(Boolean(retry), "drawer retry control present");
      retry.click();
      await settle(16);
      assertEqual(handle.getState().drawerOpen, true, "drawer stays open after retry");
      assertTrue(Boolean(findOneByRole(root, "drawer-detail")), "drawer detail loads after retry");
      assertIncludes(textOf(findOneByRole(root, "drawer-detail")), "Fixture task T-001", "drawer detail title");
      assertEqual(mock.calls.tasks.filter((path) => path.endsWith("/tasks/T-001")).length, 2, "task detail retried");
      doc.dispatch("keydown", { key: "Escape" });

      // Unknown/stale selection id not present in the current workflow snapshot.
      const staleResult = await handle.selectTask("T-999");
      assertEqual(staleResult.ok, false, "unknown/stale task returns error state");
      const staleError = findOneByRole(root, "drawer-error");
      assertTrue(Boolean(staleError), "stale/unknown structured error rendered");
      assertEqual(staleError.getAttribute("data-error-kind"), "stale_task", "stale error kind");
      assertIncludes(textOf(staleError), "no longer part of the current workflow snapshot", "stale message");
      assertEqual(graphNodes(root).length, 4, "workflow graph remains intact after stale selection");
      assertTrue(Boolean(findOneByRole(root, "workflow-task-table")), "table remains intact after stale selection");
      doc.dispatch("keydown", { key: "Escape" });

      // API 404 maps to unknown_task.
      mock.setTaskErrorOnce(false);
      mock.setTaskDetails({ "T-002": Object.assign(new Error("task not found"), { code: "not_found", status: 404 }) });
      const unknownResult = await handle.selectTask("T-002");
      assertEqual(unknownResult.ok, false, "unknown API task returns error");
      const unknownError = findOneByRole(root, "drawer-error");
      assertTrue(Boolean(unknownError), "unknown task structured error rendered");
      assertEqual(unknownError.getAttribute("data-error-kind"), "unknown_task", "unknown task error kind");
      assertIncludes(textOf(unknownError), "Task not found", "unknown task title");
      assertEqual(graphNodes(root).length, 4, "graph preserved after unknown task error");
      doc.dispatch("keydown", { key: "Escape" });

      // Invalid task id is rejected without calling the task endpoint.
      const callsBeforeInvalid = mock.calls.tasks.length;
      const invalid = await handle.selectTask("T.1");
      assertEqual(invalid.ok, false, "invalid task id error");
      assertEqual(mock.calls.tasks.length, callsBeforeInvalid, "invalid id never calls task API");
      assertEqual(findOneByRole(root, "drawer-error").getAttribute("data-error-kind"), "unknown_task", "invalid id unknown error");
    },
  },
  {
    name: "workflow-view: 320px/200% responsive markup hooks and stylesheet loading contract",
    async fn() {
      const { doc, handle, mock } = await mountView({
        viewportSize: { width: 320, height: 800 },
        waveGroups: [{ id: "G1", label: "Foundation", waveIds: ["W1", "W2"] }],
      });
      const root = handle.element;
      assertTrue(Boolean(findOneByRole(root, "workflow-filters-host")), "filters host rendered");
      const graphRegion = findOneByRole(root, "workflow-graph-region");
      assertEqual(graphRegion.getAttribute("role"), "region", "graph region role");
      assertIncludes(graphRegion.getAttribute("aria-label"), "Scrollable workflow dependency graph", "graph region accessible label");
      const graphToolbar = findOneByRole(root, "workflow-graph-toolbar");
      assertTrue(Boolean(graphToolbar), "graph toolbar present");
      assertTrue(Boolean(findOneByRole(root, "workflow-viewport-host")), "viewport control host");
      assertTrue(Boolean(findOneByRole(root, "collapse-controls")), "collapse controls host");
      const tableWrap = findOneByRole(root, "workflow-task-table-wrap");
      assertEqual(tableWrap.getAttribute("role"), "region", "table wrapper region role");
      assertEqual(tableWrap.getAttribute("tabindex"), "0", "table wrapper keyboard scrollable");
      assertIncludes(tableWrap.getAttribute("aria-label"), "Scrollable accessible task table", "table wrapper label");
      const waveWrap = findOneByRole(root, "workflow-wave-table-wrap");
      assertEqual(waveWrap.getAttribute("role"), "region", "wave table wrapper region role");
      const header = collectByTag(root, "header")[0];
      assertTrue(Boolean(header), "view header rendered");
      assertIncludes(textOf(header), "Project: demo", "project line visible at narrow width");
      assertTrue(Boolean(findOneByRole(root, "workflow-readonly-note")), "read-only badge note visible");
      // Drawer remains focus-contained at narrow viewport widths.
      findRow(root, "T-001").click();
      await settle();
      assertEqual(handle.getState().drawerOpen, true, "drawer opens at 320px viewport");
      assertEqual(doc.activeElement, handle.getDrawerHandle().getCloseButton(), "drawer focus moves inside at 320px");
      const drawerShell = findByRole(root, "task-drawer")[0];
      const shiftTab = doc.dispatch("keydown", { key: "Tab", shiftKey: true });
      assertTrue(shiftTab.defaultPrevented, "Shift+Tab contained at 320px");
      assertTrue(drawerShell.contains(doc.activeElement), "focus remains inside drawer at 320px after wrap");
      const tab = doc.dispatch("keydown", { key: "Tab", shiftKey: false });
      assertTrue(tab.defaultPrevented, "Tab contained at 320px");
      assertTrue(drawerShell.contains(doc.activeElement), "focus remains inside drawer at 320px after forward wrap");
      doc.dispatch("keydown", { key: "Escape" });
      assertEqual(handle.getState().drawerOpen, false, "Escape closes drawer at 320px");
      assertTrue(doc.activeElement === findRow(root, "T-001"), "focus returns to table row at 320px");
      assertIncludes(mock.loadedStyles, WORKFLOW_STYLESHEET, "workflow.css requested via styles.mjs");
      assertEqual(stylesUsesStylesModule(), true, "view stylesheet constant normalized");
    },
  },
  {
    name: "workflow-view: malicious state fields render as inert text with no script/event attributes/dangerous URLs in graph, table, reviews and drawer (FR-011)",
    async fn() {
      const payloads = [
        `<script>alert("xss")</script>`,
        `<img src=x onerror="alert(1)">`,
        `<iframe src="javascript:alert(1)"></iframe>`,
        `javascript:alert(1)`,
        `data:text/html,<script>alert(2)</script>`,
        `vbscript:msgbox(1)`,
        `file:///etc/passwd`,
        `<a href="javascript:alert(3)" onclick="alert(4)">link</a>`,
      ];
      const payload = payloads.join(" ");
      const workflowData = makeWorkflowData({
        payload,
        objectivePayload: payload,
      });
      const taskDetails = {
        "T-003": makeTaskDetail("T-003", {
          payload,
          overrides: {
            objective: `Objective ${payload}`,
            description: `Description ${payload}`,
            acceptance_criteria: [`Acceptance ${payload}`],
            owned_paths: [`generated/${payload}/file.js`],
            notes: {
              findings: [`Finding note ${payload}`],
              risks: [`Risk note ${payload}`],
              assumptions: [`Assumption ${payload}`],
              dependencies: [`Dependency ${payload}`],
              recommended_next_actions: [`Next action ${payload}`],
            },
          },
        }),
      };
      const reviewsData = makeReviewsData({ payload });
      const { doc, handle } = await mountView({ workflowData, reviewsData, taskDetails });
      const root = handle.element;
      // Open drawer for the malicious task detail.
      findRow(root, "T-003").click();
      await settle();
      assertEqual(handle.getState().drawerOpen, true, "drawer open for malicious task detail");
      const detail = findOneByRole(root, "drawer-detail");
      assertTrue(Boolean(detail), "drawer detail rendered");

      const containers = [root, detail];
      const forbiddenTags = ["SCRIPT", "IFRAME", "IMG", "OBJECT", "EMBED", "STYLE", "LINK", "META", "BASE", "FORM"];
      const nonFilterRegions = [
        detail,
        root.ownerDocument.getElementById(WORKFLOW_TABLE_ID),
        findOneByRole(root, "workflow-reviews-section"),
        findOneByRole(root, "workflow-graph-region"),
      ];
      const dangerousAttrRe = /^(on[a-z]+|srcdoc|formaction|action|ping|xlink:href|href|src|poster|background|data|codebase)$/i;
      const dangerousSchemeRe = /(?:javascript|data|vbscript|file)\s*:/i;
      for (const region of containers) {
        for (const tag of forbiddenTags) {
          assertEqual(collectByTag(region, tag).length, 0, `no ${tag} element from malicious payload`);
        }
        for (const el of walkElements(region)) {
          const attrNames = el._attrs ? Array.from(el._attrs.keys()) : [];
          for (const name of attrNames) {
            const lower = String(name).toLowerCase();
            assertFalse(lower.startsWith("on"), `no event-handler attribute ${name}`);
            const value = el._attrs.get(name);
            if (dangerousAttrRe.test(name)) {
              assertFalse(dangerousSchemeRe.test(String(value)), `no dangerous URL in ${name}`);
              assertFalse(/^\/\//.test(String(value)), `no protocol-relative URL in ${name}`);
              assertFalse(/https?:/i.test(String(value)), `no external URL in ${name}`);
            }
            assertFalse(dangerousSchemeRe.test(String(value)), `no dangerous scheme in attribute ${name}`);
            assertFalse(/<script/i.test(String(value)), `no script markup in attribute ${name}`);
          }
        }
      }
      assertEqual(collectByTag(root, "script").length, 0, "no script element anywhere in view");
      assertEqual(collectByTag(doc.body, "script").length, 0, "no script element in document body");
      for (const region of nonFilterRegions) {
        if (!region) {
          continue;
        }
        for (const tag of ["INPUT", "SELECT", "TEXTAREA"]) {
          assertEqual(collectByTag(region, tag).length, 0, `no ${tag} control in graph/table/reviews/drawer content`);
        }
      }

      // Payloads are displayed as literal inert text in table, reviews and drawer.
      const tableText = textOf(root.ownerDocument.getElementById(WORKFLOW_TABLE_ID));
      assertIncludes(tableText, `<script>alert("xss")</script>`, "table title payload is inert text");
      assertIncludes(tableText, "javascript:alert(1)", "table payload text remains literal");
      const reviewsText = textOf(findOneByRole(root, "workflow-reviews-section"));
      assertIncludes(reviewsText, `<script>alert("xss")</script>`, "review summary payload inert text");
      assertIncludes(reviewsText, "Component: T-003", "finding component label rendered");
      assertIncludes(reviewsText, "Finding description text", "finding description rendered");
      assertIncludes(reviewsText, "Finding description text <script>", "finding description payload inert text");
      const detailTextForPayload = textOf(detail);
      assertIncludes(detailTextForPayload, `<script>alert("xss")</script>`, "drawer title/field payload inert text");
      assertIncludes(detailTextForPayload, "Objective <script>alert", "drawer objective payload inert text");
      assertIncludes(textOf(detail), "Objective", "drawer objective label");
      assertIncludes(textOf(detail), "Description", "drawer description label");
      assertIncludes(textOf(detail), "Acceptance criteria", "drawer acceptance criteria label");
      assertIncludes(textOf(detail), "Finding note", "drawer notes payload text");
      assertIncludes(textOf(handle.getDrawerHandle().body), "<script>", "drawer text includes literal payload");

      // The only anchors are safe same-document/internal links.
      const anchors = collectByTag(root, "a");
      for (const anchor of anchors) {
        const href = anchor.getAttribute("href");
        if (href === null) {
          continue;
        }
        assertTrue(
          href.startsWith("#") || href.startsWith("#/"),
          `anchor href stays a same-document hash: ${href}`,
        );
        assertFalse(dangerousSchemeRe.test(href), "anchor href has no dangerous scheme");
      }
      // Node aria/title attributes neutralized URL-like schemes while visible text stays inert.
      const nodeT003 = findNode(root, "T-003");
      const nodeText = collectByTag(nodeT003.parentNode, "text").find((el) => el.getAttribute("data-task-id") === "T-003");
      assertTrue(Boolean(nodeText), "node label present");
      assertFalse(dangerousSchemeRe.test(String(nodeT003.getAttribute("aria-label"))), "aria-label has no dangerous scheme");
      assertFalse(/<script/i.test(String(nodeT003.getAttribute("title"))), "tooltip has no script element");
    },
  },
  {
    name: "workflow-view: 300-task/20-wave integrated render path is bounded and exposes timings/node counts/render mode with progressive and semantic zoom",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const layout = layoutDag(model);
      assertEqual(model.nodes.length, 300, "fixture node count");
      assertEqual(model.waves.length, 20, "fixture wave count");
      assertEqual(layout.nodes.length, 300, "layout node count");

      const doc = createFakeDocument();
      const renders = [];
      for (let iteration = 0; iteration < 2; iteration += 1) {
        const start = (globalThis.performance && typeof globalThis.performance.now === "function"
          ? globalThis.performance.now()
          : Date.now());
        const integrated = renderIntegratedWorkflow(doc, {
          model,
          selection: "T-287",
          viewportSize: { width: 1280, height: 800 },
          reducedMotion: true,
        });
        const elapsed = (globalThis.performance && typeof globalThis.performance.now === "function"
          ? globalThis.performance.now()
          : Date.now()) - start;
        renders.push({ integrated, elapsed });
        assertEqual(integrated.renderMode, RENDER_MODES.FULL, "300-task fixture within default budget (full mode)");
        assertEqual(integrated.stats.nodeCount, 300, "integrated node count");
        assertEqual(integrated.stats.totalNodeCount, 300, "integrated total node count");
        assertEqual(integrated.stats.edgeCount, 299, "integrated edge count");
        assertEqual(integrated.stats.laneCount, 20, "integrated lane count");
        assertEqual(integrated.stats.bounded, true, "integrated render bounded");
        assertTrue(integrated.stats.domElementCount <= DEFAULT_RENDER_BUDGET.maxDomElements, "graph DOM elements within budget");
        assertTrue(integrated.stats.domElementCount <= 1200, "graph DOM elements <= 1200");
        assertTrue(integrated.timings.totalMs >= 0, "total timing recorded");
        assertTrue(integrated.timings.renderMs >= 0, "render timing recorded");
        assertTrue(integrated.timings.layoutMs >= 0, "layout timing recorded");
        assertTrue(integrated.timings.modelMs >= 0, "model timing recorded");
        assertTrue(integrated.timings.integratedRenderMs >= 0, "integrated timing recorded");
        assertTrue(Number.isFinite(integrated.timings.totalMs), "timing finite");
        assertEqual(integrated.element.getAttribute("data-role"), "workflow-integrated-render", "integrated element role");
        assertEqual(integrated.element.getAttribute("data-render-mode"), "full", "integrated element render mode");
        assertEqual(integrated.element.getAttribute("data-node-count"), "300", "integrated element node count");
        const svg = collectByTag(integrated.element, "svg")[0];
        assertTrue(Boolean(svg), "integrated SVG present");
        assertEqual(svg.getAttribute("data-current-wave"), "W20", "current wave on fixture");
        const currentLane = findByRole(svg, "dag-lane").find((lane) => lane.getAttribute("data-wave-id") === "W20");
        assertEqual(currentLane.getAttribute("data-current"), "true", "W20 current lane highlighted");
        const selectedNode = findByRole(svg, "dag-node").find((node) => node.getAttribute("data-task-id") === "T-287");
        assertTrue(Boolean(selectedNode), "selected T-287 rendered");
        assertEqual(selectedNode.getAttribute("aria-pressed"), "true", "selected node pressed state");
        assertIncludes(selectedNode.getAttribute("aria-label"), "Freshness ACTIVE", "T-287 ACTIVE accessible label");
        assertIncludes(selectedNode.getAttribute("aria-label"), "not proven process liveness", "T-287 freshness limitation in aria");
        assertIncludes(selectedNode.getAttribute("aria-label"), "not provider-side attestation", "T-287 VERIFIED limitation in aria");
        assertEqual(findByRole(svg, "dag-node").length, 300, "rendered node count matches");
        assertEqual(findByRole(svg, "dag-edge").length, 299, "rendered edge count matches");
      }
      const best = renders.reduce((a, b) => (a.elapsed <= b.elapsed ? a : b));
      const perfRecord = {
        fixture: "scale-300",
        tasks: 300,
        waves: 20,
        nodes: best.integrated.stats.nodeCount,
        edges: best.integrated.stats.edgeCount,
        lanes: best.integrated.stats.laneCount,
        domElements: best.integrated.stats.domElementCount,
        renderMode: best.integrated.renderMode,
        budget: best.integrated.stats.budget,
        timingsMs: best.integrated.timings,
        measuredWallMs: Number(best.elapsed.toFixed(3)),
      };
      console.log(`WORKFLOW_RENDER_PERF ${JSON.stringify(perfRecord)}`);

      // Progressive/bounded mode with a tight budget.
      const tight = renderWorkflowGraph(createFakeDocument(), {
        model,
        selection: "T-287",
        viewportSize: { width: 1280, height: 800 },
        budget: {
          maxRenderedNodes: 30,
          maxRenderedEdges: 20,
          maxRenderedLanes: 8,
          maxRenderedGroups: 2,
          maxDomElements: 160,
          batchSize: 15,
        },
      });
      assertEqual(tight.renderMode, RENDER_MODES.PROGRESSIVE, "tight budget uses progressive mode");
      assertTrue(tight.stats.nodeCount <= 30, "progressive node cap enforced");
      assertTrue(tight.stats.edgeCount <= 20, "progressive edge cap enforced");
      assertTrue(tight.stats.laneCount <= 8, "progressive lane cap enforced");
      assertTrue(tight.stats.omittedNodes > 0, "omitted node count recorded");
      assertTrue(tight.stats.domElementCount < 200, "progressive render remains bounded");
      assertTrue(Boolean(tight.getNodeElement("T-287")), "selected task retained in progressive plan");
      assertTrue(tight.stats.bounded, "progressive plan bounded");
      assertEqual(tight.stats.renderMode, "progressive", "stats render mode progressive");

      // Semantic zoom label simplification: overview id-only, compact status/freshness, detail includes title.
      const overview = renderWorkflowGraph(createFakeDocument(), {
        model,
        selection: "T-287",
        zoom: 0.4,
        viewportSize: { width: 1280, height: 800 },
      });
      assertEqual(overview.semanticLevel, "overview", "overview semantic level");
      const overviewNode = overview.getNodeElement("T-287");
      const overviewParent = overview.element;
      const overviewLabelEl = collectByTag(overviewParent, "text").find((el) => el.getAttribute("data-task-id") === "T-287");
      assertEqual(textOf(overviewLabelEl), "T-287", "overview label is id only");
      assertTrue(overview.stats.domElementCount <= 1200, "overview render bounded");
      const compact = renderWorkflowGraph(createFakeDocument(), {
        model,
        selection: "T-287",
        zoom: 0.7,
        viewportSize: { width: 1280, height: 800 },
      });
      assertEqual(compact.semanticLevel, "compact", "compact semantic level");
      const compactLabel = collectByTag(compact.element, "text").find((el) => el.getAttribute("data-task-id") === "T-287");
      assertIncludes(textOf(compactLabel), "T-287", "compact label includes id");
      assertIncludes(textOf(compactLabel), "In progress", "compact label includes status");
      assertIncludes(textOf(compactLabel), "ACTIVE", "compact label includes freshness");
      assertFalse(textOf(compactLabel).includes("Fixture task T-287"), "compact label omits title");
      const detail = renderWorkflowGraph(createFakeDocument(), {
        model,
        selection: "T-287",
        zoom: 1.2,
        viewportSize: { width: 1280, height: 800 },
      });
      const detailLabel = collectByTag(detail.element, "text").find((el) => el.getAttribute("data-task-id") === "T-287");
      assertIncludes(textOf(detailLabel), "Fixture task T-287", "detail label includes title");

      // Full view mount on the 300-task fixture keeps graph DOM bounded and the
      // accessible task table windowed/keyed while all rows remain reachable.
      const full = await mountView({ workflowData: fixture, reviewsData: makeReviewsData({ noReviews: true }), contextOverrides: { revision: `sha256:${"9".repeat(64)}` } });
      const fullRoot = full.handle.element;
      assertEqual(graphNodes(fullRoot).length, 300, "view graph renders 300 nodes");
      const taskTable = full.handle.getTableHandle();
      assertTrue(Boolean(taskTable), "bounded task table handle available");
      const pageInfo = taskTable.getPageInfo();
      assertEqual(pageInfo.totalRows, 300, "task table total rows recorded");
      assertTrue(pageInfo.pageSize <= 20, "task window page size bounded to <=20");
      assertEqual(taskRows(fullRoot).length, pageInfo.windowIds.length, "rendered task rows match window");
      assertTrue(taskRows(fullRoot).length <= 20, "rendered task rows bounded to <=20");
      assertEqual(waveRows(fullRoot).length, 20, "wave table contains all 20 waves");
      const rangeEl = findOneByRole(fullRoot, "task-table-range");
      assertTrue(Boolean(rangeEl), "task table range status present");
      assertIncludes(textOf(rangeEl), "of 300", "task table range exposes complete total");
      const fullTableEl = fullRoot.ownerDocument.getElementById(WORKFLOW_TABLE_ID);
      assertEqual(fullTableEl.getAttribute("aria-rowcount"), "301", "task table aria-rowcount includes all 300 rows");
      assertEqual(fullTableEl.getAttribute("tabindex"), "-1", "task table skip target focusable programmatically");
      assertEqual(full.handle.getDomStats().graphDomElements <= 1200, true, "view graph DOM <=1200 on 300-task fixture");
      assertTrue(full.handle.getDomStats().table.tableElementsTotal <= 3000, "task+wave table DOM <=3000");
      assertTrue(full.handle.getDomStats().table.tableHostElements <= 3000, "table host DOM <=3000");
      assertTrue(full.handle.getDomStats().fullViewDomElements > full.handle.getDomStats().graphDomElements, "full view DOM count recorded and exceeds graph");
      const viewStats = full.handle.getRenderStats();
      assertTrue(viewStats.domElementCount <= 1200, "view graph DOM bounded on 300-task fixture");
      assertEqual(viewStats.omittedNodes, 0, "default fixture omits no graph nodes");
      assertEqual(viewStats.nodeCount, 300, "view stats node count");

      const seenTaskIds = new Set();
      for (const row of taskRows(fullRoot)) {
        seenTaskIds.add(row.getAttribute("data-task-id"));
      }
      for (let page = 1; page < pageInfo.pageCount; page += 1) {
        const nextButton = findOneByRole(fullRoot, "task-table-page-next");
        assertTrue(Boolean(nextButton), "next task page control present");
        assertEqual(nextButton.getAttribute("aria-disabled"), "false", "next page enabled before last page");
        nextButton.click();
        assertTrue(taskRows(fullRoot).length <= 20, "each task table page stays bounded");
        for (const row of taskRows(fullRoot)) {
          seenTaskIds.add(row.getAttribute("data-task-id"));
        }
      }
      assertEqual(seenTaskIds.size, 300, "all 300 tasks accessible across bounded pages");
      assertTrue(seenTaskIds.has("T-001") && seenTaskIds.has("T-300"), "first and last tasks reachable");
      assertEqual(findOneByRole(fullRoot, "task-table-page-next").getAttribute("aria-disabled"), "true", "next page disabled on last page");
      assertEqual(findOneByRole(fullRoot, "task-table-page-prev").getAttribute("aria-disabled"), "false", "previous page enabled on last page");

      findCollapseControl(fullRoot, "W20").click();
      assertEqual(graphNodes(fullRoot).length, 285, "collapse hides W20 nodes on large fixture");
      assertTrue(taskRows(fullRoot).length <= 20, "bounded table window remains rendered after large-graph collapse");
      assertEqual(fullRoot.ownerDocument.getElementById(WORKFLOW_TABLE_ID).getAttribute("aria-rowcount"), "301", "table remains complete after large-graph collapse");
      assertTrue(full.handle.getDomStats().table.tableHostElements <= 3000, "table DOM cap remains after collapse");
      full.handle.unmount();
    },
  },
  {
    name: "workflow-view: NodeList/array-like-safe traversal supports non-Array childNodes for counts, focus restoration and DOM stats",
    async fn() {
      assertEqual(collectChildNodes(null).length, 0, "null root yields empty children");
      assertEqual(collectChildNodes({ childNodes: null }).length, 0, "null childNodes yields empty children");
      assertEqual(collectChildNodes({ childNodes: "text" }).length, 0, "invalid childNodes yields empty children");
      assertEqual(collectChildNodes({ childNodes: [] }).length, 0, "empty array yields empty children");
      const itemList = {
        length: 2,
        item(index) {
          return [
            { nodeType: 1, childNodes: [] },
            { nodeType: 3, textContent: "text" },
          ][index] || null;
        },
      };
      const indexedList = {
        length: 2,
        0: { nodeType: 1, childNodes: [] },
        1: { nodeType: 1, childNodes: [] },
      };
      const iterableList = {
        *[Symbol.iterator]() {
          yield { nodeType: 1, childNodes: [] };
          yield { nodeType: 3, textContent: "iterable" };
        },
      };
      assertEqual(collectChildNodes({ childNodes: itemList }).length, 2, "NodeList-like length/item supported");
      assertEqual(collectChildNodes({ childNodes: indexedList }).length, 2, "array-like indexes supported");
      assertEqual(collectChildNodes({ childNodes: iterableList }).length, 2, "iterable supported");
      assertFalse(Array.isArray(itemList), "item fixture is not an Array");
      assertFalse(Array.isArray(indexedList), "index fixture is not an Array");

      const syntheticTree = {
        nodeType: 1,
        childNodes: {
          length: 2,
          item(index) {
            if (index === 0) {
              return { nodeType: 1, childNodes: { length: 1, item: () => ({ nodeType: 1, childNodes: [] }) } };
            }
            return { nodeType: 3, textContent: "x" };
          },
        },
      };
      assertEqual(countDomElements(syntheticTree), 3, "countDomElements recurses non-Array childNodes safely");
      const syntheticCounts = countDomNodes(syntheticTree);
      assertEqual(syntheticCounts.elements, 3, "countDomNodes element count with non-Array childNodes");
      assertEqual(syntheticCounts.textNodes, 1, "countDomNodes text count with non-Array childNodes");
      assertEqual(syntheticCounts.total, 4, "countDomNodes total with non-Array childNodes");

      const { doc, container, handle, mock } = await mountView();
      const root = handle.element;
      wrapChildNodesNonArray(container);
      assertFalse(Array.isArray(root.childNodes), "root childNodes became non-Array NodeList-like");
      assertEqual(typeof root.childNodes.item, "function", "NodeList-like exposes item()");
      assertEqual(root.childNodes[Symbol.iterator], undefined, "NodeList-like is non-iterable");
      const initialStats = handle.getDomStats();
      assertTrue(initialStats.graphDomElements > 0 && initialStats.graphDomElements <= 1200, "DOM stats work with non-Array childNodes");
      assertTrue(initialStats.fullViewDomElements >= initialStats.graphDomElements, "full view DOM count works with non-Array childNodes");

      const nodeBefore = findNode(root, "T-001");
      nodeBefore.focus();
      assertEqual(doc.activeElement, nodeBefore, "graph node focused before non-Array refresh");
      const nextWorkflow = makeWorkflowData();
      nextWorkflow.nodes.find((node) => node.id === "T-001").title = "Task T-001 updated";
      mock.setWorkflowData(nextWorkflow);
      const nextRevision = `sha256:${"7".repeat(64)}`;
      mock.setRevision(nextRevision);
      const refreshed = await handle.refresh({ revision: nextRevision, changedDomains: ["tasks"] });
      assertEqual(refreshed.ok, true, "refresh succeeded with non-Array childNodes");
      const nodeAfter = findNode(root, "T-001");
      assertTrue(Boolean(nodeAfter) && nodeAfter !== nodeBefore, "graph node rebuilt on refresh");
      assertEqual(doc.activeElement, nodeAfter, "graph focus restored with non-Array childNodes after SSE refresh");

      const rowBefore = findRow(root, "T-002");
      rowBefore.focus();
      const nextWorkflow2 = makeWorkflowData();
      nextWorkflow2.nodes.find((node) => node.id === "T-002").title = "Task T-002 updated";
      mock.setWorkflowData(nextWorkflow2);
      const secondRevision = `sha256:${"8".repeat(64)}`;
      mock.setRevision(secondRevision);
      await handle.refresh({ revision: secondRevision, changedDomains: ["tasks"] });
      const rowAfter = findRow(root, "T-002");
      assertTrue(Boolean(rowAfter) && rowAfter !== rowBefore, "table row rebuilt on refresh");
      assertEqual(doc.activeElement, rowAfter, "table row focus restored with non-Array childNodes after refresh");

      const nodeZoom = findNode(root, "T-003");
      nodeZoom.focus();
      const zoomEvent = nodeZoom.dispatch("keydown", {
        key: "-",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(zoomEvent.defaultPrevented, "node zoom shortcut handled with non-Array childNodes");
      assertEqual(handle.getState().viewport.semanticZoom.level, "compact", "semantic zoom switched to compact");
      const nodeZoomAfter = findNode(root, "T-003");
      assertTrue(Boolean(nodeZoomAfter) && nodeZoomAfter !== nodeZoom, "semantic zoom rebuilt graph");
      assertEqual(doc.activeElement, nodeZoomAfter, "focus restored after semantic zoom with non-Array childNodes");

      const skipLink = findOneByRole(root, "workflow-table-link");
      const skipEvent = skipLink.dispatch("click");
      assertTrue(skipEvent.defaultPrevented, "skip link prevents default route change with non-Array childNodes");
      assertEqual(
        doc.activeElement,
        doc.getElementById(WORKFLOW_TABLE_ID),
        "skip link focuses table target with non-Array childNodes",
      );
      const statsAfter = handle.getDomStats();
      assertTrue(statsAfter.graphDomElements <= 1200, "graph DOM <=1200 with non-Array childNodes");
      assertTrue(statsAfter.table.tableHostElements <= 3000, "table DOM <=3000 with non-Array childNodes");
      handle.unmount();
    },
  },
  {
    name: "workflow-view: skip link focuses programmatically focusable task table target without route change and next Tab enters table rows",
    async fn() {
      const { doc, handle } = await mountView();
      const root = handle.element;
      const skipLink = findOneByRole(root, "workflow-table-link");
      const table = doc.getElementById(WORKFLOW_TABLE_ID);
      assertTrue(Boolean(skipLink) && Boolean(table), "skip link and task table present");
      assertEqual(skipLink.getAttribute("href"), `#${WORKFLOW_TABLE_ID}`, "skip link points at task table");
      assertEqual(table.getAttribute("tabindex"), "-1", "task table programmatically focusable with tabindex -1");
      assertEqual(table.getAttribute("data-focus-key"), "workflow:table-target", "task table exposes skip focus key");
      const rows = taskRows(root);
      assertTrue(rows.length > 0, "task rows rendered");
      assertEqual(rows[0].getAttribute("tabindex"), "0", "first task row is the next tab stop after table target");
      assertTrue(table.contains(rows[0]), "first task row is inside the task table");
      const clickEvent = skipLink.dispatch("click");
      assertTrue(clickEvent.defaultPrevented, "skip activation prevents default hash navigation");
      assertTrue(clickEvent.propagationStopped, "skip activation stops shell route handling");
      assertEqual(doc.activeElement, table, "skip activation moves focus to task table target");
      assertIncludes(table.getAttribute("class"), "wf-table-row", "focused table target carries visible focus class");
      table.dispatch("blur");
      assertFalse(table.getAttribute("class").includes("wf-table-row"), "table focus class cleared on blur");
      assertEqual(rows[0].getAttribute("tabindex"), "0", "next Tab still enters first table row");

      const emptyView = await mountView({
        workflowData: makeNoPlanWorkflow(),
        reviewsData: makeReviewsData({ noReviews: true }),
      });
      const emptyRoot = emptyView.handle.element;
      const emptySkip = findOneByRole(emptyRoot, "workflow-table-link");
      const emptyEvent = emptySkip.dispatch("click");
      assertTrue(emptyEvent.defaultPrevented, "empty-state skip activation prevents hash route change");
      assertEqual(
        emptyView.doc.activeElement,
        findOneByRole(emptyRoot, "workflow-table-host"),
        "empty-state skip activation focuses table host fallback",
      );
      emptyView.handle.unmount();
      handle.unmount();
    },
  },
  {
    name: "workflow-view: invalid project mount renders error state and unmount detaches root and listeners consistently",
    async fn() {
      const { container, handle } = await mountView({
        contextOverrides: { projectId: "../not-a-project" },
      });
      const root = handle.element;
      assertTrue(Boolean(root), "invalid-project mount returns root element");
      assertEqual(container.childNodes.length, 1, "invalid-project root attached before unmount");
      assertEqual(typeof handle.getElement, "function", "invalid-project handle exposes getElement");
      assertEqual(typeof handle.getElements, "function", "invalid-project handle exposes getElements");
      assertEqual(findByRole(root, "workflow-error").length, 1, "invalid-project error panel rendered");
      const graphRegion = findOneByRole(root, "workflow-graph-region");
      assertTrue(Boolean(graphRegion), "invalid-project graph region present");
      assertEqual((graphRegion._listeners.get("keydown") || []).length, 1, "invalid-project graph listener attached");
      assertEqual(handle.getState().bodyHidden, true, "invalid-project body hidden consistently");
      handle.unmount();
      assertEqual(container.childNodes.length, 0, "invalid-project unmount detaches root");
      assertEqual((graphRegion._listeners.get("keydown") || []).length, 0, "invalid-project unmount removes graph listeners");
    },
  },
  {
    name: "workflow-view: node-focused viewport shortcuts forward +/-/0/R/F preserving node navigation, selection, drawer and focus",
    // Exercises viewportCore.handleViewportNodeKeydown forwarding through the
    // graph-region keydown delegation without reattaching node listeners.
    async fn() {
      const { doc, handle } = await mountView({ viewportSize: { width: 960, height: 600 } });
      const root = handle.element;
      findRow(root, "T-003").click();
      await settle();
      doc.dispatch("keydown", { key: "Escape" });
      await settle();
      assertEqual(handle.getState().selection, "T-003", "T-003 selected via table before node shortcuts");
      assertEqual(handle.getState().drawerOpen, false, "drawer closed before node shortcuts");

      let node = findNode(root, "T-003");
      node.focus();
      assertEqual(doc.activeElement, node, "task node focused");
      const toolbarBeforeShortcut = findOneByRole(root, "viewport-controls");
      const zoomBefore = handle.getState().viewport.zoom;
      const plusEvent = node.dispatch("keydown", {
        key: "+",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(plusEvent.defaultPrevented, "node-focused + forwarded to viewport handler");
      assertTrue(handle.getState().viewport.zoom > zoomBefore, "node-focused + zooms in");
      assertEqual(handle.getState().selection, "T-003", "+ shortcut preserves selection");
      assertEqual(handle.getState().drawerOpen, false, "+ shortcut does not open drawer");
      assertEqual(doc.activeElement, findNode(root, "T-003"), "+ shortcut keeps focus on task node");
      assertEqual(findOneByRole(root, "viewport-controls"), toolbarBeforeShortcut, "viewport toolbar updated in place by node shortcut");
      assertTrue(
        handle.getPerformanceStats().lastViewportPersistence.persistedCount >= 1,
        "viewport persistence scheduler persisted keyboard action",
      );

      const zoomAfterPlus = handle.getState().viewport.zoom;
      const minusEvent = findNode(root, "T-003").dispatch("keydown", {
        key: "-",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(minusEvent.defaultPrevented, "node-focused - forwarded to viewport handler");
      assertTrue(handle.getState().viewport.zoom < zoomAfterPlus, "- shortcut zooms out");
      const minusEvent2 = findNode(root, "T-003").dispatch("keydown", {
        key: "-",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(minusEvent2.defaultPrevented, "second node-focused - forwarded to viewport handler");
      assertEqual(handle.getState().viewport.semanticZoom.level, "compact", "- shortcut reaches compact semantic zoom");
      const rebuiltNode = findNode(root, "T-003");
      assertTrue(Boolean(rebuiltNode), "T-003 remains rendered after semantic zoom rebuild");
      assertEqual(doc.activeElement, rebuiltNode, "focus restored to task node after semantic zoom shortcut");
      assertEqual(handle.getState().selection, "T-003", "semantic zoom shortcut preserves selection");
      assertEqual(handle.getState().drawerOpen, false, "semantic zoom shortcut does not open drawer");

      findNode(root, "T-003").dispatch("keydown", {
        key: "R",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertEqual(handle.getState().viewport.zoom, 1, "node-focused R resets zoom");
      findNode(root, "T-003").dispatch("keydown", {
        key: "F",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(
        handle.getState().viewport.zoom >= 0.25 && handle.getState().viewport.zoom <= 3,
        "node-focused F fits within zoom bounds",
      );
      findNode(root, "T-003").dispatch("keydown", {
        key: "0",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertEqual(handle.getState().viewport.zoom, 1, "node-focused 0 resets zoom");
      assertEqual(handle.getState().selection, "T-003", "R/F/0 shortcuts preserve selection");

      const arrowNode = findNode(root, "T-003");
      arrowNode.focus();
      const zoomBeforeArrow = handle.getState().viewport.zoom;
      const rightEvent = arrowNode.dispatch("keydown", {
        key: "ArrowRight",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(rightEvent.defaultPrevented, "ArrowRight still owned by node navigation");
      assertEqual(handle.getState().viewport.zoom, zoomBeforeArrow, "ArrowRight does not trigger viewport zoom");
      assertEqual(doc.activeElement, findNode(root, "T-004"), "ArrowRight moves node focus to next node");
      const enterEvent = findNode(root, "T-004").dispatch("keydown", {
        key: "Enter",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(enterEvent.defaultPrevented, "Enter still owned by node activation");
      await settle();
      assertEqual(handle.getState().selection, "T-004", "Enter still selects node task");
      assertEqual(handle.getState().drawerOpen, true, "Enter still opens task drawer");
      doc.dispatch("keydown", { key: "Escape" });
      await settle();
      const spaceNode = findNode(root, "T-002");
      spaceNode.focus();
      const spaceEvent = spaceNode.dispatch("keydown", {
        key: " ",
        shiftKey: false,
        ctrlKey: false,
        metaKey: false,
        altKey: false,
      });
      assertTrue(spaceEvent.defaultPrevented, "Space still owned by node activation");
      await settle();
      assertEqual(handle.getState().selection, "T-002", "Space still selects node task");
      assertEqual(handle.getState().drawerOpen, true, "Space still opens task drawer");
      handle.unmount();
    },
  },
  {
    name: "workflow-view: coalesced filter input uses canonical node.objective search and avoids synchronous per-keystroke graph/table rebuilds",
    async fn() {
      const { doc, handle } = await mountView();
      const root = handle.element;
      const search = findByAttr(findOneByRole(root, "workflow-filters-host"), "data-role", "filter-search")[0];
      const filterHandle = handle.getFilterHandle();
      assertTrue(Boolean(search) && Boolean(filterHandle), "filter controls mounted");
      assertTrue(typeof filterHandle.flush === "function", "filter handle exposes coalesced flush");
      assertEqual(filterHandle.getScheduleState().delayMs > 0, true, "search input coalescing debounce enabled");
      const graphRegion = findOneByRole(root, "workflow-graph-region");
      const graphKeydownCount = (graphRegion._listeners.get("keydown") || []).length;
      const searchInputListenerCount = (search._listeners.get("input") || []).length;
      const toolbarBefore = findOneByRole(root, "viewport-controls");
      const rowT001Before = findRow(root, "T-001");
      assertTrue(Boolean(rowT001Before), "initial T-001 row present");
      const perfBefore = handle.getPerformanceStats();
      search.focus();
      search.value = "T";
      search.dispatch("input");
      search.value = "T-0";
      search.dispatch("input");
      search.value = "T-003";
      search.dispatch("input");
      assertEqual(filterHandle.isScheduled(), true, "rapid input is scheduled/coalesced");
      assertTrue(filterHandle.getScheduleState().pendingCoalesced >= 2, "rapid inputs coalesced into one pending request");
      assertEqual(handle.getPerformanceStats().graphRenderCount, perfBefore.graphRenderCount, "no synchronous graph rebuild per keystroke");
      assertEqual(handle.getPerformanceStats().tableUpdateCount, perfBefore.tableUpdateCount, "no synchronous table rebuild per keystroke");
      filterHandle.flush();
      assertTrue(handle.getPerformanceStats().graphRenderCount > perfBefore.graphRenderCount, "graph updated once after coalesced flush");
      assertTrue(handle.getPerformanceStats().tableUpdateCount > perfBefore.tableUpdateCount, "table updated once after coalesced flush");
      assertEqual((graphRegion._listeners.get("keydown") || []).length, graphKeydownCount, "graph region listeners not reattached on filter update");
      assertEqual((search._listeners.get("input") || []).length, searchInputListenerCount, "search input listeners not reattached on filter update");
      assertEqual(findOneByRole(root, "viewport-controls"), toolbarBefore, "viewport toolbar reused in place on filter update");
      assertEqual(doc.activeElement, search, "search focus preserved across coalesced filter update");
      const lastUpdate = handle.getState().lastIntegratedUpdate;
      assertTrue(Boolean(lastUpdate) && lastUpdate.durationMs >= 0, "integrated update timing recorded");

      findOneByRole(root, "filter-clear-all").click();
      assertEqual(taskRows(root).length, 4, "clear all restores complete task table");
      assertEqual(findRow(root, "T-001"), rowT001Before, "keyed row cache reuses unchanged task row DOM across filter updates");
      await applySearchInput(handle, search, "Implement active workflow work");
      assertEqual(graphNodes(root).length, 1, "objective-only search matches graph node");
      assertEqual(findNode(root, "T-003") !== null, true, "T-003 matched by canonical node.objective only");
      assertEqual(taskRows(root).length, 1, "objective search filters task table");
      assertIncludes(regionText(root, "filter-counts"), "1 of 4", "objective search count announced");
      await applySearchInput(handle, search, "objective-term-not-present-anywhere");
      assertEqual(graphNodes(root).length, 0, "missing objective term yields empty graph");
      assertEqual(taskRows(root).length, 0, "missing objective term yields empty table");
      assertIncludes(
        textOf(findOneByRole(root, "workflow-table-empty")),
        "No tasks match",
        "missing objective term shows filtered empty message",
      );
      handle.unmount();
    },
  },
  {
    name: "workflow-view: integrated 300-task/20-wave filter update meets <100ms with graph DOM <=1200 and task+wave table DOM <=3000 across default, collapsed and progressive modes",
    async fn() {
      assertEqual(WORKFLOW_DOM_CAPS.graph, 1200, "graph DOM cap constant is 1200");
      assertEqual(WORKFLOW_DOM_CAPS.table, 3000, "table DOM cap constant is 3000");
      assertTrue(WORKFLOW_DOM_CAPS.taskWindowRows <= 20, "task window row cap constant <=20");
      assertTrue(WORKFLOW_DOM_CAPS.waveWindowRows <= 20, "wave window row cap constant <=20");
      const fixture = await loadScaleFixture();
      const augmented = JSON.parse(JSON.stringify(fixture));
      for (const node of augmented.nodes) {
        node.objective =
          node.id === "T-287"
            ? "Unique alpha objective marker"
            : `Common objective for ${node.id}`;
      }
      const queries = ["Common objective", ""];

      // Unique objective-only term on the canonical 300-task fixture matches T-287 alone.
      const uniqueView = await mountView({
        workflowData: augmented,
        reviewsData: makeReviewsData({ noReviews: true }),
      });
      const uniqueRoot = uniqueView.handle.element;
      const uniqueSearch = findByAttr(
        findOneByRole(uniqueRoot, "workflow-filters-host"),
        "data-role",
        "filter-search",
      )[0];
      await applySearchInput(uniqueView.handle, uniqueSearch, "Unique alpha objective marker");
      assertEqual(uniqueView.handle.getState().filterResult.matchedCount, 1, "unique objective-only query matches one task");
      assertEqual(graphNodes(uniqueRoot).length, 1, "unique objective query renders one graph node");
      assertTrue(findNode(uniqueRoot, "T-287") !== null, "unique objective query matches T-287 by canonical node.objective");
      assertEqual(taskRows(uniqueRoot).length, 1, "unique objective query renders one table row");
      uniqueView.handle.unmount();

      async function measureMode(mode, config = {}) {
        const { doc, handle } = await mountView({
          workflowData: augmented,
          reviewsData: makeReviewsData({ noReviews: true }),
          contextOverrides: config.tightBudget
            ? {
                revision: `sha256:${"6".repeat(64)}`,
                renderBudget: {
                  maxRenderedNodes: 60,
                  maxRenderedEdges: 40,
                  maxRenderedLanes: 8,
                  maxRenderedGroups: 2,
                  maxDomElements: 300,
                  batchSize: 20,
                  largeGraphThreshold: 50,
                },
              }
            : { revision: `sha256:${"6".repeat(64)}` },
        });
        const root = handle.element;
        const search = findByAttr(findOneByRole(root, "workflow-filters-host"), "data-role", "filter-search")[0];
        const filterHandle = handle.getFilterHandle();
        assertTrue(Boolean(search) && Boolean(filterHandle), `${mode}: filter controls mounted on scale fixture`);
        const rowT001 = findRow(root, "T-001");
        assertTrue(Boolean(rowT001), `${mode}: T-001 row present on first bounded task page`);
        rowT001.click();
        await settle();
        doc.dispatch("keydown", { key: "Escape" });
        await settle();
        assertEqual(handle.getState().selection, "T-001", `${mode}: selection established before filter updates`);
        if (config.collapseWave) {
          const control = findCollapseControl(root, config.collapseWave);
          assertTrue(Boolean(control), `${mode}: collapse control present`);
          control.click();
        }
        if (config.tightBudget) {
          const stats = handle.getRenderStats();
          assertEqual(stats.renderMode, "progressive", `${mode}: tight budget renders progressive mode`);
          assertTrue(stats.omittedNodes > 0, `${mode}: progressive mode records omitted nodes`);
          assertEqual(stats.nodeCount <= 60, true, `${mode}: progressive node cap enforced`);
        }
        const nodeBefore = findNode(root, "T-001");
        assertTrue(Boolean(nodeBefore), `${mode}: T-001 visible in graph before updates`);
        const posBefore = {
          x: nodeBefore.getAttribute("x"),
          y: nodeBefore.getAttribute("y"),
        };

        async function applyQuery(query) {
          search.focus();
          const started = perfNow();
          search.value = query;
          search.dispatch("input");
          filterHandle.flush();
          const wallMs = perfNow() - started;
          const schedule = filterHandle.getScheduleState();
          const applyMs = schedule.lastTiming ? schedule.lastTiming.applyMs : wallMs;
          const dom = handle.getDomStats();
          assertTrue(dom.graphDomElements <= 1200, `${mode}: graph DOM ${dom.graphDomElements} <=1200`);
          assertTrue(dom.graphDomElements <= WORKFLOW_DOM_CAPS.graph, `${mode}: graph DOM respects cap constant`);
          assertTrue(
            dom.table.tableElementsTotal <= 3000,
            `${mode}: task+wave table DOM ${dom.table.tableElementsTotal} <=3000`,
          );
          assertTrue(
            dom.table.tableHostElements <= 3000,
            `${mode}: table host DOM ${dom.table.tableHostElements} <=3000`,
          );
          assertTrue(dom.table.taskWindowRows <= 20, `${mode}: task window rows ${dom.table.taskWindowRows} <=20`);
          assertTrue(dom.table.waveWindowRows <= 20, `${mode}: wave window rows ${dom.table.waveWindowRows} <=20`);
          assertTrue(Number.isInteger(dom.fullViewDomElements) && dom.fullViewDomElements > 0, `${mode}: full-view DOM count recorded`);
          assertEqual(handle.getState().selection, "T-001", `${mode}: selection preserved across filter update`);
          assertEqual(doc.activeElement, search, `${mode}: search focus preserved across filter update`);
          if (query === "Common objective") {
            assertEqual(handle.getState().filterResult.matchedCount, 299, `${mode}: objective-only query matches 299 tasks`);
            assertEqual(findNode(root, "T-287"), null, `${mode}: T-287 excluded by canonical objective-only query`);
          } else {
            assertEqual(handle.getState().filterResult.matchedCount, 300, `${mode}: empty query matches 300 tasks`);
          }
          return { wallMs, applyMs, dom };
        }

        // Warmup cycles, then measured best-of-3 alternating filter updates.
        await applyQuery(queries[0]);
        await applyQuery(queries[1]);
        const samples = [];
        for (let index = 0; index < 3; index += 1) {
          const result = await applyQuery(index % 2 === 0 ? queries[0] : queries[1]);
          samples.push(result);
        }
        const nodeAfter = findNode(root, "T-001");
        assertTrue(Boolean(nodeAfter), `${mode}: T-001 visible after filter updates`);
        assertEqual(nodeAfter.getAttribute("x"), posBefore.x, `${mode}: graph x position preserved across filter updates`);
        assertEqual(nodeAfter.getAttribute("y"), posBefore.y, `${mode}: graph y position preserved across filter updates`);
        const wallSamples = samples.map((sample) => sample.wallMs);
        const applySamples = samples.map((sample) => sample.applyMs);
        const bestWallMs = Math.min(...wallSamples);
        const bestApplyMs = Math.min(...applySamples);
        assertTrue(bestWallMs < 100, `${mode}: integrated filter update best wall ${roundMs(bestWallMs)}ms <100ms`);
        assertTrue(bestApplyMs < 100, `${mode}: scheduler apply best ${roundMs(bestApplyMs)}ms <100ms`);
        const finalDom = handle.getDomStats();
        assertTrue(Number.isInteger(finalDom.fullViewDomElements) && finalDom.fullViewDomElements > finalDom.graphDomElements, `${mode}: full-view DOM exceeds graph DOM and is recorded`);
        const record = {
          mode,
          queries,
          graphDomElements: finalDom.graphDomElements,
          graphDomCap: WORKFLOW_DOM_CAPS.graph,
          taskTableElements: finalDom.table.taskTableElements,
          waveTableElements: finalDom.table.waveTableElements,
          tableElementsTotal: finalDom.table.tableElementsTotal,
          tableHostElements: finalDom.table.tableHostElements,
          tableDomCap: WORKFLOW_DOM_CAPS.table,
          taskWindowRows: finalDom.table.taskWindowRows,
          waveWindowRows: finalDom.table.waveWindowRows,
          totalTaskRows: finalDom.table.totalTaskRows,
          fullViewDomElements: finalDom.fullViewDomElements,
          bestWallMs: roundMs(bestWallMs),
          medianWallMs: roundMs(medianMs(wallSamples)),
          bestApplyMs: roundMs(bestApplyMs),
          medianApplyMs: roundMs(medianMs(applySamples)),
          graphRenderMode: handle.getRenderStats().renderMode,
        };
        handle.unmount();
        return record;
      }

      const defaultExpanded = await measureMode("default-expanded");
      const collapsed = await measureMode("collapsed", { collapseWave: "W20" });
      const progressive = await measureMode("progressive", { tightBudget: true });
      const perfRecord = {
        fixture: "scale-300",
        tasks: 300,
        waves: 20,
        caps: WORKFLOW_DOM_CAPS,
        modes: {
          defaultExpanded,
          collapsed,
          progressive,
        },
      };
      console.log(`WORKFLOW_FILTER_INTEGRATION_PERF ${JSON.stringify(perfRecord)}`);
    },
  },
];

function stylesUsesStylesModule() {
  return workflowStyles.length === 1 && workflowStyles[0] === WORKFLOW_STYLESHEET;
}

export default { cases };
