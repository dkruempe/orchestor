/**
 * Phase 2 agents catalog/usage view.
 *
 * Consumes `GET /api/projects/{projectId}/agents` through the injected
 * read-only API client and renders catalog metadata, every catalog agent
 * (including zero-usage agents), allowed delegates, usage counts, profile vs
 * assigned/override reasons, verification levels with the dispatch-level
 * qualification, and per-usage-surface task freshness (state + reason +
 * last-evidence timestamp + limitation). Session references are always shown
 * as redacted opaque labels. All state strings are rendered as inert text via
 * `dom.mjs`; no mutation controls exist.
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
import {
  buildRecoveryLinks,
  cleanStringList,
  dedupeStrings,
  ensureViewsBStylesheet,
  formatSessionRef,
  renderErrorPanel,
  renderFreshnessBlock,
  renderGroupHeader,
  renderGroupSection,
  renderRefreshNotice,
  renderVerificationSurface,
  toNonNegativeInteger,
} from "./model-lock.mjs";

export const VIEW_STYLESHEET = "/static/css/views-b.css";
export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

export const AGENTS_API_SUFFIX = "/agents";
/**
 * Bounded initial-render contract for the agents view.
 *
 * Task-usage surfaces are collapsed inside native `<details>/<summary>`
 * disclosures and rendered lazily on the first open/toggle event. The
 * documented initial DOM node cap (all elements in the rendered view before
 * any expansion) keeps the 300-task fixture view bounded; full task usage,
 * freshness, overrides, reviews and verification data remain available on
 * expansion without truncation.
 */
export const AGENTS_INITIAL_DOM_NODE_CAP = 3000;
export const AGENTS_LAZY_DISCLOSURE = true;
export const AGENTS_TASK_USAGE_INITIAL_RENDER_LIMIT = 0;
const VERIFICATION_LEVELS = Object.freeze([
  "CONFIGURATION_VERIFIED",
  "VERIFIED",
  "UNVERIFIED",
  "MISMATCH",
]);

export function agentsApiPath(projectId) {
  return buildProjectApiPath(projectId, AGENTS_API_SUFFIX);
}

function normalizeOverride(item) {
  const source = isPlainObject(item) ? item : {};
  return {
    taskId: cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    agentProfile: cleanText(source.agent_profile, { fallback: "—", maxLength: 120 }),
    assignedAgent: cleanText(source.assigned_agent, { fallback: "—", maxLength: 120 }),
    reason: cleanText(source.reason, { fallback: "No reason recorded.", maxLength: 500 }),
  };
}

function normalizeTaskUsage(item, index, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const source = isPlainObject(item) ? item : {};
  const status = getStatusPresentation(
    typeof source.status === "string" && source.status.trim() ? source.status : "UNKNOWN",
  );
  const freshnessRaw = isPlainObject(source.freshness) ? { ...source.freshness } : {};
  const freshness = formatCore.formatFreshness(freshnessRaw, {
    now: opts.now,
    includeLimitation: true,
  });
  const overrideRaw = isPlainObject(source.assignment_override) ? source.assignment_override : null;
  const agentProfile = cleanText(source.agent_profile, { fallback: "—", maxLength: 120 });
  const assignedAgent = cleanText(source.assigned_agent, { fallback: "—", maxLength: 120 });
  let assignmentOverride = null;
  if (overrideRaw) {
    assignmentOverride = {
      from: cleanText(overrideRaw.from, { fallback: agentProfile, maxLength: 120 }),
      to: cleanText(overrideRaw.to, { fallback: assignedAgent, maxLength: 120 }),
      reason: cleanText(overrideRaw.reason, { fallback: "No reason recorded.", maxLength: 500 }),
    };
  } else if (agentProfile !== "—" && assignedAgent !== "—" && agentProfile !== assignedAgent) {
    assignmentOverride = {
      from: agentProfile,
      to: assignedAgent,
      reason: "No reason recorded.",
    };
  }
  const verification = cleanText(source.model_verification, {
    fallback: "",
    maxLength: 40,
  }).toUpperCase() || "UNKNOWN";
  const verificationMeta = getVerificationPresentation(verification);
  return {
    taskId: cleanText(source.task_id, { fallback: `Task ${index + 1}`, maxLength: 80 }),
    title: cleanText(source.title, { fallback: "Untitled task", maxLength: 300 }),
    wave: cleanText(source.wave, { fallback: "—", maxLength: 80 }),
    status: status.status,
    statusLabel: status.label,
    statusIcon: status.icon,
    statusTone: status.tone,
    freshnessRaw,
    freshness: {
      state: freshness.state,
      label: freshness.label,
      icon: freshness.icon,
      tone: freshness.tone,
      reason: freshness.reason,
      reasonCode: freshness.reasonCode,
      evidence_at: freshness.evidence_at,
      evidenceLabel: freshness.evidenceLabel,
      limitation: freshness.limitation,
      ariaLabel: freshness.ariaLabel,
    },
    agentProfile,
    assignedAgent,
    assignmentOverride,
    hasOverride: Boolean(assignmentOverride),
    modelVerification: verificationMeta.level,
    modelVerificationLabel: verificationMeta.label,
    modelVerificationLimit: verificationMeta.limitation,
    attempts: toNonNegativeInteger(source.attempts),
  };
}

