/**
 * Dashboard shell application.
 *
 * Initializes the hash router, per-view state store, read-only API client and
 * dynamic view modules (`views/<name>.mjs`). Shell chrome is rendered with
 * safe DOM helpers only (textContent/text nodes; no markup sinks, inline
 * scripts/styles/event handlers or external resources). Dynamic view CSS is
 * loaded through `styles.mjs` without editing index.html.
 *
 * The shell owns:
 *   - persistent read-only/localhost mode indicators and connection state;
 *   - project switcher (keyboard-operable links, 20-project scale) and
 *     project-scoped tabs/breadcrumb with aria-current;
 *   - accessible loading/empty/error/unavailable/unknown-project states with
 *     recovery links (never mutation controls);
 *   - shared status legend covering all nine freshness states, task/wave/gate
 *     statuses, derived/lightweight/degraded/verified and connection states;
 *   - graceful dynamic view mounting with an accessible unavailable placeholder
 *     when a view module is absent (e.g. Phase 3 workflow before W6);
 *   - preserving project/view selection, filters, selection and focus across
 *     SSE refresh updates without navigating or stealing focus.
 */
import * as apiCore from "./api.mjs";
import * as stateCore from "./state.mjs";
import * as domCore from "./dom.mjs";
import * as formatCore from "./format.mjs";
import * as stylesCore from "./styles.mjs";
import * as routesCore from "./routes.mjs";
import { createHashRouter } from "./router.mjs";

export const VIEW_MODULE_NAMES = Object.freeze({
  projects: "projects",
  overview: "project",
  health: "health",
  "model-lock": "model-lock",
  agents: "agents",
  delegations: "delegations",
  activity: "activity",
  documents: "documents",
  workflow: "workflow",
});

export const VIEW_STYLESHEETS = Object.freeze({
  projects: Object.freeze(["/static/css/views-a.css"]),
  overview: Object.freeze(["/static/css/views-a.css"]),
  health: Object.freeze(["/static/css/views-a.css"]),
  "model-lock": Object.freeze(["/static/css/views-b.css"]),
  agents: Object.freeze(["/static/css/views-b.css"]),
  delegations: Object.freeze(["/static/css/views-b.css"]),
  activity: Object.freeze(["/static/css/views-c.css"]),
  documents: Object.freeze(["/static/css/views-c.css"]),
  workflow: Object.freeze(["/static/css/workflow.css"]),
});

export const STATUS_LEGEND_GROUPS = Object.freeze([
  Object.freeze({ id: "freshness", label: "Freshness states (evidence-age based, not live liveness)" }),
  Object.freeze({ id: "task", label: "Task and wave statuses" }),
  Object.freeze({ id: "gate", label: "Review gate states" }),
  Object.freeze({ id: "context", label: "Context and data states" }),
  Object.freeze({ id: "connection", label: "Live connection states" }),
]);

const FRESHNESS_LEGEND = formatCore.FRESHNESS_STATES.map((stateName) => {
  const meta = formatCore.FRESHNESS_META[stateName];
  return Object.freeze({
    group: "freshness",
    key: stateName,
    label: meta.label,
    icon: meta.icon,
    tone: meta.tone,
    description: meta.description,
  });
});

const TASK_STATUS_LEGEND = [
  Object.freeze({ group: "task", key: "PENDING", label: "Pending", icon: "◷", tone: "waiting", description: "Task or wave has not started." }),
  Object.freeze({ group: "task", key: "IN_PROGRESS", label: "In progress", icon: "◐", tone: "active", description: "Task or wave is currently executing." }),
  Object.freeze({ group: "task", key: "COMPLETED", label: "Completed", icon: "✓", tone: "completed", description: "Task completed." }),
  Object.freeze({ group: "task", key: "FAILED", label: "Failed", icon: "✕", tone: "failed", description: "Task failed." }),
  Object.freeze({ group: "task", key: "BLOCKED", label: "Blocked", icon: "■", tone: "blocked", description: "Task or wave is blocked." }),
  Object.freeze({ group: "task", key: "ACCEPTED", label: "Accepted", icon: "✔", tone: "completed", description: "Wave accepted." }),
];

const GATE_LEGEND = ["PASS", "FAIL", "PENDING", "MISSING"].map((status) => {
  const meta = formatCore.GATE_STATUS_META[status];
  return Object.freeze({
    group: "gate",
    key: status,
    label: meta.label,
    icon: meta.icon,
    tone: meta.tone,
    description: meta.description,
  });
});

const CONTEXT_LEGEND = [
  Object.freeze({ group: "context", key: "derived", label: "Derived view", icon: "◇", tone: "derived", description: formatCore.DERIVED_AUTHORITY_LIMITATION }),
  Object.freeze({ group: "context", key: "lightweight", label: "Lightweight overview", icon: "◌", tone: "lightweight", description: formatCore.LIGHTWEIGHT_LIMITATION }),
  Object.freeze({ group: "context", key: "degraded", label: "Degraded", icon: "⚠", tone: "degraded", description: "Degraded or partially unavailable data is labeled explicitly; canonical state and orchctl validation remain authoritative." }),
  Object.freeze({ group: "context", key: "verified", label: "Verified (dispatch-level)", icon: "✓", tone: "verified", description: formatCore.VERIFIED_LIMITATION }),
];

const CONNECTION_LEGEND = [
  Object.freeze({ group: "connection", key: "idle", label: "Live updates idle", icon: "○", tone: "idle", description: "Live updates are not subscribed on this view; open Activity for live updates." }),
  Object.freeze({ group: "connection", key: "connected", label: "Live updates connected", icon: "⇄", tone: "connected", description: stateCore.CONNECTION_MESSAGES.connected }),
  Object.freeze({ group: "connection", key: "polling", label: "Live updates via polling", icon: "↻", tone: "waiting", description: "Live stream unavailable; polling for updates automatically." }),
  Object.freeze({ group: "connection", key: "reconnecting", label: "Live updates reconnecting", icon: "↻", tone: "reconnecting", description: stateCore.CONNECTION_MESSAGES.reconnecting }),
  Object.freeze({ group: "connection", key: "disconnected", label: "Live updates disconnected", icon: "⊘", tone: "disconnected", description: stateCore.CONNECTION_MESSAGES.disconnected }),
];

export const STATUS_LEGEND = Object.freeze([
  ...FRESHNESS_LEGEND,
  ...TASK_STATUS_LEGEND,
  ...GATE_LEGEND,
  ...CONTEXT_LEGEND,
  ...CONNECTION_LEGEND,
]);

export const CONNECTION_PRESENTATION = Object.freeze({
  idle: Object.freeze({
    state: "idle",
    label: "Live updates idle",
    icon: "○",
    tone: "idle",
    banner: "",
  }),
  connected: Object.freeze({
    state: "connected",
    label: "Live updates connected",
    icon: "⇄",
    tone: "connected",
    banner: "",
  }),
  polling: Object.freeze({
    state: "polling",
    label: "Live updates via polling",
    icon: "↻",
    tone: "waiting",
    banner: "Live stream unavailable; polling for updates automatically.",
  }),
  reconnecting: Object.freeze({
    state: "reconnecting",
    label: "Live updates reconnecting",
    icon: "↻",
    tone: "reconnecting",
    banner: "Live updates are reconnecting. Displayed data may be stale until the connection is restored.",
  }),
  disconnected: Object.freeze({
    state: "disconnected",
    label: "Live updates disconnected",
    icon: "⊘",
    tone: "disconnected",
    banner: "Live updates are disconnected. Displayed data may be stale. Reconnect to the local dashboard server to resume updates.",
  }),
});

const EXTRA_CONNECTION_MESSAGES = Object.freeze({
  idle: "Live updates idle.",
  polling: "Live stream unavailable; polling for updates automatically.",
});

export function getStatusLegendEntry(key, group = null) {
  const normalized = typeof key === "string" ? key : "";
  return STATUS_LEGEND.find((entry) => entry.key === normalized && (!group || entry.group === group)) || null;
}

