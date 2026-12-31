/**
 * Pure deterministic workflow/DAG model for the Phase 3 workflow view.
 *
 * Input: the `data` object from `GET /api/projects/{projectId}/workflow`
 * (the success envelope `{ ok, data, ... }` is also accepted) or an explicit
 * no-plan/empty payload. Output: normalized nodes, waves, edges, wave edges,
 * table rows, labels, gate summaries, agent assignments and counts.
 *
 * Design constraints:
 *   - pure: never mutates the input, no DOM, timers, storage or network;
 *   - deterministic: every collection is sorted with code-point comparison;
 *   - conservative: edges are only produced for existing task/wave endpoints;
 *     missing dependencies are preserved on nodes/waves and never fabricated
 *     into edges;
 *   - escaping-safe: display strings are redacted text plus separately
 *     HTML-escaped `*Html` variants for markup-string renderers; DOM renderers
 *     must still use textContent/text nodes.
 */
import {
  FRESHNESS_META,
  FRESHNESS_STATES,
  GATE_STATUS_META,
  VERIFICATION_META,
  escapeHtml,
  formatFreshness,
  formatGateStatus,
  formatStatusLabel,
  formatVerificationLevel,
  redactDisplayText,
} from "./format.mjs";

export const DAG_MODEL_VERSION = "1.0";
export const NO_PLAN_MESSAGE = "No plan is loaded for this project.";
export const NO_TASKS_MESSAGE = "No workflow tasks are available.";
export const FILTERED_EMPTY_MESSAGE = "No tasks match the active filters.";
export const WORKFLOW_AUTHORITY_NOTE =
  "Derived workflow view from state.json and project config; authoritative lifecycle and gate enforcement remain in orchestration/orchctl.py.";
export const SERIALIZATION_LEGEND =
  "Wave lanes show dependency order and grouping, not proof of parallel execution. Ownership mode serializes shared-tree writers; the dashboard cannot schedule or parallelize work.";

export const TASK_STATUSES = Object.freeze([
  "PENDING",
  "IN_PROGRESS",
  "COMPLETED",
  "FAILED",
  "BLOCKED",
]);

export const GATE_STATUSES = Object.freeze(["PASS", "FAIL", "PENDING", "MISSING"]);

const DEFAULT_THRESHOLDS = Object.freeze({
  active_ttl_seconds: 120,
  stale_ttl_seconds: 600,
});

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function cmpCodePoint(left, right) {
  if (left === right) {
    return 0;
  }
  return left < right ? -1 : 1;
}

function asString(value) {
  return typeof value === "string" ? value : value === null || value === undefined ? "" : String(value);
}

function normalizeSearchTextValue(value) {
  if (typeof value !== "string" && typeof value !== "number" && typeof value !== "boolean") {
    return "";
  }
  return String(value)
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .toLowerCase();
}

/**
 * Build deterministic lower-case, whitespace-collapsed search text from the
 * canonical task id/title/objective parts. Missing/empty parts contribute
 * nothing.
 *
 * @param {...unknown} parts
 * @returns {string}
 */
export function buildSearchText(...parts) {
  return parts.map(normalizeSearchTextValue).filter(Boolean).join(" ");
}

function cleanText(value, fallback = "", maxLength = 2000) {
  if (value === null || value === undefined) {
    return fallback;
  }
  if (typeof value !== "string" && typeof value !== "number" && typeof value !== "boolean") {
    return fallback;
  }
  const text = redactDisplayText(String(value), { maxLength });
  const trimmed = text.trim();
  return trimmed === "" ? fallback : trimmed;
}

function cleanNullableText(value, maxLength = 2000) {
  if (value === null || value === undefined) {
    return null;
  }
  const text = cleanText(value, "", maxLength);
  return text === "" ? null : text;
}

function escapeDisplay(text) {
  return escapeHtml(typeof text === "string" ? text : "");
}

function sortedUniqueStrings(value, { upper = false } = {}) {
  if (!Array.isArray(value)) {
    return [];
  }
  const seen = new Set();
  for (const item of value) {
    if (typeof item !== "string" && typeof item !== "number") {
      continue;
    }
    const text = asString(item).trim();
    if (!text) {
      continue;
    }
    seen.add(upper ? text.toUpperCase() : text);
  }
  return Array.from(seen).sort(cmpCodePoint);
}

function stringList(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  const result = [];
  for (const item of value) {
    if (typeof item === "string" || typeof item === "number") {
      const text = asString(item).trim();
      if (text) {
        result.push(text);
      }
    }
  }
  return result;
}