function normalizeReview(item) {
  const source = isPlainObject(item) ? item : {};
  const verdict = getStatusPresentation(
    typeof source.verdict === "string" && source.verdict.trim() ? source.verdict : "UNKNOWN",
  );
  return {
    reviewId: cleanText(source.review_id, { fallback: "—", maxLength: 80 }),
    phase: cleanText(source.phase, { fallback: "—", maxLength: 40 }),
    wave: cleanText(source.wave, { fallback: "—", maxLength: 80 }),
    dimension: cleanText(source.dimension, { fallback: "—", maxLength: 80 }),
    verdict: verdict.status,
    verdictLabel: verdict.label,
    verdictIcon: verdict.icon,
    verdictTone: verdict.tone,
    planVersion: formatScalar(source.plan_version, "—"),
    round: formatScalar(source.round, "—"),
    waveGeneration: formatScalar(source.wave_generation, "—"),
  };
}

function normalizePlannerRole(item) {
  const source = isPlainObject(item) ? item : {};
  return {
    role: cleanText(source.role, { fallback: "planner", maxLength: 80 }),
    planVersion: formatScalar(source.plan_version, "—"),
    alternativeId: cleanText(source.alternative_id, { fallback: "—", maxLength: 80 }),
    strategy: cleanText(source.strategy, { fallback: "—", maxLength: 300 }),
  };
}

function normalizeAgentDelegationCheck(item, index) {
  const source = isPlainObject(item) ? item : {};
  const verification = cleanText(source.verification_level, {
    fallback: "UNKNOWN",
    maxLength: 40,
  }).toUpperCase();
  return {
    id: cleanText(source.id, { fallback: `Delegation ${index + 1}`, maxLength: 80 }),
    at: formatTimestamp(source.at, "Not recorded"),
    stage: cleanText(source.stage, { fallback: "—", maxLength: 100 }),
    taskId: cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    reviewId: cleanText(source.review_id, { fallback: "—", maxLength: 80 }),
    delegationDepth: toNonNegativeInteger(source.delegation_depth),
    parentSession: formatSessionRef(source.parent_session),
    childSession: formatSessionRef(source.child_session),
    verificationLevel: verification,
    result: cleanText(source.result, { fallback: "—", maxLength: 40 }),
    source: cleanText(source.source, { fallback: "—", maxLength: 200 }),
    lockVersion: formatScalar(source.lock_version, "—"),
    verifiedAt: formatTimestamp(source.verified_at, "—"),
  };
}

function normalizeRuntimeObservation(item) {
  const source = isPlainObject(item) ? item : {};
  const matched = typeof source.matched === "boolean"
    ? (source.matched ? "Matched" : "Not matched")
    : "—";
  return {
    id: cleanText(source.id, { fallback: "Observation", maxLength: 80 }),
    kind: cleanText(source.kind, { fallback: "—", maxLength: 80 }),
    matched,
    matchedBool: source.matched === true,
    lockVersion: formatScalar(source.lock_version, "—"),
    taskId: cleanText(source.task_id, { fallback: "—", maxLength: 80 }),
    observedAt: formatTimestamp(source.observed_at, "Not recorded"),
  };
}

function normalizeAgent(entry, index, options) {
  const source = isPlainObject(entry) ? entry : {};
  const usageRaw = isPlainObject(source.usage) ? source.usage : {};
  const allowedDelegates = Array.isArray(source.allowed_delegates)
    ? source.allowed_delegates
        .map((value) => cleanText(value, { fallback: "", maxLength: 120 }))
        .filter((value) => value.length > 0)
    : [];
  const profileTasks = Array.isArray(usageRaw.profile_tasks)
    ? usageRaw.profile_tasks
        .filter(isPlainObject)
        .map((item, taskIndex) => normalizeTaskUsage(item, taskIndex, options))
    : [];
  const assignedTasks = Array.isArray(usageRaw.assigned_tasks)
    ? usageRaw.assigned_tasks
        .filter(isPlainObject)
        .map((item, taskIndex) => normalizeTaskUsage(item, taskIndex, options))
    : [];
  const assignmentOverrides = Array.isArray(usageRaw.assignment_overrides)
    ? usageRaw.assignment_overrides.filter(isPlainObject).map(normalizeOverride)
    : [];
  const reviews = Array.isArray(usageRaw.reviews)
    ? usageRaw.reviews.filter(isPlainObject).map(normalizeReview)
    : [];
  const plannerRoles = Array.isArray(usageRaw.planner_roles)
    ? usageRaw.planner_roles.filter(isPlainObject).map(normalizePlannerRole)
    : [];
  const delegationChecks = Array.isArray(usageRaw.delegation_checks)
    ? usageRaw.delegation_checks
        .filter(isPlainObject)
        .map((item, checkIndex) => normalizeAgentDelegationCheck(item, checkIndex))
    : [];
  const runtimeObservations = Array.isArray(usageRaw.runtime_observations)
    ? usageRaw.runtime_observations.filter(isPlainObject).map(normalizeRuntimeObservation)
    : [];
  const levelsRaw = isPlainObject(usageRaw.verification_levels) ? usageRaw.verification_levels : {};
  const verificationLevels = VERIFICATION_LEVELS.map((level) => ({
    level,
    label: formatCore.formatVerificationLevel(level).label,
    count: toNonNegativeInteger(levelsRaw[level]),
  }));
  const activityCount = toNonNegativeInteger(usageRaw.activity_count);
  const zeroUsage =
    profileTasks.length === 0 &&
    assignedTasks.length === 0 &&
    assignmentOverrides.length === 0 &&
    reviews.length === 0 &&
    plannerRoles.length === 0 &&
    delegationChecks.length === 0 &&
    runtimeObservations.length === 0 &&
    activityCount === 0 &&
    verificationLevels.every((entryLevel) => entryLevel.count === 0);
  const role = cleanText(source.role, { fallback: "", maxLength: 500 });
  const specialty = cleanText(source.specialty, { fallback: "", maxLength: 120 });
  const dimension = cleanText(source.dimension, { fallback: "", maxLength: 120 });
  const descriptorParts = [];
  if (role) {
    descriptorParts.push(role);
  }
  if (specialty) {
    descriptorParts.push(`Specialty: ${specialty}`);
  }
  if (dimension) {
    descriptorParts.push(`Dimension: ${dimension}`);
  }
  return {
    id: cleanText(source.id, { fallback: `agent-${index + 1}`, maxLength: 120 }),
    kind: cleanText(source.kind, { fallback: "agent", maxLength: 40 }),
    role: role || "—",
    specialty: specialty || "—",
    dimension: dimension || "—",
    descriptor: descriptorParts.length > 0 ? descriptorParts.join("; ") : "—",
    allowedDelegates,
    profileTasks,
    assignedTasks,
    assignmentOverrides,
    reviews,
    plannerRoles,
    delegationChecks,
    runtimeObservations,
    verificationLevels,
    activityCount,
    zeroUsage,
    usage: {
      profileTaskCount: profileTasks.length,
      assignedTaskCount: assignedTasks.length,
      overrideCount: assignmentOverrides.length,
      reviewCount: reviews.length,
      plannerRoleCount: plannerRoles.length,
      delegationCheckCount: delegationChecks.length,
      runtimeObservationCount: runtimeObservations.length,
      activityCount,
    },
  };
}