export function getConnectionPresentation(state) {
  const normalized = typeof state === "string" ? state.trim().toLowerCase() : "";
  if (Object.prototype.hasOwnProperty.call(CONNECTION_PRESENTATION, normalized)) {
    return { ...CONNECTION_PRESENTATION[normalized] };
  }
  // Unknown/absent live-stream state is neutral idle, never a false
  // disconnected/stale warning.
  return { ...CONNECTION_PRESENTATION.idle };
}

export function resolveViewModuleName(view) {
  if (typeof view !== "string") {
    return null;
  }
  if (Object.prototype.hasOwnProperty.call(VIEW_MODULE_NAMES, view)) {
    return VIEW_MODULE_NAMES[view];
  }
  return null;
}

export function resolveViewStylesheets(view) {
  if (typeof view !== "string" || !Object.prototype.hasOwnProperty.call(VIEW_STYLESHEETS, view)) {
    return [];
  }
  return VIEW_STYLESHEETS[view].filter((href) => stylesCore.isSafeStylesheetPath(href));
}

function getDocument(doc) {
  return doc || (typeof globalThis !== "undefined" ? globalThis.document : null);
}

function getById(doc, id) {
  if (!doc) {
    return null;
  }
  if (typeof doc.getElementById === "function") {
    const found = doc.getElementById(id);
    if (found) {
      return found;
    }
  }
  if (typeof doc.querySelector === "function") {
    try {
      return doc.querySelector(`#${id}`);
    } catch {
      return null;
    }
  }
  return null;
}

function createLink(doc, { href, text, className = "link", attrs = {}, children = null }) {
  if (!domCore.isSafeUrlAttributeValue("href", href)) {
    return null;
  }
  const options = { className, attrs: { href, ...attrs } };
  if (children) {
    options.children = children;
  } else {
    options.text = text;
  }
  return domCore.createElement("a", options, doc);
}

function setHidden(el, hidden) {
  if (!el) {
    return;
  }
  const value = Boolean(hidden);
  if ("hidden" in el) {
    try {
      el.hidden = value;
    } catch {
      // Fall back to attribute handling below.
    }
  }
  if (value) {
    if (typeof el.setAttribute === "function") {
      el.setAttribute("hidden", "");
    }
  } else if (typeof el.removeAttribute === "function") {
    el.removeAttribute("hidden");
  }
}

function setAttr(el, name, value) {
  if (!el) {
    return;
  }
  try {
    domCore.setAttributeSafe(el, name, value);
  } catch {
    // Ignore unsafe/unsupported attribute updates on optional shell elements.
  }
}

function replaceChildrenOf(el, children, doc) {
  if (!el) {
    return;
  }
  domCore.clearElement(el);
  domCore.appendChildren(el, children, doc);
}

function findFocusKey(nodes, key) {
  if (!key) {
    return null;
  }
  const list = Array.isArray(nodes) ? nodes : [nodes];
  for (const node of list) {
    if (!node) {
      continue;
    }
    if (typeof node.getAttribute === "function" && node.getAttribute("data-focus-key") === key) {
      return node;
    }
    if (node.childNodes && node.childNodes.length > 0) {
      const found = findFocusKey(Array.from(node.childNodes), key);
      if (found) {
        return found;
      }
    }
  }
  return null;
}

function sanitizeError(error) {
  const rawCode = error && typeof error === "object" && typeof error.code === "string"
    ? error.code
    : "error";
  const code = /^[a-z][a-z0-9_-]{0,63}$/.test(rawCode) ? rawCode : "error";
  const message = apiCore.sanitizeErrorMessage(
    error instanceof Error ? error.message : (error && typeof error === "object" && typeof error.message === "string" ? error.message : String(error ?? "Unknown error.")),
  );
  return { code, message };
}

function isUnavailableImportError(error) {
  const message = error instanceof Error ? error.message : String(error ?? "");
  return /Failed to fetch dynamically imported module|Cannot find module|ERR_MODULE_NOT_FOUND|Module not found|404|not found|does not provide an export/i.test(message);
}

function unavailableMessage(viewName, label) {
  if (viewName === "workflow") {
    return "The Phase 3 Workflow view is not available in this build yet. The route is recognized; install the workflow view module to enable it.";
  }
  return `The ${label} view is not available in this build yet. Use the project navigation to open an available view.`;
}

function recoveryLinksForRoute(route) {
  if (route && route.ok && route.kind === "project" && routesCore.isValidProjectId(route.projectId)) {
    return [
      { label: "Back to projects", href: "#/projects" },
      { label: "Project overview", href: routesCore.projectViewHref(route.projectId, "overview") },
    ];
  }
  return [{ label: "Back to projects", href: "#/projects" }];
}

function resolveMountFunction(mod) {
  if (!mod) {
    return null;
  }
  if (typeof mod.mount === "function") {
    return mod.mount.bind(mod);
  }
  if (typeof mod.render === "function") {
    return mod.render.bind(mod);
  }
  if (typeof mod.default === "function") {
    return mod.default;
  }
  if (mod.default && typeof mod.default.mount === "function") {
    return mod.default.mount.bind(mod.default);
  }
  if (mod.default && typeof mod.default.render === "function") {
    return mod.default.render.bind(mod.default);
  }
  return null;
}

function normalizeViewHandle(result, mod) {
  let handle;
  if (typeof result === "function") {
    handle = { unmount: result };
  } else if (result && typeof result === "object") {
    handle = { ...result };
  } else {
    handle = {};
  }
  if (typeof handle.unmount !== "function" && typeof handle.destroy !== "function") {
    if (mod && typeof mod.unmount === "function") {
      handle.unmount = mod.unmount.bind(mod);
    } else if (mod && mod.default && typeof mod.default.unmount === "function") {
      handle.unmount = mod.default.unmount.bind(mod.default);
    }
  }
  return handle;
}

function defaultImportView(view) {
  const moduleName = resolveViewModuleName(view);
  if (!moduleName) {
    return Promise.reject(new Error("Unknown view module."));
  }
  return import(`./views/${moduleName}.mjs`);
}

/**
 * Render the shared status legend component (groups -> entries with
 * text + icon + tone class). Safe DOM only.
 *
 * @param {Document} doc
 */
export function renderStatusLegend(doc) {
  const documentRef = getDocument(doc);
  const root = domCore.createElement("div", {
    className: "status-legend",
    attrs: { "data-role": "status-legend" },
  }, documentRef);
  for (const group of STATUS_LEGEND_GROUPS) {
    const entries = STATUS_LEGEND.filter((entry) => entry.group === group.id);
    if (entries.length === 0) {
      continue;
    }
    const groupEl = domCore.createElement("div", {
      className: "legend-group",
      attrs: { "data-legend-group": group.id },
    }, documentRef);
    const heading = domCore.createElement("h3", {
      className: "legend-heading",
      text: group.label,
    }, documentRef);
    const list = domCore.createElement("ul", { className: "legend-items" }, documentRef);
    for (const entry of entries) {
      const item = domCore.createElement("li", {
        className: `legend-item tone-${entry.tone}`,
        attrs: {
          "data-tone": entry.tone,
          "data-legend-key": entry.key,
          "data-legend-group": entry.group,
        },
      }, documentRef);
      const icon = domCore.createElement("span", {
        className: "legend-icon",
        attrs: { "aria-hidden": "true" },
        text: entry.icon,
      }, documentRef);
      const label = domCore.createElement("span", {
        className: "legend-label",
        text: entry.label,
      }, documentRef);
      const description = domCore.createElement("span", {
        className: "legend-desc",
        text: entry.description,
      }, documentRef);
      domCore.appendChildren(item, [icon, " ", label, " — ", description], documentRef);
      domCore.appendChildren(list, [item], documentRef);
    }
    domCore.appendChildren(groupEl, [heading, list], documentRef);
    domCore.appendChildren(root, [groupEl], documentRef);
  }
  return root;
}

/**
 * Render a status badge with text, icon and tone class plus an aria-label.
 */
