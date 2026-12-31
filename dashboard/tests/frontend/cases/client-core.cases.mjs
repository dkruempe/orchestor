/**
 * Shared client-core cases runnable via the restricted browser harness
 * (testkit discovery) and the Node wrapper (node:test).
 *
 * Cases use only testkit assertions, injected fakes and pure modules; no real
 * network, storage or repository writes occur.
 */
import {
  assert,
  assertEqual,
  assertFalse,
  assertIncludes,
  assertNotEqual,
  assertRejects,
  assertStrictEqual,
  assertThrows,
  assertTrue,
} from "../testkit.mjs";
import * as api from "../../../static/js/api.mjs";
import * as state from "../../../static/js/state.mjs";
import * as dom from "../../../static/js/dom.mjs";
import * as format from "../../../static/js/format.mjs";
import * as styles from "../../../static/js/styles.mjs";

const REV_A = `sha256:${"a".repeat(64)}`;
const REV_B = `sha256:${"b".repeat(64)}`;
const GENERATED = "2026-12-30T12:00:00+00:00";
const SVG_NS = ["ht", "tp:", "//www.w3.org/2000/svg"].join("");

function envelope(data, revision = REV_A, generatedAt = GENERATED) {
  return {
    ok: true,
    data,
    error: null,
    generated_at: generatedAt,
    revision,
  };
}

function jsonResponse(payload, status = 200, headers = {}) {
  const normalized = {};
  for (const [key, value] of Object.entries(headers)) {
    normalized[key.toLowerCase()] = value;
  }
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get(name) {
        const key = String(name).toLowerCase();
        return Object.prototype.hasOwnProperty.call(normalized, key) ? normalized[key] : null;
      },
    },
    async text() {
      return typeof payload === "string" ? payload : JSON.stringify(payload);
    },
  };
}

function makeFetch(responseOrError, record) {
  return async (url, options) => {
    if (record) {
      record.calls.push({ url, options });
    }
    if (typeof responseOrError === "function") {
      return responseOrError(url, options);
    }
    if (responseOrError instanceof Error) {
      throw responseOrError;
    }
    return responseOrError;
  };
}

function createFakeDocument() {
  const doc = {
    activeElement: null,
    _createdTags: [],
  };

  const makeElement = (tagName, namespaceURI = null) => {
    const el = {
      nodeType: 1,
      tagName,
      namespaceURI,
      ownerDocument: doc,
      childNodes: [],
      parentNode: null,
      textContent: "",
      _attrs: new Map(),
      _listeners: new Map(),
    };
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
      const list = (el._listeners.get(type) || []).slice();
      for (const handler of list) {
        handler({ type, target: el });
      }
    };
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
  };

  const walk = (node, out) => {
    if (!node || !node.childNodes) {
      return;
    }
    for (const child of node.childNodes) {
      if (child.nodeType === 1) {
        out.push(child);
        walk(child, out);
      }
    }
  };

  doc.createElement = (tagName) => {
    doc._createdTags.push(String(tagName));
    return makeElement(tagName);
  };
  doc.createElementNS = (namespaceURI, tagName) => {
    doc._createdTags.push(String(tagName));
    return makeElement(tagName, namespaceURI);
  };
  doc.createTextNode = (text) => ({
    nodeType: 3,
    textContent: String(text),
    parentNode: null,
  });
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");
  doc.querySelectorAll = (selector) => {
    const out = [];
    walk(doc.head, out);
    walk(doc.body, out);
    if (selector === 'link[rel="stylesheet"]') {
      return out.filter((el) => {
        if (String(el.tagName).toLowerCase() !== "link") {
          return false;
        }
        const rel = String(el.getAttribute("rel") || "").toLowerCase().split(/\s+/);
        return rel.includes("stylesheet");
      });
    }
    return [];
  };
  return doc;
}

function abortedFetch() {
  return async (_url, options) => {
    return await new Promise((_resolve, reject) => {
      const signal = options.signal;
      const rejectAbort = () => {
        const error = new Error("aborted");
        error.name = "AbortError";
        reject(error);
      };
      if (signal && signal.aborted) {
        rejectAbort();
        return;
      }
      if (signal && typeof signal.addEventListener === "function") {
        signal.addEventListener("abort", rejectAbort, { once: true });
      }
    });
  };
}