export function buildAgentsViewModel(data, options = {}) {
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
  const catalogRaw = isPlainObject(source.catalog) ? source.catalog : {};
  const catalog = {
    schemaVersion: cleanText(catalogRaw.schema_version, { fallback: "—", maxLength: 40 }),
    primary: cleanText(catalogRaw.primary, { fallback: "—", maxLength: 120 }),
    agentCount: toNonNegativeInteger(catalogRaw.agent_count),
  };
  const agentsRaw = Array.isArray(source.agents) ? source.agents : [];
  const agents = agentsRaw
    .filter(isPlainObject)
    .map((entry, index) => normalizeAgent(entry, index, { now: opts.now }));
  const agentCount = Number.isInteger(source.agent_count) && source.agent_count >= 0
    ? source.agent_count
    : agents.length;
  const zeroUsageCount = agents.filter((agent) => agent.zeroUsage).length;
  const empty = agents.length === 0 && !malformed;
  const limitations = dedupeStrings([
    formatCore.VERIFIED_LIMITATION,
    formatCore.ACTIVE_NOT_LIVENESS_LIMITATION,
    ...cleanStringList(source.limitations),
  ]);
  return {
    kind: "agents",
    malformed,
    projectId,
    validId,
    displayId,
    catalog,
    agentCount,
    catalogAgentCount: catalog.agentCount,
    agents,
    zeroUsageCount,
    empty,
    emptyMessage: "The agent catalog returned no agents for this project.",
    limitations,
    verifiedLimitation: formatCore.VERIFIED_LIMITATION,
    authorityLimitation: formatCore.DERIVED_AUTHORITY_LIMITATION,
  };
}

// --------------------------------------------------------------------------- DOM rendering

function renderTaskStatusBadge(doc, task) {
  return renderStatusBadge(doc, {
    key: `task:${task.status}`,
    label: task.statusLabel,
    icon: task.statusIcon,
    tone: task.statusTone,
    description: `Task status is ${task.statusLabel}.`,
  });
}

function renderTaskUsageCard(doc, task, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const surface = opts.surface === "assigned" ? "assigned" : "profile";
  const article = domCore.createElement(
    "article",
    {
      className: "vb-task-usage",
      attrs: {
        "data-role": "task-usage",
        "data-surface": surface,
        "data-task-id": cleanText(task.taskId, { fallback: "", maxLength: 80 }),
      },
    },
    doc,
  );
  const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
  domCore.appendChildren(
    header,
    [
      domCore.createElement("span", {
        className: "vb-record-title",
        text: cleanText(`${task.taskId} — ${task.title}`, {
          fallback: task.taskId,
          maxLength: 340,
        }),
      }, doc),
      " ",
      renderTaskStatusBadge(doc, task),
    ],
    doc,
  );
  domCore.appendChildren(article, [header], doc);

  // Freshness surface for this usage entry (state + reason + evidence + limitation).
  domCore.appendChildren(
    article,
    [renderFreshnessBlock(doc, task.freshnessRaw, {
      now: opts.now,
      role: "task-freshness",
    })],
    doc,
  );

  const fields = [
    { label: "Task id", value: task.taskId },
    { label: "Title", value: task.title },
    { label: "Wave", value: task.wave },
    { label: "Assignment status", value: `${task.statusLabel} (${task.status})` },
    { label: "Profile (canonical)", value: task.agentProfile },
    { label: "Assigned agent", value: task.assignedAgent },
    { label: "Attempts", value: String(task.attempts) },
    {
      label: "Model verification",
      value: renderVerificationSurface(doc, task.modelVerification, {
        role: "task-verification",
        includeLimitation: true,
      }),
    },
  ];
  if (task.assignmentOverride) {
    fields.push(
      {
        label: "Override from",
        value: task.assignmentOverride.from,
      },
      {
        label: "Override to",
        value: task.assignmentOverride.to,
      },
      {
        label: "Override reason",
        value: task.assignmentOverride.reason,
      },
    );
  }
  domCore.appendChildren(
    article,
    [
      renderDefinitionList(doc, fields, {
        className: "definition-list vb-dl",
        ariaLabel: `${surface} usage fields for ${task.taskId}`,
      }),
    ],
    doc,
  );
  return article;
}