export function renderStatusBadge(doc, options = {}) {
  const documentRef = getDocument(doc);
  const entry = options.entry || getStatusLegendEntry(options.key, options.group);
  const key = options.key || (entry && entry.key) || "UNKNOWN";
  const label = options.label || (entry && entry.label) || String(key);
  const icon = options.icon || (entry && entry.icon) || "?";
  const tone = options.tone || (entry && entry.tone) || "unknown";
  const description = options.description || (entry && entry.description) || "";
  const ariaLabel = description ? `${label}: ${description}` : label;
  const badge = domCore.createElement("span", {
    className: `status-badge tone-${tone}`,
    attrs: {
      "data-status": key,
      "data-tone": tone,
      role: "img",
      "aria-label": ariaLabel,
    },
  }, documentRef);
  const iconSpan = domCore.createElement("span", {
    className: "status-icon",
    attrs: { "aria-hidden": "true" },
    text: icon,
  }, documentRef);
  const labelSpan = domCore.createElement("span", {
    className: "status-label",
    text: label,
  }, documentRef);
  domCore.appendChildren(badge, [iconSpan, " ", labelSpan], documentRef);
  return badge;
}

/**
 * Render a freshness surface with state + reason + last-evidence timestamp and
 * the adjacent ACTIVE-not-liveness limitation.
 */
export function renderFreshnessSurface(doc, freshness, options = {}) {
  const documentRef = getDocument(doc);
  const formatted = formatCore.formatFreshness(freshness, options);
  const container = domCore.createElement("div", {
    className: `freshness-surface tone-${formatted.tone}`,
    attrs: {
      "data-role": "freshness-surface",
      "data-freshness-state": formatted.state,
      "data-tone": formatted.tone,
    },
  }, documentRef);
  const badge = domCore.createElement("span", {
    className: `status-badge tone-${formatted.tone}`,
    attrs: {
      "data-status": formatted.state,
      "data-tone": formatted.tone,
      role: "img",
      "aria-label": formatted.ariaLabel,
    },
  }, documentRef);
  const iconSpan = domCore.createElement("span", {
    className: "status-icon",
    attrs: { "aria-hidden": "true" },
    text: formatted.icon,
  }, documentRef);
  const labelSpan = domCore.createElement("span", {
    className: "status-label",
    text: formatted.label,
  }, documentRef);
  domCore.appendChildren(badge, [iconSpan, " ", labelSpan], documentRef);
  const reason = domCore.createElement("p", {
    className: "freshness-reason",
    text: `Reason: ${formatted.reason}`,
  }, documentRef);
  const evidence = domCore.createElement("p", {
    className: "freshness-evidence",
    text: formatted.evidenceLabel,
  }, documentRef);
  const limitation = domCore.createElement("p", {
    className: "freshness-limitation",
    text: formatted.limitation || formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
  }, documentRef);
  domCore.appendChildren(container, [badge, reason, evidence, limitation], documentRef);
  return container;
}

/**
 * Render project switcher list items as keyboard-operable links. The active
 * project link carries aria-current="page"; degraded projects include a text +
 * icon + color badge.
 */
export function renderProjectSwitcherItems(doc, options = {}) {
  const documentRef = getDocument(doc);
  const projects = Array.isArray(options.projects) ? options.projects : [];
  const activeProjectId = typeof options.activeProjectId === "string" ? options.activeProjectId : null;
  const requestedView = options.activeView || options.currentView;
  const targetView = routesCore.isKnownView(requestedView) ? requestedView : routesCore.DEFAULT_VIEW;
  if (projects.length === 0) {
    return [
      domCore.createElement("li", {
        className: "project-empty",
        attrs: { "data-role": "project-empty" },
        text: "No orchestration projects found.",
      }, documentRef),
    ];
  }
  const items = [];
  for (const project of projects) {
    if (!project || typeof project !== "object") {
      continue;
    }
    const projectId = project.project_id;
    if (!routesCore.isValidProjectId(projectId)) {
      const invalid = domCore.createElement("li", {
        className: "project-item project-invalid",
        attrs: { "data-role": "project-invalid" },
        text: "Unavailable project entry",
      }, documentRef);
      items.push(invalid);
      continue;
    }
    const isActive = projectId === activeProjectId;
    const isDegraded = project.degraded === true;
    const title = formatCore.formatDisplayText(project.title, { fallback: "", maxLength: 120 });
    const attrs = {
      "data-project-id": projectId,
      "data-focus-key": `project:${projectId}`,
    };
    if (isActive) {
      attrs["aria-current"] = "page";
    }
    const link = createLink(documentRef, {
      href: routesCore.projectViewHref(projectId, targetView),
      className: isActive ? "project-link is-current" : "project-link",
      attrs,
    });
    const children = [
      domCore.createElement("span", { className: "project-id", text: projectId }, documentRef),
    ];
    if (title) {
      children.push(domCore.createElement("span", { className: "project-title", text: title }, documentRef));
    }
    if (isDegraded) {
      children.push(renderStatusBadge(documentRef, {
        key: "degraded",
        label: "Degraded",
        icon: "⚠",
        tone: "degraded",
        description: "Project entry is degraded.",
      }));
    }
    domCore.appendChildren(link, children, documentRef);
    const li = domCore.createElement("li", {
      className: "project-item",
      attrs: { "data-project-id": projectId },
    }, documentRef);
    domCore.appendChildren(li, [link], documentRef);
    items.push(li);
  }
  return items;
}

export function renderProjectSwitcher(doc, options = {}) {
  const documentRef = getDocument(doc);
  const nav = domCore.createElement("nav", {
    className: "project-switcher",
    attrs: { "aria-label": "Project switcher", "data-role": "project-switcher" },
  }, documentRef);
  const label = domCore.createElement("p", {
    className: "nav-label",
    attrs: { id: "project-switcher-label" },
    text: "Projects",
  }, documentRef);
  const list = domCore.createElement("ul", {
    className: "project-switcher-list",
    attrs: { "aria-labelledby": "project-switcher-label" },
    children: renderProjectSwitcherItems(documentRef, options),
  }, documentRef);
  domCore.appendChildren(nav, [label, list], documentRef);
  return nav;
}

/**
 * Render project-scoped tabs (all eight views including Phase 3 workflow) with
 * aria-current on the active tab.
 */
export function renderProjectTabs(doc, options = {}) {
  const documentRef = getDocument(doc);
  const list = domCore.createElement("ul", {
    className: "project-tabs-list",
    attrs: { "data-role": "project-tabs-list" },
  }, documentRef);
  const projectId = options.projectId;
  if (!routesCore.isValidProjectId(projectId)) {
    return list;
  }
  const activeView = options.activeView;
  for (const view of routesCore.PROJECT_VIEWS) {
    const isActive = view === activeView;
    const attrs = {
      "data-view": view,
      "data-focus-key": `tab:${view}`,
    };
    if (view === "workflow") {
      attrs["data-phase"] = "phase3";
    }
    if (isActive) {
      attrs["aria-current"] = "page";
    }
    const link = createLink(documentRef, {
      href: routesCore.projectViewHref(projectId, view),
      className: isActive ? "tab-link is-current" : "tab-link",
      attrs,
      text: routesCore.getViewLabel(view),
    });
    const li = domCore.createElement("li", {
      className: "project-tab",
      attrs: { "data-view": view },
    }, documentRef);
    domCore.appendChildren(li, [link], documentRef);
    domCore.appendChildren(list, [li], documentRef);
  }
  return list;
}

/**
 * Render the breadcrumb / back-to-projects list. The current item and active
 * view carry aria-current="page".
 */
