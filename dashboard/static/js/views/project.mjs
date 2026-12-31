/**
 * Phase 2 project detail/overview view.
 *
 * Consumes `GET /api/projects/{projectId}` through the injected read-only API
 * client and renders rollups, freshness state/reason/last-evidence, blockers,
 * approvals, decisions, failures, model-lock summary, next actions, project
 * view links and contextual limitation labels. All state strings are rendered
 * as text through `dom.mjs`; no mutation controls are created.
 */
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import { renderStatusBadge } from "../app.mjs";
import {
  VIEW_STYLESHEET,
  buildFreshnessSummaryRows,
  buildProjectApiPath,
  captureFocusKey,
  cleanText,
  ensureViewStylesheet,
  formatPlanVersion,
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
  renderStatusPanel,
  renderTextList,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
} from "./projects.mjs";

export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

const TASK_STATUS_ORDER = Object.freeze(["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED"]);
const WAVE_STATUS_ORDER = Object.freeze(["PENDING", "IN_PROGRESS", "ACCEPTED"]);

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

export function projectDetailApiPath(projectId) {
  return buildProjectApiPath(projectId, "");
}

function buildStatusCountItems(byStatus, order) {
  const source = isPlainObject(byStatus) ? byStatus : {};
  return order.map((status) => {
    const presentation = getStatusPresentation(status);
    return {
      key: status,
      label: `${presentation.icon} ${presentation.label}`,
      value: toNonNegativeInteger(source[status]),
      tone: presentation.tone,
    };
  });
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

function normalizeDecision(item, index) {
  const source = isPlainObject(item) ? item : {};
  const status = getStatusPresentation(source.status || "UNKNOWN");
  return {
    id: cleanText(source.id, { fallback: `Decision ${index + 1}`, maxLength: 80 }),
    title: cleanText(source.title, { fallback: "Untitled decision", maxLength: 240 }),
    status: status.status,
    statusLabel: status.label,
    statusIcon: status.icon,
    statusTone: status.tone,
    file: cleanText(source.file, { fallback: "—", maxLength: 300 }),
  };
}

function normalizeFailure(item, index) {
  const source = isPlainObject(item) ? item : {};
  return {
    id: cleanText(source.id, { fallback: `Failure ${index + 1}`, maxLength: 80 }),
    taskId: cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    type: cleanText(source.type, { fallback: "failure", maxLength: 100 }),
    reason: cleanText(source.reason, { fallback: "No reason recorded.", maxLength: 500 }),
    attempt: toNonNegativeInteger(source.attempt),
    at: formatTimestamp(source.at),
  };
}

function normalizeModelLock(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const consistency = getVerificationPresentation(source.consistency_overall);
  const openViolations = toNonNegativeInteger(source.open_violations);
  return {
    present: isPlainObject(raw),
    modelId: cleanText(source.model_id, { fallback: "Unavailable", maxLength: 200 }),
    providerId: cleanText(source.provider_id, { fallback: "—", maxLength: 120 }),
    model: cleanText(source.model, { fallback: "—", maxLength: 160 }),
    variant: cleanText(source.variant, { fallback: "—", maxLength: 80 }),
    version: formatScalar(source.version, "—"),
    source: cleanText(source.source, { fallback: "—", maxLength: 120 }),
    createdAt: formatTimestamp(source.created_at),
    pluginSha256: cleanText(source.plugin_sha256, { fallback: "Unavailable", maxLength: 128 }),
    runtimeEnforcement: cleanText(source.runtime_enforcement, { fallback: "Unavailable", maxLength: 80 }),
    migrationCount: toNonNegativeInteger(source.migration_count),
    consistencyOverall: consistency.level,
    consistencyLabel: consistency.label,
    consistencyIcon: consistency.icon,
    consistencyTone: consistency.tone,
    consistencyDescription: consistency.description,
    consistencyLimitation: consistency.limitation,
    consistencyPass:
      typeof source.consistency_pass === "boolean"
        ? source.consistency_pass
          ? "Yes"
          : "No"
        : "—",
    runtimeCoverage: cleanText(source.runtime_coverage, { fallback: "Unavailable", maxLength: 80 }),
    openViolations,
    attention: consistency.tone === "fail" || consistency.tone === "degraded" || openViolations > 0,
    verifiedLimitation: formatCore.VERIFIED_LIMITATION,
    authorityLimitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
  };
}

export function buildProjectViewModel(data, options = {}) {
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
  const stagePresentation = getStatusPresentation(
    typeof source.stage === "string" && source.stage.trim() ? source.stage : "UNKNOWN",
  );
  const updatedRaw = typeof source.updated_at === "string" ? source.updated_at : null;

  let viewLinks = [];
  if (validId) {
    try {
      viewLinks = routesCore.getProjectViewLinks(projectId, "overview").map((link) => ({
        ...link,
        focusKey: `project:view:${link.view}`,
      }));
    } catch {
      viewLinks = [];
    }
  }

  const tasksRaw = isPlainObject(source.tasks) ? source.tasks : {};
  const taskTotal = toNonNegativeInteger(tasksRaw.total);
  const taskStatusRows = buildStatusCountItems(tasksRaw.by_status, TASK_STATUS_ORDER);
  const freshnessCounts = isPlainObject(tasksRaw.freshness) ? tasksRaw.freshness : {};
  const freshnessRows = buildFreshnessSummaryRows(
    { counts: freshnessCounts, evaluated_at: null, thresholds: null },
    { now: opts.now, includeZero: true, fallbackTimestamp: updatedRaw },
  );

  const wavesRaw = isPlainObject(source.waves) ? source.waves : {};
  const waveTotal = toNonNegativeInteger(wavesRaw.total);
  const waveStatusRows = buildStatusCountItems(wavesRaw.by_status, WAVE_STATUS_ORDER);
  const currentWave = cleanText(wavesRaw.current || source.current_wave, { fallback: "—", maxLength: 80 });

  const metricsRaw = isPlainObject(source.metrics) ? source.metrics : {};
  const metricItems = [
    { key: "tasks_completed", label: "Tasks completed", value: toNonNegativeInteger(metricsRaw.tasks_completed) },
    { key: "tasks_failed", label: "Tasks failed", value: toNonNegativeInteger(metricsRaw.tasks_failed) },
    { key: "retries", label: "Retries", value: toNonNegativeInteger(metricsRaw.retries) },
    { key: "reviews", label: "Reviews", value: toNonNegativeInteger(metricsRaw.reviews) },
    { key: "findings_total", label: "Findings total", value: toNonNegativeInteger(metricsRaw.findings_total) },
    {
      key: "blocking_findings_resolved",
      label: "Blocking findings resolved",
      value: toNonNegativeInteger(metricsRaw.blocking_findings_resolved),
    },
  ];

  const blockers = Array.isArray(source.blockers)
    ? source.blockers.filter((item) => isPlainObject(item)).map(normalizeBlocker)
    : [];
  const approvals = Array.isArray(source.approvals)
    ? source.approvals.filter((item) => isPlainObject(item)).map(normalizeApproval)
    : [];
  const decisions = Array.isArray(source.decisions)
    ? source.decisions.filter((item) => isPlainObject(item)).map(normalizeDecision)
    : [];
  const failuresRaw = isPlainObject(source.failures) ? source.failures : {};
  const failureCount = toNonNegativeInteger(failuresRaw.count);
  const failureItems = Array.isArray(failuresRaw.items)
    ? failuresRaw.items.filter((item) => isPlainObject(item)).map(normalizeFailure)
    : [];
  const failuresCapped = failureCount > failureItems.length;
  const failureNote = failuresCapped
    ? `Showing ${failureItems.length} of ${failureCount} recorded failures (newest first).`
    : "";

  const openBlockingFindings = toNonNegativeInteger(source.open_blocking_findings);
  const modelLock = normalizeModelLock(source.model_lock);
  const nextActions = Array.isArray(source.next_actions)
    ? source.next_actions
        .map((item) => cleanText(item, { fallback: "", maxLength: 500 }))
        .filter((item) => item.length > 0)
    : [];

  const metaItems = [
    { key: "project_id", label: "Project id", value: displayId },
    { key: "stage", label: "Stage", value: stagePresentation.label },
    { key: "profile", label: "Profile", value: formatScalar(source.profile, "—") },
    { key: "plan_version", label: "Plan version", value: formatPlanVersion(source.plan_version) },
    {
      key: "approved_plan_version",
      label: "Approved plan version",
      value: formatPlanVersion(source.approved_plan_version),
    },
    { key: "current_wave", label: "Current wave", value: currentWave },
    { key: "created_at", label: "Created", value: formatTimestamp(source.created_at) },
    { key: "updated_at", label: "Updated", value: formatTimestamp(source.updated_at) },
    { key: "accepted_at", label: "Accepted", value: formatTimestamp(source.accepted_at, "—") },
    { key: "open_blocking_findings", label: "Open blocking findings", value: openBlockingFindings },
  ];

  const healthHref = validId ? routesCore.projectViewHref(projectId, "health") : null;
  const limitations = [
    formatCore.DERIVED_AUTHORITY_LIMITATION,
    formatCore.VERIFIED_LIMITATION,
    formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
  ];

  return {
    kind: "project",
    malformed,
    projectId,
    validId,
    displayId,
    title: "Project overview",
    idea: cleanText(source.idea, { fallback: "No project idea is recorded.", maxLength: 800 }),
    stage: stagePresentation.status,
    stageLabel: stagePresentation.label,
    stageIcon: stagePresentation.icon,
    stageTone: stagePresentation.tone,
    profile: formatScalar(source.profile, "—"),
    planVersion: formatPlanVersion(source.plan_version),
    approvedPlanVersion: formatPlanVersion(source.approved_plan_version),
    currentWave,
    createdAt: formatTimestamp(source.created_at),
    updatedAt: formatTimestamp(source.updated_at),
    acceptedAt: formatTimestamp(source.accepted_at, "—"),
    degraded: source.degraded === true,
    degradedMessage: source.degraded === true
      ? "Project detail is marked degraded; some canonical data may be unavailable."
      : "",
    metaItems,
    viewLinks,
    rollups: {
      taskTotal,
      taskStatusRows,
      waveTotal,
      waveStatusRows,
      currentWave,
      freshnessRows,
      freshnessNote:
        "Aggregate project freshness summary; \"Summary evaluated at\" timestamps use the project update timestamp (updated_at) when per-task evidence is unavailable, and zero-count rows omit the timestamp. Open the workflow view for per-task evidence.",
      freshnessLimitation: formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
    },
    metrics: metricItems,
    blockers,
    approvals,
    decisions,
    failures: {
      count: failureCount,
      items: failureItems,
      capped: failuresCapped,
      note: failureNote,
    },
    openBlockingFindings,
    healthHref,
    modelLock,
    nextActions,
    limitations,
  };
}

// --------------------------------------------------------------------------- DOM records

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
    return domCore.createElement(
      "p",
      {
        className: "empty-message",
        text: cleanText(opts.emptyText, { fallback: "None recorded.", maxLength: 240 }),
      },
      doc,
    );
  }
  const ul = domCore.createElement(
    "ul",
    {
      className: "data-list",
      attrs: opts.ariaLabel ? { "aria-label": cleanText(opts.ariaLabel, { fallback: "", maxLength: 120 }) } : {},
    },
    doc,
  );
  for (const record of list) {
    if (!record || typeof record !== "object") {
      continue;
    }
    const li = domCore.createElement(
      "li",
      {
        className: "data-item",
        attrs: record.id ? { "data-record-id": cleanText(record.id, { fallback: "", maxLength: 80 }) } : {},
      },
      doc,
    );
    const header = domCore.createElement("div", { className: "data-item-header" }, doc);
    domCore.appendChildren(
      header,
      [
        domCore.createElement("span", {
          className: "data-item-title",
          text: cleanText(record.title || record.id, { fallback: "Record", maxLength: 200 }),
        }, doc),
      ],
      doc,
    );
    if (record.badge) {
      const badge = renderRecordBadge(doc, record.badge);
      domCore.appendChildren(header, [" ", badge], doc);
    }
    const children = [header];
    if (record.body) {
      children.push(
        domCore.createElement("p", {
          className: "data-item-body",
          text: cleanText(record.body, { fallback: "", maxLength: 600 }),
        }, doc),
      );
    }
    const fields = Array.isArray(record.fields) ? record.fields.filter((field) => field && field.label && field.value !== undefined && field.value !== "") : [];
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
  const section = domCore.createElement(
    "section",
    {
      className: `view-section${opts.className ? ` ${opts.className}` : ""}`,
      attrs: {
        "aria-labelledby": id,
        ...(opts.role ? { "data-role": opts.role } : {}),
      },
    },
    doc,
  );
  const headingNode = domCore.createElement("h3", { attrs: { id }, text: cleanText(heading, { fallback: "", maxLength: 120 }) }, doc);
  domCore.appendChildren(section, [headingNode], doc);
  if (opts.description) {
    domCore.appendChildren(
      section,
      [domCore.createElement("p", { className: "section-note", text: cleanText(opts.description, { fallback: "", maxLength: 500 }) }, doc)],
      doc,
    );
  }
  domCore.appendChildren(section, Array.isArray(children) ? children : [children], doc);
  return section;
}