function renderTaskSurface(doc, tasks, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const list = Array.isArray(tasks) ? tasks : [];
  const surface = opts.surface === "assigned" ? "assigned" : "profile";
  const heading = domCore.createElement("h5", {
    text: `${opts.title || "Tasks"} (${list.length})`,
  }, doc);
  if (list.length === 0) {
    return [
      heading,
      domCore.createElement("p", {
        className: "empty-message",
        text: cleanText(opts.emptyText, {
          fallback: "No tasks recorded for this usage surface.",
          maxLength: 240,
        }),
      }, doc),
    ];
  }
  const ul = domCore.createElement(
    "ul",
    {
      className: "vb-list",
      attrs: { "aria-label": cleanText(opts.ariaLabel, { fallback: "Task usage", maxLength: 140 }) },
    },
    doc,
  );
  for (const task of list) {
    const li = domCore.createElement("li", { className: "vb-list-item" }, doc);
    domCore.appendChildren(
      li,
      [renderTaskUsageCard(doc, task, { now: opts.now, surface })],
      doc,
    );
    domCore.appendChildren(ul, [li], doc);
  }
  return [heading, ul];
}

function renderAgentVerificationLevels(doc, agent) {
  const ul = domCore.createElement(
    "ul",
    {
      className: "vb-level-list",
      attrs: { "aria-label": `Verification levels for ${agent.id}` },
    },
    doc,
  );
  for (const level of agent.verificationLevels) {
    const li = domCore.createElement(
      "li",
      {
        className: "vb-level-item",
        attrs: {
          "data-verification-level": level.level,
          "data-count": String(level.count),
        },
      },
      doc,
    );
    domCore.appendChildren(
      li,
      [
        domCore.createElement("span", {
          className: "vb-level-label",
          text: `${level.label}: `,
        }, doc),
        domCore.createElement("span", {
          className: "vb-level-count",
          text: String(level.count),
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(ul, [li], doc);
  }
  return ul;
}

function renderAgentDetailContent(doc, agent, index, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const article = domCore.createElement(
    "div",
    {
      className: "vb-agent-detail-content",
      attrs: {
        "data-role": "agent-detail-content",
        "data-agent-id": agent.id,
      },
    },
    doc,
  );

  domCore.appendChildren(
    article,
    [
      renderDefinitionList(
        doc,
        [
          { label: "Agent id", value: agent.id },
          { label: "Kind", value: agent.kind },
          { label: "Role", value: agent.role },
          { label: "Specialty", value: agent.specialty },
          { label: "Dimension", value: agent.dimension },
          { label: "Allowed delegates", value: agent.allowedDelegates.length > 0 ? agent.allowedDelegates.join(", ") : "None" },
          { label: "Profile tasks", value: String(agent.usage.profileTaskCount) },
          { label: "Assigned tasks", value: String(agent.usage.assignedTaskCount) },
          { label: "Assignment overrides", value: String(agent.usage.overrideCount) },
          { label: "Reviews", value: String(agent.usage.reviewCount) },
          { label: "Planner roles", value: String(agent.usage.plannerRoleCount) },
          { label: "Delegation checks", value: String(agent.usage.delegationCheckCount) },
          { label: "Runtime observations", value: String(agent.usage.runtimeObservationCount) },
          { label: "Activity events", value: String(agent.usage.activityCount) },
          { label: "Usage state", value: agent.zeroUsage ? "Zero usage recorded" : "Usage recorded" },
        ],
        { className: "definition-list vb-dl", ariaLabel: `Catalog metadata for ${agent.id}` },
      ),
    ],
    doc,
  );

  // Allowed delegates list.
  domCore.appendChildren(article, [domCore.createElement("h5", { text: "Allowed delegates" }, doc)], doc);
  if (agent.allowedDelegates.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-tag-list", attrs: { "aria-label": `Allowed delegates for ${agent.id}` } },
      doc,
    );
    for (const delegate of agent.allowedDelegates) {
      const li = domCore.createElement("li", { className: "vb-tag", text: delegate }, doc);
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No allowed delegates.",
    }, doc)], doc);
  }

  // Verification levels with dispatch-level qualification.
  domCore.appendChildren(article, [domCore.createElement("h5", { text: "Verification levels" }, doc)], doc);
  domCore.appendChildren(article, [renderAgentVerificationLevels(doc, agent)], doc);
  domCore.appendChildren(article, [domCore.createElement("p", {
    className: "limitation-note",
    attrs: { "data-limitation": "verified-dispatch" },
    text: formatCore.VERIFIED_LIMITATION,
  }, doc)], doc);

  // Task usage surfaces.
  domCore.appendChildren(
    article,
    renderTaskSurface(doc, agent.profileTasks, {
      title: "Profile tasks",
      surface: "profile",
      emptyText: "No tasks use this agent profile.",
      ariaLabel: `Profile tasks for ${agent.id}`,
      now: opts.now,
    }),
    doc,
  );
  domCore.appendChildren(
    article,
    renderTaskSurface(doc, agent.assignedTasks, {
      title: "Assigned tasks",
      surface: "assigned",
      emptyText: "No tasks are assigned to this agent.",
      ariaLabel: `Assigned tasks for ${agent.id}`,
      now: opts.now,
    }),
    doc,
  );

  // Assignment overrides (profile vs override reason).
  domCore.appendChildren(article, [domCore.createElement("h5", {
    text: `Assignment overrides (${agent.assignmentOverrides.length})`,
  }, doc)], doc);
  if (agent.assignmentOverrides.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-list", attrs: { "aria-label": `Assignment overrides for ${agent.id}` } },
      doc,
    );
    for (const override of agent.assignmentOverrides) {
      const li = domCore.createElement(
        "li",
        { className: "vb-record", attrs: { "data-role": "assignment-override" } },
        doc,
      );
      domCore.appendChildren(
        li,
        [
          domCore.createElement("span", {
            className: "vb-record-title",
            text: `${override.taskId}: profile ${override.agentProfile} → assigned ${override.assignedAgent}`,
          }, doc),
          domCore.createElement("p", {
            className: "vb-record-body",
            text: `Override reason: ${override.reason}`,
          }, doc),
        ],
        doc,
      );
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No assignment overrides recorded.",
    }, doc)], doc);
  }

  // Reviews.
  domCore.appendChildren(article, [domCore.createElement("h5", {
    text: `Reviews (${agent.reviews.length})`,
  }, doc)], doc);
  if (agent.reviews.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-list", attrs: { "aria-label": `Reviews for ${agent.id}` } },
      doc,
    );
    for (const review of agent.reviews) {
      const li = domCore.createElement(
        "li",
        { className: "vb-record", attrs: { "data-role": "agent-review" } },
        doc,
      );
      const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
      domCore.appendChildren(
        header,
        [
          domCore.createElement("span", {
            className: "vb-record-title",
            text: `${review.reviewId} — ${review.dimension}`,
          }, doc),
          " ",
          renderStatusBadge(doc, {
            key: `verdict:${review.verdict}`,
            label: review.verdictLabel,
            icon: review.verdictIcon,
            tone: review.verdictTone,
            description: `Review verdict is ${review.verdictLabel}.`,
          }),
        ],
        doc,
      );
      domCore.appendChildren(
        li,
        [
          header,
          renderDefinitionList(
            doc,
            [
              { label: "Review id", value: review.reviewId },
              { label: "Phase", value: review.phase },
              { label: "Wave", value: review.wave },
              { label: "Dimension", value: review.dimension },
              { label: "Verdict", value: review.verdict },
              { label: "Plan version", value: review.planVersion },
              { label: "Round", value: review.round },
              { label: "Wave generation", value: review.waveGeneration },
            ],
            { className: "definition-list vb-dl", ariaLabel: `Review fields for ${review.reviewId}` },
          ),
        ],
        doc,
      );
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No reviews recorded for this agent.",
    }, doc)], doc);
  }

  // Planner roles.
  domCore.appendChildren(article, [domCore.createElement("h5", {
    text: `Planner roles (${agent.plannerRoles.length})`,
  }, doc)], doc);
  if (agent.plannerRoles.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-list", attrs: { "aria-label": `Planner roles for ${agent.id}` } },
      doc,
    );
    for (const role of agent.plannerRoles) {
      const li = domCore.createElement(
        "li",
        { className: "vb-record", attrs: { "data-role": "planner-role" } },
        doc,
      );
      domCore.appendChildren(
        li,
        [
          domCore.createElement("span", { className: "vb-record-title", text: role.role }, doc),
          domCore.createElement("p", {
            className: "vb-record-body",
            text: `Plan version: ${role.planVersion}; Alternative id: ${role.alternativeId}; Strategy: ${role.strategy}`,
          }, doc),
        ],
        doc,
      );
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No planner roles recorded for this agent.",
    }, doc)], doc);
  }

  // Delegation checks (redacted session labels only).
  domCore.appendChildren(article, [domCore.createElement("h5", {
    text: `Delegation checks (${agent.delegationChecks.length})`,
  }, doc)], doc);
  if (agent.delegationChecks.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-list", attrs: { "aria-label": `Delegation checks for ${agent.id}` } },
      doc,
    );
    for (const check of agent.delegationChecks) {
      const li = domCore.createElement(
        "li",
        { className: "vb-record", attrs: { "data-role": "agent-delegation-check" } },
        doc,
      );
      const header = domCore.createElement("div", { className: "vb-record-header" }, doc);
      domCore.appendChildren(
        header,
        [
          domCore.createElement("span", {
            className: "vb-record-title",
            text: `${check.id} — ${check.stage}`,
          }, doc),
          " ",
          renderVerificationSurface(doc, check.verificationLevel, {
            role: "delegation-verification",
            includeLimitation: true,
          }),
        ],
        doc,
      );
      domCore.appendChildren(
        li,
        [
          header,
          renderDefinitionList(
            doc,
            [
              { label: "At", value: check.at },
              { label: "Agent", value: agent.id },
              { label: "Task", value: check.taskId },
              { label: "Review", value: check.reviewId },
              { label: "Delegation depth", value: String(check.delegationDepth) },
              { label: "Parent session (redacted)", value: check.parentSession },
              { label: "Child session (redacted)", value: check.childSession },
              { label: "Verification level", value: check.verificationLevel },
              { label: "Result", value: check.result },
              { label: "Source", value: check.source },
              { label: "Lock version", value: check.lockVersion },
              { label: "Verified at", value: check.verifiedAt },
            ],
            { className: "definition-list vb-dl", ariaLabel: `Delegation check fields for ${check.id}` },
          ),
        ],
        doc,
      );
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No delegation checks recorded for this agent.",
    }, doc)], doc);
  }

  // Runtime observations.
  domCore.appendChildren(article, [domCore.createElement("h5", {
    text: `Runtime observations (${agent.runtimeObservations.length})`,
  }, doc)], doc);
  if (agent.runtimeObservations.length > 0) {
    const ul = domCore.createElement(
      "ul",
      { className: "vb-list", attrs: { "aria-label": `Runtime observations for ${agent.id}` } },
      doc,
    );
    for (const observation of agent.runtimeObservations) {
      const li = domCore.createElement(
        "li",
        { className: "vb-record", attrs: { "data-role": "runtime-observation" } },
        doc,
      );
      domCore.appendChildren(
        li,
        [
          domCore.createElement("span", {
            className: "vb-record-title",
            text: `${observation.id} — ${observation.kind}`,
          }, doc),
          domCore.createElement("p", {
            className: "vb-record-body",
            text: `Matched: ${observation.matched}; Lock version: ${observation.lockVersion}; Task: ${observation.taskId}; Observed at: ${observation.observedAt}`,
          }, doc),
        ],
        doc,
      );
      domCore.appendChildren(ul, [li], doc);
    }
    domCore.appendChildren(article, [ul], doc);
  } else {
    domCore.appendChildren(article, [domCore.createElement("p", {
      className: "empty-message",
      text: "No runtime observations recorded for this agent.",
    }, doc)], doc);
  }

  return article;
}