export function renderBreadcrumb(doc, route) {
  const documentRef = getDocument(doc);
  const list = domCore.createElement("ol", {
    className: "breadcrumb-list",
    attrs: { "data-role": "breadcrumb-list" },
  }, documentRef);
  const addItem = (children, attrs = {}) => {
    const li = domCore.createElement("li", { className: "breadcrumb-item", attrs }, documentRef);
    domCore.appendChildren(li, children, documentRef);
    domCore.appendChildren(list, [li], documentRef);
  };
  const backLink = createLink(documentRef, {
    href: "#/projects",
    text: "Projects",
    className: "breadcrumb-link back-to-projects",
    attrs: {
      "data-role": "back-to-projects",
      "data-focus-key": "breadcrumb:projects",
    },
  });

  if (route && route.ok && route.kind === "project" && routesCore.isValidProjectId(route.projectId)) {
    addItem([backLink]);
    const projectLink = createLink(documentRef, {
      href: routesCore.projectViewHref(route.projectId, "overview"),
      text: `Project ${route.projectId}`,
      className: "breadcrumb-link",
      attrs: { "data-focus-key": "breadcrumb:project" },
    });
    addItem([projectLink]);
    addItem([routesCore.getViewLabel(route.view)], {
      "aria-current": "page",
      "data-focus-key": "breadcrumb:current",
    });
    return list;
  }
  if (route && route.ok && route.kind === "projects") {
    addItem(["Projects"], {
      "aria-current": "page",
      "data-focus-key": "breadcrumb:current",
    });
    return list;
  }
  addItem([backLink]);
  addItem(["Unknown route"], {
    "aria-current": "page",
    "data-focus-key": "breadcrumb:current",
  });
  return list;
}

/**
 * Render an accessible state panel (loading, empty, error, unavailable,
 * disconnected) with optional recovery links. No mutation controls are ever
 * created.
 */
export function renderStatePanel(doc, options = {}) {
  const documentRef = getDocument(doc);
  const kinds = ["loading", "empty", "error", "unavailable", "disconnected"];
  const kind = kinds.includes(options.kind) ? options.kind : "error";
  const defaultTones = {
    loading: "waiting",
    empty: "idle",
    error: "failed",
    unavailable: "degraded",
    disconnected: "disconnected",
  };
  const tone = options.tone || defaultTones[kind];
  const role = kind === "error" ? "alert" : "status";
  const panel = domCore.createElement("section", {
    className: `state-panel state-${kind} tone-${tone}`,
    attrs: {
      "data-state": kind,
      "data-tone": tone,
      role,
      "aria-live": kind === "error" ? "assertive" : "polite",
    },
  }, documentRef);
  if (options.errorCode) {
    setAttr(panel, "data-error-code", String(options.errorCode));
  }
  const children = [
    domCore.createElement("h2", {
      className: "state-title",
      text: options.title || "Unable to display this view.",
    }, documentRef),
  ];
  if (options.detail) {
    children.push(domCore.createElement("p", {
      className: "state-detail",
      text: options.detail,
    }, documentRef));
  }
  if (Array.isArray(options.recoveryLinks) && options.recoveryLinks.length > 0) {
    const recovery = domCore.createElement("ul", {
      className: "recovery-links",
      attrs: { "aria-label": "Recovery links" },
    }, documentRef);
    for (const link of options.recoveryLinks) {
      if (!link || typeof link.label !== "string" || typeof link.href !== "string") {
        continue;
      }
      const anchor = createLink(documentRef, {
        href: link.href,
        text: link.label,
        className: "recovery-link",
        attrs: { "data-focus-key": `recovery:${link.href}` },
      });
      if (!anchor) {
        continue;
      }
      const li = domCore.createElement("li", {}, documentRef);
      domCore.appendChildren(li, [anchor], documentRef);
      domCore.appendChildren(recovery, [li], documentRef);
    }
    if (recovery.childNodes && recovery.childNodes.length > 0) {
      children.push(recovery);
    }
  }
  if (options.limitation) {
    children.push(domCore.createElement("p", {
      className: "state-limitation",
      text: options.limitation,
    }, documentRef));
  }
  domCore.appendChildren(panel, children, documentRef);
  return panel;
}

function resolveAnchorFromEvent(event) {
  if (!event || typeof event !== "object") {
    return null;
  }
  let node = event.target || null;
  let guard = 0;
  while (node && guard < 32) {
    guard += 1;
    if (node.nodeType === 1 && typeof node.tagName === "string" && node.tagName.toLowerCase() === "a") {
      return node;
    }
    node = node.parentNode || null;
  }
  return null;
}

function fragmentTargetId(href) {
  if (typeof href !== "string" || !href.startsWith("#") || href.length < 2) {
    return null;
  }
  if (href === "#" || href.startsWith("#/")) {
    return null;
  }
  const raw = href.slice(1);
  let id = raw;
  try {
    id = decodeURIComponent(raw);
  } catch {
    id = raw;
  }
  return /^[A-Za-z0-9_.:-]+$/.test(id) ? id : null;
}

/**
 * Handle same-document fragment anchor clicks (skip link and Markdown
 * fragment links) without changing the application route/hash.
 *
 * @returns {boolean} true when the click was handled as an in-document fragment
 */
function handleFragmentAnchorClick(event, doc) {
  if (!event || typeof event !== "object") {
    return false;
  }
  const anchor = resolveAnchorFromEvent(event);
  if (!anchor || typeof anchor.getAttribute !== "function") {
    return false;
  }
  const href = anchor.getAttribute("href");
  if (typeof href !== "string" || !href.startsWith("#") || href === "#" || href.startsWith("#/")) {
    return false;
  }
  if (typeof event.preventDefault === "function") {
    try {
      event.preventDefault();
    } catch {
      // Ignore restricted event objects; routing is still protected by the router.
    }
  }
  const id = fragmentTargetId(href);
  if (!id) {
    return true;
  }
  const target = getById(doc, id);
  if (!target) {
    return true;
  }
  if (typeof target.scrollIntoView === "function") {
    try {
      target.scrollIntoView({ block: "start" });
    } catch {
      // Scrolling is best effort on restricted elements.
    }
  }
  domCore.focusElement(target);
  return true;
}

/**
 * Create the polite shell live-region announcer.
 *
 * Drains the shared announcement queue into a single persistent visually
 * hidden role=status region using textContent only. Announcements are
 * scheduled on a microtask so synchronous bursts coalesce, and throttled
 * drains use `queue.nextDelay()` with injectable timers.
 */
