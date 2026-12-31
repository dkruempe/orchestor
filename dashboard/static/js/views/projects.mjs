/**
 * Phase 2 projects overview view and shared views-a helpers.
 *
 * All state strings are treated as untrusted plain text: pure view models
 * redact/format display text and every DOM node is built through `dom.mjs`
 * (textContent/text nodes only, validated attributes, no markup sinks).
 * Freshness surfaces show state + reason + last-evidence timestamp with
 * text/icon/aria plus the adjacent ACTIVE-not-liveness limitation.
 *
 * This module also exports the small shared rendering/helper set reused by
 * `views/project.mjs` and `views/health.mjs` (the views-a group owns only
 * these three modules).
 */
import * as apiCore from "../api.mjs";
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as stylesCore from "../styles.mjs";
import * as routesCore from "../routes.mjs";
import { renderStatePanel, renderStatusBadge } from "../app.mjs";

export { renderStatePanel, renderStatusBadge };

export const VIEW_STYLESHEET = "/static/css/views-a.css";
export const styles = Object.freeze([VIEW_STYLESHEET]);
export const PROJECTS_API_PATH = "/api/projects";

export const DEGRADED_ERROR_CODES = Object.freeze([
  "degraded",
  "engine_degraded",
  "engine_timeout",
  "lock_unavailable",
  "service_unavailable",
  "corrupt_state",
  "corrupt_config",
  "state_unreadable",
  "config_unreadable",
  "unreadable",
  "unsafe_root",
]);

export const FRESHNESS_STATE_DEFAULT_REASONS = Object.freeze({
  ACTIVE: "fresh_evidence_within_active_ttl",
  WAITING: "pending_task",
  IDLE: "evidence_older_than_active_ttl",
  COMPLETED: "task_completed_no_pending_gate",
  FAILED: "task_failed",
  BLOCKED: "task_blocked",
  REVIEWING: "completed_task_pending_required_review_gates",
  STALE: "evidence_older_than_stale_ttl",
  UNKNOWN: "missing_or_invalid_evidence_timestamp",
});

const ERROR_CODE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const NOW_FALLBACK = {};

const READINESS_HEALTH_META = Object.freeze({
  OK: Object.freeze({
    label: "OK",
    icon: "✓",
    tone: "pass",
    description: "Lightweight readiness shows no attention, blocked, or degraded condition.",
  }),
  ATTENTION: Object.freeze({
    label: "Attention",
    icon: "!",
    tone: "waiting",
    description: "Lightweight readiness indicates pending approvals, open blocking findings, or a review stage.",
  }),
  BLOCKED: Object.freeze({
    label: "Blocked",
    icon: "■",
    tone: "blocked",
    description: "Lightweight readiness indicates open blockers, model violations, mismatch, or a blocked stage.",
  }),
  DEGRADED: Object.freeze({
    label: "Degraded",
    icon: "⚠",
    tone: "degraded",
    description: "Project entry is degraded; canonical state could not be fully read.",
  }),
  UNKNOWN: Object.freeze({
    label: "Unknown",
    icon: "?",
    tone: "unknown",
    description: "Lightweight readiness could not be determined.",
  }),
});

const STATUS_PRESENTATION = Object.freeze({
  PENDING: Object.freeze({ icon: "◷", tone: "waiting" }),
  IN_PROGRESS: Object.freeze({ icon: "◐", tone: "active" }),
  COMPLETED: Object.freeze({ icon: "✓", tone: "completed" }),
  FAILED: Object.freeze({ icon: "✕", tone: "failed" }),
  BLOCKED: Object.freeze({ icon: "■", tone: "blocked" }),
  ACCEPTED: Object.freeze({ icon: "✔", tone: "completed" }),
  OPEN: Object.freeze({ icon: "■", tone: "blocked" }),
  RESOLVED: Object.freeze({ icon: "✓", tone: "completed" }),
  REQUESTED: Object.freeze({ icon: "◷", tone: "waiting" }),
  GRANTED: Object.freeze({ icon: "✓", tone: "completed" }),
  DENIED: Object.freeze({ icon: "✕", tone: "failed" }),
  OK: Object.freeze({ icon: "✓", tone: "pass" }),
  DEGRADED: Object.freeze({ icon: "⚠", tone: "degraded" }),
  ATTENTION: Object.freeze({ icon: "!", tone: "waiting" }),
  UNKNOWN: Object.freeze({ icon: "?", tone: "unknown" }),
  PASS: Object.freeze({ icon: "✓", tone: "pass" }),
  FAIL: Object.freeze({ icon: "✕", tone: "fail" }),
  MISSING: Object.freeze({ icon: "○", tone: "missing" }),
});

export function isPlainObject(value) {
  return (
    value !== null &&
    typeof value === "object" &&
    !Array.isArray(value) &&
    (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null)
  );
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

export function cleanText(value, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const fallback = typeof opts.fallback === "string" ? opts.fallback : "";
  const maxLength = Number.isInteger(opts.maxLength) && opts.maxLength > 0 ? opts.maxLength : 500;
  if (value === null || value === undefined) {
    return fallback;
  }
  if (typeof value !== "string" && typeof value !== "number" && typeof value !== "boolean") {
    return fallback;
  }
  const formatted = formatCore.formatDisplayText(value, { fallback, maxLength });
  const collapsed = formatted.replace(/\s+/g, " ").trim();
  return collapsed || fallback;
}

export function formatTimestamp(value, fallback = "Not recorded") {
  return formatCore.formatUtcTimestamp(value, { fallback });
}

export function formatScalar(value, fallback = "—") {
  if (value === null || value === undefined || value === "") {
    return fallback;
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? String(value) : fallback;
  }
  if (typeof value === "string") {
    return cleanText(value, { fallback, maxLength: 500 });
  }
  return fallback;
}

export function formatPlanVersion(value) {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    return String(Math.floor(value));
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    return value.trim();
  }
  return "—";
}

export function getStatusPresentation(status) {
  const raw = typeof status === "string" ? status.trim().toUpperCase() : "";
  const key = raw || "UNKNOWN";
  const meta = Object.prototype.hasOwnProperty.call(STATUS_PRESENTATION, key)
    ? STATUS_PRESENTATION[key]
    : { icon: "?", tone: "unknown" };
  return {
    status: key,
    label: formatCore.formatStatusLabel(key),
    icon: meta.icon,
    tone: meta.tone,
  };
}

export function getReadinessHealthPresentation(health) {
  const raw = typeof health === "string" ? health.trim().toUpperCase() : "";
  const key = Object.prototype.hasOwnProperty.call(READINESS_HEALTH_META, raw) ? raw : "UNKNOWN";
  const meta = READINESS_HEALTH_META[key];
  return { ...meta, status: key };
}

export function getVerificationPresentation(level) {
  const raw = typeof level === "string" ? level.trim().toUpperCase() : "";
  const key = raw || "UNKNOWN";
  if (key === "CONFIGURATION_INCONSISTENT") {
    return {
      level: key,
      label: "Configuration inconsistent",
      icon: "⚠",
      tone: "degraded",
      description: "Lock integrity checks found configuration inconsistencies in canonical state.",
      limitation: "Lock configuration inconsistencies must be resolved; this view is derived and non-authoritative.",
      ariaLabel: "Configuration inconsistent: lock configuration inconsistencies must be resolved.",
    };
  }
  if (key === "UNKNOWN") {
    return {
      level: key,
      label: "Unknown",
      icon: "?",
      tone: "unknown",
      description: "Model consistency state is unavailable.",
      limitation: "Model consistency could not be determined from canonical output.",
      ariaLabel: "Model consistency unknown: unavailable.",
    };
  }
  const meta = formatCore.formatVerificationLevel(key);
  let tone = "unknown";
  if (key === "VERIFIED" || key === "CONFIGURATION_VERIFIED") {
    tone = "verified";
  } else if (key === "MISMATCH") {
    tone = "fail";
  }
  return { ...meta, tone };
}

