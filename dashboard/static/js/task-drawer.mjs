/**
 * Accessible task-detail drawer helpers for the Phase 3 workflow view (T-027).
 *
 * Contract coverage: FR-019 (task selection drawer), FR-022 (large-graph
 * usability), FR-017/FR-013 (freshness state + reason + last evidence),
 * US-007/US-011, NFR-005 (WCAG 2.2 AA mechanics).
 *
 * Design:
 *   - dialog semantics (`role="dialog"`, `aria-modal="true"`,
 *     `aria-labelledby`, `aria-describedby`) built from safe DOM helpers;
 *   - focus capture, move-in, containment/trap and Escape/close return focus
 *     to the originating workflow node;
 *   - background `inert`/`aria-hidden` handling with snapshot restore;
 *   - explicit loading / error / retry / unknown-task / stale-task states;
 *   - dependency navigation callbacks and unknown/stale task-id hooks;
 *   - all state-provided text is rendered through text nodes (never markup
 *     strings); no form, input, select, textarea or mutation controls exist;
 *   - pure model/state/classification helpers are DOM-agnostic for tests.
 *
 * CSS is loaded through `styles.mjs` (`/static/css/workflow-controls.css`).
 */
import * as domCore from "./dom.mjs";
import * as stylesCore from "./styles.mjs";
import {
  ACTIVE_NOT_LIVENESS_LIMITATION,
  DERIVED_AUTHORITY_LIMITATION,
  VERIFIED_LIMITATION,
  formatDisplayText,
  formatFreshness,
  formatStatusLabel,
  formatUtcTimestamp,
  formatVerificationLevel,
  redactDisplayText,
} from "./format.mjs";

export const TASK_DRAWER_VERSION = "1.0";
export const TASK_DRAWER_ROLE = "dialog";
export const TASK_DRAWER_TITLE = "Task details";
export const TASK_DRAWER_CLOSE_LABEL = "Close task details";
export const TASK_DRAWER_RETRY_LABEL = "Retry loading task details";
export const TASK_DRAWER_DESCRIPTION =
  "Read-only task details. Press Escape or use Close to return to the selected workflow task.";
export const TASK_DRAWER_READONLY_NOTE =
  "Read-only task detail drawer: only selection, dependency navigation and read retry controls are provided; no lifecycle action can be triggered.";
export const TASK_DRAWER_LIMITATIONS = Object.freeze({
  freshness: ACTIVE_NOT_LIVENESS_LIMITATION,
  verified: VERIFIED_LIMITATION,
  authority: DERIVED_AUTHORITY_LIMITATION,
  readonly: TASK_DRAWER_READONLY_NOTE,
});
export const TASK_DRAWER_ERROR_MESSAGES = Object.freeze({
  unknown_task: "This task is not available in the current project workflow.",
  stale_task: "This task is no longer part of the current workflow snapshot.",
  error: "Task details could not be loaded.",
});
export const TASK_DRAWER_STATES = Object.freeze({
  CLOSED: "closed",
  LOADING: "loading",
  READY: "ready",
  ERROR: "error",
  UNKNOWN_TASK: "unknown_task",
  STALE_TASK: "stale_task",
});
export const TASK_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;

export const WORKFLOW_CONTROLS_STYLESHEET = "/static/css/workflow-controls.css";
export const WORKFLOW_CONTROLS_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(
  WORKFLOW_CONTROLS_STYLESHEET,
);
export const styles = Object.freeze([WORKFLOW_CONTROLS_MODULE_STYLESHEET]);
export const WORKFLOW_CONTROLS_MODULE_VERSION = TASK_DRAWER_VERSION;

let drawerInstanceCounter = 0;

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function asString(value) {
  if (value === null || value === undefined) {
    return "";
  }
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]+/g;

function cleanText(value, fallback = "", maxLength = 2000) {
  const text = formatDisplayText(value, { fallback, maxLength });
  return text;
}

/**
 * Attribute-bound text: applies visible-text redaction/limits and strips all
 * C0/DEL control characters (including newline and tab) before any value is
 * passed to domCore.setAttributeSafe.
 */
function cleanAttrText(value, fallback = "", maxLength = 2000) {
  const text = formatDisplayText(value, { fallback: "", maxLength });
  const stripped = text.replace(CONTROL_CHARS_RE, " ").replace(/\s+/g, " ").trim();
  return stripped || fallback;
}

/**
 * Child-node iteration supporting real NodeList/HTMLCollection (length+item),
 * array-like objects (length/index/item), iterables and plain arrays; null-safe.
 */