function createShellAnnouncer({ queue, doc, timers }) {
  const setTimer = timers && typeof timers.setTimeout === "function"
    ? (fn, ms) => timers.setTimeout(fn, ms)
    : (typeof globalThis !== "undefined" && typeof globalThis.setTimeout === "function"
      ? (fn, ms) => globalThis.setTimeout(fn, ms)
      : null);
  const clearTimer = timers && typeof timers.clearTimeout === "function"
    ? (id) => timers.clearTimeout(id)
    : (typeof globalThis !== "undefined" && typeof globalThis.clearTimeout === "function"
      ? (id) => globalThis.clearTimeout(id)
      : null);
  let liveRegion = null;
  let lastText = "";
  let timer = null;
  let microtaskPending = false;
  let destroyed = false;
  let lastExtraConnectionState = null;

  function setLiveRegion(element) {
    liveRegion = element || null;
    if (liveRegion && lastText) {
      domCore.setText(liveRegion, lastText);
    }
  }

  function writeText(text) {
    if (text === null || text === undefined) {
      return null;
    }
    lastText = String(text);
    if (liveRegion) {
      domCore.setText(liveRegion, lastText);
    }
    return lastText;
  }

  function clearScheduled() {
    if (timer !== null) {
      if (clearTimer) {
        try {
          clearTimer(timer);
        } catch {
          // Timer cleanup is best effort.
        }
      }
      timer = null;
    }
  }

  function drainAvailable(nowValue) {
    let guard = 0;
    while (queue.nextDelay() === 0 && guard < 16) {
      const text = queue.drain(nowValue);
      if (text === null || text === undefined) {
        break;
      }
      writeText(text);
      guard += 1;
    }
  }

  function scheduleTimer() {
    if (destroyed) {
      return;
    }
    if (timer !== null) {
      clearScheduled();
    }
    const delay = queue.nextDelay();
    if (delay === null || delay <= 0 || !setTimer) {
      return;
    }
    timer = setTimer(() => {
      timer = null;
      if (destroyed) {
        return;
      }
      drainAvailable();
      scheduleTimer();
    }, delay);
    if (timer && typeof timer === "object" && typeof timer.unref === "function") {
      try {
        timer.unref();
      } catch {
        // Optional Node convenience.
      }
    }
  }

  function scheduleDeferred() {
    if (destroyed || microtaskPending) {
      return;
    }
    microtaskPending = true;
    const run = () => {
      microtaskPending = false;
      if (destroyed) {
        return;
      }
      drainAvailable();
      scheduleTimer();
    };
    if (typeof queueMicrotask === "function") {
      queueMicrotask(run);
    } else if (typeof Promise !== "undefined") {
      Promise.resolve().then(run);
    } else {
      run();
    }
  }

  function scheduleImmediate() {
    if (destroyed) {
      return;
    }
    drainAvailable();
    scheduleTimer();
  }

  function announce(message, announceOptions) {
    if (destroyed) {
      return false;
    }
    const result = queue.announce(message, announceOptions);
    scheduleDeferred();
    return result;
  }

  function announceRefresh(update) {
    if (destroyed) {
      return false;
    }
    const result = queue.announceRefresh(update);
    scheduleDeferred();
    return result;
  }

  function announceConnection(state) {
    if (destroyed) {
      return false;
    }
    const normalized = typeof state === "string" ? state.trim().toLowerCase() : "";
    if (!normalized) {
      return false;
    }
    const isKnownNativeState = Object.prototype.hasOwnProperty.call(
      stateCore.CONNECTION_MESSAGES,
      normalized,
    );
    if (isKnownNativeState) {
      lastExtraConnectionState = null;
      const result = queue.announceConnection(normalized);
      if (result === true) {
        scheduleImmediate();
      } else {
        scheduleDeferred();
      }
      return result;
    }
    const message = Object.prototype.hasOwnProperty.call(EXTRA_CONNECTION_MESSAGES, normalized)
      ? EXTRA_CONNECTION_MESSAGES[normalized]
      : null;
    if (!message) {
      return false;
    }
    if (normalized === lastExtraConnectionState) {
      return false;
    }
    lastExtraConnectionState = normalized;
    const result = queue.announce(message, { kind: "connection", coalesceKey: "connection" });
    if (result === true) {
      scheduleImmediate();
    } else {
      scheduleDeferred();
    }
    return result;
  }

  function completeInitialLoad() {
    if (destroyed) {
      return { alreadyReady: true, connectionAnnounced: false };
    }
    const result = queue.completeInitialLoad();
    if (result && result.connectionAnnounced) {
      scheduleImmediate();
    } else {
      scheduleDeferred();
    }
    return result;
  }

  function flush(nowValue) {
    if (destroyed) {
      return null;
    }
    const text = queue.drain(nowValue);
    if (text === null || text === undefined) {
      return null;
    }
    return writeText(text);
  }

  function destroy() {
    destroyed = true;
    clearScheduled();
    liveRegion = null;
  }

  return {
    setLiveRegion,
    announce,
    announceRefresh,
    announceConnection,
    completeInitialLoad,
    flush,
    destroy,
    getLastText: () => lastText,
    getSnapshot: () => ({ ...queue.getSnapshot(), lastText }),
  };
}

/**
 * Create the shell application controller.
 *
 * Options: `document`, `window`, `location`, `history`, `eventTarget`,
 * `initialHash`, `fetchImpl`, `api`, `importView`, `loadStylesheet`,
 * `stateStore`, `announcementOptions`, `timers`.
 *
 * Shell view context contract (v1, consumed by views and T-052):
 *   - `apiGet(path, opts)` - data-only read backed by the shell fetch; also
 *     records envelope revisions.
 *   - `apiGetEnvelope(path, opts)` - full validated envelope
 *     `{ ok, data, error, generated_at, revision, status, etag }` backed by the
 *     shell fetch (envelope data + top-level revision/status).
 *   - `revision` - current canonical sha256 revision for the active project
 *     (or the projects envelope revision for the overview), updated from
 *     envelope responses and refresh updates and persisted across refresh and
 *     view remounts; `getRevision()` returns the live value.
 *   - `projectsData` - latest validated `/api/projects` envelope data (or null
 *     before load), `projects` - latest project entry array,
 *     `projectsEnvelope`/`projectsRevision` - latest validated projects
 *     envelope and revision, `projectsLoaded`, `projectsError`.
 *   - `refreshProjects(options)` - explicit `/api/projects` refetch (used by
 *     projects overview refresh/retry) returning `{ ok, data, projects,
 *     revision, envelope }` or `{ ok: false, error }`.
 *   - `announce`, `announceRefresh`, `announceConnection` - shell live-region
 *     queue hooks (coalesced/throttled, initial-load suppressed until the
 *     first successful route/view load).
 */
