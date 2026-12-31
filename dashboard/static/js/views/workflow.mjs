/**
 * Integrated Phase 3 workflow view (T-028).
 *
 * Consumes `GET /api/projects/{projectId}/workflow`,
 * `GET /api/projects/{projectId}/tasks/{taskId}` and
 * `GET /api/projects/{projectId}/reviews` through the shell context
 * (`apiGet`/`apiGetEnvelope`, `revision`, `stateStore`, `getViewState`,
 * `updateViewState`). Renders the native SVG wave-lane DAG, a complete
 * synchronized accessible table alternative, visible dependency/serialization
 * and limitation legends, filters (T-026), viewport keyboard/mouse controls
 * and collapse/expand (T-027), the task-detail drawer (T-027), loading,
 * refresh, error/retry and no-plan empty states, and preserves selection,
 * filters, positions and focus across SSE refreshes without focus stealing.
 *
 * All state-provided strings are rendered through safe DOM helpers/text nodes
 * (no markup sinks), and no mutation/control actions exist. CSS is loaded
 * through `styles.mjs` without editing index.html.
 *
 * T-063 bounded/incremental integration strategy:
 *   - search input is coalesced/debounced through `workflow-filters`
 *     (default FILTER_INPUT_COALESCE_MS=120ms, select filters apply immediately)
 *     so rapid keystrokes never synchronously rebuild the graph or tables;
 *   - graph updates are signature-keyed (revision + filtered node ids +
 *     collapse state + semantic zoom + budget) and rendered through
 *     dag-render's bounded/progressive budget (graph DOM cap <=1200), with
 *     selection/viewport updated in place and no re-render for unchanged sets;
 *   - accessible task rows are windowed to 20 rows per page (wave table to 20
 *     waves) with Previous/Next pager buttons, range status and complete
 *     `aria-rowcount` totals so every task/wave remains reachable; rows are
 *     keyed/reused from a taskId+signature cache and events are delegated on
 *     tbody so unchanged rows keep their DOM/listeners (table host DOM cap
 *     <=3000 elements measured by `getDomStats()`);
 *   - NodeList/array-like-safe traversal powers focus restoration, DOM counts
 *     and skip-link focus; the task table is a programmatically focusable
 *     (`tabindex=-1`) skip target that coordinates with the existing
 *     `.wf-table-row:focus-visible` style in workflow.css;
 *   - node-focused `+ = - _ 0 r R f F` keys forward to
 *     `viewportCore.handleViewportNodeKeydown` while Arrow/Home/End/Enter/Space
 *     remain owned by the node keyboard model; the viewport toolbar is created
 *     once and synced in place, with coalesced view-state persistence.
 */
import * as apiCore from "../api.mjs";
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import * as sseCore from "../sse-client.mjs";
import * as workflowFilters from "./workflow-filters.mjs";
import * as taskDrawer from "../task-drawer.mjs";
import * as viewportCore from "../viewport.mjs";
import * as collapseCore from "../collapse.mjs";
import {
  FILTERED_EMPTY_MESSAGE,
  NO_PLAN_MESSAGE,
  SERIALIZATION_LEGEND,
  buildDagModel,
} from "../dag-model.mjs";
import { filterWorkflow } from "../filters.mjs";
import {
  TASK_STATUS_ICONS,
  renderWorkflowGraph,
} from "../dag-render.mjs";

export const WORKFLOW_VIEW_VERSION = "1.0";
export const WORKFLOW_STYLESHEET = "/static/css/workflow.css";
export const WORKFLOW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(
  WORKFLOW_STYLESHEET,
);
export const styles = Object.freeze([WORKFLOW_MODULE_STYLESHEET]);

export const WORKFLOW_HEADING = "Workflow";
export const WORKFLOW_RETRY_LABEL = "Refetch workflow";
export const WORKFLOW_ERROR_RETRY_LABEL = "Retry loading workflow";
export const WORKFLOW_LOADING_MESSAGE = "Loading workflow data...";
export const WORKFLOW_REFRESHING_MESSAGE = "Refreshing workflow data...";
export const WORKFLOW_GRAPH_HEADING = "Workflow dependency graph";
export const WORKFLOW_TABLE_ID = "workflow-task-table";
export const WORKFLOW_WAVE_TABLE_ID = "workflow-wave-table";
export const WORKFLOW_TABLE_HEADING = "Accessible task and wave tables";
export const WORKFLOW_LEGEND_HEADING = "Dependency, serialization and status legend";
export const WORKFLOW_REVIEWS_HEADING = "Review gates and findings (derived)";
export const WORKFLOW_READONLY_NOTE =
  "Read-only workflow view. The dashboard cannot schedule or parallelize work and cannot change lifecycle state.";
export const WORKFLOW_TABLE_HELP =
  "The task table mirrors the filtered graph. Rows are keyboard operable with Arrow keys, Home, End, Enter and Space; activating a row selects the task and opens the read-only detail drawer.";
export const WORKFLOW_GRAPH_HELP =
  "Use Tab to enter the graph nodes, Arrow keys to move between nodes, Home or End for the first or last node, and Enter or Space to select a task and open its details. Viewport controls provide zoom, pan, fit and reset; all graph facts are also available in the accessible task and wave tables.";

export const WORKFLOW_LIMITATIONS = Object.freeze({
  activeNotLiveness: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
  verifiedDispatch: formatCore.VERIFIED_LIMITATION,
  derivedAuthority: formatCore.DERIVED_AUTHORITY_LIMITATION,
  serialization: SERIALIZATION_LEGEND,
  readOnly: WORKFLOW_READONLY_NOTE,
});

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/g;
const ERROR_CODE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const MAX_REVIEWS_RENDERED = 50;
const MAX_FINDINGS_RENDERED = 20;
const TABLE_TASK_WINDOW_SIZE = 20;
const TABLE_WAVE_WINDOW_SIZE = 20;
const TABLE_DOM_ELEMENT_CAP = 3000;
const GRAPH_DOM_ELEMENT_CAP = 1200;
const DEFAULT_FILTER_DEBOUNCE_MS =
  typeof workflowFilters.FILTER_INPUT_COALESCE_MS === "number"
    ? workflowFilters.FILTER_INPUT_COALESCE_MS
    : 120;
export const WORKFLOW_DOM_CAPS = Object.freeze({
  graph: GRAPH_DOM_ELEMENT_CAP,
  table: TABLE_DOM_ELEMENT_CAP,
  taskWindowRows: TABLE_TASK_WINDOW_SIZE,
  waveWindowRows: TABLE_WAVE_WINDOW_SIZE,
});
const TABLE_COLUMNS = Object.freeze([
  "Task id",
  "Title",
  "Wave",
  "Status",
  "Freshness (state, reason, last evidence)",
  "Agent profile",
  "Assigned agent",
  "Assignment override",
  "Model verification",
  "Review gate",
  "Dependencies (edges)",
  "Owned paths",
  "Attempts and flags",
]);
const WAVE_TABLE_COLUMNS = Object.freeze([
  "Wave",
  "Status",
  "Objective",
  "Depends on (wave edges)",
  "Tasks (matched / total)",
  "Review gate (derived)",
  "Required / missing / failed dimensions",
  "Agent assignment summary",
]);
const WAVE_STATUS_ICONS = Object.freeze({
  PENDING: "◷",
  IN_PROGRESS: "◐",
  ACCEPTED: "✔",
  FAILED: "✕",
  BLOCKED: "■",
  UNKNOWN: "?",
});
const GATE_ORDER = Object.freeze(["PASS", "FAIL", "PENDING", "MISSING"]);

let workflowInstanceCounter = 0;

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function toNonNegativeInteger(value) {
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    return Math.floor(value);
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const parsed = Number.parseInt(value.trim(), 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
  }
  return 0;
}

function cleanText(value, fallback = "", maxLength = 2000) {
  if (value === null || value === undefined) {
    return fallback;
  }
  const text = formatCore
    .formatDisplayText(value, { fallback: "", maxLength })
    .replace(CONTROL_CHARS_RE, " ")
    .replace(/\s+/g, " ")
    .trim();
  return text || fallback;
}

function cleanNullableText(value, maxLength = 2000) {
  if (value === null || value === undefined) {
    return null;
  }
  const text = cleanText(value, "", maxLength);
  return text || null;
}

function attrText(value, maxLength = 400) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replace(CONTROL_CHARS_RE, " ")
    .replace(/\b(javascript|data|vbscript|file)\s*:/gi, "[blocked-url]")
    .replace(/</g, "‹")
    .replace(/>/g, "›")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, maxLength);
}