export function renderProjectView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildProjectViewModel({}, opts);
  const section = domCore.createElement(
    "section",
    {
      className: "views-a project-view",
      attrs: {
        "data-role": "project-view",
        "aria-labelledby": "project-view-heading",
      },
    },
    doc,
  );

  const header = domCore.createElement("header", { className: "view-header" }, doc);
  domCore.appendChildren(
    header,
    [
      domCore.createElement("h2", { attrs: { id: "project-view-heading" }, text: "Project overview" }, doc),
      domCore.createElement("p", {
        className: "project-id-line",
        text: `Project: ${safeModel.displayId}`,
      }, doc),
    ],
    doc,
  );
  const badges = [
    {
      key: `stage:${safeModel.stage}`,
      label: `Stage: ${safeModel.stageLabel}`,
      icon: safeModel.stageIcon,
      tone: safeModel.stageTone,
      description: `Project stage is ${safeModel.stageLabel}.`,
    },
  ];
  if (safeModel.degraded) {
    badges.push({
      key: "degraded",
      label: "Degraded",
      icon: "⚠",
      tone: "degraded",
      description: "Project detail is degraded; some canonical data may be unavailable.",
    });
  }
  const badgeRow = renderBadgeRow(doc, badges, { role: "project-badges" });
  if (badgeRow) {
    domCore.appendChildren(header, [badgeRow], doc);
  }
  domCore.appendChildren(
    header,
    [domCore.createElement("p", { className: "view-intro", text: safeModel.idea }, doc)],
    doc,
  );
  domCore.appendChildren(section, [header], doc);

  if (safeModel.degraded) {
    domCore.appendChildren(
      section,
      [
        renderStatusPanel(doc, "degraded", {
          title: "Project detail degraded",
          detail: safeModel.degradedMessage,
          limitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
          recoveryLinks: [
            { label: "Back to projects", href: routesCore.PROJECTS_HASH },
            ...(safeModel.healthHref ? [{ label: "Open health", href: safeModel.healthHref }] : []),
          ],
        }),
      ],
      doc,
    );
  }

  if (safeModel.modelLock.attention) {
    const attention = domCore.createElement(
      "section",
      {
        className: "degraded-banner tone-degraded",
        attrs: { "data-role": "model-lock-attention", role: "status", "aria-live": "polite" },
      },
      doc,
    );
    const badge = renderStatusBadge(doc, {
      key: "model-consistency",
      label: safeModel.modelLock.consistencyLabel,
      icon: safeModel.modelLock.consistencyIcon,
      tone: safeModel.modelLock.consistencyTone,
      description: safeModel.modelLock.consistencyDescription,
    });
    domCore.appendChildren(
      attention,
      [
        badge,
        " ",
        domCore.createElement("span", {
          text: safeModel.modelLock.openViolations > 0
            ? `${safeModel.modelLock.openViolations} open model-lock violation(s) require attention.`
            : "Model consistency requires attention; gates may be blocked until resolved.",
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(section, [attention], doc);
  }

  if (safeModel.viewLinks.length > 0) {
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, safeModel.viewLinks, {
          ariaLabel: "Project views",
          role: "project-view-links",
          heading: "Project views",
          className: "view-links project-view-links",
        }),
      ],
      doc,
    );
  }

  domCore.appendChildren(
    section,
    [
      renderSection(doc, "project-summary-heading", "Project summary", [
        renderDefinitionList(doc, safeModel.metaItems, { ariaLabel: "Project summary fields" }),
      ], { role: "project-summary" }),
    ],
    doc,
  );

  const taskRollupChildren = [
    renderStatGrid(
      doc,
      [{ key: "tasks_total", label: "Tasks total", value: safeModel.rollups.taskTotal }],
      { ariaLabel: "Task total" },
    ),
    domCore.createElement("h4", { text: "Task statuses" }, doc),
    renderStatGrid(doc, safeModel.rollups.taskStatusRows, { ariaLabel: "Task status counts" }),
  ];
  const waveRollupChildren = [
    renderStatGrid(
      doc,
      [
        { key: "waves_total", label: "Waves total", value: safeModel.rollups.waveTotal },
        { key: "current_wave", label: "Current wave", value: safeModel.rollups.currentWave },
      ],
      { ariaLabel: "Wave totals" },
    ),
    domCore.createElement("h4", { text: "Wave statuses" }, doc),
    renderStatGrid(doc, safeModel.rollups.waveStatusRows, { ariaLabel: "Wave status counts" }),
  ];
  domCore.appendChildren(
    section,
    [
      renderSection(doc, "project-task-rollups-heading", "Task rollups", taskRollupChildren, {
        role: "task-rollups",
      }),
      renderSection(doc, "project-wave-rollups-heading", "Wave rollups", waveRollupChildren, {
        role: "wave-rollups",
      }),
      renderFreshnessSummarySection(doc, {
        id: "project-freshness-heading",
        heading: "Task freshness summary",
        rows: safeModel.rollups.freshnessRows,
        emptyText: "No task freshness data is available.",
        note: safeModel.rollups.freshnessNote,
        limitation: safeModel.rollups.freshnessLimitation,
      }),
    ],
    doc,
  );

  domCore.appendChildren(
    section,
    [
      renderSection(
        doc,
        "project-metrics-heading",
        "Metrics",
        [renderStatGrid(doc, safeModel.metrics, { ariaLabel: "Project metrics" })],
        { role: "project-metrics" },
      ),
    ],
    doc,
  );

  const blockerRecords = safeModel.blockers.map((blocker) => ({
    id: blocker.id,
    title: `${blocker.id} — ${blocker.type}`,
    badge: {
      key: blocker.status,
      label: blocker.statusLabel,
      icon: blocker.statusIcon,
      tone: blocker.statusTone,
      description: `Blocker status is ${blocker.statusLabel}.`,
    },
    body: blocker.description,
    fields: [
      { label: "Created", value: blocker.createdAt },
      { label: "Resolution", value: blocker.resolution || "—" },
      { label: "Resolved at", value: blocker.resolvedAt },
    ],
  }));
  const approvalRecords = safeModel.approvals.map((approval) => ({
    id: approval.id,
    title: `${approval.id} — ${approval.action}`,
    badge: {
      key: approval.status,
      label: approval.statusLabel,
      icon: approval.statusIcon,
      tone: approval.statusTone,
      description: `Approval status is ${approval.statusLabel}.`,
    },
    body: approval.details,
    fields: [
      { label: "Requested", value: approval.requestedAt },
      { label: "Granted by", value: approval.grantedBy },
      { label: "New model", value: approval.newModel },
      { label: "Decided at", value: approval.decidedAt },
    ],
  }));
  const decisionRecords = safeModel.decisions.map((decision) => ({
    id: decision.id,
    title: `${decision.id} — ${decision.title}`,
    badge: {
      key: decision.status,
      label: decision.statusLabel,
      icon: decision.statusIcon,
      tone: decision.statusTone,
      description: `Decision status is ${decision.statusLabel}.`,
    },
    fields: [{ label: "File", value: decision.file }],
  }));
  const failureRecords = safeModel.failures.items.map((failure) => ({
    id: failure.id,
    title: `${failure.id} — ${failure.type}`,
    body: failure.reason,
    fields: [
      { label: "Task", value: failure.taskId },
      { label: "Attempt", value: String(failure.attempt) },
      { label: "At", value: failure.at },
    ],
  }));

  const findingsChildren = [
    domCore.createElement("p", {
      className: "section-note",
      text: `Open blocking findings: ${safeModel.openBlockingFindings}`,
    }, doc),
  ];
  if (safeModel.healthHref) {
    findingsChildren.push(
      renderLinkNav(
        doc,
        [
          {
            label: "Open health for validation and finding details",
            href: safeModel.healthHref,
            view: "health",
            focusKey: "project:findings:health",
          },
        ],
        { ariaLabel: "Open blocking findings link", role: "findings-links" },
      ),
    );
  }

  domCore.appendChildren(
    section,
    [
      renderSection(
        doc,
        "project-blockers-heading",
        "Blockers",
        [renderRecordList(doc, blockerRecords, { emptyText: "No blockers recorded.", ariaLabel: "Project blockers" })],
        { role: "project-blockers" },
      ),
      renderSection(
        doc,
        "project-approvals-heading",
        "Approvals",
        [renderRecordList(doc, approvalRecords, { emptyText: "No approvals recorded.", ariaLabel: "Project approvals" })],
        { role: "project-approvals" },
      ),
      renderSection(
        doc,
        "project-decisions-heading",
        "Decisions",
        [renderRecordList(doc, decisionRecords, { emptyText: "No decisions recorded.", ariaLabel: "Project decisions" })],
        { role: "project-decisions" },
      ),
      renderSection(
        doc,
        "project-failures-heading",
        "Failures",
        [
          ...(safeModel.failures.note
            ? [domCore.createElement("p", { className: "section-note", text: safeModel.failures.note }, doc)]
            : []),
          renderRecordList(doc, failureRecords, { emptyText: "No failures recorded.", ariaLabel: "Project failures" }),
        ],
        { role: "project-failures" },
      ),
      renderSection(doc, "project-findings-heading", "Open blocking findings", findingsChildren, {
        role: "project-findings",
      }),
    ],
    doc,
  );

  const modelLock = safeModel.modelLock;
  const consistencyBadge = renderBadgeRow(
    doc,
    [
      {
        key: `model-consistency:${modelLock.consistencyOverall}`,
        label: modelLock.consistencyLabel,
        icon: modelLock.consistencyIcon,
        tone: modelLock.consistencyTone,
        description: modelLock.consistencyDescription,
      },
    ],
    { role: "model-consistency-badge" },
  );
  const modelLockFields = [
    { label: "Locked model", value: modelLock.modelId },
    { label: "Provider", value: modelLock.providerId },
    { label: "Model", value: modelLock.model },
    { label: "Variant", value: modelLock.variant },
    { label: "Lock version", value: modelLock.version },
    { label: "Source", value: modelLock.source },
    { label: "Created", value: modelLock.createdAt },
    { label: "Plugin SHA-256", value: modelLock.pluginSha256 },
    { label: "Runtime enforcement", value: modelLock.runtimeEnforcement },
    { label: "Migrations", value: String(modelLock.migrationCount) },
    { label: "Consistency", value: modelLock.consistencyLabel },
    { label: "Consistency pass", value: modelLock.consistencyPass },
    { label: "Runtime coverage", value: modelLock.runtimeCoverage },
    { label: "Open violations", value: String(modelLock.openViolations) },
  ];
  const modelLockChildren = [];
  if (consistencyBadge) {
    modelLockChildren.push(consistencyBadge);
  }
  modelLockChildren.push(renderDefinitionList(doc, modelLockFields, { ariaLabel: "Model lock summary fields" }));
  modelLockChildren.push(
    domCore.createElement("p", {
      className: "limitation-note",
      attrs: { "data-limitation": "verified-dispatch" },
      text: modelLock.verifiedLimitation,
    }, doc),
  );
  modelLockChildren.push(
    domCore.createElement("p", {
      className: "limitation-note",
      attrs: { "data-limitation": "derived-authority" },
      text: modelLock.authorityLimitation,
    }, doc),
  );
  domCore.appendChildren(
    section,
    [
      renderSection(doc, "project-model-lock-heading", "Model lock summary", modelLockChildren, {
        role: "model-lock-summary",
        description: "Read-only model-lock summary from canonical status output.",
      }),
    ],
    doc,
  );

  domCore.appendChildren(
    section,
    [
      renderSection(
        doc,
        "project-next-actions-heading",
        "Next actions",
        [
          renderTextList(doc, safeModel.nextActions, {
            emptyText: "No next actions reported.",
            ariaLabel: "Project next actions",
            className: "text-list next-actions",
          }),
        ],
        { role: "project-next-actions" },
      ),
      renderSection(
        doc,
        "project-limitations-heading",
        "Limitations",
        [
          renderTextList(doc, safeModel.limitations, {
            emptyText: "No limitations reported.",
            ariaLabel: "Project limitations",
            className: "text-list limitation-list",
          }),
        ],
        { role: "project-limitations" },
      ),
    ],
    doc,
  );

  return section;
}

