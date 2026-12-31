/**
 * Phase 2 project health view.
 *
 * Consumes `GET /api/projects/{projectId}/health` through the injected
 * read-only API client and renders validation errors/warnings, canonical model
 * consistency, blockers/approvals/open blocking findings, freshness rows with
 * state + reason + last-evidence timestamp, engine cache/refreshing metadata,
 * next actions, limitations and a safe read-only refetch control.
 *
 * All state strings are rendered via `dom.mjs` text/attribute helpers; no
 * markup-string sinks or mutation controls exist.
 */
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import {
  VIEW_STYLESHEET,
  buildFreshnessSummaryRows,
  buildProjectApiPath,
  captureFocusKey,
  cleanText,
  createRetryButton,
  ensureViewStylesheet,
  formatScalar,
  formatTimestamp,
  getStatusPresentation,
  getVerificationPresentation,
  isPlainObject,
  normalizeViewError,
  renderBadgeRow,
  renderDefinitionList,
  renderFreshnessSummarySection,
  renderLinkNav,
  renderNotice,
  renderStatGrid,
  renderStatusBadge,
  renderStatusPanel,
  renderTextList,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
} from "./projects.mjs";

export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

const HEALTH_RETRY_LABEL = "Refetch health";
const HEALTH_RETRY_ROLE = "refetch";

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

function toNumberOrText(value, fallback = "—") {
  if (typeof value === "number" && Number.isFinite(value)) {
    return String(value);
  }
  if (typeof value === "boolean") {
    return value ? "Yes" : "No";
  }
  return formatScalar(value, fallback);
}

function cleanStringList(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  const result = [];
  for (const item of value) {
    if (typeof item === "string" || typeof item === "number" || typeof item === "boolean") {
      const text = cleanText(item, { fallback: "", maxLength: 600 });
      if (text) {
        result.push(text);
      }
    }
  }
  return result;
}