function safeIdPart(value) {
  const cleaned = String(value === null || value === undefined ? "" : value)
    .replace(/[^A-Za-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return cleaned.slice(0, 64) || "item";
}

function resolveDocument(container, context) {
  return (
    (container && container.ownerDocument) ||
    (context && context.document) ||
    (typeof globalThis !== "undefined" && globalThis.document ? globalThis.document : null)
  );
}

function resolveApiGet(context) {
  const ctx = isPlainObject(context) ? context : {};
  if (typeof ctx.apiGet === "function") {
    return (path, requestOptions = {}) => ctx.apiGet(path, requestOptions);
  }
  if (ctx.api && typeof ctx.api.apiGet === "function") {
    return (path, requestOptions = {}) => ctx.api.apiGet(path, requestOptions);
  }
  return async (path, requestOptions = {}) => {
    const envelope = await resolveApiGetEnvelope(ctx)(path, requestOptions);
    return envelope && typeof envelope === "object" ? envelope.data : null;
  };
}

function resolveApiGetEnvelope(context) {
  const ctx = isPlainObject(context) ? context : {};
  if (typeof ctx.apiGetEnvelope === "function") {
    return (path, requestOptions = {}) => ctx.apiGetEnvelope(path, requestOptions);
  }
  if (ctx.api && typeof ctx.api.apiGetEnvelope === "function") {
    return (path, requestOptions = {}) => ctx.api.apiGetEnvelope(path, requestOptions);
  }
  if (typeof ctx.apiGet === "function") {
    return async (path, requestOptions = {}) => {
      const data = await ctx.apiGet(path, requestOptions);
      return { ok: true, data, revision: null };
    };
  }
  return (path, requestOptions = {}) => apiCore.fetchEnvelope(path, requestOptions);
}

function resolveProjectId(context) {
  const ctx = isPlainObject(context) ? context : {};
  const candidates = [
    ctx.projectId,
    ctx.route && ctx.route.kind === "project" ? ctx.route.projectId : null,
    isPlainObject(ctx.project) ? ctx.project.project_id : null,
  ];
  for (const candidate of candidates) {
    if (routesCore.isValidProjectId(candidate)) {
      return candidate;
    }
  }
  return null;
}

function extractEnvelopeData(value) {
  if (isPlainObject(value) && isPlainObject(value.data) && typeof value.ok === "boolean") {
    return value.data;
  }
  return value;
}

export function normalizeWorkflowError(error) {
  const codeRaw =
    error && typeof error === "object" && typeof error.code === "string"
      ? error.code.trim()
      : isPlainObject(error && error.error) && typeof error.error.code === "string"
        ? error.error.code.trim()
        : "";
  const code = ERROR_CODE_RE.test(codeRaw) ? codeRaw : "error";
  let messageRaw = "";
  if (error && typeof error === "object") {
    if (isPlainObject(error.error) && typeof error.error.message === "string") {
      messageRaw = error.error.message;
    } else if (typeof error.message === "string") {
      messageRaw = error.message;
    }
  } else if (typeof error === "string") {
    messageRaw = error;
  }
  const message = apiCore.sanitizeErrorMessage(messageRaw || "Unknown error.");
  const status =
    error && typeof error === "object" && Number.isInteger(error.status) ? error.status : 0;
  return {
    code,
    message,
    status,
    degraded: status === 503 || code === "degraded" || code === "engine_degraded" || code === "engine_timeout",
  };
}

/**
 * Load `/static/css/workflow.css` through the shared stylesheet loader (or an
 * injected test/browser loader). Failures never block mounting.
 */
export function ensureWorkflowStylesheet(context = {}, doc) {
  const ctx = isPlainObject(context) ? context : {};
  const documentRef = doc || ctx.document || null;
  const customLoader = typeof ctx.loadStylesheet === "function";
  const loader = customLoader
    ? ctx.loadStylesheet
    : ctx.styles && typeof ctx.styles.loadStylesheet === "function"
      ? ctx.styles.loadStylesheet.bind(ctx.styles)
      : stylesCore.loadStylesheet;
  if (!documentRef || typeof documentRef.createElement !== "function") {
    return Promise.resolve(null);
  }
  if (!customLoader && !documentRef.defaultView) {
    return Promise.resolve(null);
  }
  try {
    const result = loader(WORKFLOW_STYLESHEET, { doc: documentRef });
    if (result && typeof result.then === "function") {
      return result.catch(() => null);
    }
    return Promise.resolve(result === undefined ? null : result);
  } catch {
    return Promise.resolve(null);
  }
}

function setHidden(element, hidden) {
  if (!element) {
    return;
  }
  const value = Boolean(hidden);
  if ("hidden" in element) {
    try {
      element.hidden = value;
    } catch {
      // Fall back to the attribute below.
    }
  }
  if (value) {
    if (typeof element.setAttribute === "function") {
      element.setAttribute("hidden", "");
    }
  } else if (typeof element.removeAttribute === "function") {
    element.removeAttribute("hidden");
  }
}

function nowMs() {
  if (
    typeof globalThis !== "undefined" &&
    globalThis.performance &&
    typeof globalThis.performance.now === "function"
  ) {
    return globalThis.performance.now();
  }
  return Date.now();
}

/**
 * Null-safe child-node iteration accepting plain Arrays, real
 * NodeList/HTMLCollection (`length`+`item`), non-Array array-likes
 * (`length`+index), iterables and objects with missing/invalid `childNodes`.
 */
export function collectChildNodes(root) {
  if (!root) {
    return [];
  }
  const collection = root.childNodes;
  if (!collection || typeof collection === "string") {
    return [];
  }
  if (Array.isArray(collection)) {
    return collection.slice();
  }
  const out = [];
  if (typeof collection.length === "number" && Number.isFinite(collection.length)) {
    const length = Math.max(0, Math.floor(collection.length));
    for (let index = 0; index < length; index += 1) {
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

export function countDomElements(root) {
  if (!root) {
    return 0;
  }
  let count = root.nodeType === 1 ? 1 : 0;
  for (const child of collectChildNodes(root)) {
    if (!child) {
      continue;
    }
    if (child.nodeType === 1 || child.nodeType === 11 || child.nodeType === 9) {
      count += countDomElements(child);
    }
  }
  return count;
}

export function countDomNodes(root) {
  if (!root) {
    return { elements: 0, textNodes: 0, total: 0 };
  }
  let elements = root.nodeType === 1 ? 1 : 0;
  let textNodes = root.nodeType === 3 ? 1 : 0;
  for (const child of collectChildNodes(root)) {
    if (!child) {
      continue;
    }
    if (child.nodeType === 1 || child.nodeType === 3 || child.nodeType === 11 || child.nodeType === 9) {
      const nested = countDomNodes(child);
      elements += nested.elements;
      textNodes += nested.textNodes;
    }
  }
  return { elements, textNodes, total: elements + textNodes };
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of collectChildNodes(root)) {
    walkElements(child, out);
  }
  return out;
}

function findFocusKey(root, key) {
  if (!root || typeof key !== "string" || !key) {
    return null;
  }
  for (const node of walkElements(root)) {
    if (
      typeof node.getAttribute === "function" &&
      node.getAttribute("data-focus-key") === key
    ) {
      return node;
    }
  }
  return null;
}

function captureFocusKey(root, doc) {
  if (!root || !doc) {
    return null;
  }
  const active = doc.activeElement || null;
  if (!active) {
    return null;
  }
  if (typeof root.contains === "function" && !root.contains(active)) {
    return null;
  }
  let node = active;
  let guard = 0;
  while (node && guard < 32) {
    guard += 1;
    if (typeof node.getAttribute === "function") {
      const key = node.getAttribute("data-focus-key");
      if (typeof key === "string" && key) {
        return key;
      }
    }
    node = node.parentNode || null;
  }
  return null;
}

function captureFocusKeyWithin(root, doc) {
  if (!root || !doc) {
    return null;
  }
  const active = doc.activeElement || null;
  if (!active) {
    return null;
  }
  if (typeof root.contains === "function" && !root.contains(active)) {
    return null;
  }
  return captureFocusKey(root, doc);
}

function restoreFocusKey(root, key) {
  if (!root || !key) {
    return false;
  }
  const node = findFocusKey(root, key);
  if (!node) {
    return false;
  }
  return domCore.focusElement(node);
}

function focusKeyForElement(element) {
  if (!element || typeof element.getAttribute !== "function") {
    return null;
  }
  const key = element.getAttribute("data-focus-key");
  return typeof key === "string" && key ? key : null;
}

function renderIconBadge(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const key = cleanText(opts.key, "unknown", 80);
  const label = cleanText(opts.label, key, 160);
  const icon = cleanText(opts.icon, "•", 8);
  const tone = ERROR_CODE_RE.test(String(opts.tone || "")) ? String(opts.tone) : "unknown";
  const description = cleanText(opts.description || label, label, 400);
  const ariaLabel =
    typeof opts.ariaLabel === "string" && opts.ariaLabel
      ? attrText(opts.ariaLabel, 1200)
      : attrText(`${label}: ${description}`, 1200);
  const badge = domCore.createElement(
    "span",
    {
      className: `status-badge wf-badge tone-${tone}`,
      attrs: {
        "data-status": key,
        "data-tone": tone,
        role: "img",
        "aria-label": ariaLabel,
        ...(isPlainObject(opts.attrs) ? opts.attrs : {}),
      },
    },
    doc,
  );
  const iconSpan = domCore.createElement(
    "span",
    { className: "status-icon", attrs: { "aria-hidden": "true" }, text: icon },
    doc,
  );
  const labelSpan = domCore.createElement("span", { className: "status-label", text: label }, doc);
  domCore.appendChildren(badge, [iconSpan, " ", labelSpan], doc);
  return badge;
}

function renderLimitationNote(doc, text, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  return domCore.createElement(
    "p",
    {
      className: `wf-limitation${opts.className ? ` ${opts.className}` : ""}`,
      attrs: {
        "data-limitation": opts.limitation || "general",
        ...(opts.role ? { role: opts.role } : {}),
      },
      text: cleanText(text, "", 1200),
    },
    doc,
  );
}

function renderRefreshButton(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const label = cleanText(opts.label, WORKFLOW_RETRY_LABEL, 80);
  const role = ERROR_CODE_RE.test(String(opts.role || "")) ? String(opts.role) : "workflow-refetch";
  const focusKey = cleanText(opts.focusKey, "workflow:retry", 120);
  return domCore.createElement(
    "button",
    {
      className: "wf-control wf-retry",
      attrs: {
        type: "button",
        "aria-label": label,
        title: label,
        "data-role": role,
        "data-focus-key": focusKey,
      },
      text: label,
      on: {
        click(event) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          if (typeof opts.onClick === "function") {
            opts.onClick(event);
          }
        },
      },
    },
    doc,
  );
}

export function renderWorkflowLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  const panel = domCore.createElement(
    "section",
    {
      className: "wf-state-panel wf-state-loading tone-waiting",
      attrs: {
        "data-role": "workflow-loading",
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
      },
    },
    doc,
  );
  domCore.appendChildren(
    panel,
    [
      domCore.createElement(
        "h3",
        { className: "wf-state-title", text: "Loading workflow" },
        doc,
      ),
      domCore.createElement(
        "p",
        {
          className: "wf-state-detail",
          text: `Reading the derived workflow DAG, review gates and task details${suffix}.`,
        },
        doc,
      ),
    ],
    doc,
  );
  return panel;
}

export function renderWorkflowError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeWorkflowError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const panel = domCore.createElement(
    "section",
    {
      className: `wf-state-panel wf-state-error tone-${info.degraded ? "degraded" : "failed"}`,
      attrs: {
        "data-role": "workflow-error",
        "data-error-code": info.code,
        role: "alert",
        "aria-live": "assertive",
      },
    },
    doc,
  );
  const children = [
    domCore.createElement(
      "h3",
      {
        className: "wf-state-title",
        text: info.degraded ? "Workflow unavailable (degraded)" : "Unable to load workflow",
      },
      doc,
    ),
    domCore.createElement(
      "p",
      { className: "wf-state-detail", text: info.message },
      doc,
    ),
    domCore.createElement(
      "p",
      { className: "wf-state-code", text: `Error code: ${info.code}` },
      doc,
    ),
  ];
  if (typeof opts.onRetry === "function") {
    children.push(
      renderRefreshButton(doc, {
        label: opts.retryLabel || WORKFLOW_ERROR_RETRY_LABEL,
        role: "workflow-retry",
        focusKey: "workflow:retry:error",
        onClick: opts.onRetry,
      }),
    );
  }
  const links = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (projectId) {
    links.push({
      label: "Project overview",
      href: routesCore.projectViewHref(projectId, "overview"),
    });
  }
  const linkList = domCore.createElement(
    "ul",
    { className: "wf-recovery-links", attrs: { "aria-label": "Recovery links" } },
    doc,
  );
  for (const link of links) {
    if (!domCore.isSafeUrlAttributeValue("href", link.href)) {
      continue;
    }
    const anchor = domCore.createElement(
      "a",
      {
        className: "wf-link",
        attrs: { href: link.href, "data-focus-key": `workflow:recovery:${link.href}` },
        text: link.label,
      },
      doc,
    );
    const li = domCore.createElement("li", {}, doc);
    domCore.appendChildren(li, [anchor], doc);
    domCore.appendChildren(linkList, [li], doc);
  }
  children.push(linkList);
  children.push(
    renderLimitationNote(doc, formatCore.DERIVED_AUTHORITY_LIMITATION, {
      limitation: "derived-authority",
      className: "wf-state-limitation",
    }),
  );
  domCore.appendChildren(panel, children, doc);
  return panel;
}

export function renderWorkflowEmpty(doc, message, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const panel = domCore.createElement(
    "section",
    {
      className: "wf-state-panel wf-state-empty tone-idle",
      attrs: {
        "data-role": "workflow-empty",
        "data-empty-kind": opts.kind || "empty",
        role: "status",
      },
    },
    doc,
  );
  domCore.appendChildren(
    panel,
    [
      domCore.createElement(
        "h3",
        { className: "wf-state-title", text: opts.title || "No plan loaded" },
        doc,
      ),
      domCore.createElement(
        "p",
        {
          className: "wf-state-detail",
          text: cleanText(message, NO_PLAN_MESSAGE, 500),
        },
        doc,
      ),
      renderLimitationNote(doc, formatCore.DERIVED_AUTHORITY_LIMITATION, {
        limitation: "derived-authority",
      }),
    ],
    doc,
  );
  return panel;
}

// --------------------------------------------------------------------------- table renderers

function renderFreshnessCell(doc, node) {
  const state = cleanText(node.freshnessState, "UNKNOWN", 40).toUpperCase();
  const meta = formatCore.FRESHNESS_META[state] || formatCore.FRESHNESS_META.UNKNOWN;
  const reasonCode = cleanNullableText(node.reason, 120);
  const reasonText = cleanText(node.reasonText, "No reason provided.", 400);
  const evidenceLabel = cleanText(node.lastEvidenceLabel, "No evidence timestamp", 300);
  const ariaLabel =
    node.freshness && typeof node.freshness.ariaLabel === "string" && node.freshness.ariaLabel
      ? node.freshness.ariaLabel
      : formatCore.formatFreshness({
          state,
          reason: reasonCode,
          evidence_at: node.lastEvidenceAt || null,
        }).ariaLabel;
  const td = domCore.createElement(
    "td",
    {
      className: "wf-cell wf-cell-freshness",
      attrs: {
        role: "gridcell",
        "data-field": "freshness",
        "data-freshness-state": state,
        "data-freshness-reason": attrText(reasonCode || "", 120),
        "data-last-evidence": attrText(node.lastEvidenceAt || "", 120),
      },
    },
    doc,
  );
  const badge = renderIconBadge(doc, {
    key: state,
    label: node.freshnessLabel || meta.label,
    icon: node.freshnessIcon || meta.icon,
    tone: meta.tone,
    ariaLabel,
    attrs: { "data-role": "cell-freshness-badge" },
  });
  const reason = domCore.createElement(
    "span",
    {
      className: "freshness-reason",
      attrs: { "data-role": "cell-freshness-reason" },
      text: `Reason: ${reasonText}${reasonCode ? ` (${reasonCode})` : ""}`,
    },
    doc,
  );
  const evidence = domCore.createElement(
    "span",
    {
      className: "freshness-evidence",
      attrs: { "data-role": "cell-freshness-evidence" },
      text: evidenceLabel,
    },
    doc,
  );
  const limitation = domCore.createElement(
    "span",
    {
      className: "freshness-limitation",
      attrs: { "data-limitation": "active-not-liveness" },
      text: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
    },
    doc,
  );
  const stack = domCore.createElement(
    "div",
    { className: "wf-cell-stack", attrs: { "data-role": "cell-stack" } },
    doc,
  );
  domCore.appendChildren(stack, [badge, " ", reason, " ", evidence, " ", limitation], doc);
  td.appendChild(stack);
  return td;
}

function renderVerificationCell(doc, node) {
  const verification = node.modelVerification || {};
  const recorded = Boolean(node.model_verification || (verification.level && verification.level !== "UNKNOWN"));
  const level = cleanText(verification.level, "UNKNOWN", 60).toUpperCase();
  const label = recorded
    ? cleanText(verification.label, formatCore.formatStatusLabel(level), 120)
    : "Not recorded";
  const icon = recorded ? cleanText(verification.icon, "?", 8) : "○";
  const tone =
    level === "VERIFIED" || level === "CONFIGURATION_VERIFIED"
      ? "verified"
      : level === "MISMATCH"
        ? "fail"
        : "unknown";
  const limitation = recorded
    ? cleanText(
        verification.limitation,
        level === "VERIFIED" ? formatCore.VERIFIED_LIMITATION : "",
        500,
      )
    : "";
  const td = domCore.createElement(
    "td",
    {
      className: "wf-cell wf-cell-verification",
      attrs: {
        role: "gridcell",
        "data-field": "model_verification",
        "data-verification-level": level,
      },
    },
    doc,
  );
  const badge = renderIconBadge(doc, {
    key: `verification:${level}`,
    label,
    icon,
    tone,
    description: recorded
      ? `${label}. ${limitation}`
      : "No model verification recorded for this task.",
  });
  const stack = domCore.createElement(
    "div",
    { className: "wf-cell-stack", attrs: { "data-role": "cell-stack" } },
    doc,
  );
  const stackChildren = [badge];
  if (limitation) {
    const limitSpan = domCore.createElement(
      "span",
      {
        className: "wf-verified-limitation",
        attrs: { "data-limitation": "verified-dispatch" },
        text: limitation,
      },
      doc,
    );
    stackChildren.push(" ", limitSpan);
  }
  domCore.appendChildren(stack, stackChildren, doc);
  td.appendChild(stack);
  return td;
}

function renderGateCell(doc, node) {
  const summary = node.reviewGateSummary || {};
  const status = cleanText(summary.gateStatus || node.gateStatus, "PENDING", 40).toUpperCase();
  const meta = formatCore.GATE_STATUS_META[status] || formatCore.formatGateStatus(status);
  const required = Array.isArray(summary.requiredDimensions) ? summary.requiredDimensions : [];
  const missing = Array.isArray(summary.missingDimensions) ? summary.missingDimensions : [];
  const failed = Array.isArray(summary.failedDimensions) ? summary.failedDimensions : [];
  const count = toNonNegativeInteger(summary.effectiveOpenBlockingFindingsCount);
  const td = domCore.createElement(
    "td",
    {
      className: "wf-cell wf-cell-gate",
      attrs: {
        role: "gridcell",
        "data-field": "review_gate",
        "data-gate-status": status,
      },
    },
    doc,
  );
  const badge = renderIconBadge(doc, {
    key: `gate:${status}`,
    label: node.gateLabel || meta.label,
    icon: meta.icon,
    tone: meta.tone,
    ariaLabel: summary.gateAriaLabel || `${meta.label}: ${meta.description}`,
  });
  const dims = domCore.createElement(
    "span",
    {
      className: "wf-gate-details",
      text:
        `Required: ${required.length > 0 ? required.join(", ") : "none"} · ` +
        `Missing: ${missing.length > 0 ? missing.join(", ") : "none"} · ` +
        `Failed: ${failed.length > 0 ? failed.join(", ") : "none"} · ` +
        `Effective open blocking findings: ${count}`,
    },
    doc,
  );
  const stack = domCore.createElement(
    "div",
    { className: "wf-cell-stack", attrs: { "data-role": "cell-stack" } },
    doc,
  );
  domCore.appendChildren(stack, [badge, " ", dims], doc);
  td.appendChild(stack);
  return td;
}

function setControlDisabled(button, disabled) {
  if (!button) {
    return;
  }
  const value = Boolean(disabled);
  button.disabled = value;
  try {
    if (value) {
      domCore.setAttributeSafe(button, "disabled", "");
      domCore.setAttributeSafe(button, "aria-disabled", "true");
    } else {
      if (typeof button.removeAttribute === "function") {
        button.removeAttribute("disabled");
      }
      domCore.setAttributeSafe(button, "aria-disabled", "false");
    }
  } catch {
    // State reflection is best effort.
  }
}

function createTablePager(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const prefix = typeof opts.prefix === "string" && opts.prefix ? opts.prefix : "task-table";
  const pager = domCore.createElement(
    "div",
    {
      className: "wf-table-pager wf-header-actions",
      attrs: { "data-role": `workflow-${prefix}-pager`, "data-pager": prefix },
    },
    doc,
  );
  const prev = domCore.createElement(
    "button",
    {
      className: "wf-control wf-table-page-prev",
      attrs: {
        type: "button",
        "data-role": `${prefix}-page-prev`,
        "aria-label": opts.previousLabel || "Previous page",
        "data-focus-key": `workflow:${prefix}:page-prev`,
      },
      text: "Previous page",
      on: {
        click(event) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          if (typeof opts.onPrevious === "function") {
            opts.onPrevious(event);
          }
        },
      },
    },
    doc,
  );
  const range = domCore.createElement(
    "p",
    {
      className: "wf-table-range",
      attrs: {
        "data-role": `${prefix}-range`,
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
      },
      text: "",
    },
    doc,
  );
  const next = domCore.createElement(
    "button",
    {
      className: "wf-control wf-table-page-next",
      attrs: {
        type: "button",
        "data-role": `${prefix}-page-next`,
        "aria-label": opts.nextLabel || "Next page",
        "data-focus-key": `workflow:${prefix}:page-next`,
      },
      text: "Next page",
      on: {
        click(event) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          if (typeof opts.onNext === "function") {
            opts.onNext(event);
          }
        },
      },
    },
    doc,
  );
  domCore.appendChildren(pager, [prev, range, next], doc);
  return {
    element: pager,
    previousButton: prev,
    nextButton: next,
    range,
    update(info) {
      const total = toNonNegativeInteger(info.totalRows);
      const pageCount = Math.max(1, toNonNegativeInteger(info.pageCount) || 1);
      const pageIndex = Math.min(Math.max(0, toNonNegativeInteger(info.pageIndex)), pageCount - 1);
      const size = Math.max(1, toNonNegativeInteger(info.pageSize) || 1);
      const startRow = total > 0 ? pageIndex * size + 1 : 0;
      const endRow = total > 0 ? Math.min(total, (pageIndex + 1) * size) : 0;
      const label = typeof opts.itemLabel === "string" && opts.itemLabel ? opts.itemLabel : "items";
      const text = total > 0
        ? `Showing ${label} ${startRow}-${endRow} of ${total} (page ${pageIndex + 1} of ${pageCount})`
        : `No ${label} to show`;
      if (range.textContent !== text) {
        range.textContent = text;
      }
      setControlDisabled(prev, pageIndex <= 0);
      setControlDisabled(next, pageIndex >= pageCount - 1);
      setHidden(pager, pageCount <= 1 || total <= size);
      return { startRow, endRow, pageCount, pageIndex };
    },
  };
}

function taskRowSignature(taskId, node, rowData, model) {
  const fields = [
    taskId,
    node.title,
    node.wave,
    node.status,
    node.statusLabel,
    node.statusTone,
    node.freshnessState,
    node.freshnessLabel,
    node.freshnessIcon,
    node.reason,
    node.reasonText,
    node.lastEvidenceAt,
    node.lastEvidenceLabel,
    node.agent_profile,
    node.agent,
    node.assignmentOverride || node.assignment_override || null,
    Boolean(node.hasOverride),
    node.model_verification || null,
    node.modelVerification || null,
    node.gateStatus || null,
    node.gateLabel || null,
    node.reviewGateSummary || null,
    node.depends_on || null,
    node.dependents || null,
    node.missingDependencies || null,
    node.owned_paths || null,
    node.attempts,
    node.complexity,
    node.risk,
    Boolean(node.testingRequired || node.testing_required),
    Boolean(node.reviewRequired || node.review_required),
    model && model.currentWave ? model.currentWave : "",
    rowData.freshness || "",
    rowData.gateStatus || "",
    rowData.title || "",
    rowData.status || "",
  ];
  try {
    return JSON.stringify(fields);
  } catch {
    return String(fields.join("|"));
  }
}

