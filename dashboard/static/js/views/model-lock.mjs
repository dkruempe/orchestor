/**
 * Phase 2 model-lock view and shared views-b helpers.
 *
 * Consumes `GET /api/projects/{projectId}/model-lock` through the injected
 * read-only API client and renders lock identity, canonical consistency,
 * runtime coverage, migrations, violations/remediation, limitations and the
 * dispatch-level-not-provider-attestation qualification. A missing lock is
 * rendered as a degraded UNKNOWN state. All state strings are rendered as
 * inert text through `dom.mjs`; token paths/hashes/values and raw session ids
 * are never rendered. No mutation controls exist.
 *
 * This module also exports the small shared helper set reused by
 * `views/agents.mjs` and `views/delegations.mjs` (the views-b group owns only
 * these three modules).
 */
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import {
  buildProjectApiPath,
  captureFocusKey,
  cleanText,
  formatScalar,
  formatTimestamp,
  getStatusPresentation,
  getVerificationPresentation,
  isPlainObject,
  normalizeViewError,
  renderBadgeRow,
  renderDefinitionList,
  renderLinkNav,
  renderStatusBadge,
  renderStatusPanel,
  renderTextList,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
} from "./projects.mjs";

export const VIEW_STYLESHEET = "/static/css/views-b.css";
export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

export const MODEL_LOCK_API_SUFFIX = "/model-lock";

// --------------------------------------------------------------------------- shared views-b helpers

/**
 * Load the views-b stylesheet through the injected styles.mjs loader.
 *
 * @param {object} [context]
 * @param {Document} [doc]
 * @returns {Promise<unknown>}
 */