function safeStringList(value, maxLength = 600) {
  if (!Array.isArray(value)) {
    return [];
  }
  const result = [];
  for (const item of value) {
    if (typeof item === "string" || typeof item === "number" || typeof item === "boolean") {
      const text = cleanText(item, "", maxLength);
      if (text) {
        result.push(text);
      }
    }
  }
  return result;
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

function normalizeIso(value) {
  return cleanNullableText(value, 120);
}

function normalizeThresholds(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const active = toNonNegativeInteger(source.active_ttl_seconds);
  const stale = toNonNegativeInteger(source.stale_ttl_seconds);
  return {
    active_ttl_seconds: active > 0 ? active : DEFAULT_THRESHOLDS.active_ttl_seconds,
    stale_ttl_seconds: stale > 0 ? stale : DEFAULT_THRESHOLDS.stale_ttl_seconds,
  };
}

function normalizeFreshness(raw, fallbackThresholds) {
  const source = isPlainObject(raw) ? raw : {};
  const formatted = formatFreshness(source);
  const thresholds = normalizeThresholds(
    isPlainObject(source.thresholds) ? source.thresholds : fallbackThresholds,
  );
  const state = FRESHNESS_STATES.includes(formatted.state) ? formatted.state : "UNKNOWN";
  return {
    state,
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
    evidenceRelative: formatted.evidenceRelative,
    thresholds,
    limitation: formatted.limitation,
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

function normalizeGateDimensions(raw) {
  if (!isPlainObject(raw)) {
    return {};
  }
  const out = {};
  for (const key of Object.keys(raw).sort(cmpCodePoint)) {
    const item = isPlainObject(raw[key]) ? raw[key] : {};
    const verdict = cleanText(item.verdict, "MISSING", 40).toUpperCase();
    out[key] = {
      dimension: key,
      verdict,
      review_ids: sortedUniqueStrings(item.review_ids),
      reviewIds: sortedUniqueStrings(item.review_ids),
    };
  }
  return out;
}

function normalizeNodeGateSummary(raw, waveId, fallbackRequired = []) {
  const source = isPlainObject(raw) ? raw : {};
  const required = stringList(source.required_dimensions);
  const requiredDimensions = required.length > 0 ? required : stringList(fallbackRequired);
  const missingDimensions = stringList(source.missing_dimensions);
  const failedDimensions = stringList(source.failed_dimensions);
  const gateStatusRaw = cleanText(source.gate_status, "PENDING", 40).toUpperCase();
  const gateStatus = GATE_STATUSES.includes(gateStatusRaw) ? gateStatusRaw : "PENDING";
  const gateMeta = formatGateStatus(gateStatus);
  const count = toNonNegativeInteger(source.effective_open_blocking_findings_count);
  return {
    wave_id: cleanNullableText(source.wave_id ?? waveId, 80),
    waveId: cleanNullableText(source.wave_id ?? waveId, 80),
    gate_status: gateStatus,
    gateStatus,
    gate: gateStatus,
    gateLabel: gateMeta.label,
    gateIcon: gateMeta.icon,
    gateTone: gateMeta.tone,
    gateAriaLabel: gateMeta.ariaLabel,
    required_dimensions: requiredDimensions,
    requiredDimensions,
    missing_dimensions: missingDimensions,
    missingDimensions,
    failed_dimensions: failedDimensions,
    failedDimensions,
    effective_open_blocking_findings_count: count,
    effectiveOpenBlockingFindingsCount: count,
    hasGaps: missingDimensions.length > 0 || failedDimensions.length > 0 || count > 0,
  };
}

function normalizeWaveGateSummary(raw, waveId, requiredFallback) {
  const source = isPlainObject(raw) ? raw : {};
  const gateStatusRaw = cleanText(source.gate_status, "PENDING", 40).toUpperCase();
  const gateStatus = GATE_STATUSES.includes(gateStatusRaw) ? gateStatusRaw : "PENDING";
  const gateMeta = formatGateStatus(gateStatus);
  const required = stringList(source.required_dimensions);
  const missing = stringList(source.missing_dimensions);
  const failed = stringList(source.failed_dimensions);
  const present = stringList(source.present_dimensions);
  const effectiveCount = toNonNegativeInteger(source.effective_open_blocking_findings_count);
  const scopedCount = toNonNegativeInteger(source.scoped_open_findings_count);
  const dimensions = normalizeGateDimensions(source.dimensions);
  return {
    scope: cleanNullableText(source.scope, 40) || "execution",
    planVersion: source.plan_version ?? null,
    wave: cleanNullableText(source.wave ?? waveId, 80),
    waveGeneration: source.wave_generation ?? null,
    round: source.round ?? null,
    required_dimensions: required.length > 0 ? required : stringList(requiredFallback),
    requiredDimensions: required.length > 0 ? required : stringList(requiredFallback),
    dimensions,
    present_dimensions: present,
    presentDimensions: present,
    missing_dimensions: missing,
    missingDimensions: missing,
    failed_dimensions: failed,
    failedDimensions: failed,
    gate_status: gateStatus,
    gateStatus,
    gate: gateStatus,
    gateLabel: gateMeta.label,
    gateIcon: gateMeta.icon,
    gateTone: gateMeta.tone,
    gateAriaLabel: gateMeta.ariaLabel,
    scoped_review_ids: sortedUniqueStrings(source.scoped_review_ids),
    scopedOpenFindingsCount: scopedCount,
    effective_open_blocking_findings_count: effectiveCount,
    effectiveOpenBlockingFindingsCount: effectiveCount,
    effective_scope: cleanNullableText(source.effective_scope, 120),
    effectiveScope: cleanNullableText(source.effective_scope, 120),
    derived: true,
    authoritative: false,
    hasGaps: missing.length > 0 || failed.length > 0 || effectiveCount > 0,
  };
}

function normalizeAgentAssignmentSummary(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const sortCounts = (value) => {
    const out = {};
    if (!isPlainObject(value)) {
      return out;
    }
    for (const key of Object.keys(value).sort(cmpCodePoint)) {
      out[key] = toNonNegativeInteger(value[key]);
    }
    return out;
  };
  const byAgent = sortCounts(source.by_agent);
  const byProfile = sortCounts(source.by_profile);
  const rows = (map, keyName) =>
    Object.keys(map).map((key) => ({ [keyName]: key, count: map[key] }));
  return {
    by_agent: byAgent,
    byAgent,
    by_profile: byProfile,
    byProfile,
    overrides: toNonNegativeInteger(source.overrides),
    byAgentRows: rows(byAgent, "agent"),
    byProfileRows: rows(byProfile, "profile"),
  };
}

function collectWorkflowData(raw) {
  if (isPlainObject(raw) && isPlainObject(raw.data) && typeof raw.ok === "boolean") {
    return raw.data;
  }
  return isPlainObject(raw) ? raw : {};
}

function buildFallbackEmptyState(message, noPlan) {
  return {
    empty: true,
    noPlan,
    filtered: false,
    message,
    title: noPlan ? "No plan loaded" : "No workflow tasks",
    ariaLive: message,
  };
}

/**
 * Normalize a workflow response into a deterministic DAG model.
 *
 * @param {object} raw `/workflow` data (or envelope)
 * @param {{thresholds?: object}} [options]
 * @returns {object}
 */
export function buildDagModel(raw, options = {}) {
  const data = collectWorkflowData(raw);
  const opts = isPlainObject(options) ? options : {};
  const hasPlanFlag = data.has_plan;
  const planStatus = cleanNullableText(data.plan_status, 40) || (hasPlanFlag === false ? "NO_PLAN" : "LOADED");
  const rawNodes = Array.isArray(data.nodes) ? data.nodes : [];
  const rawWaves = Array.isArray(data.waves) ? data.waves : [];
  const noPlan =
    hasPlanFlag === false ||
    planStatus === "NO_PLAN" ||
    (rawNodes.length === 0 && rawWaves.length === 0 && data.has_plan !== true);
  const emptyMessageRaw = cleanNullableText(data.empty_message, 500);
  const freshnessSummaryRaw = isPlainObject(data.freshness_summary) ? data.freshness_summary : {};
  const thresholds = normalizeThresholds(
    isPlainObject(opts.thresholds)
      ? opts.thresholds
      : isPlainObject(freshnessSummaryRaw.thresholds)
        ? freshnessSummaryRaw.thresholds
        : DEFAULT_THRESHOLDS,
  );

  const waveOrderRaw = stringList(data.wave_order);
  const waveIdSet = new Set();
  for (const wave of rawWaves) {
    if (isPlainObject(wave) && typeof wave.id === "string" && wave.id.trim()) {
      waveIdSet.add(wave.id.trim());
    }
  }
  const waveOrder = [];
  const seenWave = new Set();
  for (const wid of waveOrderRaw) {
    if (waveIdSet.has(wid) && !seenWave.has(wid)) {
      seenWave.add(wid);
      waveOrder.push(wid);
    }
  }
  for (const wid of Array.from(waveIdSet).sort(cmpCodePoint)) {
    if (!seenWave.has(wid)) {
      seenWave.add(wid);
      waveOrder.push(wid);
    }
  }
  const waveIndex = new Map(waveOrder.map((wid, index) => [wid, index]));

  const rawNodeById = new Map();
  for (const item of rawNodes) {
    if (!isPlainObject(item) || typeof item.id !== "string" || !item.id.trim()) {
      continue;
    }
    const id = item.id.trim();
    if (!rawNodeById.has(id)) {
      rawNodeById.set(id, item);
    }
  }
  const nodeIds = Array.from(rawNodeById.keys()).sort(cmpCodePoint);
  const nodeIdSet = new Set(nodeIds);

  const dependentsByNode = new Map(nodeIds.map((id) => [id, new Set()]));
  const rawTaskEdges = Array.isArray(data.edges) ? data.edges : [];
  const rawEdgeMap = new Map();
  const droppedEdges = [];
  const addEdgeCandidate = (source, target, kind = "task_dependency", id = null) => {
    if (typeof source !== "string" || typeof target !== "string" || !source || !target) {
      return;
    }
    if (!nodeIdSet.has(source) || !nodeIdSet.has(target)) {
      return;
    }
    const key = `${source}\u0000${target}`;
    if (!rawEdgeMap.has(key)) {
      rawEdgeMap.set(key, {
        id: typeof id === "string" && id ? id : `task_dependency:${source}->${target}`,
        source,
        target,
        kind: typeof kind === "string" && kind ? kind : "task_dependency",
      });
    }
    const set = dependentsByNode.get(source);
    if (set) {
      set.add(target);
    }
  };
  for (const edge of rawTaskEdges) {
    if (!isPlainObject(edge)) {
      droppedEdges.push({ reason: "invalid_edge" });
      continue;
    }
    const source = typeof edge.source === "string" ? edge.source.trim() : "";
    const target = typeof edge.target === "string" ? edge.target.trim() : "";
    if (!nodeIdSet.has(source) || !nodeIdSet.has(target)) {
      droppedEdges.push({
        id: cleanNullableText(edge.id, 200),
        source: source || null,
        target: target || null,
        reason: "unknown_node",
      });
      continue;
    }
    addEdgeCandidate(source, target, edge.kind, edge.id);
  }

  const missingDependencies = [];
  const missingDependenciesByTask = {};
  for (const id of nodeIds) {
    const rawNode = rawNodeById.get(id);
    const deps = sortedUniqueStrings(rawNode.depends_on);
    const missing = [];
    for (const dep of deps) {
      if (nodeIdSet.has(dep)) {
        addEdgeCandidate(dep, id);
      } else {
        missing.push(dep);
      }
    }
    if (missing.length > 0) {
      missingDependenciesByTask[id] = missing;
      for (const dep of missing) {
        missingDependencies.push({ task_id: id, dependency: dep });
      }
    }
  }

  const taskEdges = Array.from(rawEdgeMap.values()).sort((a, b) => {
    const bySource = cmpCodePoint(a.source, b.source);
    return bySource !== 0 ? bySource : cmpCodePoint(a.target, b.target);
  });

  const rawWaveById = new Map();
  for (const wave of rawWaves) {
    if (!isPlainObject(wave) || typeof wave.id !== "string" || !wave.id.trim()) {
      continue;
    }
    const id = wave.id.trim();
    if (!rawWaveById.has(id)) {
      rawWaveById.set(id, wave);
    }
  }

  const rawWaveEdgeMap = new Map();
  const droppedWaveEdges = [];
  const waveDependents = new Map(waveOrder.map((wid) => [wid, new Set()]));
  const addWaveEdgeCandidate = (source, target) => {
    if (!waveIdSet.has(source) || !waveIdSet.has(target)) {
      return;
    }
    const key = `${source}\u0000${target}`;
    if (!rawWaveEdgeMap.has(key)) {
      rawWaveEdgeMap.set(key, {
        id: `wave_dependency:${source}->${target}`,
        source,
        target,
        kind: "wave_dependency",
      });
    }
    const set = waveDependents.get(source);
    if (set) {
      set.add(target);
    }
  };
  const rawWaveEdges = Array.isArray(data.wave_edges) ? data.wave_edges : [];
  for (const edge of rawWaveEdges) {
    if (!isPlainObject(edge)) {
      droppedWaveEdges.push({ reason: "invalid_edge" });
      continue;
    }
    const source = typeof edge.source === "string" ? edge.source.trim() : "";
    const target = typeof edge.target === "string" ? edge.target.trim() : "";
    if (!waveIdSet.has(source) || !waveIdSet.has(target)) {
      droppedWaveEdges.push({ source: source || null, target: target || null, reason: "unknown_wave" });
      continue;
    }
    addWaveEdgeCandidate(source, target);
  }
  const missingWaveDependencies = [];
  const missingWaveDependenciesByWave = new Map();
  for (const wid of waveOrder) {
    const rawWave = rawWaveById.get(wid);
    const deps = sortedUniqueStrings(rawWave?.depends_on);
    for (const dep of deps) {
      if (waveIdSet.has(dep)) {
        addWaveEdgeCandidate(dep, wid);
      } else {
        missingWaveDependencies.push({ wave_id: wid, dependency: dep });
        let waveMissing = missingWaveDependenciesByWave.get(wid);
        if (!waveMissing) {
          waveMissing = [];
          missingWaveDependenciesByWave.set(wid, waveMissing);
        }
        waveMissing.push(dep);
      }
    }
  }
  const waveEdges = Array.from(rawWaveEdgeMap.values()).sort((a, b) => {
    const bySource = cmpCodePoint(a.source, b.source);
    return bySource !== 0 ? bySource : cmpCodePoint(a.target, b.target);
  });

  const waveGateByWaveRaw = new Map();
  for (const wid of waveOrder) {
    waveGateByWaveRaw.set(wid, rawWaveById.get(wid)?.gate_summary);
  }

  const nodes = [];
  const nodeById = {};
  for (const id of nodeIds) {
    const src = rawNodeById.get(id);
    const waveId = cleanNullableText(src.wave, 80);
    const title = cleanText(src.title, "Untitled task", 2000);
    const objective = typeof src.objective === "string" ? cleanText(src.objective, "", 2000) : "";
    const statusRaw = cleanText(src.status, "UNKNOWN", 40).toUpperCase();
    const status = statusRaw || "UNKNOWN";
    const statusLabel = formatStatusLabel(status);
    const freshness = normalizeFreshness(src.freshness, thresholds);
    const override = normalizeOverride(src.assignment_override);
    const agentProfile = cleanNullableText(src.agent_profile, 160);
    const agent = cleanNullableText(src.agent, 160);
    const verification = formatVerificationLevel(src.model_verification);
    const gateSummary = normalizeNodeGateSummary(
      src.review_gate_summary,
      waveId,
      waveGateByWaveRaw.get(waveId)?.required_dimensions,
    );
    const dependsOn = sortedUniqueStrings(src.depends_on);
    const dependentsFromRaw = sortedUniqueStrings(src.dependents).filter((dep) => nodeIdSet.has(dep));
    const dependents = Array.from(
      new Set([...dependentsFromRaw, ...(dependentsByNode.get(id) || [])]),
    ).sort(cmpCodePoint);
    const ownedPaths = safeStringList(src.owned_paths, 600);
    const ownedPathsHtml = ownedPaths.map((item) => escapeDisplay(item));
    const searchText = buildSearchText(id, title, objective);
    const node = {
      id,
      idText: cleanText(id, "", 80),
      idHtml: escapeDisplay(cleanText(id, "", 80)),
      title,
      titleText: title,
      titleHtml: escapeDisplay(title),
      objective,
      objectiveText: objective,
      objectiveHtml: escapeDisplay(objective),
      wave: waveId,
      waveId,
      status,
      statusLabel,
      statusTone: status.toLowerCase(),
      freshness,
      freshnessState: freshness.state,
      freshnessLabel: freshness.label,
      freshnessIcon: freshness.icon,
      freshnessTone: freshness.tone,
      reason: freshness.reason,
      reasonText: freshness.reasonText,
      lastEvidenceAt: freshness.evidence_at ?? freshness.evidenceAt,
      last_evidence_at: freshness.evidence_at,
      lastEvidenceLabel: freshness.evidenceLabel,
      agent_profile: agentProfile,
      agentProfile,
      agent,
      assigned_agent: agent,
      assignedAgent: agent,
      assignment_override: override,
      assignmentOverride: override,
      hasOverride: Boolean(override && agent && agentProfile && agent !== agentProfile),
      assignmentLabel:
        agent && agentProfile && agent !== agentProfile
          ? `${agentProfile} → ${agent}`
          : agent || agentProfile || "Unassigned",
      model: cleanNullableText(src.model, 240),
      model_lock_version: src.model_lock_version ?? null,
      modelLockVersion: src.model_lock_version ?? null,
      model_verification: cleanNullableText(src.model_verification, 60),
      modelVerification: verification,
      complexity: cleanNullableText(src.complexity, 60),
      risk: cleanNullableText(src.risk, 60),
      owned_paths: ownedPaths,
      ownedPaths,
      owned_paths_html: ownedPathsHtml,
      ownedPathsHtml,
      ownedPathsText: ownedPaths.join(", "),
      depends_on: dependsOn,
      dependsOn,
      dependents,
      missingDependencies: missingDependenciesByTask[id] || [],
      testing_required: toBoolean(src.testing_required),
      testingRequired: toBoolean(src.testing_required),
      review_required: toBoolean(src.review_required),
      reviewRequired: toBoolean(src.review_required),
      attempts: toNonNegativeInteger(src.attempts),
      started_at: normalizeIso(src.started_at),
      completed_at: normalizeIso(src.completed_at),
      startedAt: normalizeIso(src.started_at),
      completedAt: normalizeIso(src.completed_at),
      review_gate_summary: gateSummary,
      reviewGateSummary: gateSummary,
      gateStatus: gateSummary.gateStatus,
      gateLabel: gateSummary.gateLabel,
      reviewGate: gateSummary.gateStatus,
      searchText,
    };
    node.displayLabel = `${node.id}: ${title}`;
    node.displayLabelHtml = `${node.idHtml} — ${node.titleHtml}`;
    node.ariaLabel = `${node.id}: ${title}. Status ${statusLabel}. Freshness ${freshness.label}: ${freshness.reasonText} ${freshness.evidenceLabel}. Gate ${gateSummary.gateLabel}.`;
    node.ariaLabelHtml = escapeDisplay(node.ariaLabel);
    nodes.push(node);
    nodeById[id] = node;
  }

  const waves = [];
  const waveById = {};
  for (const wid of waveOrder) {
    const src = rawWaveById.get(wid) || {};
    const waveIdClean = cleanText(wid, "", 80);
    const objective = cleanText(src.objective, "", 1200);
    const statusRaw = cleanText(src.status, "UNKNOWN", 40).toUpperCase();
    const status = statusRaw || "UNKNOWN";
    const gateSummary = normalizeWaveGateSummary(
      src.gate_summary,
      wid,
      src.required_dimensions,
    );
    const requiredDimensions = stringList(src.required_dimensions);
    const taskIds = stringList(src.task_ids ?? src.tasks);
    const dependsOn = sortedUniqueStrings(src.depends_on);
    const dependents = Array.from(waveDependents.get(wid) || []).sort(cmpCodePoint);
    const assignmentSummary = normalizeAgentAssignmentSummary(src.agent_assignment_summary);
    const wave = {
      id: wid,
      idText: waveIdClean,
      idHtml: escapeDisplay(waveIdClean),
      objective,
      objectiveText: objective,
      objectiveHtml: escapeDisplay(objective),
      status,
      statusLabel: formatStatusLabel(status),
      depends_on: dependsOn,
      dependsOn,
      dependents,
      missingDependencies: (missingWaveDependenciesByWave.get(wid) || []).slice(),
      task_ids: taskIds,
      taskIds,
      generation: src.generation ?? null,
      plan_review_gates: stringList(src.plan_review_gates),
      planReviewGates: stringList(src.plan_review_gates),
      required_dimensions:
        requiredDimensions.length > 0 ? requiredDimensions : gateSummary.requiredDimensions,
      requiredDimensions:
        requiredDimensions.length > 0 ? requiredDimensions : gateSummary.requiredDimensions,
      gate_summary: gateSummary,
      gateSummary,
      gateStatus: gateSummary.gateStatus,
      is_current: wid === cleanNullableText(data.current_wave, 80) || toBoolean(src.is_current),
      isCurrent: wid === cleanNullableText(data.current_wave, 80) || toBoolean(src.is_current),
      started_at: normalizeIso(src.started_at),
      accepted_at: normalizeIso(src.accepted_at),
      startedAt: normalizeIso(src.started_at),
      acceptedAt: normalizeIso(src.accepted_at),
      agent_assignment_summary: assignmentSummary,
      agentAssignmentSummary: assignmentSummary,
      laneIndex: waveIndex.get(wid) ?? 0,
    };
    wave.ariaLabel = `${wave.id}: ${formatStatusLabel(status)}. Gate ${gateSummary.gateLabel}. ${taskIds.length} tasks.`;
    wave.ariaLabelHtml = escapeDisplay(wave.ariaLabel);
    waves.push(wave);
    waveById[wid] = wave;
  }

  const edges = taskEdges.map((edge) => ({
    ...edge,
    label: `${edge.source} → ${edge.target}`,
    labelHtml: `${escapeDisplay(edge.source)} → ${escapeDisplay(edge.target)}`,
    sourceHtml: escapeDisplay(edge.source),
    targetHtml: escapeDisplay(edge.target),
  }));

  const normalizedWaveEdges = waveEdges.map((edge) => ({
    ...edge,
    label: `${edge.source} → ${edge.target}`,
    labelHtml: `${escapeDisplay(edge.source)} → ${escapeDisplay(edge.target)}`,
  }));

  const rawAssignments = Array.isArray(data.agent_assignments) ? data.agent_assignments : [];
  const agentAssignments = [];
  const assignmentSeen = new Set();
  for (const item of rawAssignments) {
    if (!isPlainObject(item) || typeof item.task_id !== "string" || !item.task_id.trim()) {
      continue;
    }
    const taskId = item.task_id.trim();
    if (assignmentSeen.has(taskId)) {
      continue;
    }
    assignmentSeen.add(taskId);
    const profile = cleanNullableText(item.agent_profile, 160);
    const agent = cleanNullableText(item.agent, 160);
    const statusRaw = cleanText(item.status, "UNKNOWN", 40).toUpperCase();
    const verification = formatVerificationLevel(item.model_verification);
    agentAssignments.push({
      task_id: taskId,
      taskId,
      wave: cleanNullableText(item.wave, 80),
      agent_profile: profile,
      agentProfile: profile,
      agent,
      assigned_agent: agent,
      assignment_override: normalizeOverride(item.assignment_override),
      assignmentOverride: normalizeOverride(item.assignment_override),
      model: cleanNullableText(item.model, 240),
      model_lock_version: item.model_lock_version ?? null,
      modelLockVersion: item.model_lock_version ?? null,
      model_verification: cleanNullableText(item.model_verification, 60),
      modelVerification: verification,
      status: statusRaw || "UNKNOWN",
      statusLabel: formatStatusLabel(statusRaw || "UNKNOWN"),
    });
  }
  agentAssignments.sort((a, b) => cmpCodePoint(a.task_id, b.task_id));
  const assignmentOverrides = nodes
    .filter((node) => node.hasOverride)
    .map((node) => ({
      task_id: node.id,
      taskId: node.id,
      wave: node.wave,
      agent_profile: node.agent_profile,
      agentProfile: node.agent_profile,
      agent: node.agent,
      override: node.assignmentOverride,
      reason: node.assignmentOverride?.reason ?? null,
      reasonText: node.assignmentOverride?.reasonText ?? "No override reason recorded.",
    }));

  const freshnessRaw = isPlainObject(data.freshness_summary) ? data.freshness_summary : {};
  const freshnessCounts = {};
  for (const state of FRESHNESS_STATES) {
    freshnessCounts[state] = 0;
  }
  if (isPlainObject(freshnessRaw.counts)) {
    for (const state of FRESHNESS_STATES) {
      freshnessCounts[state] = toNonNegativeInteger(freshnessRaw.counts[state]);
    }
  } else {
    for (const node of nodes) {
      if (Object.prototype.hasOwnProperty.call(freshnessCounts, node.freshnessState)) {
        freshnessCounts[node.freshnessState] += 1;
      }
    }
  }
  const freshnessSummary = {
    evaluated_at: cleanNullableText(freshnessRaw.evaluated_at, 120),
    evaluatedAt: cleanNullableText(freshnessRaw.evaluated_at, 120),
    thresholds: normalizeThresholds(freshnessRaw.thresholds ?? thresholds),
    total_tasks: toNonNegativeInteger(
      freshnessRaw.total_tasks !== undefined ? freshnessRaw.total_tasks : nodes.length,
    ),
    totalTasks: toNonNegativeInteger(
      freshnessRaw.total_tasks !== undefined ? freshnessRaw.total_tasks : nodes.length,
    ),
    counts: freshnessCounts,
    countsList: FRESHNESS_STATES.map((state) => ({
      state,
      count: freshnessCounts[state],
      ...FRESHNESS_META[state],
    })),
  };

  const statusCounts = {};
  for (const status of TASK_STATUSES) {
    statusCounts[status] = 0;
  }
  const waveStatusCounts = {};
  const taskGateCounts = {};
  for (const gate of GATE_STATUSES) {
    taskGateCounts[gate] = 0;
  }
  const waveGateCounts = {};
  for (const gate of GATE_STATUSES) {
    waveGateCounts[gate] = 0;
  }
  for (const node of nodes) {
    statusCounts[node.status] = (statusCounts[node.status] || 0) + 1;
    if (Object.prototype.hasOwnProperty.call(taskGateCounts, node.gateStatus)) {
      taskGateCounts[node.gateStatus] += 1;
    }
  }
  const gateSummaryByWave = {};
  for (const wave of waves) {
    waveStatusCounts[wave.status] = (waveStatusCounts[wave.status] || 0) + 1;
    if (Object.prototype.hasOwnProperty.call(waveGateCounts, wave.gateStatus)) {
      waveGateCounts[wave.gateStatus] += 1;
    }
    gateSummaryByWave[wave.id] = wave.gateSummary;
  }

  const currentWaveId = cleanNullableText(data.current_wave, 80);
  const currentWave = currentWaveId ? waveById[currentWaveId] || null : null;

  const tableRows = nodes
    .slice()
    .sort((a, b) => {
      const ai = a.wave && waveIndex.has(a.wave) ? waveIndex.get(a.wave) : Number.MAX_SAFE_INTEGER;
      const bi = b.wave && waveIndex.has(b.wave) ? waveIndex.get(b.wave) : Number.MAX_SAFE_INTEGER;
      if (ai !== bi) {
        return ai - bi;
      }
      return cmpCodePoint(a.id, b.id);
    })
    .map((node) => ({
      nodeId: node.id,
      id: node.id,
      idHtml: node.idHtml,
      title: node.title,
      titleHtml: node.titleHtml,
      objective: node.objective,
      objectiveHtml: node.objectiveHtml,
      wave: node.wave,
      status: node.status,
      statusLabel: node.statusLabel,
      freshness: node.freshnessState,
      freshnessLabel: node.freshnessLabel,
      freshnessIcon: node.freshnessIcon,
      freshnessTone: node.freshnessTone,
      freshnessReason: node.reason,
      freshnessReasonText: node.reasonText,
      lastEvidenceAt: node.lastEvidenceAt,
      lastEvidenceLabel: node.lastEvidenceLabel,
      agent: node.agent,
      agentProfile: node.agent_profile,
      assignmentLabel: node.assignmentLabel,
      hasOverride: node.hasOverride,
      overrideReason: node.assignmentOverride?.reason ?? null,
      model: node.model,
      modelLockVersion: node.modelLockVersion,
      modelVerification: node.model_verification,
      modelVerificationLabel: node.modelVerification.label,
      complexity: node.complexity,
      risk: node.risk,
      ownedPaths: node.owned_paths,
      ownedPathsText: node.ownedPathsText,
      dependsOn: node.depends_on,
      dependents: node.dependents,
      testingRequired: node.testingRequired,
      reviewRequired: node.reviewRequired,
      attempts: node.attempts,
      gateStatus: node.gateStatus,
      gateLabel: node.gateLabel,
      gateAriaLabel: node.reviewGateSummary.gateAriaLabel,
      displayLabel: node.displayLabel,
      displayLabelHtml: node.displayLabelHtml,
      searchText: node.searchText,
      ariaLabel: node.ariaLabel,
      ariaLabelHtml: node.ariaLabelHtml,
    }));

  const isEmpty = noPlan || nodes.length === 0;
  const emptyMessage = noPlan
    ? emptyMessageRaw || NO_PLAN_MESSAGE
    : nodes.length === 0
      ? emptyMessageRaw || NO_TASKS_MESSAGE
      : null;
  const emptyState = isEmpty
    ? buildFallbackEmptyState(emptyMessage, noPlan)
    : { empty: false, noPlan: false, filtered: false, message: null, title: null, ariaLive: null };

  const statusLegend = TASK_STATUSES.map((status) => ({
    status,
    label: formatStatusLabel(status),
    tone: status.toLowerCase(),
  }));
  const gateLegend = GATE_STATUSES.map((status) => ({
    status,
    label: GATE_STATUS_META[status].label,
    icon: GATE_STATUS_META[status].icon,
    tone: GATE_STATUS_META[status].tone,
    description: GATE_STATUS_META[status].description,
  }));
  const freshnessLegend = FRESHNESS_STATES.map((state) => ({
    state,
    label: FRESHNESS_META[state].label,
    shortLabel: FRESHNESS_META[state].shortLabel,
    icon: FRESHNESS_META[state].icon,
    tone: FRESHNESS_META[state].tone,
    description: FRESHNESS_META[state].description,
  }));

  const labels = {
    statuses: statusLegend,
    freshness: freshnessLegend,
    gates: gateLegend,
    verification: Object.keys(VERIFICATION_META).map((level) => ({
      level,
      ...VERIFICATION_META[level],
    })),
    legend: {
      freshness: freshnessLegend,
      statuses: statusLegend,
      gates: gateLegend,
      serialization: SERIALIZATION_LEGEND,
    },
    limitations: {
      activeNotLiveness:
        "ACTIVE means fresh evidence within the active time window, not proven process liveness. IN_PROGRESS alone never implies ACTIVE.",
      derivedAuthority: WORKFLOW_AUTHORITY_NOTE,
      verifiedDispatchLevel:
        "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
      serialization: SERIALIZATION_LEGEND,
    },
  };

  const counts = {
    tasks: nodes.length,
    nodes: nodes.length,
    waves: waves.length,
    edges: edges.length,
    waveEdges: normalizedWaveEdges.length,
    agentAssignments: agentAssignments.length,
    overrides: assignmentOverrides.length,
    currentWave: currentWaveId,
    status: statusCounts,
    byStatus: statusCounts,
    freshness: freshnessCounts,
    waveStatus: waveStatusCounts,
    taskGateStatus: taskGateCounts,
    waveGateStatus: waveGateCounts,
    missingDependencies: missingDependencies.length,
  };

  const sortedNodeById = {};
  for (const id of nodeIds) {
    sortedNodeById[id] = nodeById[id];
  }
  const sortedWaveById = {};
  for (const wid of waveOrder) {
    sortedWaveById[wid] = waveById[wid];
  }

  return {
    version: DAG_MODEL_VERSION,
    projectId: cleanNullableText(data.project_id, 160),
    project_id: cleanNullableText(data.project_id, 160),
    stage: cleanNullableText(data.stage, 80),
    planVersion: data.plan_version ?? 0,
    plan_version: data.plan_version ?? 0,
    approvedPlanVersion: data.approved_plan_version ?? null,
    approved_plan_version: data.approved_plan_version ?? null,
    hasPlan: !noPlan,
    has_plan: !noPlan,
    noPlan,
    isEmpty,
    planStatus,
    plan_status: planStatus,
    emptyMessage,
    empty_message: emptyMessage,
    emptyState,
    derived: true,
    authorityNote: cleanText(data.authority_note, WORKFLOW_AUTHORITY_NOTE, 1000),
    authority_note: cleanText(data.authority_note, WORKFLOW_AUTHORITY_NOTE, 1000),
    currentWave: currentWaveId,
    current_wave: currentWaveId,
    currentWaveId,
    currentWaveObject: currentWave,
    waveOrder,
    wave_order: waveOrder,
    nodes,
    nodeCount: nodes.length,
    nodeById: sortedNodeById,
    nodeOrder: nodeIds.slice(),
    waves,
    waveCount: waves.length,
    waveById: sortedWaveById,
    edges,
    waveEdges: normalizedWaveEdges,
    wave_edges: normalizedWaveEdges,
    droppedEdges,
    droppedWaveEdges,
    missingDependencies,
    missingWaveDependencies,
    agentAssignments,
    agent_assignments: agentAssignments,
    assignmentOverrides,
    taskAssignments: agentAssignments,
    tableRows,
    table_rows: tableRows,
    table: {
      rows: tableRows,
      columns: [
        "id",
        "title",
        "wave",
        "status",
        "freshness",
        "agentProfile",
        "agent",
        "modelVerification",
        "gateStatus",
        "complexity",
        "risk",
        "dependsOn",
        "attempts",
      ],
      rowCount: tableRows.length,
      rowIds: tableRows.map((row) => row.nodeId),
      sort: "wave-order-then-id",
    },
    freshnessSummary,
    freshness_summary: freshnessSummary,
    gateSummaryByWave,
    gateSummaries: gateSummaryByWave,
    gateCounts: {
      waves: waveGateCounts,
      tasks: taskGateCounts,
    },
    counts,
    labels,
    legends: labels.legend,
    limitations: labels.limitations,
  };
}

export const buildWorkflowModel = buildDagModel;
export const normalizeWorkflow = buildDagModel;
export const normalizeWorkflowResponse = buildDagModel;
export const normalizeWorkflowData = buildDagModel;
export const createDagModel = buildDagModel;

export { escapeDisplay as escapeWorkflowText, escapeHtml };

export default {
  DAG_MODEL_VERSION,
  FILTERED_EMPTY_MESSAGE,
  GATE_STATUSES,
  NO_PLAN_MESSAGE,
  NO_TASKS_MESSAGE,
  SERIALIZATION_LEGEND,
  TASK_STATUSES,
  WORKFLOW_AUTHORITY_NOTE,
  buildDagModel,
  buildSearchText,
  buildWorkflowModel,
  createDagModel,
  escapeHtml,
  escapeWorkflowText: escapeDisplay,
  normalizeWorkflow,
  normalizeWorkflowData,
  normalizeWorkflowResponse,
};