function renderTaskTable(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const model = opts.model;
  const filterResult = opts.filterResult;
  const allRowsData = (Array.isArray(filterResult && filterResult.tableRows)
    ? filterResult.tableRows
    : []
  ).filter((rowData) => {
    if (!isPlainObject(rowData)) {
      return false;
    }
    return Boolean(cleanText(rowData.nodeId || rowData.id, "", 80));
  });
  const totalRowCount = allRowsData.length;
  const pageSize = Math.max(1, toNonNegativeInteger(opts.pageSize) || TABLE_TASK_WINDOW_SIZE);
  const pageCount = Math.max(1, Math.ceil(totalRowCount / pageSize));
  const pageIndex = Math.min(
    Math.max(0, toNonNegativeInteger(opts.pageIndex)),
    pageCount - 1,
  );
  const pageStart = pageIndex * pageSize;
  const rowsData = allRowsData.slice(pageStart, pageStart + pageSize);
  const orderedIds = [];
  const rowElements = new Map();
  const baseTableClass = "wf-table wf-task-table wf-table-focus-target";
  const table = domCore.createElement(
    "table",
    {
      className: baseTableClass,
      attrs: {
        id: WORKFLOW_TABLE_ID,
        role: "grid",
        "data-role": "workflow-task-table",
        "data-focus-key": "workflow:table-target",
        "data-skip-target": "true",
        "data-total-rows": String(totalRowCount),
        "data-page-index": String(pageIndex),
        "data-page-size": String(pageSize),
        "tabindex": "-1",
        "aria-describedby": "workflow-task-table-help",
        "aria-rowcount": String(totalRowCount + 1),
        "aria-colcount": String(TABLE_COLUMNS.length),
      },
      on: {
        focus() {
          domCore.setAttributeSafe(table, "class", `${baseTableClass} wf-table-row`);
        },
        blur() {
          domCore.setAttributeSafe(table, "class", baseTableClass);
        },
      },
    },
    doc,
  );
  const caption = domCore.createElement(
    "caption",
    {
      className: "wf-table-caption",
      attrs: { id: "workflow-task-table-caption" },
      text:
        `Accessible task table: ${totalRowCount} task${totalRowCount === 1 ? "" : "s"} synchronized with the graph filters and selection. ${WORKFLOW_TABLE_HELP}` +
        (pageCount > 1
          ? ` Showing tasks ${pageStart + 1}-${Math.min(totalRowCount, pageStart + pageSize)} of ${totalRowCount} on page ${pageIndex + 1} of ${pageCount}; use Previous page and Next page to reach every row.`
          : ""),
    },
    doc,
  );
  table.appendChild(caption);
  const thead = domCore.createElement("thead", {}, doc);
  const headerRow = domCore.createElement("tr", { attrs: { role: "row" } }, doc);
  for (const columnLabel of TABLE_COLUMNS) {
    const th = domCore.createElement(
      "th",
      {
        className: "wf-th",
        attrs: { scope: "col", role: "columnheader" },
        text: columnLabel,
      },
      doc,
    );
    headerRow.appendChild(th);
  }
  thead.appendChild(headerRow);
  table.appendChild(thead);
  function taskRowFromEvent(event) {
    let node = event && event.target ? event.target : null;
    let guard = 0;
    while (node && guard < 16) {
      guard += 1;
      if (
        typeof node.getAttribute === "function" &&
        node.getAttribute("data-role") === "workflow-task-row"
      ) {
        return node;
      }
      node = node.parentNode || null;
    }
    return null;
  }

  const tbody = domCore.createElement(
    "tbody",
    {
      on: {
        click(event) {
          const row = taskRowFromEvent(event);
          if (!row) {
            return;
          }
          const taskId = row.getAttribute("data-task-id") || "";
          if (typeof opts.onSelect === "function") {
            try {
              opts.onSelect(taskId, {
                source: "table-row",
                event,
                originElement: row,
                focusKey: row.getAttribute("data-focus-key") || `workflow:table-row:${taskId}`,
              });
            } catch {
              // Callback failures must not break the table.
            }
          }
        },
        keydown(event) {
          const row = taskRowFromEvent(event);
          if (!row) {
            return;
          }
          const taskId = row.getAttribute("data-task-id") || "";
          handleRowKeydown(event, taskId);
        },
      },
    },
    doc,
  );

  const selectedId = typeof opts.selection === "string" && opts.selection ? opts.selection : null;

  function setActiveRow(rowId, rowOptions = {}) {
    const rowOpts = isPlainObject(rowOptions) ? rowOptions : {};
    const targetId = rowElements.has(rowId) ? rowId : orderedIds[0] || null;
    activeRowId = targetId;
    for (const [id, record] of rowElements.entries()) {
      const desired = id === targetId ? "0" : "-1";
      if (record.row.getAttribute && record.row.getAttribute("tabindex") !== desired) {
        domCore.setAttributeSafe(record.row, "tabindex", desired);
      }
    }
    if (targetId && rowElements.has(targetId)) {
      const record = rowElements.get(targetId);
      domCore.setAttributeSafe(table, "aria-activedescendant", record.row.getAttribute("id") || "");
      domCore.setAttributeSafe(table, "data-active-row", targetId);
      if (rowOpts.focus === true) {
        domCore.focusElement(record.row);
      }
    }
    return targetId;
  }

  function moveRowFocus(fromId, key) {
    const index = orderedIds.indexOf(fromId);
    if (index === -1 || orderedIds.length === 0) {
      return null;
    }
    let nextIndex = index;
    if (key === "ArrowDown" || key === "ArrowRight") {
      nextIndex = Math.min(orderedIds.length - 1, index + 1);
    } else if (key === "ArrowUp" || key === "ArrowLeft") {
      nextIndex = Math.max(0, index - 1);
    } else if (key === "Home") {
      nextIndex = 0;
    } else if (key === "End") {
      nextIndex = orderedIds.length - 1;
    } else {
      return null;
    }
    const nextId = orderedIds[nextIndex];
    setActiveRow(nextId, { focus: true });
    return nextId;
  }

  function setSelection(nextSelectedId, selectionOptions = {}) {
    const selectionOpts = isPlainObject(selectionOptions) ? selectionOptions : {};
    const desired = typeof nextSelectedId === "string" && nextSelectedId ? nextSelectedId : null;
    for (const [id, record] of rowElements.entries()) {
      const isSelected = id === desired;
      const nextClass = isSelected ? `${record.baseClass} is-selected` : record.baseClass;
      if (record.row.getAttribute && record.row.getAttribute("class") !== nextClass) {
        domCore.setAttributeSafe(record.row, "class", nextClass);
      }
      domCore.setAttributeSafe(record.row, "aria-selected", isSelected ? "true" : "false");
      domCore.setAttributeSafe(record.row, "data-selected", isSelected ? "true" : "false");
    }
    if (selectionOpts.updateRoving !== false && desired && rowElements.has(desired)) {
      setActiveRow(desired, { focus: false });
    }
    return desired;
  }

  function handleRowKeydown(event, taskId) {
    if (!event || typeof event !== "object") {
      return { handled: false };
    }
    const key = typeof event.key === "string" ? event.key : "";
    if (["ArrowDown", "ArrowUp", "ArrowLeft", "ArrowRight", "Home", "End"].includes(key)) {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      if (typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      const nextId = moveRowFocus(taskId, key);
      return { handled: true, action: "move", taskId: nextId };
    }
    if (key === "Enter" || key === " " || key === "Spacebar") {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      if (typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      const record = rowElements.get(taskId);
      if (typeof opts.onSelect === "function") {
        try {
          opts.onSelect(taskId, {
            source: "table-row",
            event,
            originElement: record ? record.row : null,
            focusKey: record ? record.focusKey : null,
          });
        } catch {
          // Callback failures must not break the table.
        }
      }
      return { handled: true, action: "select", taskId };
    }
    return { handled: false };
  }

  let activeRowId = null;
  const rowCache = opts.rowCache instanceof Map ? opts.rowCache : null;
  for (let index = 0; index < rowsData.length; index += 1) {
    const rowData = rowsData[index];
    if (!isPlainObject(rowData)) {
      continue;
    }
    const taskId = cleanText(rowData.nodeId || rowData.id, "", 80);
    if (!taskId) {
      continue;
    }
    const node =
      (model && model.nodeById && model.nodeById[taskId]) ||
      {
        id: taskId,
        title: rowData.title || "Untitled task",
        wave: rowData.wave || "",
        status: rowData.status || "UNKNOWN",
        statusLabel: rowData.statusLabel || formatCore.formatStatusLabel(rowData.status || "UNKNOWN"),
        statusTone: String(rowData.status || "unknown").toLowerCase(),
        freshnessState: rowData.freshness || "UNKNOWN",
        freshnessLabel: rowData.freshnessLabel || formatCore.formatStatusLabel(rowData.freshness || "UNKNOWN"),
        freshnessIcon: rowData.freshnessIcon || "?",
        reason: rowData.freshnessReason || null,
        reasonText: rowData.freshnessReasonText || "No reason provided.",
        lastEvidenceAt: rowData.lastEvidenceAt || null,
        lastEvidenceLabel: rowData.lastEvidenceLabel || "No evidence timestamp",
        agent_profile: rowData.agentProfile || null,
        agent: rowData.agent || null,
        assignmentOverride: null,
        model_verification: rowData.modelVerification || null,
        modelVerification: formatCore.formatVerificationLevel(rowData.modelVerification || ""),
        gateStatus: rowData.gateStatus || "PENDING",
        gateLabel: rowData.gateLabel || "Gate pending",
        reviewGateSummary: {
          gateStatus: rowData.gateStatus || "PENDING",
          gateLabel: rowData.gateLabel || "Gate pending",
          gateAriaLabel: rowData.gateAriaLabel || rowData.gateLabel || "Gate pending",
        },
        depends_on: rowData.dependsOn || [],
        dependents: rowData.dependents || [],
        owned_paths: rowData.ownedPaths || [],
        attempts: rowData.attempts || 0,
        complexity: rowData.complexity || null,
        risk: rowData.risk || null,
        testingRequired: Boolean(rowData.testingRequired),
        reviewRequired: Boolean(rowData.reviewRequired),
      };
    const isSelected = selectedId === taskId;
    const rowId = `wf-table-row-${safeIdPart(taskId)}`;
    const focusKey = `workflow:table-row:${attrText(taskId, 80)}`;
    const status = cleanText(node.status, "UNKNOWN", 40).toUpperCase();
    const statusLabel = node.statusLabel || formatCore.formatStatusLabel(status);
    const statusTone = cleanText(node.statusTone, status.toLowerCase(), 40);
    const baseClass = `wf-table-row tone-${statusTone}`;
    const rowSignature = taskRowSignature(taskId, node, rowData, model);
    let cachedRecord = rowCache ? rowCache.get(taskId) : null;
    if (cachedRecord && cachedRecord.signature !== rowSignature) {
      rowCache.delete(taskId);
      cachedRecord = null;
    }
    if (cachedRecord) {
      cachedRecord.taskId = taskId;
      cachedRecord.baseClass = baseClass;
      cachedRecord.focusKey = focusKey;
      rowElements.set(taskId, cachedRecord);
      orderedIds.push(taskId);
      tbody.appendChild(cachedRecord.row);
      continue;
    }
    const row = domCore.createElement(
      "tr",
      {
        className: isSelected ? `${baseClass} is-selected` : baseClass,
        attrs: {
          id: rowId,
          role: "row",
          tabindex: "-1",
          "aria-selected": isSelected ? "true" : "false",
          "data-role": "workflow-task-row",
          "data-task-id": attrText(taskId, 80),
          "data-wave": attrText(node.wave || "", 80),
          "data-status": attrText(status, 40),
          "data-freshness-state": attrText(node.freshnessState || "UNKNOWN", 40),
          "data-gate-status": attrText(node.gateStatus || "PENDING", 40),
          "data-selected": isSelected ? "true" : "false",
          "data-focus-key": focusKey,
        },
      },
      doc,
    );

    const idTh = domCore.createElement(
      "th",
      {
        className: "wf-cell wf-cell-id",
        attrs: { scope: "row", role: "rowheader", "data-field": "id" },
        text: taskId,
      },
      doc,
    );
    const titleTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-title",
        attrs: { role: "gridcell", "data-field": "title" },
        text: cleanText(node.title, "Untitled task", 2000),
      },
      doc,
    );
    const waveTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-wave",
        attrs: {
          role: "gridcell",
          "data-field": "wave",
          "data-current":
            model && model.currentWave && node.wave === model.currentWave ? "true" : "false",
        },
        text: `${node.wave || "Unassigned wave"}${
          model && model.currentWave && node.wave === model.currentWave ? " (current wave)" : ""
        }`,
      },
      doc,
    );
    const statusTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-status",
        attrs: { role: "gridcell", "data-field": "status", "data-status": status },
      },
      doc,
    );
    const statusBadge = renderIconBadge(doc, {
      key: status,
      label: statusLabel,
      icon: TASK_STATUS_ICONS[status] || "•",
      tone: statusTone,
      description: `Task status is ${statusLabel}.`,
    });
    statusTd.appendChild(statusBadge);

    const freshnessTd = renderFreshnessCell(doc, node);
    const profileTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-agent-profile",
        attrs: { role: "gridcell", "data-field": "agent_profile" },
        text: node.agent_profile || "Unassigned profile",
      },
      doc,
    );
    const agentTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-agent",
        attrs: { role: "gridcell", "data-field": "agent" },
        text: node.agent || "Unassigned agent",
      },
      doc,
    );
    const override = node.assignmentOverride || node.assignment_override || null;
    const overrideTd = domCore.createElement(
      "td",
      {
        className: `wf-cell wf-cell-override${node.hasOverride ? " is-override" : ""}`,
        attrs: {
          role: "gridcell",
          "data-field": "assignment_override",
          "data-has-override": node.hasOverride ? "true" : "false",
        },
        text: override
          ? `${cleanText(override.label, "Assignment override", 200)} — ${cleanText(
              override.reasonText || override.reason,
              "No override reason recorded.",
              400,
            )}`
          : "No override",
      },
      doc,
    );
    const verificationTd = renderVerificationCell(doc, node);
    const gateTd = renderGateCell(doc, node);
    const dependsOn = Array.isArray(node.depends_on) ? node.depends_on : [];
    const dependents = Array.isArray(node.dependents) ? node.dependents : [];
    const missingDeps = Array.isArray(node.missingDependencies) ? node.missingDependencies : [];
    const dependenciesTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-dependencies",
        attrs: { role: "gridcell", "data-field": "dependencies" },
        text:
          `Depends on: ${dependsOn.length > 0 ? dependsOn.join(", ") : "none"} · ` +
          `Dependents: ${dependents.length > 0 ? dependents.join(", ") : "none"}` +
          `${missingDeps.length > 0 ? ` · Missing dependencies: ${missingDeps.join(", ")}` : ""}`,
      },
      doc,
    );
    const owned = Array.isArray(node.owned_paths) ? node.owned_paths : [];
    const ownedTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-owned-paths",
        attrs: { role: "gridcell", "data-field": "owned_paths" },
        text: owned.length > 0 ? owned.join(", ") : "None recorded",
      },
      doc,
    );
    const flagsTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-flags",
        attrs: { role: "gridcell", "data-field": "flags" },
        text:
          `Attempts: ${toNonNegativeInteger(node.attempts)} · ` +
          `Complexity: ${node.complexity || "Not recorded"} · ` +
          `Risk: ${node.risk || "Not recorded"} · ` +
          `Testing required: ${node.testingRequired || node.testing_required ? "Yes" : "No"} · ` +
          `Review required: ${node.reviewRequired || node.review_required ? "Yes" : "No"}`,
      },
      doc,
    );
    domCore.appendChildren(
      row,
      [
        idTh,
        titleTd,
        waveTd,
        statusTd,
        freshnessTd,
        profileTd,
        agentTd,
        overrideTd,
        verificationTd,
        gateTd,
        dependenciesTd,
        ownedTd,
        flagsTd,
      ],
      doc,
    );
    const record = { row, baseClass, focusKey, taskId, signature: rowSignature };
    if (rowCache) {
      rowCache.set(taskId, record);
    }
    rowElements.set(taskId, record);
    orderedIds.push(taskId);
    tbody.appendChild(row);
  }
  table.appendChild(tbody);
  setSelection(selectedId, { updateRoving: false });

  if (orderedIds.length > 0) {
    setActiveRow(selectedId && rowElements.has(selectedId) ? selectedId : orderedIds[0], {
      focus: false,
    });
  }

  const pageInfo = {
    pageIndex,
    pageCount,
    pageSize,
    totalRows: totalRowCount,
    startRow: totalRowCount > 0 ? pageStart + 1 : 0,
    endRow: Math.min(totalRowCount, pageStart + pageSize),
    windowIds: orderedIds.slice(),
  };
  const pager = createTablePager(doc, {
    prefix: "task-table",
    itemLabel: "tasks",
    previousLabel: "Previous task page",
    nextLabel: "Next task page",
    onPrevious: () => {
      if (pageIndex > 0 && typeof opts.onPageChange === "function") {
        opts.onPageChange(pageIndex - 1, "prev");
      }
    },
    onNext: () => {
      if (pageIndex < pageCount - 1 && typeof opts.onPageChange === "function") {
        opts.onPageChange(pageIndex + 1, "next");
      }
    },
  });
  pager.update({
    pageIndex,
    pageCount,
    pageSize,
    totalRows: totalRowCount,
  });

  return {
    element: table,
    pager: pager.element,
    rows: rowElements,
    orderedIds,
    pageInfo,
    getPageInfo() {
      return {
        ...pageInfo,
        windowIds: orderedIds.slice(),
      };
    },
    getTableElement() {
      return table;
    },
    focusTableTarget() {
      domCore.setAttributeSafe(table, "class", `${baseTableClass} wf-table-row`);
      return domCore.focusElement(table);
    },
    setSelection,
    setActiveRow,
    focusRow(taskId) {
      if (!rowElements.has(taskId)) {
        return false;
      }
      setActiveRow(taskId, { focus: true });
      return true;
    },
    getRowElement(taskId) {
      const record = rowElements.get(taskId);
      return record ? record.row : null;
    },
    getActiveRowId: () => activeRowId,
    handleRowKeydown,
    moveRowFocus,
  };
}

function renderWaveTable(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const model = opts.model;
  const filterResult = opts.filterResult;
  const filteredWaves = Array.isArray(filterResult && filterResult.waves)
    ? filterResult.waves
    : [];
  const activeFilters = Boolean(filterResult && filterResult.hasActiveFilters);
  const allWaves = filteredWaves.filter((wave) => {
    if (!isPlainObject(wave)) {
      return false;
    }
    if (!filterResult || !filterResult.isEmpty) {
      if (!activeFilters) {
        return true;
      }
      return wave.matchedCount > 0;
    }
    return false;
  });
  const totalWaveCount = allWaves.length;
  const pageSize = Math.max(1, toNonNegativeInteger(opts.pageSize) || TABLE_WAVE_WINDOW_SIZE);
  const pageCount = Math.max(1, Math.ceil(totalWaveCount / pageSize));
  const pageIndex = Math.min(Math.max(0, toNonNegativeInteger(opts.pageIndex)), pageCount - 1);
  const pageStart = pageIndex * pageSize;
  const waves = allWaves.slice(pageStart, pageStart + pageSize);
  const table = domCore.createElement(
    "table",
    {
      className: "wf-table wf-wave-table",
      attrs: {
        id: WORKFLOW_WAVE_TABLE_ID,
        role: "grid",
        "data-role": "workflow-wave-table",
        "data-total-rows": String(totalWaveCount),
        "data-page-index": String(pageIndex),
        "data-page-size": String(pageSize),
        "aria-rowcount": String(totalWaveCount + 1),
        "aria-colcount": String(WAVE_TABLE_COLUMNS.length),
      },
    },
    doc,
  );
  const caption = domCore.createElement(
    "caption",
    {
      className: "wf-table-caption",
      attrs: { id: "workflow-wave-table-caption" },
      text:
        "Wave dependency and gate summary (derived). Waves group dependency order; they are not proof of parallel execution. Ownership mode serializes shared-tree writers and the dashboard cannot schedule or parallelize work.",
    },
    doc,
  );
  table.appendChild(caption);
  const thead = domCore.createElement("thead", {}, doc);
  const headRow = domCore.createElement("tr", { attrs: { role: "row" } }, doc);
  for (const columnLabel of WAVE_TABLE_COLUMNS) {
    headRow.appendChild(
      domCore.createElement(
        "th",
        {
          className: "wf-th",
          attrs: { scope: "col", role: "columnheader" },
          text: columnLabel,
        },
        doc,
      ),
    );
  }
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = domCore.createElement("tbody", {}, doc);
  for (const filteredWave of waves) {
    const waveId = cleanText(filteredWave.id, "", 80);
    const fullWave =
      (model && model.waveById && model.waveById[waveId]) || {
        id: waveId,
        status: filteredWave.status || "UNKNOWN",
        statusLabel: filteredWave.statusLabel || formatCore.formatStatusLabel(filteredWave.status || "UNKNOWN"),
        objective: "",
        depends_on: [],
        gateSummary: {},
        gateStatus: "PENDING",
        gateLabel: "Gate pending",
        requiredDimensions: [],
        agentAssignmentSummary: { byAgent: {}, byProfile: {}, overrides: 0 },
      };
    const status = cleanText(fullWave.status, "UNKNOWN", 40).toUpperCase();
    const statusLabel = fullWave.statusLabel || formatCore.formatStatusLabel(status);
    const statusTone = status === "ACCEPTED" ? "completed" : status.toLowerCase();
    const gateSummary = fullWave.gateSummary || fullWave.gate_summary || {};
    const gateStatus = cleanText(
      gateSummary.gateStatus || gateSummary.gate_status || fullWave.gateStatus,
      "PENDING",
      40,
    ).toUpperCase();
    const gateMeta =
      formatCore.GATE_STATUS_META[gateStatus] || formatCore.formatGateStatus(gateStatus);
    const required = Array.isArray(gateSummary.requiredDimensions)
      ? gateSummary.requiredDimensions
      : Array.isArray(fullWave.requiredDimensions)
        ? fullWave.requiredDimensions
        : [];
    const missing = Array.isArray(gateSummary.missingDimensions) ? gateSummary.missingDimensions : [];
    const failed = Array.isArray(gateSummary.failedDimensions) ? gateSummary.failedDimensions : [];
    const effectiveCount = toNonNegativeInteger(gateSummary.effectiveOpenBlockingFindingsCount);
    const isCurrent = Boolean(fullWave.isCurrent || fullWave.is_current || filteredWave.isCurrent);
    const dependsOn = Array.isArray(fullWave.depends_on) ? fullWave.depends_on : [];
    const missingWaveDeps = Array.isArray(fullWave.missingDependencies)
      ? fullWave.missingDependencies
      : [];
    const assignment = fullWave.agentAssignmentSummary || {};
    const byAgent = isPlainObject(assignment.byAgent) ? assignment.byAgent : {};
    const byProfile = isPlainObject(assignment.byProfile) ? assignment.byProfile : {};
    const agentSummaryText = [
      Object.keys(byAgent)
        .sort()
        .map((key) => `${key} (${byAgent[key]})`)
        .join(", ") || "none",
      Object.keys(byProfile)
        .sort()
        .map((key) => `${key} (${byProfile[key]})`)
        .join(", ") || "none",
      `Overrides: ${toNonNegativeInteger(assignment.overrides)}`,
    ];
    const row = domCore.createElement(
      "tr",
      {
        className: `wf-wave-row tone-${statusTone}${isCurrent ? " is-current" : ""}`,
        attrs: {
          role: "row",
          "data-role": "workflow-wave-row",
          "data-wave-id": attrText(waveId, 80),
          "data-current": isCurrent ? "true" : "false",
        },
      },
      doc,
    );
    const waveTh = domCore.createElement(
      "th",
      {
        className: "wf-cell wf-cell-wave-id",
        attrs: { scope: "row", role: "rowheader", "data-field": "wave" },
        text: `${waveId}${isCurrent ? " (current wave)" : ""}`,
      },
      doc,
    );
    const statusTd = domCore.createElement(
      "td",
      { className: "wf-cell", attrs: { role: "gridcell", "data-field": "status" } },
      doc,
    );
    statusTd.appendChild(
      renderIconBadge(doc, {
        key: status,
        label: statusLabel,
        icon: WAVE_STATUS_ICONS[status] || "•",
        tone: statusTone,
        description: `Wave status is ${statusLabel}${isCurrent ? "; this is the current wave" : ""}.`,
      }),
    );
    const objectiveTd = domCore.createElement(
      "td",
      {
        className: "wf-cell",
        attrs: { role: "gridcell", "data-field": "objective" },
        text: cleanText(fullWave.objective, "No objective recorded.", 1200),
      },
      doc,
    );
    const dependsTd = domCore.createElement(
      "td",
      {
        className: "wf-cell",
        attrs: { role: "gridcell", "data-field": "wave_dependencies" },
        text:
          `Depends on: ${dependsOn.length > 0 ? dependsOn.join(", ") : "none"}` +
          `${missingWaveDeps.length > 0 ? ` · Missing wave dependencies: ${missingWaveDeps.join(", ")}` : ""}`,
      },
      doc,
    );
    const tasksTd = domCore.createElement(
      "td",
      {
        className: "wf-cell",
        attrs: { role: "gridcell", "data-field": "tasks" },
        text: `${toNonNegativeInteger(filteredWave.matchedCount)} of ${toNonNegativeInteger(
          filteredWave.taskCount !== undefined ? filteredWave.taskCount : fullWave.taskIds?.length,
        )} tasks`,
      },
      doc,
    );
    const gateTd = domCore.createElement(
      "td",
      {
        className: "wf-cell wf-cell-gate",
        attrs: { role: "gridcell", "data-field": "review_gate", "data-gate-status": gateStatus },
      },
      doc,
    );
    const gateStackBadge = renderIconBadge(doc, {
      key: `gate:${gateStatus}`,
      label: fullWave.gateLabel || gateMeta.label,
      icon: gateMeta.icon,
      tone: gateMeta.tone,
      description: `${gateMeta.label}: ${gateMeta.description} Derived review gate summary; authoritative enforcement remains in orchestration/orchctl.py.`,
    });
    const gateDetails = domCore.createElement(
      "span",
      {
        className: "wf-gate-details",
        text: `Missing: ${missing.length > 0 ? missing.join(", ") : "none"} · Failed: ${
          failed.length > 0 ? failed.join(", ") : "none"
        } · Effective open blocking findings: ${effectiveCount}`,
      },
      doc,
    );
    const gateStack = domCore.createElement(
      "div",
      { className: "wf-cell-stack", attrs: { "data-role": "cell-stack" } },
      doc,
    );
    domCore.appendChildren(gateStack, [gateStackBadge, " ", gateDetails], doc);
    gateTd.appendChild(gateStack);
    const dimsTd = domCore.createElement(
      "td",
      {
        className: "wf-cell",
        attrs: { role: "gridcell", "data-field": "gate_dimensions" },
        text:
          `Required: ${required.length > 0 ? required.join(", ") : "none"} · ` +
          `Missing: ${missing.length > 0 ? missing.join(", ") : "none"} · ` +
          `Failed: ${failed.length > 0 ? failed.join(", ") : "none"}`,
      },
      doc,
    );
    const agentTd = domCore.createElement(
      "td",
      {
        className: "wf-cell",
        attrs: { role: "gridcell", "data-field": "agent_summary" },
        text: `By agent: ${agentSummaryText[0]} · By profile: ${agentSummaryText[1]} · ${agentSummaryText[2]}`,
      },
      doc,
    );
    domCore.appendChildren(
      row,
      [waveTh, statusTd, objectiveTd, dependsTd, tasksTd, gateTd, dimsTd, agentTd],
      doc,
    );
    tbody.appendChild(row);
  }
  table.appendChild(tbody);
  const pageInfo = {
    pageIndex,
    pageCount,
    pageSize,
    totalRows: totalWaveCount,
    startRow: totalWaveCount > 0 ? pageStart + 1 : 0,
    endRow: Math.min(totalWaveCount, pageStart + pageSize),
  };
  const pager = createTablePager(doc, {
    prefix: "wave-table",
    itemLabel: "waves",
    previousLabel: "Previous wave page",
    nextLabel: "Next wave page",
    onPrevious: () => {
      if (pageIndex > 0 && typeof opts.onPageChange === "function") {
        opts.onPageChange(pageIndex - 1, "prev");
      }
    },
    onNext: () => {
      if (pageIndex < pageCount - 1 && typeof opts.onPageChange === "function") {
        opts.onPageChange(pageIndex + 1, "next");
      }
    },
  });
  pager.update(pageInfo);
  return {
    element: table,
    pager: pager.element,
    pageInfo,
    getPageInfo() {
      return { ...pageInfo };
    },
    getTableElement() {
      return table;
    },
  };
}

