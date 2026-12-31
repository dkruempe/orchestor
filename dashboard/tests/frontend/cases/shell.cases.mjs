/**
 * Shared shell/frontend cases runnable via the restricted browser harness
 * (testkit discovery) and the Node wrapper (node:test).
 *
 * Cases use only testkit assertions, pure modules, injected fakes and
 * read-only static asset reads; no network, storage or repository writes occur.
 */
import {
  assert,
  assertEqual,
  assertFalse,
  assertIncludes,
  assertNotEqual,
  assertStrictEqual,
  assertThrows,
  assertTrue,
} from "../testkit.mjs";
import * as routes from "../../../static/js/routes.mjs";
import * as routerModule from "../../../static/js/router.mjs";
import * as app from "../../../static/js/app.mjs";

const GENERATED = "2026-12-30T12:00:00+00:00";
const REV_A = `sha256:${"a".repeat(64)}`;
const REV_B = `sha256:${"b".repeat(64)}`;

function envelope(data, revision = null, generatedAt = GENERATED) {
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

function projectEntry(projectId, extra = {}) {
  return {
    project_id: projectId,
    degraded: false,
    error_code: null,
    error_message: null,
    revision: REV_A,
    title: `Project ${projectId}`,
    idea_summary: `Summary for ${projectId}`,
    stage: "EXECUTING",
    profile: "standard",
    plan_version: 1,
    approved_plan_version: 1,
    current_wave: "W1",
    created_at: GENERATED,
    updated_at: GENERATED,
    task_count: 1,
    wave_count: 1,
    counts: {},
    readiness: { lightweight: true, health: "OK" },
    model_lock: { model_id: "provider/model#default", version: 1, runtime_enforcement: "local_plugin" },
    ...extra,
  };
}

function makeProjectsFetch(projects, options = {}) {
  const calls = [];
  const fetchImpl = async (url, requestOptions) => {
    calls.push({ url, options: requestOptions });
    if (options.fail) {
      throw new Error("network failure CANARY /home/secret ses_CANARY");
    }
    if (url === "/api/projects") {
      const data = {
        projects,
        count: projects.length,
        empty: projects.length === 0,
        empty_message: projects.length === 0 ? "No orchestration projects found under .autonomous/projects." : null,
        lightweight_note: "Lightweight overview indicators are derived from canonical state without spawning orchctl validate.",
      };
      return jsonResponse(envelope(data, null));
    }
    return jsonResponse({
      ok: false,
      data: null,
      error: { code: "not_found", message: "not found" },
      generated_at: GENERATED,
      revision: null,
    }, 404);
  };
  return { fetchImpl, calls };
}

function createFakeWindow(initialHash = "") {
  const listeners = new Map();
  const location = { hash: initialHash };
  const history = {
    replaceState(_state, _title, url) {
      if (typeof url === "string") {
        const index = url.indexOf("#");
        location.hash = index >= 0 ? url.slice(index) : "";
      }
    },
  };
  return {
    location,
    history,
    addEventListener(type, handler) {
      if (!listeners.has(type)) {
        listeners.set(type, []);
      }
      listeners.get(type).push(handler);
    },
    removeEventListener(type, handler) {
      const list = listeners.get(type);
      if (!list) {
        return;
      }
      const index = list.indexOf(handler);
      if (index >= 0) {
        list.splice(index, 1);
      }
    },
    dispatch(type) {
      for (const handler of (listeners.get(type) || []).slice()) {
        handler({ type });
      }
    },
    listenerCount(type) {
      return (listeners.get(type) || []).length;
    },
  };
}

function createFakeDocument() {
  const registry = new Map();
  const docListeners = new Map();
  const doc = { activeElement: null, readyState: "complete" };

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
      _scrolledIntoView: 0,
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
    el.insertBefore = (child, reference) => {
      if (!reference) {
        return el.appendChild(child);
      }
      const existingIndex = el.childNodes.indexOf(child);
      if (existingIndex >= 0) {
        el.childNodes.splice(existingIndex, 1);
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
    el.replaceChild = (newChild, oldChild) => {
      const index = el.childNodes.indexOf(oldChild);
      if (index < 0) {
        return oldChild;
      }
      if (newChild.parentNode) {
        newChild.parentNode.removeChild(newChild);
      }
      oldChild.parentNode = null;
      el.childNodes[index] = newChild;
      newChild.parentNode = el;
      el._text = "";
      return oldChild;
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
        handler({ type, target: el });
      }
    };
    el.focus = () => {
      doc.activeElement = el;
    };
    el.scrollIntoView = () => {
      el._scrolledIntoView += 1;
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
  doc.dispatch = (type, event = {}) => {
    for (const handler of (docListeners.get(type) || []).slice()) {
      handler({ type, ...event });
    }
  };
  doc.listenerCount = (type) => (docListeners.get(type) || []).length;
  doc.head = makeElement("head");
  doc.body = makeElement("body");
  doc.documentElement = makeElement("html");

  function register(id, tagName, parent = null) {
    const el = makeElement(tagName);
    el.setAttribute("id", id);
    registry.set(id, el);
    if (parent) {
      parent.appendChild(el);
    } else {
      doc.body.appendChild(el);
    }
    return el;
  }
  doc.register = register;

  const connectionStatus = register("connection-status", "p");
  register("connection-icon", "span", connectionStatus);
  register("connection-text", "span", connectionStatus);
  const banner = register("connection-banner", "div");
  register("connection-banner-text", "p", banner);
  banner.hidden = true;
  register("project-switcher-list", "ul");
  register("breadcrumb", "nav");
  register("project-tabs", "nav");
  register("view-root", "section");
  register("main-content", "main");
  register("status-legend-body", "div");
  const shellLive = register("shell-live-region", "div");
  shellLive.setAttribute("class", "visually-hidden");
  shellLive.setAttribute("data-role", "shell-live-region");
  shellLive.setAttribute("role", "status");
  shellLive.setAttribute("aria-live", "polite");
  shellLive.setAttribute("aria-atomic", "true");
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

function findByAttr(root, name, value) {
  return walkElements(root).filter((el) => el.getAttribute(name) === value);
}

function createFakeTimers() {
  let now = 0;
  let nextId = 1;
  const tasks = new Map();
  const timers = {
    setTimeout(fn, ms) {
      const id = nextId;
      nextId += 1;
      const delay = typeof ms === "number" && Number.isFinite(ms) ? Math.max(0, ms) : 0;
      tasks.set(id, { fn, at: now + delay });
      return id;
    },
    clearTimeout(id) {
      tasks.delete(id);
    },
  };
  return {
    timers,
    now: () => now,
    pendingCount: () => tasks.size,
    advance(ms) {
      const target = now + Math.max(0, typeof ms === "number" && Number.isFinite(ms) ? ms : 0);
      let guard = 0;
      while (true) {
        let next = null;
        for (const [id, task] of tasks.entries()) {
          if (task.at <= target) {
            if (!next || task.at < next.task.at || (task.at === next.task.at && id < next.id)) {
              next = { id, task };
            }
          }
        }
        if (!next) {
          break;
        }
        tasks.delete(next.id);
        now = next.task.at;
        next.task.fn();
        guard += 1;
        if (guard > 1000) {
          throw new Error("fake timer loop detected");
        }
      }
      now = target;
    },
  };
}

async function settleMicrotasks() {
  for (let i = 0; i < 25; i += 1) {
    await Promise.resolve();
  }
}

function collectByTag(root, tagName) {
  const out = [];
  const target = String(tagName).toLowerCase();
  const walk = (node) => {
    if (!node || !node.childNodes) {
      return;
    }
    for (const child of node.childNodes) {
      if (child.nodeType === 1) {
        if (String(child.tagName).toLowerCase() === target) {
          out.push(child);
        }
        walk(child);
      }
    }
  };
  walk(root);
  return out;
}

async function loadStaticText(relativePath) {
  if (typeof globalThis.window !== "undefined" && typeof globalThis.fetch === "function") {
    const response = await globalThis.fetch(`/static/${relativePath}`, {
      method: "GET",
      cache: "no-store",
      credentials: "same-origin",
      headers: { Accept: "text/plain" },
    });
    if (!response || typeof response.ok !== "boolean" || !response.ok) {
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

export const cases = [
  {
    name: "routes: parses projects and all project views including Phase 3 workflow",
    async fn() {
      const projectsRoute = routes.parseHashRoute("#/projects");
      assertTrue(projectsRoute.ok);
      assertEqual(projectsRoute.kind, "projects");
      assertEqual(projectsRoute.hash, "#/projects");
      assertEqual(routes.serializeRoute({ kind: "projects" }), "#/projects");

      assertEqual(routes.PROJECT_VIEWS.length, 8);
      for (const view of routes.PROJECT_VIEWS) {
        const hash = `#/projects/demo-project_1/${view}`;
        const parsed = routes.parseHashRoute(hash);
        assertTrue(parsed.ok, `view ${view} should parse`);
        assertEqual(parsed.kind, "project");
        assertEqual(parsed.projectId, "demo-project_1");
        assertEqual(parsed.view, view);
        assertEqual(parsed.hash, hash);
        assertEqual(routes.serializeRoute(parsed), hash);
        assertEqual(routes.projectViewHref("demo-project_1", view), hash);
        assertTrue(routes.validateRoute(parsed).ok);
        assertEqual(routes.getViewLabel(view).length > 0, true);
      }
      assertTrue(routes.isKnownView("workflow"));
      assertEqual(routes.getViewLabel("model-lock"), "Model lock");
      assertTrue(routes.parseHashRoute("/projects/p/overview").ok);
      assertTrue(routes.parseHashRoute({ hash: "#/projects/p/health" }).ok);
      assertTrue(routes.parseLocationHash({ hash: "#/projects/p/agents" }).ok);
      assertTrue(routes.parseHashRoute("").ok);
      assertTrue(routes.parseHashRoute("#/").ok);
      assertEqual(routes.parseHashRoute("").kind, "projects");

      // Unknown project id is syntactically valid; the shell resolves it via API.
      const unknown = routes.parseHashRoute("#/projects/ghost/overview");
      assertTrue(unknown.ok);
      assertEqual(unknown.projectId, "ghost");
      assertTrue(routes.isValidProjectId("ghost"));
      const links = routes.getProjectViewLinks("demo-project", "workflow");
      assertEqual(links.length, 8);
      assertEqual(links[7].view, "workflow");
      assertTrue(links[7].isActive);
      assertTrue(links[7].isPhase3);
      assertEqual(links[0].href, "#/projects/demo-project/overview");
    },
  },
  {
    name: "routes: rejects malformed, unknown, secret and missing-view routes",
    async fn() {
      const invalidCases = [
        ["#/projects/p", "unknown_route"],
        ["#/projects/p/", "unknown_route"],
        ["#/projects/p/unknown-view", "unknown_view"],
        ["#/projects/p/overview/extra", "unknown_route"],
        ["#/other/p/overview", "unknown_route"],
        ["#/projects/bad!id/overview", "invalid_project_id"],
        ["#/projects/../overview", "invalid_project_id"],
        ["#/projects/%2e%2e/overview", "unknown_route"],
        ["#/projects/p/overview?x=1", "unknown_route"],
        ["#/projects/p/overview#frag", "unknown_route"],
        ["#/projects//overview", "unknown_route"],
        ["#/projects/p\\overview", "unknown_route"],
        ["#/projects/p/overview ", "unknown_route"],
        ["#/projects/secrets.yaml/overview", "invalid_project_id"],
        ["#/projects/id_rsa/overview", "invalid_project_id"],
        ["#/projects/key.pem/overview", "invalid_project_id"],
        [`#/projects/${"a".repeat(129)}/overview`, "invalid_project_id"],
      ];
      for (const [hash, code] of invalidCases) {
        const parsed = routes.parseHashRoute(hash);
        assertFalse(parsed.ok, `${hash} must be rejected`);
        assertEqual(parsed.error.code, code, `unexpected code for ${hash}`);
        assertEqual(parsed.recoveryHash, "#/projects");
        assertFalse(routes.validateRoute(parsed).ok);
      }
      assertThrows(
        () => routes.serializeRoute({ kind: "project", projectId: "bad!id", view: "overview" }),
        (error) => error.name === "RouteError" && error.code === "invalid_project_id",
      );
      assertThrows(
        () => routes.serializeRoute({ kind: "project", projectId: "p", view: "bogus" }),
        (error) => error.name === "RouteError" && error.code === "unknown_view",
      );
      assertThrows(
        () => routes.projectViewHref("p", "bogus"),
        (error) => error.name === "RouteError" && error.code === "unknown_view",
      );
      assertFalse(routes.isValidProjectId(""));
      assertFalse(routes.isValidProjectId("p/q"));
      assertFalse(routes.isValidProjectId("p q"));
      assertFalse(routes.isValidProjectId("secrets.yaml"));
      assertFalse(routes.isValidProjectId("id_ed25519"));
      assertFalse(routes.isValidProjectId("credentials.json"));
      assertEqual(routes.validateRoute({ kind: "project", projectId: "p" }).code, "unknown_view");
      assertEqual(routes.validateRoute(null).code, "invalid_route");
    },
  },
  {
    name: "router: starts, navigates, subscribes and handles hashchange",
    async fn() {
      const win = createFakeWindow("#/projects");
      const router = routerModule.createHashRouter({ window: win });
      const seen = [];
      const unsubscribe = router.subscribe((route, meta) => {
        seen.push({ hash: route.hash, ok: route.ok, source: meta.source });
      });
      assertFalse(router.isStarted());
      const started = router.start();
      assertTrue(router.isStarted());
      assertEqual(started.hash, "#/projects");
      assertEqual(seen.length, 1);
      assertEqual(seen[0].source, "start");
      assertEqual(win.listenerCount("hashchange"), 1);

      const navigated = router.navigate("#/projects/p/health");
      assertEqual(navigated.view, "health");
      assertEqual(win.location.hash, "#/projects/p/health");
      assertEqual(router.getCurrentHash(), "#/projects/p/health");
      assertEqual(seen.length, 2);
      assertEqual(seen[1].source, "navigate");

      // Navigating to the same route dedupes unless forced.
      router.navigate("#/projects/p/health");
      assertEqual(seen.length, 2);
      router.navigate("#/projects/p/health", { force: true });
      assertEqual(seen.length, 3);

      // Object targets serialize and support replaceState.
      router.navigate({ kind: "project", projectId: "p", view: "activity" }, { replace: true });
      assertEqual(win.location.hash, "#/projects/p/activity");
      assertEqual(seen[seen.length - 1].hash, "#/projects/p/activity");

      // External hashchange updates the current route.
      win.location.hash = "#/projects/p/workflow";
      win.dispatch("hashchange");
      assertEqual(router.getCurrent().view, "workflow");
      assertEqual(seen[seen.length - 1].source, "hashchange");

      // Invalid route is emitted as an accessible error route, not a throw.
      win.location.hash = "#/projects/p/bogus";
      win.dispatch("hashchange");
      assertFalse(router.getCurrent().ok);
      assertEqual(router.getCurrent().error.code, "unknown_view");

      assertThrows(
        () => router.navigate({ kind: "project", projectId: "p", view: "bogus" }),
        (error) => error.name === "RouteError",
      );
      unsubscribe();
      router.stop();
      assertFalse(router.isStarted());
      assertEqual(win.listenerCount("hashchange"), 0);

      // Works in memory when no window/location exists.
      const memoryRouter = routerModule.createHashRouter({ initialHash: "#/projects/mem/overview" });
      const memorySeen = [];
      memoryRouter.subscribe((route) => memorySeen.push(route.hash));
      memoryRouter.start();
      memoryRouter.navigate("#/projects/mem/documents");
      assertEqual(memorySeen[0], "#/projects/mem/overview");
      assertEqual(memorySeen[1], "#/projects/mem/documents");
      assertEqual(memoryRouter.getCurrentHash(), "#/projects/mem/documents");
    },
  },
  {
    name: "shell: index.html is CSP-compliant with same-origin assets, landmarks and no mutation controls",
    async fn() {
      const html = await loadStaticText("index.html");
      assertIncludes(html, '<!doctype html>');
      assertIncludes(html, '<html lang="en">');
      assertIncludes(html, 'name="viewport"');
      assertIncludes(html, 'href="/static/css/base.css"');
      assertIncludes(html, 'href="/static/css/layout.css"');
      assertIncludes(html, 'href="/static/css/components.css"');
      assertIncludes(html, 'src="/static/js/app.mjs"');

      // Landmarks, headings and skip link.
      assertIncludes(html, 'class="skip-link"');
      assertIncludes(html, 'href="#main-content"');
      assertIncludes(html, 'id="main-content"');
      assertIncludes(html, "<header");
      assertIncludes(html, "<main");
      assertIncludes(html, "<nav");
      assertIncludes(html, "<aside");
      assertIncludes(html, "<footer");
      assertIncludes(html, "<h1");
      assertIncludes(html, "<h2");

      // Persistent read-only/localhost badges and initial loading/connection state.
      assertIncludes(html, 'data-badge="read-only"');
      assertIncludes(html, "Read-only");
      assertIncludes(html, 'data-badge="localhost-only"');
      assertIncludes(html, "Localhost only");
      assertIncludes(html, 'data-state="loading"');
      // Initial connection state is neutral idle (never a false disconnected/stale warning).
      assertIncludes(html, 'data-connection="idle"');
      assertIncludes(html, "Live updates idle");
      assertIncludes(html, 'id="connection-banner"');
      assertIncludes(html, "hidden");
      // Persistent visually hidden shell live region (F-217).
      assertIncludes(html, 'id="shell-live-region"');
      assertIncludes(html, 'class="visually-hidden"');
      assertIncludes(html, 'data-role="shell-live-region"');
      assertIncludes(html, 'role="status"');
      assertIncludes(html, 'aria-live="polite"');
      assertIncludes(html, 'aria-atomic="true"');
      assertIncludes(html, "<noscript>");

      // No inline script bodies, style tags/attributes, event handlers or external URLs.
      const scripts = Array.from(html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script>/gi));
      assertEqual(scripts.length, 1);
      assertEqual(scripts[0][2].trim(), "");
      assertIncludes(scripts[0][1], 'type="module"');
      assertIncludes(scripts[0][1], 'src="/static/js/app.mjs"');
      assertFalse(/<style\b/i.test(html), "no inline style elements");
      assertFalse(/\sstyle\s*=/i.test(html), "no inline style attributes");
      assertFalse(/\son[a-z]+\s*=/i.test(html), "no inline event handler attributes");
      assertFalse(/https?:\/\//i.test(html), "no absolute external URLs");
      assertFalse(/(?:src|href)\s*=\s*["']\/\//i.test(html), "no protocol-relative URLs");
      assertFalse(/<form\b|<button\b|<input\b|<select\b|<textarea\b/i.test(html), "no form or mutation controls");
      assertFalse(/type\s*=\s*["']submit["']|formaction|javascript:/i.test(html), "no submit/action controls");

      const urlAttrs = Array.from(html.matchAll(/\b(?:href|src)\s*=\s*["']([^"']*)["']/gi)).map((match) => match[1]);
      assertTrue(urlAttrs.length >= 5);
      for (const value of urlAttrs) {
        assertTrue(
          value.startsWith("#") || value.startsWith("/static/"),
          `same-origin or fragment URL expected, got ${value}`,
        );
      }
    },
  },
  {
    name: "shell: index.html includes full static status legend matching STATUS_LEGEND",
    async fn() {
      const html = await loadStaticText("index.html");
      for (const stateName of ["ACTIVE", "WAITING", "IDLE", "COMPLETED", "FAILED", "BLOCKED", "REVIEWING", "STALE", "UNKNOWN"]) {
        assertIncludes(html, `data-legend-key="${stateName}"`);
      }
      for (const entry of app.STATUS_LEGEND) {
        assertIncludes(html, `data-legend-key="${entry.key}"`);
        assertIncludes(html, `data-tone="${entry.tone}"`);
        assertIncludes(html, entry.label);
        assertIncludes(html, entry.icon);
      }
      for (const group of ["freshness", "task", "gate", "context", "connection"]) {
        assertIncludes(html, `data-legend-group="${group}"`);
      }
      assertIncludes(html, "Freshness states (evidence-age based, not live liveness)");
      assertIncludes(html, "not provider-side attestation");
      assertIncludes(html, "orchestration/orchctl.py");
    },
  },
  {
    name: "css: tokens cover all status tones, focus-visible, reduced-motion and responsive breakpoints",
    async fn() {
      const baseCss = await loadStaticText("css/base.css");
      const layoutCss = await loadStaticText("css/layout.css");
      const componentsCss = await loadStaticText("css/components.css");
      const allCss = `${baseCss}\n${layoutCss}\n${componentsCss}`;

      for (const token of [
        "--color-bg",
        "--color-surface",
        "--color-text",
        "--color-text-muted",
        "--color-border",
        "--color-focus",
        "--font-sans",
        "--space-4",
        "--radius-md",
        "--target-min: 24px",
      ]) {
        assertIncludes(baseCss, token);
      }

      const tones = new Set(app.STATUS_LEGEND.map((entry) => entry.tone));
      for (const tone of tones) {
        assertIncludes(baseCss, `--tone-${tone}-bg:`);
        assertIncludes(baseCss, `--tone-${tone}-fg:`);
        assertIncludes(baseCss, `--tone-${tone}-border:`);
        assertIncludes(baseCss, `.tone-${tone}`);
      }
      for (const freshnessTone of ["active", "waiting", "idle", "completed", "failed", "blocked", "reviewing", "stale", "unknown"]) {
        assertTrue(tones.has(freshnessTone), `legend must include ${freshnessTone}`);
      }

      assertIncludes(baseCss, ":focus-visible");
      assertIncludes(baseCss, "prefers-reduced-motion: reduce");
      assertIncludes(baseCss, "animation-duration: 0.01ms !important");
      assertIncludes(baseCss, "transition-duration: 0.01ms !important");
      assertIncludes(allCss, "min-height: var(--target-min)");
      assertIncludes(allCss, "overflow-wrap: anywhere");

      assertIncludes(layoutCss, "grid-template-columns");
      assertIncludes(layoutCss, "@media (max-width: 1024px)");
      assertIncludes(layoutCss, "@media (max-width: 768px)");
      assertIncludes(layoutCss, "@media (max-width: 480px)");
      assertIncludes(layoutCss, "@media (max-width: 320px)");
      assertIncludes(layoutCss, "min-width: 0");
      assertIncludes(layoutCss, ".skip-link");
      assertIncludes(layoutCss, ".connection-banner");

      assertIncludes(componentsCss, ".status-legend");
      assertIncludes(componentsCss, ".legend-item");
      assertIncludes(componentsCss, ".project-switcher-list");
      assertIncludes(componentsCss, ".project-link[aria-current=\"page\"]");
      assertIncludes(componentsCss, ".tab-link[aria-current=\"page\"]");
      assertIncludes(componentsCss, ".state-panel");
      assertIncludes(componentsCss, ".status-badge");
      assertIncludes(componentsCss, ".freshness-surface");
      assertIncludes(componentsCss, ".limitation-note");

      assertFalse(/@import\b/i.test(allCss), "no CSS imports");
      assertFalse(/@font-face\b/i.test(allCss), "no external fonts");
      assertFalse(/url\s*\(/i.test(allCss), "no CSS url() resources");
      assertFalse(/https?:\/\//i.test(allCss), "no external CSS URLs");
      assertFalse(/<form\b|<button\b|<input\b|<select\b/i.test(allCss), "no form/control selectors");
    },
  },
  {
    name: "app: status legend covers all nine freshness states, statuses, gates, context and connection states",
    async fn() {
      const freshness = app.STATUS_LEGEND.filter((entry) => entry.group === "freshness");
      assertEqual(freshness.length, 9);
      assertEqual(freshness.map((entry) => entry.key), [
        "ACTIVE",
        "WAITING",
        "IDLE",
        "COMPLETED",
        "FAILED",
        "BLOCKED",
        "REVIEWING",
        "STALE",
        "UNKNOWN",
      ]);
      const icons = new Set();
      for (const entry of app.STATUS_LEGEND) {
        assertTrue(entry.label.length > 0);
        assertTrue(entry.icon.length > 0);
        assertTrue(entry.tone.length > 0);
        assertTrue(entry.description.length > 0);
        assertTrue(entry.group.length > 0);
        if (entry.group === "freshness") {
          icons.add(entry.icon);
        }
      }
      assertEqual(icons.size, 9);
      for (const key of ["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED", "ACCEPTED"]) {
        assertTrue(app.STATUS_LEGEND.some((entry) => entry.group === "task" && entry.key === key));
      }
      for (const key of ["PASS", "FAIL", "PENDING", "MISSING"]) {
        assertTrue(app.STATUS_LEGEND.some((entry) => entry.group === "gate" && entry.key === key));
      }
      for (const key of ["derived", "lightweight", "degraded", "verified"]) {
        assertTrue(app.STATUS_LEGEND.some((entry) => entry.group === "context" && entry.key === key));
      }
      for (const key of ["connected", "reconnecting", "disconnected"]) {
        assertTrue(app.STATUS_LEGEND.some((entry) => entry.group === "connection" && entry.key === key));
      }
      assertEqual(app.getStatusLegendEntry("ACTIVE", "freshness").tone, "active");
      assertEqual(app.getStatusLegendEntry("PASS", "gate").label, "Gate passed");
      assertEqual(app.getStatusLegendEntry("missing", "freshness"), null);

      const doc = createFakeDocument();
      const legend = app.renderStatusLegend(doc);
      const items = collectByTag(legend, "li");
      assertEqual(items.length, app.STATUS_LEGEND.length);
      for (const item of items) {
        const key = item.getAttribute("data-legend-key");
        const group = item.getAttribute("data-legend-group");
        const tone = item.getAttribute("data-tone");
        const entry = app.getStatusLegendEntry(key, group);
        assertTrue(Boolean(entry), `legend entry missing for ${group}:${key}`);
        assertTrue(item.textContent.includes(entry.label));
        assertTrue(item.textContent.includes(entry.icon));
        assertIncludes(item.getAttribute("class"), `tone-${tone}`);
      }
      const badge = app.renderStatusBadge(doc, { key: "BLOCKED", group: "freshness" });
      assertEqual(badge.getAttribute("data-tone"), "blocked");
      assertIncludes(badge.getAttribute("aria-label"), "Blocked");
      assertTrue(badge.textContent.includes("■"));
    },
  },
  {
    name: "app: project switcher renders 20 keyboard-operable links with aria-current and degraded marker",
    async fn() {
      const doc = createFakeDocument();
      const projects = [];
      for (let i = 0; i < 20; i += 1) {
        projects.push(projectEntry(`project-${String(i).padStart(2, "0")}`, i === 7 ? { degraded: true, title: "Degraded project" } : {}));
      }
      const nav = app.renderProjectSwitcher(doc, {
        projects,
        activeProjectId: "project-05",
        activeView: "health",
      });
      assertEqual(nav.tagName, "nav");
      assertEqual(nav.getAttribute("aria-label"), "Project switcher");
      const links = collectByTag(nav, "a");
      assertEqual(links.length, 20);
      for (const link of links) {
        assertEqual(link.tagName, "a");
        assertTrue(link.getAttribute("href").startsWith("#/projects/"));
        assertTrue(link.getAttribute("href").endsWith("/health"));
        assertTrue(link.hasAttribute("data-focus-key"));
      }
      const activeLink = links.find((link) => link.getAttribute("data-project-id") === "project-05");
      assertEqual(activeLink.getAttribute("aria-current"), "page");
      const otherLink = links.find((link) => link.getAttribute("data-project-id") === "project-06");
      assertEqual(otherLink.getAttribute("aria-current"), null);
      const degradedLink = links.find((link) => link.getAttribute("data-project-id") === "project-07");
      assertIncludes(degradedLink.textContent, "Degraded");
      assertIncludes(degradedLink.textContent, "⚠");

      const invalidItems = app.renderProjectSwitcherItems(doc, {
        projects: [{ project_id: "bad!id" }, projectEntry("good-project")],
        activeProjectId: null,
        activeView: null,
      });
      assertEqual(collectByTag(invalidItems[0], "a").length, 0);
      assertIncludes(invalidItems[0].textContent, "Unavailable");
      const goodLinks = collectByTag(invalidItems[1], "a");
      assertEqual(goodLinks.length, 1);
      assertEqual(goodLinks[0].getAttribute("href"), "#/projects/good-project/overview");

      const emptyItems = app.renderProjectSwitcherItems(doc, { projects: [], activeProjectId: null });
      assertEqual(emptyItems.length, 1);
      assertIncludes(emptyItems[0].textContent, "No orchestration projects");
    },
  },
  {
    name: "app: project tabs and breadcrumb include aria-current and back-to-projects recovery",
    async fn() {
      const doc = createFakeDocument();
      const tabs = app.renderProjectTabs(doc, { projectId: "demo", activeView: "workflow" });
      const tabLinks = collectByTag(tabs, "a");
      assertEqual(tabLinks.length, 8);
      const workflowTab = tabLinks.find((link) => link.getAttribute("data-view") === "workflow");
      assertEqual(workflowTab.getAttribute("aria-current"), "page");
      assertEqual(workflowTab.getAttribute("data-phase"), "phase3");
      assertEqual(workflowTab.getAttribute("href"), "#/projects/demo/workflow");
      const healthTab = tabLinks.find((link) => link.getAttribute("data-view") === "health");
      assertEqual(healthTab.getAttribute("aria-current"), null);
      assertEqual(healthTab.getAttribute("href"), "#/projects/demo/health");
      assertEqual(healthTab.textContent, "Health");
      const invalidTabs = app.renderProjectTabs(doc, { projectId: "bad!id", activeView: "overview" });
      assertEqual(collectByTag(invalidTabs, "a").length, 0);

      const projectCrumb = app.renderBreadcrumb(doc, routes.parseHashRoute("#/projects/demo/health"));
      const crumbLinks = collectByTag(projectCrumb, "a");
      assertEqual(crumbLinks.length, 2);
      const back = crumbLinks.find((link) => link.getAttribute("data-role") === "back-to-projects");
      assertEqual(back.getAttribute("href"), "#/projects");
      const current = collectByTag(projectCrumb, "li").find((li) => li.getAttribute("aria-current") === "page");
      assertIncludes(current.textContent, "Health");
      assertEqual(crumbLinks[1].getAttribute("href"), "#/projects/demo/overview");

      const projectsCrumb = app.renderBreadcrumb(doc, routes.parseHashRoute("#/projects"));
      assertEqual(collectByTag(projectsCrumb, "li")[0].getAttribute("aria-current"), "page");
      assertIncludes(projectsCrumb.textContent, "Projects");

      const invalidCrumb = app.renderBreadcrumb(doc, routes.parseHashRoute("#/bad"));
      assertIncludes(invalidCrumb.textContent, "Unknown route");
      assertEqual(collectByTag(invalidCrumb, "a")[0].getAttribute("href"), "#/projects");
    },
  },
  {
    name: "app: state panels render accessible loading/empty/error/unavailable/disconnected states",
    async fn() {
      const doc = createFakeDocument();
      const kinds = ["loading", "empty", "error", "unavailable", "disconnected"];
      for (const kind of kinds) {
        const panel = app.renderStatePanel(doc, {
          kind,
          title: `Title ${kind}`,
          detail: `Detail ${kind}`,
          recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
        });
        assertEqual(panel.getAttribute("data-state"), kind);
        assertEqual(panel.getAttribute("role"), kind === "error" ? "alert" : "status");
        assertIncludes(panel.textContent, `Title ${kind}`);
        assertIncludes(panel.textContent, `Detail ${kind}`);
        const links = collectByTag(panel, "a");
        assertEqual(links.length, 1);
        assertEqual(links[0].getAttribute("href"), "#/projects");
        for (const forbidden of ["form", "button", "input", "select", "textarea"]) {
          assertEqual(collectByTag(panel, forbidden).length, 0);
        }
      }
      assertEqual(app.getConnectionPresentation("connected").label, "Live updates connected");
      assertEqual(app.getConnectionPresentation("reconnecting").tone, "reconnecting");
      const idle = app.getConnectionPresentation("idle");
      assertEqual(idle.state, "idle");
      assertEqual(idle.banner, "");
      assertTrue(idle.icon.length > 0);
      const polling = app.getConnectionPresentation("polling");
      assertEqual(polling.state, "polling");
      assertEqual(polling.banner, "Live stream unavailable; polling for updates automatically.");
      assertFalse(polling.banner.includes("stale"));
      assertFalse(polling.banner.includes("Reconnect"));
      const disconnected = app.getConnectionPresentation("disconnected");
      assertEqual(disconnected.state, "disconnected");
      assertTrue(disconnected.icon.length > 0);
      assertTrue(disconnected.banner.includes("disconnected"));
      assertEqual(app.getConnectionPresentation("bogus").state, "idle");
    },
  },
  {
    name: "app: freshness surface renders all nine states with reason, evidence and limitation",
    async fn() {
      const doc = createFakeDocument();
      for (const stateName of ["ACTIVE", "WAITING", "IDLE", "COMPLETED", "FAILED", "BLOCKED", "REVIEWING", "STALE", "UNKNOWN"]) {
        const surface = app.renderFreshnessSurface(doc, {
          state: stateName,
          reason: "fresh_evidence_within_active_ttl",
          evidence_at: "2026-12-30T12:04:30+00:00",
        }, { now: "2026-12-30T12:05:00+00:00" });
        assertEqual(surface.getAttribute("data-freshness-state"), stateName);
        const meta = app.getStatusLegendEntry(stateName, "freshness");
        assertIncludes(surface.textContent, meta.label);
        assertIncludes(surface.textContent, meta.icon);
        assertIncludes(surface.textContent, "Reason:");
        assertIncludes(surface.textContent, "Fresh evidence within the active time window");
        assertIncludes(surface.textContent, "Last evidence: 2026-12-30 12:04:30 UTC");
        assertIncludes(surface.textContent, "not proven process liveness");
        const badge = collectByTag(surface, "span").find((span) => span.getAttribute("data-status") === stateName);
        assertTrue(Boolean(badge));
        assertIncludes(badge.getAttribute("aria-label"), `Freshness ${stateName}`);
      }
      const missing = app.renderFreshnessSurface(doc, { state: "UNKNOWN", reason: "missing_session_id", evidence_at: null });
      assertIncludes(missing.textContent, "No evidence timestamp");
      assertIncludes(missing.textContent, "No session id");
    },
  },
  {
    name: "app: preserves project/view/filters/selection/focus across SSE refresh updates",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/activity");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      const refreshCalls = [];
      const imported = [];
      let unmountCalls = 0;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => {
          imported.push(view);
          return {
            mount(container) {
              container.textContent = `Mounted ${view}`;
              return {
                refresh(info) {
                  refreshCalls.push(info);
                },
                unmount() {
                  unmountCalls += 1;
                },
              };
            },
          };
        },
      });
      await appController.start();
      assertEqual(imported[0], "activity");
      assertEqual(win.location.hash, "#/projects/proj-a/activity");
      assertEqual(appController.getState().context.projectId, "proj-a");
      assertEqual(appController.getState().context.view, "activity");

      appController.stateStore.updateViewState("activity", {
        filters: { type: "task_assigned" },
        selection: "h:5",
        focus: "event-5",
      });
      const focusEl = doc.getElementById("view-root");
      doc.activeElement = focusEl;
      const beforeHash = win.location.hash;
      const result = await appController.applyRefreshUpdate({
        projectId: "proj-a",
        view: "activity",
        revision: REV_B,
        changedDomains: ["tasks"],
        payload: { events: [] },
      });
      assertTrue(result.applied);
      assertEqual(result.reason, "applied");
      assertTrue(result.routePreserved);
      assertTrue(result.viewRefreshed);
      assertTrue(result.selectionPreserved);
      assertTrue(result.focusPreserved);
      assertTrue(result.filtersPreserved);
      assertEqual(win.location.hash, beforeHash);
      assertEqual(doc.activeElement, focusEl);
      assertEqual(appController.getState().context, { projectId: "proj-a", view: "activity" });
      const viewState = appController.stateStore.getViewState("activity");
      assertEqual(viewState.filters, { type: "task_assigned" });
      assertEqual(viewState.selection, "h:5");
      assertEqual(viewState.focus, "event-5");
      assertEqual(viewState.revision, REV_B);
      assertEqual(refreshCalls.length, 1);
      assertEqual(refreshCalls[0].revision, REV_B);
      assertEqual(refreshCalls[0].state.selection, "h:5");

      // Duplicate revision is skipped and does not re-run the view refresh.
      const duplicate = await appController.applyRefreshUpdate({
        projectId: "proj-a",
        view: "activity",
        revision: REV_B,
        payload: { events: [] },
      });
      assertFalse(duplicate.applied);
      assertEqual(duplicate.reason, "duplicate_revision");
      assertEqual(refreshCalls.length, 1);
      assertEqual(appController.stateStore.getViewState("activity").selection, "h:5");

      // SSE state_changed payload for the current project preserves context and updates revision.
      const stateChanged = await appController.handleStateChanged({
        project_id: "proj-a",
        revision: REV_A,
        changed_domains: ["history"],
      });
      assertTrue(stateChanged.applied);
      assertEqual(win.location.hash, beforeHash);
      assertEqual(appController.getState().context.view, "activity");
      assertEqual(appController.stateStore.getViewState("activity").selection, "h:5");

      // Update for another project is ignored without changing the current route.
      const otherProject = await appController.applyRefreshUpdate({
        projectId: "proj-b",
        view: "health",
        revision: REV_A,
      });
      assertFalse(otherProject.applied);
      assertEqual(otherProject.reason, "other_project");
      assertEqual(win.location.hash, beforeHash);
      assertEqual(appController.getState().context.projectId, "proj-a");

      appController.stop();
      assertTrue(unmountCalls >= 1);
    },
  },
  {
    name: "app: unknown or missing project shows accessible error and recovery without mounting view",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/ghost/overview");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      let importCalls = 0;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => {
          importCalls += 1;
          return { mount() {} };
        },
      });
      await appController.start();
      assertEqual(importCalls, 0);
      const viewRoot = doc.getElementById("view-root");
      const panel = viewRoot.childNodes.find((node) => node.nodeType === 1);
      assertEqual(panel.getAttribute("data-state"), "error");
      assertEqual(panel.getAttribute("data-error-code"), "project_not_found");
      assertIncludes(viewRoot.textContent, "Project not found");
      assertIncludes(viewRoot.textContent, "ghost");
      const links = collectByTag(viewRoot, "a");
      assertTrue(links.some((link) => link.getAttribute("href") === "#/projects"));
      const tabs = doc.getElementById("project-tabs");
      assertTrue(tabs.hidden);
      assertEqual(appController.getState().context.projectId, "ghost");
      assertEqual(appController.getState().currentView, null);
    },
  },
  {
    name: "app: missing view module (workflow) renders graceful unavailable placeholder",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/workflow");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      let importCalls = 0;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => {
          importCalls += 1;
          throw new Error(`Cannot find module './views/${view}.mjs'`);
        },
      });
      await appController.start();
      assertEqual(importCalls, 1);
      const viewRoot = doc.getElementById("view-root");
      const panel = viewRoot.childNodes.find((node) => node.nodeType === 1);
      assertEqual(panel.getAttribute("data-state"), "unavailable");
      assertIncludes(viewRoot.textContent, "Workflow");
      assertIncludes(viewRoot.textContent, "not available");
      const links = collectByTag(viewRoot, "a").map((link) => link.getAttribute("href"));
      assertTrue(links.includes("#/projects"));
      assertTrue(links.includes("#/projects/proj-a/overview"));
      assertEqual(appController.getState().context.view, "workflow");
    },
  },
  {
    name: "app: invalid route hash renders accessible unknown route recovery",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/bogus");
      const { fetchImpl, calls } = makeProjectsFetch([projectEntry("proj-a")]);
      let importCalls = 0;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => {
          importCalls += 1;
          return { mount() {} };
        },
      });
      await appController.start();
      assertEqual(importCalls, 0);
      assertEqual(calls.length, 0);
      const viewRoot = doc.getElementById("view-root");
      const panel = viewRoot.childNodes.find((node) => node.nodeType === 1);
      assertEqual(panel.getAttribute("data-state"), "error");
      assertEqual(panel.getAttribute("data-error-code"), "unknown_view");
      assertIncludes(viewRoot.textContent, "Unknown view");
      const links = collectByTag(viewRoot, "a");
      assertEqual(links[0].getAttribute("href"), "#/projects");
    },
  },
  {
    name: "app: connection state updates persistent status, truthful idle default and distinct polling banner",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => ({ mount() {} }),
      });
      await appController.start();
      const status = doc.getElementById("connection-status");
      const icon = doc.getElementById("connection-icon");
      const text = doc.getElementById("connection-text");
      const banner = doc.getElementById("connection-banner");
      const bannerText = doc.getElementById("connection-banner-text");
      // Healthy non-Activity overview starts idle: no false disconnected/stale warning.
      assertEqual(status.getAttribute("data-connection"), "idle");
      assertEqual(text.textContent, "Live updates idle");
      assertEqual(banner.hidden, true);
      assertEqual(bannerText.textContent, "");
      assertFalse(doc.getElementById("view-root").textContent.includes("stale"));
      assertFalse(doc.getElementById("view-root").textContent.includes("disconnected"));

      appController.setConnectionState("connected");
      assertEqual(status.getAttribute("data-connection"), "connected");
      assertEqual(text.textContent, "Live updates connected");
      assertTrue(icon.textContent.length > 0);
      assertEqual(banner.hidden, true);

      appController.setConnectionState("reconnecting");
      assertEqual(status.getAttribute("data-connection"), "reconnecting");
      assertEqual(text.textContent, "Live updates reconnecting");
      assertEqual(banner.hidden, false);
      assertIncludes(bannerText.textContent, "reconnecting");

      appController.setConnectionState("polling");
      assertEqual(status.getAttribute("data-connection"), "polling");
      assertEqual(text.textContent, "Live updates via polling");
      assertEqual(banner.hidden, false);
      assertEqual(bannerText.textContent, "Live stream unavailable; polling for updates automatically.");
      assertFalse(bannerText.textContent.includes("stale"));
      assertFalse(bannerText.textContent.includes("Reconnect"));

      appController.setConnectionState("disconnected");
      assertEqual(status.getAttribute("data-connection"), "disconnected");
      assertEqual(banner.hidden, false);
      assertIncludes(bannerText.textContent, "disconnected");
      assertIncludes(bannerText.textContent, "stale");

      appController.setConnectionState("idle");
      assertEqual(status.getAttribute("data-connection"), "idle");
      assertEqual(banner.hidden, true);
      assertEqual(appController.setConnectionState("bogus"), false);
      appController.stop();
    },
  },
  {
    name: "app: preserves per-project/view state across route round-trips",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => ({ mount() {} }),
      });
      await appController.start();
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/activity"));
      appController.stateStore.updateViewState("activity", {
        filters: { type: "task_failed" },
        selection: "T-001",
        focus: "node-T-001",
      });
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/health"));
      assertEqual(appController.getState().context.view, "health");
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/activity"));
      const state = appController.stateStore.getViewState("activity", "proj-a");
      assertEqual(state.filters, { type: "task_failed" });
      assertEqual(state.selection, "T-001");
      assertEqual(state.focus, "node-T-001");
      await appController.renderRoute(routes.parseHashRoute("#/projects"));
      assertEqual(appController.getState().context.projectId, null);
      assertEqual(appController.getState().context.view, "projects");
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/activity"));
      assertEqual(appController.stateStore.getViewState("activity", "proj-a").selection, "T-001");
    },
  },
  {
    name: "shell: static assets contain no inline scripts/styles/handlers, external URLs or unsafe DOM sinks",
    async fn() {
      const html = await loadStaticText("index.html");
      const baseCss = await loadStaticText("css/base.css");
      const layoutCss = await loadStaticText("css/layout.css");
      const componentsCss = await loadStaticText("css/components.css");
      const appJs = await loadStaticText("js/app.mjs");
      const routesJs = await loadStaticText("js/routes.mjs");
      const routerJs = await loadStaticText("js/router.mjs");
      const allJs = `${appJs}\n${routesJs}\n${routerJs}`;

      for (const [label, text] of [
        ["index.html", html],
        ["base.css", baseCss],
        ["layout.css", layoutCss],
        ["components.css", componentsCss],
        ["app.mjs", appJs],
        ["routes.mjs", routesJs],
        ["router.mjs", routerJs],
      ]) {
        assertFalse(/https?:\/\//i.test(text), `${label} must not reference external URLs`);
      }
      for (const forbidden of [
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        "document.write",
        "eval(",
        "new Function",
        "setAttribute(\"style\"",
        "setAttribute('style'",
      ]) {
        assertFalse(allJs.includes(forbidden), `unsafe DOM sink or dynamic code: ${forbidden}`);
      }
      assertFalse(/\son[a-z]+\s*=/i.test(html), "no inline handlers in HTML");
      assertFalse(/\sstyle\s*=/i.test(html), "no inline styles in HTML");
      assertFalse(/<style\b/i.test(html), "no style elements in HTML");
      assertFalse(/@import\b|@font-face\b|url\s*\(/i.test(`${baseCss}${layoutCss}${componentsCss}`), "no external CSS resources");
      assertFalse(/createElement\(\s*["'](?:form|button|input|select|textarea|script|style|iframe)["']/i.test(allJs), "no form/control/unsafe element creation");
    },
  },
  {
    name: "shell: no mutation controls exist in HTML, CSS or JS",
    async fn() {
      const html = await loadStaticText("index.html");
      const baseCss = await loadStaticText("css/base.css");
      const layoutCss = await loadStaticText("css/layout.css");
      const componentsCss = await loadStaticText("css/components.css");
      const allJs = [
        await loadStaticText("js/app.mjs"),
        await loadStaticText("js/routes.mjs"),
        await loadStaticText("js/router.mjs"),
      ].join("\n");
      const allCss = `${baseCss}\n${layoutCss}\n${componentsCss}`;

      assertFalse(/<(?:form|button|input|select|textarea)\b/i.test(html), "no form controls in HTML");
      assertFalse(/type\s*=\s*["']submit["']|formaction|method\s*=\s*["']post["']|action\s*=/i.test(html), "no submit/action attributes");
      assertFalse(/<(?:form|button|input|select|textarea)\b/i.test(allJs), "no form control markup strings in JS");
      assertFalse(/["'](?:POST|PUT|PATCH|DELETE)["']/.test(allJs), "no mutating HTTP methods in shell JS");
      assertFalse(/method\s*:\s*["'](?:POST|PUT|PATCH|DELETE)["']/i.test(allJs), "no mutating fetch methods");
      assertFalse(/\b(?:form|button|input|select|textarea)\b/i.test(allCss), "no form/control selectors in CSS");
      for (const label of [">Approve<", ">Retry<", ">Start<", ">Stop<", ">Delete<", ">Submit<", ">Abort<", ">Replan<"]) {
        assertFalse(html.includes(label), `mutation action label must not exist: ${label}`);
      }
    },
  },
  {
    name: "app: integrates styles.mjs loader for view CSS and mounts view modules with context",
    async fn() {
      assertEqual(app.resolveViewModuleName("overview"), "project");
      assertEqual(app.resolveViewModuleName("workflow"), "workflow");
      assertEqual(app.resolveViewModuleName("bogus"), null);
      assertEqual(app.resolveViewStylesheets("overview"), ["/static/css/views-a.css"]);
      assertEqual(app.resolveViewStylesheets("projects"), ["/static/css/views-a.css"]);
      assertEqual(app.resolveViewStylesheets("health"), ["/static/css/views-a.css"]);
      assertEqual(app.resolveViewStylesheets("agents"), ["/static/css/views-b.css"]);
      assertEqual(app.resolveViewStylesheets("activity"), ["/static/css/views-c.css"]);
      assertEqual(app.resolveViewStylesheets("documents"), ["/static/css/views-c.css"]);
      assertEqual(app.resolveViewStylesheets("workflow"), ["/static/css/workflow.css"]);
      assertEqual(app.resolveViewStylesheets("bogus").length, 0);

      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/overview");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      const loadedStyles = [];
      let mountedView = null;
      let mountContext = null;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async (href) => {
          loadedStyles.push(href);
          return { href };
        },
        importView: async (view) => {
          mountedView = view;
          return {
            styles: ["/static/css/views-a.css"],
            mount(container, context) {
              mountContext = context;
              container.textContent = `Mounted ${view}`;
              return {};
            },
          };
        },
      });
      await appController.start();
      assertEqual(mountedView, "overview");
      assertTrue(loadedStyles.includes("/static/css/views-a.css"));
      assertEqual(mountContext.projectId, "proj-a");
      assertEqual(mountContext.view, "overview");
      assertEqual(mountContext.route.hash, "#/projects/proj-a/overview");
      assertEqual(typeof mountContext.api.apiGet, "function");
      assertEqual(typeof mountContext.navigate, "function");
      assertEqual(typeof mountContext.applyRefreshUpdate, "function");
      assertEqual(typeof mountContext.setConnectionState, "function");
      assertEqual(typeof mountContext.refreshProjects, "function");
      const viewRoot = doc.getElementById("view-root");
      assertIncludes(viewRoot.textContent, "Mounted overview");
      const tabs = collectByTag(doc.getElementById("project-tabs"), "a");
      assertEqual(tabs.length, 8);
      const activeTab = tabs.find((tab) => tab.getAttribute("aria-current") === "page");
      assertEqual(activeTab.getAttribute("data-view"), "overview");
      appController.stop();
    },
  },
  {
    name: "app: empty project list and API failure render accessible empty/error states",
    async fn() {
      let doc = createFakeDocument();
      let win = createFakeWindow("#/projects");
      let projectsFetch = makeProjectsFetch([]);
      let appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl: projectsFetch.fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => ({ mount() {} }),
      });
      await appController.start();
      let viewRoot = doc.getElementById("view-root");
      let panel = viewRoot.childNodes.find((node) => node.nodeType === 1);
      assertEqual(panel.getAttribute("data-state"), "empty");
      assertIncludes(viewRoot.textContent, "No projects yet");
      assertIncludes(viewRoot.textContent, "No orchestration projects found");
      const switcherList = doc.getElementById("project-switcher-list");
      assertIncludes(switcherList.textContent, "No orchestration projects");
      appController.stop();

      doc = createFakeDocument();
      win = createFakeWindow("#/projects/proj-a/overview");
      projectsFetch = makeProjectsFetch([], { fail: true });
      appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl: projectsFetch.fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async () => ({ mount() {} }),
      });
      await appController.start();
      viewRoot = doc.getElementById("view-root");
      panel = viewRoot.childNodes.find((node) => node.nodeType === 1);
      assertEqual(panel.getAttribute("data-state"), "error");
      assertIncludes(viewRoot.textContent, "Unable to load projects");
      assertFalse(viewRoot.textContent.includes("CANARY"));
      assertFalse(viewRoot.textContent.includes("/home/secret"));
      assertFalse(viewRoot.textContent.includes("ses_CANARY"));
      assertTrue(collectByTag(viewRoot, "a").some((link) => link.getAttribute("href") === "#/projects"));
      appController.stop();
    },
  },
  {
    name: "router: ignores non-route skip-link and Markdown fragment hashes without replacing route",
    async fn() {
      assertEqual(typeof routerModule.isRouteHash, "function");
      for (const routeHash of ["", "#", "#/", "#/projects", "#/"] ) {
        assertTrue(routerModule.isRouteHash(routeHash), `expected route hash: ${routeHash}`);
      }
      for (const fragmentHash of ["#main-content", "#section-note", "#fragment", "not-a-hash"]) {
        assertFalse(routerModule.isRouteHash(fragmentHash), `expected non-route hash: ${fragmentHash}`);
      }

      const win = createFakeWindow("#/projects/proj-a/activity");
      const router = routerModule.createHashRouter({ window: win });
      const seen = [];
      router.subscribe((route, meta) => seen.push({ hash: route.hash, ok: route.ok, source: meta.source }));
      router.start();
      assertEqual(seen.length, 1);
      assertEqual(router.getCurrent().view, "activity");

      win.location.hash = "#main-content";
      win.dispatch("hashchange");
      assertEqual(seen.length, 1, "skip-link hash must not emit a route change");
      assertEqual(router.getCurrent().ok, true);
      assertEqual(router.getCurrent().kind, "project");
      assertEqual(router.getCurrent().view, "activity");
      assertFalse(Boolean(router.getCurrent().error));
      assertEqual(router.handleHashChange("#fragment"), false);
      assertEqual(router.getCurrent().view, "activity");
      assertEqual(router.parseCurrent().view, "activity");
      assertEqual(router.parseCurrent().ok, true);

      win.location.hash = "#/projects/proj-a/documents";
      win.dispatch("hashchange");
      assertEqual(seen.length, 2);
      assertEqual(router.getCurrent().view, "documents");

      // A route started on a non-route fragment falls back to projects (never unknown_route).
      const fragmentWin = createFakeWindow("#main-content");
      const fragmentRouter = routerModule.createHashRouter({ window: fragmentWin });
      const fragmentSeen = [];
      fragmentRouter.subscribe((route) => fragmentSeen.push(route));
      const started = fragmentRouter.start();
      assertEqual(started.ok, true);
      assertEqual(started.kind, "projects");
      assertEqual(fragmentWin.location.hash, "#main-content");
      assertEqual(fragmentSeen.length, 1);
      fragmentRouter.stop();
      router.stop();
    },
  },
  {
    name: "shell: skip link focuses #main-content and Markdown fragment clicks stay in-document without unknown_route",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/documents");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      let context = null;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => ({
          mount(container, ctx) {
            context = ctx;
            container.textContent = `Mounted ${view}`;
            return {};
          },
        }),
      });
      await appController.start();
      assertEqual(context.view, "documents");
      const beforeHash = win.location.hash;
      const viewRoot = doc.getElementById("view-root");
      assertIncludes(viewRoot.textContent, "Mounted documents");

      // Skip-link activation focuses main without route replacement.
      const mainContent = doc.getElementById("main-content");
      const skipLink = doc.createElement("a");
      skipLink.setAttribute("href", "#main-content");
      skipLink.setAttribute("class", "skip-link");
      let skipPrevented = false;
      doc.dispatch("click", {
        target: skipLink,
        preventDefault() {
          skipPrevented = true;
        },
      });
      assertTrue(skipPrevented);
      assertEqual(doc.activeElement, mainContent);
      assertTrue(mainContent._scrolledIntoView >= 1);
      assertEqual(win.location.hash, beforeHash);
      assertEqual(appController.getState().context.view, "documents");
      assertEqual(appController.getState().route.view, "documents");
      assertFalse(viewRoot.textContent.includes("Unknown route"));
      assertFalse(Boolean(appController.getState().route.error));

      // Explicit hashchange for skip-link fragment is ignored as well.
      win.location.hash = "#main-content";
      win.dispatch("hashchange");
      await settleMicrotasks();
      assertEqual(appController.getState().route.view, "documents");
      assertEqual(appController.getState().context.view, "documents");
      assertEqual(appController.getState().currentView, "documents");
      assertFalse(viewRoot.textContent.includes("Unknown route"));

      // Markdown in-document fragment link click focuses/scrolls target and preserves view.
      const fragmentTarget = doc.register("section-note", "section");
      const fragmentLink = doc.createElement("a");
      fragmentLink.setAttribute("href", "#section-note");
      let fragmentPrevented = false;
      doc.dispatch("click", {
        target: fragmentLink,
        preventDefault() {
          fragmentPrevented = true;
        },
      });
      assertTrue(fragmentPrevented);
      assertEqual(doc.activeElement, fragmentTarget);
      assertTrue(fragmentTarget._scrolledIntoView >= 1);
      assertEqual(appController.getState().context.view, "documents");
      assertEqual(appController.getState().route.view, "documents");
      assertEqual(appController.getState().route.ok, true);
      assertEqual(win.location.hash, "#main-content", "fragment click must not change the route hash");

      win.location.hash = "#section-note";
      win.dispatch("hashchange");
      await settleMicrotasks();
      assertEqual(appController.getState().route.view, "documents");
      assertFalse(viewRoot.textContent.includes("Unknown route"));
      assertFalse(doc.getElementById("breadcrumb").textContent.includes("Unknown route"));
      appController.stop();
      assertEqual(doc.listenerCount("click"), 0);
    },
  },
  {
    name: "app: non-Activity views never show false disconnected warnings and Activity -> Documents updates header/banner truthfully",
    async fn() {
      // Non-Activity project view with healthy API stays idle and warning-free.
      const overviewDoc = createFakeDocument();
      const overviewWin = createFakeWindow("#/projects/proj-a/overview");
      const overviewFetch = makeProjectsFetch([projectEntry("proj-a")]);
      const overviewApp = app.createShellApp({
        document: overviewDoc,
        window: overviewWin,
        fetchImpl: overviewFetch.fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => ({
          mount(container) {
            container.textContent = `Healthy ${view}`;
            return {};
          },
        }),
      });
      await overviewApp.start();
      assertEqual(overviewDoc.getElementById("connection-status").getAttribute("data-connection"), "idle");
      assertEqual(overviewDoc.getElementById("connection-text").textContent, "Live updates idle");
      assertEqual(overviewDoc.getElementById("connection-banner").hidden, true);
      assertEqual(overviewDoc.getElementById("connection-banner-text").textContent, "");
      assertFalse(overviewDoc.getElementById("view-root").textContent.includes("stale"));
      assertFalse(overviewDoc.getElementById("view-root").textContent.includes("disconnected"));
      overviewApp.stop();

      // Navigation Activity -> Documents clears stale connected via activity unmount.
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/activity");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      let unmounts = 0;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => ({
          mount(container, ctx) {
            if (view === "activity") {
              ctx.setConnectionState("connected");
              return {
                unmount() {
                  unmounts += 1;
                  ctx.setConnectionState("idle");
                },
              };
            }
            container.textContent = "Documents view with healthy API";
            return {};
          },
        }),
      });
      await appController.start();
      assertEqual(doc.getElementById("connection-status").getAttribute("data-connection"), "connected");
      assertEqual(doc.getElementById("connection-banner").hidden, true);
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/documents"));
      assertEqual(unmounts, 1);
      assertEqual(appController.getState().context.view, "documents");
      assertEqual(appController.getState().currentView, "documents");
      assertEqual(doc.getElementById("connection-status").getAttribute("data-connection"), "idle");
      assertEqual(doc.getElementById("connection-text").textContent, "Live updates idle");
      assertEqual(doc.getElementById("connection-banner").hidden, true);
      assertFalse(doc.getElementById("view-root").textContent.includes("stale"));
      assertFalse(doc.getElementById("view-root").textContent.includes("disconnected"));
      assertEqual(findByAttr(doc.body, "data-role", "activity-connection-banner").length, 0);
      appController.stop();
    },
  },
  {
    name: "app: shell exposes apiGetEnvelope with revisions and persists current revision across refresh/remount",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/documents");
      const calls = [];
      const fetchImpl = async (url) => {
        calls.push(url);
        if (url === "/api/projects") {
          const data = {
            projects: [projectEntry("proj-a")],
            count: 1,
            empty: false,
            empty_message: null,
          };
          return jsonResponse(envelope(data, null));
        }
        if (url === "/api/projects/proj-a/documents/IDEA.md") {
          return jsonResponse(envelope({
            project_id: "proj-a",
            doc_id: "IDEA.md",
            content: "# Idea\n\nBody",
            content_type: "text/markdown; charset=utf-8",
            size_bytes: 12,
            sha256: "d".repeat(64),
            derived: true,
            authoritative: false,
          }, REV_A));
        }
        return jsonResponse({
          ok: false,
          data: null,
          error: { code: "not_found", message: "not found" },
          generated_at: GENERATED,
          revision: null,
        }, 404);
      };
      const contexts = [];
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => ({
          mount(container, ctx) {
            contexts.push(ctx);
            container.textContent = `Context ${view}`;
            return {};
          },
        }),
      });
      await appController.start();
      const ctx = contexts[0];
      assertEqual(typeof ctx.apiGetEnvelope, "function");
      assertEqual(typeof ctx.apiGet, "function");
      assertEqual(typeof ctx.getRevision, "function");
      assertEqual(ctx.revision, null);
      const env = await ctx.apiGetEnvelope("/api/projects/proj-a/documents/IDEA.md");
      assertEqual(env.ok, true);
      assertEqual(env.status, 200);
      assertEqual(env.revision, REV_A);
      assertEqual(env.data.doc_id, "IDEA.md");
      assertEqual(ctx.revision, REV_A);
      assertEqual(appController.getState().revision, REV_A);

      // apiGet (data-only) also records the envelope revision.
      const data = await ctx.apiGet("/api/projects/proj-a/documents/IDEA.md");
      assertEqual(data.doc_id, "IDEA.md");
      assertEqual(ctx.revision, REV_A);

      // Refresh updates revision and persists in view state.
      const stateChanged = await appController.handleStateChanged({
        project_id: "proj-a",
        revision: REV_B,
        changed_domains: ["documents"],
      });
      assertTrue(stateChanged.applied);
      assertEqual(ctx.revision, REV_B);
      assertEqual(appController.getState().revision, REV_B);
      assertEqual(appController.stateStore.getViewState("documents", "proj-a").revision, REV_B);

      // Remount/refresh preserves the current revision in the new view context.
      await appController.renderRoute(routes.parseHashRoute("#/projects/proj-a/documents"));
      assertTrue(contexts.length >= 2);
      assertEqual(contexts[contexts.length - 1].revision, REV_B);
      appController.stop();
    },
  },
  {
    name: "app: projects overview first mount reuses shell-loaded projectsData with exactly one GET /api/projects, explicit refresh refetches",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects");
      const calls = [];
      const fetchImpl = async (url) => {
        calls.push(url);
        if (url !== "/api/projects") {
          return jsonResponse({
            ok: false,
            data: null,
            error: { code: "not_found", message: "not found" },
            generated_at: GENERATED,
            revision: null,
          }, 404);
        }
        const callNumber = calls.length;
        const projects = callNumber === 1
          ? [projectEntry("proj-a")]
          : [projectEntry("proj-a"), projectEntry("proj-b")];
        const revision = callNumber === 1 ? REV_A : REV_B;
        return jsonResponse(envelope({
          projects,
          count: projects.length,
          empty: false,
          empty_message: null,
        }, revision));
      };
      let mountContext = null;
      let handleRefresh = null;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        importView: async (view) => ({
          async mount(container, ctx) {
            mountContext = ctx;
            // Consumes the shell contract (like T-052 projects.mjs) and also
            // simulates the legacy first-mount apiGet call: the shell must
            // reuse cached projectsData with no duplicate GET /api/projects.
            const data = await ctx.apiGet("/api/projects");
            container.textContent = `Overview ${ctx.projectsData.projects.length}/${data.projects.length} projects rev ${ctx.revision}`;
            return {
              refresh() {
                handleRefresh = ctx.refreshProjects;
                return ctx.refreshProjects();
              },
            };
          },
        }),
      });
      await appController.start();
      assertEqual(calls.filter((url) => url === "/api/projects").length, 1);
      assertTrue(Boolean(mountContext));
      assertEqual(mountContext.projectsData.projects.length, 1);
      assertEqual(mountContext.projects.length, 1);
      assertEqual(mountContext.projectsRevision, REV_A);
      assertEqual(mountContext.revision, REV_A);
      assertEqual(mountContext.projectsEnvelope.ok, true);
      assertEqual(mountContext.projectsLoaded, true);
      assertIncludes(doc.getElementById("view-root").textContent, "Overview 1/1 projects");

      const refreshed = await appController.refreshProjects();
      assertEqual(refreshed.ok, true);
      assertEqual(refreshed.revision, REV_B);
      assertEqual(calls.filter((url) => url === "/api/projects").length, 2);
      assertEqual(mountContext.projectsData.projects.length, 2);
      assertEqual(mountContext.projects.length, 2);
      assertEqual(mountContext.projectsRevision, REV_B);
      assertEqual(mountContext.revision, REV_B);
      assertTrue(mountContext.projectsEnvelope.ok);
      assertEqual(typeof mountContext.refreshProjects, "function");
      assertEqual(typeof mountContext.apiGetEnvelope, "function");
      appController.stop();
    },
  },
  {
    name: "app: shell live region coalesces/throttles announcements, suppresses initial load and announces connection changes once",
    async fn() {
      const doc = createFakeDocument();
      const win = createFakeWindow("#/projects/proj-a/documents");
      const { fetchImpl } = makeProjectsFetch([projectEntry("proj-a")]);
      const clock = createFakeTimers();
      let context = null;
      let suppressedResult = null;
      const appController = app.createShellApp({
        document: doc,
        window: win,
        fetchImpl,
        loadStylesheet: async () => ({}),
        timers: clock.timers,
        announcementOptions: {
          minIntervalMs: 100,
          now: () => clock.now(),
        },
        importView: async (view) => ({
          mount(container, ctx) {
            context = ctx;
            suppressedResult = ctx.announce("Suppressed initial mount notice", { kind: "info" });
            container.textContent = `Mounted ${view}`;
            return {};
          },
        }),
      });
      await appController.start();
      const live = doc.getElementById("shell-live-region");
      assertEqual(live.getAttribute("role"), "status");
      assertEqual(live.getAttribute("aria-live"), "polite");
      assertEqual(live.getAttribute("aria-atomic"), "true");
      assertIncludes(live.getAttribute("class"), "visually-hidden");
      assertEqual(suppressedResult, false);
      assertEqual(live.textContent, "");
      const initialSnapshot = appController.getAnnouncementSnapshot();
      assertEqual(initialSnapshot.initialLoad, false);
      assertTrue(initialSnapshot.suppressedInitial >= 1);

      // context.announce coalesces same-key messages into one drain.
      assertEqual(context.announce("First notice", { kind: "info", coalesceKey: "notice" }), true);
      assertEqual(context.announce("Second notice", { kind: "info", coalesceKey: "notice" }), true);
      await settleMicrotasks();
      assertEqual(live.textContent, "Second notice");
      assertTrue(appController.getAnnouncementSnapshot().coalesced >= 1);
      assertEqual(appController.getAnnouncementSnapshot().dropped, 0);

      // Throttled delivery waits for the throttle timer and then drains without drops.
      assertEqual(context.announce("Throttled notice", { kind: "info" }), true);
      await settleMicrotasks();
      assertEqual(live.textContent, "Second notice");
      assertTrue(clock.pendingCount() >= 1);
      clock.advance(100);
      await settleMicrotasks();
      assertEqual(live.textContent, "Throttled notice");
      assertEqual(clock.pendingCount(), 0);

      // handleStateChanged refresh announcements coalesce into one live-region message.
      clock.advance(100);
      const p1 = appController.handleStateChanged({
        project_id: "proj-a",
        revision: REV_A,
        changed_domains: ["tasks"],
      });
      const p2 = appController.handleStateChanged({
        project_id: "proj-a",
        revision: REV_B,
        changed_domains: ["history"],
      });
      const [r1, r2] = await Promise.all([p1, p2]);
      assertTrue(r1.applied);
      assertTrue(r2.applied);
      await settleMicrotasks();
      assertIncludes(live.textContent, "2 refreshes");
      assertIncludes(live.textContent, "tasks");
      assertIncludes(live.textContent, "history");
      assertEqual(appController.getAnnouncementSnapshot().dropped, 0);

      // Connection changes announce once each; duplicates do not re-enqueue.
      clock.advance(100);
      appController.setConnectionState("connected");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live updates connected.");
      const afterConnected = appController.getAnnouncementSnapshot();
      appController.setConnectionState("connected");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live updates connected.");
      assertEqual(appController.getAnnouncementSnapshot().queueLength, afterConnected.queueLength);

      clock.advance(100);
      appController.setConnectionState("reconnecting");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live updates reconnecting.");
      appController.setConnectionState("reconnecting");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live updates reconnecting.");

      clock.advance(100);
      appController.setConnectionState("polling");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live stream unavailable; polling for updates automatically.");
      appController.setConnectionState("polling");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live stream unavailable; polling for updates automatically.");

      clock.advance(100);
      appController.setConnectionState("disconnected");
      await settleMicrotasks();
      assertEqual(live.textContent, "Live updates disconnected.");
      assertEqual(appController.getAnnouncementSnapshot().dropped, 0);
      appController.stop();
    },
  },
];