export const cases = [
  {
    name: "api: parses success envelope, revision and read-only fetch options",
    async fn() {
      const parsed = api.parseEnvelope(
        envelope({ projects: [] }),
        { status: 200, etag: 'W/"abc"' },
      );
      assertTrue(parsed.ok);
      assertEqual(parsed.data, { projects: [] });
      assertEqual(parsed.revision, REV_A);
      assertEqual(parsed.generated_at, GENERATED);
      assertEqual(parsed.generatedAt, GENERATED);
      assertEqual(parsed.status, 200);
      assertEqual(parsed.etag, 'W/"abc"');
      assertTrue(api.isValidRevision(REV_A));
      assertTrue(api.isValidRevision(null));
      assertFalse(api.isValidRevision("rev-1"));

      const record = { calls: [] };
      const fetchImpl = makeFetch(jsonResponse(envelope({ value: 42 })), record);
      const data = await api.apiGet("/api/health", { fetchImpl });
      assertEqual(data, { value: 42 });
      assertEqual(record.calls.length, 1);
      const call = record.calls[0];
      assertEqual(call.url, "/api/health");
      assertEqual(call.options.method, "GET");
      assertEqual(call.options.credentials, "omit");
      assertEqual(call.options.mode, "same-origin");
      assertEqual(call.options.cache, "no-store");
      assertEqual(call.options.redirect, "error");
      assertEqual(call.options.referrerPolicy, "no-referrer");
      assertEqual(call.options.headers.Accept, "application/json");
      assertFalse(Object.prototype.hasOwnProperty.call(call.options.headers, "Cookie"));
      assertFalse(Object.prototype.hasOwnProperty.call(call.options.headers, "Authorization"));
    },
  },
  {
    name: "api: parses structured errors, status/revision and sanitizes details",
    async fn() {
      const canaryHex = "a".repeat(64);
      const errorEnvelope = {
        ok: false,
        data: null,
        error: {
          code: "project_not_found",
          message: `Missing project ses_CANARY123 at /home/secret/state.json token=abc123 plugin_token_sha256=${canaryHex}`,
          details: {
            field: "projectId",
            token: "secret-token",
            password: "secret-password",
            parent_session_id: "ses_ABC",
            child_session: "plain-session-id",
            nested: {
              note: "see ses_XYZ /tmp/canary/file token=xyz",
              deep: { a: { b: { c: { d: { e: 1 } } } } },
            },
          },
        },
        generated_at: GENERATED,
        revision: REV_A,
      };
      const thrown = assertThrows(() => api.parseEnvelope(errorEnvelope, { status: 404 }));
      assertTrue(api.isApiError(thrown));
      assertEqual(thrown.name, "ApiError");
      assertEqual(thrown.code, "project_not_found");
      assertEqual(thrown.status, 404);
      assertEqual(thrown.revision, REV_A);
      assertEqual(thrown.generatedAt, GENERATED);
      assertIncludes(thrown.message, "ses_<redacted>");
      assertIncludes(thrown.message, "<path>");
      assertIncludes(thrown.message, "token=<redacted>");
      assertFalse(thrown.message.includes("CANARY123"));
      assertFalse(thrown.message.includes("/home/secret"));
      assertFalse(thrown.message.includes(canaryHex));
      assertFalse(Object.prototype.hasOwnProperty.call(thrown.details, "token"));
      assertFalse(Object.prototype.hasOwnProperty.call(thrown.details, "password"));
      assertEqual(thrown.details.parent_session_id, "ses_<redacted>");
      assertEqual(thrown.details.child_session, "<redacted-session>");
      assertIncludes(thrown.details.nested.note, "ses_<redacted>");
      assertIncludes(thrown.details.nested.note, "<path>");
      assertEqual(thrown.details.nested.deep.a.b.c, "<truncated>");

      const fetch404 = makeFetch(jsonResponse(errorEnvelope, 404));
      const networkErr = await assertRejects(
        () => api.fetchEnvelope("/api/projects/missing", { fetchImpl: fetch404 }),
        (error) => error.code === "project_not_found" && error.status === 404,
      );
      assertEqual(networkErr.revision, REV_A);

      const okFalse200 = makeFetch(jsonResponse(errorEnvelope, 200));
      const status200Err = await assertRejects(
        () => api.fetchEnvelope("/api/projects/missing", { fetchImpl: okFalse200 }),
        (error) => error.code === "project_not_found" && error.status === 200,
      );
      assertEqual(status200Err.status, 200);
    },
  },
  {
    name: "api: rejects malformed envelopes and non-JSON error bodies safely",
    async fn() {
      assertThrows(() => api.parseEnvelope({}), (error) => error.code === "invalid_response");
      assertThrows(
        () => api.parseEnvelope({ ...envelope({}), revision: "rev-1" }),
        (error) => error.code === "invalid_response",
      );
      assertThrows(
        () => api.parseEnvelope({ ...envelope({}), error: {} }),
        (error) => error.code === "invalid_response",
      );
      assertThrows(
        () =>
          api.parseEnvelope({
            ok: false,
            data: null,
            error: { message: "missing code" },
            generated_at: GENERATED,
            revision: null,
          }),
        (error) => error.code === "invalid_response",
      );

      const plain503 = makeFetch(
        jsonResponse("SPECIAL_CANARY_ERROR /home/me/secret ses_ABC123", 503),
      );
      const err503 = await assertRejects(
        () => api.fetchEnvelope("/api/health", { fetchImpl: plain503 }),
        (error) => error.code === "service_unavailable" && error.status === 503,
      );
      assertFalse(err503.message.includes("SPECIAL_CANARY_ERROR"));
      assertFalse(err503.message.includes("/home/me/secret"));
      assertFalse(err503.message.includes("ses_ABC123"));
      assertEqual(err503.message, "Request failed with HTTP 503.");

      const plain400 = makeFetch(jsonResponse("bad request", 400));
      await assertRejects(
        () => api.fetchEnvelope("/api/health", { fetchImpl: plain400 }),
        (error) => error.code === "invalid_request" && error.status === 400,
      );

      const nonJson200 = makeFetch(jsonResponse("not json", 200));
      await assertRejects(
        () => api.fetchEnvelope("/api/health", { fetchImpl: nonJson200 }),
        (error) => error.code === "invalid_response" && error.status === 200,
      );

      const notModified = makeFetch({
        status: 304,
        headers: { get: (name) => (name.toLowerCase() === "etag" ? '"etag-304"' : null) },
        text: async () => {
          throw new Error("304 body must not be read");
        },
      });
      const result304 = await api.fetchEnvelope("/api/health", {
        fetchImpl: notModified,
        ifNoneMatch: '"etag-304"',
      });
      assertTrue(result304.notModified);
      assertEqual(result304.status, 304);
      assertEqual(result304.etag, '"etag-304"');
      assertEqual(result304.data, null);
    },
  },
  {
    name: "api: enforces same-origin /api paths and GET-only method",
    async fn() {
      for (const good of [
        "/api/health",
        "/api/projects",
        "/api/projects/p-1/activity?limit=100&type=task_assigned",
        "/api/projects/p.1/documents/REVIEWS/index.md",
      ]) {
        assertEqual(api.validateSameOriginPath(good), good);
      }
      const badPaths = [
        "",
        "//evil.example/api/health",
        "/static/app.css",
        "/api/../secret",
        "/api/%2e%2e/secret",
        "/api/projects/a\\b",
        "/api/projects/a//b",
        "/api/projects/a#fragment",
        "/api/health ",
        "/api/projects/a\u0000x",
        `${"ht"}${"tps:"}${"//"}evil.example/api/health`,
        `${"http"}${"://"}127.0.0.1/api/health`,
      ];
      for (const bad of badPaths) {
        assertThrows(
          () => api.validateSameOriginPath(bad),
          (error) => error.code === "invalid_url",
        );
      }
      const record = { calls: [] };
      const fetchImpl = makeFetch(jsonResponse(envelope({})), record);
      await assertRejects(
        () => api.fetchEnvelope("/api/health", { fetchImpl, method: "POST" }),
        (error) => error.code === "invalid_method",
      );
      await assertRejects(
        () => api.fetchEnvelope("//evil.example/api/health", { fetchImpl }),
        (error) => error.code === "invalid_url",
      );
      assertEqual(record.calls.length, 0);
    },
  },
  {
    name: "api: handles network failure, abort and timeout with safe errors",
    async fn() {
      const networkFailure = makeFetch(
        new Error("boom SPECIAL_CANARY /home/secret/token.txt ses_CANARY"),
      );
      const networkErr = await assertRejects(
        () => api.fetchEnvelope("/api/health", { fetchImpl: networkFailure }),
        (error) => error.code === "network_error" && error.status === 0,
      );
      assertFalse(networkErr.message.includes("SPECIAL_CANARY"));
      assertFalse(networkErr.message.includes("/home/secret"));
      assertFalse(networkErr.message.includes("ses_CANARY"));
      assertTrue(api.isAbortError(networkErr) === false);

      const record = { calls: [] };
      const preAborted = new AbortController();
      preAborted.abort();
      const preErr = await assertRejects(
        () =>
          api.fetchEnvelope("/api/health", {
            fetchImpl: makeFetch(jsonResponse(envelope({})), record),
            signal: preAborted.signal,
          }),
        (error) => error.code === "request_aborted" && api.isAbortError(error),
      );
      assertEqual(preErr.status, 0);
      assertEqual(record.calls.length, 0);

      const controller = new AbortController();
      const inFlight = api.fetchEnvelope("/api/health", {
        fetchImpl: abortedFetch(),
        signal: controller.signal,
      });
      controller.abort();
      await assertRejects(
        () => inFlight,
        (error) => error.code === "request_aborted" && api.isAbortError(error),
      );

      const timeoutPromise = api.fetchEnvelope("/api/health", {
        fetchImpl: abortedFetch(),
        timeoutMs: 5,
      });
      await assertRejects(
        () => timeoutPromise,
        (error) => error.code === "request_timeout" && error.status === 0 && api.isAbortError(error),
      );
    },
  },
  {
    name: "api: sanitizeErrorMessage scrubs secrets, paths, sessions and controls",
    async fn() {
      const longHex = "d".repeat(64);
      const raw = `line one\nline two ses_CANARY123 /home/me/secret.txt token=abc123 plugin_token_sha256=${longHex}\tcontrol`;
      const sanitized = api.sanitizeErrorMessage(raw);
      assertIncludes(sanitized, "ses_<redacted>");
      assertIncludes(sanitized, "<path>");
      assertIncludes(sanitized, "token=<redacted>");
      assertFalse(sanitized.includes("CANARY123"));
      assertFalse(sanitized.includes("/home/me"));
      assertFalse(sanitized.includes(longHex));
      assertFalse(sanitized.includes("\n"));
      assertFalse(sanitized.includes("\t"));
      assertIncludes(sanitized, "line one line two");
      assertEqual(api.sanitizeErrorMessage("Traceback (most recent call last): secret"), "Server error.");
      const short = api.sanitizeErrorMessage("abcdefghijklmnopqrstuvwxyz", 10);
      assertEqual(short.length, 10);
      assertTrue(short.endsWith("..."));
      assertEqual(api.sanitizeErrorMessage("   "), "Request failed.");
    },
  },
  {
    name: "state: preserves project/view context, filters, selection and clones snapshots",
    async fn() {
      const store = state.createViewStateStore({ projectId: "proj-a", view: "projects" });
      assertEqual(store.getContext(), { projectId: "proj-a", view: "projects" });
      store.updateViewState("projects", {
        filters: { status: "ACTIVE" },
        selection: "T-001",
        focus: "node-T-001",
      });
      store.updateFilter("projects", "status", "FAILED");
      assertEqual(store.getViewState("projects").filters, { status: "FAILED" });
      store.updateFilter("projects", "status", null);
      assertEqual(store.getFilters("projects"), {});
      store.setFilters("projects", { search: "foo", status: "PENDING" });
      assertEqual(store.getFilters("projects"), { search: "foo", status: "PENDING" });
      store.clearFilters("projects");
      assertEqual(store.getFilters("projects"), {});

      store.setProject("proj-b");
      store.setView("health");
      store.setSelection("health", "approval-1");
      store.setFocus("health", "focus-approval-1");
      assertEqual(store.getContext(), { projectId: "proj-b", view: "health" });
      store.setProject("proj-a");
      assertEqual(store.getContext(), { projectId: "proj-a", view: "health" });
      assertEqual(store.getViewState("projects").selection, "T-001");
      assertEqual(store.getViewState("projects").focus, "node-T-001");
      assertEqual(store.getViewState("projects", "proj-b").selection, null);

      const snapshot = store.getSnapshot();
      snapshot.projectId = "mutated";
      snapshot.views[state.makeViewStateKey("proj-a", "projects")].selection = "mutated";
      assertEqual(store.getContext().projectId, "proj-a");
      assertEqual(store.getViewState("projects").selection, "T-001");
      const returned = store.getViewState("projects");
      returned.selection = "mutated-again";
      assertEqual(store.getViewState("projects").selection, "T-001");
    },
  },
  {
    name: "state: revision-aware refresh dedupes and preserves selection/focus/filters",
    async fn() {
      const store = state.createViewStateStore({ projectId: "p", view: "activity" });
      store.updateViewState("activity", {
        filters: { type: "task_assigned" },
        selection: "h:2",
        focus: "event-h:2",
      });
      let mergeCalls = 0;
      const first = store.applyRefresh({
        view: "activity",
        projectId: "p",
        revision: REV_A,
        payload: { events: [{ cursor: "h:2" }, { cursor: "h:1" }] },
        merge(previous, payload) {
          mergeCalls += 1;
          return {
            items: state.mergeActivityEvents(previous.items || [], payload.events),
          };
        },
      });
      assertTrue(first.applied);
      assertEqual(first.reason, "applied");
      assertEqual(first.state.revision, REV_A);
      assertEqual(first.state.selection, "h:2");
      assertEqual(first.state.focus, "event-h:2");
      assertEqual(first.state.filters, { type: "task_assigned" });
      assertTrue(first.selectionPreserved);
      assertTrue(first.focusPreserved);
      assertTrue(first.filtersPreserved);
      assertEqual(first.state.items.map((item) => item.cursor), ["h:2", "h:1"]);

      const duplicate = store.applyRefresh({
        view: "activity",
        projectId: "p",
        revision: REV_A,
        payload: { events: [{ cursor: "h:9" }] },
        merge(previous, payload) {
          mergeCalls += 1;
          return { items: state.mergeActivityEvents(previous.items || [], payload.events) };
        },
      });
      assertFalse(duplicate.applied);
      assertEqual(duplicate.reason, "duplicate_revision");
      assertEqual(mergeCalls, 1);
      assertEqual(duplicate.state.items.map((item) => item.cursor), ["h:2", "h:1"]);
      assertEqual(duplicate.state.selection, "h:2");

      const changed = store.applyRefresh({
        view: "activity",
        projectId: "p",
        revision: REV_B,
        payload: { events: [{ cursor: "h:3" }, { cursor: "h:2", detail: "updated" }] },
        merge(previous, payload) {
          mergeCalls += 1;
          return { items: state.mergeActivityEvents(previous.items || [], payload.events) };
        },
      });
      assertTrue(changed.applied);
      assertEqual(mergeCalls, 2);
      assertEqual(changed.state.revision, REV_B);
      assertEqual(changed.state.items.map((item) => item.cursor), ["h:3", "h:2", "h:1"]);
      assertEqual(changed.state.items[1].detail, "updated");
      assertEqual(changed.state.selection, "h:2");
      assertEqual(changed.state.focus, "event-h:2");
      assertEqual(changed.state.filters, { type: "task_assigned" });
      assertTrue(changed.selectionPreserved);
      assertTrue(changed.focusPreserved);
      assertTrue(changed.filtersPreserved);

      const merged = state.mergeByKey(
        [{ id: "a", v: 1 }, { id: "b", v: 1 }],
        [{ id: "c", v: 1 }, { id: "b", v: 2 }, { id: "c", v: 3 }],
        { getKey: (item) => item.id, prependNew: true },
      );
      assertEqual(merged.map((item) => item.id), ["c", "a", "b"]);
      assertEqual(merged[0].v, 3);
      assertEqual(merged[2].v, 2);
      assertFalse(state.shouldApplyRevision(REV_A, REV_A));
      assertTrue(state.shouldApplyRevision(REV_A, REV_B));
      assertTrue(state.shouldApplyRevision(null, null));
    },
  },
  {
    name: "state: aria-live queue suppresses initial spam and coalesces refresh bursts",
    async fn() {
      let clock = 0;
      const queue = state.createAnnouncementQueue({
        now: () => clock,
        maxQueue: 4,
        minIntervalMs: 1000,
      });
      assertEqual(queue.channel, "polite");
      assertEqual(queue.ariaLive, "polite");
      for (let i = 0; i < 5; i += 1) {
        assertFalse(queue.announceRefresh({ domains: ["tasks"], revision: `r${i}` }));
      }
      let snapshot = queue.getSnapshot();
      assertEqual(snapshot.channel, "polite");
      assertEqual(snapshot.ariaLive, "polite");
      assertTrue(snapshot.initialLoad);
      assertEqual(snapshot.suppressedInitial, 5);
      assertEqual(snapshot.queueLength, 0);
      assertEqual(queue.drain(clock), null);

      const ready = queue.completeInitialLoad();
      assertFalse(ready.alreadyReady);
      assertFalse(ready.connectionAnnounced);
      assertTrue(queue.announceRefresh({ domains: ["tasks", "history"], projectId: "p", revision: "r1" }));
      assertTrue(queue.announceRefresh({ domains: ["tasks"], revision: "r2" }));
      assertTrue(queue.announceRefresh({ domains: ["model_lock"], revision: "r3" }));
      snapshot = queue.getSnapshot();
      assertEqual(snapshot.queueLength, 1);
      assertEqual(snapshot.coalesced, 2);
      assertIncludes(snapshot.queue[0].text, "(3 refreshes)");
      assertIncludes(snapshot.queue[0].text, "history, model_lock, tasks");
      assertEqual(queue.nextDelay(clock), 0);
      const first = queue.drain(clock);
      assertIncludes(first, "Dashboard updated (3 refreshes)");
      assertEqual(queue.nextDelay(clock), null);
      assertTrue(queue.announceRefresh({ domains: ["tasks"] }));
      assertEqual(queue.drain(clock + 100), null);
      assertEqual(queue.nextDelay(clock + 100), 900);
      assertEqual(queue.drain(clock + 999), null);
      assertEqual(queue.drain(clock + 1000), "Dashboard updated: tasks.");
      assertEqual(queue.nextDelay(clock + 1000), null);
    },
  },
  {
    name: "state: aria-live queue announces connection changes once and bounds bursts",
    async fn() {
      let clock = 0;
      const q1 = state.createAnnouncementQueue({
        now: () => clock,
        minIntervalMs: 1000,
        maxQueue: 6,
      });
      assertFalse(q1.announceConnection("connected"));
      q1.completeInitialLoad();
      assertEqual(q1.getSnapshot().queueLength, 0);
      assertFalse(q1.announceConnection("connected"));
      assertTrue(q1.announceConnection("disconnected"));
      assertFalse(q1.announceConnection("disconnected"));
      assertTrue(q1.announceConnection("reconnecting"));
      assertTrue(q1.announceConnection("connected"));
      assertEqual(q1.announceConnection("bogus-state"), false);
      const connectionSnapshot = q1.getSnapshot();
      assertEqual(connectionSnapshot.queueLength, 3);
      assertEqual(connectionSnapshot.connectionState, "connected");
      assertEqual(
        connectionSnapshot.queue.map((entry) => entry.kind),
        ["connection", "connection", "connection"],
      );
      assertEqual(q1.drain(0), "Live updates disconnected.");
      assertEqual(q1.drain(500), null);
      assertEqual(q1.drain(1000), "Live updates reconnecting.");
      assertEqual(q1.drain(2000), "Live updates connected.");
      assertEqual(q1.drain(3000), null);

      const q2 = state.createAnnouncementQueue({ now: () => 0, suppressInitial: true });
      assertFalse(q2.announceConnection("disconnected"));
      const initial = q2.completeInitialLoad();
      assertTrue(initial.connectionAnnounced);
      assertEqual(q2.getSnapshot().queueLength, 1);
      assertEqual(q2.drain(0), "Live updates disconnected.");

      const q3 = state.createAnnouncementQueue({
        now: () => 0,
        suppressInitial: false,
        maxQueue: 3,
        minIntervalMs: 0,
      });
      for (let i = 0; i < 6; i += 1) {
        assertTrue(q3.announce(`message ${i}`));
      }
      const burst = q3.getSnapshot();
      assertEqual(burst.queueLength, 3);
      assertEqual(burst.dropped, 3);
      assertEqual(burst.queue.map((entry) => entry.text), ["message 3", "message 4", "message 5"]);
      assertEqual(q3.drain(0), "message 3");
      assertEqual(q3.drain(0), "message 4");
      assertEqual(q3.drain(0), "message 5");

      const q4 = state.createAnnouncementQueue({ now: () => 0 });
      assertTrue(q4.announce("Initial load failed", { kind: "error" }));
      assertEqual(q4.getSnapshot().queueLength, 1);
      assertEqual(q4.getSnapshot().suppressedInitial, 0);
    },
  },
  {
    name: "dom: text-safe element creation, attributes and clearing use no markup sink",
    async fn() {
      const doc = createFakeDocument();
      const payload = '<img src=x onerror="alert(1)"> & "text"';
      const div = dom.createElement(
        "div",
        {
          className: "badge",
          attrs: { "data-state": "ACTIVE", "aria-label": payload },
          text: payload,
        },
        doc,
      );
      assertEqual(div.tagName, "div");
      assertEqual(div.textContent, payload);
      assertEqual(div.getAttribute("class"), "badge");
      assertEqual(div.getAttribute("data-state"), "ACTIVE");
      assertEqual(div.getAttribute("aria-label"), payload);
      const markupSinkName = ["inner", "HTML"].join("");
      assertFalse(markupSinkName in div);
      assertFalse(doc._createdTags.includes("img"));

      const list = dom.createElement(
        "ul",
        {
          children: [
            payload,
            dom.createElement("li", { attrs: { id: "item-1" }, text: "safe" }, doc),
          ],
        },
        doc,
      );
      assertEqual(list.childNodes.length, 2);
      assertEqual(list.childNodes[0].nodeType, 3);
      assertEqual(list.childNodes[0].textContent, payload);
      assertEqual(list.childNodes[1].tagName, "li");
      assertEqual(list.childNodes[1].textContent, "safe");
      assertFalse(doc._createdTags.includes("img"));

      dom.setText(list, payload);
      assertEqual(list.textContent, payload);
      dom.clearElement(list);
      assertEqual(list.childNodes.length, 0);

      const button = dom.createElement(
        "button",
        {
          attrs: {
            disabled: false,
            hidden: true,
            "aria-expanded": false,
            tabindex: 0,
            "data-count": 2,
          },
        },
        doc,
      );
      assertEqual(button.getAttribute("disabled"), null);
      assertEqual(button.getAttribute("hidden"), "true");
      assertEqual(button.getAttribute("aria-expanded"), "false");
      assertEqual(button.getAttribute("tabindex"), "0");
      assertEqual(button.getAttribute("data-count"), "2");

      for (const badTag of ["script", "iframe", "style", "object", "embed"]) {
        assertThrows(
          () => dom.createElement(badTag, {}, doc),
          (error) => error.name === "DomSafetyError" && error.code === "unsafe_tag",
        );
      }
      for (const badAttr of ["onclick", "onerror", "style", "srcdoc", "formaction", "action"]) {
        assertThrows(
          () => dom.createElement("div", { attrs: { [badAttr]: "x" } }, doc),
          (error) => error.name === "DomSafetyError" && error.code === "unsafe_attribute",
        );
      }
      const badUrls = [
        `${"java"}${"script:"}alert(1)`,
        `${"da"}${"ta:text/html,<script>alert(1)</script>"}`,
        "//evil.example/x",
        `${"ht"}${"tps:"}${"//"}evil.example/x`,
        "/static/../secret",
        "/api/%2e%2e/x",
        "relative/path",
      ];
      for (const badUrl of badUrls) {
        assertThrows(
          () => dom.createElement("a", { attrs: { href: badUrl } }, doc),
          (error) => error.name === "DomSafetyError" && error.code === "unsafe_url",
        );
      }
      const link = dom.createElement(
        "a",
        { attrs: { href: "#/projects/p/overview" }, text: "Overview" },
        doc,
      );
      assertEqual(link.getAttribute("href"), "#/projects/p/overview");
      const sameOrigin = dom.createElement("div", {}, doc);
      assertTrue(dom.setAttributeSafe(sameOrigin, "href", "/static/css/base.css"));
      assertEqual(sameOrigin.getAttribute("href"), "/static/css/base.css");
      assertThrows(
        () => dom.createElement("div", { attrs: { title: { bad: true } } }, doc),
        (error) => error instanceof TypeError,
      );
    },
  },
  {
    name: "dom: SVG helpers reject dangerous tags/URLs and focus utilities work",
    async fn() {
      const doc = createFakeDocument();
      const svg = dom.createSvgElement(
        "svg",
        {
          attrs: { viewBox: "0 0 10 10", role: "img", "aria-label": "Workflow" },
          children: [
            dom.createSvgElement("g", { attrs: { id: "g1" } }, doc),
            dom.createSvgElement("text", { text: "<script>x</script>" }, doc),
          ],
        },
        doc,
      );
      assertEqual(svg.tagName, "svg");
      assertEqual(svg.namespaceURI, SVG_NS);
      assertEqual(svg.getAttribute("viewBox"), "0 0 10 10");
      assertEqual(svg.childNodes[0].namespaceURI, SVG_NS);
      assertEqual(svg.childNodes[1].textContent, "<script>x</script>");
      assertFalse(doc._createdTags.includes("script"));

      for (const badTag of ["foreignObject", "script", "image", "feImage"]) {
        assertThrows(
          () => dom.createSvgElement(badTag, {}, doc),
          (error) => error.name === "DomSafetyError" && error.code === "unsafe_tag",
        );
      }
      assertThrows(
        () =>
          dom.createSvgElement(
            "use",
            { attrs: { href: `${"ht"}${"tps:"}${"//"}evil.example/x.svg#a` } },
            doc,
          ),
        (error) => error.name === "DomSafetyError" && error.code === "unsafe_url",
      );
      const use = dom.createSvgElement("use", { attrs: { href: "#node-1" } }, doc);
      assertEqual(use.getAttribute("href"), "#node-1");

      const els = [0, 1, 2, 3].map((index) => dom.createElement("button", { attrs: { id: `b${index}` } }, doc));
      els[1].setAttribute("disabled", "true");
      els[2].setAttribute("hidden", "true");
      els[3].setAttribute("tabindex", "-1");
      const container = {
        querySelectorAll: () => els,
        contains: (node) => els.includes(node),
      };
      const focusable = dom.getFocusableElements(container);
      assertEqual(focusable.length, 1);
      assertEqual(focusable[0], els[0]);
      assertTrue(dom.focusFirst(container));
      assertEqual(dom.getActiveElement(doc), els[0]);
      assertTrue(dom.containsFocus(container, doc));
      assertTrue(dom.focusElement(els[2]));
      assertEqual(doc.activeElement, els[2]);
      assertTrue(dom.restoreFocus(els[0], doc));
      assertEqual(doc.activeElement, els[0]);
      dom.setInert(els[1], true);
      assertEqual(els[1].getAttribute("inert"), "true");
      dom.setInert(els[1], false);
      assertEqual(els[1].getAttribute("inert"), null);
    },
  },
  {
    name: "format: escapes HTML and redacts sessions, tokens, paths and display values",
    async fn() {
      assertEqual(
        format.escapeHtml(`<script>alert("x") & 'y'</script>`),
        "&lt;script&gt;alert(&quot;x&quot;) &amp; &#39;y&#39;&lt;/script&gt;",
      );
      assertEqual(format.escapeHtml(null), "");
      assertEqual(format.escapeHtml(42), "42");

      const longHex = "b".repeat(64);
      const raw = `Owner ses_CANARY123 at /home/me/secret.txt token=abc123 plugin_token_sha256=${longHex}\nnext line`;
      const redacted = format.redactDisplayText(raw);
      assertIncludes(redacted, "ses_<redacted>");
      assertIncludes(redacted, "<path>");
      assertIncludes(redacted, "token=<redacted>");
      assertIncludes(redacted, "\nnext line");
      assertFalse(redacted.includes("CANARY123"));
      assertFalse(redacted.includes("/home/me"));
      assertFalse(redacted.includes(longHex));

      assertEqual(format.redactSessionValue("ses_ABC"), "ses_<redacted>");
      assertEqual(format.redactSessionValue("plain-id"), "<redacted-session>");
      assertEqual(format.redactSessionValue(""), "");
      assertEqual(format.redactSessionValue(null), "");

      assertEqual(format.formatDisplayText(null), "—");
      assertEqual(format.formatDisplayText("ses_A"), "ses_<redacted>");
      assertEqual(format.formatDisplayText({}), "—");
      assertEqual(format.formatDisplayText(["a", null, "b"]), "a, b");
      assertEqual(format.formatDisplayText("   "), "—");
      assertEqual(format.formatDisplayText("ok", { fallback: "n/a" }), "ok");
    },
  },
  {
    name: "format: formats UTC timestamps and relative ages deterministically",
    async fn() {
      assertTrue(format.parseTimestamp("2026-12-30T12:00:00+00:00") instanceof Date);
      assertEqual(format.parseTimestamp("2026-12-30T12:00:00"), null);
      assertEqual(format.parseTimestamp("not-a-date"), null);
      assertEqual(format.parseTimestamp(null), null);
      assertEqual(
        format.formatUtcTimestamp("2026-12-30T12:04:30+00:00"),
        "2026-12-30 12:04:30 UTC",
      );
      assertEqual(
        format.formatUtcTimestamp("2026-12-30T12:04:30+00:00", { includeSeconds: false }),
        "2026-12-30 12:04 UTC",
      );
      assertEqual(format.formatUtcTimestamp("not"), "No timestamp");
      const now = "2026-12-30T12:05:00+00:00";
      assertEqual(format.formatRelativeAge("2026-12-30T12:04:30+00:00", { now }), "30 seconds ago");
      assertEqual(format.formatRelativeAge("2026-12-30T12:04:57+00:00", { now }), "just now");
      assertEqual(format.formatRelativeAge("2026-12-30T12:03:00+00:00", { now }), "2 minutes ago");
      assertEqual(format.formatRelativeAge("2026-12-30T11:05:00+00:00", { now }), "1 hour ago");
      assertEqual(format.formatRelativeAge("2026-12-28T12:05:00+00:00", { now }), "2 days ago");
      assertEqual(format.formatRelativeAge("2026-12-30T12:07:00+00:00", { now }), "in 2 minutes");
      assertEqual(format.formatRelativeAge("bad", { now }), "Unknown age");
    },
  },
  {
    name: "format: freshness helper renders all nine states with reason, evidence and limitation",
    async fn() {
      assertEqual(format.FRESHNESS_STATES.length, 9);
      const icons = new Set();
      for (const stateName of format.FRESHNESS_STATES) {
        const meta = format.getFreshnessMeta(stateName);
        assertEqual(meta.state, stateName);
        assertTrue(meta.label.length > 0);
        assertTrue(meta.icon.length > 0);
        icons.add(meta.icon);
      }
      assertEqual(icons.size, 9);

      const fresh = format.formatFreshness(
        {
          state: "ACTIVE",
          reason: "fresh_evidence_within_active_ttl",
          evidence_at: "2026-12-30T12:04:30+00:00",
          thresholds: { active_ttl_seconds: 120, stale_ttl_seconds: 600 },
        },
        { now: "2026-12-30T12:05:00+00:00" },
      );
      assertEqual(fresh.state, "ACTIVE");
      assertEqual(fresh.label, "Active (fresh evidence)");
      assertEqual(fresh.icon, "●");
      assertIncludes(fresh.reason, "Fresh evidence within the active time window");
      assertEqual(fresh.evidenceUtc, "2026-12-30 12:04:30 UTC");
      assertEqual(fresh.evidenceRelative, "30 seconds ago");
      assertEqual(
        fresh.evidenceLabel,
        "Last evidence: 2026-12-30 12:04:30 UTC (30 seconds ago)",
      );
      assertIncludes(fresh.limitation, "not proven process liveness");
      assertIncludes(fresh.limitation, "IN_PROGRESS alone never implies ACTIVE");
      assertIncludes(fresh.ariaLabel, "Freshness ACTIVE");
      assertIncludes(fresh.ariaLabel, "Reason:");
      assertIncludes(fresh.ariaLabel, "Last evidence:");
      assertIncludes(fresh.ariaLabel, "not proven process liveness");
      assertEqual(format.getActiveNotLivenessLimitation(), format.ACTIVE_NOT_LIVENESS_LIMITATION);
      assertEqual(format.getFreshnessLimitation(), format.ACTIVE_NOT_LIVENESS_LIMITATION);

      const missing = format.formatFreshness({
        state: "UNKNOWN",
        reason: "missing_session_id",
        evidence_at: null,
      });
      assertEqual(missing.evidenceLabel, "No evidence timestamp");
      assertIncludes(missing.reason, "No session id");
      assertEqual(missing.evidence_at, null);

      const invalid = format.formatFreshness({ state: "BOGUS", reason: "custom_reason" });
      assertEqual(invalid.state, "UNKNOWN");
      assertIncludes(invalid.reason, "Custom reason");
      assertEqual(invalid.icon, "?");
      const noReason = format.formatFreshness(null);
      assertEqual(noReason.state, "UNKNOWN");
      assertEqual(noReason.reason, "No reason provided.");
      assertEqual(noReason.evidenceLabel, "No evidence timestamp");
      assertEqual(format.formatFreshnessReason("unknown_code"), "Unknown code.");
    },
  },
  {
    name: "format: gate, verification and limitation label helpers",
    async fn() {
      const pass = format.formatGateStatus("PASS");
      assertEqual(pass.label, "Gate passed");
      assertEqual(pass.icon, "✓");
      assertIncludes(pass.ariaLabel, "Gate passed");
      const fail = format.formatGateStatus("FAIL");
      assertEqual(fail.status, "FAIL");
      assertNotEqual(fail.icon, pass.icon);
      assertEqual(format.formatGateStatus("PENDING").label, "Gate pending");
      assertEqual(format.formatGateStatus("MISSING").label, "Review missing");
      const unknownGate = format.formatGateStatus("WHAT");
      assertEqual(unknownGate.tone, "unknown");
      assertEqual(unknownGate.status, "WHAT");

      assertEqual(format.getLimitationLabel("verified"), format.VERIFIED_LIMITATION);
      assertIncludes(format.getLimitationLabel("verified"), "not provider-side attestation");
      assertIncludes(format.getLimitationLabel("dispatch-level-verified"), "dispatch/runtime metadata");
      assertEqual(format.getLimitationLabel("derived"), format.DERIVED_AUTHORITY_LIMITATION);
      assertIncludes(format.getLimitationLabel("derived"), "orchestration/orchctl.py");
      assertIncludes(format.getLimitationLabel("lightweight"), "without spawning orchctl validate");
      assertEqual(
        format.getLimitationLabel("active_not_liveness"),
        format.ACTIVE_NOT_LIVENESS_LIMITATION,
      );
      assertEqual(format.getLimitationLabel("nope"), "");

      const verified = format.formatVerificationLevel("VERIFIED");
      assertIncludes(verified.label, "dispatch-level");
      assertIncludes(verified.limitation, "not provider-side attestation");
      const mismatch = format.formatVerificationLevel("MISMATCH");
      assertEqual(mismatch.icon, "✕");
      assertEqual(format.formatStatusLabel("IN_PROGRESS"), "In progress");
      assertEqual(format.formatStatusLabel("custom_state"), "Custom State");
    },
  },
  {
    name: "styles: accepts only safe same-origin /static CSS paths",
    async fn() {
      assertEqual(
        styles.normalizeStylesheetPath("/static/css/views-a.css"),
        "/static/css/views-a.css",
      );
      assertEqual(styles.normalizeStylesheetPath("/static/js.css"), "/static/js.css");
      assertTrue(styles.isSafeStylesheetPath("/static/css/base.css"));
      const badPaths = [
        "",
        "/static/",
        "/static/css/",
        "/static/../app.css",
        "/static/css/../../app.css",
        "/static/%2e%2e/app.css",
        "/static/css/app.css?x=1",
        "/static/css/app.css#x",
        "/static/css/app.txt",
        "/static/css/.hidden.css",
        "/static/css/app.css\\evil",
        "/static//css/app.css",
        "//evil.example/static/app.css",
        `${"ht"}${"tps:"}${"//"}evil.example/static/app.css`,
        `${"http"}${"://"}127.0.0.1/static/app.css`,
        "/api/app.css",
        "static/app.css",
        "/static/css/app.css ",
        "/static/css/app\u0000.css",
      ];
      for (const bad of badPaths) {
        assertFalse(styles.isSafeStylesheetPath(bad));
        assertThrows(
          () => styles.normalizeStylesheetPath(bad),
          (error) => error.name === "StylesheetError" && error.code === "invalid_stylesheet_path",
        );
      }
    },
  },
  {
    name: "styles: loads once, dedupes existing links and handles errors/timeouts/retry",
    async fn() {
      const doc = createFakeDocument();
      const cssPath = "/static/css/views-a.css";
      const p1 = styles.loadStylesheet(cssPath, { doc, timeoutMs: 0 });
      const p2 = styles.loadStylesheet(cssPath, { doc, timeoutMs: 0 });
      assertStrictEqual(p1, p2);
      const links = doc.head.childNodes.filter((node) => node.nodeType === 1);
      assertEqual(links.length, 1);
      const link = links[0];
      assertEqual(link.getAttribute("rel"), "stylesheet");
      assertEqual(link.getAttribute("href"), cssPath);
      assertEqual(link.getAttribute("data-stylesheet-loader"), "pending");
      link.dispatch("load");
      const loadedLink = await p1;
      assertEqual(loadedLink, link);
      assertEqual(link.getAttribute("data-stylesheet-loader"), "loaded");
      const loadedAgain = await styles.loadStylesheet(cssPath, { doc, timeoutMs: 0 });
      assertEqual(loadedAgain, link);
      assertEqual(doc.head.childNodes.filter((node) => node.nodeType === 1).length, 1);

      const doc2 = createFakeDocument();
      const existing = doc2.createElement("link");
      existing.setAttribute("rel", "stylesheet");
      existing.setAttribute("href", "/static/css/base.css");
      doc2.head.appendChild(existing);
      const resolvedExisting = await styles.loadStylesheet("/static/css/base.css", {
        doc: doc2,
        timeoutMs: 0,
      });
      assertEqual(resolvedExisting, existing);
      assertEqual(doc2.head.childNodes.filter((node) => node.nodeType === 1).length, 1);

      const doc3 = createFakeDocument();
      const badPath = "/static/css/broken.css";
      const failed = styles.loadStylesheet(badPath, { doc: doc3, timeoutMs: 0 });
      const failedAssertion = assertRejects(
        () => failed,
        (error) => error.name === "StylesheetError" && error.code === "stylesheet_load_failed",
      );
      const failedLink = doc3.head.childNodes[0];
      failedLink.dispatch("error");
      await failedAssertion;
      assertEqual(doc3.head.childNodes.length, 0);
      const retry = styles.loadStylesheet(badPath, { doc: doc3, timeoutMs: 0 });
      const retryLink = doc3.head.childNodes[0];
      assertNotEqual(retryLink, failedLink);
      retryLink.dispatch("load");
      assertEqual(await retry, retryLink);

      const doc4 = createFakeDocument();
      const timed = styles.loadStylesheet("/static/css/slow.css", { doc: doc4, timeoutMs: 10 });
      const timeoutAssertion = assertRejects(
        () => timed,
        (error) => error.name === "StylesheetError" && error.code === "stylesheet_timeout",
      );
      await timeoutAssertion;
      assertEqual(doc4.head.childNodes.length, 0);

      const doc5 = createFakeDocument();
      await assertRejects(
        () => styles.loadStylesheet("/static/../evil.css", { doc: doc5, timeoutMs: 0 }),
        (error) => error.code === "invalid_stylesheet_path",
      );
      assertEqual(doc5.head.childNodes.length, 0);
    },
  },
];
