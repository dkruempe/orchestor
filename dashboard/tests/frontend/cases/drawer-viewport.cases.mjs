/**
 * Shared Phase 3 task-drawer, viewport and collapse/large-graph cases
 * (T-027, FR-019/FR-021/FR-022, US-007/US-011, NFR-005).
 *
 * Environment-neutral: runs in Node via `node --test` and in the restricted
 * browser test harness. Uses only testkit assertions, the real T-027 modules,
 * the canonical 300-task/20-wave fixture through T-007's public
 * `fixture_loader.mjs` (read-only) and injected fake DOM objects. No
 * repository writes, network access or third-party dependencies are used.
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
import {
  SEMANTIC_ZOOM,
  layoutDag,
} from "../../../static/js/dag-layout.mjs";
import * as taskDrawer from "../../../static/js/task-drawer.mjs";
import * as viewport from "../../../static/js/viewport.mjs";
import * as collapse from "../../../static/js/collapse.mjs";
import * as dagRender from "../../../static/js/dag-render.mjs";

const XSS_PAYLOAD = `<script>alert("xss")</script><img src=x onerror="alert(1)">`;

// --------------------------------------------------------------------------- fake DOM

function makeChildNodesView(backing, mode) {
  if (mode === "item") {
    return Object.freeze({
      length: backing.length,
      item(index) {
        return index >= 0 && index < backing.length ? backing[index] : null;
      },
    });
  }
  if (mode === "index") {
    const view = { length: backing.length };
    for (let index = 0; index < backing.length; index += 1) {
      view[index] = backing[index];
    }
    return view;
  }
  if (mode === "iterable") {
    const view = {
      length: backing.length,
      item(index) {
        return index >= 0 && index < backing.length ? backing[index] : null;
      },
    };
    view[Symbol.iterator] = function* iterate() {
      yield* backing;
    };
    return view;
  }
  return backing;
}

function childNodesList(node) {
  if (!node || !node.childNodes) {
    return [];
  }
  const list = node.childNodes;
  if (Array.isArray(list)) {
    return list;
  }
  const out = [];
  const length = typeof list.length === "number" ? list.length : 0;
  for (let index = 0; index < length; index += 1) {
    let child = null;
    if (typeof list.item === "function") {
      child = list.item(index);
    }
    if (child === null || child === undefined) {
      child = list[index];
    }
    if (child !== null && child !== undefined) {
      out.push(child);
    }
  }
  return out;
}

function createFakeDocument(options = {}) {
  const arrayLikeChildNodes =
    options && options.arrayLikeChildNodes ? options.arrayLikeChildNodes : false;
  const registry = new Map();
  const docListeners = new Map();
  const doc = {
    activeElement: null,
    readyState: "complete",
    defaultView: null,
  };

  function makeElement(tagName) {
    const children = [];
    const el = {
      nodeType: 1,
      tagName: String(tagName).toUpperCase(),
      namespaceURI: null,
      ownerDocument: doc,
      parentNode: null,
      _attrs: new Map(),
      _listeners: new Map(),
      _text: "",
      disabled: false,
    };
    Object.defineProperty(el, "childNodes", {
      configurable: true,
      enumerable: true,
      get() {
        return arrayLikeChildNodes
          ? makeChildNodesView(children, arrayLikeChildNodes)
          : children;
      },
      set(value) {
        children.length = 0;
        if (!value) {
          return;
        }
        const incoming = childNodesList({ childNodes: value });
        for (const child of incoming) {
          children.push(child);
        }
      },
    });
    Object.defineProperty(el, "textContent", {
      get() {
        if (children.length > 0) {
          return children.map((child) => child.textContent || "").join("");
        }
        return el._text;
      },
      set(value) {
        children.length = 0;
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
      children.push(child);
      el._text = "";
      return child;
    };
    el.insertBefore = (child, reference) => {
      if (!reference) {
        return el.appendChild(child);
      }
      const existing = children.indexOf(child);
      if (existing >= 0) {
        children.splice(existing, 1);
        child.parentNode = null;
      }
      const index = children.indexOf(reference);
      if (index < 0) {
        return el.appendChild(child);
      }
      children.splice(index, 0, child);
      child.parentNode = el;
      el._text = "";
      return child;
    };
    el.removeChild = (child) => {
      const index = children.indexOf(child);
      if (index >= 0) {
        children.splice(index, 1);
      }
      child.parentNode = null;
      return child;
    };
    el.replaceChildren = (...nodes) => {
      for (const child of children.slice()) {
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
      for (const handler of (el._listeners.get(type) || []).slice()) {
        handler(event);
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
      return children.some((child) =>
        child && typeof child.contains === "function" ? child.contains(node) : false,
      );
    };
    el.querySelectorAll = () => [];
    return el;
  }

  function buildEvent(type, target, extra = {}) {
    const event = {
      type,
      target,
      defaultPrevented: false,
      propagationStopped: false,
      ...extra,
    };
    if (typeof event.preventDefault === "function") {
      const original = event.preventDefault;
      event.preventDefault = () => {
        event.defaultPrevented = true;
        original.call(event);
      };
    } else {
      event.preventDefault = () => {
        event.defaultPrevented = true;
      };
    }
    if (typeof event.stopPropagation === "function") {
      const original = event.stopPropagation;
      event.stopPropagation = () => {
        event.propagationStopped = true;
        original.call(event);
      };
    } else {
      event.stopPropagation = () => {
        event.propagationStopped = true;
      };
    }
    return event;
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
    if (typeof selector === "string" && selector.includes("main")) {
      return walkElements(doc.body).find((el) => el.tagName === "MAIN") || null;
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

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of childNodesList(root)) {
    walkElements(child, out);
  }
  return out;
}

function findAll(root, predicate) {
  return walkElements(root).filter(predicate);
}

function findByRole(root, role) {
  return findAll(
    root,
    (el) => typeof el.getAttribute === "function" && el.getAttribute("data-role") === role,
  );
}

function findByAttr(root, name, value) {
  return findAll(
    root,
    (el) => typeof el.getAttribute === "function" && el.getAttribute(name) === value,
  );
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
  const children = childNodesList(root);
  if (children.length > 0) {
    return children.map((child) => textOf(child)).join("");
  }
  return root.textContent || "";
}

async function settle(rounds = 12) {
  for (let index = 0; index < rounds; index += 1) {
    await Promise.resolve();
  }
}

// --------------------------------------------------------------------------- fixtures

function makeTaskDetail(overrides = {}) {
  const payload = typeof overrides.payload === "string" ? overrides.payload : "";
  const suffix = payload ? ` ${payload}` : "";
  const base = {
    id: "T-287",
    title: `Fixture task T-287${suffix}`,
    objective: `Implement accessible task drawer${suffix}`,
    description: `Read-only task details${suffix}`,
    expected_output: "Drawer, viewport and collapse helpers",
    inputs: ["dashboard/static/js/dom.mjs", "dashboard/static/js/format.mjs"],
    acceptance_criteria: ["Dialog semantics and focus return", `Payload remains inert${suffix}`],
    covers: ["FR-019", "FR-021", "FR-022", "NFR-005"],
    owned_paths: ["dashboard/static/js/task-drawer.mjs", `generated/${payload || "safe"}/path.js`],
    depends_on: ["T-001", "T-286"],
    dependents: ["T-288"],
    wave: "W20",
    agent_profile: "frontend-engineer",
    agent: "test-engineer",
    assignment_override: {
      from: "frontend-engineer",
      to: "test-engineer",
      reason: `Fixture override${suffix}`,
    },
    model: "opencode-go/deepseek-v4.1-flash#default",
    model_lock_version: 1,
    model_verification: "VERIFIED",
    complexity: "medium",
    risk: "medium",
    testing_required: true,
    review_required: true,
    status: "IN_PROGRESS",
    freshness: {
      state: "ACTIVE",
      reason: "fresh_evidence_within_active_ttl",
      evidence_at: "2026-12-30T12:04:52+00:00",
      thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
    },
    attempts: 1,
    started_at: "2026-12-30T12:00:00+00:00",
    completed_at: null,
    files_changed: ["dashboard/static/js/task-drawer.mjs"],
    deliverables: ["dashboard/static/js/task-drawer.mjs"],
    tests: [
      {
        command: "node --test dashboard/tests/frontend/node/drawer-viewport.test.mjs",
        exit_code: 0,
        summary: "Passed.",
        output: "ok",
      },
      {
        command: "python3 -m unittest",
        exit_code: 1,
        summary: "Failed.",
        output: `Traceback line${suffix}`,
      },
    ],
    failure: payload ? `Failure${suffix}` : null,
    summary: "Implemented task drawer helpers.",
    notes: {
      findings: ["No blocking findings."],
      risks: ["Focus trap relies on drawer DOM."],
      assumptions: ["Node 20+ available."],
      dependencies: ["T-025", "T-026"],
      recommended_next_actions: ["Integrate in T-028."],
    },
    related_reviews: [
      {
        id: "RV-001",
        phase: "execution",
        reviewer: "frontend-reviewer",
        dimension: "code",
        verdict: "PASS",
        summary: `Code review passed${suffix}`,
        file: "REVIEWS/execution/code-review.json",
        created_at: "2026-12-30T12:03:00+00:00",
        plan_version: 1,
        wave: "W20",
        wave_generation: 1,
        round: 1,
        findings: [
          {
            id: "F-001",
            review_id: "RV-001",
            severity: "Low",
            category: "ux",
            description: `Minor note${suffix}`,
            evidence: "drawer-viewport.cases.mjs",
            component: "T-027",
            fix: "Clarify guidance.",
            acceptance: "Reviewed in test.",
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
        review_id: "RV-001",
        severity: "Low",
        category: "ux",
        description: `Minor note${suffix}`,
        evidence: "drawer-viewport.cases.mjs",
        component: "T-027",
        fix: "Clarify guidance.",
        acceptance: "Reviewed in test.",
        status: "OPEN",
        resolution: null,
        resolved_at: null,
      },
    ],
    derived: true,
    authority_note:
      "Freshness and related scopes are derived views; canonical task state and orchctl gates remain authoritative.",
  };
  return { ...base, ...overrides };
}

function makeWheelEvent(deltaY, extra = {}) {
  let prevented = false;
  const event = {
    deltaY,
    clientX: 200,
    clientY: 150,
    defaultPrevented: false,
    preventDefault() {
      prevented = true;
      event.defaultPrevented = true;
    },
    ...extra,
  };
  event.wasPrevented = () => prevented;
  return event;
}

function assertFiniteTransform(state, label) {
  assertTrue(Number.isFinite(state.zoom), `${label}: finite zoom`);
  assertTrue(Number.isFinite(state.panX), `${label}: finite panX`);
  assertTrue(Number.isFinite(state.panY), `${label}: finite panY`);
  assertTrue(Number.isFinite(state.transform.x), `${label}: finite transform x`);
  assertFalse(state.transform.transform.includes("NaN"), `${label}: no NaN transform`);
  assertFalse(state.transform.transform.includes("undefined"), `${label}: no undefined transform`);
}

function assertPanWithinBounds(state, label) {
  const scaledWidth = state.bounds.width * state.zoom;
  const scaledHeight = state.bounds.height * state.zoom;
  const minX = Math.min(0, state.viewport.width - scaledWidth);
  const maxX = Math.max(0, state.viewport.width - scaledWidth);
  const minY = Math.min(0, state.viewport.height - scaledHeight);
  const maxY = Math.max(0, state.viewport.height - scaledHeight);
  assertTrue(
    state.panX >= minX - 0.001 && state.panX <= maxX + 0.001,
    `${label}: panX ${state.panX} within [${minX}, ${maxX}]`,
  );
  assertTrue(
    state.panY >= minY - 0.001 && state.panY <= maxY + 0.001,
    `${label}: panY ${state.panY} within [${minY}, ${maxY}]`,
  );
}

// --------------------------------------------------------------------------- cases

export const cases = [
  {
    name: "task-drawer: dialog semantics, pure state transitions and normalized task detail",
    async fn() {
      const semantics = taskDrawer.buildTaskDrawerSemantics({ idPrefix: "td" });
      assertEqual(semantics.role, "dialog", "dialog role");
      assertEqual(semantics["aria-modal"], "true", "aria-modal true");
      assertEqual(semantics["aria-labelledby"], "td-title", "labelledby title id");
      assertEqual(semantics["aria-describedby"], "td-description", "describedby description id");
      assertEqual(semantics.tabindex, "-1", "drawer container tabindex");
      assertDeepEqual(semantics.attrs, {
        role: "dialog",
        "aria-modal": "true",
        "aria-labelledby": "td-title",
        "aria-describedby": "td-description",
        tabindex: "-1",
      });
      assertEqual(taskDrawer.getDrawerAriaAttributes, taskDrawer.buildTaskDrawerSemantics, "aria attrs alias");
      assertEqual(taskDrawer.TASK_DRAWER_VERSION, "1.0", "drawer version");
      assertEqual(taskDrawer.WORKFLOW_CONTROLS_STYLESHEET, "/static/css/workflow-controls.css", "stylesheet path");
      assertDeepEqual(taskDrawer.styles, ["/static/css/workflow-controls.css"], "styles export");

      let state = taskDrawer.createTaskDrawerState();
      assertEqual(state.open, false, "initial closed");
      assertEqual(state.status, "closed", "initial status closed");
      state = taskDrawer.reduceTaskDrawerState(state, { type: "open", taskId: "T-287", originTaskId: "T-287", requestToken: 1 });
      assertEqual(state.open, true, "open state");
      assertEqual(state.status, "loading", "open -> loading");
      state = taskDrawer.reduceTaskDrawerState(state, { type: "loaded", detail: { id: "T-287" }, requestToken: 1 });
      assertEqual(state.status, "ready", "loaded -> ready");
      assertEqual(state.detail.id, "T-287", "loaded detail");
      const ignored = taskDrawer.reduceTaskDrawerState(state, { type: "loaded", detail: { id: "T-001" }, requestToken: 99 });
      assertEqual(ignored, state, "stale request token ignored");
      state = taskDrawer.reduceTaskDrawerState(state, { type: "error", error: { code: "not_found" }, requestToken: 1 });
      assertEqual(state.status, "unknown_task", "not_found -> unknown_task");
      assertEqual(state.error.preserveGraph, true, "error preserves graph");
      state = taskDrawer.reduceTaskDrawerState(state, { type: "close" });
      assertEqual(state.open, false, "closed after close");
      assertEqual(state.status, "closed", "closed status");

      assertTrue(taskDrawer.isValidTaskId("T-287"), "valid task id");
      assertTrue(taskDrawer.isValidTaskId("task_1-a"), "valid task id with underscore");
      for (const invalid of ["", "T.1", "../T-1", "T 1", "a".repeat(65), "T/1", "-T1"]) {
        assertFalse(taskDrawer.isValidTaskId(invalid), `invalid task id: ${invalid}`);
      }
      assertFalse(taskDrawer.validateTaskIdSelection("T.1").valid, "invalid id selection");
      assertEqual(taskDrawer.validateTaskIdSelection("T.1").code, "invalid_task_id", "invalid id code");

      const detail = taskDrawer.normalizeTaskDetail({ ok: true, data: makeTaskDetail() });
      assertEqual(detail.id, "T-287", "normalized id");
      assertEqual(detail.freshness.state, "ACTIVE", "freshness state");
      assertEqual(detail.freshness.reason, "fresh_evidence_within_active_ttl", "freshness reason");
      assertIncludes(detail.freshness.evidenceLabel, "Last evidence: 2026-12-30 12:04:52 UTC", "freshness last evidence");
      assertIncludes(detail.freshness.limitation, "not proven process liveness", "freshness limitation");
      assertEqual(detail.agent_profile, "frontend-engineer", "agent profile");
      assertEqual(detail.agent, "test-engineer", "assigned agent");
      assertEqual(detail.hasOverride, true, "override flag");
      assertIncludes(detail.assignmentOverride.label, "frontend-engineer → test-engineer", "override label");
      assertEqual(detail.modelVerification.level, "VERIFIED", "model verification level");
      assertIncludes(detail.modelVerification.limitation, "not provider-side attestation", "verification limitation");
      assertEqual(detail.tests.length, 2, "tests count");
      assertEqual(detail.tests[0].passed, true, "test exit 0 passed");
      assertEqual(detail.tests[1].exit_code, 1, "test exit code preserved");
      assertEqual(detail.related_reviews.length, 1, "related reviews");
      assertEqual(detail.related_reviews[0].findings.length, 1, "related review findings");
      assertEqual(detail.related_findings.length, 1, "related findings");
      assertEqual(detail.notes.recommended_next_actions.length, 1, "notes normalized");
      assertEqual(detail.authorityNote, makeTaskDetail().authority_note, "authority note");
      assertEqual(detail.mutationControls.length, 0, "no mutation controls");
      assertEqual(detail.readOnly, true, "read-only flag");
      assertTrue(detail.limitations.some((item) => item.includes("Read-only task detail drawer")), "read-only limitation");
      assertTrue(
        detail.limitations.some((item) => item.includes("orchctl gates remain authoritative")),
        "authority limitation",
      );

      const rawSnapshot = JSON.stringify(makeTaskDetail());
      await taskDrawer.normalizeTaskDetail(makeTaskDetail());
      assertEqual(JSON.stringify(makeTaskDetail()), rawSnapshot, "normalization input fixture intact");
    },
  },
  {
    name: "task-drawer: safe text-only rendering covers freshness, model, tests, files, reviews and dependency callbacks",
    async fn() {
      const doc = createFakeDocument();
      const shell = taskDrawer.renderTaskDrawerShell(doc, { idPrefix: "safe" });
      assertEqual(shell.root.getAttribute("role"), "dialog", "shell role dialog");
      assertEqual(shell.root.getAttribute("aria-modal"), "true", "shell aria-modal");
      assertEqual(shell.root.getAttribute("aria-labelledby"), shell.titleId, "shell labelledby");
      assertEqual(shell.root.getAttribute("aria-describedby"), shell.descriptionId, "shell describedby");
      assertEqual(doc.getElementById(shell.titleId), shell.title, "title id registered");
      assertEqual(doc.getElementById(shell.descriptionId), shell.description, "description id registered");
      assertEqual(shell.title.getAttribute("data-role"), "drawer-title", "title role");
      assertEqual(shell.closeButton.tagName, "BUTTON", "close button tag");
      assertEqual(shell.closeButton.getAttribute("type"), "button", "close type button");
      assertEqual(shell.closeButton.getAttribute("aria-label"), taskDrawer.TASK_DRAWER_CLOSE_LABEL, "close label");
      assertEqual(shell.closeButton.getAttribute("data-drawer-initial-focus"), "true", "initial focus marker");
      assertEqual(shell.root.hidden, true, "shell starts hidden");
      assertEqual(shell.root.getAttribute("data-role"), "task-drawer", "drawer data role");

      const navCalls = [];
      const content = taskDrawer.renderTaskDetailContent(
        doc,
        makeTaskDetail({ payload: XSS_PAYLOAD }),
        {
          onNavigateTask(taskId, meta) {
            navCalls.push({ taskId, meta });
          },
        },
      );
      assertEqual(content.getAttribute("data-role"), "drawer-detail", "detail role");
      assertEqual(content.getAttribute("data-task-id"), "T-287", "detail task id");

      const allElements = walkElements(content);
      for (const dangerousTag of ["SCRIPT", "IMG", "IFRAME", "OBJECT", "EMBED", "STYLE"]) {
        assertEqual(collectByTag(content, dangerousTag).length, 0, `no ${dangerousTag} created from payload`);
      }
      for (const el of allElements) {
        assertEqual(el.getAttribute("onerror"), null, "no onerror attribute");
        assertEqual(el.getAttribute("onclick"), null, "no onclick attribute");
      }
      const allText = textOf(content);
      assertIncludes(allText, "<script>alert(\"xss\")</script>", "payload text inert");
      assertIncludes(allText, "Reason: Fresh evidence within the active time window", "freshness reason text");
      assertIncludes(allText, "Last evidence: 2026-12-30 12:04:52 UTC", "freshness evidence text");
      assertIncludes(allText, "not proven process liveness", "freshness limitation text");
      assertIncludes(allText, "Verified (dispatch-level)", "model verification label");
      assertIncludes(allText, "not provider-side attestation", "verification limitation text");
      assertIncludes(allText, "node --test dashboard/tests/frontend/node/drawer-viewport.test.mjs", "test command");
      assertIncludes(allText, "Exit code 1", "test exit code");
      assertIncludes(allText, "Traceback line", "test output");
      assertIncludes(allText, "RV-001 · code · PASS", "related review rendered");
      assertIncludes(allText, "F-001 · Low · OPEN", "related finding rendered");
      assertIncludes(allText, "Recommended next actions", "notes rendered");
      assertIncludes(allText, "Files and deliverables", "files section rendered");
      assertIncludes(allText, "Read-only task detail drawer", "read-only note rendered");
      assertIncludes(allText, "orchctl gates remain authoritative", "authority note rendered");

      const depButtons = findByRole(content, "dependency-link");
      assertEqual(depButtons.length, 3, "two dependencies + one dependent navigation buttons");
      assertEqual(depButtons[0].tagName, "BUTTON", "dependency control is button");
      assertEqual(depButtons[0].getAttribute("type"), "button", "dependency type button");
      assertEqual(depButtons[0].getAttribute("data-task-id"), "T-001", "dependency task id");
      assertEqual(depButtons[0].getAttribute("aria-label"), "Open task T-001", "dependency accessible name");
      depButtons[0].click();
      assertEqual(navCalls.length, 1, "dependency callback invoked");
      assertEqual(navCalls[0].taskId, "T-001", "dependency callback task id");
      assertEqual(navCalls[0].meta.relation, "depends_on", "dependency callback relation");
      assertEqual(navCalls[0].meta.sourceTaskId, "T-287", "dependency callback source id");
      depButtons[2].click();
      assertEqual(navCalls[1].taskId, "T-288", "dependent navigation task id");
      assertEqual(navCalls[1].meta.relation, "dependents", "dependent navigation relation");

      for (const forbiddenTag of ["FORM", "INPUT", "SELECT", "TEXTAREA"]) {
        assertEqual(collectByTag(content, forbiddenTag).length, 0, `no ${forbiddenTag} control in detail`);
      }
      const buttons = collectByTag(content, "BUTTON");
      assertEqual(buttons.length, 3, "only dependency buttons in ready detail");
      assertTrue(
        buttons.every((button) => button.getAttribute("data-role") === "dependency-link"),
        "ready detail buttons are read-only navigation only",
      );
      assertEqual(findByRole(content, "drawer-retry").length, 0, "no retry control in ready state");

      // Missing/invalid dependency ids render inert text instead of callback buttons.
      const invalidDepCalls = [];
      const invalidDetail = taskDrawer.renderTaskDetailContent(
        doc,
        makeTaskDetail({ depends_on: ["T.1", "T-001"], dependents: [] }),
        { onNavigateTask: (taskId) => invalidDepCalls.push(taskId) },
      );
      const invalidDepButtons = findByRole(invalidDetail, "dependency-link");
      assertEqual(invalidDepButtons.length, 1, "only valid dependency id becomes a button");
      assertIncludes(textOf(invalidDetail), "T.1", "invalid dependency id shown as inert text");
      invalidDepButtons[0].click();
      assertEqual(invalidDepCalls, ["T-001"], "invalid dependency id never triggers navigation");
    },
  },
  {
    name: "task-drawer: focus move-in, Tab containment, background inert and Escape/close return focus to origin",
    async fn() {
      const doc = createFakeDocument();
      const main = doc.createElement("main");
      main.setAttribute("id", "main-content");
      doc.body.appendChild(main);
      const graph = doc.createElement("div");
      graph.setAttribute("data-role", "workflow-graph");
      graph.setAttribute("aria-hidden", "false");
      const origin = doc.createElement("button");
      origin.setAttribute("type", "button");
      origin.setAttribute("data-task-id", "T-287");
      origin.setAttribute("data-focus-key", "node:T-287");
      origin.textContent = "T-287";
      graph.appendChild(origin);
      const rail = doc.createElement("aside");
      rail.textContent = "Legend";
      doc.body.appendChild(graph);
      doc.body.appendChild(rail);
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const closed = [];
      const handle = taskDrawer.mountTaskDrawer(container, {
        document: doc,
        idPrefix: "focus-drawer",
        onClose(info) {
          closed.push(info);
        },
      });
      const drawer = handle.element;
      assertEqual(drawer.getAttribute("role"), "dialog", "role dialog");
      assertEqual(drawer.getAttribute("aria-modal"), "true", "aria-modal true");
      assertEqual(drawer.getAttribute("aria-labelledby"), "focus-drawer-title", "labelledby");
      assertEqual(drawer.getAttribute("aria-describedby"), "focus-drawer-description", "describedby");
      assertEqual(doc.getElementById("focus-drawer-title").textContent, "Task details", "title element");
      assertTrue(textOf(doc.getElementById("focus-drawer-description")).includes("Press Escape"), "description explains Escape");

      origin.focus();
      assertEqual(doc.activeElement, origin, "origin focused before open");
      const openResult = await handle.open("T-287", { origin });
      assertEqual(openResult.ok, true, "open ok");
      assertTrue(handle.isOpen(), "drawer open");
      assertEqual(drawer.hidden, false, "drawer visible");
      assertEqual(doc.activeElement, handle.closeButton, "focus moved into drawer close button");
      assertTrue(taskDrawer.isFocusContainedInDrawer(drawer, doc), "focus contained in drawer");
      assertEqual(graph.getAttribute("inert"), "true", "background graph inert");
      assertEqual(graph.getAttribute("aria-hidden"), "true", "background graph aria-hidden");
      assertEqual(rail.getAttribute("aria-hidden"), "true", "background rail aria-hidden");
      assertEqual(main.getAttribute("aria-hidden"), "true", "background main aria-hidden");

      // Ready content adds dependency navigation buttons inside the trap.
      handle.setReady(makeTaskDetail());
      assertEqual(handle.getState().status, "ready", "ready after setReady");
      const focusables = taskDrawer.getDrawerFocusableElements(drawer);
      assertTrue(focusables.length >= 4, "close + dependency buttons focusable");
      assertEqual(focusables[0], handle.closeButton, "close button first focusable");
      const last = focusables[focusables.length - 1];
      last.focus();
      assertEqual(doc.activeElement, last, "last focusable focused");
      const tabForward = doc.dispatch("keydown", { key: "Tab", shiftKey: false });
      assertTrue(tabForward.defaultPrevented, "forward Tab wrap prevented default");
      assertEqual(doc.activeElement, handle.closeButton, "Tab from last wraps to first");
      const tabBack = doc.dispatch("keydown", { key: "Tab", shiftKey: true });
      assertTrue(tabBack.defaultPrevented, "backward Tab wrap prevented default");
      assertEqual(doc.activeElement, last, "Shift+Tab from first wraps to last");

      // Focus outside the drawer is pulled back inside.
      origin.focus();
      const outsideTab = doc.dispatch("keydown", { key: "Tab" });
      assertTrue(outsideTab.defaultPrevented, "outside Tab prevented");
      assertEqual(doc.activeElement, handle.closeButton, "outside focus pulled to first focusable");
      assertTrue(taskDrawer.isFocusContainedInDrawer(drawer, doc), "focus contained after recovery");

      // Escape closes, restores background attributes and returns focus to the origin.
      const escapeEvent = doc.dispatch("keydown", { key: "Escape" });
      assertTrue(escapeEvent.defaultPrevented, "Escape handled");
      assertEqual(handle.isOpen(), false, "drawer closed on Escape");
      assertEqual(drawer.hidden, true, "drawer hidden after close");
      assertEqual(doc.activeElement, origin, "focus returned to originating task node");
      assertEqual(graph.getAttribute("inert"), null, "background inert removed");
      assertEqual(graph.getAttribute("aria-hidden"), "false", "prior aria-hidden restored");
      assertEqual(rail.getAttribute("aria-hidden"), null, "rail aria-hidden removed");
      assertEqual(main.getAttribute("aria-hidden"), null, "main aria-hidden removed");
      assertEqual(closed.length, 1, "onClose called once");
      assertEqual(closed[0].reason, "escape", "close reason escape");
      assertEqual(closed[0].restoredFocus, true, "close reports restored focus");
      assertEqual(closed[0].taskId, "T-287", "close reports task id");
      assertEqual(handle.getState().restoredFocus, true, "state records restored focus");

      // Reopen and close via the close control.
      origin.focus();
      await handle.open("T-287", { origin });
      handle.closeButton.click();
      assertEqual(handle.isOpen(), false, "close control closes drawer");
      assertEqual(doc.activeElement, origin, "close control returns focus to origin");
      assertEqual(closed.length, 2, "onClose called second time");
      assertEqual(closed[1].reason, "close-control", "close control reason");
      assertEqual(doc.listenerCount("keydown"), 0, "document keydown listener removed after close");
      handle.destroy();
      assertEqual(container.childNodes.length, 0, "destroy removes drawer root");
    },
  },
  {
    name: "task-drawer: loading, error, retry and dependency navigation controller contract",
    async fn() {
      const doc = createFakeDocument();
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const origin = doc.createElement("button");
      origin.setAttribute("data-task-id", "T-287");
      doc.body.appendChild(origin);
      let loadCalls = 0;
      const navCalls = [];
      const errors = [];
      const handle = taskDrawer.mountTaskDrawer(container, {
        document: doc,
        idPrefix: "controller-drawer",
        async loadTask(taskId) {
          loadCalls += 1;
          if (loadCalls === 1) {
            const error = new Error("CANARY /home/secret ses_CANARY token=abc");
            error.code = "engine_degraded";
            throw error;
          }
          return makeTaskDetail({ id: taskId });
        },
        onNavigateTask(taskId, meta) {
          navCalls.push({ taskId, meta });
        },
      });
      origin.focus();
      const openPromise = handle.open("T-287", { origin });
      assertEqual(handle.getState().status, "loading", "open enters loading immediately");
      const loading = findByRole(handle.element, "drawer-loading")[0];
      assertTrue(Boolean(loading), "loading state rendered");
      assertEqual(loading.getAttribute("role"), "status", "loading role status");
      assertEqual(loading.getAttribute("aria-live"), "polite", "loading polite live");
      assertIncludes(textOf(loading), "Loading task T-287...", "loading text");
      await openPromise;
      assertEqual(handle.getState().status, "error", "loader failure -> error state");
      const errorEl = findByRole(handle.element, "drawer-error")[0];
      assertTrue(Boolean(errorEl), "error state rendered");
      assertEqual(errorEl.getAttribute("role"), "alert", "error role alert");
      assertEqual(errorEl.getAttribute("data-error-kind"), "error", "error kind");
      assertEqual(errorEl.getAttribute("data-error-code"), "engine_degraded", "error code");
      assertEqual(errorEl.getAttribute("data-preserve-graph"), "true", "error preserves graph");
      const errorText = textOf(errorEl);
      assertIncludes(errorText, "Task details could not be loaded", "error title/message");
      assertFalse(errorText.includes("/home/secret"), "absolute path sanitized");
      assertFalse(errorText.includes("ses_CANARY"), "session id sanitized");
      assertFalse(errorText.includes("token=abc"), "token assignment sanitized");
      assertIncludes(errorText, "token=<redacted>", "token placeholder appears");
      const retry = findByRole(errorEl, "drawer-retry")[0];
      assertTrue(Boolean(retry), "retry control present for retryable error");
      assertEqual(retry.tagName, "BUTTON", "retry is button");
      assertEqual(retry.getAttribute("type"), "button", "retry type button");
      assertEqual(retry.getAttribute("aria-label"), taskDrawer.TASK_DRAWER_RETRY_LABEL, "retry accessible name");
      assertTrue(taskDrawer.isFocusContainedInDrawer(handle.element, doc), "focus remains contained after error");
      errors.push(errorEl.getAttribute("data-error-kind"));

      retry.click();
      assertEqual(handle.getState().status, "loading", "retry enters loading");
      await settle();
      assertEqual(loadCalls, 2, "retry invoked loader again");
      assertEqual(handle.getState().status, "ready", "retry success -> ready");
      assertEqual(findByRole(handle.element, "drawer-retry").length, 0, "retry absent in ready state");
      const detail = findByRole(handle.element, "drawer-detail")[0];
      assertTrue(Boolean(detail), "detail rendered after retry");
      assertIncludes(textOf(detail), "Fixture task T-287", "detail title rendered");
      assertTrue(taskDrawer.isFocusContainedInDrawer(handle.element, doc), "focus contained after ready");

      const depButton = findByRole(detail, "dependency-link")[0];
      depButton.click();
      assertEqual(navCalls.length, 1, "dependency navigation callback invoked");
      assertEqual(navCalls[0].taskId, "T-001", "dependency callback id");
      assertEqual(navCalls[0].meta.relation, "depends_on", "dependency callback relation");
      assertEqual(navCalls[0].meta.sourceTaskId, "T-287", "dependency callback source");
      assertEqual(loadCalls, 2, "external callback navigation does not reload inside drawer");

      const navigationResult = handle.navigateToTask("T-286", { relation: "depends_on" });
      assertEqual(navigationResult.ok, true, "navigateToTask accepted valid id");
      assertEqual(navCalls.length, 2, "navigateToTask invokes callback");
      assertEqual(navCalls[1].taskId, "T-286", "navigateToTask id");
      const invalidNavigation = handle.navigateToTask("T.1");
      assertEqual(invalidNavigation.ok, false, "navigateToTask rejects invalid id");
      assertEqual(invalidNavigation.reason, "invalid_task_id", "invalid navigation reason");

      // Retrying without a loader returns a structured no_loader result.
      handle.close({ restoreFocus: true });
      assertEqual(doc.activeElement, origin, "focus returned to origin");
      const noLoaderHandle = taskDrawer.mountTaskDrawer(doc.createElement("div"), {
        document: doc,
        idPrefix: "no-loader",
      });
      await noLoaderHandle.open("T-001", { origin });
      assertEqual(noLoaderHandle.getState().status, "loading", "no-loader open remains loading");
      const noLoaderRetry = await noLoaderHandle.retry();
      assertEqual(noLoaderRetry.ok, false, "retry without loader reports failure");
      assertEqual(noLoaderRetry.reason, "no_loader", "retry no_loader reason");
      noLoaderHandle.destroy();
      handle.destroy();
      assertEqual(errors, ["error"], "error kinds recorded");
    },
  },
  {
    name: "task-drawer: unknown/stale task id hooks and controller errors preserve the graph",
    async fn() {
      const doc = createFakeDocument();
      const graph = doc.createElement("div");
      graph.setAttribute("data-role", "workflow-graph");
      doc.body.appendChild(graph);
      const origin = doc.createElement("button");
      origin.setAttribute("data-task-id", "T-001");
      graph.appendChild(origin);
      const container = doc.createElement("div");
      doc.body.appendChild(container);

      const unknown = taskDrawer.classifyTaskError(
        { code: "not_found", message: "task not found" },
        { requestedTaskId: "T-999", selectedTaskId: "T-999" },
      );
      assertEqual(unknown.kind, "unknown_task", "not_found classified unknown_task");
      assertEqual(unknown.canRetry, false, "unknown_task not retryable by default");
      assertEqual(unknown.preserveGraph, true, "unknown_task preserves graph");
      assertTrue(unknown.message.includes("T-999"), "unknown task message includes safe id");
      assertTrue(unknown.recoveryHint.includes("workflow graph remains available"), "unknown recovery hint");
      assertTrue(taskDrawer.isUnknownTaskError({ code: "invalid_task_id" }), "invalid id is unknown task");
      assertFalse(taskDrawer.isRetryableTaskError({ code: "not_found" }), "unknown task not retryable");

      const stale = taskDrawer.classifyTaskError(
        { code: "stale_task", message: "task removed" },
        { requestedTaskId: "T-001", selectedTaskId: "T-001" },
      );
      assertEqual(stale.kind, "stale_task", "stale code classified stale_task");
      assertEqual(stale.preserveGraph, true, "stale preserves graph");
      assertTrue(stale.message.includes("no longer part of the current workflow"), "stale message");
      assertTrue(taskDrawer.isStaleTaskError({ code: "stale_task" }), "stale helper");
      const mismatch = taskDrawer.resolveSelectedTaskError({
        selectedTaskId: "T-001",
        requestedTaskId: "T-001",
        detail: { id: "T-002" },
      });
      assertEqual(mismatch.kind, "stale_task", "detail id mismatch resolves stale");
      const invalid = taskDrawer.resolveSelectedTaskError({ selectedTaskId: "T.1" });
      assertEqual(invalid.kind, "unknown_task", "invalid selected id resolves unknown");
      const validSelection = taskDrawer.resolveSelectedTaskError({
        selectedTaskId: "T-001",
        requestedTaskId: "T-001",
        detail: { id: "T-001" },
      });
      assertEqual(validSelection, null, "valid matching selection resolves null");
      const revisionStale = taskDrawer.resolveSelectedTaskError({
        selectedTaskId: "T-001",
        detail: { id: "T-001" },
        currentRevision: `sha256:${"b".repeat(64)}`,
        responseRevision: `sha256:${"a".repeat(64)}`,
        staleOnRevisionMismatch: true,
      });
      assertEqual(revisionStale.kind, "stale_task", "revision mismatch stale hook");
      const retryable = taskDrawer.classifyTaskError({ code: "engine_timeout", message: "CANARY /home/secret ses_CANARY" });
      assertEqual(retryable.kind, "error", "timeout classified error");
      assertEqual(retryable.retryable, true, "timeout retryable");
      assertFalse(retryable.message.includes("/home/secret"), "error message path redacted");
      assertFalse(retryable.message.includes("ses_CANARY"), "error message session redacted");

      let loaderCalls = 0;
      const handle = taskDrawer.mountTaskDrawer(container, {
        document: doc,
        idPrefix: "unknown-drawer",
        async loadTask() {
          loaderCalls += 1;
          return makeTaskDetail({ id: "T-999" });
        },
      });
      origin.focus();
      const invalidOpen = await handle.open("T.1", { origin });
      assertEqual(invalidOpen.state.status, "unknown_task", "invalid id opens unknown state");
      assertEqual(loaderCalls, 0, "invalid id never calls loader");
      const invalidError = findByRole(handle.element, "drawer-error")[0];
      assertEqual(invalidError.getAttribute("data-error-kind"), "unknown_task", "invalid error kind");
      assertIncludes(textOf(invalidError), "Task not found", "invalid error title");
      assertEqual(findByRole(invalidError, "drawer-retry").length, 0, "unknown error has no retry control");
      assertEqual(graph.hidden, false, "graph remains present (not hidden)");
      handle.close({ restoreFocus: false });

      const staleOpen = await handle.open("T-001", { origin });
      assertEqual(loaderCalls, 1, "valid id calls loader");
      assertEqual(staleOpen.state.status, "stale_task", "mismatched detail id becomes stale");
      const staleError = findByRole(handle.element, "drawer-error")[0];
      assertEqual(staleError.getAttribute("data-error-kind"), "stale_task", "stale error kind");
      assertIncludes(textOf(staleError), "stale", "stale error title");
      assertTrue(textOf(staleError).includes("workflow graph remains available"), "stale preserves graph note");
      handle.destroy();
    },
  },
  {
    name: "viewport: bounded zoom/pan, semantic metadata and determinism on 300-node layout bounds",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const layout = layoutDag(model);
      assertTrue(layout.bounds.width > 0 && layout.bounds.height > 0, "300-node layout has finite bounds");
      const selection = "T-287";
      const filters = { wave: "W20", status: "", freshness: "" };
      const base = viewport.createViewportState({
        layout,
        viewport: { width: 1280, height: 800 },
        selection,
        filters,
      });
      assertEqual(base.version, "1.0", "viewport version");
      assertEqual(viewport.ZOOM_MIN, 0.25, "min zoom");
      assertEqual(viewport.ZOOM_MAX, 3, "max zoom");
      assertEqual(viewport.ZOOM_MIN, SEMANTIC_ZOOM.minZoom, "min zoom aligns with layout semantic zoom");
      assertEqual(viewport.ZOOM_MAX, SEMANTIC_ZOOM.maxZoom, "max zoom aligns with layout semantic zoom");
      assertEqual(base.zoom, 1, "default zoom 100%");
      assertEqual(base.zoomPercent, 100, "zoom percent label");
      assertEqual(base.selection, selection, "selection preserved in state");
      assertEqual(base.selectedTaskId, selection, "selectedTaskId derived");
      assertEqual(base.filters, filters, "filters preserved in state");
      assertFiniteTransform(base, "base");
      assertPanWithinBounds(base, "base");

      let zoomedIn = base;
      for (let index = 0; index < 20; index += 1) {
        zoomedIn = viewport.zoomIn(zoomedIn);
      }
      assertEqual(zoomedIn.zoom, 3, "zoomIn clamps to max 3x");
      assertEqual(zoomedIn.atMaxZoom, true, "atMaxZoom true");
      assertEqual(zoomedIn.canZoomIn, false, "canZoomIn false at max");
      const atMaxAgain = viewport.zoomIn(zoomedIn);
      assertEqual(atMaxAgain.zoom, 3, "zoomIn at max is idempotent");
      assertEqual(atMaxAgain.selection, selection, "selection preserved at max zoom");
      assertEqual(atMaxAgain.filters, filters, "filters preserved at max zoom");
      assertPanWithinBounds(atMaxAgain, "max zoom");

      let zoomedOut = base;
      for (let index = 0; index < 30; index += 1) {
        zoomedOut = viewport.zoomOut(zoomedOut);
      }
      assertEqual(zoomedOut.zoom, 0.25, "zoomOut clamps to min 0.25x");
      assertEqual(zoomedOut.atMinZoom, true, "atMinZoom true");
      assertEqual(zoomedOut.canZoomOut, false, "canZoomOut false at min");
      assertEqual(zoomedOut.selection, selection, "selection preserved at min zoom");
      assertEqual(zoomedOut.filters, filters, "filters preserved at min zoom");
      assertFiniteTransform(zoomedOut, "min zoom");
      assertPanWithinBounds(zoomedOut, "min zoom");
      assertEqual(viewport.clampZoom(0), 0.25, "zero clamps to min");
      assertEqual(viewport.clampZoom(99), 3, "huge clamps to max");
      assertEqual(viewport.clampZoom("not-a-number"), 1, "invalid zoom falls back to 1");

      const anchor = { x: 320, y: 240 };
      const anchored = viewport.zoomAtPoint(base, 1.4, anchor);
      assertEqual(anchored.zoom, 1.4, "zoomAtPoint sets zoom");
      assertEqual(anchored.selection, selection, "zoomAtPoint preserves selection");
      assertEqual(anchored.filters, filters, "zoomAtPoint preserves filters");
      assertFiniteTransform(anchored, "zoomAtPoint");
      assertPanWithinBounds(anchored, "zoomAtPoint");
      const worldBeforeX = (anchor.x - base.panX) / base.zoom;
      const worldBeforeY = (anchor.y - base.panY) / base.zoom;
      const worldAfterX = (anchor.x - anchored.panX) / anchored.zoom;
      const worldAfterY = (anchor.y - anchored.panY) / anchored.zoom;
      assertTrue(Math.abs(worldBeforeX - worldAfterX) < 0.01, "anchor world x stable");
      assertTrue(Math.abs(worldBeforeY - worldAfterY) < 0.01, "anchor world y stable");

      const pannedFar = viewport.panBy(base, 999999, 999999);
      assertFiniteTransform(pannedFar, "panned +");
      assertPanWithinBounds(pannedFar, "panned +");
      const pannedNeg = viewport.panBy(base, -999999, -999999);
      assertFiniteTransform(pannedNeg, "panned -");
      assertPanWithinBounds(pannedNeg, "panned -");
      assertEqual(viewport.panBy(base, 0, 0), base, "zero pan is identity");
      assertEqual(pannedFar.selection, selection, "pan preserves selection");
      assertEqual(pannedFar.filters, filters, "pan preserves filters");

      const zoomA = viewport.zoomIn(viewport.zoomIn(base));
      const zoomB = viewport.zoomIn(viewport.zoomIn(base));
      assertEqual(JSON.stringify(zoomA), JSON.stringify(zoomB), "zoom deterministic");
      const svgBox = viewport.toSvgViewBox(zoomedOut);
      assertTrue(Number.isFinite(svgBox.width) && svgBox.width > 0, "viewBox width finite");
      assertTrue(Number.isFinite(svgBox.height) && svgBox.height > 0, "viewBox height finite");
      assertFalse(svgBox.viewBox.includes("NaN"), "viewBox no NaN");

      assertEqual(viewport.createViewportState({ zoom: 0.4 }).semanticZoom.level, "overview", "overview semantic zoom");
      assertEqual(viewport.createViewportState({ zoom: 0.7 }).semanticZoom.labelMode, "id-status", "compact semantic zoom");
      assertEqual(viewport.createViewportState({ zoom: 1.2 }).semanticZoom.level, "detail", "detail semantic zoom");
      assertEqual(viewport.createViewportState({ zoom: 0.4 }).semanticZoom.level, viewport.createViewportState({ zoom: 0.4 }).semanticZoom.level, "semantic metadata stable");
    },
  },
  {
    name: "viewport: fit-to-view and reset for the 300-node layout preserve selection and filters",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const layout = layoutDag(model);
      const selection = { taskId: "T-286" };
      const filters = { wave: "W20", freshness: "REVIEWING" };
      const viewportSize = { width: 1280, height: 800 };
      const base = viewport.createViewportState({
        layout,
        viewport: viewportSize,
        selection,
        filters,
      });
      const snapshot = JSON.stringify(base);

      const fitted = viewport.fitToBounds(base, { padding: 24 });
      assertEqual(JSON.stringify(base), snapshot, "fit does not mutate input state");
      assertTrue(fitted.zoom >= 0.25 && fitted.zoom <= 3, "fit zoom within bounds");
      const expectedRawZoom = Math.min(
        (viewportSize.width - 48) / layout.bounds.width,
        (viewportSize.height - 48) / layout.bounds.height,
      );
      const expectedZoom = viewport.clampZoom(expectedRawZoom);
      assertEqual(fitted.zoom, expectedZoom, "fit zoom uses available bounds and padding");
      assertEqual(fitted.selection, selection, "fit preserves selection");
      assertEqual(fitted.filters, filters, "fit preserves filters");
      assertEqual(fitted.selectedTaskId, "T-286", "fit preserves derived selectedTaskId");
      assertEqual(fitted.lastAction, "fit", "fit action recorded");
      assertFiniteTransform(fitted, "fit");
      assertPanWithinBounds(fitted, "fit");
      const fitAgain = viewport.fitToBounds(base, { padding: 24 });
      assertEqual(JSON.stringify(fitted), JSON.stringify(fitAgain), "fit deterministic");
      // Centered content remains within the bounded pan range.
      const centeredPanX = (viewportSize.width - layout.bounds.width * fitted.zoom) / 2;
      const centeredPanY = (viewportSize.height - layout.bounds.height * fitted.zoom) / 2;
      assertTrue(Math.abs(fitted.panX - centeredPanX) < 1, "fit panX centered");
      assertTrue(Math.abs(fitted.panY - centeredPanY) < 1, "fit panY centered");

      const reset = viewport.resetViewport(base);
      assertEqual(reset.zoom, 1, "reset zoom 1");
      assertEqual(reset.panX, 0, "reset panX 0");
      assertEqual(reset.panY, 0, "reset panY 0");
      assertEqual(reset.isDefault, true, "reset isDefault true");
      assertEqual(reset.lastAction, "reset", "reset action recorded");
      assertEqual(reset.selection, selection, "reset preserves selection");
      assertEqual(reset.filters, filters, "reset preserves filters");
      assertEqual(JSON.stringify(viewport.resetViewport(base)), JSON.stringify(reset), "reset deterministic");
      assertEqual(JSON.stringify(viewport.resetView(reset)), JSON.stringify(reset), "reset idempotent");

      const huge = viewport.fitToBounds(base, {
        bounds: { width: 100000, height: 100000 },
        padding: 12,
      });
      assertEqual(huge.zoom, 0.25, "fit clamps extremely large bounds to min zoom");
      assertTrue(huge.selection === selection && huge.filters === filters, "huge fit preserves context");
      assertPanWithinBounds(huge, "huge fit");
      const fallback = viewport.createViewportState({ bounds: { width: 0, height: -5 } });
      assertTrue(fallback.bounds.width > 0 && fallback.bounds.height > 0, "invalid bounds use finite fallback");
      assertPanWithinBounds(fallback, "fallback bounds");
    },
  },
  {
    name: "viewport: keyboard mappings avoid browser/AT conflicts, reduced motion and accessible controls",
    async fn() {
      const selection = "T-287";
      const filters = { wave: "W20" };
      const base = viewport.createViewportState({
        bounds: { width: 720, height: 240 },
        viewport: { width: 960, height: 600 },
        selection,
        filters,
      });
      const actions = [];
      function send(key, extra = {}) {
        const stateBefore = base;
        return viewport.handleViewportKeydown(
          {
            key,
            shiftKey: false,
            ctrlKey: false,
            metaKey: false,
            altKey: false,
            defaultPrevented: false,
            target: { tagName: "DIV", getAttribute: () => null },
            ...extra,
          },
          stateBefore,
          {
            onAction(action, nextState) {
              actions.push({ action, zoom: nextState.zoom });
            },
          },
        );
      }
      const zoomInResult = send("+");
      assertEqual(zoomInResult.handled, true, "+ handled");
      assertEqual(zoomInResult.action, "zoom-in", "+ action");
      assertEqual(zoomInResult.preventDefault, true, "+ prevents default");
      assertTrue(zoomInResult.state.zoom > base.zoom, "+ zooms in");
      assertEqual(zoomInResult.state.selection, selection, "+ preserves selection");
      assertEqual(zoomInResult.state.filters, filters, "+ preserves filters");
      assertEqual(send("=").action, "zoom-in", "= zooms in");
      const zoomOutResult = send("-");
      assertEqual(zoomOutResult.action, "zoom-out", "- zooms out");
      assertTrue(zoomOutResult.state.zoom < base.zoom, "- decreases zoom");
      assertEqual(send("_").action, "zoom-out", "_ zooms out");
      assertEqual(send("0").action, "reset", "0 resets");
      assertEqual(send("0").state.isDefault, true, "0 resets to defaults");
      assertEqual(send("r").action, "reset", "r resets");
      assertEqual(send("f").action, "fit", "f fits");
      assertEqual(send("F").action, "fit", "F fits");
      assertEqual(send("Home").action, "fit", "Home fits");
      for (const [key, action] of [
        ["ArrowLeft", "pan-left"],
        ["ArrowRight", "pan-right"],
        ["ArrowUp", "pan-up"],
        ["ArrowDown", "pan-down"],
      ]) {
        const result = send(key);
        assertEqual(result.handled, true, `${key} handled`);
        assertEqual(result.action, action, `${key} action`);
        assertEqual(result.state.selection, selection, `${key} preserves selection`);
        assertEqual(result.state.filters, filters, `${key} preserves filters`);
      }
      assertTrue(actions.length >= 8, "onAction callback invoked per handled key");

      // Shift+arrow pans farther than a plain arrow, within pan bounds.
      const plainLeft = send("ArrowLeft").state;
      const shiftLeft = send("ArrowLeft", { shiftKey: true }).state;
      assertEqual(plainLeft.panX, 80, "plain ArrowLeft pans 80px");
      assertEqual(shiftLeft.panX, 240, "Shift+ArrowLeft pans 240px");
      assertEqual(shiftLeft.filters, filters, "shift pan preserves filters");

      // Conflict avoidance: modifier chords, editable targets and unbound keys are ignored.
      const conflictCases = [
        { key: "+", ctrlKey: true },
        { key: "-", metaKey: true },
        { key: "+", altKey: true },
        { key: "+", target: { tagName: "INPUT", getAttribute: () => null } },
        { key: "f", target: { tagName: "TEXTAREA", getAttribute: () => null } },
        { key: "r", target: { tagName: "DIV", getAttribute: (name) => (name === "contenteditable" ? "true" : null) } },
        { key: "x" },
        { key: "Escape" },
        { key: "+", defaultPrevented: true },
      ];
      for (const conflict of conflictCases) {
        let prevented = false;
        const ignored = viewport.handleViewportKeydown(
          {
            shiftKey: false,
            ctrlKey: false,
            metaKey: false,
            altKey: false,
            defaultPrevented: false,
            target: { tagName: "DIV", getAttribute: () => null },
            preventDefault() {
              prevented = true;
            },
            ...conflict,
          },
          base,
        );
        assertEqual(ignored.handled, false, `ignored key conflict ${JSON.stringify(conflict)}`);
        assertEqual(prevented, false, "ignored key never prevents default");
      }
      assertFalse(
        viewport.shouldHandleViewportKey({
          key: "+",
          ctrlKey: true,
          target: { tagName: "DIV" },
        }),
        "ctrl chord ignored",
      );
      assertTrue(
        viewport.shouldHandleViewportKey({
          key: "+",
          target: { tagName: "DIV" },
        }),
        "plain key handled",
      );
      const region = {
        contains(target) {
          return target === region || target.parentNode === region;
        },
      };
      const outsideRegion = viewport.handleViewportKeydown(
        { key: "f", target: { tagName: "DIV" } },
        base,
        { region },
      );
      assertEqual(outsideRegion.handled, false, "event outside region ignored");
      const insideTarget = { tagName: "DIV", parentNode: region };
      const insideRegion = viewport.handleViewportKeydown(
        { key: "f", target: insideTarget },
        base,
        { region },
      );
      assertEqual(insideRegion.handled, true, "event inside region handled");

      // Reduced motion flag and accessible control names/states.
      const reduced = viewport.getMotionPreference({ reducedMotion: true });
      assertEqual(reduced.reducedMotion, true, "reduced motion flag");
      assertEqual(reduced.shouldAnimate, false, "reduced motion disables animation");
      assertEqual(reduced.durationMs, 0, "reduced motion duration 0");
      assertEqual(reduced.transition, "none", "reduced motion transition none");
      const normalMotion = viewport.getMotionPreference({ reducedMotion: false });
      assertEqual(normalMotion.reducedMotion, false, "normal motion flag");
      assertEqual(normalMotion.durationMs, 150, "normal motion duration");
      assertIncludes(normalMotion.transition, "transform 150ms ease", "normal transition metadata");
      const reducedState = viewport.createViewportState({ reducedMotion: true });
      assertEqual(reducedState.reducedMotion, true, "state carries reducedMotion flag");
      assertEqual(reducedState.motion.transition, "none", "state motion transition none");

      const controls = viewport.getViewportControls(base);
      assertEqual(controls.length, 4, "four viewport controls");
      assertDeepEqual(
        controls.map((control) => control.action),
        ["zoom-in", "zoom-out", "fit", "reset"],
        "control order deterministic",
      );
      for (const control of controls) {
        assertTrue(control.ariaLabel.length > 0, `accessible name ${control.action}`);
        assertTrue(control.keyShortcuts.length > 0, `key shortcut metadata ${control.action}`);
        assertTrue(control["aria-keyshortcuts"].length > 0, `aria-keyshortcuts ${control.action}`);
        assertEqual(control.disabled, false, `enabled at default ${control.action}`);
      }
      const maxState = viewport.createViewportState({ zoom: 3 });
      assertEqual(viewport.getViewportControls(maxState)[0].disabled, true, "zoom-in disabled at max");
      assertEqual(viewport.getViewportControls(maxState)[0]["aria-disabled"], "true", "zoom-in aria-disabled at max");
      const minState = viewport.createViewportState({ zoom: 0.25 });
      assertEqual(viewport.getViewportControls(minState)[1].disabled, true, "zoom-out disabled at min");
      assertEqual(viewport.getViewportControls(minState)[1]["aria-disabled"], "true", "zoom-out aria-disabled at min");
      const controlState = viewport.getViewportControlState(base);
      assertEqual(controlState.ariaLabel, "Zoom 100 percent", "zoom control state aria label");
      assertIncludes(controlState.description, "Zoom 100%", "state description zoom");

      const doc = createFakeDocument();
      const clicked = [];
      const toolbar = viewport.renderViewportControls(doc, {
        state: base,
        idPrefix: "vp",
        onAction(action) {
          clicked.push(action);
        },
      });
      assertEqual(toolbar.getAttribute("role"), "toolbar", "toolbar role");
      assertEqual(toolbar.getAttribute("aria-label"), "Graph viewport controls", "toolbar label");
      assertEqual(toolbar.getAttribute("data-role"), "viewport-controls", "toolbar data role");
      const buttons = findByRole(toolbar, "viewport-control");
      assertEqual(buttons.length, 4, "toolbar buttons count");
      for (const button of buttons) {
        assertEqual(button.tagName, "BUTTON", "control is button");
        assertEqual(button.getAttribute("type"), "button", "control type button");
        assertTrue(Boolean(button.getAttribute("aria-label")), "control aria label");
        assertTrue(Boolean(button.getAttribute("aria-keyshortcuts")), "control aria keyshortcuts");
        assertTrue(Boolean(button.getAttribute("aria-describedby")), "control describedby help");
      }
      buttons[0].click();
      assertEqual(clicked, ["zoom-in"], "control click invokes action callback");
      const status = findByRole(toolbar, "viewport-status")[0];
      assertEqual(status.getAttribute("role"), "status", "status role");
      assertEqual(status.getAttribute("aria-live"), "polite", "status polite live");
      assertIncludes(textOf(status), "Zoom 100%. Pan 0, 0.", "status text");
      const help = findByRole(toolbar, "viewport-help")[0];
      assertIncludes(textOf(help), "+ or = zoom in", "keyboard help text");
      assertIncludes(textOf(help), "Arrow keys pan", "arrow pan help text");
      assertIncludes(textOf(help), "Ctrl/Meta/Alt", "browser conflict guidance");
      viewport.syncViewportControls(toolbar, maxState);
      assertEqual(buttons[0].disabled, true, "sync disables zoom-in at max");
      assertEqual(buttons[0].getAttribute("aria-disabled"), "true", "sync sets aria-disabled");
      assertIncludes(textOf(status), "Zoom 300%", "sync updates status text");
    },
  },
  {
    name: "viewport: wheel page-scroll prevention and pan gestures suppress accidental node activation",
    async fn() {
      const base = viewport.createViewportState({
        bounds: { width: 720, height: 240 },
        viewport: { width: 960, height: 600 },
        selection: "T-287",
        filters: { wave: "W20" },
      });
      assertEqual(viewport.VIEWPORT_WHEEL_LISTENER_OPTIONS.passive, false, "wheel listener requires passive false");

      const wheelIn = makeWheelEvent(-100);
      const zoomed = viewport.handleViewportWheel(wheelIn, base, { anchor: { x: 300, y: 200 } });
      assertEqual(zoomed.handled, true, "wheel handled");
      assertEqual(zoomed.action, "wheel-zoom", "wheel action");
      assertTrue(zoomed.state.zoom > base.zoom, "negative delta zooms in");
      assertEqual(zoomed.preventDefault, true, "wheel preventDefault intent");
      assertEqual(zoomed.pageScrollPrevented, true, "page scroll prevented flag");
      assertTrue(wheelIn.wasPrevented(), "wheel event preventDefault called");
      assertEqual(zoomed.state.selection, "T-287", "wheel preserves selection");
      assertEqual(zoomed.state.filters, base.filters, "wheel preserves filters");

      const wheelOutEvent = makeWheelEvent(100);
      const zoomedOut = viewport.handleViewportWheel(wheelOutEvent, base);
      assertTrue(zoomedOut.state.zoom < base.zoom, "positive delta zooms out");
      assertTrue(wheelOutEvent.wasPrevented(), "wheel out prevented page scroll");
      const zeroWheel = makeWheelEvent(0);
      const zeroResult = viewport.handleViewportWheel(zeroWheel, base);
      assertEqual(zeroResult.handled, false, "zero delta ignored");
      assertFalse(zeroWheel.wasPrevented(), "zero delta not prevented");
      const disabledWheel = makeWheelEvent(-100);
      const disabledResult = viewport.handleViewportWheel(disabledWheel, base, { allowWheel: false });
      assertEqual(disabledResult.handled, false, "allowWheel false ignores wheel");
      assertFalse(disabledWheel.wasPrevented(), "disabled wheel not prevented");
      const manualEvent = makeWheelEvent(-20);
      assertEqual(viewport.preventWheelPageScroll(manualEvent), true, "helper prevents page scroll");
      assertTrue(manualEvent.wasPrevented(), "helper calls preventDefault");
      assertEqual(viewport.preventWheelPageScroll(manualEvent, false), false, "helper respects enabled false");

      // Click without drag is allowed to activate a node.
      const gesture = viewport.createPanGesture({ threshold: 4 });
      gesture.start(100, 100, 1);
      const smallMove = gesture.move(102, 101);
      assertEqual(smallMove.dragged, false, "small movement is not a drag");
      assertEqual(smallMove.suppressClick, false, "small movement does not suppress click");
      const clickEnd = gesture.end(102, 101);
      assertEqual(clickEnd.wasDragging, false, "click gesture not dragging");
      assertEqual(clickEnd.suppressClick, false, "click gesture allows activation");
      const clickEvent = {
        defaultPrevented: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
        stopPropagation() {},
      };
      assertEqual(viewport.shouldSuppressNodeActivation(gesture), false, "click not suppressed");
      assertEqual(viewport.suppressAccidentalNodeActivation(clickEvent, gesture), false, "click activation proceeds");
      assertFalse(clickEvent.defaultPrevented, "click event not prevented");

      // Dragging suppresses accidental node activation and prevents page scroll.
      const drag = viewport.createPanGesture({ threshold: 4 });
      drag.start(100, 100, 2);
      const moveEvent = makeWheelEvent(0);
      const dragMove = drag.move(125, 110, moveEvent);
      assertEqual(dragMove.dragged, true, "drag exceeds threshold");
      assertEqual(dragMove.deltaX, 25, "drag deltaX");
      assertEqual(dragMove.deltaY, 10, "drag deltaY");
      assertEqual(dragMove.suppressClick, true, "drag flags click suppression");
      assertTrue(moveEvent.wasPrevented(), "drag move prevents page scroll");
      assertTrue(drag.isDragging(), "gesture reports dragging");
      const endEvent = makeWheelEvent(0);
      let stopped = false;
      const dragEnd = drag.end(130, 115, {
        ...endEvent,
        stopPropagation() {
          stopped = true;
        },
      });
      assertEqual(dragEnd.wasDragging, true, "drag end was dragging");
      assertEqual(dragEnd.suppressClick, true, "drag end suppresses click");
      assertTrue(endEvent.wasPrevented(), "drag end prevents page scroll");
      assertTrue(stopped, "drag end stops propagation");
      const nodeClick = {
        defaultPrevented: false,
        propagationStopped: false,
        preventDefault() {
          this.defaultPrevented = true;
        },
        stopPropagation() {
          this.propagationStopped = true;
        },
      };
      assertEqual(viewport.shouldSuppressNodeActivation(drag), true, "drag suppresses activation");
      assertEqual(viewport.suppressAccidentalNodeActivation(nodeClick, drag), true, "node activation suppressed after drag");
      assertTrue(nodeClick.defaultPrevented, "accidental click prevented");
      assertTrue(nodeClick.propagationStopped, "accidental click propagation stopped");
      const panned = viewport.panFromGesture(base, dragMove.deltaX, dragMove.deltaY);
      assertEqual(panned.selection, "T-287", "gesture pan preserves selection");
      assertEqual(panned.filters, base.filters, "gesture pan preserves filters");
      assertTrue(panned.panX !== base.panX || panned.panY !== base.panY, "gesture pan changes pan");

      drag.start(10, 10);
      drag.move(40, 40);
      assertTrue(drag.isDragging(), "dragging before cancel");
      assertEqual(drag.cancel().wasDragging, true, "cancel reports previous drag");
      assertEqual(drag.isDragging(), false, "cancel stops drag");
      assertEqual(drag.didDrag(), false, "cancel clears drag state");
    },
  },
  {
    name: "collapse: wave/group toggles, preserving selection/filters and deterministic dag-layout recompute",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const selection = { taskId: "T-287" };
      const filters = { wave: "W20", freshness: "ACTIVE" };
      let state = collapse.createCollapseState({ selection, filters });
      assertEqual(state.version, "1.0", "collapse version");
      assertEqual(state.waves.length, 0, "initially expanded waves");
      assertEqual(state.groups.length, 0, "initially expanded groups");
      assertEqual(state.selection, selection, "selection stored");
      assertEqual(state.filters, filters, "filters stored");

      state = collapse.toggleWaveCollapse(state, "W20");
      assertDeepEqual(state.waves, ["W20"], "W20 collapsed");
      assertTrue(collapse.isWaveCollapsed(state, "W20"), "isWaveCollapsed true");
      assertFalse(collapse.isWaveCollapsed(state, "W1"), "W1 still expanded");
      assertEqual(state.selection, selection, "toggle preserves selection");
      assertEqual(state.filters, filters, "toggle preserves filters");
      const expanded = collapse.toggleWaveCollapse(state, "W20");
      assertDeepEqual(expanded.waves, [], "W20 expanded again");
      assertEqual(collapse.expandWave(collapse.collapseWave(expanded, "W1"), "W1").waves.length, 0, "collapse/expand helpers");

      let multi = collapse.setWaveCollapsed(state, "W1", true);
      assertDeepEqual(multi.waves, ["W1", "W20"], "waves sorted code-point");
      multi = collapse.collapseAllWaves(multi, ["W20", "W2", "W1"]);
      assertDeepEqual(multi.waves, ["W1", "W2", "W20"], "collapseAllWaves sorted unique");
      assertDeepEqual(collapse.expandAllWaves(multi).waves, [], "expandAllWaves clears");
      assertEqual(collapse.toggleWaveCollapse(multi, "W20").waves.includes("W20"), false, "toggle removes collapsed wave");

      let grouped = collapse.createCollapseState({
        selection,
        filters,
        waveGroups: [{ id: "G1", label: "Foundation", waveIds: ["W1", "W2"] }],
      });
      grouped = collapse.toggleGroupCollapse(grouped, "G1");
      assertDeepEqual(grouped.groups, ["G1"], "G1 collapsed");
      assertTrue(collapse.isGroupCollapsed(grouped, "G1"), "isGroupCollapsed true");
      assertEqual(grouped.selection, selection, "group toggle preserves selection");
      assertEqual(collapse.expandGroup(grouped, "G1").groups.length, 0, "group expand");

      const collapsedW20 = collapse.collapseWave(collapse.createCollapseState({ selection, filters }), "W20");
      const recomputedA = collapse.recomputeCollapseLayout(model, collapsedW20);
      const recomputedB = collapse.recomputeCollapseLayout(model, collapsedW20);
      assertEqual(JSON.stringify(recomputedA), JSON.stringify(recomputedB), "collapse recompute deterministic");
      const baseLayout = layoutDag(model);
      assertEqual(recomputedA.layout.collapsed.waves[0], "W20", "layout receives collapsed waves");
      assertEqual(recomputedA.layout.hiddenNodeIds.length, 15, "W20 hides 15 nodes");
      assertEqual(recomputedA.layout.nodes.length, 285, "285 visible nodes after collapse");
      assertEqual(recomputedA.layout.topologySignature, baseLayout.topologySignature, "collapse keeps topology signature stable");
      assertTrue(recomputedA.layout.hiddenEdges.length > 0, "hidden edges reported");
      assertEqual(recomputedA.layout.edges.length + recomputedA.layout.hiddenEdges.length, 299, "edge accounting");
      assertEqual(JSON.stringify(recomputedA.layout.positions["T-001"]), JSON.stringify(baseLayout.positions["T-001"]), "earlier positions stable");
      assertEqual(recomputedA.selection, selection, "recompute preserves selection");
      assertEqual(recomputedA.filters, filters, "recompute preserves filters");
      assertEqual(recomputedA.selectionPreserved, true, "recompute selectionPreserved flag");
      assertEqual(recomputedA.filtersPreserved, true, "recompute filtersPreserved flag");
      assertEqual(recomputedA.selectionHiddenByCollapse, true, "hidden selection recorded");
      assertEqual(recomputedA.selectionHiddenReason, "collapsed-wave", "hidden selection reason");
      assertEqual(recomputedA.hiddenNodeIds.length, 15, "hiddenNodeIds exposed");
      assertEqual(recomputedA.deterministic, true, "deterministic flag");

      // Filter visibility merges with collapse options.
      const filtered = collapse.recomputeCollapseLayout(model, collapse.createCollapseState({ selection: "T-001", filters }), {
        filterResult: { nodeIds: ["T-001", "T-002", "T-286"] },
      });
      assertEqual(filtered.layout.nodes.length, 3, "filter visibleNodeIds limits layout nodes");
      assertTrue(filtered.layout.nodes.every((node) => ["T-001", "T-002", "T-286"].includes(node.id)), "only filtered nodes visible");
      assertEqual(filtered.selection, "T-001", "filtered recompute preserves selection");

      // Refresh preserves context and prunes missing collapsed ids.
      const previous = collapse.createCollapseState({
        waves: ["W20", "W99"],
        groups: ["G1", "G-MISSING"],
        selection,
        filters,
        revision: `sha256:${"a".repeat(64)}`,
      });
      const refreshed = collapse.preserveCollapseAcrossRefresh(previous, recomputedA.layout, {
        revision: `sha256:${"b".repeat(64)}`,
      });
      assertDeepEqual(refreshed.waves, ["W20"], "existing collapsed wave preserved, missing pruned");
      assertDeepEqual(refreshed.groups, [], "missing group pruned");
      assertDeepEqual(refreshed.removedWaves, ["W99"], "removed waves reported");
      assertDeepEqual(refreshed.removedGroups, ["G-MISSING", "G1"], "removed groups reported");
      assertEqual(refreshed.selection, selection, "refresh preserves selection");
      assertEqual(refreshed.filters, filters, "refresh preserves filters");
      assertEqual(refreshed.selectionPreserved, true, "refresh selectionPreserved");
      assertEqual(refreshed.filtersPreserved, true, "refresh filtersPreserved");
      assertEqual(refreshed.collapsedPreserved, true, "refresh collapsedPreserved");
      assertEqual(refreshed.selectionHiddenByCollapse, true, "refresh flags hidden selection");
      assertEqual(refreshed.revision, `sha256:${"b".repeat(64)}`, "refresh updates revision");

      const contextUpdated = collapse.updateCollapseContext(previous, {
        selection: "T-001",
        filters: { wave: "W1" },
      });
      assertDeepEqual(contextUpdated.waves, ["W20", "W99"], "context update preserves collapse");
      assertEqual(contextUpdated.selection, "T-001", "context update selection");
      assertDeepEqual(contextUpdated.filters, { wave: "W1" }, "context update filters");
      const iterationOptions = collapse.applyCollapseStateToLayoutOptions(collapsedW20, {
        visibleNodeIds: ["T-001", "T-287"],
        zoom: 0.7,
      });
      assertDeepEqual(iterationOptions.collapsedWaveIds, ["W20"], "layout options collapsedWaveIds");
      assertDeepEqual(iterationOptions.collapsed.groups, [], "layout options nested groups");
      assertDeepEqual(iterationOptions.visibleNodeIds, ["T-001", "T-287"], "layout options visibleNodeIds");
      assertEqual(iterationOptions.zoom, 0.7, "layout options other fields preserved");
      const summary = collapse.getCollapseSummary(recomputedA.layout, collapsedW20);
      assertEqual(summary.collapsedWaveCount, 1, "summary collapsed wave count");
      assertEqual(summary.visibleNodes, 285, "summary visible nodes");
      assertEqual(summary.hiddenNodes, 15, "summary hidden nodes");
      assertEqual(summary.totalNodes, 300, "summary total nodes");
    },
  },
  {
    name: "collapse: bounded DOM/progressive budget, semantic zoom and accessible toggle controls on 300-task fixture",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const layout = layoutDag(model);
      assertEqual(collapse.DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedNodes, 320, "default node cap");
      assertEqual(collapse.LARGE_GRAPH_TASK_THRESHOLD, 150, "large-graph threshold");

      const budget = collapse.computeLargeGraphBudget(layout);
      assertEqual(budget.largeGraph, true, "300-task layout is large graph");
      assertEqual(budget.total.tasks, 300, "budget total tasks");
      assertEqual(budget.total.nodes, 300, "budget total nodes");
      assertEqual(budget.total.edges, 299, "budget total edges");
      assertEqual(budget.total.lanes, 20, "budget total lanes");
      assertEqual(budget.total.groups, 0, "budget total groups");
      assertEqual(budget.withinBudget, true, "300/20 fixture fits bounded default budget");
      assertEqual(budget.needsProgressive, false, "no progressive needed within default budget");
      assertEqual(budget.strategy, "full", "full strategy within budget");
      assertTrue(budget.total.estimatedDomElements <= budget.limits.maxDomElements, "estimated DOM within cap");
      assertTrue(budget.total.estimatedDomElements >= 900, "estimated DOM counts nodes/edges/lanes");
      assertEqual(collapse.estimateDomElements(layout), budget.total.estimatedDomElements, "estimate helper agrees");

      const defaultPlan = collapse.planProgressiveRender(layout, {
        selection: "T-287",
        filters: { wave: "W20" },
      });
      assertEqual(defaultPlan.nodes.length, 300, "default plan includes all nodes");
      assertEqual(defaultPlan.edges.length, 299, "default plan includes all edges");
      assertEqual(defaultPlan.lanes.length, 20, "default plan includes all lanes");
      assertEqual(defaultPlan.omitted.nodes, 0, "default plan omits no nodes");
      assertEqual(defaultPlan.withinBudget, true, "default plan within budget");
      assertEqual(defaultPlan.bounded, true, "default plan bounded");
      assertEqual(defaultPlan.selectionIncluded, true, "default plan includes selected task");
      assertEqual(defaultPlan.selection, "T-287", "default plan preserves selection");
      assertEqual(defaultPlan.filters.wave, "W20", "default plan preserves filters");
      assertEqual(defaultPlan.progressive.hasMore, false, "default plan has no more pages");

      const tightBudget = {
        maxRenderedNodes: 50,
        maxRenderedEdges: 40,
        maxRenderedLanes: 8,
        maxRenderedGroups: 2,
        maxDomElements: 200,
        batchSize: 20,
      };
      const tightMeta = collapse.computeLargeGraphBudget(layout, { budget: tightBudget });
      assertEqual(tightMeta.withinBudget, false, "tight budget is exceeded");
      assertEqual(tightMeta.needsProgressive, true, "tight budget needs progressive rendering");
      assertEqual(tightMeta.strategy, "progressive", "progressive strategy");
      assertTrue(tightMeta.overBy.nodes > 0, "overBy nodes reported");
      assertTrue(tightMeta.overBy.edges > 0, "overBy edges reported");
      assertTrue(tightMeta.overBy.domElements > 0, "overBy domElements reported");

      const plan = collapse.planProgressiveRender(layout, {
        budget: tightBudget,
        selection: "T-287",
        filters: { wave: "W20" },
      });
      const planAgain = collapse.planProgressiveRender(layout, {
        budget: tightBudget,
        selection: "T-287",
        filters: { wave: "W20" },
      });
      assertEqual(JSON.stringify(plan), JSON.stringify(planAgain), "progressive plan deterministic");
      assertTrue(plan.nodes.length <= 50, "node count capped at tight budget");
      assertEqual(plan.nodes.length, 50, "plan fills bounded node budget");
      assertTrue(plan.edges.length <= 40, "edge count capped at tight budget");
      assertTrue(plan.lanes.length <= 8, "lane count capped at tight budget");
      assertTrue(plan.groups.length <= 2, "group count capped at tight budget");
      assertEqual(plan.bounded, true, "plan bounded flag");
      assertEqual(plan.selectionIncluded, true, "selection retained outside normal window");
      assertTrue(plan.nodeIds.includes("T-287"), "selected node id included");
      assertEqual(plan.selection, "T-287", "plan selection preserved");
      assertEqual(plan.filters.wave, "W20", "plan filters preserved");
      assertEqual(plan.selectionPreserved, true, "plan selectionPreserved");
      assertEqual(plan.filtersPreserved, true, "plan filtersPreserved");
      assertEqual(plan.omitted.nodes, 250, "omitted node accounting");
      const includedNodeSet = new Set(plan.nodeIds);
      assertTrue(
        plan.edges.every((edge) => includedNodeSet.has(edge.source) && includedNodeSet.has(edge.target)),
        "included edges only reference included nodes",
      );
      assertTrue(
        plan.nodeIds.every((id) => layout.nodes.some((node) => node.id === id)),
        "included node ids originate from layout",
      );
      assertEqual(plan.progressive.hasMore, true, "progressive plan has more nodes");
      assertTrue(plan.progressive.nextOffset > 0, "progressive next offset reported");
      assertEqual(plan.counts.nodes, plan.nodes.length, "plan counts nodes");
      assertEqual(plan.counts.omittedNodes, plan.omitted.nodes, "plan counts omitted nodes");
      const nextPage = collapse.planProgressiveRender(layout, {
        budget: tightBudget,
        selection: "T-287",
        filters: { wave: "W20" },
        offset: plan.progressive.nextOffset,
      });
      assertTrue(nextPage.nodes.length <= 50, "next page bounded");
      assertTrue(nextPage.nodeIds.includes("T-287"), "priority selection retained on next page");
      assertTrue(nextPage.progressive.offset > plan.progressive.offset, "next page advances offset");

      assertEqual(collapse.SEMANTIC_ZOOM_THRESHOLDS.overviewMax, SEMANTIC_ZOOM.thresholds.overviewMax, "overview threshold matches layout");
      assertEqual(collapse.SEMANTIC_ZOOM_THRESHOLDS.compactMax, SEMANTIC_ZOOM.thresholds.compactMax, "compact threshold matches layout");
      assertEqual(collapse.getSemanticZoomMode(0.4).level, "overview", "semantic overview");
      assertEqual(collapse.getSemanticZoomMode(0.4).labelMode, "id-only", "semantic overview label mode");
      assertEqual(collapse.getSemanticZoomMode(0.7).level, "compact", "semantic compact");
      assertEqual(collapse.getSemanticZoomMode(0.7).labelMode, "id-status", "semantic compact label mode");
      assertEqual(collapse.getSemanticZoomMode(1.2).level, "detail", "semantic detail");
      assertEqual(collapse.getSemanticZoomMode(1.2).labelMode, "full", "semantic detail label mode");
      assertDeepEqual(collapse.getSemanticZoomThresholds(), collapse.SEMANTIC_ZOOM_THRESHOLDS, "thresholds copy");
      const layoutNode = layout.nodes.find((node) => node.id === "T-001");
      const overviewLabel = collapse.simplifyNodeLabel(layoutNode, 0.4);
      assertEqual(overviewLabel.level, "overview", "simplified overview level");
      assertEqual(overviewLabel.label, "T-001", "overview simplifies to id only");
      const compactLabel = collapse.simplifyNodeLabel(layoutNode, 0.7);
      assertIncludes(compactLabel.label, "T-001", "compact label includes id");
      assertIncludes(compactLabel.label, "Completed", "compact label includes status");
      assertIncludes(compactLabel.label, "COMPLETED", "compact label includes freshness");
      assertFalse(compactLabel.label.includes("Fixture task T-001"), "compact label omits title");
      const detailLabel = collapse.simplifyNodeLabel(layoutNode, 1.2);
      assertIncludes(detailLabel.label, "Fixture task T-001", "detail label includes title");
      const longNode = { id: "T-LONG", title: "x".repeat(400), statusLabel: "Pending", status: "PENDING", freshness: { state: "WAITING" }, gateStatus: "PENDING" };
      const longLabel = collapse.simplifyNodeLabel(longNode, 1.2, { maxLabelChars: 40 });
      assertTrue(longLabel.label.length <= 40, "label length bounded");
      assertTrue(longLabel.label.endsWith("..."), "truncated label ellipsis");
      const simplified = collapse.simplifyNodeLabels(layout.nodes.slice(0, 5), 0.4);
      assertEqual(simplified.length, 5, "simplifyNodeLabels count");
      assertDeepEqual(
        simplified.map((entry) => entry.label),
        ["T-001", "T-002", "T-003", "T-004", "T-005"],
        "overview labels deterministic id order",
      );

      const collapsedState = collapse.collapseWave(collapse.createCollapseState(), "W20");
      const waveControls = collapse.getWaveToggleControls(layout, collapsedState);
      assertEqual(waveControls.length, 20, "one accessible toggle per wave");
      const w20Control = waveControls.find((control) => control.waveId === "W20");
      const w1Control = waveControls.find((control) => control.waveId === "W1");
      assertEqual(w20Control.label, "Expand wave W20", "collapsed wave expand label");
      assertEqual(w20Control.ariaExpanded, "false", "collapsed wave aria-expanded false");
      assertIncludes(w20Control.ariaLabel, "Expand wave W20 (15 tasks)", "collapsed wave accessible name");
      assertEqual(w20Control.ariaControls, "dag-lane-W20", "wave aria-controls id");
      assertEqual(w20Control.hiddenCount, 15, "collapsed wave hidden count");
      assertEqual(w1Control.label, "Collapse wave W1", "expanded wave collapse label");
      assertEqual(w1Control.ariaExpanded, "true", "expanded wave aria-expanded true");
      assertEqual(w1Control.visibleTaskCount, 15, "expanded wave visible task count");
      const groupLayout = layoutDag(model, {
        waveGroups: [{ id: "G1", label: "Foundation", waveIds: ["W1", "W2"] }],
        collapsedGroupIds: ["G1"],
      });
      const groupControls = collapse.getGroupToggleControls(groupLayout, collapse.createCollapseState({ groups: ["G1"] }));
      assertEqual(groupControls.length, 1, "one group toggle control");
      assertEqual(groupControls[0].groupId, "G1", "group control id");
      assertEqual(groupControls[0].label, "Expand group Foundation", "collapsed group label");
      assertEqual(groupControls[0].ariaExpanded, "false", "collapsed group aria-expanded");
      assertIncludes(groupControls[0].ariaLabel, "2 waves", "group accessible count");
      assertEqual(groupControls[0].ariaControls, "dag-group-G1", "group aria-controls id");
    },
  },
  {
    name: "dag-render: countDomElements/countDomNodes and getChildNodes handle non-Array NodeList/array-like childNodes safely",
    async fn() {
      const textNode = { nodeType: 3, textContent: "hello" };
      const commentNode = { nodeType: 8, textContent: "ignored" };
      const span = {
        nodeType: 1,
        tagName: "SPAN",
        childNodes: { length: 1, item(index) { return index === 0 ? textNode : null; } },
      };
      const bold = {
        nodeType: 1,
        tagName: "B",
        childNodes: { length: 0, item() { return null; } },
      };
      const itemOnlyChildren = [span, commentNode, bold];
      const itemOnly = {
        nodeType: 1,
        tagName: "DIV",
        childNodes: {
          length: itemOnlyChildren.length,
          item(index) { return index >= 0 && index < itemOnlyChildren.length ? itemOnlyChildren[index] : null; },
        },
      };
      assertEqual(dagRender.getChildNodes(itemOnly).length, 3, "getChildNodes supports item-only array-like childNodes");
      assertEqual(dagRender.countDomElements(itemOnly), 3, "countDomElements recurses item-only childNodes and ignores text/comment");
      assertDeepEqual(
        dagRender.countDomNodes(itemOnly),
        { elements: 3, textNodes: 1, total: 4 },
        "countDomNodes counts elements and text nodes safely",
      );
      const indexOnly = { nodeType: 1, tagName: "DIV", childNodes: { length: 2, 0: span, 1: commentNode } };
      assertEqual(dagRender.countDomElements(indexOnly), 2, "countDomElements supports length+index array-like childNodes");
      assertDeepEqual(
        dagRender.countDomNodes(indexOnly),
        { elements: 2, textNodes: 1, total: 3 },
        "countDomNodes supports length+index array-like childNodes",
      );
      const iterableOnly = {
        nodeType: 1,
        tagName: "DIV",
        childNodes: {
          [Symbol.iterator]: function* iterate() {
            yield span;
            yield bold;
          },
        },
      };
      assertEqual(dagRender.getChildNodes(iterableOnly).length, 2, "getChildNodes supports iterable childNodes without length");
      assertEqual(dagRender.countDomElements(iterableOnly), 3, "countDomElements supports iterable childNodes");
      assertEqual(dagRender.getChildNodes(null).length, 0, "getChildNodes null safe");
      assertEqual(dagRender.getChildNodes({ nodeType: 1 }).length, 0, "getChildNodes missing collection safe");
      assertEqual(dagRender.countDomElements(null), 0, "countDomElements null safe");
      assertDeepEqual(
        dagRender.countDomNodes(null),
        { elements: 0, textNodes: 0, total: 0 },
        "countDomNodes null safe",
      );

      const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const graph = dagRender.renderWorkflowGraph(doc, {
        model,
        selection: "T-287",
        viewportSize: { width: 1280, height: 800 },
      });
      assertTrue(graph.stats.domElementCount > 900, "render DOM count recurses non-Array fake NodeList");
      assertEqual(
        graph.stats.domElementCount,
        dagRender.countDomElements(graph.element),
        "stats domElementCount agrees with countDomElements",
      );
      const textProbe = doc.createTextNode("probe");
      graph.element.appendChild(textProbe);
      assertEqual(
        dagRender.countDomNodes(graph.element).textNodes,
        1,
        "countDomNodes sees text nodes under non-Array childNodes",
      );
      assertEqual(
        dagRender.countDomNodes(graph.element).elements,
        graph.stats.domElementCount,
        "countDomNodes elements match render stats",
      );
    },
  },
  {
    name: "dag-render: visual labels clamp to semantic limits and fit 196px node rects while accessible facts remain",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const levels = [
        { zoom: 0.4, level: "overview", limit: dagRender.GRAPH_LABEL_LIMITS.overview },
        { zoom: 0.7, level: "compact", limit: dagRender.GRAPH_LABEL_LIMITS.compact },
        { zoom: 1.2, level: "detail", limit: dagRender.GRAPH_LABEL_LIMITS.detail },
      ];
      for (const entry of levels) {
        const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
        const graph = dagRender.renderWorkflowGraph(doc, {
          model,
          selection: "T-287",
          zoom: entry.zoom,
          viewportSize: { width: 1280, height: 800 },
        });
        assertEqual(graph.semanticLevel, entry.level, `${entry.level} semantic level rendered`);
        const labels = findByRole(graph.element, "dag-node-label");
        assertEqual(labels.length, 300, `${entry.level}: all 300 labels rendered`);
        for (const labelEl of labels) {
          const labelText = textOf(labelEl);
          assertTrue(labelText.length > 0, `${entry.level}: label non-empty`);
          assertTrue(labelText.length <= entry.limit, `${entry.level}: label length <= semantic limit`);
          assertTrue(
            dagRender.estimateLabelWidthPx(labelText) <= dagRender.GRAPH_NODE_LABEL_MAX_WIDTH,
            `${entry.level}: label estimated width <= node usable width`,
          );
          assertTrue(
            dagRender.estimateLabelWidthPx(labelText) < dagRender.DEFAULT_RENDER_LAYOUT_OPTIONS.nodeWidth,
            `${entry.level}: label estimated width < 196px node rect`,
          );
        }
        const t287Label = labels.find((el) => el.getAttribute("data-task-id") === "T-287");
        assertTrue(Boolean(t287Label), `${entry.level}: T-287 label present`);
        if (entry.level === "overview") {
          assertEqual(textOf(t287Label), "T-287", "overview label is id only");
        } else if (entry.level === "compact") {
          assertIncludes(textOf(t287Label), "T-287", "compact label includes id");
          assertIncludes(textOf(t287Label), "In progress", "compact label includes status");
          assertIncludes(textOf(t287Label), "ACTIVE", "compact label includes freshness");
          assertFalse(textOf(t287Label).includes("Fixture task T-287"), "compact label omits title");
        } else {
          assertIncludes(textOf(t287Label), "Fixture task T-287", "detail label includes title");
          assertTrue(
            textOf(t287Label).length <= dagRender.GRAPH_LABEL_LIMITS.detail,
            "detail label is clamped",
          );
        }
      }
      const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
      const detailGraph = dagRender.renderWorkflowGraph(doc, {
        model,
        selection: "T-287",
        viewportSize: { width: 1280, height: 800 },
      });
      const node287 = detailGraph.getNodeElement("T-287");
      assertIncludes(node287.getAttribute("aria-label"), "Fixture task T-287", "aria-label retains full title");
      assertIncludes(node287.getAttribute("aria-label"), "not proven process liveness", "aria retains freshness limitation");
      assertIncludes(node287.getAttribute("title"), "Reason:", "tooltip retains reason");
      const longTitle = "A very long task title that cannot fit in the node rect and must be clamped";
      const longNode = {
        id: "T-LONG",
        title: longTitle,
        objective: "Full objective remains available in table and drawer",
        description: "Full description remains available in table and drawer",
        status: "IN_PROGRESS",
        statusLabel: "In progress",
        wave: "W1",
        freshnessState: "ACTIVE",
        agent_profile: "frontend-engineer",
        hasOverride: true,
      };
      const longVisual = dagRender.buildNodeVisualLabel(
        longNode,
        { id: "T-LONG", title: longTitle },
        "detail",
        120,
      );
      assertTrue(longVisual.length <= dagRender.GRAPH_LABEL_LIMITS.detail, "long title visual label clamped");
      assertTrue(
        dagRender.estimateLabelWidthPx(longVisual) <= dagRender.GRAPH_NODE_LABEL_MAX_WIDTH,
        "long title visual label estimated width fits node",
      );
      assertIncludes(
        dagRender.buildNodeAccessibleLabel(longNode, { id: "T-LONG" }),
        longTitle,
        "accessible label retains the full long title",
      );
      assertIncludes(
        dagRender.buildNodeTooltip(longNode, { id: "T-LONG" }),
        "not proven process liveness",
        "tooltip retains limitations",
      );
    },
  },
  {
    name: "task-drawer: non-Array NodeList DOM proves focusables, containment, background inert snapshot/restore and dependency navigation",
    async fn() {
      const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
      const main = doc.createElement("main");
      main.setAttribute("id", "main-content");
      doc.body.appendChild(main);
      const graph = doc.createElement("div");
      graph.setAttribute("data-role", "workflow-graph");
      graph.setAttribute("aria-hidden", "false");
      const origin = doc.createElement("button");
      origin.setAttribute("type", "button");
      origin.setAttribute("data-task-id", "T-287");
      origin.setAttribute("data-focus-key", "node:T-287");
      origin.textContent = "T-287";
      graph.appendChild(origin);
      const rail = doc.createElement("aside");
      rail.textContent = "Legend";
      doc.body.appendChild(graph);
      doc.body.appendChild(rail);
      const container = doc.createElement("div");
      doc.body.appendChild(container);
      const navCalls = [];
      const handle = taskDrawer.mountTaskDrawer(container, {
        document: doc,
        idPrefix: "nonarray-drawer",
        onNavigateTask(taskId, meta) {
          navCalls.push({ taskId, meta });
        },
      });
      const drawer = handle.element;
      origin.focus();
      await handle.open("T-287", { origin });
      assertEqual(doc.activeElement, handle.closeButton, "focus moved into close button through non-Array NodeList");
      assertTrue(taskDrawer.isFocusContainedInDrawer(drawer, doc), "focus contained in drawer");
      assertEqual(graph.getAttribute("inert"), "true", "background graph inert");
      assertEqual(graph.getAttribute("aria-hidden"), "true", "background graph aria-hidden");
      assertEqual(rail.getAttribute("aria-hidden"), "true", "background rail aria-hidden");
      assertEqual(main.getAttribute("aria-hidden"), "true", "background main aria-hidden");

      handle.setReady(makeTaskDetail({ depends_on: ["T-001", "T-002"], dependents: ["T-288"] }));
      const focusables = taskDrawer.getDrawerFocusableElements(drawer);
      assertTrue(focusables.length >= 4, "close + dependency controls focusable via non-Array NodeList");
      assertEqual(focusables[0], handle.closeButton, "close button first focusable");
      const last = focusables[focusables.length - 1];
      last.focus();
      const forward = doc.dispatch("keydown", { key: "Tab", shiftKey: false });
      assertTrue(forward.defaultPrevented, "Tab from last focusable wraps");
      assertEqual(doc.activeElement, handle.closeButton, "Tab wraps to first focusable");
      const backward = doc.dispatch("keydown", { key: "Tab", shiftKey: true });
      assertTrue(backward.defaultPrevented, "Shift+Tab from first wraps");
      assertEqual(doc.activeElement, last, "Shift+Tab wraps to last focusable");

      const depButtons = findByRole(handle.element, "dependency-link");
      assertEqual(depButtons.length, 3, "dependency navigation buttons found via non-Array traversal");
      depButtons[0].click();
      assertEqual(navCalls.length, 1, "dependency callback invoked");
      assertEqual(navCalls[0].taskId, "T-001", "dependency callback id");
      assertEqual(navCalls[0].meta.relation, "depends_on", "dependency callback relation");
      depButtons[2].click();
      assertEqual(navCalls[1].taskId, "T-288", "dependent callback id");
      const navResult = handle.navigateToTask("T-286", { relation: "depends_on" });
      assertEqual(navResult.ok, true, "navigateToTask accepts valid id");
      assertEqual(navCalls[2].taskId, "T-286", "navigateToTask invokes callback");
      const invalidNav = handle.navigateToTask("T.1");
      assertEqual(invalidNav.ok, false, "navigateToTask rejects invalid id");
      assertEqual(invalidNav.reason, "invalid_task_id", "invalid navigation reason");

      origin.focus();
      const outsideTab = doc.dispatch("keydown", { key: "Tab" });
      assertTrue(outsideTab.defaultPrevented, "outside Tab recovered into drawer");
      assertEqual(doc.activeElement, handle.closeButton, "outside focus pulled to first focusable");

      const escapeEvent = doc.dispatch("keydown", { key: "Escape" });
      assertTrue(escapeEvent.defaultPrevented, "Escape handled");
      assertEqual(handle.isOpen(), false, "drawer closed on Escape");
      assertEqual(doc.activeElement, origin, "focus restored to origin");
      assertEqual(graph.getAttribute("inert"), null, "background inert removed");
      assertEqual(graph.getAttribute("aria-hidden"), "false", "prior aria-hidden restored");
      assertEqual(rail.getAttribute("aria-hidden"), null, "rail aria-hidden restored to absent");
      assertEqual(main.getAttribute("aria-hidden"), null, "main aria-hidden restored to absent");
      const extraA = doc.createElement("div");
      const extraB = doc.createElement("div");
      const explicitList = {
        length: 2,
        item(index) {
          return index === 0 ? extraA : index === 1 ? extraB : null;
        },
      };
      const bgHandle = taskDrawer.applyDrawerBackgroundInert(handle.element, {
        backgroundElements: explicitList,
      });
      assertEqual(bgHandle.count, 2, "explicit array-like background list collected");
      assertEqual(extraA.getAttribute("inert"), "true", "explicit background inert applied");
      assertEqual(extraA.getAttribute("aria-hidden"), "true", "explicit background aria-hidden applied");
      assertEqual(taskDrawer.restoreDrawerBackgroundInert(bgHandle), 2, "explicit background restored");
      assertEqual(extraA.getAttribute("inert"), null, "explicit background inert removed");
      assertEqual(extraB.getAttribute("aria-hidden"), null, "explicit background aria-hidden removed");
      handle.destroy();
      assertEqual(container.childNodes.length, 0, "destroy removes drawer root");
    },
  },
  {
    name: "task-drawer: malformed ids with C0/DEL control characters render inertly without DomSafetyError",
    async fn() {
      const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
      const baseDetail = makeTaskDetail();
      const detail = {
        ...baseDetail,
        id: "T-287\n\t\u0000REST\u007f",
        related_reviews: [
          {
            ...baseDetail.related_reviews[0],
            id: "RV-001\n\t\u0000X\u007f",
          },
        ],
      };
      let renderError = null;
      let content = null;
      try {
        content = taskDrawer.renderTaskDetailContent(doc, detail);
      } catch (error) {
        renderError = error;
      }
      assertEqual(renderError, null, "malformed detail id renders without DomSafetyError");
      assertTrue(Boolean(content), "malformed detail content exists");
      assertEqual(content.getAttribute("data-task-id"), "T-287 REST", "detail id attribute strips C0/DEL controls");
      const reviews = findByRole(content, "drawer-review");
      assertEqual(reviews.length, 1, "related review rendered");
      assertEqual(reviews[0].getAttribute("data-review-id"), "RV-001 X", "review id attribute strips C0/DEL controls");
      for (const el of walkElements(content)) {
        if (!el._attrs) {
          continue;
        }
        for (const [name, value] of el._attrs.entries()) {
          assertFalse(
            /[\u0000-\u001f\u007f]/.test(String(value)),
            `attribute ${name} contains no C0/DEL control characters`,
          );
        }
      }
      assertIncludes(textOf(content), "T-287", "malformed id visible text stays inert and readable");
      let errorContent = null;
      let errorRenderFailure = null;
      try {
        errorContent = taskDrawer.renderTaskDrawerError(doc, {
          error: { code: "not_found\n\tX", message: "Bad\nid" },
          taskId: "T-1",
        });
      } catch (error) {
        errorRenderFailure = error;
      }
      assertEqual(errorRenderFailure, null, "malformed error code renders without DomSafetyError");
      assertIncludes(errorContent.getAttribute("data-error-code"), "not_found", "error code text preserved");
      assertFalse(
        /[\u0000-\u001f\u007f]/.test(errorContent.getAttribute("data-error-code")),
        "error code attribute strips controls",
      );
      let wrapper = null;
      let wrapperFailure = null;
      try {
        wrapper = taskDrawer.renderTaskDrawer(doc, { open: true, status: "ready", detail });
      } catch (error) {
        wrapperFailure = error;
      }
      assertEqual(wrapperFailure, null, "renderTaskDrawer malformed detail renders inertly");
      assertTrue(Boolean(wrapper), "renderTaskDrawer returns content");
    },
  },
  {
    name: "viewport: node-focus forwarding, in-place toolbar identity, state sync and coalesced persistence scheduler",
    async fn() {
      const base = viewport.createViewportState({
        bounds: { width: 720, height: 240 },
        viewport: { width: 960, height: 600 },
        selection: "T-287",
        filters: { wave: "W20" },
      });
      const nodeTarget = {
        tagName: "rect",
        getAttribute(name) {
          return name === "data-role" ? "dag-node" : null;
        },
      };
      const nodeKeys = [
        ["+", "zoom-in"],
        ["=", "zoom-in"],
        ["-", "zoom-out"],
        ["_", "zoom-out"],
        ["0", "reset"],
        ["r", "reset"],
        ["R", "reset"],
        ["f", "fit"],
        ["F", "fit"],
      ];
      for (const [key, expectedAction] of nodeKeys) {
        let prevented = false;
        const event = {
          key,
          shiftKey: false,
          ctrlKey: false,
          metaKey: false,
          altKey: false,
          defaultPrevented: false,
          target: nodeTarget,
          preventDefault() {
            prevented = true;
            this.defaultPrevented = true;
          },
        };
        const result = viewport.handleViewportNodeKeydown(event, base, {});
        assertEqual(result.handled, true, `${key} handled for focused node`);
        assertEqual(result.action, expectedAction, `${key} node action`);
        assertTrue(prevented && result.preventDefault, `${key} node shortcut prevents default`);
        assertEqual(result.state.selection, "T-287", `${key} preserves selection`);
        assertEqual(result.state.filters, base.filters, `${key} preserves filters`);
        assertTrue(
          result.state.zoom >= viewport.ZOOM_MIN && result.state.zoom <= viewport.ZOOM_MAX,
          `${key} zoom remains bounded`,
        );
      }
      for (const key of ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "Home", "End", "Enter", " "]) {
        let prevented = false;
        const event = {
          key,
          defaultPrevented: false,
          target: nodeTarget,
          preventDefault() {
            prevented = true;
          },
        };
        const result = viewport.handleViewportNodeKeydown(event, base, {});
        assertEqual(result.handled, false, `${key} stays owned by node navigation/activation`);
        assertFalse(prevented, `${key} node key default not prevented`);
        assertEqual(result.state, base, `${key} leaves viewport state unchanged`);
      }
      for (const excluded of ["ArrowLeft", "Home", "End", "Enter", " "]) {
        assertEqual(
          Object.prototype.hasOwnProperty.call(viewport.VIEWPORT_NODE_KEY_MAP, excluded),
          false,
          `node map excludes ${excluded}`,
        );
      }
      assertIncludes(viewport.VIEWPORT_KEYBOARD_HELP, "focused task node", "help documents node focus");

      const doc = createFakeDocument({ arrayLikeChildNodes: "item" });
      const clicked = [];
      const toolbar = viewport.renderViewportControls(doc, {
        state: base,
        idPrefix: "vp-node",
        onAction(action, providedState) {
          clicked.push({ action, zoom: providedState.zoom });
        },
      });
      const buttonRefs = findByRole(toolbar, "viewport-control");
      const statusRef = findByRole(toolbar, "viewport-status")[0];
      assertEqual(buttonRefs.length, 4, "four toolbar buttons");
      const maxState = viewport.createViewportState({
        zoom: 3,
        bounds: base.bounds,
        viewport: base.viewport,
      });
      viewport.syncViewportControls(toolbar, maxState);
      const afterSync = findByRole(toolbar, "viewport-control");
      assertEqual(afterSync.length, 4, "toolbar button count stable");
      afterSync.forEach((button, index) => {
        assertEqual(button, buttonRefs[index], `toolbar button ${index} identity preserved in place`);
      });
      assertEqual(afterSync[0].disabled, true, "zoom-in disabled at max in place");
      assertEqual(afterSync[0].getAttribute("aria-disabled"), "true", "aria-disabled updated at max");
      assertEqual(afterSync[0].getAttribute("aria-label"), "Zoom in", "aria-label updated in place");
      assertEqual(findByRole(toolbar, "viewport-status")[0], statusRef, "status node identity preserved");
      assertIncludes(textOf(statusRef), "Zoom 300%", "status text updated in place");
      assertEqual(statusRef.getAttribute("data-zoom-percent"), "300", "status zoom percent updated");
      afterSync[1].click();
      assertEqual(clicked.length, 1, "click after sync invokes handler");
      assertEqual(clicked[0].action, "zoom-out", "clicked control action");
      assertEqual(clicked[0].zoom, 3, "click handler receives latest synced state");
      const minState = viewport.createViewportState({
        zoom: 0.25,
        bounds: base.bounds,
        viewport: base.viewport,
      });
      viewport.syncViewportControls(toolbar, minState);
      const afterMin = findByRole(toolbar, "viewport-control");
      assertEqual(afterMin[0].disabled, false, "zoom-in re-enabled in place");
      assertEqual(afterMin[0].getAttribute("aria-disabled"), "false", "zoom-in aria-disabled false");
      assertEqual(afterMin[1].disabled, true, "zoom-out disabled at min in place");
      toolbar._viewportButtons = undefined;
      toolbar._viewportStatus = null;
      const resetState = viewport.createViewportState({
        zoom: 1,
        panX: 0,
        panY: 0,
        bounds: base.bounds,
        viewport: base.viewport,
      });
      viewport.syncViewportControls(toolbar, resetState);
      assertIncludes(
        textOf(findByRole(toolbar, "viewport-status")[0]),
        "Zoom 100%",
        "traversal fallback updates status in place",
      );
      assertEqual(findByRole(toolbar, "viewport-control")[0].disabled, false, "traversal fallback updates buttons");

      let timerId = 0;
      const timers = new Map();
      const persisted = [];
      let nowValue = 1000;
      const scheduler = viewport.createViewportPersistenceScheduler({
        delayMs: 100,
        wheelDelayMs: 150,
        now: () => nowValue,
        setTimeout(handler, ms) {
          const id = ++timerId;
          timers.set(id, { handler, ms });
          return id;
        },
        clearTimeout(id) {
          timers.delete(id);
        },
        persist(state, meta) {
          persisted.push({ state, meta });
        },
      });
      const stateA = viewport.createViewportState({ bounds: base.bounds, viewport: base.viewport, zoom: 1.1 });
      const stateB = viewport.createViewportState({ bounds: base.bounds, viewport: base.viewport, zoom: 1.2 });
      const stateC = viewport.createViewportState({ bounds: base.bounds, viewport: base.viewport, zoom: 1.3 });
      const stateD = viewport.createViewportState({ bounds: base.bounds, viewport: base.viewport, zoom: 1.4 });
      scheduler.schedule(stateA, "wheel");
      assertEqual(timers.size, 1, "wheel schedule arms timer");
      assertEqual(Array.from(timers.values())[0].ms, 150, "wheel uses wheel delay");
      nowValue = 1010;
      scheduler.schedule(stateB, "wheel-zoom");
      nowValue = 1020;
      scheduler.schedule(stateC, "pan-drag");
      assertEqual(timers.size, 1, "rapid wheel/move changes coalesce on one timer");
      assertEqual(persisted.length, 0, "nothing persisted before timer flush");
      const pendingKey = Array.from(timers.keys())[0];
      const pendingTimer = timers.get(pendingKey);
      nowValue = 1150;
      timers.delete(pendingKey);
      pendingTimer.handler();
      assertEqual(persisted.length, 1, "timer flushes exactly one persistence write");
      assertEqual(persisted[0].state.zoom, 1.3, "latest coalesced state persisted");
      assertEqual(persisted[0].meta.coalescedCount, 2, "coalesced count recorded");
      assertTrue(persisted[0].meta.waitedMs >= 150, "waited duration recorded");
      let snapshot = scheduler.getSnapshot();
      assertEqual(snapshot.scheduledCount, 3, "scheduled count tracked");
      assertEqual(snapshot.coalescedCount, 2, "coalesced count tracked");
      assertEqual(snapshot.persistedCount, 1, "persisted count tracked");
      scheduler.schedule(stateA, "wheel");
      assertTrue(scheduler.getSnapshot().timerScheduled, "second wheel arms timer");
      scheduler.schedule(stateD, "pointerup");
      assertEqual(persisted.length, 2, "pointerup flushes immediately");
      assertEqual(persisted[1].state.zoom, 1.4, "pointerup persisted latest state");
      assertEqual(persisted[1].meta.reason, "pointerup", "pointerup reason recorded");
      assertEqual(timers.size, 0, "pending timer cleared on immediate flush");
      scheduler.schedule(stateB, "wheel");
      assertTrue(scheduler.getSnapshot().hasPending, "pending state before cancel");
      scheduler.cancel();
      snapshot = scheduler.getSnapshot();
      assertEqual(snapshot.hasPending, false, "cancel clears pending state");
      assertEqual(snapshot.timerScheduled, false, "cancel clears pending timer");
      assertEqual(timers.size, 0, "timer removed on cancel");
      assertEqual(scheduler.flush().persisted, false, "flush with nothing pending is a no-op");
      assertEqual(
        viewport.handleViewportNodeKeydown({ key: "x", target: nodeTarget }, base).handled,
        false,
        "unbound node key ignored",
      );
    },
  },
  {
    name: "collapse: progressive pagination always advances or reports done with priority Sets",
    async fn() {
      const fixture = await loadScaleFixture();
      const model = buildDagModel(fixture);
      const layout = layoutDag(model);
      const oneNodeBudget = {
        maxRenderedNodes: 1,
        maxRenderedEdges: 5,
        maxRenderedLanes: 4,
        maxRenderedGroups: 2,
        maxDomElements: 100,
        batchSize: 1,
      };
      const priorityOnly = collapse.planProgressiveRender(layout, {
        budget: oneNodeBudget,
        selection: "T-287",
        priorityIds: ["T-001", "T-002", "T-003"],
      });
      assertEqual(priorityOnly.nodes.length, 1, "priority-only page bounded to one node");
      assertEqual(priorityOnly.nodes[0].id, "T-287", "selected priority node retained");
      assertEqual(priorityOnly.selectionIncluded, true, "selection included in priority-only page");
      assertEqual(priorityOnly.progressive.hasMore, false, "priority-only page reports done");
      assertEqual(priorityOnly.progressive.nextOffset, null, "priority-only page has no non-advancing nextOffset");
      assertEqual(priorityOnly.progressive.priorityOnly, true, "priorityOnly flag reported");

      const smallBudget = {
        maxRenderedNodes: 3,
        maxRenderedEdges: 5,
        maxRenderedLanes: 4,
        maxRenderedGroups: 2,
        maxDomElements: 100,
        batchSize: 2,
      };
      const firstPage = collapse.planProgressiveRender(layout, {
        budget: smallBudget,
        selection: "T-287",
        priorityIds: ["T-001", "T-002", "T-003", "T-004", "T-005"],
        offset: 0,
      });
      assertTrue(firstPage.nodes.length <= 3, "first small page bounded");
      assertTrue(firstPage.progressive.hasMore, "first small page has more nodes");
      assertTrue(firstPage.progressive.nextOffset > 0, "first small page advances nextOffset");
      assertTrue(firstPage.selectionIncluded, "selection retained on first page");
      let offset = firstPage.progressive.nextOffset;
      let previousOffset = 0;
      let pages = 1;
      let page = firstPage;
      const seenOffsets = [0];
      while (page.progressive.hasMore) {
        assertTrue(offset > previousOffset, "each next offset strictly advances");
        assertTrue(offset <= layout.nodes.length, "offset stays bounded by node count");
        previousOffset = offset;
        seenOffsets.push(offset);
        page = collapse.planProgressiveRender(layout, {
          budget: smallBudget,
          selection: "T-287",
          priorityIds: ["T-001", "T-002", "T-003", "T-004", "T-005"],
          offset,
        });
        pages += 1;
        assertTrue(page.nodes.length <= 3, "paged plan remains bounded");
        assertTrue(page.nodeIds.includes("T-287"), "selection retained on every page");
        if (page.progressive.hasMore) {
          assertTrue(
            page.progressive.nextOffset > offset,
            "hasMore always paired with strictly advancing nextOffset",
          );
          offset = page.progressive.nextOffset;
        } else {
          assertEqual(page.progressive.nextOffset, null, "final page nextOffset null");
        }
        assertTrue(pages < 400, "pagination terminates deterministically");
      }
      assertTrue(pages > 1, "multiple pages exercised");
      assertEqual(new Set(seenOffsets).size, seenOffsets.length, "page offsets unique and advancing");

      const beyondPage = collapse.planProgressiveRender(layout, {
        budget: smallBudget,
        selection: "T-287",
        offset: layout.nodes.length + 10,
      });
      assertEqual(beyondPage.progressive.hasMore, false, "offset beyond end reports done");
      assertEqual(beyondPage.progressive.nextOffset, null, "offset beyond end nextOffset null");
      assertEqual(beyondPage.selectionIncluded, true, "selection still retained when offset beyond end");
    },
  },
];

export default { cases };