export function normalizeViewError(error) {
  const codeRaw =
    error && typeof error === "object" && typeof error.code === "string" ? error.code.trim() : "";
  const code = ERROR_CODE_RE.test(codeRaw) ? codeRaw : "error";
  let messageRaw;
  if (error && typeof error === "object" && typeof error.message === "string") {
    messageRaw = error.message;
  } else if (typeof error === "string") {
    messageRaw = error;
  } else {
    messageRaw = "Unknown error.";
  }
  const message = apiCore.sanitizeErrorMessage(messageRaw, 500);
  const status =
    error && typeof error === "object" && Number.isInteger(error.status) ? error.status : 0;
  const degraded = status === 503 || DEGRADED_ERROR_CODES.includes(code);
  return { code, message, status, degraded };
}

export function ensureViewStylesheet(context = {}, doc) {
  const stylesApi =
    context && context.styles && typeof context.styles.loadStylesheet === "function"
      ? context.styles
      : stylesCore;
  const documentRef = doc || (context && context.document) || null;
  if (!stylesApi || typeof stylesApi.loadStylesheet !== "function") {
    return Promise.resolve(null);
  }
  if (!documentRef || typeof documentRef.createElement !== "function") {
    return Promise.resolve(null);
  }
  if (!documentRef.defaultView && stylesApi === stylesCore) {
    // Avoid creating a real loader timer/link for injected DOM fakes.
    return Promise.resolve(null);
  }
  try {
    const result = stylesApi.loadStylesheet(VIEW_STYLESHEET, { doc: documentRef });
    if (result && typeof result.then === "function") {
      return result.catch(() => null);
    }
    return Promise.resolve(result === undefined ? null : result);
  } catch {
    return Promise.resolve(null);
  }
}

export function resolveApiGet(context = {}) {
  if (context && typeof context.apiGet === "function") {
    return (path, requestOptions = {}) => context.apiGet(path, requestOptions);
  }
  if (context && context.api && typeof context.api.apiGet === "function") {
    return (path, requestOptions = {}) => context.api.apiGet(path, requestOptions);
  }
  return (path, requestOptions = {}) => apiCore.apiGet(path, requestOptions);
}

export function resolveProjectId(context = {}) {
  const candidates = [
    context && context.projectId,
    context && context.project && context.project.project_id,
    context && context.route && context.route.kind === "project" ? context.route.projectId : null,
  ];
  for (const candidate of candidates) {
    if (routesCore.isValidProjectId(candidate)) {
      return candidate;
    }
  }
  return null;
}

export function buildProjectApiPath(projectId, suffix = "") {
  if (!routesCore.isValidProjectId(projectId)) {
    const error = new Error("Project id is invalid or not allowed.");
    error.name = "RouteError";
    error.code = "invalid_project_id";
    throw error;
  }
  const cleanSuffix = typeof suffix === "string" && suffix.startsWith("/") ? suffix : "";
  return `/api/projects/${projectId}${cleanSuffix}`;
}

export function buildFreshnessSummaryRows(freshness, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const source = isPlainObject(freshness) ? freshness : {};
  let countsSource = {};
  if (isPlainObject(source.counts)) {
    countsSource = source.counts;
  } else if (isPlainObject(source.freshness_counts)) {
    countsSource = source.freshness_counts;
  } else {
    countsSource = source;
  }
  const details = isPlainObject(source.details) ? source.details : {};
  const evaluatedAt =
    typeof source.evaluated_at === "string"
      ? source.evaluated_at
      : typeof source.evidence_at === "string"
        ? source.evidence_at
        : typeof opts.fallbackTimestamp === "string"
          ? opts.fallbackTimestamp
          : null;
  const thresholds = isPlainObject(source.thresholds) ? { ...source.thresholds } : null;
  const includeZero = opts.includeZero === true;
  const reasonOverrides = isPlainObject(opts.reasonOverrides) ? opts.reasonOverrides : {};
  const rows = [];
  for (const stateName of formatCore.FRESHNESS_STATES) {
    const count = toNonNegativeInteger(countsSource[stateName]);
    if (!includeZero && count === 0) {
      continue;
    }
    const detail = isPlainObject(details[stateName]) ? details[stateName] : {};
    const overrideReason = reasonOverrides[stateName];
    const reasonCode =
      typeof detail.reason === "string" && detail.reason.trim()
        ? detail.reason.trim()
        : typeof overrideReason === "string" && overrideReason.trim()
          ? overrideReason.trim()
          : FRESHNESS_STATE_DEFAULT_REASONS[stateName];
    const detailEvidence = typeof detail.evidence_at === "string" ? detail.evidence_at : null;
    const summaryEvidenceAt = typeof evaluatedAt === "string" ? evaluatedAt : null;
    const useSummaryTimestamp = !detailEvidence && Boolean(summaryEvidenceAt);
    const omitSummaryTimestamp = useSummaryTimestamp && count === 0;
    const evidenceAt = detailEvidence || (omitSummaryTimestamp ? null : summaryEvidenceAt);
    const formatted = formatCore.formatFreshness(
      {
        state: stateName,
        reason: reasonCode,
        evidence_at: evidenceAt,
        thresholds,
      },
      { now: opts.now, includeLimitation: true },
    );
    let evidenceLabel = formatted.evidenceLabel;
    let ariaLabel = formatted.ariaLabel;
    if (useSummaryTimestamp && !omitSummaryTimestamp && formatted.evidenceUtc) {
      evidenceLabel = `Summary evaluated at: ${formatted.evidenceUtc} (${formatted.evidenceRelative})`;
      ariaLabel = ariaLabel.replace(/Last evidence:/g, "Summary evaluated at:");
    } else if (omitSummaryTimestamp) {
      evidenceLabel = "No evidence timestamp";
    }
    rows.push({
      ...formatted,
      evidenceLabel,
      ariaLabel,
      count,
      reasonCode,
      timestampIsSummary: useSummaryTimestamp && !omitSummaryTimestamp,
      sourceTimestamp: omitSummaryTimestamp ? null : (detailEvidence || summaryEvidenceAt),
    });
  }
  return rows;
}

export function captureFocusKey(container, doc) {
  const documentRef = doc || (container && container.ownerDocument) || null;
  const active = documentRef && documentRef.activeElement ? documentRef.activeElement : null;
  if (!active || !container) {
    return null;
  }
  if (typeof container.contains === "function" && !container.contains(active)) {
    return null;
  }
  if (typeof active.getAttribute !== "function") {
    return null;
  }
  const key = active.getAttribute("data-focus-key");
  return typeof key === "string" && key ? key : null;
}

export function findFocusKey(root, key) {
  if (!root || !key) {
    return null;
  }
  if (typeof root.getAttribute === "function" && root.getAttribute("data-focus-key") === key) {
    return root;
  }
  const children = root.childNodes ? Array.from(root.childNodes) : [];
  for (const child of children) {
    const found = findFocusKey(child, key);
    if (found) {
      return found;
    }
  }
  return null;
}