export function ensureViewsBStylesheet(context = {}, doc) {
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

export function toNonNegativeInteger(value) {
  if (typeof value === "number" && Number.isFinite(value) && value >= 0) {
    return Math.floor(value);
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const parsed = Number.parseInt(value.trim(), 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
  }
  return 0;
}

export function cleanStringList(value, maxLength = 600) {
  if (!Array.isArray(value)) {
    return [];
  }
  const result = [];
  for (const item of value) {
    if (typeof item === "string" || typeof item === "number" || typeof item === "boolean") {
      const text = cleanText(item, { fallback: "", maxLength });
      if (text) {
        result.push(text);
      }
    }
  }
  return result;
}

export function dedupeStrings(values) {
  const seen = new Set();
  const result = [];
  for (const value of values) {
    if (typeof value !== "string" || !value || seen.has(value)) {
      continue;
    }
    seen.add(value);
    result.push(value);
  }
  return result;
}

/**
 * Format an opaque session reference. Never returns a raw session id: values
 * beginning with `ses_` become `ses_<redacted>`, any other non-empty value
 * becomes `<redacted-session>`, and empty/null becomes an em dash.
 *
 * @param {unknown} value
 * @returns {string}
 */
export function formatSessionRef(value) {
  if (value === null || value === undefined || value === "") {
    return "—";
  }
  if (typeof value !== "string") {
    return "<redacted-session>";
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return "—";
  }
  const redacted = formatCore.redactSessionValue(trimmed);
  return redacted || "—";
}

/**
 * Build recovery links scoped to the current project and optional extra views.
 *
 * @param {unknown} projectId
 * @param {Array<{view: string, label?: string}>} [extraViews]
 * @returns {Array<{label: string, href: string}>}
 */
export function buildRecoveryLinks(projectId, extraViews = []) {
  const links = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (routesCore.isValidProjectId(projectId)) {
    links.push({
      label: "Project overview",
      href: routesCore.projectViewHref(projectId, "overview"),
    });
    for (const entry of Array.isArray(extraViews) ? extraViews : []) {
      if (!entry || typeof entry !== "object" || !routesCore.isKnownView(entry.view)) {
        continue;
      }
      links.push({
        label: cleanText(entry.label, {
          fallback: routesCore.getViewLabel(entry.view),
          maxLength: 80,
        }),
        href: routesCore.projectViewHref(projectId, entry.view),
      });
    }
  }
  return links;
}

/**
 * Create a read-only refetch/retry control (type=button, no mutation).
 *
 * @param {Document} doc
 * @param {object} [options]
 * @returns {Element}
 */
export function createRetryAction(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const label = cleanText(opts.label, { fallback: "Retry", maxLength: 80 }) || "Retry";
  const role = opts.role === "retry" || opts.role === "refetch" ? opts.role : "refetch";
  const attrs = { type: "button", "data-role": role };
  if (typeof opts.focusKey === "string" && opts.focusKey) {
    attrs["data-focus-key"] = cleanText(opts.focusKey, { fallback: "", maxLength: 160 });
  }
  if (opts.disabled === true) {
    attrs.disabled = true;
  }
  const createOptions = {
    className: "vb-action",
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

/**
 * Render a scoped section with an accessible heading/label relationship.
 *
 * @param {Document} doc
 * @param {string} id
 * @param {string} heading
 * @param {Array|Element|string} children
 * @param {object} [options]
 * @returns {Element}
 */
export function renderGroupSection(doc, id, heading, children, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const headingId = cleanText(id, { fallback: "vb-section-heading", maxLength: 80 });
  const section = domCore.createElement(
    "section",
    {
      className: `view-section vb-section${opts.className ? ` ${cleanText(opts.className, { fallback: "", maxLength: 80 })}` : ""}`,
      attrs: {
        "aria-labelledby": headingId,
        ...(opts.role ? { "data-role": cleanText(opts.role, { fallback: "section", maxLength: 80 }) } : {}),
      },
    },
    doc,
  );
  domCore.appendChildren(
    section,
    [
      domCore.createElement("h3", {
        attrs: { id: headingId },
        text: cleanText(heading, { fallback: "", maxLength: 120 }),
      }, doc),
    ],
    doc,
  );
  if (opts.description) {
    domCore.appendChildren(
      section,
      [domCore.createElement("p", {
        className: "section-note",
        text: cleanText(opts.description, { fallback: "", maxLength: 500 }),
      }, doc)],
      doc,
    );
  }
  domCore.appendChildren(section, Array.isArray(children) ? children : [children], doc);
  return section;
}

/**
 * Render the shared view header (h2 + project line + badges + notes).
 *
 * @param {Document} doc
 * @param {object} options
 * @returns {Element}
 */
export function renderGroupHeader(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const header = domCore.createElement("header", { className: "view-header" }, doc);
  const headingId = cleanText(opts.headingId, { fallback: "", maxLength: 80 });
  domCore.appendChildren(
    header,
    [
      domCore.createElement("h2", {
        attrs: headingId ? { id: headingId } : {},
        text: cleanText(opts.title, { fallback: "View", maxLength: 120 }),
      }, doc),
    ],
    doc,
  );
  if (opts.projectLine) {
    domCore.appendChildren(
      header,
      [domCore.createElement("p", {
        className: "project-id-line",
        text: cleanText(opts.projectLine, { fallback: "", maxLength: 300 }),
      }, doc)],
      doc,
    );
  }
  if (Array.isArray(opts.badges) && opts.badges.length > 0) {
    const row = renderBadgeRow(doc, opts.badges, {
      role: opts.badgeRole || "view-badges",
    });
    if (row) {
      domCore.appendChildren(header, [row], doc);
    }
  }
  if (opts.intro) {
    domCore.appendChildren(
      header,
      [domCore.createElement("p", {
        className: "view-intro",
        text: cleanText(opts.intro, { fallback: "", maxLength: 600 }),
      }, doc)],
      doc,
    );
  }
  for (const note of Array.isArray(opts.notes) ? opts.notes : (opts.note ? [opts.note] : [])) {
    const text = cleanText(note, { fallback: "", maxLength: 500 });
    if (text) {
      domCore.appendChildren(
        header,
        [domCore.createElement("p", {
          className: "limitation-note",
          text,
        }, doc)],
        doc,
      );
    }
  }
  return header;
}

/**
 * Render a verification level badge with an adjacent dispatch-level
 * qualification for VERIFIED levels.
 *
 * @param {Document} doc
 * @param {unknown} level
 * @param {object} [options]
 * @returns {Element}
 */
export function renderVerificationSurface(doc, level, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const presentation = getVerificationPresentation(level);
  const wrapper = domCore.createElement(
    "div",
    {
      className: "vb-verification",
      attrs: {
        "data-role": cleanText(opts.role, { fallback: "verification", maxLength: 80 }),
        "data-verification-level": presentation.level,
      },
    },
    doc,
  );
  const badge = renderStatusBadge(doc, {
    key: `verification:${presentation.level}`,
    label: presentation.label,
    icon: presentation.icon,
    tone: presentation.tone,
    description: presentation.description,
  });
  domCore.appendChildren(wrapper, [badge], doc);
  const limitationText =
    typeof opts.limitation === "string" && opts.limitation
      ? opts.limitation
      : presentation.limitation;
  const showLimitation =
    opts.includeLimitation !== false &&
    (presentation.level === "VERIFIED" || opts.alwaysLimitation === true);
  if (showLimitation && limitationText) {
    domCore.appendChildren(
      wrapper,
      [domCore.createElement("span", {
        className: "vb-inline-limitation",
        attrs: { "data-limitation": "verified-dispatch" },
        text: cleanText(limitationText, { fallback: "", maxLength: 400 }),
      }, doc)],
      doc,
    );
  }
  return wrapper;
}

/**
 * Render a freshness surface with state (text + icon + aria), reason,
 * last-evidence timestamp and the adjacent ACTIVE-not-liveness limitation.
 *
 * @param {Document} doc
 * @param {object} freshness
 * @param {object} [options]
 * @returns {Element}
 */
export function renderFreshnessBlock(doc, freshness, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const formatted = formatCore.formatFreshness(freshness, {
    now: opts.now,
    includeLimitation: true,
  });
  const container = domCore.createElement(
    "div",
    {
      className: `vb-freshness tone-${formatted.tone}`,
      attrs: {
        "data-role": cleanText(opts.role, { fallback: "freshness", maxLength: 80 }),
        "data-freshness-state": formatted.state,
        "data-tone": formatted.tone,
      },
    },
    doc,
  );
  const badge = domCore.createElement(
    "span",
    {
      className: `status-badge vb-badge tone-${formatted.tone}`,
      attrs: {
        "data-status": formatted.state,
        "data-tone": formatted.tone,
        role: "img",
        "aria-label": cleanText(formatted.ariaLabel, { fallback: formatted.label, maxLength: 700 }),
      },
    },
    doc,
  );
  const icon = domCore.createElement(
    "span",
    {
      className: "status-icon",
      attrs: { "aria-hidden": "true" },
      text: cleanText(formatted.icon, { fallback: "?", maxLength: 8 }),
    },
    doc,
  );
  const label = domCore.createElement(
    "span",
    {
      className: "status-label",
      text: cleanText(formatted.label, { fallback: formatted.state, maxLength: 80 }),
    },
    doc,
  );
  domCore.appendChildren(badge, [icon, " ", label], doc);
  const reason = domCore.createElement("p", {
    className: "vb-freshness-reason",
    text: `Reason: ${cleanText(formatted.reason, { fallback: "No reason provided.", maxLength: 240 })}`,
  }, doc);
  const evidence = domCore.createElement("p", {
    className: "vb-freshness-evidence",
    text: cleanText(formatted.evidenceLabel, { fallback: "No evidence timestamp", maxLength: 240 }),
  }, doc);
  const limitation = domCore.createElement("p", {
    className: "vb-freshness-limitation",
    text: cleanText(
      formatted.limitation || formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
      { fallback: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION, maxLength: 400 },
    ),
  }, doc);
  domCore.appendChildren(container, [badge, reason, evidence, limitation], doc);
  return container;
}

/**
 * Render an accessible error/degraded panel with a sanitized error code and an
 * optional read-only refetch action.
 *
 * @param {Document} doc
 * @param {object} [options]
 * @returns {Element}
 */
export function renderErrorPanel(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(opts.error);
  const kind = opts.forceKind || (info.degraded ? "degraded" : "error");
  const panel = renderStatusPanel(doc, kind, {
    title: cleanText(opts.title, {
      fallback: info.degraded ? "View unavailable (degraded)" : "Unable to load view",
      maxLength: 180,
    }),
    detail: cleanText(opts.detail || info.message, { fallback: "", maxLength: 600 }),
    errorCode: info.code,
    limitation: cleanText(opts.limitation, { fallback: "", maxLength: 500 }),
    recoveryLinks: Array.isArray(opts.recoveryLinks) ? opts.recoveryLinks : [],
  });
  if (typeof opts.onRetry === "function") {
    domCore.appendChildren(
      panel,
      [createRetryAction(doc, {
        label: opts.retryLabel || "Retry load",
        role: opts.retryRole || "refetch",
        focusKey: opts.retryFocusKey || "refetch",
        onClick: opts.onRetry,
      })],
      doc,
    );
  }
  return panel;
}

/**
 * Render a refresh-degraded/failed notice while retaining previously loaded
 * view content.
 *
 * @param {Document} doc
 * @param {object} [options]
 * @returns {Element}
 */
export function renderRefreshNotice(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(opts.error);
  return renderErrorPanel(doc, {
    error: opts.error,
    forceKind: info.degraded ? "degraded" : "error",
    title: opts.title || (info.degraded ? "Refresh degraded" : "Refresh failed"),
    detail: opts.detail || info.message,
    limitation: opts.limitation || "",
    recoveryLinks: Array.isArray(opts.recoveryLinks) ? opts.recoveryLinks : [],
    onRetry: opts.onRetry,
    retryLabel: opts.retryLabel,
    retryRole: opts.retryRole,
    retryFocusKey: opts.retryFocusKey,
  });
}

/**
 * Render a list of violations with remediation details.
 *
 * @param {Document} doc
 * @param {Array<object>} violations
 * @param {object} [options]
 * @returns {Element}
 */
export function renderViolationList(doc, violations, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const list = Array.isArray(violations) ? violations : [];
  if (list.length === 0) {
    return domCore.createElement("p", {
      className: "empty-message",
      text: cleanText(opts.emptyText, { fallback: "No violations recorded.", maxLength: 240 }),
    }, doc);
  }
  const ul = domCore.createElement(
    "ul",
    {
      className: "vb-list",
      attrs: { "aria-label": cleanText(opts.ariaLabel, { fallback: "Violations", maxLength: 120 }) },
    },
    doc,
  );
  for (const violation of list) {
    if (!isPlainObject(violation)) {
      continue;
    }
    const li = domCore.createElement(
      "li",
      {
        className: "vb-record",
        attrs: { "data-role": "violation-item" },
      },
      doc,
    );
    const status = getStatusPresentation(violation.status || "UNKNOWN");
    const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
    domCore.appendChildren(
      header,
      [
        domCore.createElement("span", {
          className: "vb-record-title",
          text: cleanText(`${violation.id} — ${violation.kind}`, { fallback: "Violation", maxLength: 220 }),
        }, doc),
        " ",
        renderStatusBadge(doc, {
          key: `violation:${status.status}`,
          label: status.label,
          icon: status.icon,
          tone: status.tone,
          description: `Violation status is ${status.label}.`,
        }),
      ],
      doc,
    );
    const fields = [
      { label: "At", value: violation.at },
      { label: "Lock version", value: violation.lockVersion },
      { label: "Expected model", value: violation.expectedModelId },
      { label: "Actual model", value: violation.actualModelId },
      { label: "Agent", value: violation.agent },
      { label: "Task", value: violation.taskId },
      { label: "Stage", value: violation.stage },
      { label: "Delegation depth", value: violation.delegationDepth },
      { label: "Reason", value: violation.reason },
      { label: "Remediation", value: violation.remediation },
      { label: "Session", value: violation.session },
      { label: "Resolution", value: violation.resolution },
      { label: "Evidence", value: violation.evidence },
      { label: "Resolved at", value: violation.resolvedAt },
    ];
    domCore.appendChildren(
      li,
      [
        header,
        renderDefinitionList(doc, fields, {
          className: "definition-list vb-dl",
          ariaLabel: `Violation ${violation.id} fields`,
        }),
      ],
      doc,
    );
    domCore.appendChildren(ul, [li], doc);
  }
  return ul;
}

// --------------------------------------------------------------------------- model-lock view model

export function modelLockApiPath(projectId) {
  return buildProjectApiPath(projectId, MODEL_LOCK_API_SUFFIX);
}

function normalizeLockViolation(item, index, fallbackStatus) {
  const source = isPlainObject(item) ? item : {};
  return {
    id: cleanText(source.id, { fallback: `Violation ${index + 1}`, maxLength: 80 }),
    at: formatTimestamp(source.at, "Not recorded"),
    lockVersion: formatScalar(source.lock_version, "—"),
    expectedModelId: cleanText(source.expected_model_id, { fallback: "—", maxLength: 200 }),
    actualModelId: cleanText(source.actual_model_id, { fallback: "—", maxLength: 200 }),
    agent: cleanText(source.agent, { fallback: "—", maxLength: 120 }),
    taskId: cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    stage: cleanText(source.stage, { fallback: "—", maxLength: 80 }),
    delegationDepth: formatScalar(source.delegation_depth, "—"),
    kind: cleanText(source.kind, { fallback: "violation", maxLength: 80 }),
    reason: cleanText(source.reason, { fallback: "No reason recorded.", maxLength: 500 }),
    status: cleanText(source.status, { fallback: fallbackStatus, maxLength: 40 }).toUpperCase(),
    remediation: cleanText(source.remediation, {
      fallback: "No remediation recorded.",
      maxLength: 600,
    }),
    session: formatSessionRef(source.session),
    resolution: cleanText(source.resolution, { fallback: "—", maxLength: 500 }),
    evidence: cleanText(source.evidence, { fallback: "—", maxLength: 300 }),
    resolvedAt: formatTimestamp(source.resolved_at, "—"),
  };
}

function normalizeMigration(item, index) {
  const source = isPlainObject(item) ? item : {};
  const versionText =
    source.version === null || source.version === undefined || source.version === ""
      ? "—"
      : formatScalar(source.version, "—");
  return {
    version: versionText,
    fromModelId: cleanText(source.from_model_id, { fallback: "—", maxLength: 200 }),
    toModelId: cleanText(source.to_model_id, { fallback: "—", maxLength: 200 }),
    approvalId: cleanText(source.approval_id, { fallback: "—", maxLength: 80 }),
    authorizedBy: cleanText(source.authorized_by, { fallback: "—", maxLength: 120 }),
    reason: cleanText(source.reason, { fallback: "No reason recorded.", maxLength: 500 }),
    at: formatTimestamp(source.at, "Not recorded"),
    adrId: cleanText(source.adr_id, { fallback: "—", maxLength: 80 }),
    adrFile: cleanText(source.adr_file, { fallback: "—", maxLength: 300 }),
    key: `migration:${index}`,
  };
}

function buildConsistencyModel(raw) {
  const source = isPlainObject(raw) ? raw : null;
  const present = source !== null;
  const presentation = getVerificationPresentation(source ? source.overall : "UNKNOWN");
  const levelsRaw = source && isPlainObject(source.verification_levels)
    ? source.verification_levels
    : {};
  const verificationLevels = Object.keys(levelsRaw)
    .sort()
    .map((key) => ({
      key: cleanText(key, { fallback: "level", maxLength: 80 }),
      value: cleanText(levelsRaw[key], { fallback: "—", maxLength: 600 }),
    }));
  const hasPass = source && typeof source.pass === "boolean";
  const pass = hasPass && source.pass === true;
  return {
    present,
    overall: presentation.level,
    label: presentation.label,
    icon: presentation.icon,
    tone: presentation.tone,
    description: presentation.description,
    limitation: presentation.limitation,
    pass,
    passLabel: hasPass ? (source.pass ? "Pass" : "Fail") : "—",
    passTone: hasPass ? (source.pass ? "pass" : "fail") : "unknown",
    configuredAgents: toNonNegativeInteger(source && source.configured_agents),
    consistentAgents: toNonNegativeInteger(source && source.consistent_agents),
    delegationChecks: toNonNegativeInteger(source && source.delegation_checks),
    verifiedDelegations: toNonNegativeInteger(source && source.verified_delegations),
    configurationVerifiedDelegations: toNonNegativeInteger(
      source && source.configuration_verified_delegations,
    ),
    runtimeObservations: toNonNegativeInteger(source && source.runtime_observations),
    runtimeVerifiedTasks: toNonNegativeInteger(source && source.runtime_verified_tasks),
    tasksWithSessions: toNonNegativeInteger(source && source.tasks_with_sessions),
    runtimeVerifiedReviews: toNonNegativeInteger(source && source.runtime_verified_reviews),
    reviewsWithSessions: toNonNegativeInteger(source && source.reviews_with_sessions),
    tasksWithoutSessions: toNonNegativeInteger(source && source.tasks_without_sessions),
    runtimeCoverage: cleanText(source && source.runtime_coverage, {
      fallback: "Unavailable",
      maxLength: 80,
    }),
    mismatches: toNonNegativeInteger(source && source.mismatches),
    historicalViolations: toNonNegativeInteger(source && source.historical_violations),
    historicalMismatchObservations: toNonNegativeInteger(
      source && source.historical_mismatch_observations,
    ),
    runtimeStatus: cleanText(source && source.runtime_status, {
      fallback: "Unavailable",
      maxLength: 80,
    }),
    runtimeEvidenceSource: cleanText(source && source.runtime_evidence_source, {
      fallback: "Unavailable",
      maxLength: 300,
    }),
    latestMismatch:
      source && source.latest_mismatch !== null && source.latest_mismatch !== undefined
        ? cleanText(source.latest_mismatch, { fallback: "Unavailable", maxLength: 300 })
        : "None",
    verificationLevels,
    limitations: source ? cleanStringList(source.limitations) : [],
  };
}

export function buildModelLockViewModel(data, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const malformed = !isPlainObject(data);
  const source = isPlainObject(data) ? data : {};
  const requestedProjectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const sourceProjectId = routesCore.isValidProjectId(source.project_id) ? source.project_id : null;
  const projectId = sourceProjectId || requestedProjectId;
  const validId = Boolean(projectId);
  const displayId = cleanText(projectId || source.project_id || opts.projectId, {
    fallback: "Unknown project",
    maxLength: 128,
  });

  const statusRaw = cleanText(source.status, { fallback: "", maxLength: 32 }).toUpperCase();
  const degradedReason = cleanText(source.degraded_reason, { fallback: "", maxLength: 120 });
  const status = statusRaw || "UNKNOWN";
  const degraded = malformed || source.degraded === true || status === "UNKNOWN";
  const statusPresentation = getStatusPresentation(status === "OK" ? "OK" : status);
  const missingLock = degraded;
  const missingMessage = missingLock
    ? cleanText(
        degradedReason
          ? `Model lock is unavailable (${degradedReason}). Status is UNKNOWN.`
          : "Model lock is missing or unavailable. Status is UNKNOWN.",
        { fallback: "Model lock is missing or unavailable. Status is UNKNOWN.", maxLength: 300 },
      )
    : "";

  const lock = {
    present: !malformed && source.model_id !== undefined && source.model_id !== null && source.model_id !== "",
    modelId: cleanText(source.model_id, { fallback: "Unavailable", maxLength: 200 }),
    providerId: cleanText(source.provider_id, { fallback: "—", maxLength: 120 }),
    model: cleanText(source.model, { fallback: "—", maxLength: 160 }),
    variant: cleanText(source.variant, { fallback: "—", maxLength: 80 }),
    version: formatScalar(source.version, "—"),
    source: cleanText(source.source, { fallback: "—", maxLength: 120 }),
    createdAt: formatTimestamp(source.created_at, "Not recorded"),
    pluginSha256: cleanText(source.plugin_sha256, { fallback: "—", maxLength: 128 }),
    runtimeEnforcement: cleanText(source.runtime_enforcement, {
      fallback: "Unavailable",
      maxLength: 80,
    }),
  };

  const migrations = Array.isArray(source.migrations)
    ? source.migrations.filter(isPlainObject).map(normalizeMigration)
    : [];
  const consistency = buildConsistencyModel(source.consistency);
  const violationsRaw = isPlainObject(source.violations) ? source.violations : {};
  const open = Array.isArray(violationsRaw.open)
    ? violationsRaw.open.filter(isPlainObject).map((item, index) => normalizeLockViolation(item, index, "OPEN"))
    : [];
  const historical = Array.isArray(violationsRaw.historical)
    ? violationsRaw.historical
        .filter(isPlainObject)
        .map((item, index) => normalizeLockViolation(item, index, "RESOLVED"))
    : [];
  const openCount = Number.isInteger(violationsRaw.open_count) && violationsRaw.open_count >= 0
    ? violationsRaw.open_count
    : open.length;
  const historicalCount =
    Number.isInteger(violationsRaw.historical_count) && violationsRaw.historical_count >= 0
      ? violationsRaw.historical_count
      : historical.length;

  const serverLimitations = cleanStringList(source.limitations);
  const missingLockLimitation =
    "Model lock is missing; lock identity, canonical consistency and runtime coverage cannot be determined (UNKNOWN).";
  const limitations = dedupeStrings([
    ...(missingLock ? [missingLockLimitation] : []),
    ...serverLimitations,
    formatCore.VERIFIED_LIMITATION,
  ]);

  return {
    kind: "model-lock",
    malformed,
    projectId,
    validId,
    displayId,
    status: statusPresentation.status,
    statusLabel: statusPresentation.label,
    statusIcon: statusPresentation.icon,
    statusTone: missingLock && status === "OK" ? "degraded" : statusPresentation.tone,
    statusDescription: missingLock
      ? missingMessage
      : "Model lock is recorded and canonical consistency output is available.",
    degraded,
    degradedReason: degradedReason || (degraded ? "model_lock_missing" : null),
    degradedMessage: missingMessage,
    missingLock,
    lock,
    migrations,
    consistency,
    violations: {
      open,
      historical,
      openCount,
      historicalCount,
    },
    delegationChecksCount: Array.isArray(source.delegation_checks)
      ? source.delegation_checks.length
      : 0,
    limitations,
    verifiedLimitation: formatCore.VERIFIED_LIMITATION,
    authorityLimitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
  };
}

// --------------------------------------------------------------------------- DOM rendering

function renderMigrationList(doc, migrations) {
  if (!Array.isArray(migrations) || migrations.length === 0) {
    return domCore.createElement("p", {
      className: "empty-message",
      text: "No model migrations recorded.",
    }, doc);
  }
  const ul = domCore.createElement(
    "ul",
    { className: "vb-list", attrs: { "aria-label": "Model lock migrations" } },
    doc,
  );
  for (const migration of migrations) {
    if (!isPlainObject(migration)) {
      continue;
    }
    const li = domCore.createElement(
      "li",
      { className: "vb-record", attrs: { "data-role": "migration-item" } },
      doc,
    );
    const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
    domCore.appendChildren(
      header,
      [domCore.createElement("span", {
        className: "vb-record-title",
        text: `Migration version ${migration.version}`,
      }, doc)],
      doc,
    );
    domCore.appendChildren(
      li,
      [
        header,
        renderDefinitionList(
          doc,
          [
            { label: "Version", value: migration.version },
            { label: "From model", value: migration.fromModelId },
            { label: "To model", value: migration.toModelId },
            { label: "Approval", value: migration.approvalId },
            { label: "Authorized by", value: migration.authorizedBy },
            { label: "Reason", value: migration.reason },
            { label: "At", value: migration.at },
            { label: "ADR id", value: migration.adrId },
            { label: "ADR file", value: migration.adrFile },
          ],
          { className: "definition-list vb-dl", ariaLabel: `Migration ${migration.version} fields` },
        ),
      ],
      doc,
    );
    domCore.appendChildren(ul, [li], doc);
  }
  return ul;
}

export function renderModelLockView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildModelLockViewModel({}, opts);
  const section = domCore.createElement(
    "section",
    {
      className: `views-b model-lock-view${safeModel.degraded ? " is-degraded" : ""}`,
      attrs: {
        "data-role": "model-lock-view",
        "data-state": safeModel.degraded ? "degraded" : "ok",
        "data-lock-status": safeModel.status,
        "aria-labelledby": "model-lock-view-heading",
      },
    },
    doc,
  );

  const badges = [
    {
      key: `lock-status:${safeModel.status}`,
      label: safeModel.statusLabel,
      icon: safeModel.statusIcon,
      tone: safeModel.statusTone,
      description: safeModel.statusDescription,
    },
  ];
  if (safeModel.consistency.present) {
    badges.push({
      key: `consistency:${safeModel.consistency.overall}`,
      label: safeModel.consistency.label,
      icon: safeModel.consistency.icon,
      tone: safeModel.consistency.tone,
      description: safeModel.consistency.description,
    });
  }
  if (safeModel.degraded) {
    badges.push({
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: safeModel.degradedMessage,
    });
  }
  domCore.appendChildren(
    section,
    [
      renderGroupHeader(doc, {
        headingId: "model-lock-view-heading",
        title: "Model lock",
        projectLine: `Project: ${safeModel.displayId}`,
        badges,
        badgeRole: "model-lock-badges",
        notes: [safeModel.verifiedLimitation],
      }),
    ],
    doc,
  );

  if (safeModel.degraded) {
    const banner = domCore.createElement(
      "section",
      {
        className: "degraded-banner vb-degraded tone-degraded",
        attrs: {
          "data-role": "degraded-indicator",
          "data-degraded-reason": safeModel.degradedReason || "unknown",
          role: "status",
          "aria-live": "polite",
        },
      },
      doc,
    );
    domCore.appendChildren(
      banner,
      [
        renderStatusBadge(doc, {
          key: "degraded",
          label: "Degraded (UNKNOWN)",
          icon: "⚠",
          tone: "degraded",
          description: safeModel.degradedMessage,
        }),
        " ",
        domCore.createElement("span", { text: safeModel.degradedMessage }, doc),
      ],
      doc,
    );
    domCore.appendChildren(section, [banner], doc);
  }

  // Lock identity.
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "model-lock-identity-heading",
        "Lock identity",
        [
          renderDefinitionList(
            doc,
            [
              { label: "Locked model", value: safeModel.lock.modelId },
              { label: "Provider", value: safeModel.lock.providerId },
              { label: "Model", value: safeModel.lock.model },
              { label: "Variant", value: safeModel.lock.variant },
              { label: "Lock version", value: safeModel.lock.version },
              { label: "Source", value: safeModel.lock.source },
              { label: "Created", value: safeModel.lock.createdAt },
              { label: "Plugin SHA-256 (integrity fingerprint)", value: safeModel.lock.pluginSha256 },
              { label: "Runtime enforcement", value: safeModel.lock.runtimeEnforcement },
            ],
            { className: "definition-list vb-dl", ariaLabel: "Model lock identity fields" },
          ),
        ],
        { role: "model-lock-identity" },
      ),
    ],
    doc,
  );

  // Canonical consistency, coverage, runtime status, agent counts and errors.
  const consistency = safeModel.consistency;
  const consistencyChildren = [];
  if (!consistency.present) {
    consistencyChildren.push(
      domCore.createElement("p", {
        className: "empty-message",
        text: "Canonical consistency data is not available for this project.",
      }, doc),
      domCore.createElement("p", {
        className: "limitation-note",
        attrs: { "data-limitation": "verified-dispatch" },
        text: safeModel.verifiedLimitation,
      }, doc),
    );
  } else {
    const badgeRow = renderBadgeRow(
      doc,
      [
        {
          key: `consistency:${consistency.overall}`,
          label: consistency.label,
          icon: consistency.icon,
          tone: consistency.tone,
          description: consistency.description,
        },
      ],
      { role: "model-consistency-badge" },
    );
    if (badgeRow) {
      consistencyChildren.push(badgeRow);
    }
    consistencyChildren.push(
      domCore.createElement("p", {
        className: "limitation-note",
        attrs: { "data-limitation": "verified-dispatch" },
        text: safeModel.verifiedLimitation,
      }, doc),
    );
    consistencyChildren.push(domCore.createElement("h4", { text: "Consistency summary" }, doc));
    consistencyChildren.push(
      renderDefinitionList(
        doc,
        [
          { label: "Overall consistency", value: consistency.label },
          { label: "Consistency pass", value: consistency.passLabel },
          { label: "Configured agents", value: String(consistency.configuredAgents) },
          { label: "Consistent agents", value: String(consistency.consistentAgents) },
          { label: "Delegation checks", value: String(consistency.delegationChecks) },
          { label: "Verified delegations", value: String(consistency.verifiedDelegations) },
          {
            label: "Configuration-verified delegations",
            value: String(consistency.configurationVerifiedDelegations),
          },
          { label: "Delegation checks listed", value: String(safeModel.delegationChecksCount) },
          { label: "Mismatches", value: String(consistency.mismatches) },
          { label: "Historical violations", value: String(consistency.historicalViolations) },
          {
            label: "Historical mismatch observations",
            value: String(consistency.historicalMismatchObservations),
          },
          { label: "Latest mismatch", value: consistency.latestMismatch },
        ],
        { className: "definition-list vb-dl", ariaLabel: "Model consistency summary fields" },
      ),
    );
    consistencyChildren.push(
      domCore.createElement("h4", { text: "Runtime coverage and status" }, doc),
    );
    consistencyChildren.push(
      renderDefinitionList(
        doc,
        [
          { label: "Runtime coverage", value: consistency.runtimeCoverage },
          { label: "Runtime status", value: consistency.runtimeStatus },
          { label: "Runtime evidence source", value: consistency.runtimeEvidenceSource },
          { label: "Runtime observations", value: String(consistency.runtimeObservations) },
          { label: "Runtime verified tasks", value: String(consistency.runtimeVerifiedTasks) },
          { label: "Tasks with sessions", value: String(consistency.tasksWithSessions) },
          { label: "Runtime verified reviews", value: String(consistency.runtimeVerifiedReviews) },
          { label: "Reviews with sessions", value: String(consistency.reviewsWithSessions) },
          { label: "Tasks without sessions", value: String(consistency.tasksWithoutSessions) },
        ],
        { className: "definition-list vb-dl", ariaLabel: "Model runtime coverage fields" },
      ),
    );
    consistencyChildren.push(domCore.createElement("h4", { text: "Verification levels" }, doc));
    if (consistency.verificationLevels.length > 0) {
      consistencyChildren.push(
        renderDefinitionList(
          doc,
          consistency.verificationLevels.map((entry) => ({
            label: entry.key,
            value: entry.value,
          })),
          { className: "definition-list vb-dl", ariaLabel: "Model verification level explanations" },
        ),
      );
    } else {
      consistencyChildren.push(domCore.createElement("p", {
        className: "empty-message",
        text: "No verification level explanations reported.",
      }, doc));
    }
    consistencyChildren.push(
      domCore.createElement("h4", { text: "Model consistency limitations" }, doc),
    );
    consistencyChildren.push(
      renderTextList(doc, consistency.limitations, {
        emptyText: "No model consistency limitations reported.",
        ariaLabel: "Model consistency limitations",
        className: "text-list vb-text-list",
      }),
    );
  }
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "model-lock-consistency-heading",
        "Canonical consistency and coverage",
        consistencyChildren,
        {
          role: "model-lock-consistency",
          description:
            "Read-only orchctl model consistency output; VERIFIED is dispatch-level, not provider-side attestation.",
        },
      ),
    ],
    doc,
  );

  // Migrations.
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "model-lock-migrations-heading",
        "Migrations",
        [renderMigrationList(doc, safeModel.migrations)],
        { role: "model-lock-migrations" },
      ),
    ],
    doc,
  );

  // Violations and remediation.
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "model-lock-violations-heading",
        "Violations and remediation",
        [
          domCore.createElement("p", {
            className: "section-note",
            text: `Open violations: ${safeModel.violations.openCount}. Historical violations: ${safeModel.violations.historicalCount}.`,
          }, doc),
          domCore.createElement("h4", {
            text: `Open violations (${safeModel.violations.openCount})`,
          }, doc),
          renderViolationList(doc, safeModel.violations.open, {
            emptyText: "No open model-lock violations.",
            ariaLabel: "Open model-lock violations",
          }),
          domCore.createElement("h4", {
            text: `Historical violations (${safeModel.violations.historicalCount})`,
          }, doc),
          renderViolationList(doc, safeModel.violations.historical, {
            emptyText: "No historical model-lock violations.",
            ariaLabel: "Historical model-lock violations",
          }),
        ],
        { role: "model-lock-violations" },
      ),
    ],
    doc,
  );

  // Limitations.
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "model-lock-limitations-heading",
        "Limitations",
        [
          renderTextList(doc, safeModel.limitations, {
            emptyText: "No limitations reported.",
            ariaLabel: "Model lock limitations",
            className: "text-list vb-text-list",
          }),
        ],
        { role: "model-lock-limitations" },
      ),
    ],
    doc,
  );

  // Related project views.
  if (safeModel.validId) {
    const links = [
      { view: "model-lock", isActive: true },
      { view: "health" },
      { view: "delegations" },
      { view: "agents" },
      { view: "overview" },
    ]
      .filter((entry) => routesCore.isKnownView(entry.view))
      .map((entry) => ({
        label: routesCore.getViewLabel(entry.view),
        href: routesCore.projectViewHref(safeModel.projectId, entry.view),
        view: entry.view,
        isActive: entry.isActive === true,
        focusKey: `vb:model-lock:view:${entry.view}`,
      }));
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, links, {
          ariaLabel: "Model lock related project views",
          role: "model-lock-links",
          heading: "Related views",
          className: "view-links vb-links",
        }),
      ],
      doc,
    );
  }

  return section;
}