function dedupeStrings(values) {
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

export function projectHealthApiPath(projectId) {
  return buildProjectApiPath(projectId, "/health");
}

function normalizeBlocker(item, index) {
  const source = isPlainObject(item) ? item : {};
  const status = getStatusPresentation(source.status || "UNKNOWN");
  return {
    id: cleanText(source.id, { fallback: `Blocker ${index + 1}`, maxLength: 80 }),
    type: cleanText(source.type, { fallback: "Unknown type", maxLength: 80 }),
    description: cleanText(source.description, { fallback: "No description recorded.", maxLength: 500 }),
    status: status.status,
    statusLabel: status.label,
    statusIcon: status.icon,
    statusTone: status.tone,
    createdAt: formatTimestamp(source.created_at),
    resolution: cleanText(source.resolution, { fallback: "", maxLength: 500 }),
    resolvedAt: formatTimestamp(source.resolved_at, "—"),
  };
}

function normalizeApproval(item, index) {
  const source = isPlainObject(item) ? item : {};
  const status = getStatusPresentation(source.status || "UNKNOWN");
  return {
    id: cleanText(source.id, { fallback: `Approval ${index + 1}`, maxLength: 80 }),
    action: cleanText(source.action, { fallback: "Unknown action", maxLength: 100 }),
    status: status.status,
    statusLabel: status.label,
    statusIcon: status.icon,
    statusTone: status.tone,
    details: cleanText(source.details, { fallback: "No details recorded.", maxLength: 500 }),
    requestedAt: formatTimestamp(source.requested_at),
    grantedBy: cleanText(source.granted_by, { fallback: "—", maxLength: 120 }),
    newModel: cleanText(source.new_model, { fallback: "—", maxLength: 200 }),
    decidedAt: formatTimestamp(source.decided_at, "—"),
  };
}

function normalizeFinding(item, index) {
  const source = isPlainObject(item) ? item : {};
  const status = getStatusPresentation(source.status || "UNKNOWN");
  const severity = cleanText(source.severity, { fallback: "Unknown severity", maxLength: 40 });
  return {
    id: cleanText(source.id, { fallback: `Finding ${index + 1}`, maxLength: 80 }),
    reviewId: cleanText(source.review_id, { fallback: "—", maxLength: 80 }),
    severity,
    status: status.status,
    statusLabel: status.label,
    statusIcon: status.icon,
    statusTone: status.tone,
    component: cleanText(source.component, { fallback: "—", maxLength: 160 }),
    description: cleanText(source.description, { fallback: "No description recorded.", maxLength: 500 }),
  };
}

function normalizeModelConsistency(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const presentation = getVerificationPresentation(source.overall);
  const verificationLevels = isPlainObject(source.verification_levels)
    ? Object.keys(source.verification_levels)
        .sort()
        .map((key) => ({
          key: cleanText(key, { fallback: "level", maxLength: 80 }),
          value: toNumberOrText(source.verification_levels[key], "—"),
        }))
    : [];
  return {
    present: isPlainObject(raw),
    overall: presentation.level,
    pass: source.pass === true,
    passLabel: source.pass === true ? "Pass" : source.pass === false ? "Fail" : "—",
    passTone: source.pass === true ? "pass" : source.pass === false ? "fail" : "unknown",
    label: presentation.label,
    icon: presentation.icon,
    tone: presentation.tone,
    description: presentation.description,
    limitation: presentation.limitation,
    verifiedLimitation: formatCore.VERIFIED_LIMITATION,
    configuredAgents: toNonNegativeInteger(source.configured_agents),
    consistentAgents: toNonNegativeInteger(source.consistent_agents),
    delegationChecks: toNonNegativeInteger(source.delegation_checks),
    verifiedDelegations: toNonNegativeInteger(source.verified_delegations),
    runtimeObservations: toNonNegativeInteger(source.runtime_observations),
    runtimeVerifiedTasks: toNonNegativeInteger(source.runtime_verified_tasks),
    tasksWithSessions: toNonNegativeInteger(source.tasks_with_sessions),
    runtimeVerifiedReviews: toNonNegativeInteger(source.runtime_verified_reviews),
    reviewsWithSessions: toNonNegativeInteger(source.reviews_with_sessions),
    tasksWithoutSessions: toNonNegativeInteger(source.tasks_without_sessions),
    runtimeCoverage: cleanText(source.runtime_coverage, { fallback: "Unavailable", maxLength: 80 }),
    mismatches: toNonNegativeInteger(source.mismatches),
    historicalViolations: toNonNegativeInteger(source.historical_violations),
    historicalMismatchObservations: toNonNegativeInteger(source.historical_mismatch_observations),
    runtimeStatus: cleanText(source.runtime_status, { fallback: "Unavailable", maxLength: 80 }),
    runtimeEvidenceSource: cleanText(source.runtime_evidence_source, {
      fallback: "Unavailable",
      maxLength: 300,
    }),
    latestMismatch:
      source.latest_mismatch === null || source.latest_mismatch === undefined
        ? "None"
        : cleanText(source.latest_mismatch, { fallback: "Unavailable", maxLength: 300 }),
    verificationLevels,
    limitations: cleanStringList(source.limitations),
  };
}

function normalizeEngine(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const refreshing = source.refreshing === true;
  const cacheStatus = cleanText(source.cache_status, { fallback: "Unavailable", maxLength: 80 });
  return {
    present: isPlainObject(raw),
    cachedAt: formatTimestamp(source.cached_at, "Unavailable"),
    fingerprint: cleanText(source.fingerprint, { fallback: "Unavailable", maxLength: 200 }),
    revision: cleanText(source.revision, { fallback: "Unavailable", maxLength: 200 }),
    refreshing,
    cacheStatus,
    cacheTtlSeconds: toNumberOrText(source.cache_ttl_seconds, "Unavailable"),
    debounceSeconds: toNumberOrText(source.debounce_seconds, "Unavailable"),
    combinedDeadlineSeconds: toNumberOrText(source.combined_deadline_seconds, "Unavailable"),
    semaphoreMax: toNumberOrText(source.semaphore_max, "Unavailable"),
    statusText: refreshing
      ? "Engine reports refreshing; cached results may lag the current canonical state."
      : "Cached read-only engine result metadata for this health response.",
  };
}

export function buildHealthViewModel(data, options = {}) {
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

  const validationRaw = isPlainObject(source.validation) ? source.validation : {};
  const validationOk = validationRaw.ok === true;
  const validationErrors = cleanStringList(validationRaw.errors);
  const validationWarnings = cleanStringList(validationRaw.warnings);
  const countsRaw = isPlainObject(validationRaw.counts) ? validationRaw.counts : {};
  const validationErrorCount = Number.isInteger(countsRaw.errors) && countsRaw.errors >= 0
    ? countsRaw.errors
    : validationErrors.length;
  const validationWarningCount = Number.isInteger(countsRaw.warnings) && countsRaw.warnings >= 0
    ? countsRaw.warnings
    : validationWarnings.length;
  const validationPresentation = validationOk
    ? { key: "PASS", label: "Validation passed", icon: "✓", tone: "pass", description: "Read-only validation reported no errors." }
    : { key: "FAIL", label: "Validation errors", icon: "✕", tone: "fail", description: "Read-only validation reported errors." };

  const statusRaw = cleanText(source.status, { fallback: "UNKNOWN", maxLength: 32 }).toUpperCase();
  const statusPresentation = getStatusPresentation(statusRaw);
  const degraded =
    source.degraded === true || statusRaw === "DEGRADED" || validationRaw.ok === false;
  const healthStatus = degraded ? "DEGRADED" : statusPresentation.status;
  const healthPresentation = degraded
    ? getStatusPresentation("DEGRADED")
    : statusPresentation;

  const modelLockRaw = isPlainObject(source.model_lock) ? source.model_lock : {};
  const modelConsistency = normalizeModelConsistency(source.model_consistency);
  const consistencyDegraded =
    modelConsistency.present &&
    (modelConsistency.tone === "fail" ||
      modelConsistency.tone === "degraded" ||
      modelConsistency.overall === "MISMATCH" ||
      modelConsistency.overall === "UNVERIFIED" ||
      modelConsistency.overall === "CONFIGURATION_INCONSISTENT");
  const effectiveDegraded = degraded || consistencyDegraded;

  const blockers = isPlainObject(source.open_blockers) ? source.open_blockers : {};
  const blockerItems = Array.isArray(blockers.items)
    ? blockers.items.filter((item) => isPlainObject(item)).map(normalizeBlocker)
    : [];
  const blockerCount = Number.isInteger(blockers.count) && blockers.count >= 0
    ? blockers.count
    : blockerItems.length;

  const approvals = isPlainObject(source.pending_approvals) ? source.pending_approvals : {};
  const approvalItems = Array.isArray(approvals.items)
    ? approvals.items.filter((item) => isPlainObject(item)).map(normalizeApproval)
    : [];
  const approvalCount = Number.isInteger(approvals.count) && approvals.count >= 0
    ? approvals.count
    : approvalItems.length;

  const findings = isPlainObject(source.open_blocking_findings) ? source.open_blocking_findings : {};
  const findingItems = Array.isArray(findings.items)
    ? findings.items.filter((item) => isPlainObject(item)).map(normalizeFinding)
    : [];
  const findingCount = Number.isInteger(findings.count) && findings.count >= 0
    ? findings.count
    : findingItems.length;

  const freshnessRaw = isPlainObject(source.freshness) ? source.freshness : {};
  const freshnessEvaluatedRaw =
    typeof freshnessRaw.evaluated_at === "string" ? freshnessRaw.evaluated_at : null;
  const freshnessThresholds = isPlainObject(freshnessRaw.thresholds) ? freshnessRaw.thresholds : {};
  const freshnessRows = buildFreshnessSummaryRows(
    { ...freshnessRaw, evaluated_at: freshnessEvaluatedRaw },
    { now: opts.now, includeZero: true, fallbackTimestamp: freshnessEvaluatedRaw },
  );
  const totalTasks = toNonNegativeInteger(freshnessRaw.total_tasks);
  const activeTtl = toNumberOrText(freshnessThresholds.active_ttl_seconds, "Unavailable");
  const staleTtl = toNumberOrText(freshnessThresholds.stale_ttl_seconds, "Unavailable");

  const nextActions = cleanStringList(source.next_actions);
  const engine = normalizeEngine(source.engine);
  const healthLimitations = cleanStringList(source.limitations);
  const limitations = dedupeStrings([
    ...healthLimitations,
    formatCore.VERIFIED_LIMITATION,
    formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
  ]);

  const degradedMessage = effectiveDegraded
    ? validationRaw.ok === false
      ? "Health is degraded: validation reported errors. See validation errors below."
      : "Health is degraded: model consistency or engine checks require attention."
    : "";

  return {
    kind: "health",
    malformed,
    projectId,
    validId,
    displayId,
    status: healthPresentation.status,
    statusLabel: healthPresentation.label,
    statusIcon: healthPresentation.icon,
    statusTone: healthPresentation.tone,
    statusDescription: healthPresentation.description,
    degraded: effectiveDegraded,
    degradedMessage,
    validation: {
      ok: validationOk,
      label: validationPresentation.label,
      key: validationPresentation.key,
      icon: validationPresentation.icon,
      tone: validationPresentation.tone,
      description: validationPresentation.description,
      errors: validationErrors,
      warnings: validationWarnings,
      errorCount: validationErrorCount,
      warningCount: validationWarningCount,
    },
    modelLock: {
      present: isPlainObject(source.model_lock),
      modelId: cleanText(modelLockRaw.model_id, { fallback: "Unavailable", maxLength: 200 }),
      version: formatScalar(modelLockRaw.version, "—"),
      runtimeEnforcement: cleanText(modelLockRaw.runtime_enforcement, {
        fallback: "Unavailable",
        maxLength: 80,
      }),
      migrations: toNonNegativeInteger(modelLockRaw.migrations),
    },
    modelConsistency,
    openBlockers: {
      count: blockerCount,
      items: blockerItems,
      emptyText: "No open blockers recorded.",
    },
    pendingApprovals: {
      count: approvalCount,
      items: approvalItems,
      emptyText: "No pending approvals.",
    },
    openBlockingFindings: {
      count: findingCount,
      items: findingItems,
      emptyText: "No open blocking findings.",
    },
    freshness: {
      evaluatedAt: formatTimestamp(freshnessEvaluatedRaw, "Not recorded"),
      evaluatedAtRaw: freshnessEvaluatedRaw,
      totalTasks,
      activeTtl,
      staleTtl,
      rows: freshnessRows,
      limitation: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
      note: "Freshness rows are an aggregate summary; \"Summary evaluated at\" timestamps use the freshness evaluation time (evaluated_at) when per-task evidence is unavailable, and zero-count states omit the timestamp. Per-task evidence timestamps are shown in workflow/task detail.",
    },
    nextActions,
    engine,
    limitations,
    retryLabel: HEALTH_RETRY_LABEL,
    retryRole: HEALTH_RETRY_ROLE,
  };
}

// --------------------------------------------------------------------------- DOM helpers

function renderRecordBadge(doc, badge) {
  return renderStatusBadge(doc, {
    key: badge.key || badge.label,
    label: badge.label,
    icon: badge.icon,
    tone: badge.tone,
    description: badge.description || badge.label,
  });
}

function renderRecordList(doc, records, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const list = Array.isArray(records) ? records : [];
  if (list.length === 0) {
    return domCore.createElement("p", {
      className: "empty-message",
      text: cleanText(opts.emptyText, { fallback: "None recorded.", maxLength: 240 }),
    }, doc);
  }
  const ul = domCore.createElement("ul", {
    className: "data-list",
    attrs: opts.ariaLabel ? { "aria-label": cleanText(opts.ariaLabel, { fallback: "", maxLength: 120 }) } : {},
  }, doc);
  for (const record of list) {
    if (!record || typeof record !== "object") {
      continue;
    }
    const li = domCore.createElement("li", {
      className: "data-item",
      attrs: record.id ? { "data-record-id": cleanText(record.id, { fallback: "", maxLength: 80 }) } : {},
    }, doc);
    const header = domCore.createElement("div", { className: "data-item-header" }, doc);
    domCore.appendChildren(header, [
      domCore.createElement("span", {
        className: "data-item-title",
        text: cleanText(record.title || record.id, { fallback: "Record", maxLength: 200 }),
      }, doc),
    ], doc);
    if (record.statusLabel) {
      domCore.appendChildren(header, [
        " ",
        renderRecordBadge(doc, {
          key: record.status,
          label: record.statusLabel,
          icon: record.statusIcon,
          tone: record.statusTone,
          description: `Status is ${record.statusLabel}.`,
        }),
      ], doc);
    }
    const children = [header];
    if (record.body) {
      children.push(domCore.createElement("p", {
        className: "data-item-body",
        text: cleanText(record.body, { fallback: "", maxLength: 600 }),
      }, doc));
    }
    const fields = Array.isArray(record.fields)
      ? record.fields.filter((field) => field && field.label && field.value !== undefined && field.value !== "")
      : [];
    if (fields.length > 0) {
      children.push(renderDefinitionList(doc, fields, { className: "data-item-fields" }));
    }
    domCore.appendChildren(li, children, doc);
    domCore.appendChildren(ul, [li], doc);
  }
  return ul;
}

function renderSection(doc, id, heading, children, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const section = domCore.createElement("section", {
    className: "view-section",
    attrs: {
      "aria-labelledby": id,
      ...(opts.role ? { "data-role": opts.role } : {}),
    },
  }, doc);
  const headingNode = domCore.createElement("h3", {
    attrs: { id },
    text: cleanText(heading, { fallback: "", maxLength: 120 }),
  }, doc);
  domCore.appendChildren(section, [headingNode], doc);
  if (opts.description) {
    domCore.appendChildren(section, [domCore.createElement("p", {
      className: "section-note",
      text: cleanText(opts.description, { fallback: "", maxLength: 500 }),
    }, doc)], doc);
  }
  domCore.appendChildren(section, Array.isArray(children) ? children : [children], doc);
  return section;
}

function renderRetryAction(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const label = cleanText(opts.label, { fallback: HEALTH_RETRY_LABEL, maxLength: 80 });
  return createRetryButton(doc, {
    label,
    role: HEALTH_RETRY_ROLE,
    focusKey: opts.focusKey || "health:refetch",
    disabled: opts.disabled === true,
    onClick: opts.onRetry,
  });
}

export function renderHealthView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildHealthViewModel({}, opts);
  const refreshing =
    opts.refreshing === true ||
    safeModel.refreshing === true ||
    safeModel.engine.refreshing === true;
  const onRetry = typeof opts.onRetry === "function" ? opts.onRetry : typeof opts.onRefetch === "function" ? opts.onRefetch : null;

  const section = domCore.createElement("section", {
    className: "views-a health-view",
    attrs: {
      "data-role": "health-view",
      "aria-labelledby": "health-view-heading",
    },
  }, doc);

  const header = domCore.createElement("header", { className: "view-header" }, doc);
  domCore.appendChildren(header, [
    domCore.createElement("h2", { attrs: { id: "health-view-heading" }, text: "Project health" }, doc),
    domCore.createElement("p", {
      className: "project-id-line",
      text: `Project: ${safeModel.displayId}`,
    }, doc),
  ], doc);

  const headerBadges = [
    {
      key: `health-status:${safeModel.status}`,
      label: safeModel.statusLabel,
      icon: safeModel.statusIcon,
      tone: safeModel.statusTone,
      description: safeModel.statusDescription,
    },
    {
      key: `validation:${safeModel.validation.key}`,
      label: safeModel.validation.label,
      icon: safeModel.validation.icon,
      tone: safeModel.validation.tone,
      description: safeModel.validation.description,
    },
    {
      key: `model-consistency:${safeModel.modelConsistency.overall}`,
      label: safeModel.modelConsistency.label,
      icon: safeModel.modelConsistency.icon,
      tone: safeModel.modelConsistency.tone,
      description: safeModel.modelConsistency.description,
    },
  ];
  if (safeModel.degraded && safeModel.status !== "DEGRADED") {
    headerBadges.push({
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: "Health data is degraded; validation or consistency checks reported issues.",
    });
  }
  if (refreshing) {
    headerBadges.push({
      key: "refreshing",
      label: "Refreshing",
      icon: "↻",
      tone: "waiting",
      description: "Refreshing health data from the read-only API.",
    });
  }
  const badgeRow = renderBadgeRow(doc, headerBadges, { role: "health-badges" });
  if (badgeRow) {
    domCore.appendChildren(header, [badgeRow], doc);
  }
  const actions = domCore.createElement("div", { className: "view-actions", attrs: { "data-role": "health-actions" } }, doc);
  domCore.appendChildren(actions, [
    renderRetryAction(doc, {
      label: safeModel.retryLabel,
      onRetry,
      focusKey: "health:refetch",
    }),
  ], doc);
  domCore.appendChildren(header, [actions], doc);
  domCore.appendChildren(section, [header], doc);

  if (safeModel.degraded) {
    const degradedBanner = domCore.createElement("section", {
      className: "degraded-banner tone-degraded",
      attrs: {
        "data-role": "degraded-indicator",
        role: "status",
        "aria-live": "polite",
      },
    }, doc);
    const badge = renderStatusBadge(doc, {
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: "Health is degraded; validation or model consistency requires attention.",
    });
    domCore.appendChildren(degradedBanner, [
      badge,
      " ",
      domCore.createElement("span", {
        text: safeModel.degradedMessage || "Health is degraded.",
      }, doc),
    ], doc);
    domCore.appendChildren(section, [degradedBanner], doc);
  }

  if (refreshing) {
    const refreshingLine = domCore.createElement("p", {
      className: "refreshing-indicator",
      attrs: {
        "data-role": "refreshing-indicator",
        role: "status",
        "aria-live": "polite",
      },
    }, doc);
    domCore.appendChildren(refreshingLine, [
      domCore.createElement("span", {
        className: "status-icon",
        attrs: { "aria-hidden": "true" },
        text: "↻",
      }, doc),
      " ",
      domCore.createElement("span", {
        text: opts.refreshing === true
          ? "Refreshing health data from the read-only API..."
          : safeModel.engine.statusText,
      }, doc),
    ], doc);
    domCore.appendChildren(section, [refreshingLine], doc);
  }

  // Engine cache/refreshing indicator with cached revision/fingerprint.
  const engine = safeModel.engine;
  const engineSection = domCore.createElement("section", {
    className: "view-section engine-section",
    attrs: {
      "data-role": "engine-status",
      "data-refreshing": refreshing ? "true" : "false",
      "aria-labelledby": "health-engine-heading",
    },
  }, doc);
  domCore.appendChildren(engineSection, [
    domCore.createElement("h3", { attrs: { id: "health-engine-heading" }, text: "Engine status and cache" }, doc),
    domCore.createElement("p", { className: "section-note", text: engine.statusText }, doc),
    renderDefinitionList(doc, [
      { label: "Cached revision", value: engine.revision },
      { label: "Input fingerprint", value: engine.fingerprint },
      { label: "Cached at", value: engine.cachedAt },
      { label: "Cache status", value: engine.cacheStatus },
      { label: "Engine refreshing", value: engine.refreshing ? "Yes" : "No" },
      { label: "Cache TTL (seconds)", value: engine.cacheTtlSeconds },
      { label: "Debounce (seconds)", value: engine.debounceSeconds },
      { label: "Combined deadline (seconds)", value: engine.combinedDeadlineSeconds },
      { label: "Semaphore max", value: engine.semaphoreMax },
    ], { ariaLabel: "Engine cache metadata" }),
  ], doc);
  domCore.appendChildren(section, [engineSection], doc);

  // Validation.
  const validation = safeModel.validation;
  const validationChildren = [
    renderBadgeRow(doc, [
      {
        key: `validation:${validation.key}`,
        label: validation.label,
        icon: validation.icon,
        tone: validation.tone,
        description: validation.description,
      },
    ], { role: "validation-badge" }),
    renderStatGrid(doc, [
      { key: "validation_errors", label: "Validation errors", value: validation.errorCount },
      { key: "validation_warnings", label: "Validation warnings", value: validation.warningCount },
    ], { ariaLabel: "Validation counts" }),
    domCore.createElement("h4", { text: "Validation errors" }, doc),
    renderTextList(
      doc,
      validation.errors.map((text) => ({ text, icon: "✕", tone: "failed" })),
      { emptyText: "No validation errors.", ariaLabel: "Validation errors", className: "text-list message-list" },
    ),
    domCore.createElement("h4", { text: "Validation warnings" }, doc),
    renderTextList(
      doc,
      validation.warnings.map((text) => ({ text, icon: "⚠", tone: "waiting" })),
      { emptyText: "No validation warnings.", ariaLabel: "Validation warnings", className: "text-list message-list" },
    ),
  ];
  domCore.appendChildren(section, [
    renderSection(doc, "health-validation-heading", "Validation errors and warnings", validationChildren, {
      role: "health-validation",
      description: "Read-only orchctl validation output; authoritative gate enforcement remains in orchestration/orchctl.py.",
    }),
  ], doc);

  // Model consistency.
  const consistency = safeModel.modelConsistency;
  const consistencyDefinitions = [
    { label: "Overall consistency", value: consistency.label },
    { label: "Consistency pass", value: consistency.passLabel },
    { label: "Configured agents", value: String(consistency.configuredAgents) },
    { label: "Consistent agents", value: String(consistency.consistentAgents) },
    { label: "Delegation checks", value: String(consistency.delegationChecks) },
    { label: "Verified delegations", value: String(consistency.verifiedDelegations) },
    { label: "Runtime observations", value: String(consistency.runtimeObservations) },
    { label: "Runtime verified tasks", value: String(consistency.runtimeVerifiedTasks) },
    { label: "Tasks with sessions", value: String(consistency.tasksWithSessions) },
    { label: "Runtime verified reviews", value: String(consistency.runtimeVerifiedReviews) },
    { label: "Reviews with sessions", value: String(consistency.reviewsWithSessions) },
    { label: "Tasks without sessions", value: String(consistency.tasksWithoutSessions) },
    { label: "Runtime coverage", value: consistency.runtimeCoverage },
    { label: "Mismatches", value: String(consistency.mismatches) },
    { label: "Historical violations", value: String(consistency.historicalViolations) },
    { label: "Historical mismatch observations", value: String(consistency.historicalMismatchObservations) },
    { label: "Runtime status", value: consistency.runtimeStatus },
    { label: "Runtime evidence source", value: consistency.runtimeEvidenceSource },
    { label: "Latest mismatch", value: consistency.latestMismatch },
  ];
  const consistencyChildren = [
    renderBadgeRow(doc, [
      {
        key: `model-consistency:${consistency.overall}`,
        label: consistency.label,
        icon: consistency.icon,
        tone: consistency.tone,
        description: consistency.description,
      },
    ], { role: "model-consistency-badge" }),
    domCore.createElement("p", {
      className: "limitation-note",
      attrs: { "data-limitation": "verified-dispatch" },
      text: consistency.verifiedLimitation,
    }, doc),
    domCore.createElement("p", {
      className: "section-note",
      text: consistency.limitation,
    }, doc),
    renderDefinitionList(doc, consistencyDefinitions, { ariaLabel: "Model consistency fields" }),
  ];
  if (consistency.verificationLevels.length > 0) {
    consistencyChildren.push(domCore.createElement("h4", { text: "Verification levels" }, doc));
    consistencyChildren.push(
      renderDefinitionList(
        doc,
        consistency.verificationLevels.map((entry) => ({ label: entry.key, value: entry.value })),
        { ariaLabel: "Model consistency verification levels" },
      ),
    );
  }
  if (consistency.limitations.length > 0) {
    consistencyChildren.push(domCore.createElement("h4", { text: "Model consistency limitations" }, doc));
    consistencyChildren.push(
      renderTextList(doc, consistency.limitations, {
        emptyText: "No model consistency limitations reported.",
        ariaLabel: "Model consistency limitations",
      }),
    );
  }
  domCore.appendChildren(section, [
    renderSection(doc, "health-model-consistency-heading", "Model consistency", consistencyChildren, {
      role: "health-model-consistency",
      description: "Canonical read-only model consistency output; VERIFIED is dispatch-level, not provider attestation.",
    }),
  ], doc);

  // Model lock summary.
  domCore.appendChildren(section, [
    renderSection(doc, "health-model-lock-heading", "Model lock summary", [
      renderDefinitionList(doc, [
        { label: "Locked model", value: safeModel.modelLock.modelId },
        { label: "Lock version", value: safeModel.modelLock.version },
        { label: "Runtime enforcement", value: safeModel.modelLock.runtimeEnforcement },
        { label: "Migrations", value: String(safeModel.modelLock.migrations) },
      ], { ariaLabel: "Model lock summary" }),
    ], { role: "health-model-lock" }),
  ], doc);

  // Blockers, approvals and open blocking findings.
  const blockerRecords = safeModel.openBlockers.items.map((blocker) => ({
    id: blocker.id,
    title: `${blocker.id} — ${blocker.type}`,
    status: blocker.status,
    statusLabel: blocker.statusLabel,
    statusIcon: blocker.statusIcon,
    statusTone: blocker.statusTone,
    body: blocker.description,
    fields: [
      { label: "Created", value: blocker.createdAt },
      { label: "Resolution", value: blocker.resolution || "—" },
      { label: "Resolved at", value: blocker.resolvedAt },
    ],
  }));
  const approvalRecords = safeModel.pendingApprovals.items.map((approval) => ({
    id: approval.id,
    title: `${approval.id} — ${approval.action}`,
    status: approval.status,
    statusLabel: approval.statusLabel,
    statusIcon: approval.statusIcon,
    statusTone: approval.statusTone,
    body: approval.details,
    fields: [
      { label: "Requested", value: approval.requestedAt },
      { label: "Granted by", value: approval.grantedBy },
      { label: "New model", value: approval.newModel },
      { label: "Decided at", value: approval.decidedAt },
    ],
  }));
  const findingRecords = safeModel.openBlockingFindings.items.map((finding) => ({
    id: finding.id,
    title: `${finding.id} — ${finding.severity}`,
    status: finding.status,
    statusLabel: finding.statusLabel,
    statusIcon: finding.statusIcon,
    statusTone: finding.statusTone,
    body: finding.description,
    fields: [
      { label: "Review", value: finding.reviewId },
      { label: "Severity", value: finding.severity },
      { label: "Component", value: finding.component },
    ],
  }));
  const recoveryLinks = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (safeModel.validId) {
    recoveryLinks.push({ label: "Project overview", href: routesCore.projectViewHref(safeModel.projectId, "overview") });
    recoveryLinks.push({ label: "Open model lock", href: routesCore.projectViewHref(safeModel.projectId, "model-lock") });
  }
  domCore.appendChildren(section, [
    renderSection(doc, "health-blockers-heading", "Open blockers", [
      domCore.createElement("p", { className: "section-note", text: `Open blockers: ${safeModel.openBlockers.count}` }, doc),
      renderRecordList(doc, blockerRecords, { emptyText: safeModel.openBlockers.emptyText, ariaLabel: "Open blockers" }),
    ], { role: "health-blockers" }),
    renderSection(doc, "health-approvals-heading", "Pending approvals", [
      domCore.createElement("p", { className: "section-note", text: `Pending approvals: ${safeModel.pendingApprovals.count}` }, doc),
      renderRecordList(doc, approvalRecords, { emptyText: safeModel.pendingApprovals.emptyText, ariaLabel: "Pending approvals" }),
    ], { role: "health-approvals" }),
    renderSection(doc, "health-findings-heading", "Open blocking findings", [
      domCore.createElement("p", { className: "section-note", text: `Open blocking findings: ${safeModel.openBlockingFindings.count}` }, doc),
      renderRecordList(doc, findingRecords, { emptyText: safeModel.openBlockingFindings.emptyText, ariaLabel: "Open blocking findings" }),
    ], { role: "health-findings" }),
  ], doc);

  // Freshness rows with state + reason + last-evidence timestamp and adjacent limitation.
  const freshness = safeModel.freshness;
  domCore.appendChildren(section, [
    renderFreshnessSummarySection(doc, {
      id: "health-freshness-heading",
      heading: "Freshness summary",
      description: `${freshness.totalTasks} task${freshness.totalTasks === 1 ? "" : "s"} evaluated at ${freshness.evaluatedAt}; active TTL ${freshness.activeTtl}s, stale TTL ${freshness.staleTtl}s.`,
      rows: freshness.rows,
      emptyText: "No task freshness data is available.",
      note: freshness.note,
      limitation: freshness.limitation,
    }),
  ], doc);

  domCore.appendChildren(section, [
    renderSection(doc, "health-next-actions-heading", "Next actions", [
      renderTextList(doc, safeModel.nextActions, {
        emptyText: "No next actions reported.",
        ariaLabel: "Health next actions",
        className: "text-list next-actions",
      }),
    ], { role: "health-next-actions" }),
    renderSection(doc, "health-limitations-heading", "Limitations", [
      renderTextList(doc, safeModel.limitations, {
        emptyText: "No limitations reported.",
        ariaLabel: "Health limitations",
        className: "text-list limitation-list",
      }),
    ], { role: "health-limitations" }),
  ], doc);

  if (safeModel.validId) {
    domCore.appendChildren(section, [
      renderLinkNav(doc, recoveryLinks.slice(1), {
        ariaLabel: "Project health links",
        role: "health-links",
        className: "view-links health-links",
      }),
    ], doc);
  }

  return section;
}