function renderAgentDetail(doc, agent, index, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const headingId = `vb-agent-heading-${index}`;
  const bodyId = `vb-agent-body-${index}`;
  const article = domCore.createElement(
    "article",
    {
      className: "vb-agent-detail",
      attrs: {
        "data-role": "agent-detail",
        "data-agent-id": agent.id,
        "aria-labelledby": headingId,
        "data-disclosure": "collapsed",
      },
    },
    doc,
  );
  const heading = domCore.createElement("h4", {
    attrs: { id: headingId },
    text: agent.id,
  }, doc);
  const badges = [
    {
      key: `kind:${agent.kind}`,
      label: `Kind: ${agent.kind}`,
      icon: "◆",
      tone: "derived",
      description: `Agent kind is ${agent.kind}.`,
    },
  ];
  if (agent.zeroUsage) {
    badges.push({
      key: "zero-usage",
      label: "Zero usage recorded",
      icon: "○",
      tone: "idle",
      description: "No recorded tasks, reviews, checks or activity reference this agent.",
    });
  }
  const badgeRow = renderBadgeRow(doc, badges, { role: "agent-badges" });
  const summaryLine = domCore.createElement("p", {
    className: "vb-agent-summary",
    attrs: { "data-role": "agent-summary" },
    text: cleanText(
      `${agent.descriptor}; ${agent.usage.profileTaskCount} profile task(s); ${agent.usage.assignedTaskCount} assigned task(s); ${agent.usage.overrideCount} override(s); ${agent.usage.reviewCount} review(s); ${agent.usage.activityCount} activity event(s)${agent.zeroUsage ? "; Zero usage recorded" : ""}`,
      { fallback: agent.id, maxLength: 700 },
    ),
  }, doc);

  // A bounded freshness sample (one per agent, independent of task count)
  // keeps the initial view informative; full per-task freshness is rendered
  // lazily inside the disclosure body.
  const sampleTask = agent.profileTasks[0] || agent.assignedTasks[0] || null;
  const sampleFreshness = sampleTask
    ? renderFreshnessBlock(doc, sampleTask.freshnessRaw, {
        now: opts.now,
        role: "agent-freshness-sample",
      })
    : null;

  const details = domCore.createElement(
    "details",
    {
      className: "vb-disclosure",
      attrs: {
        "data-role": "agent-disclosure",
        "data-agent-id": agent.id,
        "data-rendered": "false",
      },
    },
    doc,
  );
  const summary = domCore.createElement(
    "summary",
    {
      className: "vb-disclosure-summary",
      attrs: {
        "data-role": "agent-disclosure-summary",
        "aria-controls": bodyId,
      },
      text: cleanText(
        `Usage details for ${agent.id}: ${agent.usage.profileTaskCount} profile task(s), ${agent.usage.assignedTaskCount} assigned task(s)`,
        { fallback: `Usage details for ${agent.id}`, maxLength: 240 },
      ),
    },
    doc,
  );
  const body = domCore.createElement(
    "div",
    {
      className: "vb-disclosure-body",
      attrs: {
        id: bodyId,
        "data-role": "agent-detail-body",
        "data-rendered": "false",
      },
    },
    doc,
  );
  const renderBodyOnce = () => {
    if (body.getAttribute("data-rendered") === "true") {
      return;
    }
    domCore.appendChildren(
      body,
      [renderAgentDetailContent(doc, agent, index, { now: opts.now })],
      doc,
    );
    domCore.setAttributeSafe(body, "data-rendered", "true");
    domCore.setAttributeSafe(details, "data-rendered", "true");
  };
  // Native <details>/<summary> provides disclosure semantics, keyboard
  // activation (Enter/Space) and focus handling; the body is rendered on the
  // first toggle/open event and cached so repeated toggles never lose data.
  details.addEventListener("toggle", () => {
    const isOpen = details.hasAttribute("open") || details.open === true;
    if (isOpen) {
      renderBodyOnce();
    }
  });
  domCore.appendChildren(details, [summary, body], doc);

  domCore.appendChildren(article, [heading], doc);
  if (badgeRow) {
    domCore.appendChildren(article, [badgeRow], doc);
  }
  domCore.appendChildren(article, [summaryLine], doc);
  if (sampleFreshness) {
    domCore.appendChildren(article, [sampleFreshness], doc);
  }
  domCore.appendChildren(article, [details], doc);
  return article;
}