export function renderModelLockLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading model lock",
    detail: `Reading model lock, consistency and violations${suffix} from the local read-only API.`,
  });
}

export function renderModelLockError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  return renderErrorPanel(doc, {
    error,
    forceKind: info.degraded ? "degraded" : "error",
    title: info.degraded ? "Model lock unavailable (degraded)" : "Unable to load model lock",
    detail: info.message,
    limitation: formatCore.VERIFIED_LIMITATION,
    recoveryLinks: buildRecoveryLinks(projectId, [
      { view: "health", label: "Project health" },
      { view: "delegations", label: "Delegations" },
    ]),
    onRetry: opts.onRetry,
    retryLabel: "Refetch model lock",
    retryRole: "refetch",
    retryFocusKey: "vb:model-lock:refetch",
  });
}

// --------------------------------------------------------------------------- mount

export async function mount(container, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const doc =
    (container && container.ownerDocument) ||
    ctx.document ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!container || !doc) {
    throw new Error("Model lock view requires a container and document.");
  }
  const apiGet = resolveApiGet(ctx);
  const projectId = resolveProjectId(ctx);
  const state = {
    destroyed: false,
    generation: 0,
    previousModel: null,
    initialResult: null,
  };

  void ensureViewsBStylesheet(ctx, doc);

  function updateRevision(revision) {
    if (!revision || typeof revision !== "string") {
      return;
    }
    const updater =
      typeof ctx.updateViewState === "function"
        ? ctx.updateViewState
        : ctx.stateStore && typeof ctx.stateStore.updateViewState === "function"
          ? (patch) => ctx.stateStore.updateViewState("model-lock", patch)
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

  if (!projectId) {
    const invalid = {
      code: "invalid_project_id",
      message: "Project id is invalid or not allowed.",
      status: 0,
    };
    replaceContainer(container, [
      renderModelLockError(doc, invalid, { projectId: null, onRetry: null }),
    ]);
    return {
      refresh: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      retry: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      unmount() {
        state.destroyed = true;
      },
      getModel: () => null,
    };
  }

  const apiPath = modelLockApiPath(projectId);

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderModelLockLoading(doc, projectId)]);
    }
    try {
      const data = await apiGet(apiPath);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      if (!isPlainObject(data)) {
        const shapeError = new Error("Model lock response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildModelLockViewModel(data, { projectId, now: ctx.now });
      state.previousModel = model;
      replaceContainer(container, [renderModelLockView(doc, model, { now: ctx.now })]);
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      if (typeof opts.revision === "string") {
        updateRevision(opts.revision);
      }
      return { ok: true, model };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      if (state.previousModel) {
        replaceContainer(container, [
          renderRefreshNotice(doc, {
            error: { code: info.code, message: info.message, status: info.status },
            title: info.degraded ? "Model lock refresh degraded" : "Model lock refresh failed",
            detail: `${info.message} Showing previously loaded model lock data.`,
            limitation: formatCore.VERIFIED_LIMITATION,
            recoveryLinks: buildRecoveryLinks(projectId, [
              { view: "health", label: "Project health" },
            ]),
            onRetry: () => load({ showLoading: false, focusKey: "vb:model-lock:refetch" }),
            retryLabel: "Refetch model lock",
            retryRole: "refetch",
            retryFocusKey: "vb:model-lock:refetch",
          }),
          renderModelLockView(doc, state.previousModel, { now: ctx.now }),
        ]);
      } else {
        replaceContainer(container, [
          renderModelLockError(doc, error, {
            projectId,
            onRetry: () => load({ focusKey: "vb:model-lock:refetch" }),
          }),
        ]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      return { ok: false, error: info };
    }
  }

  state.initialResult = await load({ showLoading: true, revision: ctx.revision });

  return {
    refresh(info = {}) {
      if (state.destroyed) {
        return Promise.resolve({ ok: false, reason: "unmounted" });
      }
      const focusKey = captureFocusKey(container, doc);
      const revision = info && typeof info.revision === "string" ? info.revision : null;
      if (revision) {
        updateRevision(revision);
      }
      return load({ showLoading: false, focusKey, revision });
    },
    retry() {
      return load({ showLoading: false, focusKey: captureFocusKey(container, doc) });
    },
    unmount() {
      state.destroyed = true;
      state.generation += 1;
    },
    getModel() {
      return state.previousModel;
    },
    lastResult: state.initialResult,
  };
}

export default {
  MODEL_LOCK_API_SUFFIX,
  VIEW_MODULE_STYLESHEET,
  VIEW_STYLESHEET,
  buildConsistencyModel,
  buildModelLockViewModel,
  buildRecoveryLinks,
  cleanStringList,
  createRetryAction,
  dedupeStrings,
  ensureViewsBStylesheet,
  formatSessionRef,
  modelLockApiPath,
  mount,
  renderErrorPanel,
  renderFreshnessBlock,
  renderGroupHeader,
  renderGroupSection,
  renderModelLockError,
  renderModelLockLoading,
  renderModelLockView,
  renderRefreshNotice,
  renderVerificationSurface,
  renderViolationList,
  styles,
  toNonNegativeInteger,
};