export function renderProjectLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading project",
    detail: `Reading canonical project detail${suffix} from the local read-only API.`,
  });
}

export function renderProjectError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const recoveryLinks = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (projectId) {
    recoveryLinks.push({
      label: "Project health",
      href: routesCore.projectViewHref(projectId, "health"),
    });
  }
  return renderStatusPanel(doc, info.degraded ? "degraded" : "error", {
    title: info.degraded ? "Project detail unavailable (degraded)" : "Unable to load project",
    detail: info.message,
    errorCode: info.code,
    limitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
    recoveryLinks,
    retry: opts.onRetry
      ? { label: "Retry", role: "retry", focusKey: "project:retry" }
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
    throw new Error("Project view requires a container and document.");
  }
  const apiGet = resolveApiGet(ctx);
  const projectId = resolveProjectId(ctx);
  const state = {
    destroyed: false,
    generation: 0,
    previousModel: null,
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
          ? (patch) => ctx.stateStore.updateViewState("overview", patch)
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
    replaceContainer(container, [
      renderProjectError(doc, invalid, { projectId: null, onRetry: null }),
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

  const apiPath = projectDetailApiPath(projectId);

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderProjectLoading(doc, projectId)]);
    }
    try {
      const data = await apiGet(apiPath);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      if (!isPlainObject(data)) {
        const shapeError = new Error("Project detail response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildProjectViewModel(data, { projectId, now: ctx.now });
      state.previousModel = model;
      replaceContainer(container, [renderProjectView(doc, model, { now: ctx.now })]);
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      if (opts.revision) {
        updateRevision(opts.revision);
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
          title: info.degraded ? "Project refresh degraded" : "Project refresh failed",
          detail: `${info.message} Showing previously loaded project detail.`,
          limitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
          recoveryLinks: [
            { label: "Back to projects", href: routesCore.PROJECTS_HASH },
            { label: "Project health", href: routesCore.projectViewHref(projectId, "health") },
          ],
          retry: { label: "Retry", role: "retry", focusKey: "project:retry" },
          onRetry: () => load({ showLoading: false, focusKey: "project:retry" }),
        });
        replaceContainer(container, [notice, renderProjectView(doc, state.previousModel, { now: ctx.now })]);
      } else {
        replaceContainer(container, [
          renderProjectError(doc, error, {
            projectId,
            onRetry: () => load({ showLoading: false, focusKey: "project:retry" }),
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
  VIEW_MODULE_STYLESHEET,
  buildProjectViewModel,
  mount,
  projectDetailApiPath,
  renderProjectError,
  renderProjectLoading,
  renderProjectView,
  styles,
};