function renderAgentCatalogTable(doc, agents) {
  const wrap = domCore.createElement(
    "div",
    {
      className: "vb-table-wrap",
      attrs: {
        role: "region",
        "aria-label": "Agent catalog table",
        tabindex: "0",
      },
    },
    doc,
  );
  const table = domCore.createElement(
    "table",
    {
      className: "vb-table",
      attrs: { "data-role": "agent-catalog-table" },
    },
    doc,
  );
  domCore.appendChildren(
    table,
    [domCore.createElement("caption", {
      text: `Agent catalog summary (${agents.length} agent${agents.length === 1 ? "" : "s"})`,
    }, doc)],
    doc,
  );
  const thead = domCore.createElement("thead", {}, doc);
  const headRow = domCore.createElement("tr", {}, doc);
  for (const heading of [
    "Agent",
    "Kind",
    "Role / specialty / dimension",
    "Allowed delegates",
    "Usage",
    "Verification levels",
  ]) {
    domCore.appendChildren(
      headRow,
      [domCore.createElement("th", { attrs: { scope: "col" }, text: heading }, doc)],
      doc,
    );
  }
  domCore.appendChildren(thead, [headRow], doc);
  domCore.appendChildren(table, [thead], doc);
  const tbody = domCore.createElement("tbody", {}, doc);
  for (const agent of agents) {
    const row = domCore.createElement(
      "tr",
      {
        attrs: {
          "data-role": "agent-row",
          "data-agent-id": agent.id,
          "data-usage": agent.zeroUsage ? "zero" : "present",
        },
      },
      doc,
    );
    domCore.appendChildren(
      row,
      [
        domCore.createElement("th", { attrs: { scope: "row" }, text: agent.id }, doc),
        domCore.createElement("td", { text: agent.kind }, doc),
        domCore.createElement("td", { text: agent.descriptor }, doc),
        domCore.createElement("td", {
          text: agent.allowedDelegates.length > 0 ? agent.allowedDelegates.join(", ") : "None",
        }, doc),
        domCore.createElement("td", {
          text: `${agent.usage.profileTaskCount} profile task(s); ${agent.usage.assignedTaskCount} assigned task(s); ${agent.usage.overrideCount} override(s); ${agent.usage.reviewCount} review(s); ${agent.usage.activityCount} activity event(s)${agent.zeroUsage ? "; Zero usage recorded" : ""}`,
        }, doc),
        domCore.createElement("td", {
          text: agent.verificationLevels
            .map((level) => `${level.label}: ${level.count}`)
            .join("; "),
        }, doc),
      ],
      doc,
    );
    domCore.appendChildren(tbody, [row], doc);
  }
  domCore.appendChildren(table, [tbody], doc);
  domCore.appendChildren(wrap, [table], doc);
  return wrap;
}