export function renderHealthLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading health",
    detail: `Reading read-only validation, model consistency and freshness output${suffix}.`,
  });
}

export function renderHealthError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const recoveryLinks = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (projectId) {
    recoveryLinks.push({
      label: "Project overview",
      href: routesCore.projectViewHref(projectId, "overview"),
    });
  }
  return renderStatusPanel(doc, info.degraded ? "degraded" : "error", {
    title: info.degraded ? "Health unavailable (degraded)" : "Unable to load health",
    detail: info.message,
    errorCode: info.code,
    limitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
    recoveryLinks,
    retry: opts.onRetry
      ? { label: opts.retryLabel || HEALTH_RETRY_LABEL, role: HEALTH_RETRY_ROLE, focusKey: "health:refetch" }
      : null,
    onRetry: opts.onRetry,
  });
}

export async function mount(container, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const doc =
    (container && container.ownerDocument) ||
    ctx.document ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!container || !doc) {
    throw new Error("Health view requires a container and document.");
  }
  const apiGet = resolveApiGet(ctx);
  const projectId = resolveProjectId(ctx);
  const state = {
    destroyed: false,
    generation: 0,
    previousModel: null,
    pendingLoad: null,
    initialResult: null,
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
          ? (patch) => ctx.stateStore.updateViewState("health", patch)
          : null;
    if (!updater) {
      return;
    }
    try {
      updater({ revision });
    } catch {
      // State persistence is best effort.
    }
  }

  if (!projectId) {
    const invalid = {
      code: "invalid_project_id",
      message: "Project id is invalid or not allowed.",
      status: 0,
    };
    replaceContainer(container, [renderHealthError(doc, invalid, { projectId: null, onRetry: null })]);
    return {
      refresh: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      retry: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      unmount() {
        state.destroyed = true;
      },
      getModel: () => null,
    };
  }

  const apiPath = projectHealthApiPath(projectId);

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderHealthLoading(doc, projectId)]);
    } else if (opts.showRefreshing === true && state.previousModel) {
      replaceContainer(container, [
        renderHealthView(doc, state.previousModel, {
          onRetry: () => refetch(),
          refreshing: true,
          now: ctx.now,
        }),
      ]);
      restoreFocusKey(container, focusKey);
    }
    try {
      const data = await apiGet(apiPath);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      if (!isPlainObject(data)) {
        const shapeError = new Error("Health response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildHealthViewModel(data, { projectId, now: ctx.now });
      state.previousModel = model;
      replaceContainer(container, [
        renderHealthView(doc, model, {
          onRetry: () => refetch(),
          refreshing: false,
          now: ctx.now,
        }),
      ]);
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      if (opts.revision) {
        updateRevision(opts.revision);
      } else if (model.engine.revision && model.engine.revision !== "Unavailable") {
        updateRevision(model.engine.revision);
      }
      return { ok: true, model };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      if (state.previousModel) {
        const notice = renderNotice(doc, {
          error: { code: info.code, message: info.message, status: info.status },
          title: info.degraded ? "Health refresh degraded" : "Health refresh failed",
          detail: `${info.message} Showing previously loaded health data.`,
          limitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
          recoveryLinks: [
            { label: "Back to projects", href: routesCore.PROJECTS_HASH },
            { label: "Project overview", href: routesCore.projectViewHref(projectId, "overview") },
          ],
          retry: { label: HEALTH_RETRY_LABEL, role: HEALTH_RETRY_ROLE, focusKey: "health:refetch" },
          onRetry: () => refetch({ focusKey: "health:refetch" }),
        });
        replaceContainer(container, [
          notice,
          renderHealthView(doc, state.previousModel, {
            onRetry: () => refetch(),
            refreshing: false,
            now: ctx.now,
          }),
        ]);
      } else {
        replaceContainer(container, [
          renderHealthError(doc, error, {
            projectId,
            retryLabel: HEALTH_RETRY_LABEL,
            onRetry: () => refetch({ focusKey: "health:refetch" }),
          }),
        ]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      return { ok: false, error: info };
    }
  }

  function refetch(options = {}) {
    if (state.destroyed) {
      return Promise.resolve({ ok: false, reason: "unmounted" });
    }
    if (state.pendingLoad) {
      return state.pendingLoad;
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : captureFocusKey(container, doc);
    const promise = load({
      showLoading: false,
      showRefreshing: true,
      focusKey,
      revision: opts.revision,
    }).finally(() => {
      if (state.pendingLoad === promise) {
        state.pendingLoad = null;
      }
    });
    state.pendingLoad = promise;
    return promise;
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
      return refetch({ focusKey, revision });
    },
    retry() {
      return refetch({ focusKey: captureFocusKey(container, doc) });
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
  VIEW_MODULE_STYLESHEET,
  buildHealthViewModel,
  mount,
  projectHealthApiPath,
  renderHealthError,
  renderHealthLoading,
  renderHealthView,
  styles,
};