export function restoreFocusKey(container, key) {
  if (!container || !key) {
    return false;
  }
  const node = findFocusKey(container, key);
  if (node && typeof node.focus === "function") {
    try {
      node.focus();
      return true;
    } catch {
      return false;
    }
  }
  return false;
}

export function replaceContainer(container, children) {
  if (!container) {
    return container;
  }
  domCore.clearElement(container);
  domCore.appendChildren(container, children, container.ownerDocument || undefined);
  return container;
}

export function createRetryButton(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const label = cleanText(opts.label, { fallback: "Retry", maxLength: 80 }) || "Retry";
  const role = ERROR_CODE_RE.test(String(opts.role || "")) ? String(opts.role) : "retry";
  const attrs = { type: "button", "data-role": role };
  if (typeof opts.focusKey === "string" && opts.focusKey) {
    attrs["data-focus-key"] = opts.focusKey;
  }
  if (opts.disabled === true) {
    attrs.disabled = true;
  }
  const createOptions = {
    className: "va-retry",
    attrs,
    text: label,
  };
  if (typeof opts.onClick === "function") {
    createOptions.on = {
      click(event) {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        opts.onClick(event);
      },
    };
  }
  return domCore.createElement("button", createOptions, doc);
}

export function renderStatusPanel(doc, kind, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const panelKind = kind === "loading" ? "loading" : kind === "empty" ? "empty" : kind === "degraded" ? "unavailable" : "error";
  const defaultTone = kind === "degraded" ? "degraded" : kind === "loading" ? "waiting" : kind === "empty" ? "idle" : "failed";
  const panel = renderStatePanel(doc, {
    kind: panelKind,
    tone: opts.tone || defaultTone,
    title: cleanText(opts.title, { fallback: "Unable to display this view.", maxLength: 200 }),
    detail: cleanText(opts.detail, { fallback: "", maxLength: 500 }),
    errorCode: opts.errorCode ? (ERROR_CODE_RE.test(String(opts.errorCode)) ? String(opts.errorCode) : "error") : null,
    recoveryLinks: Array.isArray(opts.recoveryLinks) ? opts.recoveryLinks : [],
    limitation: opts.limitation ? cleanText(opts.limitation, { fallback: "", maxLength: 500 }) : "",
  });
  if (kind === "degraded") {
    domCore.setAttributeSafe(panel, "class", "state-panel state-degraded tone-degraded");
    domCore.setAttributeSafe(panel, "data-state", "degraded");
  }
  if (opts.retry && typeof opts.onRetry === "function") {
    const button = createRetryButton(doc, {
      label: opts.retry.label || "Retry",
      role: opts.retry.role || "retry",
      focusKey: opts.retry.focusKey || `${kind}:retry`,
      disabled: opts.retry.disabled === true,
      onClick: opts.onRetry,
    });
    domCore.appendChildren(panel, [button], doc);
  }
  return panel;
}

export function renderNotice(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(opts.error);
  return renderStatusPanel(doc, info.degraded ? "degraded" : "error", {
    title: opts.title || (info.degraded ? "Refresh degraded" : "Refresh failed"),
    detail: opts.detail || info.message,
    errorCode: info.code,
    limitation: opts.limitation || "",
    recoveryLinks: Array.isArray(opts.recoveryLinks) ? opts.recoveryLinks : [],
    retry: opts.retry || null,
    onRetry: opts.onRetry,
  });
}

export function renderFreshnessRow(doc, row) {
  const safeRow = isPlainObject(row) ? row : {};
  const state = cleanText(safeRow.state, { fallback: "UNKNOWN", maxLength: 32 }).toUpperCase();
  const tone = ERROR_CODE_RE.test(String(safeRow.tone || "")) ? String(safeRow.tone) : "unknown";
  const li = domCore.createElement(
    "li",
    {
      className: `freshness-row tone-${tone}`,
      attrs: {
        "data-freshness-state": state,
        "data-tone": tone,
      },
    },
    doc,
  );
  const ariaLabel = cleanText(safeRow.ariaLabel, { fallback: `Freshness ${state}`, maxLength: 700 });
  const badge = domCore.createElement(
    "span",
    {
      className: `status-badge tone-${tone}`,
      attrs: {
        "data-status": state,
        "data-tone": tone,
        role: "img",
        "aria-label": ariaLabel,
      },
    },
    doc,
  );
  const icon = domCore.createElement(
    "span",
    {
      className: "status-icon",
      attrs: { "aria-hidden": "true" },
      text: cleanText(safeRow.icon, { fallback: "?", maxLength: 8 }),
    },
    doc,
  );
  const label = domCore.createElement(
    "span",
    {
      className: "status-label",
      text: cleanText(safeRow.label, { fallback: formatCore.formatStatusLabel(state), maxLength: 80 }),
    },
    doc,
  );
  domCore.appendChildren(badge, [icon, " ", label], doc);
  const count = domCore.createElement(
    "span",
    {
      className: "freshness-count",
      text: `${toNonNegativeInteger(safeRow.count)} task${toNonNegativeInteger(safeRow.count) === 1 ? "" : "s"}`,
    },
    doc,
  );
  const reason = domCore.createElement(
    "span",
    {
      className: "freshness-reason",
      text: `Reason: ${cleanText(safeRow.reason, { fallback: "No reason provided.", maxLength: 240 })}`,
    },
    doc,
  );
  const evidence = domCore.createElement(
    "span",
    {
      className: "freshness-evidence",
      text: cleanText(safeRow.evidenceLabel, { fallback: "No evidence timestamp", maxLength: 240 }),
    },
    doc,
  );
  domCore.appendChildren(li, [badge, count, reason, evidence], doc);
  return li;
}

export function renderFreshnessSummarySection(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const headingId = cleanText(opts.id, { fallback: "freshness-summary-heading", maxLength: 80 });
  const headingText = cleanText(opts.heading, { fallback: "Freshness summary", maxLength: 120 });
  const rows = Array.isArray(opts.rows) ? opts.rows : [];
  const section = domCore.createElement(
    "section",
    {
      className: "view-section freshness-section",
      attrs: {
        "data-role": "freshness-summary",
        "aria-labelledby": headingId,
      },
    },
    doc,
  );
  const heading = domCore.createElement("h3", { text: headingText, attrs: { id: headingId } }, doc);
  domCore.appendChildren(section, [heading], doc);
  if (opts.description) {
    domCore.appendChildren(
      section,
      [
        domCore.createElement("p", {
          className: "section-note",
          text: cleanText(opts.description, { fallback: "", maxLength: 500 }),
        }, doc),
      ],
      doc,
    );
  }
  if (rows.length === 0) {
    domCore.appendChildren(
      section,
      [
        domCore.createElement("p", {
          className: "empty-message",
          text: cleanText(opts.emptyText, { fallback: "No task freshness data is available.", maxLength: 240 }),
        }, doc),
      ],
      doc,
    );
  } else {
    const list = domCore.createElement(
      "ul",
      {
        className: "freshness-summary",
        attrs: { "aria-label": `${headingText} rows` },
      },
      doc,
    );
    for (const row of rows) {
      domCore.appendChildren(list, [renderFreshnessRow(doc, row)], doc);
    }
    domCore.appendChildren(section, [list], doc);
  }
  // Keep the visible ACTIVE-not-liveness limitation immediately adjacent to
  // the freshness rows (before any explanatory note) while row aria-labels
  // retain the same limitation text.
  domCore.appendChildren(
    section,
    [
      domCore.createElement("p", {
        className: "freshness-limitation",
        attrs: { "data-role": "freshness-limitation" },
        text: cleanText(opts.limitation, {
          fallback: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
          maxLength: 400,
        }),
      }, doc),
    ],
    doc,
  );
  if (opts.note) {
    domCore.appendChildren(
      section,
      [
        domCore.createElement("p", {
          className: "section-note",
          text: cleanText(opts.note, { fallback: "", maxLength: 500 }),
        }, doc),
      ],
      doc,
    );
  }
  return section;
}