export function renderAgentsView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildAgentsViewModel({}, opts);
  const section = domCore.createElement(
    "section",
    {
      className: "views-b agents-view",
      attrs: {
        "data-role": "agents-view",
        "aria-labelledby": "agents-view-heading",
      },
    },
    doc,
  );
  const badges = [
    {
      key: "agent-count",
      label: `${safeModel.agentCount} agent${safeModel.agentCount === 1 ? "" : "s"}`,
      icon: "◆",
      tone: "completed",
      description: `${safeModel.agentCount} catalog agent entries are listed.`,
    },
  ];
  if (safeModel.zeroUsageCount > 0) {
    badges.push({
      key: "zero-usage-count",
      label: `${safeModel.zeroUsageCount} zero-usage`,
      icon: "○",
      tone: "idle",
      description: `${safeModel.zeroUsageCount} agent entries have no recorded usage.`,
    });
  }
  domCore.appendChildren(
    section,
    [
      renderGroupHeader(doc, {
        headingId: "agents-view-heading",
        title: "Agents",
        projectLine: `Project: ${safeModel.displayId}`,
        badges,
        badgeRole: "agents-badges",
        notes: [formatCore.VERIFIED_LIMITATION],
      }),
    ],
    doc,
  );

  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "agents-catalog-heading",
        "Catalog metadata",
        [
          renderDefinitionList(
            doc,
            [
              { label: "Schema version", value: safeModel.catalog.schemaVersion },
              { label: "Primary agent", value: safeModel.catalog.primary },
              { label: "Catalog agent count", value: String(safeModel.catalog.agentCount) },
              { label: "Agents listed", value: String(safeModel.agents.length) },
              { label: "Zero-usage agents", value: String(safeModel.zeroUsageCount) },
            ],
            { className: "definition-list vb-dl", ariaLabel: "Agent catalog metadata fields" },
          ),
        ],
        {
          role: "agents-catalog",
          description:
            "Read-only catalog metadata from orchestration/agent-catalog.json; all catalog agents are listed including zero-usage agents.",
        },
      ),
    ],
    doc,
  );

  if (safeModel.empty) {
    domCore.appendChildren(
      section,
      [
        renderStatusPanel(doc, "empty", {
          title: "No agents available",
          detail: safeModel.emptyMessage,
          limitation: formatCore.VERIFIED_LIMITATION,
        }),
      ],
      doc,
    );
    return section;
  }

  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "agents-table-heading",
        "Agent catalog overview",
        [
          renderAgentCatalogTable(doc, safeModel.agents),
          domCore.createElement("p", {
            className: "limitation-note",
            attrs: { "data-limitation": "verified-dispatch" },
            text: formatCore.VERIFIED_LIMITATION,
          }, doc),
        ],
        { role: "agents-overview" },
      ),
    ],
    doc,
  );

  const detailList = domCore.createElement(
    "div",
    {
      className: "vb-agent-details",
      attrs: { "data-role": "agent-details" },
    },
    doc,
  );
  safeModel.agents.forEach((agent, index) => {
    domCore.appendChildren(detailList, [renderAgentDetail(doc, agent, index, { now: opts.now })], doc);
  });
  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "agents-details-heading",
        "Agent details",
        [detailList],
        {
          role: "agents-details",
          description:
            "Catalog metadata and collapsed, lazily rendered task-usage disclosures (bounded initial DOM <= 3000 nodes) with allowed delegates, usage surfaces, verification levels and redacted session references available on expansion.",
        },
      ),
    ],
    doc,
  );

  domCore.appendChildren(
    section,
    [
      renderGroupSection(
        doc,
        "agents-limitations-heading",
        "Limitations",
        [
          renderTextList(doc, safeModel.limitations, {
            emptyText: "No limitations reported.",
            ariaLabel: "Agents limitations",
            className: "text-list vb-text-list",
          }),
        ],
        { role: "agents-limitations" },
      ),
    ],
    doc,
  );

  if (safeModel.validId) {
    const links = [
      { view: "agents", isActive: true },
      { view: "model-lock" },
      { view: "delegations" },
      { view: "health" },
      { view: "overview" },
    ]
      .filter((entry) => routesCore.isKnownView(entry.view))
      .map((entry) => ({
        label: routesCore.getViewLabel(entry.view),
        href: routesCore.projectViewHref(safeModel.projectId, entry.view),
        view: entry.view,
        isActive: entry.isActive === true,
        focusKey: `vb:agents:view:${entry.view}`,
      }));
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, links, {
          ariaLabel: "Agents related project views",
          role: "agents-links",
          heading: "Related views",
          className: "view-links vb-links",
        }),
      ],
      doc,
    );
  }

  return section;
}