function getChildNodes(node) {
  if (!node) {
    return [];
  }
  const list = node.childNodes;
  if (!list) {
    return [];
  }
  if (Array.isArray(list)) {
    return list.slice();
  }
  const out = [];
  if (typeof list.length === "number" && Number.isFinite(list.length)) {
    const length = Math.max(0, Math.floor(list.length));
    for (let index = 0; index < length; index += 1) {
      let child = null;
      if (typeof list.item === "function") {
        try {
          child = list.item(index);
        } catch {
          child = null;
        }
      }
      if (child === null || child === undefined) {
        try {
          child = list[index];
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
  if (typeof Symbol !== "undefined" && list[Symbol.iterator]) {
    try {
      return Array.from(list);
    } catch {
      return out;
    }
  }
  return out;
}

function cleanNullableText(value, maxLength = 2000) {
  if (value === null || value === undefined) {
    return null;
  }
  const text = cleanText(value, "", maxLength);
  return text === "" ? null : text;
}

function cleanStringList(value, maxLength = 1000) {
  if (!Array.isArray(value)) {
    return [];
  }
  const out = [];
  for (const item of value) {
    if (typeof item !== "string" && typeof item !== "number" && typeof item !== "boolean") {
      continue;
    }
    const text = cleanText(item, "", maxLength);
    if (text !== "") {
      out.push(text);
    }
  }
  return out;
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

function toBoolean(value) {
  if (typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number") {
    return value !== 0;
  }
  if (typeof value === "string") {
    const lower = value.trim().toLowerCase();
    return lower === "true" || lower === "1" || lower === "yes";
  }
  return false;
}

function normalizeTimestamp(value) {
  if (typeof value !== "string" || !value.trim()) {
    return null;
  }
  return cleanNullableText(value, 120);
}

function cloneValue(value) {
  if (Array.isArray(value)) {
    return value.map((item) => cloneValue(item));
  }
  if (isPlainObject(value)) {
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      out[key] = cloneValue(item);
    }
    return out;
  }
  return value;
}

// --------------------------------------------------------------------------- URLs/styles

/**
 * Load `/static/css/workflow-controls.css` via the shared stylesheet loader.
 * Failures never block mounting; injected fake documents without a view are
 * skipped unless a custom loader is supplied.
 */
export function ensureWorkflowControlsStylesheet(context = {}, doc) {
  const ctx = isPlainObject(context) ? context : {};
  const documentRef = doc || ctx.document || null;
  const customLoader = typeof ctx.loadStylesheet === "function";
  const loader =
    typeof ctx.loadStylesheet === "function"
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
    const result = loader(WORKFLOW_CONTROLS_STYLESHEET, { doc: documentRef });
    if (result && typeof result.then === "function") {
      return result.catch(() => null);
    }
    return Promise.resolve(result === undefined ? null : result);
  } catch {
    return Promise.resolve(null);
  }
}

// --------------------------------------------------------------------------- task id + errors

/**
 * Validate a canonical task id (`^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$`, no dots).
 */
export function isValidTaskId(value) {
  return typeof value === "string" && TASK_ID_RE.test(value);
}

export function validateTaskIdSelection(value) {
  if (isValidTaskId(value)) {
    return { valid: true, taskId: value, code: null };
  }
  const display = typeof value === "string" ? redactDisplayText(value, { maxLength: 80 }) : "";
  return {
    valid: false,
    taskId: display || null,
    code: "invalid_task_id",
  };
}

export function isValidTaskIdValue(value) {
  return isValidTaskId(value);
}

function rawErrorCode(error) {
  if (!error || typeof error !== "object") {
    return null;
  }
  if (typeof error.code === "string" && error.code.trim()) {
    return error.code.trim().toLowerCase();
  }
  if (isPlainObject(error.error) && typeof error.error.code === "string" && error.error.code.trim()) {
    return error.error.code.trim().toLowerCase();
  }
  return null;
}

function rawErrorMessage(error) {
  if (error === null || error === undefined) {
    return "";
  }
  if (typeof error === "string") {
    return cleanText(error, "", 500);
  }
  if (isPlainObject(error)) {
    if (isPlainObject(error.error) && typeof error.error.message === "string") {
      return cleanText(error.error.message, "", 500);
    }
    if (typeof error.message === "string") {
      return cleanText(error.message, "", 500);
    }
  }
  if (error instanceof Error) {
    return cleanText(error.message, "", 500);
  }
  return cleanText(String(error), "", 500);
}

function rawErrorStatus(error) {
  if (!error || typeof error !== "object") {
    return null;
  }
  if (typeof error.status === "number" && Number.isFinite(error.status)) {
    return error.status;
  }
  if (typeof error.statusCode === "number" && Number.isFinite(error.statusCode)) {
    return error.statusCode;
  }
  return null;
}

const UNKNOWN_TASK_CODES = new Set([
  "not_found",
  "task_not_found",
  "unknown_task",
  "invalid_task_id",
  "task_missing",
]);
const STALE_TASK_CODES = new Set([
  "stale_task",
  "stale_task_id",
  "task_removed",
  "task_stale",
  "stale_snapshot",
]);
const RETRYABLE_CODES = new Set([
  "degraded",
  "service_unavailable",
  "engine_timeout",
  "engine_degraded",
  "network_error",
  "timeout",
  "unavailable",
  "error",
]);

/**
 * Classify a task-detail load error (including unknown/stale task id hooks)
 * into a safe, read-only error presentation.
 */
export function classifyTaskError(error, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const code = rawErrorCode(error);
  const status = rawErrorStatus(error);
  const requestedId =
    typeof ctx.requestedTaskId === "string" && ctx.requestedTaskId
      ? ctx.requestedTaskId
      : typeof ctx.taskId === "string" && ctx.taskId
        ? ctx.taskId
        : null;
  const selectedId =
    typeof ctx.selectedTaskId === "string" && ctx.selectedTaskId
      ? ctx.selectedTaskId
      : requestedId;
  const detailId = typeof ctx.detailId === "string" && ctx.detailId ? ctx.detailId : null;
  const safeTaskId =
    requestedId && isValidTaskId(requestedId)
      ? requestedId
      : requestedId
        ? redactDisplayText(requestedId, { maxLength: 64 })
        : selectedId
          ? redactDisplayText(selectedId, { maxLength: 64 })
          : "unknown";

  let kind = "error";
  if (ctx.invalidTaskId === true || (code && UNKNOWN_TASK_CODES.has(code)) || status === 404) {
    kind = "unknown_task";
  } else if (
    ctx.stale === true ||
    (code && STALE_TASK_CODES.has(code)) ||
    (detailId && requestedId && detailId !== requestedId) ||
    (selectedId && requestedId && selectedId !== requestedId)
  ) {
    kind = "stale_task";
  }

  const rawMessage = rawErrorMessage(error);
  const detail =
    rawMessage && rawMessage !== TASK_DRAWER_ERROR_MESSAGES[kind]
      ? `Details: ${rawMessage}`
      : "";
  let title = "Task details unavailable";
  let message = TASK_DRAWER_ERROR_MESSAGES.error;
  let recoveryHint = "Use Retry to attempt the read again, or close the panel.";
  let retryable = false;

  if (kind === "unknown_task") {
    title = "Task not found";
    message =
      requestedId || selectedId
        ? `Task ${safeTaskId} is not available in this project.`
        : TASK_DRAWER_ERROR_MESSAGES.unknown_task;
    recoveryHint =
      "Select another task in the graph or table, or close the panel. The workflow graph remains available.";
    retryable = ctx.retryUnknown === true;
  } else if (kind === "stale_task") {
    title = "Task selection is stale";
    message = `Task ${safeTaskId} is no longer part of the current workflow snapshot.`;
    recoveryHint =
      "Select another task in the graph or table, or close the panel. The workflow graph remains available.";
    retryable = ctx.retryStale === true;
  } else {
    const messageTrimmed = rawMessage.trim();
    if (messageTrimmed) {
      message = `${TASK_DRAWER_ERROR_MESSAGES.error} ${messageTrimmed}`;
    }
    retryable = code ? RETRYABLE_CODES.has(code) || status >= 500 : true;
    if (status === null && !code) {
      retryable = true;
    }
  }
  if (ctx.retryableOverride !== undefined) {
    retryable = Boolean(ctx.retryableOverride);
  }

  return {
    kind,
    state: kind,
    code: code || (kind === "unknown_task" ? "not_found" : kind === "stale_task" ? "stale_task" : "error"),
    status,
    taskId: selectedId || requestedId || null,
    safeTaskId,
    title,
    message,
    detail: detail || null,
    recoveryHint,
    retryable,
    canRetry: Boolean(retryable && typeof ctx.onRetry !== "function" ? retryable : retryable),
    preserveGraph: true,
    readOnly: true,
  };
}

export function isUnknownTaskError(error, context = {}) {
  return classifyTaskError(error, context).kind === "unknown_task";
}

export function isStaleTaskError(error, context = {}) {
  return classifyTaskError(error, context).kind === "stale_task";
}

export function isRetryableTaskError(error, context = {}) {
  return classifyTaskError(error, context).retryable;
}

/**
 * Hook resolving unknown/stale selected task ids and mismatched detail
 * responses. Returns an error object or `null` when selection is valid.
 */
export function resolveSelectedTaskError(input = {}) {
  const src = isPlainObject(input) ? input : {};
  const selectedTaskId =
    typeof src.selectedTaskId === "string"
      ? src.selectedTaskId
      : typeof src.taskId === "string"
        ? src.taskId
        : null;
  const requestedTaskId =
    typeof src.requestedTaskId === "string" ? src.requestedTaskId : selectedTaskId;
  const detail = isPlainObject(src.detail) ? src.detail : null;
  const detailId = detail && typeof detail.id === "string" ? detail.id : null;
  const ctx = {
    taskId: requestedTaskId || selectedTaskId,
    requestedTaskId: requestedTaskId || selectedTaskId,
    selectedTaskId: selectedTaskId || requestedTaskId,
    detailId,
    stale: src.stale === true,
    retryUnknown: src.retryUnknown === true,
    retryStale: src.retryStale === true,
  };

  if (src.error !== undefined && src.error !== null) {
    return classifyTaskError(src.error, ctx);
  }
  if (selectedTaskId && !isValidTaskId(selectedTaskId)) {
    return classifyTaskError(
      { code: "invalid_task_id", message: "Task id is not valid." },
      { ...ctx, invalidTaskId: true, requestedTaskId: selectedTaskId, selectedTaskId },
    );
  }
  if (requestedTaskId && !isValidTaskId(requestedTaskId)) {
    return classifyTaskError(
      { code: "invalid_task_id", message: "Task id is not valid." },
      { ...ctx, invalidTaskId: true, requestedTaskId, selectedTaskId: selectedTaskId || requestedTaskId },
    );
  }
  if (detailId && requestedTaskId && detailId !== requestedTaskId) {
    return classifyTaskError(
      { code: "stale_task", message: "Selected task does not match the returned task detail." },
      { ...ctx, stale: true },
    );
  }
  if (
    src.staleOnRevisionMismatch === true &&
    typeof src.currentRevision === "string" &&
    typeof src.responseRevision === "string" &&
    src.currentRevision !== src.responseRevision
  ) {
    return classifyTaskError(
      { code: "stale_task", message: "Task detail was loaded from an older snapshot revision." },
      { ...ctx, stale: true },
    );
  }
  return null;
}

export function buildTaskDrawerError(error, options = {}) {
  return classifyTaskError(error, options);
}

// --------------------------------------------------------------------------- pure model

export function buildTaskFreshness(freshness, options = {}) {
  const formatted = formatFreshness(isPlainObject(freshness) ? freshness : {}, options);
  const thresholds = isPlainObject(freshness) && isPlainObject(freshness.thresholds)
    ? {
        active_ttl_seconds: toNonNegativeInteger(freshness.thresholds.active_ttl_seconds),
        stale_ttl_seconds: toNonNegativeInteger(freshness.thresholds.stale_ttl_seconds),
      }
    : null;
  return {
    state: formatted.state,
    label: formatted.label,
    shortLabel: formatted.shortLabel,
    icon: formatted.icon,
    tone: formatted.tone,
    description: formatted.description,
    reason: formatted.reasonCode,
    reasonText: formatted.reason,
    evidence_at: formatted.evidence_at,
    evidenceAt: formatted.evidenceAt,
    evidenceUtc: formatted.evidenceUtc,
    evidenceLabel: formatted.evidenceLabel,
    hasEvidence: Boolean(formatted.evidenceAt),
    thresholds,
    limitation: ACTIVE_NOT_LIVENESS_LIMITATION,
    ariaLabel: formatted.ariaLabel,
  };
}

function normalizeOverride(raw) {
  if (!isPlainObject(raw)) {
    return null;
  }
  const from = cleanNullableText(raw.from, 160);
  const to = cleanNullableText(raw.to, 160);
  const reason = cleanNullableText(raw.reason, 600);
  return {
    from,
    to,
    reason,
    reasonText: reason || "No override reason recorded.",
    label: from && to ? `${from} → ${to}` : "Assignment override",
  };
}

export function normalizeFindingRecord(raw) {
  const source = isPlainObject(raw) ? raw : {};
  return {
    id: cleanText(source.id, "Finding", 120),
    review_id: cleanNullableText(source.review_id, 120),
    severity: cleanText(source.severity, "Unknown", 40),
    category: cleanNullableText(source.category, 120),
    description: cleanText(source.description, "No description provided.", 2000),
    evidence: cleanNullableText(source.evidence, 1200),
    component: cleanNullableText(source.component, 400),
    fix: cleanNullableText(source.fix, 1200),
    acceptance: cleanNullableText(source.acceptance, 1200),
    status: cleanText(source.status, "UNKNOWN", 40),
    resolution: cleanNullableText(source.resolution, 1200),
    resolved_at: normalizeTimestamp(source.resolved_at),
  };
}

export function normalizeReviewRecord(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const findings = Array.isArray(source.findings)
    ? source.findings.map((finding) => normalizeFindingRecord(finding))
    : [];
  const createdAt = normalizeTimestamp(source.created_at);
  return {
    id: cleanText(source.id, "Review", 120),
    phase: cleanNullableText(source.phase, 80),
    reviewer: cleanNullableText(source.reviewer, 160),
    dimension: cleanNullableText(source.dimension, 120),
    verdict: cleanText(source.verdict, "UNKNOWN", 40).toUpperCase(),
    summary: cleanText(source.summary, "", 2000),
    file: cleanNullableText(source.file, 400),
    created_at: createdAt,
    createdLabel: createdAt ? formatUtcTimestamp(createdAt) : "No timestamp",
    plan_version: source.plan_version ?? null,
    wave: cleanNullableText(source.wave, 80),
    wave_generation: source.wave_generation ?? null,
    round: source.round ?? null,
    findings,
    findingCount: findings.length,
  };
}

export function normalizeTestEntry(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const exitCode =
    typeof source.exit_code === "number" && Number.isFinite(source.exit_code)
      ? Math.trunc(source.exit_code)
      : typeof source.exitCode === "number" && Number.isFinite(source.exitCode)
        ? Math.trunc(source.exitCode)
        : null;
  return {
    command: cleanText(source.command, "Command not recorded", 1000),
    exit_code: exitCode,
    exitCode,
    summary: cleanText(source.summary, "", 1000),
    output: cleanText(source.output, "", 4000),
    passed: exitCode === 0,
  };
}

function normalizeNotes(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const listFor = (key) => cleanStringList(source[key], 1000);
  return {
    findings: listFor("findings"),
    risks: listFor("risks"),
    assumptions: listFor("assumptions"),
    dependencies: listFor("dependencies"),
    recommended_next_actions: listFor("recommended_next_actions"),
    recommendedNextActions: listFor("recommended_next_actions"),
  };
}

function normalizeFailure(raw) {
  if (raw === null || raw === undefined) {
    return null;
  }
  if (typeof raw === "string") {
    const text = cleanText(raw, "", 2000);
    return text === "" ? null : text;
  }
  if (isPlainObject(raw)) {
    const parts = [];
    for (const field of ["reason", "message", "summary", "type", "at"]) {
      if (raw[field] !== undefined && raw[field] !== null) {
        const text = cleanText(raw[field], "", 500);
        if (text) {
          parts.push(text);
        }
      }
    }
    return parts.length > 0 ? parts.join(" · ") : "Failure details unavailable.";
  }
  return cleanText(raw, "", 2000) || null;
}

/**
 * Normalize `/tasks/{taskId}` (data or full envelope) into a safe, plain
 * text-only view model for the drawer. Never mutates the input.
 */
export function normalizeTaskDetail(raw, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  let source = {};
  if (
    isPlainObject(raw) &&
    isPlainObject(raw.data) &&
    (raw.ok === true || raw.ok === false || raw.error !== undefined)
  ) {
    source = raw.data;
  } else if (isPlainObject(raw)) {
    source = raw;
  }
  const id = cleanText(source.id, "", 80);
  const agentProfile = cleanNullableText(source.agent_profile, 160);
  const agent = cleanNullableText(source.agent, 160);
  const override = normalizeOverride(source.assignment_override);
  const verification = formatVerificationLevel(source.model_verification);
  const freshness = buildTaskFreshness(source.freshness, opts);
  const tests = Array.isArray(source.tests)
    ? source.tests.map((entry) => normalizeTestEntry(entry))
    : [];
  const relatedReviews = Array.isArray(source.related_reviews)
    ? source.related_reviews.map((review) => normalizeReviewRecord(review))
    : [];
  const relatedFindings = Array.isArray(source.related_findings)
    ? source.related_findings.map((finding) => normalizeFindingRecord(finding))
    : [];
  const notes = normalizeNotes(source.notes);
  const startsAt = normalizeTimestamp(source.started_at);
  const completedAt = normalizeTimestamp(source.completed_at);
  const statusRaw = cleanText(source.status, "UNKNOWN", 40).toUpperCase() || "UNKNOWN";
  const statusLabel = formatStatusLabel(statusRaw);
  const derived = source.derived !== false;
  const authorityNote = cleanText(
    source.authority_note,
    DERIVED_AUTHORITY_LIMITATION,
    1000,
  );
  const limitations = [
    ACTIVE_NOT_LIVENESS_LIMITATION,
    verification.limitation || VERIFIED_LIMITATION,
    authorityNote || DERIVED_AUTHORITY_LIMITATION,
    TASK_DRAWER_READONLY_NOTE,
  ].filter((value, index, list) => value && list.indexOf(value) === index);

  return {
    id,
    taskId: id,
    title: cleanText(source.title, "Untitled task", 2000),
    objective: cleanText(source.objective, "", 2000),
    description: cleanText(source.description, "", 2000),
    expected_output: cleanText(source.expected_output, "", 2000),
    expectedOutput: cleanText(source.expected_output, "", 2000),
    inputs: cleanStringList(source.inputs, 1000),
    acceptance_criteria: cleanStringList(source.acceptance_criteria, 1200),
    acceptanceCriteria: cleanStringList(source.acceptance_criteria, 1200),
    covers: cleanStringList(source.covers, 200),
    owned_paths: cleanStringList(source.owned_paths, 600),
    ownedPaths: cleanStringList(source.owned_paths, 600),
    depends_on: cleanStringList(source.depends_on, 80),
    dependsOn: cleanStringList(source.depends_on, 80),
    dependents: cleanStringList(source.dependents, 80),
    wave: cleanNullableText(source.wave, 80),
    agent_profile: agentProfile,
    agentProfile,
    agent,
    assignment_override: override,
    assignmentOverride: override,
    hasOverride: Boolean(override && agent && agentProfile && agent !== agentProfile),
    model: cleanNullableText(source.model, 240),
    model_lock_version: source.model_lock_version ?? null,
    modelLockVersion: source.model_lock_version ?? null,
    model_verification: cleanNullableText(source.model_verification, 60),
    modelVerification: verification,
    complexity: cleanNullableText(source.complexity, 60),
    risk: cleanNullableText(source.risk, 60),
    testing_required: toBoolean(source.testing_required),
    testingRequired: toBoolean(source.testing_required),
    review_required: toBoolean(source.review_required),
    reviewRequired: toBoolean(source.review_required),
    status: statusRaw,
    statusLabel,
    freshness,
    attempts: toNonNegativeInteger(source.attempts),
    started_at: startsAt,
    startedLabel: startsAt ? formatUtcTimestamp(startsAt) : "No start timestamp",
    completed_at: completedAt,
    completedLabel: completedAt ? formatUtcTimestamp(completedAt) : "Not completed",
    files_changed: cleanStringList(source.files_changed, 600),
    filesChanged: cleanStringList(source.files_changed, 600),
    deliverables: cleanStringList(source.deliverables, 600),
    tests,
    testCount: tests.length,
    failure: normalizeFailure(source.failure),
    summary: cleanText(source.summary, "", 2000),
    notes,
    related_reviews: relatedReviews,
    relatedReviews,
    related_findings: relatedFindings,
    relatedFindings,
    relatedReviewCount: relatedReviews.length,
    relatedFindingCount: relatedFindings.length,
    derived,
    authorityNote,
    authority_note: authorityNote,
    limitations,
    readOnly: true,
    mutationControls: [],
  };
}

export const buildTaskDetailViewModel = normalizeTaskDetail;

export function buildTaskDrawerSemantics(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const rawPrefix =
    typeof opts.idPrefix === "string" && opts.idPrefix.trim() ? opts.idPrefix.trim() : "task-drawer";
  const idPrefix = cleanAttrText(rawPrefix, "task-drawer", 120);
  const titleId =
    typeof opts.titleId === "string" && opts.titleId
      ? cleanAttrText(opts.titleId, `${idPrefix}-title`, 160)
      : typeof opts.labelledBy === "string" && opts.labelledBy
        ? cleanAttrText(opts.labelledBy, `${idPrefix}-title`, 160)
        : `${idPrefix}-title`;
  const descriptionId =
    typeof opts.descriptionId === "string" && opts.descriptionId
      ? cleanAttrText(opts.descriptionId, `${idPrefix}-description`, 160)
      : typeof opts.describedBy === "string" && opts.describedBy
        ? cleanAttrText(opts.describedBy, `${idPrefix}-description`, 160)
        : `${idPrefix}-description`;
  const attrs = {
    role: TASK_DRAWER_ROLE,
    "aria-modal": "true",
    "aria-labelledby": titleId,
    "aria-describedby": descriptionId,
    tabindex: "-1",
  };
  return {
    role: TASK_DRAWER_ROLE,
    ariaModal: true,
    "aria-modal": "true",
    titleId,
    descriptionId,
    labelledby: titleId,
    describedby: descriptionId,
    "aria-labelledby": titleId,
    "aria-describedby": descriptionId,
    tabindex: "-1",
    attrs,
  };
}

export const getDrawerAriaAttributes = buildTaskDrawerSemantics;

// --------------------------------------------------------------------------- pure state

export function createTaskDrawerState(initial = {}) {
  const src = isPlainObject(initial) ? initial : {};
  const open = Boolean(src.open);
  const status = open
    ? typeof src.status === "string" && Object.values(TASK_DRAWER_STATES).includes(src.status)
      ? src.status
      : TASK_DRAWER_STATES.READY
    : TASK_DRAWER_STATES.CLOSED;
  return {
    version: TASK_DRAWER_VERSION,
    open,
    status,
    taskId: typeof src.taskId === "string" ? src.taskId : null,
    requestedTaskId: typeof src.requestedTaskId === "string" ? src.requestedTaskId : null,
    originTaskId: typeof src.originTaskId === "string" ? src.originTaskId : null,
    originFocusKey: typeof src.originFocusKey === "string" ? src.originFocusKey : null,
    detail: src.detail === undefined ? null : src.detail,
    error: src.error === undefined ? null : src.error,
    requestToken: toNonNegativeInteger(src.requestToken),
    backgroundInert: Boolean(src.backgroundInert),
    restoredFocus: Boolean(src.restoredFocus),
    lastAction: typeof src.lastAction === "string" ? src.lastAction : null,
  };
}

export const createDrawerState = createTaskDrawerState;

export function reduceTaskDrawerState(state, action) {
  const prev = isPlainObject(state) ? state : createTaskDrawerState();
  const act = isPlainObject(action) ? action : {};
  const type = typeof act.type === "string" ? act.type.toLowerCase() : "";
  const token =
    act.requestToken !== undefined && Number.isFinite(Number(act.requestToken))
      ? Math.max(0, Math.floor(Number(act.requestToken)))
      : prev.requestToken;

  if (type === "open" || type === "show") {
    const taskId = typeof act.taskId === "string" ? act.taskId : null;
    return {
      ...prev,
      open: true,
      status: TASK_DRAWER_STATES.LOADING,
      taskId,
      requestedTaskId: taskId,
      originTaskId:
        act.originTaskId !== undefined
          ? typeof act.originTaskId === "string"
            ? act.originTaskId
            : null
          : prev.originTaskId,
      originFocusKey:
        act.originFocusKey !== undefined
          ? typeof act.originFocusKey === "string"
            ? act.originFocusKey
            : null
          : prev.originFocusKey,
      detail: null,
      error: null,
      requestToken: act.requestToken !== undefined ? token : prev.requestToken,
      restoredFocus: false,
      lastAction: "open",
    };
  }
  if (type === "loading") {
    return {
      ...prev,
      open: true,
      status: TASK_DRAWER_STATES.LOADING,
      taskId: typeof act.taskId === "string" ? act.taskId : prev.taskId,
      requestedTaskId: typeof act.taskId === "string" ? act.taskId : prev.requestedTaskId,
      detail: null,
      error: null,
      requestToken: token,
      lastAction: "loading",
    };
  }
  if (type === "loaded" || type === "ready") {
    if (!prev.open) {
      return prev;
    }
    if (act.requestToken !== undefined && act.requestToken !== prev.requestToken) {
      return prev;
    }
    const detail = isPlainObject(act.detail) ? act.detail : null;
    const detailId = detail && typeof detail.id === "string" ? detail.id : null;
    if (prev.requestedTaskId && detailId && detailId !== prev.requestedTaskId) {
      return {
        ...prev,
        status: TASK_DRAWER_STATES.STALE_TASK,
        detail: null,
        error:
          act.error ||
          classifyTaskError(
            { code: "stale_task", message: "Task detail response did not match the selected task id." },
            { requestedTaskId: prev.requestedTaskId, selectedTaskId: prev.requestedTaskId, detailId },
          ),
        lastAction: "loaded",
      };
    }
    return {
      ...prev,
      status: TASK_DRAWER_STATES.READY,
      taskId: detailId || prev.taskId || prev.requestedTaskId,
      detail,
      error: null,
      lastAction: "loaded",
    };
  }
  if (type === "error" || type === "failed") {
    if (!prev.open) {
      return prev;
    }
    if (act.requestToken !== undefined && act.requestToken !== prev.requestToken) {
      return prev;
    }
    const error = isPlainObject(act.error) && act.error.kind
      ? act.error
      : classifyTaskError(act.error !== undefined ? act.error : { code: "error" }, {
          taskId: prev.taskId || prev.requestedTaskId,
          requestedTaskId: prev.requestedTaskId || prev.taskId,
          selectedTaskId: prev.taskId || prev.requestedTaskId,
          detailId: act.detailId,
          stale: act.stale === true,
          invalidTaskId: act.invalidTaskId === true,
          retryUnknown: act.retryUnknown === true,
          retryStale: act.retryStale === true,
        });
    const status =
      error.kind === "unknown_task"
        ? TASK_DRAWER_STATES.UNKNOWN_TASK
        : error.kind === "stale_task"
          ? TASK_DRAWER_STATES.STALE_TASK
          : TASK_DRAWER_STATES.ERROR;
    return {
      ...prev,
      status,
      detail: null,
      error,
      taskId: error.taskId || prev.taskId || prev.requestedTaskId,
      lastAction: "error",
    };
  }
  if (type === "close" || type === "closed") {
    return {
      ...prev,
      open: false,
      status: TASK_DRAWER_STATES.CLOSED,
      taskId: null,
      requestedTaskId: null,
      detail: null,
      error: null,
      backgroundInert: false,
      lastAction: "close",
    };
  }
  if (type === "background") {
    return { ...prev, backgroundInert: Boolean(act.inert), lastAction: "background" };
  }
  if (type === "focus-restored") {
    return { ...prev, restoredFocus: Boolean(act.restored), lastAction: "focus-restored" };
  }
  if (type === "retry") {
    if (!prev.open) {
      return prev;
    }
    return {
      ...prev,
      status: TASK_DRAWER_STATES.LOADING,
      detail: null,
      error: null,
      requestToken: token,
      lastAction: "retry",
    };
  }
  return prev;
}

export const reduceDrawerState = reduceTaskDrawerState;

// --------------------------------------------------------------------------- focus + inert

function isFakeInertOrHidden(node) {
  if (!node || typeof node !== "object") {
    return false;
  }
  if (node.hidden === true) {
    return true;
  }
  if (typeof node.getAttribute === "function") {
    if (node.getAttribute("hidden") !== null) {
      return true;
    }
    if (node.getAttribute("aria-hidden") === "true") {
      return true;
    }
    if (node.hasAttribute && node.hasAttribute("inert")) {
      return true;
    }
    if (node.getAttribute("inert") !== null) {
      return true;
    }
  }
  if (node.inert === true) {
    return true;
  }
  return false;
}

function isNativeFocusableTag(tagName) {
  return ["a", "area", "button", "input", "select", "textarea", "summary"].includes(tagName);
}

function isFocusableCandidate(node) {
  if (!node || node.nodeType !== 1) {
    return false;
  }
  const tag = String(node.tagName || "").toLowerCase();
  if (tag === "input" && node.getAttribute && String(node.getAttribute("type") || "").toLowerCase() === "hidden") {
    return false;
  }
  let focusable = false;
  if (tag === "a" || tag === "area") {
    focusable = Boolean(node.getAttribute && node.getAttribute("href") !== null);
  } else if (tag === "button" || tag === "input" || tag === "select" || tag === "textarea" || tag === "summary" || tag === "details") {
    focusable = tag !== "details";
  } else if (
    typeof node.getAttribute === "function" &&
    node.getAttribute("contenteditable") === "true"
  ) {
    focusable = true;
  }
  const tabIndexAttr = typeof node.getAttribute === "function" ? node.getAttribute("tabindex") : null;
  if (tabIndexAttr !== null) {
    const parsed = Number.parseInt(tabIndexAttr, 10);
    if (Number.isFinite(parsed)) {
      focusable = parsed >= 0;
    }
  }
  if (!focusable) {
    return false;
  }
  if (node.disabled === true) {
    return false;
  }
  if (typeof node.getAttribute === "function") {
    if (node.getAttribute("disabled") !== null) {
      return false;
    }
    if (node.getAttribute("aria-disabled") === "true" && isNativeFocusableTag(tag)) {
      // aria-disabled alone does not remove native focusability; leave enabled.
    }
    if (node.getAttribute("tabindex") === "-1") {
      return false;
    }
  }
  return true;
}

function walkElementTree(root, visit, ancestry = []) {
  if (!root) {
    return;
  }
  if (root.nodeType === 1) {
    visit(root, ancestry);
  }
  for (const child of getChildNodes(root)) {
    if (!child) {
      continue;
    }
    if (child.nodeType === 1) {
      const nextAncestry = root.nodeType === 1 ? [...ancestry, root] : ancestry;
      walkElementTree(child, visit, nextAncestry);
    } else if (child.nodeType === 11 || child.nodeType === 9) {
      // Document fragments/documents may contain elements; text/comment nodes
      // have no element children and are skipped safely.
      walkElementTree(child, visit, ancestry);
    }
  }
}

/**
 * Ordered focusable elements inside a container (including fake DOMs without
 * selector support). Excludes hidden/aria-hidden/inert/disabled/tabindex=-1.
 */
export function getDrawerFocusableElements(container) {
  const found = [];
  if (!container) {
    return found;
  }
  walkElementTree(container, (node, ancestry) => {
    if (node === container) {
      return;
    }
    if (isFakeInertOrHidden(node)) {
      return;
    }
    if (ancestry.some((ancestor) => ancestor !== container && isFakeInertOrHidden(ancestor))) {
      return;
    }
    if (isFocusableCandidate(node)) {
      found.push(node);
    }
  });
  return found;
}

export const getFocusableElements = getDrawerFocusableElements;

export function findDrawerElement(root, predicate) {
  let result = null;
  if (!root || typeof predicate !== "function") {
    return null;
  }
  walkElementTree(root, (node) => {
    if (!result && predicate(node)) {
      result = node;
    }
  });
  return result;
}

export function moveFocusIntoDrawer(drawer, options = {}) {
  if (!drawer) {
    return null;
  }
  const opts = isPlainObject(options) ? options : {};
  const doc = opts.doc || drawer.ownerDocument || null;
  const preferred = opts.preferredElement || null;
  if (preferred && typeof preferred.focus === "function" && !isFakeInertOrHidden(preferred)) {
    if (domCore.focusElement(preferred)) {
      return preferred;
    }
  }
  const initial = findDrawerElement(
    drawer,
    (node) => typeof node.getAttribute === "function" && node.getAttribute("data-drawer-initial-focus") === "true",
  );
  if (initial && domCore.focusElement(initial)) {
    return initial;
  }
  const close = findDrawerElement(
    drawer,
    (node) =>
      typeof node.getAttribute === "function" &&
      (node.getAttribute("data-role") === "drawer-close" ||
        node.getAttribute("data-role") === "drawer-retry"),
  );
  if (close && domCore.focusElement(close)) {
    return close;
  }
  const focusable = getDrawerFocusableElements(drawer);
  if (focusable.length > 0 && domCore.focusElement(focusable[0])) {
    return focusable[0];
  }
  if (typeof drawer.focus === "function" && domCore.focusElement(drawer, { preventScroll: false })) {
    return drawer;
  }
  if (doc && typeof drawer.focus !== "function") {
    return null;
  }
  return null;
}

export function focusFirstInDrawer(drawer, options = {}) {
  return Boolean(moveFocusIntoDrawer(drawer, options));
}

export function focusDrawerOrigin(origin, doc) {
  if (origin && typeof origin.focus === "function") {
    return domCore.focusElement(origin);
  }
  if (doc && typeof doc.querySelector === "function") {
    try {
      const fallback = doc.querySelector("main, [role='main'], body");
      if (fallback) {
        return domCore.focusElement(fallback);
      }
    } catch {
      return false;
    }
  }
  return false;
}

export function isFocusContainedInDrawer(drawer, doc) {
  if (!drawer) {
    return false;
  }
  const documentRef = doc || drawer.ownerDocument || null;
  const active = domCore.getActiveElement(documentRef);
  if (!active) {
    return false;
  }
  if (active === drawer) {
    return true;
  }
  if (typeof drawer.contains === "function") {
    try {
      return drawer.contains(active);
    } catch {
      return false;
    }
  }
  let node = active;
  let guard = 0;
  while (node && guard < 64) {
    guard += 1;
    if (node === drawer) {
      return true;
    }
    node = node.parentNode || null;
  }
  return false;
}

export const containsDrawerFocus = isFocusContainedInDrawer;

function eventPrevent(event, stop = false) {
  if (!event || typeof event !== "object") {
    return;
  }
  if (typeof event.preventDefault === "function") {
    try {
      event.preventDefault();
    } catch {
      // best effort on restricted event objects
    }
  }
  if (stop && typeof event.stopPropagation === "function") {
    try {
      event.stopPropagation();
    } catch {
      // best effort
    }
  }
}

export function trapFocusKeydown(event, drawer, options = {}) {
  if (!event || !drawer || event.key !== "Tab") {
    return { handled: false, wrapped: false, action: "none", focusTarget: null, element: null };
  }
  const opts = isPlainObject(options) ? options : {};
  const doc = opts.doc || drawer.ownerDocument || null;
  const focusables = getDrawerFocusableElements(drawer);
  if (focusables.length === 0) {
    eventPrevent(event);
    if (opts.focus !== false) {
      domCore.focusElement(drawer);
    }
    return { handled: true, wrapped: true, action: "focus-trap", focusTarget: drawer, element: drawer };
  }
  const active = domCore.getActiveElement(doc);
  const index = focusables.indexOf(active);
  const shift = Boolean(event.shiftKey);
  let target = null;
  let wrapped = false;
  if (index === -1) {
    target = shift ? focusables[focusables.length - 1] : focusables[0];
    wrapped = true;
  } else if (shift && index === 0) {
    target = focusables[focusables.length - 1];
    wrapped = true;
  } else if (!shift && index === focusables.length - 1) {
    target = focusables[0];
    wrapped = true;
  }
  if (target) {
    eventPrevent(event);
    if (opts.focus !== false) {
      domCore.focusElement(target);
    }
    return { handled: true, wrapped, action: "focus-trap", focusTarget: target, element: target };
  }
  return { handled: false, wrapped: false, action: "tab", focusTarget: null, element: null };
}

export const trapDrawerFocus = trapFocusKeydown;

export function handleDrawerKeydown(event, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  if (!event || typeof event !== "object") {
    return { handled: false, action: "none" };
  }
  const key = typeof event.key === "string" ? event.key : "";
  if (key === "Escape" || key === "Esc") {
    eventPrevent(event, true);
    let closeResult = null;
    if (typeof opts.onEscape === "function") {
      closeResult = opts.onEscape(event);
    } else if (typeof opts.close === "function") {
      closeResult = opts.close(event);
    }
    return {
      handled: true,
      action: "escape",
      closed: true,
      closeResult,
      preventDefault: true,
    };
  }
  if (key === "Tab" && opts.drawer) {
    const trap = trapFocusKeydown(event, opts.drawer, {
      doc: opts.doc,
      focus: opts.focusTrap !== false,
    });
    return {
      ...trap,
      action: trap.handled ? "focus-trap" : "tab",
      closed: false,
      preventDefault: trap.handled,
    };
  }
  return { handled: false, action: "none", closed: false, preventDefault: false };
}

export const handleFocusTrapKeydown = handleDrawerKeydown;

/**
 * Collect background elements (siblings along the drawer's ancestor path)
 * that should become inert/aria-hidden while the modal drawer is open.
 */
export function collectBackgroundElements(drawer, options = {}) {
  if (!drawer) {
    return [];
  }
  const opts = isPlainObject(options) ? options : {};
  const explicit = opts.backgroundElements;
  const out = [];
  const seen = new Set();
  const add = (element) => {
    if (!element || element === drawer) {
      return;
    }
    if (typeof drawer.contains === "function") {
      try {
        if (drawer.contains(element)) {
          return;
        }
      } catch {
        // ignore
      }
    }
    if (!seen.has(element)) {
      seen.add(element);
      out.push(element);
    }
  };
  if (explicit) {
    for (const item of getChildNodes({ childNodes: explicit })) {
      add(item);
    }
    return out;
  }
  let current = drawer;
  let guard = 0;
  while (current && current.parentNode && guard < 64) {
    guard += 1;
    const parent = current.parentNode;
    for (const sibling of getChildNodes(parent)) {
      if (sibling !== current && sibling && sibling.nodeType === 1) {
        add(sibling);
      }
    }
    current = parent;
    if (current === current.ownerDocument?.body || current === current.ownerDocument?.documentElement) {
      // Continue one more level only if the body has siblings (html children).
      if (current.parentNode && current.parentNode.nodeType === 1) {
        continue;
      }
      break;
    }
  }
  return out;
}

export function applyDrawerBackgroundInert(drawer, options = {}) {
  const elements = collectBackgroundElements(drawer, options);
  const snapshot = [];
  for (const element of elements) {
    const hadInertProperty = typeof element === "object" && "inert" in element;
    const priorInertProperty = hadInertProperty ? Boolean(element.inert) : null;
    const priorInertAttr =
      typeof element.getAttribute === "function" ? element.getAttribute("inert") : null;
    const priorAriaHidden =
      typeof element.getAttribute === "function" ? element.getAttribute("aria-hidden") : null;
    snapshot.push({
      element,
      hadInertProperty,
      priorInertProperty,
      priorInertAttr,
      priorAriaHidden,
    });
    domCore.setInert(element, true);
    if (typeof element.setAttribute === "function") {
      try {
        domCore.setAttributeSafe(element, "inert", "true");
        domCore.setAttributeSafe(element, "aria-hidden", "true");
      } catch {
        // best effort for restricted fake elements
      }
    }
  }
  const handle = {
    applied: true,
    count: snapshot.length,
    elements,
    snapshot,
    restore() {
      return restoreDrawerBackgroundInert(snapshot);
    },
  };
  return handle;
}

export const setBackgroundInert = applyDrawerBackgroundInert;

export function restoreDrawerBackgroundInert(snapshotOrHandle) {
  const snapshot = Array.isArray(snapshotOrHandle)
    ? snapshotOrHandle
    : snapshotOrHandle && Array.isArray(snapshotOrHandle.snapshot)
      ? snapshotOrHandle.snapshot
      : [];
  let restored = 0;
  for (const item of snapshot) {
    const element = item && item.element;
    if (!element) {
      continue;
    }
    if (item.hadInertProperty) {
      try {
        element.inert = Boolean(item.priorInertProperty);
      } catch {
        // ignore
      }
    }
    if (typeof element.removeAttribute === "function") {
      if (item.priorInertAttr === null) {
        try {
          element.removeAttribute("inert");
        } catch {
          // ignore
        }
      } else if (typeof element.setAttribute === "function") {
        element.setAttribute("inert", item.priorInertAttr);
      }
      if (item.priorAriaHidden === null) {
        try {
          element.removeAttribute("aria-hidden");
        } catch {
          // ignore
        }
      } else if (typeof element.setAttribute === "function") {
        element.setAttribute("aria-hidden", item.priorAriaHidden);
      }
    }
    restored += 1;
  }
  return restored;
}

export const restoreBackgroundInert = restoreDrawerBackgroundInert;

// --------------------------------------------------------------------------- DOM rendering

function setHiddenAttribute(element, hidden) {
  if (!element) {
    return element;
  }
  const value = Boolean(hidden);
  if ("hidden" in element) {
    try {
      element.hidden = value;
    } catch {
      // fall through
    }
  }
  if (value) {
    if (typeof element.setAttribute === "function") {
      element.setAttribute("hidden", "");
    }
  } else if (typeof element.removeAttribute === "function") {
    element.removeAttribute("hidden");
  }
  return element;
}

function setAttr(element, name, value) {
  if (!element || typeof element.setAttribute !== "function") {
    return element;
  }
  try {
    domCore.setAttributeSafe(element, name, value);
  } catch {
    // best effort
  }
  return element;
}

function element(doc, tag, options = {}) {
  return domCore.createElement(tag, options, doc);
}

export function renderDrawerText(doc, tag, text, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const documentRef = doc || null;
  const safe = opts.raw === true ? asString(text) : cleanText(text, opts.fallback || "", opts.maxLength || 2000);
  return element(documentRef, tag, {
    className: opts.className,
    attrs: opts.attrs,
    text: safe,
  });
}

export function renderDrawerSection(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const key = typeof opts.key === "string" && opts.key ? opts.key : "section";
  const section = element(doc, "section", {
    className: `wf-drawer-section wf-drawer-section-${key}`,
    attrs: { "data-role": `drawer-section-${key}`, "data-section": key },
  });
  if (opts.title) {
    section.appendChild(
      element(doc, "h3", {
        className: "wf-drawer-section-title",
        text: cleanText(opts.title, "", 160),
      }),
    );
  }
  const children = Array.isArray(opts.children) ? opts.children : opts.children ? [opts.children] : [];
  domCore.appendChildren(section, children, doc);
  return section;
}

export function renderDefinitionList(doc, entries) {
  const list = element(doc, "dl", { className: "wf-drawer-dl" });
  const items = Array.isArray(entries) ? entries : [];
  for (const entry of items) {
    if (!entry || typeof entry !== "object") {
      continue;
    }
    const label = cleanText(entry.label, "", 120);
    const rawValue = entry.value;
    const valueText =
      rawValue === null || rawValue === undefined || rawValue === ""
        ? entry.empty || "—"
        : cleanText(rawValue, entry.empty || "—", entry.maxLength || 2000);
    const dt = element(doc, "dt", { className: "wf-drawer-dt", text: label });
    const dd = element(doc, "dd", {
      className: "wf-drawer-dd",
      attrs: entry.key ? { "data-field": String(entry.key) } : undefined,
      text: valueText,
    });
    list.appendChild(dt);
    list.appendChild(dd);
  }
  return list;
}

export function renderDrawerStringList(doc, items, options = {}) {
  const list = cleanStringList(items, 1200);
  const emptyText = typeof options.emptyText === "string" ? options.emptyText : "None recorded.";
  if (list.length === 0) {
    return element(doc, "p", {
      className: "wf-drawer-empty",
      attrs: { "data-role": "drawer-empty" },
      text: emptyText,
    });
  }
  const ul = element(doc, "ul", { className: "wf-drawer-list" });
  for (const item of list) {
    ul.appendChild(element(doc, "li", { text: item }));
  }
  return ul;
}

export function renderTaskFreshnessBlock(doc, freshness, options = {}) {
  const formatted = freshness && freshness.state
    ? freshness
    : buildTaskFreshness(freshness, options);
  const container = element(doc, "div", {
    className: `freshness-surface wf-drawer-freshness tone-${formatted.tone}`,
    attrs: {
      "data-role": "drawer-freshness",
      "data-freshness-state": formatted.state,
      "data-tone": formatted.tone,
    },
  });
  const badge = element(doc, "span", {
    className: `status-badge tone-${formatted.tone}`,
    attrs: {
      "data-status": formatted.state,
      "data-tone": formatted.tone,
      role: "img",
      "aria-label": formatted.ariaLabel || `Freshness ${formatted.state}`,
    },
  });
  const icon = element(doc, "span", {
    className: "status-icon",
    attrs: { "aria-hidden": "true" },
    text: formatted.icon,
  });
  const label = element(doc, "span", {
    className: "status-label",
    text: formatted.label,
  });
  domCore.appendChildren(badge, [icon, " ", label], doc);
  const reason = element(doc, "p", {
    className: "freshness-reason",
    attrs: { "data-role": "drawer-freshness-reason" },
    text: `Reason: ${formatted.reasonText}${formatted.reason ? ` (${formatted.reason})` : ""}`,
  });
  const evidence = element(doc, "p", {
    className: "freshness-evidence",
    attrs: { "data-role": "drawer-freshness-evidence" },
    text: formatted.evidenceLabel,
  });
  const limitation = element(doc, "p", {
    className: "freshness-limitation",
    attrs: { "data-role": "drawer-freshness-limitation" },
    text: ACTIVE_NOT_LIVENESS_LIMITATION,
  });
  domCore.appendChildren(container, [badge, reason, evidence, limitation], doc);
  return container;
}

export function renderTaskDrawerShell(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const idPrefix =
    typeof opts.idPrefix === "string" && opts.idPrefix.trim()
      ? cleanAttrText(opts.idPrefix.trim(), "task-drawer", 120)
      : `task-drawer-${++drawerInstanceCounter}`;
  const semantics = buildTaskDrawerSemantics({ ...opts, idPrefix });
  const root = element(doc, "section", {
    className: "wf-drawer wf-drawer-dialog",
    attrs: {
      ...semantics.attrs,
      id: cleanAttrText(opts.id || `${idPrefix}-dialog`, `${idPrefix}-dialog`, 200),
      "data-role": "task-drawer",
      "data-drawer-open": "false",
      "data-drawer-state": TASK_DRAWER_STATES.CLOSED,
      "aria-describedby": semantics.descriptionId,
    },
  });
  const header = element(doc, "header", {
    className: "wf-drawer-header",
    attrs: { "data-role": "drawer-header" },
  });
  const title = element(doc, "h2", {
    className: "wf-drawer-title",
    attrs: { id: semantics.titleId, "data-role": "drawer-title" },
    text: opts.title || TASK_DRAWER_TITLE,
  });
  const closeButton = element(doc, "button", {
    className: "wf-drawer-close",
    attrs: {
      type: "button",
      "aria-label": TASK_DRAWER_CLOSE_LABEL,
      title: TASK_DRAWER_CLOSE_LABEL,
      "data-role": "drawer-close",
      "data-drawer-initial-focus": "true",
    },
    text: "Close",
    on: {
      click(event) {
        eventPrevent(event);
        if (typeof opts.onClose === "function") {
          opts.onClose(event);
        }
      },
    },
  });
  domCore.appendChildren(header, [title, closeButton], doc);
  const description = element(doc, "p", {
    className: "wf-drawer-description",
    attrs: { id: semantics.descriptionId, "data-role": "drawer-description" },
    text: opts.description || TASK_DRAWER_DESCRIPTION,
  });
  const body = element(doc, "div", {
    className: "wf-drawer-body",
    attrs: { "data-role": "drawer-body" },
  });
  domCore.appendChildren(root, [header, description, body], doc);
  setHiddenAttribute(root, opts.open === true ? false : opts.hidden === false ? false : true);
  return {
    root,
    drawer: root,
    header,
    title,
    description,
    closeButton,
    body,
    titleId: semantics.titleId,
    descriptionId: semantics.descriptionId,
    semantics,
    idPrefix,
  };
}

export function renderTaskDrawerLoading(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const taskId = cleanText(opts.taskId, "", 80);
  const container = element(doc, "div", {
    className: "wf-drawer-loading",
    attrs: {
      "data-role": "drawer-loading",
      "data-drawer-state": TASK_DRAWER_STATES.LOADING,
      role: "status",
      "aria-live": "polite",
      "aria-atomic": "true",
    },
  });
  const text = taskId
    ? `Loading task ${taskId}...`
    : "Loading task details...";
  container.appendChild(element(doc, "p", { className: "wf-drawer-loading-text", text }));
  return container;
}

export function renderTaskDrawerError(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const rawError = opts.error && opts.error.kind ? opts.error : classifyTaskError(opts.error, {
    taskId: opts.taskId,
    requestedTaskId: opts.requestedTaskId || opts.taskId,
    selectedTaskId: opts.selectedTaskId || opts.taskId || opts.requestedTaskId,
    invalidTaskId: opts.invalidTaskId === true,
    stale: opts.stale === true,
    retryUnknown: opts.retryUnknown === true,
    retryStale: opts.retryStale === true,
  });
  const errorKind = cleanAttrText(rawError.kind, "error", 40);
  const errorCode = cleanAttrText(rawError.code, "error", 80);
  const errorState = cleanAttrText(rawError.state || errorKind, "error", 40);
  const container = element(doc, "div", {
    className: `wf-drawer-error wf-drawer-error-${errorKind}`,
    attrs: {
      "data-role": "drawer-error",
      "data-error-kind": errorKind,
      "data-error-code": errorCode,
      "data-preserve-graph": "true",
      "data-drawer-state": errorState,
      role: "alert",
      "aria-live": "assertive",
      "aria-atomic": "true",
      tabindex: "-1",
    },
  });
  const title = element(doc, "h3", {
    className: "wf-drawer-error-title",
    attrs: { "data-role": "drawer-error-title" },
    text: rawError.title,
  });
  const message = element(doc, "p", {
    className: "wf-drawer-error-message",
    attrs: { "data-role": "drawer-error-message" },
    text: rawError.message,
  });
  const children = [title, message];
  if (rawError.detail) {
    children.push(
      element(doc, "p", {
        className: "wf-drawer-error-detail",
        attrs: { "data-role": "drawer-error-detail" },
        text: rawError.detail,
      }),
    );
  }
  children.push(
    element(doc, "p", {
      className: "wf-drawer-error-hint",
      attrs: { "data-role": "drawer-error-hint" },
      text: rawError.recoveryHint,
    }),
  );
  if (rawError.retryable && typeof opts.onRetry === "function") {
    const retry = element(doc, "button", {
      className: "wf-drawer-retry",
      attrs: {
        type: "button",
        "aria-label": TASK_DRAWER_RETRY_LABEL,
        title: TASK_DRAWER_RETRY_LABEL,
        "data-role": "drawer-retry",
      },
      text: "Retry",
      on: {
        click(event) {
          eventPrevent(event);
          opts.onRetry(opts.taskId || rawError.taskId || null, event);
        },
      },
    });
    children.push(retry);
  }
  children.push(
    element(doc, "p", {
      className: "wf-drawer-error-graph-note",
      attrs: { "data-role": "drawer-error-graph-note" },
      text: "The workflow graph remains available; closing this panel returns focus to the originating task node.",
    }),
  );
  domCore.appendChildren(container, children, doc);
  return container;
}

function createDependencyList(doc, detail, relation, ids, options) {
  const list = element(doc, "div", {
    className: "wf-drawer-dependency-list",
    attrs: {
      "data-role": `drawer-${relation}`,
      "data-relation": relation,
      role: "list",
    },
  });
  if (!ids || ids.length === 0) {
    list.appendChild(
      element(doc, "p", {
        className: "wf-drawer-empty",
        text: relation === "depends_on" ? "No dependencies recorded." : "No dependents recorded.",
      }),
    );
    return list;
  }
  const callback =
    typeof options.onDependencyNavigate === "function"
      ? options.onDependencyNavigate
      : typeof options.onNavigateTask === "function"
        ? options.onNavigateTask
        : null;
  for (const rawId of ids) {
    const taskId = cleanText(rawId, "", 80);
    if (!taskId) {
      continue;
    }
    const item = element(doc, "span", {
      className: "wf-drawer-dependency-item",
      attrs: { role: "listitem" },
    });
    if (isValidTaskId(taskId)) {
      const button = element(doc, "button", {
        className: "wf-drawer-dependency-link",
        attrs: {
          type: "button",
          "data-role": "dependency-link",
          "data-task-id": taskId,
          "data-relation": relation,
          "aria-label": `Open task ${taskId}`,
          title: `Open task ${taskId}`,
        },
        text: taskId,
        on: {
          click(event) {
            eventPrevent(event);
            if (callback) {
              callback(taskId, {
                relation,
                sourceTaskId: detail.id,
                event,
              });
            }
          },
        },
      });
      item.appendChild(button);
    } else {
      item.appendChild(element(doc, "span", { className: "wf-drawer-dependency-invalid", text: taskId }));
    }
    list.appendChild(item);
  }
  return list;
}

function renderReviewCard(doc, review) {
  const safeReviewId = cleanAttrText(review.id, "Review", 120);
  const card = element(doc, "article", {
    className: "wf-drawer-review",
    attrs: {
      "data-role": "drawer-review",
      "data-review-id": safeReviewId,
    },
  });
  const heading = element(doc, "h4", {
    className: "wf-drawer-review-title",
    text: `${review.id} · ${review.dimension || "review"} · ${review.verdict}`,
  });
  const meta = element(doc, "p", {
    className: "wf-drawer-review-meta",
    text: `Reviewer: ${review.reviewer || "Unassigned"} · Phase: ${review.phase || "Unknown"} · ${review.createdLabel}`,
  });
  const children = [heading, meta];
  if (review.summary) {
    children.push(
      element(doc, "p", {
        className: "wf-drawer-review-summary",
        text: review.summary,
      }),
    );
  }
  if (review.findings.length > 0) {
    const list = element(doc, "ul", {
      className: "wf-drawer-finding-list",
      attrs: { "data-role": "drawer-review-findings" },
    });
    for (const finding of review.findings) {
      const li = element(doc, "li", { className: "wf-drawer-finding" });
      li.appendChild(
        element(doc, "p", {
          className: "wf-drawer-finding-title",
          text: `${finding.id} · ${finding.severity} · ${finding.status}`,
        }),
      );
      li.appendChild(
        element(doc, "p", {
          className: "wf-drawer-finding-description",
          text: finding.description,
        }),
      );
      const extra = [];
      if (finding.category) extra.push(`Category: ${finding.category}`);
      if (finding.component) extra.push(`Component: ${finding.component}`);
      if (finding.evidence) extra.push(`Evidence: ${finding.evidence}`);
      if (finding.fix) extra.push(`Fix: ${finding.fix}`);
      if (finding.acceptance) extra.push(`Acceptance: ${finding.acceptance}`);
      if (extra.length > 0) {
        li.appendChild(
          element(doc, "p", {
            className: "wf-drawer-finding-meta",
            text: extra.join(" · "),
          }),
        );
      }
      list.appendChild(li);
    }
    children.push(list);
  }
  domCore.appendChildren(card, children, doc);
  return card;
}

function renderTestItem(doc, testEntry) {
  const li = element(doc, "li", {
    className: "wf-drawer-test",
    attrs: { "data-role": "drawer-test" },
  });
  const exit =
    testEntry.exit_code === null ? "Exit code not recorded" : `Exit code ${testEntry.exit_code}`;
  li.appendChild(
    element(doc, "p", {
      className: "wf-drawer-test-command",
      text: `${testEntry.command} (${exit})`,
    }),
  );
  if (testEntry.summary) {
    li.appendChild(
      element(doc, "p", {
        className: "wf-drawer-test-summary",
        text: `Summary: ${testEntry.summary}`,
      }),
    );
  }
  if (testEntry.output) {
    li.appendChild(
      element(doc, "pre", {
        className: "wf-drawer-test-output",
        attrs: { "data-role": "drawer-test-output" },
        text: testEntry.output,
      }),
    );
  }
  return li;
}

export function renderTaskDetailContent(doc, detailOrRaw, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const detail = detailOrRaw && detailOrRaw.freshness && detailOrRaw.mutationControls
    ? detailOrRaw
    : normalizeTaskDetail(detailOrRaw, opts);
  const safeDetailId = cleanAttrText(detail.id, "", 80);
  const root = element(doc, "div", {
    className: "wf-drawer-detail",
    attrs: {
      "data-role": "drawer-detail",
      "data-task-id": safeDetailId,
      "data-derived": detail.derived ? "true" : "false",
    },
  });

  const summarySection = renderDrawerSection(doc, {
    key: "summary",
    title: "Summary",
    children: [
      element(doc, "p", {
        className: "wf-drawer-summary-title",
        attrs: { "data-role": "drawer-task-title" },
        text: detail.title,
      }),
      renderDefinitionList(doc, [
        { key: "id", label: "Task id", value: detail.id },
        { key: "status", label: "Status", value: detail.statusLabel },
        { key: "wave", label: "Wave", value: detail.wave, empty: "Unassigned wave" },
        { key: "objective", label: "Objective", value: detail.objective },
        { key: "description", label: "Description", value: detail.description },
        { key: "expected_output", label: "Expected output", value: detail.expected_output },
        { key: "summary", label: "Result summary", value: detail.summary },
      ]),
    ],
  });
  root.appendChild(summarySection);

  root.appendChild(
    renderDrawerSection(doc, {
      key: "freshness",
      title: "Freshness",
      children: [renderTaskFreshnessBlock(doc, detail.freshness, opts)],
    }),
  );

  root.appendChild(
    renderDrawerSection(doc, {
      key: "criteria",
      title: "Scope, inputs and acceptance criteria",
      children: [
        renderDefinitionList(doc, [
          { key: "covers", label: "Covers", value: detail.covers.join(", "), empty: "None recorded" },
        ]),
        element(doc, "h4", { className: "wf-drawer-subheading", text: "Inputs" }),
        renderDrawerStringList(doc, detail.inputs, { emptyText: "No inputs recorded." }),
        element(doc, "h4", { className: "wf-drawer-subheading", text: "Acceptance criteria" }),
        renderDrawerStringList(doc, detail.acceptance_criteria, {
          emptyText: "No acceptance criteria recorded.",
        }),
      ],
    }),
  );

  const overrideText = detail.assignmentOverride
    ? `${detail.assignmentOverride.label} — ${detail.assignmentOverride.reasonText}`
    : "No assignment override.";
  root.appendChild(
    renderDrawerSection(doc, {
      key: "assignment",
      title: "Assignment and model lock",
      children: [
        renderDefinitionList(doc, [
          { key: "agent_profile", label: "Agent profile", value: detail.agent_profile, empty: "Unassigned profile" },
          { key: "agent", label: "Assigned agent", value: detail.agent, empty: "Unassigned agent" },
          { key: "assignment_override", label: "Assignment override", value: overrideText },
          { key: "model", label: "Model", value: detail.model, empty: "No model recorded" },
          {
            key: "model_lock_version",
            label: "Model lock version",
            value: detail.model_lock_version === null ? null : String(detail.model_lock_version),
            empty: "Not recorded",
          },
          {
            key: "model_verification",
            label: "Model verification",
            value: detail.modelVerification.label,
          },
          {
            key: "model_verification_limitation",
            label: "Verification limitation",
            value: detail.modelVerification.limitation,
          },
          { key: "complexity", label: "Complexity", value: detail.complexity, empty: "Not recorded" },
          { key: "risk", label: "Risk", value: detail.risk, empty: "Not recorded" },
          { key: "testing_required", label: "Testing required", value: detail.testing_required ? "Yes" : "No" },
          { key: "review_required", label: "Review required", value: detail.review_required ? "Yes" : "No" },
          { key: "attempts", label: "Attempts", value: String(detail.attempts) },
          { key: "started_at", label: "Started", value: detail.startedLabel },
          { key: "completed_at", label: "Completed", value: detail.completedLabel },
        ]),
      ],
    }),
  );

  root.appendChild(
    renderDrawerSection(doc, {
      key: "dependencies",
      title: "Dependencies and dependents",
      children: [
        element(doc, "h4", { className: "wf-drawer-subheading", text: "Depends on" }),
        createDependencyList(doc, detail, "depends_on", detail.depends_on, opts),
        element(doc, "h4", { className: "wf-drawer-subheading", text: "Dependents" }),
        createDependencyList(doc, detail, "dependents", detail.dependents, opts),
      ],
    }),
  );

  const fileSectionChildren = [
    element(doc, "h4", { className: "wf-drawer-subheading", text: "Owned paths" }),
    renderDrawerStringList(doc, detail.owned_paths, { emptyText: "No owned paths recorded." }),
    element(doc, "h4", { className: "wf-drawer-subheading", text: "Files changed" }),
    renderDrawerStringList(doc, detail.files_changed, { emptyText: "No files changed recorded." }),
    element(doc, "h4", { className: "wf-drawer-subheading", text: "Deliverables" }),
    renderDrawerStringList(doc, detail.deliverables, { emptyText: "No deliverables recorded." }),
  ];
  root.appendChild(
    renderDrawerSection(doc, {
      key: "files",
      title: "Files and deliverables",
      children: fileSectionChildren,
    }),
  );

  const testsSectionChildren = [];
  if (detail.tests.length === 0) {
    testsSectionChildren.push(
      element(doc, "p", {
        className: "wf-drawer-empty",
        text: "No test results recorded for this task.",
      }),
    );
  } else {
    const list = element(doc, "ul", {
      className: "wf-drawer-tests",
      attrs: { "data-role": "drawer-tests" },
    });
    for (const testEntry of detail.tests) {
      list.appendChild(renderTestItem(doc, testEntry));
    }
    testsSectionChildren.push(list);
  }
  if (detail.failure) {
    testsSectionChildren.push(
      element(doc, "p", {
        className: "wf-drawer-failure",
        attrs: { "data-role": "drawer-failure" },
        text: `Failure: ${detail.failure}`,
      }),
    );
  }
  root.appendChild(
    renderDrawerSection(doc, {
      key: "tests",
      title: "Tests and failures",
      children: testsSectionChildren,
    }),
  );

  const notesChildren = [];
  const noteEntries = [
    ["findings", "Findings notes", detail.notes.findings],
    ["risks", "Risk notes", detail.notes.risks],
    ["assumptions", "Assumption notes", detail.notes.assumptions],
    ["dependencies", "Dependency notes", detail.notes.dependencies],
    ["recommended_next_actions", "Recommended next actions", detail.notes.recommended_next_actions],
  ];
  for (const [key, label, list] of noteEntries) {
    if (list.length === 0) {
      continue;
    }
    notesChildren.push(element(doc, "h4", { className: "wf-drawer-subheading", text: label }));
    notesChildren.push(renderDrawerStringList(doc, list, { emptyText: "None recorded." }));
  }
  if (notesChildren.length === 0) {
    notesChildren.push(
      element(doc, "p", { className: "wf-drawer-empty", text: "No task notes recorded." }),
    );
  }
  root.appendChild(
    renderDrawerSection(doc, {
      key: "notes",
      title: "Notes",
      children: notesChildren,
    }),
  );

  const reviewChildren = [];
  if (detail.related_reviews.length === 0) {
    reviewChildren.push(
      element(doc, "p", { className: "wf-drawer-empty", text: "No related reviews recorded." }),
    );
  } else {
    const list = element(doc, "div", {
      className: "wf-drawer-reviews",
      attrs: { "data-role": "drawer-reviews" },
    });
    for (const review of detail.related_reviews) {
      list.appendChild(renderReviewCard(doc, review));
    }
    reviewChildren.push(list);
  }
  if (detail.related_findings.length > 0) {
    reviewChildren.push(
      element(doc, "h4", { className: "wf-drawer-subheading", text: "Related findings" }),
    );
    const findingsList = element(doc, "ul", {
      className: "wf-drawer-finding-list",
      attrs: { "data-role": "drawer-related-findings" },
    });
    for (const finding of detail.related_findings) {
      const li = element(doc, "li", { className: "wf-drawer-finding" });
      li.appendChild(
        element(doc, "p", {
          className: "wf-drawer-finding-title",
          text: `${finding.id} · ${finding.severity} · ${finding.status}`,
        }),
      );
      li.appendChild(
        element(doc, "p", {
          className: "wf-drawer-finding-description",
          text: finding.description,
        }),
      );
      findingsList.appendChild(li);
    }
    reviewChildren.push(findingsList);
  }
  root.appendChild(
    renderDrawerSection(doc, {
      key: "reviews",
      title: "Related reviews and findings",
      children: reviewChildren,
    }),
  );

  const limitationsList = element(doc, "ul", {
    className: "wf-drawer-limitations",
    attrs: { "data-role": "drawer-limitations" },
  });
  for (const limitation of detail.limitations) {
    limitationsList.appendChild(element(doc, "li", { text: limitation }));
  }
  root.appendChild(
    renderDrawerSection(doc, {
      key: "limitations",
      title: "Data limitations and read-only notice",
      children: [limitationsList],
    }),
  );
  return root;
}

export function renderTaskDrawerBody(doc, state, options = {}) {
  const status = isPlainObject(state) ? state.status : TASK_DRAWER_STATES.CLOSED;
  if (status === TASK_DRAWER_STATES.LOADING) {
    return renderTaskDrawerLoading(doc, { taskId: state.taskId || state.requestedTaskId });
  }
  if (
    status === TASK_DRAWER_STATES.ERROR ||
    status === TASK_DRAWER_STATES.UNKNOWN_TASK ||
    status === TASK_DRAWER_STATES.STALE_TASK
  ) {
    return renderTaskDrawerError(doc, {
      error: state.error || { code: "error" },
      taskId: state.taskId || state.requestedTaskId,
      onRetry: options.onRetry,
    });
  }
  if (status === TASK_DRAWER_STATES.READY && state.detail) {
    return renderTaskDetailContent(doc, state.detail, options);
  }
  return element(doc, "p", {
    className: "wf-drawer-empty",
    attrs: { "data-role": "drawer-empty" },
    text: "Select a task to view its details.",
  });
}

export function renderTaskDrawer(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const shell = renderTaskDrawerShell(doc, opts);
  const state = isPlainObject(opts.state)
    ? opts.state
    : createTaskDrawerState({
        open: opts.open === true,
        status: opts.status,
        taskId: opts.taskId,
        detail: opts.detail,
        error: opts.error,
      });
  domCore.clearElement(shell.body);
  shell.body.appendChild(renderTaskDrawerBody(doc, state, opts));
  setAttr(shell.root, "data-drawer-state", state.status);
  setAttr(shell.root, "data-drawer-open", state.open ? "true" : "false");
  return shell.root;
}

// --------------------------------------------------------------------------- controller

function resolveDocument(container, options) {
  return (
    (container && container.ownerDocument) ||
    (options && options.document) ||
    (typeof globalThis !== "undefined" && globalThis.document ? globalThis.document : null)
  );
}

/**
 * Mount an accessible modal task-detail drawer controller.
 *
 * Options: `document`, `idPrefix`, `loadTask(taskId)` (async, returns task
 * detail data or envelope), `onNavigateTask(taskId, meta)`,
 * `onDependencyNavigate`, `onClose(info)`, `onOpen(info)`, `onRetry(info)`,
 * `backgroundElements`, `navigateWithinDrawer`, `focusOnOpen`,
 * `restoreFocusOnClose`, `loadStylesheet`, `styles`.
 */
export function mountTaskDrawer(container, options = {}) {
  if (!container || typeof container.appendChild !== "function") {
    throw new TypeError("Task drawer requires a container element with appendChild.");
  }
  const opts = isPlainObject(options) ? options : {};
  const doc = resolveDocument(container, opts);
  if (!doc || typeof doc.createElement !== "function") {
    throw new TypeError("Task drawer requires a document with DOM creation helpers.");
  }
  const idPrefix =
    typeof opts.idPrefix === "string" && opts.idPrefix.trim()
      ? opts.idPrefix.trim()
      : `task-drawer-${++drawerInstanceCounter}`;
  const shell = renderTaskDrawerShell(doc, {
    ...opts,
    idPrefix,
    onClose: (event) => {
      void close({ reason: "close-control", event });
    },
  });
  container.appendChild(shell.root);

  let state = createTaskDrawerState();
  let destroyed = false;
  let originElement = null;
  let originFocusKey = null;
  let backgroundHandle = null;
  let activeLoadToken = 0;
  let keydownTarget = null;

  void ensureWorkflowControlsStylesheet(opts, doc);

  function updateRootState(status) {
    setAttr(shell.root, "data-drawer-state", status);
    setAttr(shell.root, "data-drawer-open", state.open ? "true" : "false");
  }

  function updateTitle(taskId) {
    const safeId = taskId && isValidTaskId(taskId) ? taskId : null;
    domCore.setText(shell.title, safeId ? `${TASK_DRAWER_TITLE} — ${safeId}` : TASK_DRAWER_TITLE);
  }

  function renderBody(focusHint = null) {
    const active = domCore.getActiveElement(doc);
    const focusWasInBody = Boolean(
      active && shell.body && typeof shell.body.contains === "function" && shell.body.contains(active),
    );
    domCore.clearElement(shell.body);
    shell.body.appendChild(
      renderTaskDrawerBody(doc, state, {
        ...opts,
        onRetry: (taskId, event) => {
          void retry({ taskId, event });
        },
        onNavigateTask: (taskId, meta) => handleDependencyNavigation(taskId, meta),
        onDependencyNavigate: (taskId, meta) => handleDependencyNavigation(taskId, meta),
      }),
    );
    updateRootState(state.status);
    if (!state.open) {
      return;
    }
    if (focusHint) {
      moveFocusIntoDrawer(shell.root, { doc, preferredElement: focusHint });
      return;
    }
    if (focusWasInBody || !isFocusContainedInDrawer(shell.root, doc)) {
      const errorRegion = findDrawerElement(
        shell.root,
        (node) =>
          typeof node.getAttribute === "function" &&
          node.getAttribute("role") === "alert" &&
          node.getAttribute("data-role") === "drawer-error",
      );
      if (errorRegion && active && focusWasInBody) {
        const retryButton = findDrawerElement(
          errorRegion,
          (node) =>
            typeof node.getAttribute === "function" &&
            node.getAttribute("data-role") === "drawer-retry",
        );
        moveFocusIntoDrawer(shell.root, { doc, preferredElement: retryButton || errorRegion });
      } else {
        moveFocusIntoDrawer(shell.root, { doc });
      }
    }
  }

  function handleDocumentKeydown(event) {
    if (!state.open || destroyed) {
      return;
    }
    const result = handleDrawerKeydown(event, {
      drawer: shell.root,
      doc,
      onEscape: () => close({ reason: "escape", event }),
    });
    return result;
  }

  function attachKeydown() {
    if (keydownTarget) {
      return;
    }
    keydownTarget = doc && typeof doc.addEventListener === "function" ? doc : shell.root;
    if (keydownTarget && typeof keydownTarget.addEventListener === "function") {
      keydownTarget.addEventListener("keydown", handleDocumentKeydown);
    }
  }

  function detachKeydown() {
    if (!keydownTarget) {
      return;
    }
    if (typeof keydownTarget.removeEventListener === "function") {
      try {
        keydownTarget.removeEventListener("keydown", handleDocumentKeydown);
      } catch {
        // best effort
      }
    }
    keydownTarget = null;
  }

  function applyBackground() {
    if (backgroundHandle) {
      return backgroundHandle;
    }
    backgroundHandle = applyDrawerBackgroundInert(shell.root, {
      ...opts,
      doc,
      backgroundElements: opts.backgroundElements,
    });
    state = reduceTaskDrawerState(state, { type: "background", inert: true });
    return backgroundHandle;
  }

  function restoreBackground() {
    if (!backgroundHandle) {
      return 0;
    }
    const count = restoreDrawerBackgroundInert(backgroundHandle);
    backgroundHandle = null;
    state = reduceTaskDrawerState(state, { type: "background", inert: false });
    return count;
  }

  function captureOrigin(openOptions = {}) {
    const active = domCore.getActiveElement(doc);
    if (openOptions.origin && typeof openOptions.origin === "object") {
      originElement = openOptions.origin;
    } else if (openOptions.preserveOrigin === true && originElement) {
      // keep the original workflow node across in-drawer dependency navigation
    } else if (active && !isFocusContainedInDrawer(shell.root, doc)) {
      originElement = active;
    } else if (!originElement) {
      originElement = null;
    }
    if (
      typeof openOptions.originFocusKey === "string" &&
      openOptions.originFocusKey
    ) {
      originFocusKey = openOptions.originFocusKey;
    } else if (originElement && typeof originElement.getAttribute === "function") {
      originFocusKey =
        originElement.getAttribute("data-focus-key") ||
        originElement.getAttribute("data-task-id") ||
        null;
    } else if (openOptions.preserveOrigin === true && originFocusKey) {
      // keep prior origin focus key
    } else if (!originFocusKey) {
      originFocusKey = null;
    }
    const originTaskId =
      typeof openOptions.originTaskId === "string"
        ? openOptions.originTaskId
        : originElement && typeof originElement.getAttribute === "function"
          ? originElement.getAttribute("data-task-id") || null
          : null;
    return { originTaskId };
  }

  function renderCurrentState(focusHint = null) {
    renderBody(focusHint);
    updateTitle(state.taskId || state.requestedTaskId);
    updateRootState(state.status);
  }

  function setLoading(taskId, token) {
    state = reduceTaskDrawerState(state, {
      type: "loading",
      taskId,
      requestToken: token,
    });
    renderCurrentState(null);
  }

  function setReady(detailOrEnvelope, meta = {}) {
    if (!state.open || destroyed) {
      return { ok: false, reason: "closed" };
    }
    const metaObj = isPlainObject(meta) ? meta : {};
    if (metaObj.requestToken !== undefined && metaObj.requestToken !== activeLoadToken) {
      return { ok: false, reason: "stale_request" };
    }
    let detailData = detailOrEnvelope;
    if (
      isPlainObject(detailData) &&
      isPlainObject(detailData.data) &&
      (typeof detailData.ok === "boolean" || detailData.error !== undefined)
    ) {
      detailData = detailData.data;
    }
    if (!isPlainObject(detailData)) {
      return setError(
        { code: "not_found", message: "Task detail response was empty." },
        { ...metaObj, stale: false },
      );
    }
    const detailId = typeof detailData.id === "string" ? detailData.id : null;
    const requestedId = state.requestedTaskId || state.taskId;
    if (detailId && requestedId && detailId !== requestedId) {
      return setError(
        { code: "stale_task", message: "Task detail response did not match the selected task id." },
        { ...metaObj, requestedTaskId: requestedId, selectedTaskId: requestedId, detailId, stale: true },
      );
    }
    const normalized = normalizeTaskDetail(detailData, opts);
    state = reduceTaskDrawerState(state, {
      type: "loaded",
      detail: normalized,
      requestToken: metaObj.requestToken,
    });
    if (state.status !== TASK_DRAWER_STATES.READY) {
      renderCurrentState(null);
      return { ok: false, state, error: state.error };
    }
    renderCurrentState(null);
    if (typeof opts.onTaskLoaded === "function") {
      try {
        opts.onTaskLoaded(normalized, { taskId: state.taskId });
      } catch {
        // callbacks must not break drawer rendering
      }
    }
    return { ok: true, state, detail: normalized };
  }

  function setError(error, errorOptions = {}) {
    if (!state.open || destroyed) {
      return { ok: false, reason: "closed", state };
    }
    const errorOpts = isPlainObject(errorOptions) ? errorOptions : {};
    const taskId = errorOpts.taskId || state.requestedTaskId || state.taskId;
    const classified = error && error.kind
      ? error
      : classifyTaskError(error, {
          taskId,
          requestedTaskId: taskId,
          selectedTaskId: errorOpts.selectedTaskId || taskId,
          detailId: errorOpts.detailId,
          stale: errorOpts.stale === true,
          invalidTaskId: errorOpts.invalidTaskId === true,
          retryUnknown: errorOpts.retryUnknown === true,
          retryStale: errorOpts.retryStale === true,
        });
    state = reduceTaskDrawerState(state, {
      type: "error",
      error: classified,
      requestToken: errorOpts.requestToken,
      stale: errorOpts.stale === true,
      invalidTaskId: errorOpts.invalidTaskId === true,
      detailId: errorOpts.detailId,
      retryUnknown: errorOpts.retryUnknown === true,
      retryStale: errorOpts.retryStale === true,
    });
    renderCurrentState(null);
    return { ok: false, state, error: classified };
  }

  async function loadTaskById(taskId, requestToken) {
    if (typeof opts.loadTask !== "function") {
      return null;
    }
    const result = await opts.loadTask(taskId, { requestToken });
    if (destroyed || !state.open || requestToken !== activeLoadToken) {
      return { ignored: true, stale: true };
    }
    if (result && typeof result === "object" && result.ok === false) {
      return setError(result.error || result, {
        taskId,
        requestToken,
      });
    }
    return setReady(result, { taskId, requestToken });
  }

  async function open(taskId, openOptions = {}) {
    if (destroyed) {
      return { ok: false, reason: "destroyed", state };
    }
    const selection = validateTaskIdSelection(taskId);
    const openOpts = isPlainObject(openOptions) ? openOptions : {};
    const captured = captureOrigin(openOpts);
    activeLoadToken += 1;
    const requestToken = activeLoadToken;
    setHiddenAttribute(shell.root, false);
    state = reduceTaskDrawerState(state, {
      type: "open",
      taskId: selection.valid ? selection.taskId : selection.taskId,
      originTaskId: openOpts.originTaskId || captured.originTaskId,
      originFocusKey: openOpts.originFocusKey || originFocusKey,
      requestToken,
    });
    applyBackground();
    attachKeydown();
    updateTitle(selection.valid ? selection.taskId : null);
    if (!selection.valid) {
      state = reduceTaskDrawerState(state, { type: "loading", taskId: selection.taskId, requestToken });
      renderCurrentState(null);
      const result = setError(
        { code: "invalid_task_id", message: "Task id is not valid." },
        {
          taskId: selection.taskId,
          requestedTaskId: selection.taskId,
          selectedTaskId: selection.taskId,
          invalidTaskId: true,
          requestToken,
        },
      );
      if (typeof opts.onOpen === "function") {
        try {
          opts.onOpen({ taskId: selection.taskId, state });
        } catch {
          // ignore callback errors
        }
      }
      return result;
    }
    setLoading(selection.taskId, requestToken);
    if (openOpts.focusElement) {
      moveFocusIntoDrawer(shell.root, { doc, preferredElement: openOpts.focusElement });
    } else if (openOpts.focus !== false) {
      moveFocusIntoDrawer(shell.root, { doc });
    }
    if (typeof opts.onOpen === "function") {
      try {
        opts.onOpen({ taskId: selection.taskId, state });
      } catch {
        // ignore callback errors
      }
    }
    if (typeof opts.loadTask !== "function") {
      return { ok: true, state, loading: false };
    }
    try {
      const result = await loadTaskById(selection.taskId, requestToken);
      if (result === null) {
        return { ok: true, state };
      }
      if (result && result.ok === false && !result.ignored) {
        return result;
      }
      if (result && result.ignored) {
        return result;
      }
      return { ok: true, state, detail: state.detail };
    } catch (error) {
      return setError(error, {
        taskId: selection.taskId,
        requestToken,
      });
    }
  }

  async function retry(retryOptions = {}) {
    if (destroyed || !state.open) {
      return { ok: false, reason: "closed", state };
    }
    const retryOpts = isPlainObject(retryOptions) ? retryOptions : {};
    const taskId = retryOpts.taskId || state.requestedTaskId || state.taskId;
    if (!isValidTaskId(taskId)) {
      return setError(
        { code: "invalid_task_id", message: "Task id is not valid." },
        { taskId, invalidTaskId: true },
      );
    }
    activeLoadToken += 1;
    const requestToken = activeLoadToken;
    setLoading(taskId, requestToken);
    if (typeof opts.onRetry === "function") {
      try {
        opts.onRetry({ taskId, state });
      } catch {
        // ignore
      }
    }
    if (typeof opts.loadTask !== "function") {
      return { ok: false, reason: "no_loader", state };
    }
    try {
      const result = await loadTaskById(taskId, requestToken);
      if (result && result.ignored) {
        return result;
      }
      return result && result.ok === false
        ? result
        : { ok: true, state, detail: state.detail };
    } catch (error) {
      return setError(error, { taskId, requestToken });
    }
  }

  function close(closeOptions = {}) {
    if (destroyed || !state.open) {
      return { closed: false, restoredFocus: false, state };
    }
    const closeOpts = isPlainObject(closeOptions) ? closeOptions : {};
    const closedTaskId = state.taskId || state.requestedTaskId;
    const origin = closeOpts.origin || originElement;
    activeLoadToken += 1;
    detachKeydown();
    restoreBackground();
    state = reduceTaskDrawerState(state, { type: "close" });
    setHiddenAttribute(shell.root, true);
    updateRootState(TASK_DRAWER_STATES.CLOSED);
    updateTitle(null);
    domCore.clearElement(shell.body);
    shell.body.appendChild(
      renderTaskDrawerBody(doc, createTaskDrawerState({ open: false, status: TASK_DRAWER_STATES.CLOSED }), opts),
    );
    let restoredFocus = false;
    if (closeOpts.restoreFocus !== false && opts.restoreFocusOnClose !== false) {
      restoredFocus = focusDrawerOrigin(origin, doc);
      state = reduceTaskDrawerState(state, { type: "focus-restored", restored: restoredFocus });
    }
    originElement = null;
    originFocusKey = null;
    const info = {
      taskId: closedTaskId,
      origin,
      restoredFocus,
      reason: typeof closeOpts.reason === "string" ? closeOpts.reason : "close",
      event: closeOpts.event || null,
    };
    if (typeof opts.onClose === "function" && info.reason !== "destroy") {
      try {
        opts.onClose(info);
      } catch {
        // ignore callback errors
      }
    }
    return { closed: true, restoredFocus, state, ...info };
  }

  function handleDependencyNavigation(taskId, meta = {}) {
    if (!isValidTaskId(taskId)) {
      return { ok: false, taskId, reason: "invalid_task_id" };
    }
    const metaObj = isPlainObject(meta) ? meta : {};
    const payload = {
      sourceTaskId: metaObj.sourceTaskId || state.taskId,
      relation: metaObj.relation || null,
      origin: originElement,
      event: metaObj.event || null,
    };
    let handled = false;
    const callback =
      typeof opts.onDependencyNavigate === "function"
        ? opts.onDependencyNavigate
        : typeof opts.onNavigateTask === "function"
          ? opts.onNavigateTask
          : null;
    if (callback) {
      const result = callback(taskId, payload);
      handled = result !== false;
    }
    if (opts.navigateWithinDrawer === true || !callback) {
      if (typeof opts.loadTask === "function") {
        void open(taskId, {
          origin: originElement,
          originTaskId: state.originTaskId || payload.sourceTaskId,
          originFocusKey,
          preserveOrigin: true,
          focus: metaObj.focus !== false,
        });
        handled = true;
      }
    }
    return { ok: true, taskId, callbackInvoked: Boolean(callback), handled, payload };
  }

  function navigateToTask(taskId, navOptions = {}) {
    const navOpts = isPlainObject(navOptions) ? navOptions : {};
    return handleDependencyNavigation(taskId, navOpts);
  }

  function destroy() {
    if (destroyed) {
      return false;
    }
    if (state.open) {
      close({ restoreFocus: false, reason: "destroy" });
    }
    destroyed = true;
    detachKeydown();
    if (backgroundHandle) {
      restoreBackground();
    }
    if (
      shell.root &&
      shell.root.parentNode === container &&
      typeof container.removeChild === "function"
    ) {
      try {
        container.removeChild(shell.root);
      } catch {
        // best effort
      }
    }
    return true;
  }

  const handle = {
    version: TASK_DRAWER_VERSION,
    element: shell.root,
    drawer: shell.root,
    body: shell.body,
    title: shell.title,
    closeButton: shell.closeButton,
    getElement: () => shell.root,
    getBody: () => shell.body,
    getCloseButton: () => shell.closeButton,
    getOrigin: () => originElement,
    getState: () => state,
    isOpen: () => Boolean(state.open),
    open,
    close,
    retry,
    setLoading(taskId) {
      if (destroyed || !state.open) {
        return { ok: false, reason: "closed", state };
      }
      activeLoadToken += 1;
      setLoading(taskId || state.requestedTaskId || state.taskId, activeLoadToken);
      return { ok: true, state };
    },
    setReady,
    setTask(detailOrEnvelope, meta = {}) {
      return setReady(detailOrEnvelope, meta);
    },
    setError,
    showError(error, errorOptions = {}) {
      return setError(error, errorOptions);
    },
    navigateToTask,
    handleDependencyNavigation,
    focus() {
      return moveFocusIntoDrawer(shell.root, { doc });
    },
    handleKeydown(event) {
      return handleDrawerKeydown(event, {
        drawer: shell.root,
        doc,
        onEscape: () => close({ reason: "escape", event }),
      });
    },
    destroy,
    unmount: destroy,
  };
  handle.destroy = destroy;

  renderCurrentState(null);
  return handle;
}

export const createTaskDrawer = mountTaskDrawer;
export const openTaskDrawer = mountTaskDrawer;

export default {
  TASK_DRAWER_CLOSE_LABEL,
  TASK_DRAWER_DESCRIPTION,
  TASK_DRAWER_ERROR_MESSAGES,
  TASK_DRAWER_LIMITATIONS,
  TASK_DRAWER_READONLY_NOTE,
  TASK_DRAWER_RETRY_LABEL,
  TASK_DRAWER_ROLE,
  TASK_DRAWER_STATES,
  TASK_DRAWER_TITLE,
  TASK_DRAWER_VERSION,
  TASK_ID_RE,
  WORKFLOW_CONTROLS_MODULE_STYLESHEET,
  WORKFLOW_CONTROLS_MODULE_VERSION,
  WORKFLOW_CONTROLS_STYLESHEET,
  applyDrawerBackgroundInert,
  buildTaskDetailViewModel,
  buildTaskDrawerError,
  buildTaskDrawerSemantics,
  buildTaskFreshness,
  classifyTaskError,
  collectBackgroundElements,
  containsDrawerFocus,
  createDrawerState,
  createTaskDrawer,
  createTaskDrawerState,
  ensureWorkflowControlsStylesheet,
  findDrawerElement,
  focusDrawerOrigin,
  focusFirstInDrawer,
  getDrawerAriaAttributes,
  getDrawerFocusableElements,
  getFocusableElements,
  handleDrawerKeydown,
  handleFocusTrapKeydown,
  isFocusContainedInDrawer,
  isRetryableTaskError,
  isStaleTaskError,
  isUnknownTaskError,
  isValidTaskId,
  isValidTaskIdValue,
  mountTaskDrawer,
  moveFocusIntoDrawer,
  normalizeFindingRecord,
  normalizeReviewRecord,
  normalizeTaskDetail,
  normalizeTestEntry,
  openTaskDrawer,
  reduceDrawerState,
  reduceTaskDrawerState,
  renderDefinitionList,
  renderDrawerSection,
  renderDrawerStringList,
  renderDrawerText,
  renderTaskDetailContent,
  renderTaskDrawer,
  renderTaskDrawerBody,
  renderTaskDrawerError,
  renderTaskDrawerLoading,
  renderTaskDrawerShell,
  renderTaskFreshnessBlock,
  resolveSelectedTaskError,
  restoreBackgroundInert,
  restoreDrawerBackgroundInert,
  setBackgroundInert,
  styles,
  trapDrawerFocus,
  trapFocusKeydown,
  validateTaskIdSelection,
};