export function createShellApp(options = {}) {
  const doc = getDocument(options.document);
  const win = options.window !== undefined
    ? options.window
    : (typeof globalThis !== "undefined" ? globalThis.window : null);
  const fetchImpl = options.fetchImpl !== undefined
    ? options.fetchImpl
    : (typeof globalThis !== "undefined" && typeof globalThis.fetch === "function"
      ? globalThis.fetch.bind(globalThis)
      : undefined);
  const importView = typeof options.importView === "function" ? options.importView : defaultImportView;
  const loadStylesheetImpl = typeof options.loadStylesheet === "function"
    ? options.loadStylesheet
    : stylesCore.loadStylesheet;
  const stateStore = options.stateStore || stateCore.createViewStateStore({ projectId: null, view: "projects" });
  const announceOptions = { ...(options.announcementOptions || {}) };
  if (announceOptions.now === undefined && typeof options.now === "function") {
    announceOptions.now = options.now;
  }
  const announcementQueue = stateCore.createAnnouncementQueue(announceOptions);
  const shellTimers = options.timers && typeof options.timers === "object" ? options.timers : null;
  const shellAnnouncer = createShellAnnouncer({
    queue: announcementQueue,
    doc,
    timers: shellTimers,
  });
  const router = createHashRouter({
    window: win,
    location: options.location,
    history: options.history,
    eventTarget: options.eventTarget,
    initialHash: options.initialHash,
  });
  const customApi = options.api && typeof options.api === "object" ? options.api : null;

  let started = false;
  let currentRoute = router.getCurrent();
  let projects = [];
  let projectsData = null;
  let projectsEnvelope = null;
  let projectsRevision = null;
  let projectsLoaded = false;
  let projectsError = null;
  let connectionState = "idle";
  let mountToken = 0;
  let currentViewHandle = null;
  let currentViewName = null;
  let routeReady = Promise.resolve();
  let initialLoadCompleted = false;
  let projectsMountReuseActive = false;
  const projectRevisions = new Map();
  const unsubscribeFns = [];

  function byId(id) {
    return getById(doc, id);
  }

  function replaceEl(el, children) {
    replaceChildrenOf(el, children, doc);
  }

  function isValidRevisionString(value) {
    return typeof value === "string" && /^sha256:[0-9a-f]{64}$/.test(value);
  }

  function projectIdFromPath(path) {
    if (typeof path !== "string") {
      return null;
    }
    const match = /^\/api\/projects\/([^/]+)(?:\/|$)/.exec(path);
    if (match && routesCore.isValidProjectId(match[1])) {
      return match[1];
    }
    return null;
  }

  function recordEnvelopeRevision(path, revision) {
    if (!isValidRevisionString(revision)) {
      return null;
    }
    const projectId = projectIdFromPath(path);
    if (projectId) {
      projectRevisions.set(projectId, revision);
    } else if (path === "/api/projects") {
      projectsRevision = revision;
    }
    return revision;
  }

  function recordProjectRevision(projectId, revision) {
    if (!isValidRevisionString(revision)) {
      return null;
    }
    if (projectId) {
      projectRevisions.set(projectId, revision);
    } else {
      projectsRevision = revision;
    }
    return revision;
  }

  function revisionForProject(projectId) {
    if (projectId) {
      return projectRevisions.get(projectId) || null;
    }
    return projectsRevision || null;
  }

  async function resolveEnvelopeFetch(path, requestOptions = {}) {
    if (customApi && typeof customApi.getEnvelope === "function") {
      return customApi.getEnvelope(path, requestOptions);
    }
    if (customApi && typeof customApi.apiGetEnvelope === "function") {
      return customApi.apiGetEnvelope(path, requestOptions);
    }
    return apiCore.fetchEnvelope(path, { fetchImpl, ...requestOptions });
  }

  async function apiGetEnvelope(path, requestOptions = {}) {
    const envelope = await resolveEnvelopeFetch(path, requestOptions);
    if (envelope && typeof envelope === "object" && typeof envelope.revision === "string") {
      recordEnvelopeRevision(path, envelope.revision);
    }
    return envelope;
  }

  async function apiGet(path, requestOptions = {}) {
    if (path === "/api/projects" && projectsMountReuseActive && projectsLoaded && projectsData) {
      // Projects overview mount reuses the shell-loaded project list instead of
      // issuing a duplicate GET /api/projects. Explicit refresh/retry happens
      // after mount (projectsMountReuseActive is false) and refetches.
      return projectsData;
    }
    if (
      customApi &&
      typeof customApi.get === "function" &&
      typeof customApi.getEnvelope !== "function" &&
      typeof customApi.apiGetEnvelope !== "function"
    ) {
      return customApi.get(path, requestOptions);
    }
    const envelope = await apiGetEnvelope(path, requestOptions);
    return envelope && envelope.notModified ? null : envelope.data;
  }

  function updateConnectionDom() {
    const presentation = getConnectionPresentation(connectionState);
    const status = byId("connection-status");
    if (status) {
      setAttr(status, "data-connection", presentation.state);
      setAttr(status, "data-tone", presentation.tone);
      setAttr(status, "class", `connection-status tone-${presentation.tone}`);
    }
    const icon = byId("connection-icon");
    if (icon) {
      domCore.setText(icon, presentation.icon);
    }
    const text = byId("connection-text");
    if (text) {
      domCore.setText(text, presentation.label);
    }
    const banner = byId("connection-banner");
    if (banner) {
      setAttr(banner, "data-connection", presentation.state);
      setAttr(banner, "data-tone", presentation.tone);
      setAttr(banner, "class", `connection-banner tone-${presentation.tone}`);
      setHidden(banner, !presentation.banner);
    }
    const bannerText = byId("connection-banner-text");
    if (bannerText) {
      domCore.setText(bannerText, presentation.banner);
    }
  }

  function updateProjectSwitcher(route = currentRoute) {
    const list = byId("project-switcher-list");
    if (!list) {
      return;
    }
    const active = domCore.getActiveElement(doc);
    const activeKey = active && typeof active.getAttribute === "function"
      ? active.getAttribute("data-focus-key")
      : null;
    const activeProjectId = route && route.ok && route.kind === "project" ? route.projectId : null;
    const activeView = route && route.ok && route.kind === "project" ? route.view : null;
    let items;
    if (projectsError && projects.length === 0) {
      items = [
        domCore.createElement("li", {
          className: "project-empty",
          attrs: { "data-role": "project-empty", role: "status" },
          text: "Projects unavailable.",
        }, doc),
      ];
    } else if (!projectsLoaded) {
      items = [
        domCore.createElement("li", {
          className: "project-placeholder",
          attrs: { "data-role": "project-placeholder", role: "status" },
          text: "Loading projects...",
        }, doc),
      ];
    } else {
      items = renderProjectSwitcherItems(doc, {
        projects,
        activeProjectId,
        activeView,
      });
    }
    replaceEl(list, items);
    if (activeKey) {
      const match = findFocusKey(items, activeKey);
      if (match) {
        domCore.focusElement(match);
      }
    }
  }

  function updateTabs(route) {
    const tabs = byId("project-tabs");
    if (!tabs) {
      return;
    }
    if (route && route.ok && route.kind === "project" && routesCore.isValidProjectId(route.projectId)) {
      replaceEl(tabs, [renderProjectTabs(doc, { projectId: route.projectId, activeView: route.view })]);
      setHidden(tabs, false);
    } else {
      replaceEl(tabs, []);
      setHidden(tabs, true);
    }
  }

  function updateBreadcrumb(route) {
    const crumb = byId("breadcrumb");
    if (!crumb) {
      return;
    }
    replaceEl(crumb, [renderBreadcrumb(doc, route)]);
  }

  function renderViewPanel(panel) {
    const root = byId("view-root");
    if (!root) {
      return;
    }
    replaceEl(root, [panel]);
    setAttr(root, "aria-busy", "false");
  }

  function renderLoading(title, detail) {
    const root = byId("view-root");
    if (root) {
      setAttr(root, "aria-busy", "true");
    }
    renderViewPanel(renderStatePanel(doc, {
      kind: "loading",
      title,
      detail,
      tone: "waiting",
    }));
  }

  function disposeView() {
    if (currentViewHandle) {
      try {
        if (typeof currentViewHandle.unmount === "function") {
          currentViewHandle.unmount();
        } else if (typeof currentViewHandle.destroy === "function") {
          currentViewHandle.destroy();
        }
      } catch {
        // View cleanup failures must not break navigation.
      }
    }
    currentViewHandle = null;
    currentViewName = null;
  }

  async function loadViewStyles(viewName, mod, token) {
    const paths = new Set(resolveViewStylesheets(viewName));
    if (mod) {
      const declared = Array.isArray(mod.styles)
        ? mod.styles
        : (Array.isArray(mod.css) ? mod.css : (mod.default && Array.isArray(mod.default.styles) ? mod.default.styles : []));
      for (const href of declared) {
        if (typeof href === "string" && stylesCore.isSafeStylesheetPath(href)) {
          paths.add(href);
        }
      }
    }
    const jobs = [];
    for (const href of paths) {
      if (!stylesCore.isSafeStylesheetPath(href)) {
        continue;
      }
      try {
        const maybe = loadStylesheetImpl(href, { doc });
        if (maybe && typeof maybe.then === "function") {
          jobs.push(maybe.catch(() => null));
        }
      } catch {
        // Missing/optional view CSS must never block mounting the view.
      }
    }
    if (jobs.length > 0) {
      await Promise.all(jobs);
    }
    if (token !== undefined && token !== mountToken) {
      return false;
    }
    return true;
  }

  function buildViewContext(route, viewName, extraContext = {}) {
    const projectId = route && route.ok && route.kind === "project" ? route.projectId : null;
    const context = {
      projectId,
      view: viewName,
      route,
      api: apiCore,
      apiGet: (path, requestOptions = {}) => apiGet(path, requestOptions),
      apiGetEnvelope: (path, requestOptions = {}) => apiGetEnvelope(path, requestOptions),
      getRevision: () => revisionForProject(projectId),
      stateStore,
      state: stateCore,
      dom: domCore,
      format: formatCore,
      styles: stylesCore,
      routes: routesCore,
      router,
      app: controller,
      announce: (message, announceOptions) => shellAnnouncer.announce(message, announceOptions),
      announceRefresh: (update) => shellAnnouncer.announceRefresh(update),
      announceConnection: (state) => shellAnnouncer.announceConnection(state),
      announcementQueue,
      flushAnnouncements: (nowValue) => shellAnnouncer.flush(nowValue),
      getAnnouncementText: () => shellAnnouncer.getLastText(),
      getAnnouncementSnapshot: () => shellAnnouncer.getSnapshot(),
      setConnectionState: (next) => controller.setConnectionState(next),
      applyRefreshUpdate: (update) => controller.applyRefreshUpdate(update),
      navigate: (target, navOptions) => router.navigate(target, navOptions),
      getViewState: (viewNameArg = viewName, projectArg = projectId) => stateStore.getViewState(viewNameArg, projectArg),
      updateViewState: (patch, viewNameArg = viewName, projectArg = projectId) => stateStore.updateViewState(viewNameArg, patch, projectArg),
      refreshProjects: (refreshOptions) => controller.refreshProjects(refreshOptions),
      ...extraContext,
    };
    Object.defineProperties(context, {
      revision: {
        enumerable: true,
        configurable: true,
        get: () => revisionForProject(projectId),
      },
      projectsData: {
        enumerable: true,
        configurable: true,
        get: () => projectsData,
      },
      projects: {
        enumerable: true,
        configurable: true,
        get: () => projects,
      },
      projectsEnvelope: {
        enumerable: true,
        configurable: true,
        get: () => projectsEnvelope,
      },
      projectsRevision: {
        enumerable: true,
        configurable: true,
        get: () => projectsRevision,
      },
      projectsLoaded: {
        enumerable: true,
        configurable: true,
        get: () => projectsLoaded,
      },
      projectsError: {
        enumerable: true,
        configurable: true,
        get: () => (projectsError ? { ...projectsError } : null),
      },
    });
    return context;
  }

  async function mountView(viewName, route, token, extraContext = {}) {
    const label = viewName === "projects" ? "Projects" : routesCore.getViewLabel(viewName);
    renderLoading(`Loading ${label}...`, "Fetching the view module and its read-only data.");
    const root = byId("view-root");
    if (!root) {
      return;
    }
    await loadViewStyles(viewName, null, token);
    if (token !== mountToken) {
      return;
    }
    let mod;
    try {
      mod = await importView(viewName);
    } catch (error) {
      if (token !== mountToken) {
        return;
      }
      const info = sanitizeError(error);
      const unavailable = isUnavailableImportError(error);
      renderViewPanel(renderStatePanel(doc, {
        kind: unavailable ? "unavailable" : "error",
        title: unavailable ? `${label} view unavailable` : `${label} view failed to load`,
        detail: unavailable ? unavailableMessage(viewName, label) : info.message,
        errorCode: info.code,
        recoveryLinks: recoveryLinksForRoute(route),
      }));
      return;
    }
    if (token !== mountToken) {
      return;
    }
    await loadViewStyles(viewName, mod, token);
    if (token !== mountToken) {
      return;
    }
    const mountFn = resolveMountFunction(mod);
    if (!mountFn) {
      renderViewPanel(renderStatePanel(doc, {
        kind: "unavailable",
        title: `${label} view unavailable`,
        detail: "The view module does not provide a mount function.",
        recoveryLinks: recoveryLinksForRoute(route),
      }));
      return;
    }
    const container = domCore.createElement("div", {
      className: "view-container",
      attrs: { "data-role": "view-container", "data-view": viewName },
    }, doc);
    replaceEl(root, [container]);
    setAttr(root, "aria-busy", "false");
    const context = buildViewContext(route, viewName, extraContext);
    let result;
    try {
      result = await Promise.resolve(mountFn(container, context));
    } catch (error) {
      if (token !== mountToken) {
        return;
      }
      const info = sanitizeError(error);
      renderViewPanel(renderStatePanel(doc, {
        kind: "error",
        title: `${label} view error`,
        detail: info.message,
        errorCode: info.code,
        recoveryLinks: recoveryLinksForRoute(route),
      }));
      return;
    }
    if (token !== mountToken) {
      const handle = normalizeViewHandle(result, mod);
      try {
        if (typeof handle.unmount === "function") {
          handle.unmount();
        }
      } catch {
        // Ignore cleanup errors for stale mounts.
      }
      return;
    }
    currentViewHandle = normalizeViewHandle(result, mod);
    currentViewName = viewName;
  }

  async function refreshProjects(refreshOptions = {}) {
    const requestOptions = {};
    if (refreshOptions && refreshOptions.signal) {
      requestOptions.signal = refreshOptions.signal;
    }
    try {
      const envelope = await apiGetEnvelope("/api/projects", requestOptions);
      const data = envelope && typeof envelope === "object" && Object.prototype.hasOwnProperty.call(envelope, "data")
        ? envelope.data
        : envelope;
      if (!data || typeof data !== "object" || !Array.isArray(data.projects)) {
        throw new apiCore.ApiError({
          code: "invalid_response",
          message: "Projects response was not in the expected shape.",
        });
      }
      projects = data.projects.filter((entry) => entry && typeof entry === "object");
      projectsData = data;
      projectsEnvelope = envelope && typeof envelope === "object" && Object.prototype.hasOwnProperty.call(envelope, "data")
        ? envelope
        : null;
      projectsRevision = projectsEnvelope && isValidRevisionString(projectsEnvelope.revision)
        ? projectsEnvelope.revision
        : null;
      if (projectsRevision) {
        recordEnvelopeRevision("/api/projects", projectsRevision);
      }
      projectsLoaded = true;
      projectsError = null;
      updateProjectSwitcher(currentRoute);
      return { ok: true, data, projects, revision: projectsRevision, envelope: projectsEnvelope };
    } catch (error) {
      if (apiCore.isAbortError(error)) {
        return { ok: false, aborted: true, error: sanitizeError(error) };
      }
      const info = sanitizeError(error);
      projectsError = info;
      projectsLoaded = true;
      updateProjectSwitcher(currentRoute);
      return { ok: false, error: info, projects };
    }
  }

  function completeInitialLoadOnce() {
    if (initialLoadCompleted) {
      return;
    }
    initialLoadCompleted = true;
    shellAnnouncer.completeInitialLoad();
  }

  async function handleRoute(route) {
    const token = ++mountToken;
    disposeView();
    currentRoute = route;
    if (route && route.ok && route.kind === "project") {
      stateStore.setContext({ projectId: route.projectId, view: route.view });
    } else if (route && route.ok && route.kind === "projects") {
      stateStore.setContext({ projectId: null, view: "projects" });
    } else {
      stateStore.setContext({ projectId: null, view: "unknown" });
    }
    updateBreadcrumb(route);
    updateProjectSwitcher(route);

    if (!route || !route.ok) {
      updateTabs(null);
      const code = route && route.error ? route.error.code : "unknown_route";
      const title = code === "unknown_route"
        ? "Unknown route"
        : code === "unknown_view"
          ? "Unknown view"
          : code === "invalid_project_id"
            ? "Invalid project id"
            : "Unable to open route";
      const detail = route && route.error
        ? route.error.message
        : "The requested route is not recognized.";
      renderViewPanel(renderStatePanel(doc, {
        kind: "error",
        title,
        detail,
        errorCode: code,
        recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
      }));
      return;
    }

    if (route.kind === "projects") {
      updateTabs(null);
      if (!projectsLoaded) {
        renderLoading("Loading projects...", "Reading the project list from the local read-only API.");
        await refreshProjects();
        if (token !== mountToken) {
          return;
        }
      }
      if (projectsError && projects.length === 0) {
        renderViewPanel(renderStatePanel(doc, {
          kind: "error",
          title: "Unable to load projects",
          detail: `${projectsError.message} Check that the local dashboard server is running and reload the page.`,
          errorCode: projectsError.code,
          recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
        }));
        return;
      }
      if (projectsLoaded && projects.length === 0) {
        const emptyMessage = projectsData && typeof projectsData.empty_message === "string" && projectsData.empty_message.trim()
          ? projectsData.empty_message
          : "No orchestration projects found under .autonomous/projects.";
        renderViewPanel(renderStatePanel(doc, {
          kind: "empty",
          title: "No projects yet",
          detail: emptyMessage,
          limitation: formatCore.LIGHTWEIGHT_LIMITATION,
          recoveryLinks: [{ label: "Projects overview", href: "#/projects" }],
        }));
        return;
      }
      projectsMountReuseActive = true;
      try {
        await mountView("projects", route, token);
      } finally {
        projectsMountReuseActive = false;
      }
      return;
    }

    if (route.kind === "project") {
      if (!projectsLoaded) {
        renderLoading("Loading project...", "Resolving the selected project from the local read-only API.");
        await refreshProjects();
        if (token !== mountToken) {
          return;
        }
      }
      if (projectsError && projects.length === 0) {
        updateTabs(null);
        renderViewPanel(renderStatePanel(doc, {
          kind: "error",
          title: "Unable to load projects",
          detail: `${projectsError.message} Check that the local dashboard server is running and reload the page.`,
          errorCode: projectsError.code,
          recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
        }));
        return;
      }
      const project = projects.find((entry) => entry && entry.project_id === route.projectId);
      if (!project) {
        updateTabs(null);
        renderViewPanel(renderStatePanel(doc, {
          kind: "error",
          title: "Project not found",
          detail: `No project with id "${route.projectId}" is available. It may have been removed, or the link may be incorrect. Choose another project from the project switcher or return to the projects overview.`,
          errorCode: "project_not_found",
          recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
        }));
        return;
      }
      updateTabs(route);
      await mountView(route.view, route, token, { project });
      return;
    }

    renderViewPanel(renderStatePanel(doc, {
      kind: "error",
      title: "Unknown route",
      detail: "The requested route is not recognized.",
      errorCode: "unknown_route",
      recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
    }));
  }

  function setConnectionState(next) {
    const normalized = typeof next === "string" ? next.trim().toLowerCase() : "";
    if (!Object.prototype.hasOwnProperty.call(CONNECTION_PRESENTATION, normalized)) {
      return false;
    }
    const changed = normalized !== connectionState;
    connectionState = normalized;
    updateConnectionDom();
    if (changed) {
      shellAnnouncer.announceConnection(normalized);
    }
    return getConnectionPresentation(connectionState);
  }

  async function applyRefreshUpdate(update = {}) {
    if (!update || typeof update !== "object") {
      throw new TypeError("Refresh update must be an object.");
    }
    const context = stateStore.getContext();
    const route = currentRoute;
    const currentProjectId = route && route.ok && route.kind === "project" ? route.projectId : context.projectId;
    const currentView = route && route.ok && route.kind === "project" ? route.view : context.view;
    const targetProjectId = update.projectId === undefined ? currentProjectId : update.projectId;
    const targetView = update.view === undefined ? currentView : update.view;
    if (update.projectId && currentProjectId && update.projectId !== currentProjectId) {
      return {
        applied: false,
        reason: "other_project",
        routePreserved: true,
        context: stateStore.getContext(),
        selectionPreserved: true,
        focusPreserved: true,
        filtersPreserved: true,
        viewRefreshed: false,
      };
    }
    const result = stateStore.applyRefresh({
      projectId: targetProjectId,
      view: targetView,
      revision: update.revision,
      payload: update.payload,
      merge: update.merge,
    });
    if (isValidRevisionString(update.revision)) {
      recordProjectRevision(targetProjectId, update.revision);
    }
    let viewRefreshed = false;
    let refreshError = null;
    if (result.applied && currentViewHandle && currentViewName === targetView) {
      const refreshFn = typeof currentViewHandle.refresh === "function"
        ? currentViewHandle.refresh
        : typeof currentViewHandle.update === "function"
          ? currentViewHandle.update
          : typeof currentViewHandle.onRefresh === "function"
            ? currentViewHandle.onRefresh
            : null;
      if (refreshFn) {
        try {
          await Promise.resolve(refreshFn({
            state: result.state,
            revision: update.revision,
            changedDomains: Array.isArray(update.changedDomains)
              ? update.changedDomains.slice()
              : (Array.isArray(update.changed_domains) ? update.changed_domains.slice() : []),
            payload: update.payload,
            projectId: targetProjectId,
            view: targetView,
          }));
          viewRefreshed = true;
        } catch (error) {
          refreshError = sanitizeError(error);
        }
      }
    }
    return {
      ...result,
      routePreserved: true,
      context: stateStore.getContext(),
      viewRefreshed,
      refreshError,
    };
  }

  async function handleStateChanged(event = {}) {
    if (!event || typeof event !== "object") {
      return { applied: false, reason: "invalid_event", routePreserved: true };
    }
    const changedDomains = Array.isArray(event.changed_domains)
      ? event.changed_domains
      : (Array.isArray(event.changedDomains) ? event.changedDomains : []);
    const result = await applyRefreshUpdate({
      projectId: event.project_id || event.projectId,
      revision: event.revision,
      changedDomains,
      payload: event.payload,
      merge: event.merge,
      view: event.view,
    });
    if (result && result.applied) {
      shellAnnouncer.announceRefresh({
        domains: changedDomains,
        revision: event.revision,
        projectId: event.project_id || event.projectId,
      });
    }
    return result;
  }

  function onDocumentClick(event) {
    handleFragmentAnchorClick(event, doc);
  }

  async function start() {
    if (started) {
      return controller;
    }
    started = true;
    const legendBody = byId("status-legend-body");
    if (legendBody) {
      replaceEl(legendBody, [renderStatusLegend(doc)]);
    }
    shellAnnouncer.setLiveRegion(byId("shell-live-region"));
    updateConnectionDom();
    if (doc && typeof doc.addEventListener === "function") {
      doc.addEventListener("click", onDocumentClick);
      unsubscribeFns.push(() => {
        try {
          if (typeof doc.removeEventListener === "function") {
            doc.removeEventListener("click", onDocumentClick);
          }
        } catch {
          // Ignore listener cleanup errors.
        }
      });
    }
    const unsubscribe = router.subscribe((route) => {
      routeReady = handleRoute(route)
        .then(() => {
          completeInitialLoadOnce();
        })
        .catch((error) => {
          const info = sanitizeError(error);
          renderViewPanel(renderStatePanel(doc, {
            kind: "error",
            title: "Dashboard error",
            detail: info.message,
            errorCode: info.code,
            recoveryLinks: [{ label: "Back to projects", href: "#/projects" }],
          }));
          completeInitialLoadOnce();
        });
    });
    unsubscribeFns.push(unsubscribe);
    router.start();
    await routeReady;
    completeInitialLoadOnce();
    return controller;
  }

  function stop() {
    router.stop();
    while (unsubscribeFns.length > 0) {
      const fn = unsubscribeFns.pop();
      try {
        fn();
      } catch {
        // Ignore subscriber cleanup errors.
      }
    }
    disposeView();
    shellAnnouncer.destroy();
    started = false;
  }

  function getState() {
    const contextState = stateStore.getContext();
    return {
      started,
      route: router.getCurrent(),
      context: contextState,
      viewState: stateStore.getSnapshot(),
      connectionState,
      revision: revisionForProject(contextState.projectId),
      projects: projects.map((entry) => ({ ...entry })),
      projectsData,
      projectsEnvelope: projectsEnvelope ? { ...projectsEnvelope } : null,
      projectsRevision,
      projectsLoaded,
      projectsError: projectsError ? { ...projectsError } : null,
      currentView: currentViewName,
      currentRouteHash: router.getCurrentHash(),
      announcements: shellAnnouncer.getSnapshot(),
    };
  }

  const controller = {
    start,
    stop,
    refreshProjects,
    apiGet,
    apiGetEnvelope,
    applyRefreshUpdate,
    handleStateChanged,
    setConnectionState,
    navigate: (target, navOptions) => router.navigate(target, navOptions),
    getState,
    renderRoute: async (route) => {
      const result = await handleRoute(route);
      completeInitialLoadOnce();
      return result;
    },
    getConnectionPresentation,
    getCurrentViewName: () => currentViewName,
    flushAnnouncements: (nowValue) => shellAnnouncer.flush(nowValue),
    getAnnouncementText: () => shellAnnouncer.getLastText(),
    getAnnouncementSnapshot: () => shellAnnouncer.getSnapshot(),
    stateStore,
    router,
    announcementQueue,
  };
  return controller;
}

function maybeAutoStart() {
  if (typeof document === "undefined" || typeof document.getElementById !== "function") {
    return;
  }
  if (!document.getElementById("app-shell")) {
    return;
  }
  if (globalThis.__dashboardShellApp) {
    return;
  }
  const app = createShellApp();
  globalThis.__dashboardShellApp = app;
  const boot = () => {
    void app.start().catch(() => {
      // Shell startup errors are rendered by the app; avoid unhandled rejections.
    });
  };
  if (document.readyState === "loading" && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
}

maybeAutoStart();

export default {
  CONNECTION_PRESENTATION,
  STATUS_LEGEND,
  STATUS_LEGEND_GROUPS,
  VIEW_MODULE_NAMES,
  VIEW_STYLESHEETS,
  createShellApp,
  getConnectionPresentation,
  getStatusLegendEntry,
  handleFragmentAnchorClick,
  renderBreadcrumb,
  renderFreshnessSurface,
  renderProjectSwitcher,
  renderProjectSwitcherItems,
  renderProjectTabs,
  renderStatePanel,
  renderStatusBadge,
  renderStatusLegend,
  resolveViewModuleName,
  resolveViewStylesheets,
};