// --------------------------------------------------------------------------- legend and reviews

function renderLegendSection(doc) {
  const section = domCore.createElement(
    "section",
    {
      className: "wf-legend-section",
      attrs: {
        "data-role": "workflow-legend",
        "aria-labelledby": "workflow-legend-heading",
      },
    },
    doc,
  );
  domCore.appendChildren(
    section,
    [
      domCore.createElement(
        "h3",
        {
          className: "wf-section-heading",
          attrs: { id: "workflow-legend-heading" },
          text: WORKFLOW_LEGEND_HEADING,
        },
        doc,
      ),
      domCore.createElement(
        "p",
        {
          className: "wf-legend-serialization",
          attrs: { "data-role": "serialization-legend" },
          text: SERIALIZATION_LEGEND,
        },
        doc,
      ),
      domCore.createElement(
        "p",
        {
          className: "wf-legend-readonly",
          attrs: { "data-role": "workflow-readonly-note" },
          text: WORKFLOW_READONLY_NOTE,
        },
        doc,
      ),
    ],
    doc,
  );

  const dependencyList = domCore.createElement(
    "ul",
    {
      className: "wf-legend-list wf-dependency-legend",
      attrs: { "aria-label": "Dependency and serialization legend" },
    },
    doc,
  );
  const dependencyEntries = [
    "Wave lanes show dependency order and grouping; they are not proof of parallel execution.",
    "Ownership mode serializes shared-tree writers; only one shared-tree writer is active at a time.",
    "Only fresh-evidence ACTIVE is active; it means fresh evidence within the active time window, not proven process liveness.",
    "The dashboard is read-only: it cannot schedule, start, stop, retry or parallelize work.",
    "Graph positions are not a timeline; the horizontal axis only orders tasks within a wave by dependency topology and task id.",
  ];
  for (const entry of dependencyEntries) {
    const li = domCore.createElement(
      "li",
      { className: "wf-legend-item", text: entry },
      doc,
    );
    domCore.appendChildren(dependencyList, [li], doc);
  }
  domCore.appendChildren(section, [dependencyList], doc);

  const freshnessTitle = domCore.createElement("h4", { text: "Freshness states (evidence-age based, not live liveness)" }, doc);
  const freshnessList = domCore.createElement(
    "ul",
    {
      className: "wf-legend-list wf-freshness-legend",
      attrs: { "aria-label": "Freshness state legend" },
    },
    doc,
  );
  for (const state of formatCore.FRESHNESS_STATES) {
    const meta = formatCore.FRESHNESS_META[state];
    const li = domCore.createElement(
      "li",
      {
        className: `wf-legend-item tone-${meta.tone}`,
        attrs: { "data-freshness-state": state, "data-tone": meta.tone },
      },
      doc,
    );
    const icon = domCore.createElement(
      "span",
      { className: "status-icon", attrs: { "aria-hidden": "true" }, text: meta.icon },
      doc,
    );
    const label = domCore.createElement("span", { className: "status-label", text: meta.label }, doc);
    const desc = domCore.createElement("span", { className: "wf-legend-desc", text: `— ${meta.description}` }, doc);
    domCore.appendChildren(li, [icon, " ", label, " ", desc], doc);
    domCore.appendChildren(freshnessList, [li], doc);
  }
  domCore.appendChildren(section, [freshnessTitle, freshnessList], doc);
  domCore.appendChildren(section, [
    renderLimitationNote(doc, formatCore.ACTIVE_NOT_LIVENESS_LIMITATION, {
      limitation: "active-not-liveness",
      className: "freshness-limitation",
      role: "note",
    }),
  ], doc);

  const statusTitle = domCore.createElement("h4", { text: "Task, wave and review-gate states" }, doc);
  const statusList = domCore.createElement(
    "ul",
    {
      className: "wf-legend-list wf-status-legend",
      attrs: { "aria-label": "Task, wave and review-gate state legend" },
    },
    doc,
  );
  const statusEntries = [
    ["Task PENDING", "Pending", "◷", "waiting", "Task has not started."],
    ["Task IN_PROGRESS", "In progress", "◐", "active", "Task is assigned; freshness indicates whether evidence is active, idle, stale or unknown."],
    ["Task COMPLETED", "Completed", "✓", "completed", "Task completed; review gates may still be pending."],
    ["Task FAILED", "Failed", "✕", "failed", "Task failed."],
    ["Task BLOCKED", "Blocked", "■", "blocked", "Task is blocked."],
    ["Wave ACCEPTED", "Accepted", "✔", "completed", "Wave accepted."],
  ];
  for (const [key, label, icon, tone, description] of statusEntries) {
    const li = domCore.createElement(
      "li",
      {
        className: `wf-legend-item tone-${tone}`,
        attrs: { "data-legend-key": key, "data-tone": tone },
      },
      doc,
    );
    domCore.appendChildren(
      li,
      [
        domCore.createElement("span", { className: "status-icon", attrs: { "aria-hidden": "true" }, text: icon }, doc),
        " ",
        domCore.createElement("span", { className: "status-label", text: label }, doc),
        " ",
        domCore.createElement("span", { className: "wf-legend-desc", text: `— ${description}` }, doc),
      ],
      doc,
    );
    domCore.appendChildren(statusList, [li], doc);
  }
  for (const gateStatus of GATE_ORDER) {
    const meta = formatCore.GATE_STATUS_META[gateStatus];
    const li = domCore.createElement(
      "li",
      {
        className: `wf-legend-item tone-${meta.tone}`,
        attrs: { "data-legend-key": `gate:${gateStatus}`, "data-tone": meta.tone },
      },
      doc,
    );
    domCore.appendChildren(
      li,
      [
        domCore.createElement("span", { className: "status-icon", attrs: { "aria-hidden": "true" }, text: meta.icon }, doc),
        " ",
        domCore.createElement("span", { className: "status-label", text: meta.label }, doc),
        " ",
        domCore.createElement("span", { className: "wf-legend-desc", text: `— ${meta.description}` }, doc),
      ],
      doc,
    );
    domCore.appendChildren(statusList, [li], doc);
  }
  domCore.appendChildren(section, [statusTitle, statusList], doc);

  const verificationTitle = domCore.createElement("h4", { text: "Model verification and data limitations" }, doc);
  domCore.appendChildren(section, [verificationTitle], doc);
  domCore.appendChildren(section, [
    renderLimitationNote(doc, formatCore.VERIFIED_LIMITATION, {
      limitation: "verified-dispatch",
      className: "wf-verified-limitation",
      role: "note",
    }),
    renderLimitationNote(doc, formatCore.DERIVED_AUTHORITY_LIMITATION, {
      limitation: "derived-authority",
      className: "wf-derived-limitation",
      role: "note",
    }),
  ], doc);
  return section;
}

function renderReviewsContent(doc, reviewsData, error) {
  const children = [];
  if (error) {
    children.push(
      domCore.createElement(
        "p",
        {
          className: "wf-notice wf-reviews-error",
          attrs: { "data-role": "workflow-reviews-error", role: "status" },
          text: `Review summary unavailable (${error.code}): ${error.message}. The workflow graph and task details remain available.`,
        },
        doc,
      ),
    );
  }
  if (!isPlainObject(reviewsData)) {
    if (!error) {
      children.push(
        domCore.createElement(
          "p",
          {
            className: "wf-empty-message",
            attrs: { "data-role": "workflow-reviews-empty" },
            text: "No review summary data is available.",
          },
          doc,
        ),
      );
    }
    return children;
  }
  const reviews = Array.isArray(reviewsData.reviews)
    ? reviewsData.reviews.filter((item) => isPlainObject(item))
    : [];
  const reviewCount = toNonNegativeInteger(
    reviewsData.review_count !== undefined ? reviewsData.review_count : reviews.length,
  );
  children.push(
    domCore.createElement(
      "p",
      {
        className: "wf-reviews-summary",
        attrs: { "data-role": "workflow-reviews-summary" },
        text:
          `Reviews recorded: ${reviewCount}. Derived review-gate summary; authoritative gate enforcement remains in orchestration/orchctl.py.` +
          (reviewsData.authority_note
            ? ` ${cleanText(reviewsData.authority_note, "", 500)}`
            : ""),
      },
      doc,
    ),
  );
  const gateSummary = reviewsData.gate_summary;
  if (isPlainObject(gateSummary)) {
    const gateRows = [];
    const scopeEntry = (label, scope) => {
      if (!isPlainObject(scope)) {
        return;
      }
      const status = cleanText(scope.gate_status, "PENDING", 40).toUpperCase();
      const meta = formatCore.GATE_STATUS_META[status] || formatCore.formatGateStatus(status);
      const scopeRow = domCore.createElement(
        "li",
        {
          className: `wf-gate-summary-item tone-${meta.tone}`,
          attrs: { "data-gate-scope": attrText(label, 40), "data-gate-status": status },
        },
        doc,
      );
      const badge = renderIconBadge(doc, {
        key: `gate:${status}`,
        label: meta.label,
        icon: meta.icon,
        tone: meta.tone,
        description: `${meta.label}: ${meta.description}`,
      });
      const details = domCore.createElement(
        "span",
        {
          className: "wf-gate-details",
          text:
            ` ${cleanText(label, "Gate", 80)}: missing dimensions ${
              Array.isArray(scope.missing_dimensions) && scope.missing_dimensions.length > 0
                ? scope.missing_dimensions.join(", ")
                : "none"
            }; failed dimensions ${
              Array.isArray(scope.failed_dimensions) && scope.failed_dimensions.length > 0
                ? scope.failed_dimensions.join(", ")
                : "none"
            }; effective open blocking findings: ${toNonNegativeInteger(
              scope.effective_open_blocking_findings_count,
            )}.`,
        },
        doc,
      );
      domCore.appendChildren(scopeRow, [badge, details], doc);
      gateRows.push(scopeRow);
    };
    scopeEntry("planning", gateSummary.planning);
    const executionScopes = Array.isArray(gateSummary.execution) ? gateSummary.execution : [];
    if (executionScopes.length > 0) {
      const counts = {};
      for (const scope of executionScopes) {
        const status = cleanText(scope && scope.gate_status, "PENDING", 40).toUpperCase();
        counts[status] = (counts[status] || 0) + 1;
      }
      const text = GATE_ORDER.map((status) => `${formatCore.GATE_STATUS_META[status].label}: ${counts[status] || 0}`).join(" · ");
      const execRow = domCore.createElement(
        "li",
        {
          className: "wf-gate-summary-item",
          attrs: { "data-gate-scope": "execution", "data-gate-status": "MIXED" },
          text: `Execution wave gates (${executionScopes.length} waves): ${text}. Detailed wave gates appear in the wave table below.`,
        },
        doc,
      );
      gateRows.push(execRow);
    }
    scopeEntry("final", gateSummary.final);
    if (gateRows.length > 0) {
      const list = domCore.createElement(
        "ul",
        {
          className: "wf-gate-summary-list",
          attrs: { "aria-label": "Derived review gate summary", "data-role": "workflow-gate-summary" },
        },
        doc,
      );
      for (const row of gateRows) {
        domCore.appendChildren(list, [row], doc);
      }
      children.push(list);
    }
  }
  if (reviews.length === 0) {
    children.push(
      domCore.createElement(
        "p",
        {
          className: "wf-empty-message",
          attrs: { "data-role": "workflow-reviews-empty" },
          text: "No reviews are recorded for this project.",
        },
        doc,
      ),
    );
  } else {
    const list = domCore.createElement(
      "ul",
      {
        className: "wf-review-list",
        attrs: { "aria-label": "Recorded reviews and findings", "data-role": "workflow-review-list" },
      },
      doc,
    );
    const limit = Math.min(reviews.length, MAX_REVIEWS_RENDERED);
    for (let index = 0; index < limit; index += 1) {
      const review = reviews[index];
      const li = domCore.createElement(
        "li",
        {
          className: "wf-review-item",
          attrs: { "data-role": "workflow-review-item", "data-review-id": attrText(review.id || "", 80) },
        },
        doc,
      );
      domCore.appendChildren(
        li,
        [
          domCore.createElement(
            "p",
            {
              className: "wf-review-title",
              text: `${cleanText(review.id, "Review", 120)} · ${cleanText(review.phase, "phase", 80)} · ${cleanText(
                review.dimension,
                "dimension",
                120,
              )} · ${cleanText(review.verdict, "UNKNOWN", 40).toUpperCase()}`,
            },
            doc,
          ),
          domCore.createElement(
            "p",
            {
              className: "wf-review-meta",
              text: `Reviewer: ${cleanText(review.reviewer, "Unassigned", 160)} · Wave: ${cleanText(
                review.wave,
                "—",
                80,
              )} · Round: ${review.round === null || review.round === undefined ? "—" : cleanText(review.round, "—", 20)} · Created: ${cleanText(
                review.created_at,
                "No timestamp",
                120,
              )}`,
            },
            doc,
          ),
          domCore.createElement(
            "p",
            {
              className: "wf-review-summary",
              text: cleanText(review.summary, "No summary recorded.", 2000),
            },
            doc,
          ),
        ],
        doc,
      );
      const findings = Array.isArray(review.findings)
        ? review.findings.filter((finding) => isPlainObject(finding))
        : [];
      if (findings.length > 0) {
        const findingsList = domCore.createElement(
          "ul",
          {
            className: "wf-finding-list",
            attrs: { "data-role": "workflow-finding-list" },
          },
          doc,
        );
        const findingLimit = Math.min(findings.length, MAX_FINDINGS_RENDERED);
        for (let fIndex = 0; fIndex < findingLimit; fIndex += 1) {
          const finding = findings[fIndex];
          const fItem = domCore.createElement(
            "li",
            {
              className: "wf-finding-item",
              attrs: { "data-role": "workflow-finding", "data-finding-id": attrText(finding.id || "", 80) },
            },
            doc,
          );
          domCore.appendChildren(
            fItem,
            [
              domCore.createElement(
                "p",
                {
                  className: "wf-finding-title",
                  text: `${cleanText(finding.id, "Finding", 120)} · ${cleanText(
                    finding.severity,
                    "Unknown",
                    40,
                  )} · ${cleanText(finding.status, "UNKNOWN", 40)}`,
                },
                doc,
              ),
              domCore.createElement(
                "p",
                {
                  className: "wf-finding-component",
                  text: `Component: ${cleanText(finding.component, "—", 400)}`,
                },
                doc,
              ),
              domCore.createElement(
                "p",
                {
                  className: "wf-finding-description",
                  text: cleanText(finding.description, "No description provided.", 2000),
                },
                doc,
              ),
            ],
            doc,
          );
          domCore.appendChildren(findingsList, [fItem], doc);
        }
        if (findings.length > findingLimit) {
          domCore.appendChildren(findingsList, [
            domCore.createElement(
              "li",
              {
                className: "wf-empty-message",
                text: `Showing first ${findingLimit} of ${findings.length} findings in this review.`,
              },
              doc,
            ),
          ], doc);
        }
        domCore.appendChildren(li, [findingsList], doc);
      }
      domCore.appendChildren(list, [li], doc);
    }
    children.push(list);
    if (reviews.length > limit) {
      children.push(
        domCore.createElement(
          "p",
          {
            className: "wf-empty-message",
            text: `Showing first ${limit} of ${reviews.length} reviews. Use the reviews API for filtered queries.`,
          },
          doc,
        ),
      );
    }
  }
  return children;
}