export function renderBadgeRow(doc, badges, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const row = domCore.createElement(
    "div",
    {
      className: "badge-row",
      attrs: { "data-role": opts.role || "badge-row" },
    },
    doc,
  );
  for (const badge of Array.isArray(badges) ? badges : []) {
    if (!badge || typeof badge !== "object" || !badge.label) {
      continue;
    }
    const label = cleanText(badge.label, { fallback: "Unknown", maxLength: 100 });
    const icon = cleanText(badge.icon, { fallback: "•", maxLength: 8 });
    const tone = ERROR_CODE_RE.test(String(badge.tone || "")) ? String(badge.tone) : "unknown";
    const description = cleanText(badge.description, { fallback: label, maxLength: 240 });
    domCore.appendChildren(
      row,
      [
        renderStatusBadge(doc, {
          key: badge.key || label,
          label,
          icon,
          tone,
          description,
        }),
      ],
      doc,
    );
  }
  if (!row.childNodes || row.childNodes.length === 0) {
    return null;
  }
  return row;
}

export function renderDefinitionList(doc, items, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const list = Array.isArray(items) ? items : [];
  const dl = domCore.createElement(
    "dl",
    {
      className: opts.className || "definition-list",
      attrs: opts.ariaLabel ? { "aria-label": cleanText(opts.ariaLabel, { fallback: "", maxLength: 120 }) } : {},
    },
    doc,
  );
  for (const item of list) {
    if (!item || typeof item !== "object" || !item.label) {
      continue;
    }
    const dt = domCore.createElement(
      "dt",
      { text: cleanText(item.label, { fallback: "Field", maxLength: 80 }) },
      doc,
    );
    const dd = domCore.createElement("dd", {}, doc);
    const value = item.value;
    if (domCore.isDomNode(value)) {
      domCore.appendChildren(dd, [value], doc);
    } else {
      domCore.appendChildren(
        dd,
        [
          domCore.createTextNode(
            cleanText(value, { fallback: "—", maxLength: 600 }) || "—",
            doc,
          ),
        ],
        doc,
      );
    }
    domCore.appendChildren(dl, [dt, dd], doc);
  }
  return dl;
}

