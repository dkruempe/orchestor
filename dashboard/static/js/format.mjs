/**
 * Pure formatting helpers: escaping, display redaction, UTC/relative dates,
 * freshness/gate/verification labels, limitation text and display values.
 *
 * All helpers return plain text suitable for textContent; HTML escaping is
 * provided separately for safe Markdown/HTML-string renderers. No external
 * dependencies are used.
 */

export const FRESHNESS_STATES = Object.freeze([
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

export const ACTIVE_NOT_LIVENESS_LIMITATION =
  "ACTIVE means fresh evidence within the active time window, not proven process liveness. IN_PROGRESS alone never implies ACTIVE.";

export const FRESHNESS_LIMITATION = ACTIVE_NOT_LIVENESS_LIMITATION;

export const VERIFIED_LIMITATION =
  "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.";

export const DERIVED_AUTHORITY_LIMITATION =
  "Derived view; authoritative lifecycle and gate enforcement remain in orchestration/orchctl.py.";

export const LIGHTWEIGHT_LIMITATION =
  "Lightweight overview indicators are derived from canonical state without spawning orchctl validate; use project health for authoritative validation output.";

export const PROTOCOL_PARENTAGE_LIMITATION =
  "Session parentage is protocol-recorded evidence from canonical state; session labels are opaque redacted labels and are not reversible.";

export const FRESHNESS_META = Object.freeze({
  ACTIVE: Object.freeze({
    state: "ACTIVE",
    label: "Active (fresh evidence)",
    shortLabel: "Active",
    icon: "●",
    tone: "active",
    description: "Fresh corroborating evidence within the active time window.",
  }),
  WAITING: Object.freeze({
    state: "WAITING",
    label: "Waiting",
    shortLabel: "Waiting",
    icon: "◷",
    tone: "waiting",
    description: "Waiting on pending work, dependencies or human approval.",
  }),
  IDLE: Object.freeze({
    state: "IDLE",
    label: "Idle",
    shortLabel: "Idle",
    icon: "○",
    tone: "idle",
    description: "No current assignment or evidence older than the active window.",
  }),
  COMPLETED: Object.freeze({
    state: "COMPLETED",
    label: "Completed",
    shortLabel: "Completed",
    icon: "✓",
    tone: "completed",
    description: "Completed with no pending review gate.",
  }),
  FAILED: Object.freeze({
    state: "FAILED",
    label: "Failed",
    shortLabel: "Failed",
    icon: "✕",
    tone: "failed",
    description: "Task failed.",
  }),
  BLOCKED: Object.freeze({
    state: "BLOCKED",
    label: "Blocked",
    shortLabel: "Blocked",
    icon: "■",
    tone: "blocked",
    description: "Blocked by status, model mismatch or an open violation.",
  }),
  REVIEWING: Object.freeze({
    state: "REVIEWING",
    label: "Reviewing",
    shortLabel: "Reviewing",
    icon: "◎",
    tone: "reviewing",
    description: "In review or awaiting required review gates.",
  }),
  STALE: Object.freeze({
    state: "STALE",
    label: "Stale",
    shortLabel: "Stale",
    icon: "◔",
    tone: "stale",
    description: "Evidence is older than the stale time window.",
  }),
  UNKNOWN: Object.freeze({
    state: "UNKNOWN",
    label: "Unknown",
    shortLabel: "Unknown",
    icon: "?",
    tone: "unknown",
    description: "State cannot be interpreted or evidence is missing.",
  }),
});

export const FRESHNESS_REASON_LABELS = Object.freeze({
  fresh_evidence_within_active_ttl: "Fresh evidence within the active time window.",
  fresh_evidence_future_timestamp_clock_skew: "Fresh evidence based on a future timestamp (clock skew).",
  pending_task: "Task is pending.",
  pending_wave_awaiting_dependencies: "Wave is pending on incomplete dependencies.",
  requested_human_approval: "Waiting for a requested human approval.",
  no_current_assignment: "No agent is currently assigned.",
  evidence_older_than_active_ttl: "Evidence is older than the active time window.",
  task_completed_no_pending_gate: "Task is completed with no pending review gate.",
  task_failed: "Task has failed.",
  task_blocked: "Task is blocked.",
  model_verification_mismatch: "Model verification reported a mismatch.",
  open_model_lock_violation: "An open model-lock violation applies.",
  project_stage_review: "Project is in a review stage.",
  completed_task_pending_required_review_gates: "Completed task still has pending required review gates.",
  evidence_older_than_stale_ttl: "Evidence is older than the stale time window.",
  missing_session_id: "No session id is recorded.",
  missing_or_invalid_evidence_timestamp: "Evidence timestamp is missing or invalid.",
  uninterpretable_state: "State could not be interpreted.",
});

export const GATE_STATUS_META = Object.freeze({
  PASS: Object.freeze({
    status: "PASS",
    label: "Gate passed",
    icon: "✓",
    tone: "pass",
    description: "All required review dimensions passed with no effective open blocking findings.",
  }),
  FAIL: Object.freeze({
    status: "FAIL",
    label: "Gate failed",
    icon: "✕",
    tone: "fail",
    description: "A required review dimension failed or an effective open blocking finding exists.",
  }),
  PENDING: Object.freeze({
    status: "PENDING",
    label: "Gate pending",
    icon: "◷",
    tone: "pending",
    description: "Required review dimensions are not yet complete.",
  }),
  MISSING: Object.freeze({
    status: "MISSING",
    label: "Review missing",
    icon: "○",
    tone: "missing",
    description: "No required review has been recorded for this dimension.",
  }),
});

export const VERIFICATION_META = Object.freeze({
  VERIFIED: Object.freeze({
    level: "VERIFIED",
    label: "Verified (dispatch-level)",
    icon: "✓",
    limitation: VERIFIED_LIMITATION,
    description: "OpenCode dispatch/runtime metadata matched the lock.",
  }),
  CONFIGURATION_VERIFIED: Object.freeze({
    level: "CONFIGURATION_VERIFIED",
    label: "Configuration verified",
    icon: "✓",
    limitation: "Configuration and delegation checks matched the lock; runtime observation may be unavailable.",
    description: "Role, fallback, agent pin, plugin hash and delegation checks matched the lock.",
  }),
  UNVERIFIED: Object.freeze({
    level: "UNVERIFIED",
    label: "Unverified",
    icon: "?",
    limitation: "No runtime verification observation is available.",
    description: "Runtime verification evidence has not been recorded.",
  }),
  MISMATCH: Object.freeze({
    level: "MISMATCH",
    label: "Model mismatch",
    icon: "✕",
    limitation: "Model consistency mismatch blocks gates until resolved.",
    description: "A mismatch between expected and observed model metadata was recorded.",
  }),
});

export const LIMITATION_LABELS = Object.freeze({
  active_not_liveness: ACTIVE_NOT_LIVENESS_LIMITATION,
  freshness: ACTIVE_NOT_LIVENESS_LIMITATION,
  verified: VERIFIED_LIMITATION,
  dispatch_level_verified: VERIFIED_LIMITATION,
  derived: DERIVED_AUTHORITY_LIMITATION,
  authority: DERIVED_AUTHORITY_LIMITATION,
  lightweight: LIGHTWEIGHT_LIMITATION,
  protocol_parentage: PROTOCOL_PARENTAGE_LIMITATION,
  parentage: PROTOCOL_PARENTAGE_LIMITATION,
  degraded: "Degraded or partially unavailable data is labeled explicitly; canonical state and orchctl validation remain authoritative.",
});

export const STATUS_LABELS = Object.freeze({
  PENDING: "Pending",
  IN_PROGRESS: "In progress",
  COMPLETED: "Completed",
  FAILED: "Failed",
  BLOCKED: "Blocked",
  ACCEPTED: "Accepted",
  OPEN: "Open",
  RESOLVED: "Resolved",
  REQUESTED: "Requested",
  GRANTED: "Granted",
  DENIED: "Denied",
  OK: "OK",
  DEGRADED: "Degraded",
  ATTENTION: "Attention",
  UNKNOWN: "Unknown",
  MISSING: "Missing",
  PASS: "Passed",
  FAIL: "Failed",
});

const SESSION_RE = /ses_[A-Za-z0-9_-]+/g;
const TOKEN_PATH_RE = /\.opencode[\\/]plugins[\\/]\.runtime-token/g;
const TOKEN_HASH_ASSIGN_RE = /((?:plugin_|runtime_)?token_sha256)\s*[:=]\s*['"]?[0-9a-fA-F]{8,}['"]?/gi;
const TOKEN_ASSIGN_RE = /(token|secret|password|credential|api[_-]?key|private[_-]?key)(\s*[:=]\s*)([^\s,;]+)/gi;
const WIN_ABS_PATH_RE = /(^|[^A-Za-z0-9])[A-Za-z]:[\\/][^\s'"<>|,;:()\[\]{}]*/g;
const POSIX_ABS_PATH_RE = /(^|[\s'"=:(,])\/(?:home|Users|tmp|var|etc|root|opt|srv|mnt|workspace|private|usr|bin|sbin|lib)\/[^\s'"<>|,;:()\[\]{}]*/g;
const ISO_TIMESTAMP_RE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})$/;

/**
 * Escape HTML special characters for safe HTML/Markdown-string rendering.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function escapeHtml(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

export function redactSessionValue(value) {
  if (value === null || value === undefined || value === "") {
    return "";
  }
  const text = String(value);
  if (!text) {
    return "";
  }
  return text.startsWith("ses_") ? "ses_<redacted>" : "<redacted-session>";
}

/**
 * Redact sessions/token material/absolute paths in display text.
 *
 * @param {unknown} value
 * @param {{maxLength?: number}} [options]
 * @returns {string}
 */
export function redactDisplayText(value, options = {}) {
  if (value === null || value === undefined) {
    return "";
  }
  let text = String(value).replace(/\r\n?/g, "\n");
  text = text.replace(SESSION_RE, "ses_<redacted>");
  text = text.replace(TOKEN_PATH_RE, "<token-path>");
  text = text.replace(TOKEN_HASH_ASSIGN_RE, "<redacted>");
  text = text.replace(TOKEN_ASSIGN_RE, (_match, key, separator) => `${key}${separator}<redacted>`);
  text = text.replace(WIN_ABS_PATH_RE, "$1<path>");
  text = text.replace(POSIX_ABS_PATH_RE, "$1<path>");
  text = text.replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, "");
  const maxLength = options && Number.isInteger(options.maxLength) && options.maxLength > 0
    ? options.maxLength
    : null;
  if (maxLength !== null && text.length > maxLength) {
    text = `${text.slice(0, Math.max(0, maxLength - 3))}...`;
  }
  return text;
}

export function formatDisplayText(value, options = {}) {
  const opts = options && typeof options === "object" ? options : {};
  const fallback = typeof opts.fallback === "string" ? opts.fallback : "—";
  const maxLength = Number.isInteger(opts.maxLength) && opts.maxLength > 0 ? opts.maxLength : 500;
  if (value === null || value === undefined) {
    return fallback;
  }
  if (typeof value === "string") {
    const redacted = redactDisplayText(value, { maxLength });
    return redacted.trim() === "" ? fallback : redacted;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    const items = value
      .map((item) => formatDisplayText(item, { fallback: "", maxLength }))
      .filter((item) => item !== "");
    return items.length > 0 ? items.join(", ") : fallback;
  }
  return fallback;
}

export function parseTimestamp(value) {
  if (value instanceof Date) {
    return Number.isFinite(value.getTime()) ? new Date(value.getTime()) : null;
  }
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  if (!trimmed || !ISO_TIMESTAMP_RE.test(trimmed)) {
    return null;
  }
  const millis = Date.parse(trimmed);
  if (!Number.isFinite(millis)) {
    return null;
  }
  return new Date(millis);
}

export function formatUtcTimestamp(value, options = {}) {
  const opts = options && typeof options === "object" ? options : {};
  const fallback = typeof opts.fallback === "string" ? opts.fallback : "No timestamp";
  const date = value instanceof Date ? parseTimestamp(value) : parseTimestamp(value);
  if (!date) {
    return fallback;
  }
  const iso = date.toISOString();
  const datePart = iso.slice(0, 10);
  const timePart = opts.includeSeconds === false ? iso.slice(11, 16) : iso.slice(11, 19);
  return `${datePart} ${timePart} UTC`;
}

function plural(count, unit) {
  return `${count} ${unit}${count === 1 ? "" : "s"}`;
}

function durationText(seconds) {
  if (seconds < 60) {
    return plural(seconds, "second");
  }
  if (seconds < 3600) {
    return plural(Math.max(1, Math.floor(seconds / 60)), "minute");
  }
  if (seconds < 86400) {
    return plural(Math.max(1, Math.floor(seconds / 3600)), "hour");
  }
  return plural(Math.max(1, Math.floor(seconds / 86400)), "day");
}

/**
 * Deterministic relative age text for a UTC timestamp.
 *
 * @param {unknown} value
 * @param {object|number|Date} [options]
 * @returns {string}
 */
export function formatRelativeAge(value, options = {}) {
  const opts = options && typeof options === "object" && !(options instanceof Date)
    ? options
    : { now: options };
  const fallback = typeof opts.fallback === "string" ? opts.fallback : "Unknown age";
  const date = value instanceof Date ? parseTimestamp(value) : parseTimestamp(value);
  if (!date) {
    return fallback;
  }
  let nowMs;
  if (opts.now instanceof Date) {
    nowMs = opts.now.getTime();
  } else if (typeof opts.now === "number") {
    nowMs = opts.now;
  } else if (typeof opts.now === "string") {
    const parsedNow = parseTimestamp(opts.now);
    nowMs = parsedNow ? parsedNow.getTime() : Date.now();
  } else {
    nowMs = Date.now();
  }
  if (!Number.isFinite(nowMs)) {
    return fallback;
  }
  const diff = nowMs - date.getTime();
  const absMs = Math.abs(diff);
  if (absMs < 5000) {
    return diff < 0 ? "in a few seconds" : "just now";
  }
  const seconds = Math.floor(absMs / 1000);
  const duration = durationText(seconds);
  return diff < 0 ? `in ${duration}` : `${duration} ago`;
}

export function getFreshnessMeta(state) {
  const key = typeof state === "string" ? state.trim().toUpperCase() : "";
  const meta = Object.prototype.hasOwnProperty.call(FRESHNESS_META, key)
    ? FRESHNESS_META[key]
    : FRESHNESS_META.UNKNOWN;
  return { ...meta };
}

export function formatFreshnessReason(reason) {
  if (typeof reason !== "string" || !reason.trim()) {
    return "No reason provided.";
  }
  const code = reason.trim().toLowerCase();
  if (Object.prototype.hasOwnProperty.call(FRESHNESS_REASON_LABELS, code)) {
    return FRESHNESS_REASON_LABELS[code];
  }
  const cleaned = code
    .replace(/[^a-z0-9_]+/g, " ")
    .replace(/_/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  if (!cleaned) {
    return "Unrecognized freshness reason.";
  }
  return `${cleaned.charAt(0).toUpperCase()}${cleaned.slice(1)}.`;
}

export function getActiveNotLivenessLimitation() {
  return ACTIVE_NOT_LIVENESS_LIMITATION;
}

export function getFreshnessLimitation() {
  return ACTIVE_NOT_LIVENESS_LIMITATION;
}

/**
 * Render the state+reason+last-evidence facts and limitation for a freshness
 * object in a deterministic, plain-text shape for views.
 *
 * @param {object} freshness
 * @param {{now?: Date|number|string, includeLimitation?: boolean}} [options]
 * @returns {object}
 */
export function formatFreshness(freshness, options = {}) {
  const raw = freshness && typeof freshness === "object" ? freshness : {};
  const opts = options && typeof options === "object" ? options : {};
  const rawState = typeof raw.state === "string" ? raw.state.trim().toUpperCase() : "";
  const knownState = Object.prototype.hasOwnProperty.call(FRESHNESS_META, rawState);
  const meta = knownState ? FRESHNESS_META[rawState] : FRESHNESS_META.UNKNOWN;
  const state = meta.state;
  const reasonCode = typeof raw.reason === "string" && raw.reason.trim()
    ? raw.reason.trim()
    : null;
  const reasonText = reasonCode ? formatFreshnessReason(reasonCode) : "No reason provided.";
  const rawEvidence = typeof raw.evidence_at === "string" ? raw.evidence_at : null;
  const evidenceDate = parseTimestamp(rawEvidence);
  const evidenceUtc = evidenceDate ? formatUtcTimestamp(evidenceDate) : null;
  const evidenceRelative = evidenceDate
    ? formatRelativeAge(evidenceDate, { now: opts.now })
    : null;
  const evidenceLabel = evidenceDate
    ? `Last evidence: ${evidenceUtc} (${evidenceRelative})`
    : "No evidence timestamp";
  const limitation = opts.includeLimitation === false ? null : ACTIVE_NOT_LIVENESS_LIMITATION;
  const ariaLabel = [
    `Freshness ${state}: ${meta.label}.`,
    `Reason: ${reasonText}`,
    `${evidenceLabel}.`,
    limitation ? ` ${limitation}` : "",
  ].join(" ").replace(/\s+/g, " ").trim();
  return {
    state,
    label: meta.label,
    shortLabel: meta.shortLabel,
    icon: meta.icon,
    tone: meta.tone,
    description: meta.description,
    reasonCode,
    reason: reasonText,
    evidence_at: evidenceDate ? rawEvidence : null,
    evidenceAt: evidenceDate ? evidenceDate.toISOString() : null,
    evidenceUtc,
    evidenceRelative,
    evidenceLabel,
    limitation,
    ariaLabel,
  };
}

export function formatGateStatus(status) {
  const key = typeof status === "string" ? status.trim().toUpperCase() : "";
  if (Object.prototype.hasOwnProperty.call(GATE_STATUS_META, key)) {
    const meta = GATE_STATUS_META[key];
    return {
      ...meta,
      ariaLabel: `${meta.label}: ${meta.description}`,
    };
  }
  const label = formatStatusLabel(key || "UNKNOWN");
  return {
    status: key || "UNKNOWN",
    label,
    icon: "?",
    tone: "unknown",
    description: "Gate status is not recognized.",
    ariaLabel: `${label}: Gate status is not recognized.`,
  };
}

export function formatVerificationLevel(level) {
  const key = typeof level === "string" ? level.trim().toUpperCase() : "";
  if (Object.prototype.hasOwnProperty.call(VERIFICATION_META, key)) {
    const meta = VERIFICATION_META[key];
    return {
      ...meta,
      ariaLabel: `${meta.label}: ${meta.description} ${meta.limitation}`,
    };
  }
  return {
    level: key || "UNKNOWN",
    label: formatStatusLabel(key || "UNKNOWN"),
    icon: "?",
    limitation: "Verification level is not recognized.",
    description: "Verification level is not recognized.",
    ariaLabel: "Verification level is not recognized.",
  };
}

export function formatStatusLabel(status, fallback = "Unknown") {
  if (typeof status !== "string" || !status.trim()) {
    return fallback;
  }
  const key = status.trim().toUpperCase();
  if (Object.prototype.hasOwnProperty.call(STATUS_LABELS, key)) {
    return STATUS_LABELS[key];
  }
  const words = key.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  if (!words) {
    return fallback;
  }
  return words.replace(/\b[a-z]/g, (letter) => letter.toUpperCase());
}

export function getLimitationLabel(kind) {
  if (typeof kind !== "string" || !kind.trim()) {
    return "";
  }
  const key = kind.trim().toLowerCase().replace(/[-\s]+/g, "_");
  if (Object.prototype.hasOwnProperty.call(LIMITATION_LABELS, key)) {
    return LIMITATION_LABELS[key];
  }
  return "";
}

export default {
  ACTIVE_NOT_LIVENESS_LIMITATION,
  DERIVED_AUTHORITY_LIMITATION,
  FRESHNESS_LIMITATION,
  FRESHNESS_META,
  FRESHNESS_REASON_LABELS,
  FRESHNESS_STATES,
  GATE_STATUS_META,
  LIGHTWEIGHT_LIMITATION,
  LIMITATION_LABELS,
  PROTOCOL_PARENTAGE_LIMITATION,
  STATUS_LABELS,
  VERIFIED_LIMITATION,
  VERIFICATION_META,
  escapeHtml,
  formatDisplayText,
  formatFreshness,
  formatFreshnessReason,
  formatGateStatus,
  formatRelativeAge,
  formatStatusLabel,
  formatUtcTimestamp,
  formatVerificationLevel,
  getActiveNotLivenessLimitation,
  getFreshnessLimitation,
  getFreshnessMeta,
  getLimitationLabel,
  parseTimestamp,
  redactDisplayText,
  redactSessionValue,
};