// --------------------------------------------------------------------------- mount

/**
 * Mount the integrated workflow view inside `container`.
 *
 * @param {Element} container
 * @param {object} [context] shell context (`apiGet`, `apiGetEnvelope`, `revision`,
 *   `projectId`, `stateStore`, `getViewState`, `updateViewState`, `announce`,
 *   `styles`/`loadStylesheet`, optional `waveGroups`, `viewportSize`/`viewport`,
 *   `reducedMotion`, `document`, `window`)
 * @returns {Promise<object>} view handle
 */
export async function mount(container, context = {}) {
  if (!container || typeof container.appendChild !== "function") {
    throw new TypeError("Workflow view requires a container element with appendChild.");
  }
  const ctx = isPlainObject(context) ? context : {};
  const doc = resolveDocument(container, ctx);
  if (
    !doc ||
    typeof doc.createElement !== "function" ||
    typeof doc.createTextNode !== "function"
  ) {
    throw new TypeError("Workflow view requires a document with DOM creation helpers.");
  }
  const projectId = resolveProjectId(ctx);
  const apiGet = resolveApiGet(ctx);
  const apiGetEnvelope = resolveApiGetEnvelope(ctx);
  const viewInstance = ++workflowInstanceCounter;
  const viewPrefix = safeIdPart(ctx.idPrefix || `workflow-view-${viewInstance}`);

  void ensureWorkflowStylesheet(ctx, doc);
  void taskDrawer.ensureWorkflowControlsStylesheet(ctx, doc);
  void workflowFilters.ensureFiltersStylesheet(ctx, doc);

  const persisted = (() => {
    try {
      if (typeof ctx.getViewState === "function") {
        const value = ctx.getViewState("workflow", projectId);
        if (isPlainObject(value)) {
          return value;
        }
      }
      if (ctx.stateStore && typeof ctx.stateStore.getViewState === "function") {
        const value = ctx.stateStore.getViewState("workflow", projectId);
        if (isPlainObject(value)) {
          return value;
        }
      }
    } catch {
      // View-state reads are best effort.
    }
    return isPlainObject(ctx.viewState) ? ctx.viewState : {};
  })();

  const persistedSelection = (() => {
    const raw = persisted.selection;
    if (typeof raw === "string" && taskDrawer.isValidTaskId(raw)) {
      return raw;
    }
    if (isPlainObject(raw)) {
      for (const field of ["taskId", "task_id", "nodeId", "id"]) {
        if (typeof raw[field] === "string" && taskDrawer.isValidTaskId(raw[field])) {
          return raw[field];
        }
      }
    }
    return null;
  })();

  const waveGroups = Array.isArray(ctx.waveGroups)
    ? ctx.waveGroups.filter((group) => isPlainObject(group) && typeof group.id === "string")
    : Array.isArray(persisted.waveGroups)
      ? persisted.waveGroups.filter((group) => isPlainObject(group) && typeof group.id === "string")
      : [];

  const state = {
    destroyed: false,
    loadToken: 0,
    initialResult: null,
    model: null,
    filterResult: null,
    reviews: null,
    reviewsError: null,
    filtersHandle: null,
    filtersState: null,
    drawerHandle: null,
    graphHandle: null,
    tableHandle: null,
    selection: persistedSelection,
    activeNodeId: persistedSelection,
    collapseState: collapseCore.createCollapseState({
      collapsed: isPlainObject(persisted.collapsed) ? persisted.collapsed : undefined,
      selection: persistedSelection,
      filters: isPlainObject(persisted.filters) ? persisted.filters : undefined,
      waveGroups,
    }),
    viewport: null,
    viewportPrefs: isPlainObject(persisted.viewport) ? persisted.viewport : null,
    waveGroups,
    revision: typeof ctx.revision === "string" ? ctx.revision : null,
    drawerOpen: false,
    drawerOriginElement: null,
    drawerOriginFocusKey: null,
    drawerOriginSource: null,
    loading: true,
    refreshing: false,
    lastError: null,
    renderStats: null,
    lastTimings: null,
    graphRenderCount: 0,
    graphRenderKey: null,
    graphDomElements: 0,
    tableUpdateCount: 0,
    tableTaskRowCache: new Map(),
    tableTaskPageIndex: 0,
    tableWavePageIndex: 0,
    tableDomStats: null,
    lastIntegratedUpdate: null,
    viewportToolbar: null,
    viewportPersistence: null,
    ignoreFilterNotifications: false,
    pendingRefresh: null,
    sse: null,
    sseUnsubscribe: null,
    sseSubscribedConnection: null,
    connection: "idle",
    panGesture: null,
    viewportActionHandler: null,
    wheelHandler: null,
    pointerDownHandler: null,
    pointerMoveHandler: null,
    pointerUpHandler: null,
    pointerCancelHandler: null,
  };
  state.collapseState = collapseCore.updateCollapseContext(state.collapseState, {
    selection: state.selection,
    waveGroups: state.waveGroups,
  });
  state.viewportPersistence = viewportCore.createViewportPersistenceScheduler({
    persist(viewportState) {
      if (state.destroyed || !isPlainObject(viewportState)) {
        return;
      }
      persistViewState({
        viewport: {
          zoom: viewportState.zoom,
          panX: viewportState.panX,
          panY: viewportState.panY,
        },
      });
    },
    ...(typeof ctx.setTimeout === "function" ? { setTimeout: ctx.setTimeout } : {}),
    ...(typeof ctx.clearTimeout === "function" ? { clearTimeout: ctx.clearTimeout } : {}),
    ...(isPlainObject(ctx.viewportPersistence) ? ctx.viewportPersistence : {}),
  });

  const reducedMotion = (() => {
    if (typeof ctx.reducedMotion === "boolean") {
      return ctx.reducedMotion;
    }
    const win = ctx.window || (doc && doc.defaultView) || null;
    return viewportCore.prefersReducedMotion({
      matchMedia: win && typeof win.matchMedia === "function" ? win.matchMedia.bind(win) : undefined,
    });
  })();

  function isRealBrowserDocument(documentRef) {
    if (!documentRef) {
      return false;
    }
    if (documentRef.defaultView && typeof documentRef.defaultView === "object") {
      return true;
    }
    return (
      typeof globalThis !== "undefined" &&
      typeof globalThis.window !== "undefined" &&
      globalThis.document === documentRef
    );
  }

  function handleSseStatus(info) {
    if (state.destroyed) {
      return;
    }
    const raw = isPlainObject(info) ? info.state || info.connectionState : info;
    const normalized = sseCore.normalizeSseState(raw);
    if (normalized === state.sseSubscribedConnection) {
      return;
    }
    state.sseSubscribedConnection = normalized;
    state.connection = normalized;
    if (typeof ctx.setConnectionState === "function") {
      try {
        ctx.setConnectionState(normalized);
      } catch {
        // Shell connection status updates are best effort.
      }
    } else if (typeof ctx.announceConnection === "function") {
      try {
        ctx.announceConnection(normalized);
      } catch {
        // Announcement queue updates are best effort.
      }
    }
  }

  function setupSse() {
    if (state.sse || state.destroyed) {
      return state.sse;
    }
    let client = null;
    let created = false;
    if (ctx.sseClient && typeof ctx.sseClient === "object") {
      client = ctx.sseClient;
    } else {
      const autoCreate =
        ctx.sse !== false &&
        ctx.disableSse !== true &&
        (ctx.enableSse === true ||
          typeof ctx.eventSourceFactory === "function" ||
          typeof ctx.createSseClient === "function" ||
          isRealBrowserDocument(doc));
      if (autoCreate) {
        const factory =
          typeof ctx.createSseClient === "function" ? ctx.createSseClient : sseCore.createSseClient;
        try {
          client = factory(projectId, {
            eventSourceFactory: ctx.eventSourceFactory,
            EventSource: ctx.EventSource,
            fetchImpl: ctx.fetchImpl,
            timers: ctx.timers,
            retryMs: ctx.retryMs,
            maxRetryMs: ctx.maxRetryMs,
            maxReconnectAttempts: ctx.maxReconnectAttempts,
            pollIntervalMs: ctx.pollIntervalMs,
            pollTimeoutMs: ctx.pollTimeoutMs,
            coalesceMs: ctx.coalesceMs,
            onRefetch: (info) => refresh(info),
            onStatusChange: (info) => handleSseStatus(info),
          });
          created = true;
        } catch {
          client = null;
        }
      }
    }
    if (!client) {
      return null;
    }
    state.sse = client;
    if (!created) {
      if (typeof client.subscribeStatus === "function") {
        try {
          const unsubscribe = client.subscribeStatus((info) => handleSseStatus(info));
          state.sseUnsubscribe = typeof unsubscribe === "function" ? unsubscribe : null;
        } catch {
          // Status subscription is best effort.
        }
      }
      try {
        const currentStatus =
          typeof client.getStatus === "function"
            ? client.getStatus()
            : typeof client.getState === "function" && client.getState()
              ? client.getState().status
              : null;
        if (currentStatus) {
          handleSseStatus({ state: currentStatus });
        }
      } catch {
        // Current status sync is best effort.
      }
    }
    if (typeof client.start === "function") {
      try {
        client.start();
      } catch {
        // Connection start failures leave rendering functional.
      }
    }
    return client;
  }

  function resolveViewportSize() {
    if (isPlainObject(ctx.viewportSize)) {
      const width = Number(ctx.viewportSize.width);
      const height = Number(ctx.viewportSize.height);
      if (Number.isFinite(width) && width > 0 && Number.isFinite(height) && height > 0) {
        return { width, height };
      }
    }
    if (isPlainObject(ctx.viewport)) {
      const width = Number(ctx.viewport.width);
      const height = Number(ctx.viewport.height);
      if (Number.isFinite(width) && width > 0 && Number.isFinite(height) && height > 0) {
        return { width, height };
      }
    }
    const win = ctx.window || (doc && doc.defaultView) || null;
    const width =
      win && Number.isFinite(win.innerWidth) && win.innerWidth > 0
        ? win.innerWidth
        : graphRegion && Number.isFinite(graphRegion.clientWidth) && graphRegion.clientWidth > 0
          ? graphRegion.clientWidth
          : 960;
    const height =
      win && Number.isFinite(win.innerHeight) && win.innerHeight > 0
        ? Math.max(480, Math.round(win.innerHeight * 0.6))
        : 600;
    return { width, height };
  }

  // ---------------------------------------------------------------- skeleton
  const root = domCore.createElement(
    "section",
    {
      className: "wf-workflow-view views-wf",
      attrs: {
        "data-role": "workflow-view",
        "aria-labelledby": `${viewPrefix}-heading`,
        "aria-busy": "true",
      },
    },
    doc,
  );
  const header = domCore.createElement("header", { className: "wf-header" }, doc);
  const heading = domCore.createElement(
    "h2",
    {
      className: "wf-heading",
      attrs: { id: `${viewPrefix}-heading` },
      text: WORKFLOW_HEADING,
    },
    doc,
  );
  const projectLine = domCore.createElement(
    "p",
    {
      className: "wf-project-line",
      attrs: { "data-role": "workflow-project-line" },
      text: projectId ? `Project: ${projectId}` : "Project unavailable",
    },
    doc,
  );
  const headerActions = domCore.createElement(
    "div",
    { className: "wf-header-actions", attrs: { "data-role": "workflow-actions" } },
    doc,
  );
  const headerRetry = renderRefreshButton(doc, {
    label: WORKFLOW_RETRY_LABEL,
    role: "workflow-refetch",
    focusKey: "workflow:retry",
    onClick: () => {
      void retry();
    },
  });
  headerActions.appendChild(headerRetry);
  domCore.appendChildren(header, [heading, projectLine, headerActions], doc);
  root.appendChild(header);

  const summaryHost = domCore.createElement(
    "div",
    { className: "wf-summary", attrs: { "data-role": "workflow-summary-host" } },
    doc,
  );
  root.appendChild(summaryHost);

  const statusHost = domCore.createElement(
    "div",
    { className: "wf-status-host", attrs: { "data-role": "workflow-status-host" } },
    doc,
  );
  root.appendChild(statusHost);

  const bodyHost = domCore.createElement(
    "div",
    { className: "wf-body", attrs: { "data-role": "workflow-body" } },
    doc,
  );
  setHidden(bodyHost, true);
  root.appendChild(bodyHost);

  const filtersHost = domCore.createElement(
    "div",
    { className: "wf-filters-host", attrs: { "data-role": "workflow-filters-host" } },
    doc,
  );
  const graphToolbar = domCore.createElement(
    "div",
    { className: "wf-graph-toolbar", attrs: { "data-role": "workflow-graph-toolbar" } },
    doc,
  );
  const viewportHost = domCore.createElement(
    "div",
    { className: "wf-viewport-host", attrs: { "data-role": "workflow-viewport-host" } },
    doc,
  );
  const collapseHost = domCore.createElement(
    "div",
    { className: "wf-collapse-host", attrs: { "data-role": "workflow-collapse-host" } },
    doc,
  );
  domCore.appendChildren(graphToolbar, [viewportHost, collapseHost], doc);

  const graphSection = domCore.createElement(
    "section",
    {
      className: "wf-graph-section",
      attrs: {
        "aria-labelledby": "workflow-graph-heading",
        "data-role": "workflow-graph-section",
      },
    },
    doc,
  );
  const graphHeading = domCore.createElement(
    "h3",
    {
      className: "wf-section-heading",
      attrs: { id: "workflow-graph-heading" },
      text: WORKFLOW_GRAPH_HEADING,
    },
    doc,
  );
  const graphHelp = domCore.createElement(
    "p",
    { className: "wf-section-note", attrs: { "data-role": "workflow-graph-help" }, text: WORKFLOW_GRAPH_HELP },
    doc,
  );
  function focusTaskTableTarget() {
    if (state.tableHandle && typeof state.tableHandle.focusTableTarget === "function") {
      return state.tableHandle.focusTableTarget();
    }
    const target = findFocusKey(root, "workflow:table-target");
    if (target && typeof target.getAttribute === "function" && target.getAttribute("tabindex") === "-1") {
      if (typeof target.setAttribute === "function") {
        const currentClass = target.getAttribute("class") || "";
        const nextClass = currentClass.includes("wf-table-row")
          ? currentClass
          : `${currentClass} wf-table-row`.trim();
        domCore.setAttributeSafe(target, "class", nextClass);
      }
      return domCore.focusElement(target);
    }
    if (typeof domCore.focusElement === "function" && tableHost && typeof tableHost.setAttribute === "function") {
      return domCore.focusElement(tableHost);
    }
    return false;
  }

  const skipToTableLink = domCore.createElement(
    "a",
    {
      className: "wf-control wf-table-link",
      attrs: {
        href: `#${WORKFLOW_TABLE_ID}`,
        "data-role": "workflow-table-link",
        "data-focus-key": "workflow:table-link",
      },
      text: "Skip graph to accessible task table",
      on: {
        click(event) {
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
          if (event && typeof event.stopPropagation === "function") {
            event.stopPropagation();
          }
          focusTaskTableTarget();
        },
      },
    },
    doc,
  );
  const graphRegion = domCore.createElement(
    "div",
    {
      className: "wf-graph-viewport",
      attrs: {
        role: "region",
        "aria-label": "Scrollable workflow dependency graph",
        "aria-describedby": "workflow-graph-help-adjacent",
        tabindex: "0",
        "data-role": "workflow-graph-region",
        "data-focus-key": "workflow:graph-region",
      },
    },
    doc,
  );
  const graphFreshnessLimitation = domCore.createElement(
    "p",
    {
      className: "wf-limitation wf-freshness-limitation",
      attrs: {
        id: "workflow-graph-help-adjacent",
        "data-role": "workflow-freshness-limitation",
        "data-limitation": "active-not-liveness",
      },
      text: `${formatCore.ACTIVE_NOT_LIVENESS_LIMITATION} ${formatCore.VERIFIED_LIMITATION}`,
    },
    doc,
  );
  const selectionStatus = domCore.createElement(
    "p",
    {
      className: "wf-selection-status",
      attrs: {
        "data-role": "workflow-selection-status",
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
      },
      text: "No task selected.",
    },
    doc,
  );
  domCore.appendChildren(
    graphSection,
    [graphHeading, graphHelp, skipToTableLink, graphToolbar, graphRegion, graphFreshnessLimitation, selectionStatus],
    doc,
  );

  const legendSection = renderLegendSection(doc);

  const reviewsSection = domCore.createElement(
    "section",
    {
      className: "wf-reviews-section",
      attrs: {
        "aria-labelledby": "workflow-reviews-heading",
        "data-role": "workflow-reviews-section",
      },
    },
    doc,
  );
  const reviewsHeading = domCore.createElement(
    "h3",
    {
      className: "wf-section-heading",
      attrs: { id: "workflow-reviews-heading" },
      text: WORKFLOW_REVIEWS_HEADING,
    },
    doc,
  );
  const reviewsHost = domCore.createElement(
    "div",
    { className: "wf-reviews-content", attrs: { "data-role": "workflow-reviews-content" } },
    doc,
  );
  domCore.appendChildren(reviewsSection, [reviewsHeading, reviewsHost], doc);

  const tableSection = domCore.createElement(
    "section",
    {
      className: "wf-table-section",
      attrs: {
        "aria-labelledby": "workflow-table-heading",
        "data-role": "workflow-table-section",
      },
    },
    doc,
  );
  const tableHeading = domCore.createElement(
    "h3",
    {
      className: "wf-section-heading",
      attrs: { id: "workflow-table-heading" },
      text: WORKFLOW_TABLE_HEADING,
    },
    doc,
  );
  const tableHelp = domCore.createElement(
    "p",
    {
      className: "wf-section-note",
      attrs: { id: "workflow-task-table-help", "data-role": "workflow-table-help" },
      text: WORKFLOW_TABLE_HELP,
    },
    doc,
  );
  const tableHost = domCore.createElement(
    "div",
    {
      className: "wf-table-host",
      attrs: {
        "data-role": "workflow-table-host",
        "data-focus-key": "workflow:table-host",
        tabindex: "-1",
      },
    },
    doc,
  );
  const tableLimitations = domCore.createElement(
    "div",
    { className: "wf-table-limitations", attrs: { "data-role": "workflow-table-limitations" } },
    doc,
  );
  domCore.appendChildren(
    tableLimitations,
    [
      renderLimitationNote(doc, formatCore.ACTIVE_NOT_LIVENESS_LIMITATION, {
        limitation: "active-not-liveness",
        className: "freshness-limitation",
      }),
      renderLimitationNote(doc, formatCore.VERIFIED_LIMITATION, {
        limitation: "verified-dispatch",
        className: "wf-verified-limitation",
      }),
      renderLimitationNote(doc, formatCore.DERIVED_AUTHORITY_LIMITATION, {
        limitation: "derived-authority",
        className: "wf-derived-limitation",
      }),
    ],
    doc,
  );
  domCore.appendChildren(tableSection, [tableHeading, tableHelp, tableHost, tableLimitations], doc);

  const drawerHost = domCore.createElement(
    "div",
    { className: "wf-drawer-host", attrs: { "data-role": "workflow-drawer-host" } },
    doc,
  );

  domCore.appendChildren(
    bodyHost,
    [filtersHost, graphSection, legendSection, reviewsSection, tableSection, drawerHost],
    doc,
  );
  root.appendChild(bodyHost);
  container.appendChild(root);

  // ---------------------------------------------------------------- focus and selection helpers

  function persistViewState(extra = {}) {
    if (state.destroyed) {
      return;
    }
    const patch = {
      selection: state.selection,
      collapsed: state.collapseState,
      revision: state.revision,
      ...extra,
    };
    try {
      if (typeof ctx.updateViewState === "function") {
        ctx.updateViewState(patch, "workflow", projectId);
      } else if (ctx.stateStore && typeof ctx.stateStore.updateViewState === "function") {
        ctx.stateStore.updateViewState("workflow", patch, projectId);
      }
    } catch {
      // View-state persistence is best effort and never blocks interaction.
    }
  }

  function persistViewport() {
    if (!state.viewport) {
      return;
    }
    persistViewState({
      viewport: {
        zoom: state.viewport.zoom,
        panX: state.viewport.panX,
        panY: state.viewport.panY,
      },
    });
  }

  function syncFilterMetadata(extra = {}) {
    if (state.destroyed) {
      persistViewState(extra);
      return;
    }
    if (!state.filtersHandle) {
      persistViewState(extra);
      return;
    }
    state.ignoreFilterNotifications = true;
    try {
      state.filtersHandle.update({
        selection: state.selection,
        collapsed: state.collapseState,
        revision: state.revision,
        source: "metadata",
        announce: false,
        persistViewState: true,
        ...extra,
      });
    } catch {
      // Metadata sync is best effort; persistence follows below.
    } finally {
      state.ignoreFilterNotifications = false;
    }
    persistViewState(extra);
  }

  function currentTaskElement(taskId, preferredKey = null) {
    if (!taskId) {
      return null;
    }
    if (preferredKey) {
      const preferred = findFocusKey(root, preferredKey);
      if (preferred) {
        return preferred;
      }
    }
    if (state.graphHandle) {
      const nodeEl = state.graphHandle.getNodeElement(taskId);
      if (nodeEl) {
        return nodeEl;
      }
    }
    if (state.tableHandle) {
      const rowEl = state.tableHandle.getRowElement(taskId);
      if (rowEl) {
        return rowEl;
      }
    }
    return null;
  }

  function updateSelectionStatus() {
    domCore.clearElement(selectionStatus);
    if (!state.model) {
      selectionStatus.appendChild(
        domCore.createTextNode("No task selected.", doc),
      );
      return;
    }
    if (!state.selection) {
      selectionStatus.appendChild(
        domCore.createTextNode(
          "No task selected. Choose a task node in the graph or a row in the accessible table to open task details.",
          doc,
        ),
      );
      return;
    }
    const node = state.model.nodeById ? state.model.nodeById[state.selection] : null;
    const parts = [
      node
        ? `Selected task ${state.selection}: ${cleanText(node.title, "Untitled task", 200)}.`
        : `Selected task ${state.selection} is not in the current workflow snapshot.`,
    ];
    const hiddenByFilter =
      state.filterResult &&
      Array.isArray(state.filterResult.nodeIds) &&
      !state.filterResult.nodeIds.includes(state.selection);
    if (hiddenByFilter) {
      parts.push("The selected task is currently hidden by the active filters.");
    }
    if (state.graphHandle) {
      const visibility = collapseCore.selectionVisibility(state.graphHandle.layout, state.selection);
      if (visibility.hidden) {
        parts.push(`The selected task is hidden in the graph by ${visibility.reason || "collapse"} and remains available in the accessible table.`);
      }
    }
    if (state.drawerOpen) {
      parts.push("Task details panel is open.");
    }
    selectionStatus.appendChild(domCore.createTextNode(parts.join(" "), doc));
  }

  function updateHeaderSummary() {
    domCore.clearElement(summaryHost);
    if (!state.model) {
      return;
    }
    const model = state.model;
    const badgeRow = domCore.createElement(
      "div",
      { className: "wf-summary-badges", attrs: { "data-role": "workflow-summary-badges" } },
      doc,
    );
    domCore.appendChildren(
      badgeRow,
      [
        renderIconBadge(doc, {
          key: "read-only",
          label: "Read-only dashboard view",
          icon: "◇",
          tone: "verified",
          description: WORKFLOW_READONLY_NOTE,
        }),
        " ",
        renderIconBadge(doc, {
          key: "derived",
          label: "Derived view",
          icon: "◇",
          tone: "derived",
          description: formatCore.DERIVED_AUTHORITY_LIMITATION,
        }),
        " ",
        renderIconBadge(doc, {
          key: model.currentWave ? `wave:${model.currentWave}` : "wave:none",
          label: model.currentWave ? `Current wave: ${model.currentWave}` : "No current wave",
          icon: model.currentWave ? "◐" : "○",
          tone: model.currentWave ? "active" : "idle",
          description: model.currentWave
            ? `Current wave is ${model.currentWave}; wave lanes group dependency order and do not imply parallel execution.`
            : "No current wave is selected in canonical state.",
          attrs: { "data-role": "current-wave-badge" },
        }),
      ],
      doc,
    );
    const stats = domCore.createElement(
      "dl",
      { className: "wf-summary-list", attrs: { "aria-label": "Workflow summary" } },
      doc,
    );
    const addStat = (key, label, value) => {
      const dt = domCore.createElement("dt", { text: label }, doc);
      const dd = domCore.createElement(
        "dd",
        { attrs: { "data-summary-key": key }, text: String(value) },
        doc,
      );
      domCore.appendChildren(stats, [dt, dd], doc);
    };
    addStat("stage", "Stage", model.stage || "Unknown");
    addStat("plan_version", "Plan version", model.planVersion !== undefined ? model.planVersion : "—");
    addStat("approved_plan_version", "Approved plan", model.approvedPlanVersion !== undefined && model.approvedPlanVersion !== null ? model.approvedPlanVersion : "—");
    addStat("current_wave", "Current wave", model.currentWave || "None");
    addStat("tasks", "Tasks", model.counts ? model.counts.tasks : model.nodes.length);
    addStat("waves", "Waves", model.counts ? model.counts.waves : model.waves.length);
    addStat("edges", "Task dependency edges", model.counts ? model.counts.edges : model.edges.length);
    addStat("wave_edges", "Wave dependency edges", model.counts ? model.counts.waveEdges : model.waveEdges.length);
    const freshnessCounts = model.freshnessSummary && isPlainObject(model.freshnessSummary.counts)
      ? model.freshnessSummary.counts
      : {};
    const freshnessText = formatCore.FRESHNESS_STATES.map((key) => `${key} ${toNonNegativeInteger(freshnessCounts[key])}`).join(" · ");
    addStat("freshness_counts", "Freshness counts", freshnessText);
    domCore.appendChildren(summaryHost, [badgeRow, stats], doc);
  }

  function renderStatusRefresh() {
    domCore.clearElement(statusHost);
    if (!state.model) {
      statusHost.appendChild(renderWorkflowLoading(doc, projectId));
      return;
    }
    const line = domCore.createElement(
      "p",
      {
        className: "wf-refreshing-indicator",
        attrs: {
          "data-role": "workflow-refreshing",
          role: "status",
          "aria-live": "polite",
        },
        text: WORKFLOW_REFRESHING_MESSAGE,
      },
      doc,
    );
    statusHost.appendChild(line);
  }

  function renderStatusErrorNotice(info) {
    domCore.clearElement(statusHost);
    statusHost.appendChild(
      renderWorkflowError(doc, info, {
        projectId,
        retryLabel: WORKFLOW_RETRY_LABEL,
        onRetry: () => {
          void retry();
        },
      }),
    );
  }

  function clearStatusHost() {
    domCore.clearElement(statusHost);
  }

  function handleViewportStateChange(nextState, options = {}) {
    if (!nextState || state.destroyed) {
      return;
    }
    const opts = isPlainObject(options) ? options : {};
    const previous = state.viewport;
    state.viewport = nextState;
    const semanticChanged =
      !previous ||
      !previous.semanticZoom ||
      previous.semanticZoom.level !== nextState.semanticZoom.level ||
      previous.semanticZoom.labelMode !== nextState.semanticZoom.labelMode;
    const focusKey = opts.focusKey || captureFocusKeyWithin(graphSection, doc);
    if (semanticChanged) {
      renderGraphRegion({ focusKey, force: true });
    } else if (state.graphHandle) {
      state.graphHandle.updateViewport(nextState);
      renderViewportBar(nextState);
      if (focusKey && focusKey.startsWith("workflow:graph-region")) {
        restoreFocusKey(graphSection, focusKey);
      }
    }
    const eventType = opts.event && typeof opts.event.type === "string" ? opts.event.type : "";
    const persistReason =
      typeof opts.persistReason === "string" && opts.persistReason
        ? opts.persistReason
        : eventType === "wheel"
          ? "wheel"
          : eventType === "keydown"
            ? "keyboard"
            : eventType === "pointermove"
              ? "idle"
              : "action";
    if (state.viewportPersistence) {
      state.viewportPersistence.schedule(nextState, persistReason);
    } else {
      persistViewport();
    }
  }

  function handleViewportControlAction(action, providedState, event) {
    if (state.destroyed || !state.viewport) {
      return;
    }
    const current = state.viewport;
    let next = null;
    const useProvided =
      providedState &&
      typeof providedState === "object" &&
      providedState !== current;
    if (useProvided) {
      next = providedState;
    } else if (action === "zoom-in") {
      next = viewportCore.zoomIn(current, { anchor: null });
    } else if (action === "zoom-out") {
      next = viewportCore.zoomOut(current, { anchor: null });
    } else if (action === "fit") {
      const layout = state.graphHandle ? state.graphHandle.layout : null;
      next = viewportCore.fitToBounds(current, {
        layout: layout || undefined,
        viewport: resolveViewportSize(),
      });
    } else if (action === "reset") {
      next = viewportCore.resetViewport(current);
    } else {
      return;
    }
    if (!next) {
      return;
    }
    const eventType = event && typeof event.type === "string" ? event.type : "";
    handleViewportStateChange(next, {
      focusKey: captureFocusKeyWithin(graphSection, doc),
      event,
      persistReason: eventType === "keydown" ? "keyboard" : "action",
    });
  }

  function renderViewportBar(viewportState) {
    if (!viewportState || state.destroyed) {
      return;
    }
    let toolbar = state.viewportToolbar;
    if (!toolbar) {
      toolbar = viewportCore.renderViewportControls(doc, {
        state: viewportState,
        idPrefix: `${viewPrefix}-viewport`,
        onAction: (action, nextState, event) => {
          handleViewportControlAction(action, nextState, event);
          if (event && typeof event.preventDefault === "function") {
            event.preventDefault();
          }
        },
      });
      if (toolbar._viewportButtons instanceof Map) {
        for (const [action, button] of toolbar._viewportButtons.entries()) {
          domCore.setAttributeSafe(button, "data-focus-key", `workflow:viewport:${action}`);
        }
      }
      state.viewportToolbar = toolbar;
      viewportHost.appendChild(toolbar);
    } else {
      viewportCore.syncViewportControls(toolbar, viewportState);
    }
  }

  function handleCollapseToggle(waveId, groupId, action) {
    if (state.destroyed) {
      return;
    }
    const isGroup = typeof groupId === "string" && groupId;
    const targetId = isGroup ? groupId : waveId;
    if (!targetId) {
      return;
    }
    const collapse = action === "collapse-wave" || action === "collapse-group";
    state.collapseState = isGroup
      ? collapseCore.setGroupCollapsed(state.collapseState, targetId, collapse)
      : collapseCore.setWaveCollapsed(state.collapseState, targetId, collapse);
    state.collapseState = collapseCore.updateCollapseContext(state.collapseState, {
      selection: state.selection,
      filters: state.filtersState ? state.filtersState.filters : undefined,
      revision: state.revision,
      waveGroups: state.waveGroups,
    });
    syncFilterMetadata();
    renderGraphRegion({ focusKey: `workflow:collapse:${isGroup ? "group" : "wave"}:${targetId}` });
    updateSelectionStatus();
  }

  function renderCollapseControls(layout) {
    const active = doc.activeElement || null;
    const activeKey =
      active && collapseHost.contains && collapseHost.contains(active)
        ? focusKeyForElement(active)
        : null;
    domCore.clearElement(collapseHost);
    if (!layout) {
      return;
    }
    const waveControls = collapseCore
      .getWaveToggleControls(layout, state.collapseState)
      .filter((control) => {
        const lane = (layout.lanes || []).find((item) => item.waveId === control.waveId || item.id === control.waveId);
        return lane && !lane.hidden;
      });
    const groupControls = layout.groups && layout.groups.length > 0
      ? collapseCore.getGroupToggleControls(layout, state.collapseState)
      : [];
    const controls = [...groupControls, ...waveControls];
    if (controls.length === 0) {
      return;
    }
    const toolbar = domCore.createElement(
      "div",
      {
        className: "wf-collapse-controls",
        attrs: {
          role: "toolbar",
          "aria-label": "Collapse and expand waves and groups",
          "data-role": "collapse-controls",
        },
      },
      doc,
    );
    for (const control of controls) {
      const isGroup = typeof control.groupId === "string" && control.groupId;
      const targetId = isGroup ? control.groupId : control.waveId;
      const focusKey = `workflow:collapse:${isGroup ? "group" : "wave"}:${targetId}`;
      const button = domCore.createElement(
        "button",
        {
          className: "wf-control wf-collapse-control",
          attrs: {
            type: "button",
            "data-role": "collapse-control",
            "data-collapse-action": control.action,
            [isGroup ? "data-group-id" : "data-wave-id"]: attrText(targetId, 80),
            "aria-expanded": control.ariaExpanded,
            "aria-controls": control.ariaControls,
            "aria-label": attrText(control.ariaLabel, 300),
            "aria-keyshortcuts": "Enter Space",
            title: attrText(control.ariaLabel, 300),
            "data-focus-key": focusKey,
          },
          text: control.label,
          on: {
            click(event) {
              if (event && typeof event.preventDefault === "function") {
                event.preventDefault();
              }
              handleCollapseToggle(control.waveId, control.groupId, control.action);
            },
          },
        },
        doc,
      );
      toolbar.appendChild(button);
    }
    collapseHost.appendChild(toolbar);
    if (activeKey) {
      restoreFocusKey(collapseHost, activeKey);
    }
  }

  function handleGraphActiveChange(taskId) {
    if (typeof taskId === "string" && taskId) {
      state.activeNodeId = taskId;
    }
    updateSelectionStatus();
  }

  function handleGraphNodeSelect(taskId, meta = {}) {
    const info = isPlainObject(meta) ? meta : {};
    return selectTask(taskId, {
      source: "graph-node",
      originElement: info.originElement || (state.graphHandle ? state.graphHandle.getNodeElement(taskId) : null),
      focusKey: info.focusKey || `workflow:graph-node:${taskId}`,
      event: info.event || null,
    });
  }

  function handleTableRowSelect(taskId, meta = {}) {
    const info = isPlainObject(meta) ? meta : {};
    return selectTask(taskId, {
      source: "table-row",
      originElement: info.originElement || (state.tableHandle ? state.tableHandle.getRowElement(taskId) : null),
      focusKey: info.focusKey || `workflow:table-row:${taskId}`,
      event: info.event || null,
    });
  }

  function handleShouldSuppressActivation(event) {
    if (!state.panGesture) {
      return false;
    }
    if (!viewportCore.shouldSuppressNodeActivation(state.panGesture)) {
      return false;
    }
    viewportCore.suppressAccidentalNodeActivation(event, state.panGesture);
    return true;
  }

  function graphRenderSignature() {
    const filterResult = state.filterResult;
    const nodeIds = filterResult && Array.isArray(filterResult.nodeIds) ? filterResult.nodeIds : [];
    const collapse = state.collapseState || {};
    const waves = Array.isArray(collapse.waves) ? collapse.waves : [];
    const groups = Array.isArray(collapse.groups) ? collapse.groups : [];
    const semantic =
      state.viewport && state.viewport.semanticZoom
        ? state.viewport.semanticZoom.level
        : "initial";
    const waveGroupsKey = Array.isArray(state.waveGroups)
      ? state.waveGroups
          .map((group) => `${group.id}:${Array.isArray(group.waveIds) ? group.waveIds.join(",") : ""}`)
          .join("|")
      : "";
    const budgetKey = isPlainObject(ctx.renderBudget)
      ? JSON.stringify(ctx.renderBudget)
      : "default";
    return [
      state.revision || "",
      semantic,
      nodeIds.join(","),
      waves.join(","),
      groups.join(","),
      waveGroupsKey,
      budgetKey,
    ].join("|");
  }

  function renderGraphRegion(options = {}) {
    if (!state.model) {
      return { rendered: false, stats: null };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = opts.focusKey || captureFocusKeyWithin(graphSection, doc);
    state.collapseState = collapseCore.updateCollapseContext(state.collapseState, {
      selection: state.selection,
      filters: state.filtersState ? state.filtersState.filters : state.filterResult ? state.filterResult.filters : undefined,
      revision: state.revision,
      waveGroups: state.waveGroups,
    });
    const preSignature = graphRenderSignature();
    if (!opts.force && state.graphHandle && state.graphRenderKey === preSignature) {
      if (typeof state.graphHandle.setSelection === "function") {
        state.graphHandle.setSelection(state.selection, { updateRoving: false });
      }
      return { rendered: false, stats: state.renderStats };
    }
    const graph = renderWorkflowGraph(doc, {
      model: state.model,
      filterResult: state.filterResult,
      collapseState: state.collapseState,
      waveGroups: state.waveGroups,
      selection: state.selection,
      viewportState: state.viewport,
      viewportSize: resolveViewportSize(),
      zoom:
        !state.viewport && state.viewportPrefs && state.viewportPrefs.zoom !== undefined
          ? state.viewportPrefs.zoom
          : undefined,
      panX:
        !state.viewport && state.viewportPrefs && state.viewportPrefs.panX !== undefined
          ? state.viewportPrefs.panX
          : undefined,
      panY:
        !state.viewport && state.viewportPrefs && state.viewportPrefs.panY !== undefined
          ? state.viewportPrefs.panY
          : undefined,
      reducedMotion,
      idPrefix: "workflow-graph",
      onSelect: handleGraphNodeSelect,
      onActiveChange: handleGraphActiveChange,
      shouldSuppressActivation: handleShouldSuppressActivation,
      layoutOptions: isPlainObject(ctx.layoutOptions) ? ctx.layoutOptions : undefined,
      budget: isPlainObject(ctx.renderBudget) ? ctx.renderBudget : undefined,
    });
    state.graphHandle = graph;
    state.viewport = graph.viewport;
    state.renderStats = graph.stats;
    state.lastTimings = graph.timings;
    state.graphRenderCount += 1;
    state.graphDomElements = countDomElements(graph.element);
    state.collapseState = graph.collapseState || state.collapseState;
    domCore.clearElement(graphRegion);
    graphRegion.appendChild(graph.element);
    domCore.setAttributeSafe(graphRegion, "data-render-mode", graph.renderMode);
    domCore.setAttributeSafe(graphRegion, "data-node-count", String(graph.stats.nodeCount));
    domCore.setAttributeSafe(graphRegion, "data-edge-count", String(graph.stats.edgeCount));
    domCore.setAttributeSafe(graphRegion, "data-lane-count", String(graph.stats.laneCount));
    domCore.setAttributeSafe(graphRegion, "data-dom-elements", String(graph.stats.domElementCount));
    domCore.setAttributeSafe(graphRegion, "data-graph-dom-elements", String(state.graphDomElements));
    domCore.setAttributeSafe(graphRegion, "data-semantic-zoom", graph.semanticLevel);
    domCore.setAttributeSafe(graphRegion, "data-render-bounded", graph.stats.bounded ? "true" : "false");
    if (graph.renderMode === "progressive" && graph.stats.omittedNodes > 0) {
      const note = domCore.createElement(
        "p",
        {
          className: "wf-render-note",
          attrs: { "data-role": "workflow-render-note", role: "status" },
          text: `Bounded rendering shows ${graph.stats.nodeCount} of ${graph.stats.totalNodeCount} tasks; ${graph.stats.omittedNodes} tasks are omitted from the graph by the render budget. Use filters, collapse/expand controls, zoom or the complete accessible table to inspect every task.`,
        },
        doc,
      );
      graphRegion.appendChild(note);
    }
    renderViewportBar(graph.viewport);
    renderCollapseControls(graph.layout);
    state.graphRenderKey = graphRenderSignature();
    if (focusKey) {
      restoreFocusKey(graphSection, focusKey);
    }
    return { rendered: true, stats: graph.stats };
  }

  function tableRegionSignature(isEmptyResult) {
    const filterResult = state.filterResult;
    const nodeIds =
      filterResult && Array.isArray(filterResult.nodeIds) ? filterResult.nodeIds : [];
    const waves =
      filterResult && Array.isArray(filterResult.waves)
        ? filterResult.waves.map((wave) => [
            wave && wave.id,
            wave && wave.matchedCount,
            wave && wave.taskCount !== undefined ? wave.taskCount : null,
          ])
        : [];
    const tableRows =
      filterResult && Array.isArray(filterResult.tableRows)
        ? filterResult.tableRows.map((row) => row && (row.nodeId || row.id))
        : [];
    return JSON.stringify([
      state.revision || "",
      isEmptyResult ? "empty" : "ready",
      filterResult && filterResult.emptyMessage ? filterResult.emptyMessage : "",
      nodeIds,
      tableRows,
      waves,
      state.tableTaskPageIndex,
      state.tableWavePageIndex,
      TABLE_TASK_WINDOW_SIZE,
      TABLE_WAVE_WINDOW_SIZE,
    ]);
  }

  function renderTableRegion(options = {}) {
    if (!state.model) {
      return;
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = opts.focusKey || captureFocusKeyWithin(tableSection, doc);
    const isEmptyResult = !state.filterResult || Boolean(state.filterResult.isEmpty);
    const signature = tableRegionSignature(isEmptyResult);
    if (
      opts.force !== true &&
      state.tableRenderKey === signature &&
      state.tableTaskTableElement &&
      state.tableTaskTableElement.parentNode
    ) {
      if (focusKey) {
        restoreFocusKey(tableSection, focusKey);
      }
      return;
    }
    state.tableRenderKey = signature;
    domCore.clearElement(tableHost);
    state.tableHandle = null;
    state.tableTaskTableElement = null;
    state.tableWaveTableElement = null;
    state.tableUpdateCount += 1;
    if (isEmptyResult) {
      const message = state.filterResult
        ? state.filterResult.emptyMessage || FILTERED_EMPTY_MESSAGE
        : state.model.emptyMessage || NO_PLAN_MESSAGE;
      const empty = domCore.createElement(
        "p",
        {
          className: "wf-empty-message",
          attrs: { "data-role": "workflow-table-empty", role: "status" },
          text: message,
        },
        doc,
      );
      tableHost.appendChild(empty);
      state.tableDomStats = {
        tableHostElements: countDomElements(tableHost),
        taskTableElements: 0,
        waveTableElements: 0,
        taskWindowRows: 0,
        waveWindowRows: 0,
        totalTaskRows: 0,
        totalWaveRows: 0,
      };
      if (focusKey) {
        restoreFocusKey(tableSection, focusKey);
      }
      return;
    }
    const onTaskPageChange = (nextPage, direction) => {
      state.tableTaskPageIndex = Math.max(0, toNonNegativeInteger(nextPage));
      renderTableRegion({
        focusKey:
          direction === "prev"
            ? "workflow:task-table:page-prev"
            : "workflow:task-table:page-next",
      });
    };
    const onWavePageChange = (nextPage, direction) => {
      state.tableWavePageIndex = Math.max(0, toNonNegativeInteger(nextPage));
      renderTableRegion({
        focusKey:
          direction === "prev"
            ? "workflow:wave-table:page-prev"
            : "workflow:wave-table:page-next",
      });
    };
    const taskTable = renderTaskTable(doc, {
      model: state.model,
      filterResult: state.filterResult,
      selection: state.selection,
      onSelect: handleTableRowSelect,
      pageSize: TABLE_TASK_WINDOW_SIZE,
      pageIndex: state.tableTaskPageIndex,
      rowCache: state.tableTaskRowCache,
      onPageChange: onTaskPageChange,
    });
    const taskPageInfo = taskTable.getPageInfo();
    state.tableTaskPageIndex = taskPageInfo.pageIndex;
    state.tableHandle = taskTable;
    state.tableTaskTableElement = taskTable.element;
    const wrap = domCore.createElement(
      "div",
      {
        className: "wf-table-wrap",
        attrs: {
          role: "region",
          "aria-label": "Scrollable accessible task table",
          tabindex: "0",
          "data-role": "workflow-task-table-wrap",
          "data-focus-key": "workflow:table-wrap",
        },
      },
      doc,
    );
    wrap.appendChild(taskTable.element);
    tableHost.appendChild(wrap);
    if (taskTable.pager) {
      tableHost.appendChild(taskTable.pager);
    }
    const waveTable = renderWaveTable(doc, {
      model: state.model,
      filterResult: state.filterResult,
      pageSize: TABLE_WAVE_WINDOW_SIZE,
      pageIndex: state.tableWavePageIndex,
      onPageChange: onWavePageChange,
    });
    const wavePageInfo = waveTable.getPageInfo();
    state.tableWavePageIndex = wavePageInfo.pageIndex;
    if (wavePageInfo.totalRows > 0) {
      state.tableWaveTableElement = waveTable.element;
      const waveWrap = domCore.createElement(
        "div",
        {
          className: "wf-table-wrap",
          attrs: {
            role: "region",
            "aria-label": "Scrollable wave gate and dependency table",
            tabindex: "0",
            "data-role": "workflow-wave-table-wrap",
            "data-focus-key": "workflow:wave-table-wrap",
          },
        },
        doc,
      );
      waveWrap.appendChild(waveTable.element);
      tableHost.appendChild(waveWrap);
      if (waveTable.pager) {
        tableHost.appendChild(waveTable.pager);
      }
    } else {
      tableHost.appendChild(
        domCore.createElement(
          "p",
          {
            className: "wf-empty-message",
            attrs: { "data-role": "workflow-wave-table-empty" },
            text: "No waves match the active filters.",
          },
          doc,
        ),
      );
    }
    state.tableDomStats = {
      tableHostElements: countDomElements(tableHost),
      taskTableElements: countDomElements(taskTable.element),
      waveTableElements: state.tableWaveTableElement
        ? countDomElements(state.tableWaveTableElement)
        : 0,
      taskWindowRows: taskTable.orderedIds.length,
      waveWindowRows: wavePageInfo.totalRows > 0
        ? Math.min(wavePageInfo.pageSize, wavePageInfo.totalRows - (wavePageInfo.pageIndex * wavePageInfo.pageSize))
        : 0,
      totalTaskRows: taskPageInfo.totalRows,
      totalWaveRows: wavePageInfo.totalRows,
    };
    if (focusKey) {
      restoreFocusKey(tableSection, focusKey);
    }
  }

  function renderReviewsRegion() {
    domCore.clearElement(reviewsHost);
    const content = renderReviewsContent(doc, state.reviews, state.reviewsError);
    for (const node of content) {
      reviewsHost.appendChild(domCore.isDomNode(node) ? node : domCore.createTextNode(String(node), doc));
    }
  }

  function renderAll(options = {}) {
    const opts = isPlainObject(options) ? options : {};
    updateHeaderSummary();
    renderGraphRegion({ focusKey: opts.focusKey });
    renderTableRegion({ focusKey: opts.focusKey });
    renderReviewsRegion();
    updateSelectionStatus();
    if (opts.focusKey) {
      restoreFocusKey(container, opts.focusKey);
    }
  }

  function applyFilterResult(source) {
    if (!state.model) {
      return { graphRendered: false, tableUpdated: false };
    }
    const focusKey = captureFocusKeyWithin(container, doc);
    const tableUpdateBefore = state.tableUpdateCount;
    const graphOutcome = renderGraphRegion({ focusKey });
    renderTableRegion({ focusKey });
    updateSelectionStatus();
    // The filter component updates its own metadata (selection/focus/collapsed).
    persistViewState({ revision: state.revision });
    return {
      graphRendered: Boolean(graphOutcome && graphOutcome.rendered),
      tableUpdated: state.tableUpdateCount !== tableUpdateBefore,
    };
  }

  function handleFiltersChange(payload) {
    if (state.destroyed || state.ignoreFilterNotifications || !isPlainObject(payload)) {
      return;
    }
    const startedAt = nowMs();
    state.filtersState = payload.state || state.filtersState;
    state.filterResult =
      payload.result ||
      (payload.state && payload.state.result) ||
      (state.filtersState && state.filtersState.result) ||
      state.filterResult;
    if (state.filtersState && isPlainObject(state.filtersState.filters)) {
      state.collapseState = collapseCore.updateCollapseContext(state.collapseState, {
        selection: state.selection,
        filters: state.filtersState.filters,
        revision: state.revision,
        waveGroups: state.waveGroups,
      });
    }
    const outcome = applyFilterResult(payload.source || "user");
    state.lastIntegratedUpdate = {
      source: payload.source || "user",
      durationMs: nowMs() - startedAt,
      graphRendered: outcome.graphRendered,
      tableUpdated: outcome.tableUpdated,
      matchedCount: state.filterResult ? toNonNegativeInteger(state.filterResult.matchedCount) : 0,
      graphDomElements: state.graphDomElements,
      tableDomElements: state.tableDomStats ? state.tableDomStats.tableHostElements : 0,
      graphRenderCount: state.graphRenderCount,
      tableUpdateCount: state.tableUpdateCount,
    };
  }

  function mountDrawerOnce() {
    if (state.drawerHandle) {
      return state.drawerHandle;
    }
    state.drawerHandle = taskDrawer.mountTaskDrawer(drawerHost, {
      document: doc,
      idPrefix: "workflow-task-drawer",
      loadTask: loadTaskDetail,
      onNavigateTask: handleDrawerDependencyNavigate,
      onDependencyNavigate: handleDrawerDependencyNavigate,
      onOpen: () => {
        state.drawerOpen = true;
        updateSelectionStatus();
      },
      onTaskLoaded: () => {
        state.drawerOpen = true;
        updateSelectionStatus();
      },
      onClose: handleDrawerClose,
    });
    return state.drawerHandle;
  }

  async function loadTaskDetail(taskId) {
    if (state.destroyed) {
      return { ok: false, error: { code: "error", message: "Workflow view is no longer mounted." } };
    }
    if (!taskDrawer.isValidTaskId(taskId)) {
      return { ok: false, error: { code: "invalid_task_id", message: "Task id is not valid." } };
    }
    if (state.model && state.model.noPlan) {
      return { ok: false, error: { code: "not_found", message: "task not found" } };
    }
    if (state.model && state.model.nodeById && !state.model.nodeById[taskId]) {
      return {
        ok: false,
        error: {
          code: "stale_task",
          message: `Task ${taskId} is no longer part of the current workflow snapshot.`,
        },
      };
    }
    const path = `/api/projects/${projectId}/tasks/${taskId}`;
    const raw = await apiGet(path);
    let data = raw;
    if (isPlainObject(raw) && isPlainObject(raw.data) && (typeof raw.ok === "boolean" || raw.error !== undefined)) {
      if (raw.ok === false) {
        return {
          ok: false,
          error: raw.error || { code: "error", message: "Task details could not be loaded." },
        };
      }
      data = raw.data;
    }
    if (isPlainObject(data) && data.ok === false) {
      return {
        ok: false,
        error: data.error || { code: "error", message: "Task details could not be loaded." },
      };
    }
    if (!isPlainObject(data)) {
      const error = new Error("Task detail response was not in the expected shape.");
      error.code = "invalid_response";
      throw error;
    }
    return data;
  }

  function handleDrawerDependencyNavigate(taskId, meta = {}) {
    if (!taskDrawer.isValidTaskId(taskId)) {
      return false;
    }
    state.selection = taskId;
    state.activeNodeId = taskId;
    if (state.graphHandle) {
      state.graphHandle.setSelection(taskId);
    }
    if (state.tableHandle) {
      state.tableHandle.setSelection(taskId);
    }
    updateSelectionStatus();
    syncFilterMetadata();
    if (state.drawerHandle) {
      state.drawerOpen = true;
      void state.drawerHandle.open(taskId, {
        origin: state.drawerOriginElement,
        originFocusKey: state.drawerOriginFocusKey || `workflow:graph-node:${taskId}`,
        originTaskId: state.drawerOriginElement ? undefined : taskId,
        preserveOrigin: true,
        focus: true,
      });
    }
    return true;
  }

  function handleDrawerClose(info = {}) {
    state.drawerOpen = false;
    const closeInfo = isPlainObject(info) ? info : {};
    updateSelectionStatus();
    if (closeInfo.reason === "destroy" || state.destroyed) {
      return;
    }
    const focusKey =
      state.drawerOriginFocusKey ||
      (state.selection ? `workflow:graph-node:${state.selection}` : null);
    if (focusKey) {
      const current = findFocusKey(container, focusKey);
      if (current) {
        domCore.focusElement(current);
      } else if (state.selection) {
        const preferred = currentTaskElement(state.selection);
        if (preferred) {
          domCore.focusElement(preferred);
        }
      }
    }
  }

  function selectTask(taskId, selectOptions = {}) {
    if (state.destroyed) {
      return Promise.resolve({ ok: false, reason: "unmounted" });
    }
    const opts = isPlainObject(selectOptions) ? selectOptions : {};
    const id = typeof taskId === "string" ? taskId : "";
    state.selection = id;
    state.activeNodeId = id;
    const origin =
      opts.originElement ||
      currentTaskElement(id, opts.focusKey) ||
      (state.tableHandle ? state.tableHandle.getRowElement(id) : null) ||
      (state.graphHandle ? state.graphHandle.getNodeElement(id) : null);
    if (opts.focusKey) {
      state.drawerOriginFocusKey = opts.focusKey;
    } else if (origin) {
      state.drawerOriginFocusKey = focusKeyForElement(origin);
    } else {
      state.drawerOriginFocusKey = id ? `workflow:graph-node:${id}` : null;
    }
    state.drawerOriginElement = origin || null;
    state.drawerOriginSource = opts.source || null;
    if (state.graphHandle) {
      state.graphHandle.setSelection(id);
    }
    if (state.tableHandle) {
      state.tableHandle.setSelection(id);
    }
    updateSelectionStatus();
    syncFilterMetadata();
    const drawer = mountDrawerOnce();
    const openOptions = {
      origin: state.drawerOriginElement,
      originFocusKey: state.drawerOriginFocusKey,
      originTaskId: id || null,
    };
    if (opts.preserveOrigin === true) {
      openOptions.preserveOrigin = true;
    }
    state.drawerOpen = true;
    updateSelectionStatus();
    const promise = Promise.resolve(drawer.open(id, openOptions)).then((result) => {
      if (state.destroyed) {
        return result;
      }
      state.drawerOpen = Boolean(drawer.isOpen && drawer.isOpen());
      updateSelectionStatus();
      return result;
    });
    return promise;
  }

  function renderInitialError(info) {
    domCore.clearElement(statusHost);
    setHidden(bodyHost, true);
    statusHost.appendChild(
      renderWorkflowError(doc, info, {
        projectId,
        retryLabel: WORKFLOW_ERROR_RETRY_LABEL,
        onRetry: () => {
          void retry();
        },
      }),
    );
  }

  function setBusy(busy) {
    const value = Boolean(busy);
    domCore.setAttributeSafe(root, "aria-busy", value ? "true" : "false");
    domCore.setAttributeSafe(container, "aria-busy", value ? "true" : "false");
  }

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const token = ++state.loadToken;
    const initial = opts.initial === true || !state.model;
    const focusKey =
      typeof opts.focusKey === "string" && opts.focusKey
        ? opts.focusKey
        : captureFocusKey(container, doc);
    state.loading = initial;
    state.refreshing = !initial;
    state.lastError = null;
    setBusy(true);
    if (initial) {
      renderStatusRefresh();
    } else {
      renderStatusRefresh();
    }
    const workflowPath = `/api/projects/${projectId}/workflow`;
    const reviewsPath = `/api/projects/${projectId}/reviews`;
    const workflowOutcomePromise = Promise.resolve()
      .then(() => apiGetEnvelope(workflowPath))
      .then((env) => ({ ok: true, env }), (error) => ({ ok: false, error }));
    const reviewsOutcomePromise = Promise.resolve()
      .then(() => apiGetEnvelope(reviewsPath))
      .then((env) => ({ ok: true, env }), (error) => ({ ok: false, error }));
    const [workflowOutcome, reviewsOutcome] = await Promise.all([
      workflowOutcomePromise,
      reviewsOutcomePromise,
    ]);
    if (state.destroyed || token !== state.loadToken) {
      return { ok: false, reason: "superseded" };
    }
    try {
      if (!workflowOutcome.ok) {
        throw workflowOutcome.error;
      }
      const envelope = workflowOutcome.env;
      if (isPlainObject(envelope) && envelope.ok === false) {
        const envelopeError = isPlainObject(envelope.error) ? envelope.error : {};
        const error = new Error(
          typeof envelopeError.message === "string" && envelopeError.message
            ? envelopeError.message
            : "Workflow request failed.",
        );
        error.code = typeof envelopeError.code === "string" ? envelopeError.code : "error";
        error.status = Number.isInteger(envelope.status) ? envelope.status : 0;
        throw error;
      }
      const data = extractEnvelopeData(envelope);
      if (!isPlainObject(data)) {
        const error = new Error("Workflow response was not in the expected shape.");
        error.code = "invalid_response";
        throw error;
      }
      const newModel = buildDagModel(data);
      const previousReviews = state.reviews;
      state.model = newModel;
      if (isPlainObject(envelope) && typeof envelope.revision === "string" && envelope.revision) {
        state.revision = envelope.revision;
      } else if (typeof ctx.revision === "string" && ctx.revision) {
        state.revision = ctx.revision;
      }
      if (reviewsOutcome.ok) {
        const reviewsEnvelope = reviewsOutcome.env;
        if (isPlainObject(reviewsEnvelope) && reviewsEnvelope.ok === false) {
          state.reviews = previousReviews;
          const envelopeError = isPlainObject(reviewsEnvelope.error) ? reviewsEnvelope.error : {};
          state.reviewsError = normalizeWorkflowError({
            code: typeof envelopeError.code === "string" ? envelopeError.code : "error",
            message:
              typeof envelopeError.message === "string" && envelopeError.message
                ? envelopeError.message
                : "Reviews request failed.",
            status: Number.isInteger(reviewsEnvelope.status) ? reviewsEnvelope.status : 0,
          });
        } else {
          const reviewsData = extractEnvelopeData(reviewsEnvelope);
          if (isPlainObject(reviewsData)) {
            state.reviews = reviewsData;
            state.reviewsError = null;
          } else {
            state.reviews = previousReviews;
            state.reviewsError = {
              code: "invalid_response",
              message: "Reviews response was not in the expected shape.",
              status: 0,
              degraded: false,
            };
          }
        }
      } else {
        state.reviews = previousReviews;
        state.reviewsError = normalizeWorkflowError(reviewsOutcome.error);
      }
      if (!state.filtersHandle) {
        state.filtersHandle = workflowFilters.mount(filtersHost, {
          ...ctx,
          model: state.model,
          selection: state.selection,
          collapsed: state.collapseState,
          revision: state.revision,
          headingLevel: 3,
          idPrefix: "workflow-filters",
          onChange: handleFiltersChange,
          announce: typeof ctx.announce === "function" ? ctx.announce : undefined,
          coalesceInput: ctx.coalesceFilterInput !== false,
          coalesceSelects: ctx.coalesceFilterSelects === true,
          debounceMs:
            ctx.filterDebounceMs !== undefined
              ? ctx.filterDebounceMs
              : ctx.debounceMs !== undefined
                ? ctx.debounceMs
                : DEFAULT_FILTER_DEBOUNCE_MS,
          ...(isPlainObject(ctx.filterTimers) ? { timer: ctx.filterTimers } : {}),
          ...(typeof ctx.filterSetTimeout === "function" ? { setTimeout: ctx.filterSetTimeout } : {}),
          ...(typeof ctx.filterClearTimeout === "function" ? { clearTimeout: ctx.filterClearTimeout } : {}),
          ...(typeof ctx.filterNow === "function" ? { now: ctx.filterNow } : {}),
        });
        state.filtersState = state.filtersHandle.getState();
        state.filterResult = state.filtersHandle.getResult();
      } else {
        state.ignoreFilterNotifications = true;
        let updateResult = null;
        try {
          updateResult = state.filtersHandle.update({
            model: state.model,
            revision: state.revision,
            selection: state.selection,
            collapsed: state.collapseState,
            source: "sse",
            announce: false,
            persistViewState: false,
          });
        } finally {
          state.ignoreFilterNotifications = false;
        }
        if (updateResult && updateResult.state) {
          state.filtersState = updateResult.state;
          state.filterResult = updateResult.result || updateResult.state.result;
        } else {
          const activeFilters = state.filtersState ? state.filtersState.filters : {};
          state.filterResult = filterWorkflow(state.model, activeFilters);
        }
      }
      if (state.filtersState && isPlainObject(state.filtersState.filters)) {
        state.collapseState = collapseCore.updateCollapseContext(state.collapseState, {
          selection: state.selection,
          filters: state.filtersState.filters,
          revision: state.revision,
          waveGroups: state.waveGroups,
        });
      }
      clearStatusHost();
      setHidden(bodyHost, false);
      renderAll({ focusKey });
      state.loading = false;
      state.refreshing = false;
      setBusy(false);
      domCore.setAttributeSafe(root, "data-workflow-state", newModel.noPlan ? "no-plan" : "ready");
      domCore.setAttributeSafe(root, "data-revision", state.revision || "");
      persistViewState({
        selection: state.selection,
        collapsed: state.collapseState,
        revision: state.revision,
        viewport: state.viewport
          ? { zoom: state.viewport.zoom, panX: state.viewport.panX, panY: state.viewport.panY }
          : undefined,
      });
      if (focusKey) {
        restoreFocusKey(container, focusKey);
      }
      state.initialResult = {
        ok: true,
        model: state.model,
        revision: state.revision,
        reviewsError: state.reviewsError,
      };
      return state.initialResult;
    } catch (error) {
      if (state.destroyed || token !== state.loadToken) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeWorkflowError(error);
      state.lastError = info;
      state.loading = false;
      state.refreshing = false;
      setBusy(false);
      if (state.model) {
        renderStatusErrorNotice(info);
        if (focusKey) {
          restoreFocusKey(container, focusKey);
        }
        return { ok: false, error: info, preserved: true };
      }
      renderInitialError(info);
      state.initialResult = { ok: false, error: info };
      return { ok: false, error: info };
    }
  }

  function retry() {
    if (state.destroyed) {
      return Promise.resolve({ ok: false, reason: "unmounted" });
    }
    if (state.pendingRefresh) {
      return state.pendingRefresh;
    }
    const focusKey = captureFocusKey(container, doc);
    const promise = load({ initial: !state.model, focusKey }).finally(() => {
      if (state.pendingRefresh === promise) {
        state.pendingRefresh = null;
      }
    });
    state.pendingRefresh = promise;
    return promise;
  }

  function refresh(info = {}) {
    if (state.destroyed) {
      return Promise.resolve({ ok: false, reason: "unmounted" });
    }
    if (state.pendingRefresh) {
      return state.pendingRefresh;
    }
    const refreshInfo = isPlainObject(info) ? info : {};
    const focusKey = captureFocusKey(container, doc);
    const promise = load({
      initial: !state.model,
      focusKey,
      revision: typeof refreshInfo.revision === "string" ? refreshInfo.revision : null,
    }).finally(() => {
      if (state.pendingRefresh === promise) {
        state.pendingRefresh = null;
      }
    });
    state.pendingRefresh = promise;
    return promise;
  }

  // ---------------------------------------------------------------- graph interaction listeners

  state.viewportActionHandler = (event) => {
    if (state.destroyed || !state.viewport) {
      return;
    }
    const active = doc.activeElement || null;
    const isNode = Boolean(
      event &&
        event.target &&
        typeof event.target.getAttribute === "function" &&
        event.target.getAttribute("data-role") === "dag-node",
    );
    if (isNode) {
      // Forward only node-safe viewport keys (+ = - _ 0 r R f F); Arrow/Home/End/
      // Enter/Space stay owned by the node keyboard model and are returned
      // unhandled without preventDefault or focus/selection changes.
      viewportCore.handleViewportNodeKeydown(event, state.viewport, {
        region: graphRegion,
        onStateChange: (nextState, action) => {
          handleViewportStateChange(nextState, {
            focusKey: captureFocusKeyWithin(graphSection, doc),
            event,
            persistReason: "keyboard",
          });
        },
      });
      return;
    }
    const result = viewportCore.handleViewportKeydown(event, state.viewport, {
      region: graphRegion,
      onStateChange: (nextState, action) => {
        handleViewportStateChange(nextState, {
          focusKey: captureFocusKeyWithin(graphSection, doc),
          event,
          persistReason: "keyboard",
        });
      },
    });
    if (result && result.handled) {
      if (active === graphRegion) {
        // Keep focus on the graph region while panning/zooming with the keyboard.
        domCore.focusElement(graphRegion);
      }
    }
  };
  if (typeof graphRegion.addEventListener === "function") {
    graphRegion.addEventListener("keydown", state.viewportActionHandler);
  }

  state.wheelHandler = (event) => {
    if (state.destroyed || !state.viewport) {
      return;
    }
    const result = viewportCore.handleViewportWheel(event, state.viewport, {
      onAction: (action, nextState) => {
        handleViewportStateChange(nextState, {
          focusKey: captureFocusKeyWithin(graphSection, doc),
          event,
          persistReason: "wheel",
        });
      },
    });
    return result;
  };
  if (typeof graphRegion.addEventListener === "function") {
    graphRegion.addEventListener("wheel", state.wheelHandler, viewportCore.VIEWPORT_WHEEL_LISTENER_OPTIONS);
  }

  function attachPointerPan() {
    if (typeof graphRegion.addEventListener !== "function") {
      return;
    }
    state.pointerDownHandler = (event) => {
      if (state.destroyed || !state.viewport || !event) {
        return;
      }
      if (event.button !== undefined && event.button !== 0) {
        return;
      }
      state.panGesture = viewportCore.createPanGesture({ threshold: viewportCore.DRAG_THRESHOLD_PX });
      state.panGesture.start(
        event.clientX !== undefined ? event.clientX : 0,
        event.clientY !== undefined ? event.clientY : 0,
        event.pointerId !== undefined ? event.pointerId : null,
        event,
      );
    };
    state.pointerMoveHandler = (event) => {
      if (state.destroyed || !state.panGesture || !state.viewport || !event) {
        return;
      }
      const move = state.panGesture.move(
        event.clientX !== undefined ? event.clientX : 0,
        event.clientY !== undefined ? event.clientY : 0,
        event,
      );
      if (move.active && move.dragged && (move.deltaX !== 0 || move.deltaY !== 0)) {
        const next = viewportCore.panBy(state.viewport, move.deltaX, move.deltaY, { action: "pan-drag" });
        handleViewportStateChange(next, {
          focusKey: captureFocusKeyWithin(graphSection, doc),
          event,
          persistReason: "idle",
        });
      }
    };
    state.pointerUpHandler = (event) => {
      if (!state.panGesture) {
        return;
      }
      const end = state.panGesture.end(
        event && event.clientX !== undefined ? event.clientX : undefined,
        event && event.clientY !== undefined ? event.clientY : undefined,
        event,
      );
      if (state.viewportPersistence) {
        const snapshot = state.viewportPersistence.getSnapshot();
        if (snapshot && snapshot.pending) {
          state.viewportPersistence.schedule(state.viewport, "pointerup");
        }
      } else {
        persistViewport();
      }
      if (end && end.wasDragging && event && typeof event.preventDefault === "function") {
        event.preventDefault();
      }
    };
    state.pointerCancelHandler = () => {
      if (state.panGesture) {
        state.panGesture.cancel();
      }
      if (state.viewportPersistence) {
        const snapshot = state.viewportPersistence.getSnapshot();
        if (snapshot && snapshot.pending) {
          state.viewportPersistence.schedule(state.viewport, "pointercancel");
        }
      }
    };
    graphRegion.addEventListener("pointerdown", state.pointerDownHandler);
    graphRegion.addEventListener("pointermove", state.pointerMoveHandler);
    graphRegion.addEventListener("pointerup", state.pointerUpHandler);
    graphRegion.addEventListener("pointercancel", state.pointerCancelHandler);
  }
  attachPointerPan();

  function collectElements() {
    return {
      root,
      header,
      summaryHost,
      statusHost,
      bodyHost,
      filtersHost,
      graphToolbar,
      viewportHost,
      collapseHost,
      graphSection,
      graphRegion,
      selectionStatus,
      legendSection,
      reviewsSection,
      reviewsHost,
      tableSection,
      tableHost,
      drawerHost,
    };
  }

  function cleanupView() {
    if (state.destroyed) {
      return;
    }
    if (typeof ctx.setConnectionState === "function") {
      try {
        ctx.setConnectionState("idle");
      } catch {
        // Shell connection reset is best effort.
      }
    }
    state.connection = "idle";
    state.destroyed = true;
    state.loadToken += 1;
    if (state.viewportPersistence) {
      try {
        state.viewportPersistence.cancel();
      } catch {
        // Persistence scheduler cleanup is best effort.
      }
      state.viewportPersistence = null;
    }
    if (typeof state.sseUnsubscribe === "function") {
      try {
        state.sseUnsubscribe();
      } catch {
        // Unsubscribe cleanup is best effort.
      }
      state.sseUnsubscribe = null;
    }
    if (state.sse) {
      const client = state.sse;
      state.sse = null;
      for (const method of ["stop", "close", "destroy"]) {
        if (typeof client[method] === "function") {
          try {
            client[method]();
          } catch {
            // SSE cleanup is best effort.
          }
          break;
        }
      }
    }
    if (state.drawerHandle) {
      try {
        state.drawerHandle.destroy();
      } catch {
        // Drawer cleanup is best effort.
      }
      state.drawerHandle = null;
    }
    if (state.filtersHandle) {
      try {
        state.filtersHandle.unmount();
      } catch {
        // Filter cleanup is best effort.
      }
      state.filtersHandle = null;
    }
    if (typeof graphRegion.removeEventListener === "function") {
      for (const [type, handler, options] of [
        ["keydown", state.viewportActionHandler, undefined],
        ["wheel", state.wheelHandler, viewportCore.VIEWPORT_WHEEL_LISTENER_OPTIONS],
        ["pointerdown", state.pointerDownHandler, undefined],
        ["pointermove", state.pointerMoveHandler, undefined],
        ["pointerup", state.pointerUpHandler, undefined],
        ["pointercancel", state.pointerCancelHandler, undefined],
      ]) {
        if (handler) {
          try {
            graphRegion.removeEventListener(type, handler, options);
          } catch {
            // Listener cleanup is best effort.
          }
        }
      }
    }
    if (root.parentNode === container && typeof container.removeChild === "function") {
      try {
        container.removeChild(root);
      } catch {
        // Detaching is best effort.
      }
    }
  }

  // ---------------------------------------------------------------- invalid project handling

  if (!projectId) {
    setBusy(false);
    state.loading = false;
    const invalid = {
      code: "invalid_project_id",
      message: "Project id is invalid or not allowed.",
      status: 0,
    };
    state.lastError = normalizeWorkflowError(invalid);
    renderInitialError(state.lastError);
    state.initialResult = { ok: false, error: state.lastError };
    return {
      version: WORKFLOW_VIEW_VERSION,
      element: root,
      getElement: () => root,
      refresh: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      retry: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      unmount: cleanupView,
      getModel: () => null,
      getState: () => ({
        model: null,
        error: state.lastError,
        projectId: null,
        bodyHidden: Boolean(bodyHost.hidden),
      }),
      getRenderStats: () => null,
      getFilterHandle: () => null,
      getDrawerHandle: () => null,
      getElements: collectElements,
      selectTask: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      lastResult: state.initialResult,
    };
  }

  state.initialResult = await load({ initial: true });
  domCore.setAttributeSafe(root, "data-view-version", WORKFLOW_VIEW_VERSION);
  if (!state.destroyed) {
    setupSse();
  }

  return {
    version: WORKFLOW_VIEW_VERSION,
    element: root,
    getElement: () => root,
    refresh,
    retry,
    selectTask,
    openTask: selectTask,
    unmount: cleanupView,
    getModel() {
      return state.model;
    },
    getState() {
      return {
        projectId,
        revision: state.revision,
        model: state.model,
        filterResult: state.filterResult,
        filters: state.filtersState ? state.filtersState.filters : null,
        queryString: state.filtersState ? state.filtersState.queryString : "",
        selection: state.selection,
        activeNodeId: state.activeNodeId,
        collapse: state.collapseState,
        viewport: state.viewport,
        renderStats: state.renderStats,
        timings: state.lastTimings,
        reviews: state.reviews,
        reviewsError: state.reviewsError,
        loading: state.loading,
        refreshing: state.refreshing,
        error: state.lastError,
        drawerOpen: state.drawerOpen,
        bodyHidden: Boolean(bodyHost.hidden),
        graphRenderCount: state.graphRenderCount,
        tableUpdateCount: state.tableUpdateCount,
        lastIntegratedUpdate: state.lastIntegratedUpdate,
        tableDomStats: state.tableDomStats,
      };
    },
    getRenderStats() {
      return state.renderStats;
    },
    getPerformanceStats() {
      return {
        graphRenderCount: state.graphRenderCount,
        tableUpdateCount: state.tableUpdateCount,
        lastTimings: state.lastTimings,
        lastIntegratedUpdate: state.lastIntegratedUpdate,
        lastViewportPersistence: state.viewportPersistence
          ? state.viewportPersistence.getSnapshot()
          : null,
      };
    },
    getDomStats() {
      const tableHostElements = countDomElements(tableHost);
      const taskTableElements = state.tableTaskTableElement
        ? countDomElements(state.tableTaskTableElement)
        : 0;
      const waveTableElements = state.tableWaveTableElement
        ? countDomElements(state.tableWaveTableElement)
        : 0;
      const fullViewDomElements = countDomElements(root);
      const tableDom = {
        tableHostElements,
        taskTableElements,
        waveTableElements,
        tableElementsTotal: taskTableElements + waveTableElements,
        taskWindowRows: state.tableHandle ? state.tableHandle.orderedIds.length : 0,
        waveWindowRows: state.tableDomStats ? state.tableDomStats.waveWindowRows : 0,
        totalTaskRows: state.tableDomStats ? state.tableDomStats.totalTaskRows : 0,
        totalWaveRows: state.tableDomStats ? state.tableDomStats.totalWaveRows : 0,
      };
      return {
        graphDomElements: state.graphDomElements,
        graphStatsDomElements: state.renderStats ? state.renderStats.domElementCount : 0,
        table: tableDom,
        fullViewDomElements,
        caps: { ...WORKFLOW_DOM_CAPS },
        graphRenderCount: state.graphRenderCount,
        tableUpdateCount: state.tableUpdateCount,
        lastIntegratedUpdate: state.lastIntegratedUpdate,
      };
    },
    getFilterHandle() {
      return state.filtersHandle;
    },
    scheduleFilter(key, value, options) {
      if (state.filtersHandle && typeof state.filtersHandle.scheduleFilter === "function") {
        return state.filtersHandle.scheduleFilter(key, value, options);
      }
      return null;
    },
    flushFilters() {
      if (state.filtersHandle && typeof state.filtersHandle.flush === "function") {
        return state.filtersHandle.flush();
      }
      return null;
    },
    applyNowFilters(options) {
      if (state.filtersHandle && typeof state.filtersHandle.applyNow === "function") {
        return state.filtersHandle.applyNow(options);
      }
      return null;
    },
    cancelFilters() {
      if (state.filtersHandle && typeof state.filtersHandle.cancel === "function") {
        return state.filtersHandle.cancel();
      }
      return null;
    },
    getFilterScheduleState() {
      if (state.filtersHandle && typeof state.filtersHandle.getScheduleState === "function") {
        return state.filtersHandle.getScheduleState();
      }
      return null;
    },
    getDrawerHandle() {
      return state.drawerHandle;
    },
    getConnectionState() {
      return state.connection;
    },
    getGraphHandle() {
      return state.graphHandle;
    },
    getTableHandle() {
      return state.tableHandle;
    },
    getElements: collectElements,
    lastResult: state.initialResult,
  };
}

export const mountWorkflowView = mount;

export default {
  WORKFLOW_DOM_CAPS,
  WORKFLOW_EMPTY_NOTE: "The accessible task and wave tables remain available while the visible result set is empty.",
  WORKFLOW_ERROR_RETRY_LABEL,
  WORKFLOW_GRAPH_HEADING,
  WORKFLOW_HEADING,
  WORKFLOW_LEGEND_HEADING,
  WORKFLOW_LIMITATIONS,
  WORKFLOW_LOADING_MESSAGE,
  WORKFLOW_MODULE_STYLESHEET,
  WORKFLOW_READONLY_NOTE,
  WORKFLOW_REFRESHING_MESSAGE,
  WORKFLOW_RETRY_LABEL,
  WORKFLOW_REVIEWS_HEADING,
  WORKFLOW_STYLESHEET,
  WORKFLOW_TABLE_HELP,
  WORKFLOW_TABLE_ID,
  WORKFLOW_TABLE_HEADING,
  WORKFLOW_VIEW_VERSION,
  WORKFLOW_WAVE_TABLE_ID,
  collectChildNodes,
  countDomElements,
  countDomNodes,
  ensureWorkflowStylesheet,
  mount,
  mountWorkflowView,
  normalizeWorkflowError,
  renderWorkflowEmpty,
  renderWorkflowError,
  renderWorkflowLoading,
  styles,
};