export function renderStatGrid(doc, items, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const values = Array.isArray(items) ? items : [];
  const list = domCore.createElement(
    "ul",
    {
      className: opts.className || "stat-grid",
      attrs: opts.ariaLabel ? { "aria-label": cleanText(opts.ariaLabel, { fallback: "", maxLength: 120 }) } : {},
    },
    doc,
  );
  for (const item of values) {
    if (!item || typeof item !== "object" || !item.label) {
      continue;
    }
    const attrs = {};
    if (item.key) {
      attrs["data-stat"] = cleanText(item.key, { fallback: "", maxLength: 64 });
    }
    const li = domCore.createElement(
      "li",
      {
        className: `stat-item${item.tone ? ` tone-${ERROR_CODE_RE.test(String(item.tone)) ? item.tone : "unknown"}` : ""}`,
        attrs,
      },
      doc,
    );
    domCore.appendChildren(
      li,
      [
        domCore.createElement("span", {
          className: "stat-value",
          text: cleanText(item.value, { fallback: "0", maxLength: 80 }),
        }, doc),
        domCore.createElement("span", {
          className: "stat-label",
          text: cleanText(item.label, { fallback: "", maxLength: 100 }),
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(list, [li], doc);
  }
  if (!list.childNodes || list.childNodes.length === 0) {
    return domCore.createElement(
      "p",
      {
        className: "empty-message",
        text: cleanText(opts.emptyText, { fallback: "No data is available.", maxLength: 240 }),
      },
      doc,
    );
  }
  return list;
}

export function renderTextList(doc, items, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const source = Array.isArray(items) ? items : [];
  if (source.length === 0) {
    return domCore.createElement(
      "p",
      {
        className: "empty-message",
        text: cleanText(opts.emptyText, { fallback: "None recorded.", maxLength: 240 }),
      },
      doc,
    );
  }
  const list = domCore.createElement(
    "ul",
    {
      className: opts.className || "text-list",
      attrs: opts.ariaLabel ? { "aria-label": cleanText(opts.ariaLabel, { fallback: "", maxLength: 120 }) } : {},
    },
    doc,
  );
  for (const entry of source) {
    let item = entry;
    if (typeof entry === "string") {
      item = { text: entry };
    } else if (!isPlainObject(entry)) {
      continue;
    }
    const text = cleanText(item.text, { fallback: "", maxLength: 800 });
    if (!text) {
      continue;
    }
    const tone = item.tone && ERROR_CODE_RE.test(String(item.tone)) ? String(item.tone) : null;
    const li = domCore.createElement(
      "li",
      {
        className: `text-list-item${tone ? ` tone-${tone}` : ""}`,
      },
      doc,
    );
    const children = [];
    if (item.icon) {
      children.push(
        domCore.createElement(
          "span",
          { className: "status-icon", attrs: { "aria-hidden": "true" }, text: cleanText(item.icon, { fallback: "•", maxLength: 8 }) },
          doc,
        ),
        " ",
      );
    }
    children.push(domCore.createElement("span", { className: "text-list-text", text }, doc));
    domCore.appendChildren(li, children, doc);
    domCore.appendChildren(list, [li], doc);
  }
  if (!list.childNodes || list.childNodes.length === 0) {
    return domCore.createElement(
      "p",
      {
        className: "empty-message",
        text: cleanText(opts.emptyText, { fallback: "None recorded.", maxLength: 240 }),
      },
      doc,
    );
  }
  return list;
}

export function renderLinkNav(doc, links, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const nav = domCore.createElement(
    "nav",
    {
      className: opts.className || "view-links",
      attrs: {
        "aria-label": cleanText(opts.ariaLabel, { fallback: "Project links", maxLength: 120 }),
        "data-role": opts.role || "view-links",
      },
    },
    doc,
  );
  if (opts.heading) {
    domCore.appendChildren(
      nav,
      [
        domCore.createElement("h3", {
          className: "nav-section-heading",
          text: cleanText(opts.heading, { fallback: "", maxLength: 120 }),
        }, doc),
      ],
      doc,
    );
  }
  const list = domCore.createElement("ul", { className: "link-list" }, doc);
  let count = 0;
  for (const link of Array.isArray(links) ? links : []) {
    if (!link || typeof link !== "object") {
      continue;
    }
    const href = typeof link.href === "string" ? link.href : "";
    const label = cleanText(link.label, { fallback: "", maxLength: 120 });
    if (!label || !domCore.isSafeUrlAttributeValue("href", href)) {
      continue;
    }
    const attrs = { href };
    if (link.focusKey) {
      attrs["data-focus-key"] = cleanText(link.focusKey, { fallback: "", maxLength: 160 });
    }
    if (link.isActive) {
      attrs["aria-current"] = "page";
    }
    if (link.view) {
      attrs["data-view"] = cleanText(link.view, { fallback: "", maxLength: 40 });
    }
    if (link.isPhase3) {
      attrs["data-phase"] = "phase3";
    }
    const anchor = domCore.createElement(
      "a",
      {
        className: `view-link${link.isActive ? " is-current" : ""}`,
        attrs,
        text: label,
      },
      doc,
    );
    const li = domCore.createElement("li", { className: "link-item" }, doc);
    domCore.appendChildren(li, [anchor], doc);
    domCore.appendChildren(list, [li], doc);
    count += 1;
  }
  if (count === 0) {
    domCore.appendChildren(
      nav,
      [
        domCore.createElement("p", {
          className: "empty-message",
          text: cleanText(opts.emptyText, { fallback: "No links are available.", maxLength: 240 }),
        }, doc),
      ],
      doc,
    );
  } else {
    domCore.appendChildren(nav, [list], doc);
  }
  return nav;
}

// --------------------------------------------------------------------------- project card model

function buildCountRows(counts) {
  const source = isPlainObject(counts) ? counts : {};
  return [
    { key: "tasks", label: "Tasks total", value: toNonNegativeInteger(source.tasks) },
    { key: "tasks_pending", label: "Tasks pending", value: toNonNegativeInteger(source.tasks_pending) },
    { key: "tasks_in_progress", label: "Tasks in progress", value: toNonNegativeInteger(source.tasks_in_progress) },
    { key: "tasks_completed", label: "Tasks completed", value: toNonNegativeInteger(source.tasks_completed) },
    { key: "tasks_failed", label: "Tasks failed", value: toNonNegativeInteger(source.tasks_failed) },
    { key: "tasks_blocked", label: "Tasks blocked", value: toNonNegativeInteger(source.tasks_blocked) },
    { key: "waves", label: "Waves total", value: toNonNegativeInteger(source.waves) },
    { key: "waves_pending", label: "Waves pending", value: toNonNegativeInteger(source.waves_pending) },
    { key: "waves_in_progress", label: "Waves in progress", value: toNonNegativeInteger(source.waves_in_progress) },
    { key: "waves_accepted", label: "Waves accepted", value: toNonNegativeInteger(source.waves_accepted) },
    { key: "reviews", label: "Reviews", value: toNonNegativeInteger(source.reviews) },
    { key: "findings", label: "Findings", value: toNonNegativeInteger(source.findings) },
  ];
}

function buildProjectCardModel(entry, options = {}) {
  const raw = isPlainObject(entry) ? entry : null;
  const rawId = raw ? raw.project_id : null;
  const validId = routesCore.isValidProjectId(rawId);
  const projectId = validId ? rawId : null;
  const displayId = cleanText(rawId, { fallback: "Unavailable project entry", maxLength: 128 });
  const degraded = !raw || !validId || raw.degraded === true;
  const errorCode = raw && typeof raw.error_code === "string" && raw.error_code.trim()
    ? cleanText(raw.error_code, { fallback: "degraded", maxLength: 64 })
    : !validId
      ? "invalid_project_id"
      : degraded
        ? "degraded"
        : null;
  const errorMessage = raw && typeof raw.error_message === "string" && raw.error_message.trim()
    ? cleanText(raw.error_message, { fallback: "", maxLength: 300 })
    : !validId
      ? "Project entry has an invalid identifier."
      : degraded
        ? "Project entry is degraded; canonical state could not be fully read."
        : "";

  const title = cleanText(raw && raw.title, {
    fallback: validId ? projectId : "Unavailable project entry",
    maxLength: 120,
  });
  const ideaSummary = cleanText(raw && raw.idea_summary, { fallback: "", maxLength: 300 });

  const stageRaw = raw && raw.stage;
  const stagePresentation = getStatusPresentation(typeof stageRaw === "string" ? stageRaw : "UNKNOWN");
  const readinessRaw = raw && isPlainObject(raw.readiness) ? raw.readiness : {};
  const healthKey = cleanText(readinessRaw.health, { fallback: "UNKNOWN", maxLength: 32 }).toUpperCase();
  const healthPresentation = getReadinessHealthPresentation(healthKey);
  const consistencyOverall = cleanText(readinessRaw.model_consistency_overall, {
    fallback: "UNKNOWN",
    maxLength: 64,
  }).toUpperCase();
  const consistencyPresentation = getVerificationPresentation(consistencyOverall);
  const freshnessCounts = isPlainObject(readinessRaw.freshness_counts)
    ? readinessRaw.freshness_counts
    : {};
  const freshnessRows = buildFreshnessSummaryRows(
    { counts: freshnessCounts, evaluated_at: null, thresholds: null },
    {
      now: options.now,
      includeZero: false,
      fallbackTimestamp: raw && typeof raw.updated_at === "string" ? raw.updated_at : null,
    },
  );

  const modelLockRaw = raw && isPlainObject(raw.model_lock) ? raw.model_lock : {};
  const modelId = cleanText(modelLockRaw.model_id, { fallback: "Unavailable", maxLength: 200 });
  const lockVersion =
    modelLockRaw.version === null || modelLockRaw.version === undefined || modelLockRaw.version === ""
      ? "—"
      : formatScalar(modelLockRaw.version, "—");
  const runtimeEnforcement = cleanText(modelLockRaw.runtime_enforcement, {
    fallback: "Unavailable",
    maxLength: 80,
  });

  const metaItems = [
    { key: "project_id", label: "Project id", value: displayId },
    { key: "stage", label: "Stage", value: stagePresentation.label },
    { key: "profile", label: "Profile", value: formatScalar(raw && raw.profile, "—") },
    { key: "plan_version", label: "Plan version", value: formatPlanVersion(raw && raw.plan_version) },
    {
      key: "approved_plan_version",
      label: "Approved plan",
      value: formatPlanVersion(raw && raw.approved_plan_version),
    },
    { key: "current_wave", label: "Current wave", value: formatScalar(raw && raw.current_wave, "—") },
    { key: "locked_model", label: "Locked model", value: modelId },
    { key: "lock_version", label: "Lock version", value: lockVersion },
    { key: "runtime_enforcement", label: "Runtime enforcement", value: runtimeEnforcement },
    { key: "updated_at", label: "Updated", value: formatTimestamp(raw && raw.updated_at) },
    { key: "created_at", label: "Created", value: formatTimestamp(raw && raw.created_at) },
  ];

  const readinessItems = [
    { key: "open_blockers", label: "Open blockers", value: toNonNegativeInteger(readinessRaw.open_blockers) },
    { key: "pending_approvals", label: "Pending approvals", value: toNonNegativeInteger(readinessRaw.pending_approvals) },
    {
      key: "open_blocking_findings",
      label: "Open blocking findings",
      value: toNonNegativeInteger(readinessRaw.open_blocking_findings),
    },
    {
      key: "open_model_violations",
      label: "Open model violations",
      value: toNonNegativeInteger(readinessRaw.open_model_violations),
    },
  ];

  const links = [];
  if (validId) {
    links.push({
      label: "Open project overview",
      href: routesCore.projectViewHref(projectId, "overview"),
      view: "overview",
      focusKey: `projects:open:${projectId}`,
    });
    links.push({
      label: "View full health (orchctl validation)",
      href: routesCore.projectViewHref(projectId, "health"),
      view: "health",
      focusKey: `projects:health:${projectId}`,
    });
  }

  return {
    projectId,
    displayId,
    validId,
    invalid: !validId,
    href: validId ? routesCore.projectViewHref(projectId, "overview") : null,
    healthHref: validId ? routesCore.projectViewHref(projectId, "health") : null,
    title,
    ideaSummary,
    degraded,
    degradedLabel: degraded ? "Degraded" : "Available",
    errorCode,
    errorMessage,
    stage: stagePresentation.status,
    stageLabel: stagePresentation.label,
    stageIcon: stagePresentation.icon,
    stageTone: stagePresentation.tone,
    profile: formatScalar(raw && raw.profile, "—"),
    planVersion: formatPlanVersion(raw && raw.plan_version),
    approvedPlanVersion: formatPlanVersion(raw && raw.approved_plan_version),
    currentWave: formatScalar(raw && raw.current_wave, "—"),
    createdAt: formatTimestamp(raw && raw.created_at),
    updatedAt: formatTimestamp(raw && raw.updated_at),
    updatedAtRaw: typeof (raw && raw.updated_at) === "string" ? raw.updated_at : null,
    counts: {
      tasks: toNonNegativeInteger(raw && raw.task_count),
      waves: toNonNegativeInteger(raw && raw.wave_count),
      rows: buildCountRows(raw && raw.counts),
    },
    countRows: buildCountRows(raw && raw.counts),
    metaItems,
    readiness: {
      lightweight: readinessRaw.lightweight !== false,
      health: healthPresentation.status,
      healthLabel: healthPresentation.label,
      healthIcon: healthPresentation.icon,
      healthTone: healthPresentation.tone,
      healthDescription: healthPresentation.description,
      openBlockers: toNonNegativeInteger(readinessRaw.open_blockers),
      pendingApprovals: toNonNegativeInteger(readinessRaw.pending_approvals),
      openBlockingFindings: toNonNegativeInteger(readinessRaw.open_blocking_findings),
      openModelViolations: toNonNegativeInteger(readinessRaw.open_model_violations),
      modelConsistencyOverall: consistencyPresentation.level,
      modelConsistencyLabel: consistencyPresentation.label,
      modelConsistencyIcon: consistencyPresentation.icon,
      modelConsistencyTone: consistencyPresentation.tone,
      modelConsistencyDescription: consistencyPresentation.description,
      modelConsistencyLimitation: consistencyPresentation.limitation,
      rows: readinessItems,
      freshnessRows,
      freshnessLimitation: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
      freshnessNote:
        freshnessRows.length > 0
          ? "Aggregate freshness summary; \"Summary evaluated at\" timestamps use the project update timestamp when per-task evidence is unavailable (zero-count states omit the timestamp). Open full health for authoritative validation output."
          : "",
    },
    modelLock: {
      modelId,
      version: lockVersion,
      runtimeEnforcement,
    },
    links,
    limitation: formatCore.LIGHTWEIGHT_LIMITATION,
  };
}

export function buildProjectsViewModel(data, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const malformed = !isPlainObject(data) || !Array.isArray(data.projects);
  const source = isPlainObject(data) ? data : {};
  const rawProjects = Array.isArray(source.projects) ? source.projects : [];
  const projects = rawProjects.map((entry, index) =>
    buildProjectCardModel(entry, { ...opts, index }),
  );
  const empty = rawProjects.length === 0 && !malformed;
  const degradedCount = projects.filter((project) => project.degraded).length;
  const emptyMessage = cleanText(source.empty_message, {
    fallback: "No orchestration projects found under .autonomous/projects.",
    maxLength: 300,
  });
  return {
    kind: "projects",
    title: "Projects",
    malformed,
    empty,
    emptyMessage,
    count: Number.isInteger(source.count) ? source.count : projects.length,
    degradedCount,
    lightweight: true,
    lightweightLabel: "Lightweight overview",
    lightweightDescription: formatCore.LIGHTWEIGHT_LIMITATION,
    lightweightNote: cleanText(source.lightweight_note, {
      fallback: formatCore.LIGHTWEIGHT_LIMITATION,
      maxLength: 500,
    }),
    limitation: formatCore.LIGHTWEIGHT_LIMITATION,
    projects,
    projectLinks: projects
      .filter((project) => project.validId)
      .map((project) => ({
        label: project.title && project.title !== project.projectId
          ? `${project.displayId} — ${project.title}`
          : project.displayId,
        href: project.href,
        focusKey: `projects:switch:${project.projectId}`,
      })),
  };
}

// --------------------------------------------------------------------------- DOM rendering

function renderProjectCard(doc, project, index) {
  const article = domCore.createElement(
    "article",
    {
      className: `project-card${project.degraded ? " is-degraded tone-degraded" : ""}`,
      attrs: {
        "data-role": "project-card",
        "data-project-id": project.validId ? project.projectId : undefined,
        "aria-labelledby": `project-card-heading-${index}`,
      },
    },
    doc,
  );
  const heading = domCore.createElement(
    "h3",
    {
      className: "project-card-heading",
      attrs: { id: `project-card-heading-${index}` },
    },
    doc,
  );
  if (project.validId) {
    domCore.appendChildren(
      heading,
      [
        domCore.createElement(
          "a",
          {
            className: "project-card-link",
            attrs: {
              href: project.href,
              "data-focus-key": `projects:open:${project.projectId}`,
              "data-view": "overview",
            },
            text: project.title,
          },
          doc,
        ),
      ],
      doc,
    );
  } else {
    domCore.appendChildren(
      heading,
      [domCore.createTextNode(project.title || "Unavailable project entry", doc)],
      doc,
    );
  }
  const header = domCore.createElement("div", { className: "project-card-header" }, doc);
  const badges = [];
  if (project.degraded) {
    badges.push({
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: project.errorMessage || "Project entry is degraded.",
    });
  }
  badges.push({
    key: `readiness:${project.readiness.health}`,
    label: `Lightweight health: ${project.readiness.healthLabel}`,
    icon: project.readiness.healthIcon,
    tone: project.readiness.healthTone,
    description: project.readiness.healthDescription,
  });
  badges.push({
    key: `consistency:${project.readiness.modelConsistencyOverall}`,
    label: project.readiness.modelConsistencyLabel,
    icon: project.readiness.modelConsistencyIcon,
    tone: project.readiness.modelConsistencyTone,
    description: project.readiness.modelConsistencyDescription,
  });
  if (project.stageTone) {
    badges.push({
      key: `stage:${project.stage}`,
      label: `Stage: ${project.stageLabel}`,
      icon: project.stageIcon,
      tone: project.stageTone,
      description: `Project stage is ${project.stageLabel}.`,
    });
  }
  const badgeRow = renderBadgeRow(doc, badges, { role: "project-badges" });
  domCore.appendChildren(header, [heading], doc);
  if (badgeRow) {
    domCore.appendChildren(header, [badgeRow], doc);
  }
  domCore.appendChildren(article, [header], doc);

  if (project.ideaSummary) {
    domCore.appendChildren(
      article,
      [domCore.createElement("p", { className: "project-idea", text: project.ideaSummary }, doc)],
      doc,
    );
  }

  if (project.degraded) {
    const degradedBox = domCore.createElement(
      "div",
      {
        className: "degraded-note tone-degraded",
        attrs: { "data-role": "degraded-detail", role: "status" },
      },
      doc,
    );
    domCore.appendChildren(
      degradedBox,
      [
        domCore.createElement("p", {
          className: "degraded-message",
          text: project.errorMessage || "Project entry is degraded; canonical state could not be fully read.",
        }, doc),
        domCore.createElement("p", {
          className: "section-note",
          text: `Error code: ${project.errorCode || "degraded"}`,
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(article, [degradedBox], doc);
  }

  domCore.appendChildren(
    article,
    [
      domCore.createElement("h4", { text: "Project summary" }, doc),
      renderDefinitionList(doc, project.metaItems, { ariaLabel: `Summary for ${project.displayId}` }),
      domCore.createElement("h4", { text: "Counts" }, doc),
      renderStatGrid(doc, project.countRows, { ariaLabel: `Counts for ${project.displayId}` }),
      domCore.createElement("h4", { text: "Lightweight readiness indicators" }, doc),
      renderStatGrid(doc, project.readiness.rows, {
        ariaLabel: `Readiness counts for ${project.displayId}`,
      }),
    ],
    doc,
  );

  domCore.appendChildren(
    article,
    [
      renderFreshnessSummarySection(doc, {
        id: `project-card-freshness-${index}`,
        heading: "Freshness summary",
        rows: project.readiness.freshnessRows,
        emptyText: "No task freshness data is available in the lightweight overview.",
        note: project.readiness.freshnessNote,
        limitation: project.readiness.freshnessLimitation,
      }),
    ],
    doc,
  );

  const links = [];
  if (project.validId) {
    links.push({
      label: "Open project overview",
      href: project.href,
      view: "overview",
      focusKey: `projects:open:${project.projectId}`,
    });
    links.push({
      label: "View full health (orchctl validation)",
      href: project.healthHref,
      view: "health",
      focusKey: `projects:health:${project.projectId}`,
    });
  }
  domCore.appendChildren(
    article,
    [
      renderLinkNav(doc, links, {
        ariaLabel: `Links for ${project.displayId}`,
        role: "project-card-links",
        emptyText: "This project entry is unavailable.",
      }),
    ],
    doc,
  );
  return article;
}

export function renderProjectsView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildProjectsViewModel({ projects: [] }, opts);
  const section = domCore.createElement(
    "section",
    {
      className: "views-a projects-view",
      attrs: {
        "data-role": "projects-view",
        "aria-labelledby": "projects-view-heading",
      },
    },
    doc,
  );
  const header = domCore.createElement("header", { className: "view-header" }, doc);
  domCore.appendChildren(
    header,
    [
      domCore.createElement("h2", {
        attrs: { id: "projects-view-heading" },
        text: "Projects",
      }, doc),
      domCore.createElement("p", {
        className: "view-intro",
        text: `${safeModel.count} project${safeModel.count === 1 ? "" : "s"} available. Read-only overview of canonical orchestration project state.`,
      }, doc),
    ],
    doc,
  );
  const lightweightBadge = renderBadgeRow(
    doc,
    [
      {
        key: "lightweight",
        label: "Lightweight overview",
        icon: "◌",
        tone: "lightweight",
        description: formatCore.LIGHTWEIGHT_LIMITATION,
      },
    ],
    { role: "lightweight-indicator" },
  );
  if (lightweightBadge) {
    domCore.appendChildren(header, [lightweightBadge], doc);
  }
  domCore.appendChildren(
    header,
    [
      domCore.createElement("p", {
        className: "limitation-note",
        text: safeModel.lightweightNote || formatCore.LIGHTWEIGHT_LIMITATION,
      }, doc),
    ],
    doc,
  );
  domCore.appendChildren(section, [header], doc);

  if (safeModel.degradedCount > 0) {
    const degradedBanner = domCore.createElement(
      "section",
      {
        className: "degraded-banner tone-degraded",
        attrs: {
          "data-role": "degraded-indicator",
          role: "status",
          "aria-live": "polite",
        },
      },
      doc,
    );
    const badge = renderStatusBadge(doc, {
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: "One or more project entries are degraded.",
    });
    domCore.appendChildren(
      degradedBanner,
      [
        badge,
        " ",
        domCore.createElement("span", {
          text: `${safeModel.degradedCount} project entr${safeModel.degradedCount === 1 ? "y is" : "ies are"} degraded; other projects remain available.`,
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(section, [degradedBanner], doc);
  }

  if (safeModel.projectLinks.length > 0) {
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, safeModel.projectLinks, {
          ariaLabel: "Project switcher links",
          role: "projects-index",
          heading: "Project links",
          className: "view-links project-index",
        }),
      ],
      doc,
    );
  }

  if (safeModel.projects.length === 0) {
    const emptyPanel = renderStatusPanel(doc, "empty", {
      title: "No projects yet",
      detail: safeModel.emptyMessage,
      limitation: formatCore.LIGHTWEIGHT_LIMITATION,
      recoveryLinks: [{ label: "Projects overview", href: routesCore.PROJECTS_HASH }],
    });
    domCore.appendChildren(section, [emptyPanel], doc);
    return section;
  }

  const grid = domCore.createElement(
    "ul",
    {
      className: "card-grid",
      attrs: { "aria-label": "Project cards" },
    },
    doc,
  );
  safeModel.projects.forEach((project, index) => {
    const li = domCore.createElement("li", { className: "card-grid-item" }, doc);
    domCore.appendChildren(li, [renderProjectCard(doc, project, index)], doc);
    domCore.appendChildren(grid, [li], doc);
  });
  domCore.appendChildren(section, [grid], doc);
  return section;
}

export function renderProjectsLoading(doc) {
  return renderStatusPanel(doc, "loading", {
    title: "Loading projects",
    detail: "Reading the project list from the local read-only API.",
  });
}

export function renderProjectsEmpty(doc, data, options = {}) {
  const model = buildProjectsViewModel(data, options);
  return renderStatusPanel(doc, "empty", {
    title: "No projects yet",
    detail: model.emptyMessage,
    limitation: formatCore.LIGHTWEIGHT_LIMITATION,
    recoveryLinks: [{ label: "Projects overview", href: routesCore.PROJECTS_HASH }],
  });
}

export function renderProjectsError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  return renderStatusPanel(doc, info.degraded ? "degraded" : "error", {
    title: info.degraded ? "Projects unavailable (degraded)" : "Unable to load projects",
    detail: `${info.message} Check that the local dashboard server is running and reload the page.`,
    errorCode: info.code,
    limitation: formatCore.LIGHTWEIGHT_LIMITATION,
    recoveryLinks: [{ label: "Projects overview", href: routesCore.PROJECTS_HASH }],
    retry: opts.onRetry
      ? { label: "Retry", role: "retry", focusKey: "projects:retry" }
      : null,
    onRetry: opts.onRetry,
  });
}

// --------------------------------------------------------------------------- mount

function readContextRevision(context) {
  if (!isPlainObject(context)) {
    return null;
  }
  try {
    if (typeof context.getRevision === "function") {
      const value = context.getRevision();
      if (typeof value === "string" && value) {
        return value;
      }
    }
  } catch {
    // Revision accessors are best effort.
  }
  try {
    const value = context.revision;
    if (typeof value === "string" && value) {
      return value;
    }
  } catch {
    // Revision accessors are best effort.
  }
  return null;
}

function readShellProjectsRevision(context) {
  if (!isPlainObject(context)) {
    return null;
  }
  const candidates = [];
  try {
    candidates.push(context.projectsRevision);
  } catch {
    // Shell getters are best effort.
  }
  try {
    if (isPlainObject(context.projectsEnvelope)) {
      candidates.push(context.projectsEnvelope.revision);
    }
  } catch {
    // Shell getters are best effort.
  }
  candidates.push(readContextRevision(context));
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate) {
      return candidate;
    }
  }
  return null;
}

function readShellProjectsData(context) {
  if (!isPlainObject(context)) {
    return null;
  }
  try {
    const data = context.projectsData;
    if (isPlainObject(data) && Array.isArray(data.projects)) {
      return data;
    }
  } catch {
    // Shell getters are best effort.
  }
  try {
    if (Array.isArray(context.projects)) {
      const projects = context.projects;
      return {
        projects,
        count: projects.length,
        empty: projects.length === 0,
      };
    }
  } catch {
    // Shell getters are best effort.
  }
  return null;
}

export async function mount(container, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const doc =
    (container && container.ownerDocument) ||
    ctx.document ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!container || !doc) {
    throw new Error("Projects view requires a container and document.");
  }
  const apiGet = resolveApiGet(ctx);
  const shellProjectsData = readShellProjectsData(ctx);
  const refreshProjectsContext =
    typeof ctx.refreshProjects === "function"
      ? (options) => ctx.refreshProjects(options)
      : null;
  const state = {
    destroyed: false,
    generation: 0,
    previousModel: null,
    pending: null,
  };

  void ensureViewStylesheet(ctx, doc);

  function updateRevision(revision) {
    if (!revision || typeof revision !== "string") {
      return;
    }
    const updater =
      typeof ctx.updateViewState === "function"
        ? ctx.updateViewState
        : ctx.stateStore && typeof ctx.stateStore.updateViewState === "function"
          ? (patch) => ctx.stateStore.updateViewState("projects", patch)
          : null;
    if (!updater) {
      return;
    }
    try {
      updater({ revision });
    } catch {
      // State persistence is best effort and never blocks rendering.
    }
  }

  async function fetchProjectsData(explicit) {
    if (!explicit && shellProjectsData) {
      return {
        data: shellProjectsData,
        revision: readShellProjectsRevision(ctx),
      };
    }
    if (refreshProjectsContext) {
      const result = await refreshProjectsContext();
      if (result && typeof result === "object" && result.ok === false) {
        if (result.aborted) {
          return { aborted: true };
        }
        throw result.error || {
          code: "error",
          message: "Projects request failed.",
          status: 0,
        };
      }
      if (
        isPlainObject(result) &&
        result.ok === true &&
        Object.prototype.hasOwnProperty.call(result, "data")
      ) {
        const envelopeRevision =
          isPlainObject(result.envelope) && typeof result.envelope.revision === "string"
            ? result.envelope.revision
            : null;
        return {
          data: result.data,
          revision:
            (typeof result.revision === "string" && result.revision) ||
            envelopeRevision ||
            readShellProjectsRevision(ctx),
        };
      }
      if (isPlainObject(result) && Array.isArray(result.projects)) {
        return {
          data: result,
          revision:
            (typeof result.revision === "string" && result.revision) ||
            readShellProjectsRevision(ctx),
        };
      }
      return {
        data: result,
        revision: readShellProjectsRevision(ctx),
      };
    }
    const raw = await apiGet(PROJECTS_API_PATH);
    if (
      isPlainObject(raw) &&
      raw.ok === true &&
      Object.prototype.hasOwnProperty.call(raw, "data")
    ) {
      return {
        data: raw.data,
        revision: typeof raw.revision === "string" && raw.revision ? raw.revision : null,
      };
    }
    return {
      data: raw,
      revision:
        isPlainObject(raw) && typeof raw.revision === "string" && raw.revision
          ? raw.revision
          : null,
    };
  }

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderProjectsLoading(doc)]);
    }
    try {
      const fetched = await fetchProjectsData(opts.explicit === true);
      if (fetched && fetched.aborted) {
        return { ok: false, aborted: true, reason: "aborted" };
      }
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const data = fetched.data;
      if (!isPlainObject(data) || !Array.isArray(data.projects)) {
        const shapeError = new Error("Projects response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildProjectsViewModel(data, { now: ctx.now });
      state.previousModel = model;
      if (model.empty) {
        replaceContainer(container, [renderProjectsEmpty(doc, data, { now: ctx.now })]);
      } else {
        replaceContainer(container, [
          renderProjectsView(doc, model, {
            onRetry: () => load({ explicit: true, focusKey: "projects:retry" }),
            now: ctx.now,
          }),
        ]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      updateRevision(
        fetched.revision ||
          (isPlainObject(data) && typeof data.revision === "string" ? data.revision : null),
      );
      return { ok: true, empty: model.empty, model, revision: fetched.revision || null };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      if (state.previousModel) {
        const notice = renderNotice(doc, {
          error: { code: info.code, message: info.message, status: info.status },
          title: info.degraded ? "Projects refresh degraded" : "Projects refresh failed",
          detail: `${info.message} Showing previously loaded project data.`,
          limitation: formatCore.LIGHTWEIGHT_LIMITATION,
          recoveryLinks: [{ label: "Projects overview", href: routesCore.PROJECTS_HASH }],
          retry: { label: "Retry", role: "retry", focusKey: "projects:retry" },
          onRetry: () => load({ explicit: true, focusKey: "projects:retry" }),
        });
        replaceContainer(container, [notice, renderProjectsView(doc, state.previousModel, { now: ctx.now })]);
      } else {
        replaceContainer(container, [
          renderProjectsError(doc, error, {
            onRetry: () => load({ explicit: true, focusKey: "projects:retry" }),
          }),
        ]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      return { ok: false, error: info };
    }
  }

  const initial = await load({ showLoading: true, explicit: false });
  return {
    refresh(info = {}) {
      if (state.destroyed) {
        return Promise.resolve({ ok: false, reason: "unmounted" });
      }
      const focusKey = captureFocusKey(container, doc);
      if (info && typeof info.revision === "string") {
        updateRevision(info.revision);
      }
      return load({ showLoading: false, focusKey, explicit: true });
    },
    retry() {
      return load({
        showLoading: false,
        focusKey: captureFocusKey(container, doc),
        explicit: true,
      });
    },
    unmount() {
      state.destroyed = true;
      state.generation += 1;
    },
    getModel() {
      return state.previousModel;
    },
    lastResult: initial,
  };
}

export default {
  FRESHNESS_STATE_DEFAULT_REASONS,
  PROJECTS_API_PATH,
  VIEW_STYLESHEET,
  styles,
  buildFreshnessSummaryRows,
  buildProjectApiPath,
  buildProjectsViewModel,
  captureFocusKey,
  cleanText,
  createRetryButton,
  ensureViewStylesheet,
  findFocusKey,
  formatPlanVersion,
  formatScalar,
  formatTimestamp,
  getReadinessHealthPresentation,
  getStatusPresentation,
  getVerificationPresentation,
  isPlainObject,
  mount,
  normalizeViewError,
  renderBadgeRow,
  renderDefinitionList,
  renderFreshnessRow,
  renderFreshnessSummarySection,
  renderLinkNav,
  renderNotice,
  renderProjectsEmpty,
  renderProjectsError,
  renderProjectsLoading,
  renderProjectsView,
  renderStatGrid,
  renderStatusPanel,
  renderTextList,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
};