export function renderAgentsLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading agents",
    detail: `Reading agent catalog metadata and usage${suffix} from the local read-only API.`,
  });
}

export function renderAgentsEmpty(doc, data, options = {}) {
  const model = buildAgentsViewModel(data, options);
  return renderStatusPanel(doc, "empty", {
    title: "No agents available",
    detail: model.emptyMessage,
    limitation: formatCore.VERIFIED_LIMITATION,
    recoveryLinks: buildRecoveryLinks(model.projectId, [
      { view: "model-lock", label: "Model lock" },
    ]),
  });
}

export function renderAgentsError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  return renderErrorPanel(doc, {
    error,
    forceKind: info.degraded ? "degraded" : "error",
    title: info.degraded ? "Agents unavailable (degraded)" : "Unable to load agents",
    detail: info.message,
    limitation: formatCore.VERIFIED_LIMITATION,
    recoveryLinks: buildRecoveryLinks(projectId, [
      { view: "model-lock", label: "Model lock" },
      { view: "delegations", label: "Delegations" },
    ]),
    onRetry: opts.onRetry,
    retryLabel: "Refetch agents",
    retryRole: "refetch",
    retryFocusKey: "vb:agents:refetch",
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
    throw new Error("Agents view requires a container and document.");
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
          ? (patch) => ctx.stateStore.updateViewState("agents", patch)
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
      renderAgentsError(doc, invalid, { projectId: null, onRetry: null }),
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

  const apiPath = agentsApiPath(projectId);

  async function load(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const opts = isPlainObject(options) ? options : {};
    const focusKey = typeof opts.focusKey === "string" ? opts.focusKey : null;
    const generation = ++state.generation;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (opts.showLoading !== false && !state.previousModel) {
      replaceContainer(container, [renderAgentsLoading(doc, projectId)]);
    }
    try {
      const data = await apiGet(apiPath);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      if (!isPlainObject(data) || !Array.isArray(data.agents)) {
        const shapeError = new Error("Agents response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const model = buildAgentsViewModel(data, { projectId, now: ctx.now });
      state.previousModel = model;
      if (model.empty) {
        replaceContainer(container, [renderAgentsEmpty(doc, data, { projectId, now: ctx.now })]);
      } else {
        replaceContainer(container, [renderAgentsView(doc, model, { now: ctx.now })]);
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      restoreFocusKey(container, focusKey);
      if (typeof opts.revision === "string") {
        updateRevision(opts.revision);
      }
      return { ok: true, model, empty: model.empty };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      if (state.previousModel) {
        replaceContainer(container, [
          renderRefreshNotice(doc, {
            error: { code: info.code, message: info.message, status: info.status },
            title: info.degraded ? "Agents refresh degraded" : "Agents refresh failed",
            detail: `${info.message} Showing previously loaded agents data.`,
            limitation: formatCore.VERIFIED_LIMITATION,
            recoveryLinks: buildRecoveryLinks(projectId, [
              { view: "model-lock", label: "Model lock" },
            ]),
            onRetry: () => load({ showLoading: false, focusKey: "vb:agents:refetch" }),
            retryLabel: "Refetch agents",
            retryRole: "refetch",
            retryFocusKey: "vb:agents:refetch",
          }),
          renderAgentsView(doc, state.previousModel, { now: ctx.now }),
        ]);
      } else {
        replaceContainer(container, [
          renderAgentsError(doc, error, {
            projectId,
            onRetry: () => load({ focusKey: "vb:agents:refetch" }),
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
  AGENTS_API_SUFFIX,
  AGENTS_INITIAL_DOM_NODE_CAP,
  AGENTS_LAZY_DISCLOSURE,
  AGENTS_TASK_USAGE_INITIAL_RENDER_LIMIT,
  VIEW_MODULE_STYLESHEET,
  VIEW_STYLESHEET,
  agentsApiPath,
  buildAgentsViewModel,
  mount,
  renderAgentsEmpty,
  renderAgentsError,
  renderAgentsLoading,
  renderAgentsView,
  styles,
};
