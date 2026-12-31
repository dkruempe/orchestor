/**
 * Deterministic native SVG/DOM rendering for the Phase 3 workflow DAG (T-028).
 *
 * - builds the bounded render state from `dag-model.mjs`, `filters.mjs`,
 *   `dag-layout.mjs`, `collapse.mjs` and `viewport.mjs`;
 * - renders wave lanes/groups, dependency edges, task nodes, current-wave
 *   highlight and semantic-zoom labels using only safe SVG/DOM helpers
 *   (`dom.mjs`), text nodes and validated attributes (no markup-string sinks);
 * - exposes an integrated render path (`renderIntegratedWorkflow`) with
 *   measured timings, node/edge/lane counts and render mode for the performance
 *   harness and workflow view;
 * - integates collapse/expand, filter visibility, viewport bounds, semantic
 *   zoom label simplification, roving node focus, selection highlighting and
 *   bounded/progressive rendering for large graphs.
 */
import * as domCore from "./dom.mjs";
import * as formatCore from "./format.mjs";
import {
  FILTERED_EMPTY_MESSAGE,
  NO_PLAN_MESSAGE,
  buildDagModel,
} from "./dag-model.mjs";
import {
  SEMANTIC_ZOOM,
  getSemanticZoomLevel,
} from "./dag-layout.mjs";
import { filterWorkflow } from "./filters.mjs";
import {
  createCollapseState,
  planProgressiveRender,
  recomputeCollapseLayout,
  DEFAULT_LARGE_GRAPH_BUDGET,
} from "./collapse.mjs";
import {
  ZOOM_MAX,
  ZOOM_MIN,
  createViewportState,
  extractViewportSize,
  toSvgViewBox,
} from "./viewport.mjs";

export const DAG_RENDER_VERSION = "1.0";

export const DEFAULT_RENDER_LAYOUT_OPTIONS = Object.freeze({
  nodeWidth: 196,
  nodeHeight: 64,
  nodesPerRow: 15,
  nodeGapX: 20,
  nodeGapY: 18,
  laneHeaderHeight: 44,
  lanePadding: 16,
  minLaneWidth: 640,
});

export const DEFAULT_RENDER_BUDGET = Object.freeze({
  maxRenderedNodes: DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedNodes,
  maxRenderedEdges: DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedEdges,
  maxRenderedLanes: DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedLanes,
  maxRenderedGroups: DEFAULT_LARGE_GRAPH_BUDGET.maxRenderedGroups,
  maxDomElements: DEFAULT_LARGE_GRAPH_BUDGET.maxDomElements,
  batchSize: DEFAULT_LARGE_GRAPH_BUDGET.batchSize,
  largeGraphThreshold: DEFAULT_LARGE_GRAPH_BUDGET.largeGraphThreshold,
  maxLabelChars: DEFAULT_LARGE_GRAPH_BUDGET.maxLabelChars,
});

export const RENDER_MODES = Object.freeze({
  FULL: "full",
  PROGRESSIVE: "progressive",
  EMPTY: "empty",
});

export const GRAPH_NODE_LABEL_FONT_SIZE = 10.5;
export const GRAPH_NODE_LABEL_CHAR_WIDTH = 5.8;
export const GRAPH_NODE_LABEL_PADDING_X = 10;
export const GRAPH_NODE_LABEL_MAX_WIDTH =
  DEFAULT_RENDER_LAYOUT_OPTIONS.nodeWidth - GRAPH_NODE_LABEL_PADDING_X * 2;

export const GRAPH_LABEL_LIMITS = Object.freeze({
  overview: 22,
  compact: 30,
  detail: 30,
});

export const TASK_STATUS_ICONS = Object.freeze({
  PENDING: "◷",
  IN_PROGRESS: "◐",
  COMPLETED: "✓",
  FAILED: "✕",
  BLOCKED: "■",
  ACCEPTED: "✔",
  UNKNOWN: "?",
});

const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]+/g;
const DANGEROUS_SCHEME_RE = /\b(javascript|data|vbscript|file)\s*:/gi;

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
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

function finiteNumber(value, fallback = 0) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number.parseFloat(value);
    if (Number.isFinite(parsed)) {
      return parsed;
    }
  }
  return fallback;
}

function positiveInt(value, fallback, min = 1, max = 100000) {
  const numeric = finiteNumber(value, NaN);
  if (!Number.isFinite(numeric)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, Math.floor(numeric)));
}

function safeDomId(value, fallback = "item") {
  const cleaned = String(value === null || value === undefined ? "" : value)
    .replace(/[^A-Za-z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return cleaned.slice(0, 80) || fallback;
}

function clampZoom(value) {
  const numeric = finiteNumber(value, 1);
  if (numeric < ZOOM_MIN) {
    return ZOOM_MIN;
  }
  if (numeric > ZOOM_MAX) {
    return ZOOM_MAX;
  }
  return numeric;
}

/**
 * Attribute-safe text: strips control characters and neutralizes dangerous
 * URL-like prefixes in accessible/tooltip attribute values. Visible text nodes
 * always keep the literal redacted display text.
 */
export function attributeText(value, maxLength = 4000) {
  if (value === null || value === undefined) {
    return "";
  }
  const redacted = formatCore.redactDisplayText(String(value), { maxLength });
  return redacted
    .replace(CONTROL_CHARS_RE, " ")
    .replace(DANGEROUS_SCHEME_RE, "[blocked-url]")
    .replace(/</g, "‹")
    .replace(/>/g, "›")
    .replace(/\s+/g, " ")
    .trim();
}

export function truncateLabel(text, maxChars) {
  const value = typeof text === "string" ? text : String(text === null || text === undefined ? "" : text);
  const limit = Math.max(4, Math.floor(finiteNumber(maxChars, 40)));
  if (value.length <= limit) {
    return value;
  }
  return `${value.slice(0, Math.max(0, limit - 3))}...`;
}

/**
 * Deterministic conservative width estimate for SVG node labels (SVG cannot
 * measure text without layout). Mirrors the `.wf-node-label` font size.
 */
export function estimateLabelWidthPx(text, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const fontSize = finiteNumber(opts.fontSize, GRAPH_NODE_LABEL_FONT_SIZE);
  const charWidth = finiteNumber(
    opts.charWidth,
    opts.fontSize !== undefined ? fontSize * 0.552 : GRAPH_NODE_LABEL_CHAR_WIDTH,
  );
  const value = typeof text === "string" ? text : String(text === null || text === undefined ? "" : text);
  return Math.round(value.length * charWidth * 100) / 100;
}

function labelFitsBudget(text, maxChars, maxWidth) {
  return text.length <= maxChars && estimateLabelWidthPx(text) <= maxWidth;
}

function appendLabelPart(label, part, maxChars, maxWidth, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const value = typeof part === "string" ? part : "";
  if (!value) {
    return label;
  }
  const separator = label ? "·" : "";
  const candidate = `${label}${separator}${value}`;
  if (labelFitsBudget(candidate, maxChars, maxWidth)) {
    return candidate;
  }
  if (opts.allowTruncate !== true) {
    return label;
  }
  const separatorWidth = label ? estimateLabelWidthPx("·") : 0;
  const remainingChars = maxChars - label.length - separator.length;
  const remainingWidth = maxWidth - estimateLabelWidthPx(label) - separatorWidth;
  const allowed = Math.min(
    remainingChars,
    Math.floor(remainingWidth / GRAPH_NODE_LABEL_CHAR_WIDTH),
  );
  if (allowed <= 3) {
    return label;
  }
  const truncated = `${value.slice(0, allowed - 3)}...`;
  const truncatedCandidate = `${label}${separator}${truncated}`;
  return labelFitsBudget(truncatedCandidate, maxChars, maxWidth) ? truncatedCandidate : label;
}

function clampLabelToLimit(text, maxChars, maxWidth) {
  const value = typeof text === "string" ? text : String(text === null || text === undefined ? "" : text);
  if (labelFitsBudget(value, maxChars, maxWidth)) {
    return value;
  }
  const allowed = Math.min(
    maxChars,
    Math.max(4, Math.floor(maxWidth / GRAPH_NODE_LABEL_CHAR_WIDTH)),
  );
  if (allowed <= 3) {
    return value.slice(0, Math.max(1, allowed));
  }
  let cut = Math.min(value.length, allowed);
  let candidate = `${value.slice(0, Math.max(0, cut - 3))}...`;
  while (!labelFitsBudget(candidate, maxChars, maxWidth) && cut > 4) {
    cut -= 1;
    candidate = `${value.slice(0, Math.max(0, cut - 3))}...`;
  }
  return candidate;
}

export function normalizeRenderBudget(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const base = DEFAULT_RENDER_BUDGET;
  return {
    maxRenderedNodes: positiveInt(source.maxRenderedNodes, base.maxRenderedNodes, 1, 100000),
    maxRenderedEdges: positiveInt(source.maxRenderedEdges, base.maxRenderedEdges, 0, 200000),
    maxRenderedLanes: positiveInt(source.maxRenderedLanes, base.maxRenderedLanes, 1, 10000),
    maxRenderedGroups: positiveInt(source.maxRenderedGroups, base.maxRenderedGroups, 0, 10000),
    maxDomElements: positiveInt(source.maxDomElements, base.maxDomElements, 1, 1000000),
    batchSize: positiveInt(source.batchSize, base.batchSize, 1, 10000),
    largeGraphThreshold: positiveInt(
      source.largeGraphThreshold,
      base.largeGraphThreshold,
      1,
      100000,
    ),
    maxLabelChars: positiveInt(source.maxLabelChars, base.maxLabelChars, 8, 1000),
  };
}

function taskStatusIcon(status) {
  const key = typeof status === "string" ? status.trim().toUpperCase() : "";
  return TASK_STATUS_ICONS[key] || "•";
}

function nodeFreshnessMeta(node, layoutNode) {
  const state = String(
    (node && node.freshnessState) || (layoutNode && layoutNode.freshness) || "UNKNOWN",
  ).toUpperCase();
  const meta = formatCore.FRESHNESS_META[state] || formatCore.FRESHNESS_META.UNKNOWN;
  const reasonCode =
    (node && typeof node.reason === "string" && node.reason) ||
    (node && node.freshness && typeof node.freshness.reason === "string" && node.freshness.reason) ||
    null;
  const reasonText =
    (node && typeof node.reasonText === "string" && node.reasonText) ||
    (reasonCode ? formatCore.formatFreshnessReason(reasonCode) : "No reason provided.");
  const evidenceLabel =
    (node && typeof node.lastEvidenceLabel === "string" && node.lastEvidenceLabel) ||
    (node && node.freshness && typeof node.freshness.evidenceLabel === "string" && node.freshness.evidenceLabel) ||
    "No evidence timestamp";
  const limitation =
    (node && node.freshness && typeof node.freshness.limitation === "string" && node.freshness.limitation) ||
    formatCore.ACTIVE_NOT_LIVENESS_LIMITATION;
  return {
    state: meta.state,
    icon: meta.icon,
    label: meta.label,
    tone: meta.tone,
    reasonCode,
    reasonText,
    evidenceLabel,
    limitation,
  };
}

function nodeGateMeta(node, layoutNode) {
  const summary = (node && (node.reviewGateSummary || node.review_gate_summary)) || {};
  const status = String(
    (summary && summary.gate_status) ||
      (node && node.gateStatus) ||
      (layoutNode && layoutNode.gateStatus) ||
      "PENDING",
  ).toUpperCase();
  const meta = formatCore.GATE_STATUS_META[status] || formatCore.formatGateStatus(status);
  return {
    status: meta.status || status,
    icon: meta.icon || "?",
    label: meta.label || "Gate pending",
    tone: meta.tone || "pending",
    required: Array.isArray(summary.required_dimensions) ? summary.required_dimensions : [],
    missing: Array.isArray(summary.missing_dimensions) ? summary.missing_dimensions : [],
    failed: Array.isArray(summary.failed_dimensions) ? summary.failed_dimensions : [],
    effectiveOpenCount: Number.isFinite(summary.effective_open_blocking_findings_count)
      ? summary.effective_open_blocking_findings_count
      : 0,
  };
}

function nodeVerificationMeta(node) {
  const verification = (node && node.modelVerification) || null;
  const level = String(
    (verification && verification.level) ||
      (node && node.model_verification) ||
      "UNKNOWN",
  ).toUpperCase();
  const meta = verification && verification.label
    ? verification
    : formatCore.formatVerificationLevel(level);
  const recorded = Boolean(node && (node.model_verification || (verification && verification.level !== "UNKNOWN")));
  return {
    recorded,
    level: meta.level || level,
    label: recorded ? meta.label : "Not recorded",
    icon: recorded ? meta.icon || "?" : "○",
    limitation: meta.limitation || "",
    description: meta.description || "",
  };
}

export function buildNodeVisualLabel(node, layoutNode, semanticLevel, maxChars) {
  const id = String((node && node.id) || (layoutNode && layoutNode.id) || "unknown");
  const level = semanticLevel === "overview" || semanticLevel === "compact" ? semanticLevel : "detail";
  const semanticLimit = GRAPH_LABEL_LIMITS[level];
  const requestedLimit = Math.max(4, Math.floor(finiteNumber(maxChars, semanticLimit)));
  const maxCharsForLevel = Math.min(requestedLimit, semanticLimit);
  const maxWidth = GRAPH_NODE_LABEL_MAX_WIDTH;
  if (level === "overview") {
    return clampLabelToLimit(id, maxCharsForLevel, maxWidth);
  }
  const status = String((node && node.status) || (layoutNode && layoutNode.status) || "UNKNOWN").toUpperCase();
  const statusLabel = (node && node.statusLabel) || formatCore.formatStatusLabel(status);
  const freshness = nodeFreshnessMeta(node, layoutNode);
  const gate = nodeGateMeta(node, layoutNode);
  const hasOverride = Boolean(node && node.hasOverride);
  const idVisual = truncateLabel(id, Math.min(9, maxCharsForLevel));
  let label = clampLabelToLimit(`${taskStatusIcon(status)}${idVisual}`, maxCharsForLevel, maxWidth);

  if (level === "compact") {
    label = appendLabelPart(
      label,
      statusLabel,
      maxCharsForLevel,
      maxWidth,
      { allowTruncate: true },
    );
    label = appendLabelPart(
      label,
      `${freshness.icon}${freshness.state}`,
      maxCharsForLevel,
      maxWidth,
      { allowTruncate: true },
    );
    const gateToken = `gate ${gate.icon}${gate.status}`;
    const withGate = appendLabelPart(label, gateToken, maxCharsForLevel, maxWidth);
    if (withGate === label) {
      label = appendLabelPart(label, "gate", maxCharsForLevel, maxWidth);
    } else {
      label = withGate;
    }
    return label;
  }

  const title = (node && node.title) || (layoutNode && layoutNode.title) || "";
  const agent = (node && (node.assignmentLabel || node.agent || node.agent_profile)) || "Unassigned";
  if (title) {
    label = appendLabelPart(label, title, maxCharsForLevel, maxWidth, { allowTruncate: true });
  }
  if (hasOverride) {
    label = appendLabelPart(label, "⇄override", maxCharsForLevel, maxWidth);
  }
  label = appendLabelPart(
    label,
    `${freshness.icon}${freshness.state}`,
    maxCharsForLevel,
    maxWidth,
  );
  const fullGate = `gate ${gate.icon}${gate.status}`;
  const withFullGate = appendLabelPart(label, fullGate, maxCharsForLevel, maxWidth);
  if (withFullGate !== label) {
    label = withFullGate;
  } else {
    label = appendLabelPart(label, "gate", maxCharsForLevel, maxWidth);
  }
  label = appendLabelPart(label, statusLabel, maxCharsForLevel, maxWidth);
  label = appendLabelPart(label, agent, maxCharsForLevel, maxWidth);
  return label;
}

export function buildNodeAccessibleLabel(node, layoutNode, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const id = String((node && node.id) || (layoutNode && layoutNode.id) || "unknown");
  const title = (node && node.title) || (layoutNode && layoutNode.title) || "Untitled task";
  const wave = (node && node.wave) || (layoutNode && (layoutNode.wave || layoutNode.laneId)) || "unassigned";
  const current = Boolean(opts.currentWave) && wave === opts.currentWave;
  const status = String((node && node.status) || "UNKNOWN").toUpperCase();
  const statusLabel = (node && node.statusLabel) || formatCore.formatStatusLabel(status);
  const freshness = nodeFreshnessMeta(node, layoutNode);
  const gate = nodeGateMeta(node, layoutNode);
  const verification = nodeVerificationMeta(node);
  const profile = (node && node.agent_profile) || "unassigned";
  const agent = (node && node.agent) || "unassigned";
  const override = node && node.assignmentOverride;
  const overrideText = override
    ? `Override ${override.label || "assignment override"}: ${override.reasonText || "No override reason recorded."}`
    : "No assignment override";
  const dependsOn = node && Array.isArray(node.depends_on) ? node.depends_on : [];
  const dependents = node && Array.isArray(node.dependents) ? node.dependents : [];
  const parts = [
    `Task ${id}: ${title}.`,
    `Status ${statusLabel} (${status}).`,
    `Freshness ${freshness.state}: ${freshness.label}. Reason: ${freshness.reasonText}${freshness.reasonCode ? ` (${freshness.reasonCode})` : ""}. ${freshness.evidenceLabel}. ${freshness.limitation}`,
    `Agent profile ${profile}; assigned agent ${agent}; ${overrideText}.`,
    `Model verification ${verification.label}${verification.limitation ? `: ${verification.limitation}` : "."}`,
    `Review gate ${gate.icon} ${gate.label} (${gate.status}); missing dimensions: ${gate.missing.length > 0 ? gate.missing.join(", ") : "none"}; failed dimensions: ${gate.failed.length > 0 ? gate.failed.join(", ") : "none"}; effective open blocking findings: ${gate.effectiveOpenCount}.`,
    `Wave ${wave}${current ? " (current wave)" : ""}. Depends on: ${dependsOn.length > 0 ? dependsOn.join(", ") : "none"}; dependents: ${dependents.length > 0 ? dependents.join(", ") : "none"}.`,
  ];
  if (opts.selected) {
    parts.push("Selected task.");
  }
  return parts.join(" ");
}

export function buildNodeTooltip(node, layoutNode, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const id = String((node && node.id) || (layoutNode && layoutNode.id) || "unknown");
  const freshness = nodeFreshnessMeta(node, layoutNode);
  const gate = nodeGateMeta(node, layoutNode);
  const verification = nodeVerificationMeta(node);
  const lines = [
    `${id} — ${freshness.state} (${freshness.icon})`,
    `Reason: ${freshness.reasonText}${freshness.reasonCode ? ` (${freshness.reasonCode})` : ""}`,
    freshness.evidenceLabel,
    freshness.limitation,
    `Gate ${gate.icon} ${gate.status}: ${gate.label}`,
  ];
  if (verification.recorded) {
    lines.push(`Model verification: ${verification.label}${verification.limitation ? ` — ${verification.limitation}` : ""}`);
  }
  if (opts.currentWave) {
    lines.push(`Current wave: ${opts.currentWave}`);
  }
  return lines.join(" | ");
}

/**
 * Build the bounded render state (filtered model, collapse layout, progressive
 * plan, viewport and semantic zoom) without touching the DOM.
 */
export function buildRenderState(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const totalStart = nowMs();

  const modelStart = nowMs();
  const model =
    opts.model && Array.isArray(opts.model.nodes)
      ? opts.model
      : buildDagModel(opts.workflow || opts.data || opts, { thresholds: opts.thresholds });
  const modelMs = nowMs() - modelStart;

  const filterStart = nowMs();
  const filterResult =
    opts.filterResult && Array.isArray(opts.filterResult.nodeIds)
      ? opts.filterResult
      : filterWorkflow(model, opts.filters !== undefined ? opts.filters : {});
  const filterMs = nowMs() - filterStart;

  const collapseState = isPlainObject(opts.collapseState)
    ? opts.collapseState
    : opts.collapsed
      ? createCollapseState({ collapsed: opts.collapsed, selection: opts.selection })
      : createCollapseState({ selection: opts.selection });
  const waveGroups = Array.isArray(opts.waveGroups)
    ? opts.waveGroups
    : Array.isArray(collapseState.waveGroups)
      ? collapseState.waveGroups
      : [];

  const sourceViewport = isPlainObject(opts.viewportState) ? opts.viewportState : null;
  const zoom = clampZoom(
    sourceViewport
      ? sourceViewport.zoom
      : opts.zoom !== undefined
        ? opts.zoom
        : 1,
  );
  const layoutOptions = {
    ...DEFAULT_RENDER_LAYOUT_OPTIONS,
    ...(isPlainObject(opts.layoutOptions) ? opts.layoutOptions : {}),
    zoom,
    visibleNodeIds: Array.isArray(filterResult.nodeIds) ? filterResult.nodeIds.slice() : [],
  };
  if (waveGroups.length > 0) {
    layoutOptions.waveGroups = waveGroups;
  }

  const layoutStart = nowMs();
  const recomputed = recomputeCollapseLayout(model, collapseState, {
    layoutOptions,
    filterResult,
  });
  const layout = recomputed.layout;
  const layoutMs = nowMs() - layoutStart;

  const budget = normalizeRenderBudget(opts.budget);
  const plan = planProgressiveRender(layout, {
    budget,
    selection: opts.selection !== undefined ? opts.selection : sourceViewport ? sourceViewport.selection : null,
    filters: filterResult.filters,
  });

  const viewportSize = extractViewportSize(
    opts.viewportSize ||
      (sourceViewport && sourceViewport.viewport) ||
      opts.viewport ||
      null,
  );
  const viewport = createViewportState({
    layout,
    viewport: viewportSize,
    zoom,
    panX: sourceViewport ? sourceViewport.panX : opts.panX !== undefined ? opts.panX : 0,
    panY: sourceViewport ? sourceViewport.panY : opts.panY !== undefined ? opts.panY : 0,
    selection: opts.selection !== undefined ? opts.selection : sourceViewport ? sourceViewport.selection : null,
    filters: filterResult.filters,
    reducedMotion: opts.reducedMotion,
  });

  const semanticZoom = getSemanticZoomLevel(viewport.zoom);
  const semanticLevel = semanticZoom.level;
  const emptyResult = Boolean(model.noPlan || filterResult.isEmpty);
  const renderMode = emptyResult
    ? RENDER_MODES.EMPTY
    : plan.omitted.nodes > 0 ||
        plan.omitted.edges > 0 ||
        plan.omitted.lanes > 0 ||
        plan.omitted.groups > 0
      ? RENDER_MODES.PROGRESSIVE
      : RENDER_MODES.FULL;
  const emptyMessage = model.noPlan
    ? model.emptyMessage || NO_PLAN_MESSAGE
    : filterResult.isEmpty
      ? filterResult.emptyMessage || FILTERED_EMPTY_MESSAGE
      : null;

  return {
    version: DAG_RENDER_VERSION,
    model,
    filterResult,
    layout,
    plan,
    collapseState: recomputed.state || collapseState,
    waveGroups: waveGroups.slice(),
    budget,
    viewport,
    semanticZoom,
    semanticLevel,
    renderMode,
    emptyMessage,
    emptyTitle: model.noPlan
      ? "No plan loaded"
      : filterResult.isFilteredEmpty
        ? "No matching tasks"
        : "No workflow tasks",
    timings: {
      modelMs,
      filterMs,
      layoutMs,
      totalMs: nowMs() - totalStart,
    },
  };
}

/**
 * Convert a node's childNodes into a plain array without relying on
 * Array.isArray. Supports real NodeList/HTMLCollection (length + item),
 * array-like objects (length/index/item) and plain arrays; null-safe and
 * resilient to sparse/iterable collections.
 */
export function getChildNodes(node) {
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

/**
 * Count DOM element nodes under a root (text/comment nodes are ignored here;
 * text nodes are counted separately by `countDomNodes`). Works with the
 * browser DOM (NodeList/HTMLCollection) and array-like fake DOMs.
 */
export function countDomElements(root) {
  if (!root) {
    return 0;
  }
  let count = root.nodeType === 1 ? 1 : 0;
  for (const child of getChildNodes(root)) {
    if (!child) {
      continue;
    }
    if (child.nodeType === 1) {
      count += countDomElements(child);
    } else if (child.nodeType === 11 || child.nodeType === 9) {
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
  for (const child of getChildNodes(root)) {
    if (!child) {
      continue;
    }
    if (child.nodeType === 1 || child.nodeType === 3) {
      const nested = countDomNodes(child);
      elements += nested.elements;
      textNodes += nested.textNodes;
    } else if (child.nodeType === 11 || child.nodeType === 9) {
      const nested = countDomNodes(child);
      elements += nested.elements;
      textNodes += nested.textNodes;
    }
    // Comment (nodeType 8) and other non-content nodes are ignored safely.
  }
  return { elements, textNodes, total: elements + textNodes };
}

function buildLaneLabel(lane) {
  const gateMeta = formatCore.formatGateStatus(lane.gateStatus || "PENDING");
  const parts = [`${lane.id}${lane.isCurrent ? " · CURRENT WAVE" : ""}`];
  parts.push(lane.statusLabel || formatCore.formatStatusLabel(lane.status || "UNKNOWN"));
  parts.push(`${gateMeta.icon} ${gateMeta.label}`);
  const shown = Number.isFinite(lane.visibleTaskCount) ? lane.visibleTaskCount : lane.taskCount;
  if (Number.isFinite(lane.taskCount)) {
    parts.push(shown !== lane.taskCount ? `${shown} of ${lane.taskCount} tasks shown` : `${lane.taskCount} task${lane.taskCount === 1 ? "" : "s"}`);
  }
  return parts.join(" · ");
}

function createEmptyGraphElement(doc, renderState) {
  const container = domCore.createElement(
    "div",
    {
      className: "wf-graph-empty",
      attrs: {
        "data-role": "workflow-graph-empty",
        "data-render-mode": RENDER_MODES.EMPTY,
        "data-empty-kind": renderState.model.noPlan
          ? "no-plan"
          : renderState.filterResult.isFilteredEmpty
            ? "filtered"
            : "empty",
        role: "status",
        "aria-live": "polite",
      },
    },
    doc,
  );
  const title = domCore.createElement(
    "p",
    { className: "wf-graph-empty-title", text: renderState.emptyTitle || "No workflow tasks" },
    doc,
  );
  const message = domCore.createElement(
    "p",
    {
      className: "wf-graph-empty-message",
      text: renderState.emptyMessage || renderState.model.emptyMessage || FILTERED_EMPTY_MESSAGE,
    },
    doc,
  );
  const note = domCore.createElement(
    "p",
    {
      className: "wf-graph-empty-note",
      text: "The accessible task and wave tables below remain available; no graph nodes are rendered while the visible result set is empty.",
    },
    doc,
  );
  domCore.appendChildren(container, [title, message, note], doc);
  return container;
}

/**
 * Render the workflow dependency graph SVG with lanes, edges and task nodes.
 *
 * Options: `model` or `workflow`/`data`, `filters`/`filterResult`,
 * `collapseState`/`collapsed`, `waveGroups`, `selection`, `viewportState`/
 * `viewportSize`/`zoom`/`panX`/`panY`, `budget`, `layoutOptions`,
 * `idPrefix`, `reducedMotion`, `onSelect(taskId, meta)`,
 * `onActiveChange(taskId)`, `shouldSuppressActivation(event)`.
 *
 * @param {Document} doc
 * @param {object} [options]
 * @returns {object} graph handle with `element`, stats, timings and helpers
 */
export function renderWorkflowGraph(doc, options = {}) {
  const start = nowMs();
  const opts = isPlainObject(options) ? options : {};
  const documentRef = doc || opts.document || null;
  if (
    !documentRef ||
    typeof documentRef.createElement !== "function" ||
    typeof documentRef.createElementNS !== "function"
  ) {
    throw new TypeError("renderWorkflowGraph requires a document with SVG creation helpers.");
  }
  const renderState = buildRenderState(opts);
  const {
    model,
    filterResult,
    layout,
    plan,
    viewport,
    semanticZoom,
    semanticLevel,
    renderMode,
  } = renderState;
  const idPrefix = `wf-${safeDomId(opts.idPrefix || "workflow-graph", "graph")}`;
  const selectionId =
    typeof opts.selection === "string" && opts.selection
      ? opts.selection
      : viewport.selectedTaskId || null;
  const labelMaxChars = renderState.budget.maxLabelChars;

  if (renderMode === RENDER_MODES.EMPTY) {
    const element = createEmptyGraphElement(documentRef, renderState);
    const timings = {
      ...renderState.timings,
      renderMs: nowMs() - start,
      totalMs: nowMs() - start,
    };
    const stats = {
      renderMode: RENDER_MODES.EMPTY,
      nodeCount: 0,
      totalNodeCount: Array.isArray(model.nodes) ? model.nodes.length : 0,
      edgeCount: 0,
      totalEdgeCount: Array.isArray(model.edges) ? model.edges.length : 0,
      waveEdgeCount: 0,
      laneCount: 0,
      totalLaneCount: Array.isArray(model.waves) ? model.waves.length : 0,
      groupCount: 0,
      omittedNodes: 0,
      omittedEdges: 0,
      omittedLanes: 0,
      omittedGroups: 0,
      domNodeCount: countDomElements(element),
      domElementCount: countDomElements(element),
      bounded: true,
      withinBudget: true,
      largeGraph: Array.isArray(model.nodes) && model.nodes.length >= renderState.budget.largeGraphThreshold,
      semanticLevel,
      semanticLabelMode: semanticZoom.labelMode,
      budget: { ...renderState.budget },
    };
    const noop = () => {};
    return {
      version: DAG_RENDER_VERSION,
      element,
      svg: null,
      model,
      filterResult,
      layout,
      plan,
      collapseState: renderState.collapseState,
      viewport,
      semanticZoom,
      semanticLevel,
      renderMode: RENDER_MODES.EMPTY,
      stats,
      timings,
      nodeElements: new Map(),
      edgeElements: [],
      orderedIds: [],
      activeNodeId: null,
      setSelection: noop,
      setRovingFocus: noop,
      focusNode: () => false,
      getNodeElement: () => null,
      getActiveNodeId: () => null,
      updateViewport: () => false,
    };
  }

  const viewBox = toSvgViewBox(viewport);
  const svgAttrs = {
    viewBox: viewBox.viewBox,
    width: "100%",
    height: "100%",
    role: "group",
    "aria-roledescription": "Workflow dependency graph",
    "aria-labelledby": `${idPrefix}-title`,
    "aria-describedby": `${idPrefix}-desc`,
    focusable: "false",
    "data-role": "workflow-graph-svg",
    "data-render-mode": renderMode,
    "data-node-count": String(plan.nodes.length),
    "data-total-node-count": String(Array.isArray(model.nodes) ? model.nodes.length : 0),
    "data-edge-count": String(plan.edges.length),
    "data-lane-count": String(plan.lanes.length),
    "data-semantic-zoom": semanticLevel,
    "data-zoom": String(viewport.zoom),
    "data-pan-x": String(viewport.panX),
    "data-pan-y": String(viewport.panY),
    "data-current-wave": attributeText(model.currentWave || "", 80),
    "data-selected-task": selectionId ? attributeText(selectionId, 80) : "",
    "data-bounded": plan.bounded ? "true" : "false",
    "data-progressive": plan.progressive.hasMore ? "true" : "false",
  };
  const svg = domCore.createSvgElement(
    "svg",
    { className: "wf-graph-svg", attrs: svgAttrs },
    documentRef,
  );

  const title = domCore.createSvgElement(
    "title",
    {
      attrs: { id: `${idPrefix}-title` },
      text: `Workflow dependency graph${model.currentWave ? `: current wave ${model.currentWave}` : ""}`,
    },
    documentRef,
  );
  const visibleLanes = plan.lanes.filter((lane) => !lane.hidden);
  const desc = domCore.createSvgElement(
    "desc",
    {
      attrs: { id: `${idPrefix}-desc` },
      text:
        `Showing ${plan.nodes.length} of ${Array.isArray(model.nodes) ? model.nodes.length : 0} tasks across ${visibleLanes.length} waves with ${plan.edges.length} dependency edges. ` +
        `${model.currentWave ? `Current wave ${model.currentWave}. ` : ""}` +
        "Wave lanes show dependency order and grouping, not proof of parallel execution; ownership mode serializes shared-tree writers. " +
        `Selected task: ${selectionId || "none"}. Use the accessible task and wave tables for complete node, edge, status, freshness, assignment and gate details. ` +
        `${formatCore.ACTIVE_NOT_LIVENESS_LIMITATION} ${formatCore.VERIFIED_LIMITATION}`,
    },
    documentRef,
  );
  domCore.appendChildren(svg, [title, desc], documentRef);

  const defs = domCore.createSvgElement("defs", {}, documentRef);
  const marker = domCore.createSvgElement(
    "marker",
    {
      attrs: {
        id: `${idPrefix}-arrow`,
        viewBox: "0 0 10 10",
        refX: "9",
        refY: "5",
        markerWidth: "8",
        markerHeight: "8",
        orient: "auto",
      },
    },
    documentRef,
  );
  const markerPath = domCore.createSvgElement(
    "path",
    {
      className: "wf-arrow-head",
      attrs: { d: "M 0 0 L 10 5 L 0 10 z" },
    },
    documentRef,
  );
  domCore.appendChildren(marker, [markerPath], documentRef);
  domCore.appendChildren(defs, [marker], documentRef);
  domCore.appendChildren(svg, [defs], documentRef);

  const markerRef = opts.markerRef !== false;

  // Groups first (background blocks).
  for (const group of plan.groups || []) {
    if (!group || !Number.isFinite(group.x) || !Number.isFinite(group.y)) {
      continue;
    }
    const groupRect = domCore.createSvgElement(
      "rect",
      {
        className: `wf-group${group.collapsed ? " is-collapsed" : ""}`,
        attrs: {
          id: `dag-group-${safeDomId(group.id, "group")}`,
          x: group.x,
          y: group.y,
          width: Math.max(0, group.width),
          height: Math.max(0, group.height),
          rx: 8,
          ry: 8,
          "aria-hidden": "true",
          "data-role": "dag-group",
          "data-group-id": attributeText(group.id, 80),
          "data-collapsed": group.collapsed ? "true" : "false",
        },
      },
      documentRef,
    );
    const headerHeight =
      group.header && Number.isFinite(group.header.height) ? group.header.height : 32;
    const groupLabel = domCore.createSvgElement(
      "text",
      {
        className: "wf-group-label",
        attrs: {
          x: group.x + 12,
          y: group.y + Math.round(headerHeight / 2),
          "dominant-baseline": "middle",
          "aria-hidden": "true",
          "data-role": "dag-group-label",
          "data-group-id": attributeText(group.id, 80),
        },
        text: `Group: ${truncateLabel(group.label || group.id, 60)} (${(group.waveIds || []).length} waves${group.collapsed ? " collapsed" : ""})`,
      },
      documentRef,
    );
    domCore.appendChildren(svg, [groupRect, groupLabel], documentRef);
    const placeholder = group.collapsed ? group.placeholder : null;
    if (placeholder && Number.isFinite(placeholder.x)) {
      const phRect = domCore.createSvgElement(
        "rect",
        {
          className: "wf-collapsed-placeholder",
          attrs: {
            x: placeholder.x,
            y: placeholder.y,
            width: Math.max(0, placeholder.width),
            height: Math.max(0, placeholder.height),
            rx: 6,
            ry: 6,
            "aria-hidden": "true",
            "data-role": "dag-collapsed-placeholder",
            "data-group-id": attributeText(group.id, 80),
          },
        },
        documentRef,
      );
      const phText = domCore.createSvgElement(
        "text",
        {
          className: "wf-collapsed-label",
          attrs: {
            x: placeholder.x + 10,
            y: placeholder.y + Math.round(placeholder.height / 2),
            "dominant-baseline": "middle",
            "aria-hidden": "true",
            "data-role": "dag-collapsed-placeholder-label",
            "data-group-id": attributeText(group.id, 80),
          },
          text: placeholder.label || `${group.label} (collapsed)`,
        },
        documentRef,
      );
      domCore.appendChildren(svg, [phRect, phText], documentRef);
    }
  }

  // Wave lanes.
  const renderedLaneIds = new Set();
  for (const lane of visibleLanes) {
    const laneId = lane.id || lane.waveId;
    renderedLaneIds.add(laneId);
    const laneRect = domCore.createSvgElement(
      "rect",
      {
        className: `wf-lane${lane.isCurrent ? " is-current" : ""}${lane.collapsed ? " is-collapsed" : ""}`,
        attrs: {
          id: `dag-lane-${safeDomId(laneId, "lane")}`,
          x: lane.x,
          y: lane.y,
          width: Math.max(0, lane.width),
          height: Math.max(0, lane.height),
          rx: 10,
          ry: 10,
          "aria-hidden": "true",
          "data-role": "dag-lane",
          "data-wave-id": attributeText(laneId, 80),
          "data-current": lane.isCurrent ? "true" : "false",
          "data-collapsed": lane.collapsed ? "true" : "false",
        },
      },
      documentRef,
    );
    const headerHeight =
      lane.header && Number.isFinite(lane.header.height) ? lane.header.height : 44;
    const laneLabel = domCore.createSvgElement(
      "text",
      {
        className: `wf-lane-label${lane.isCurrent ? " is-current" : ""}`,
        attrs: {
          x: lane.x + 12,
          y: lane.y + Math.round(headerHeight / 2),
          "dominant-baseline": "middle",
          "aria-hidden": "true",
          "data-role": "dag-lane-label",
          "data-wave-id": attributeText(laneId, 80),
          "data-tone": lane.isCurrent
            ? "current"
            : formatCore.formatGateStatus(lane.gateStatus || "PENDING").tone,
        },
        text: buildLaneLabel(lane),
      },
      documentRef,
    );
    domCore.appendChildren(svg, [laneRect, laneLabel], documentRef);
    if (lane.collapsed && lane.placeholder && Number.isFinite(lane.placeholder.x)) {
      const phRect = domCore.createSvgElement(
        "rect",
        {
          className: "wf-collapsed-placeholder",
          attrs: {
            x: lane.placeholder.x,
            y: lane.placeholder.y,
            width: Math.max(0, lane.placeholder.width),
            height: Math.max(0, lane.placeholder.height),
            rx: 6,
            ry: 6,
            "aria-hidden": "true",
            "data-role": "dag-collapsed-placeholder",
            "data-wave-id": attributeText(laneId, 80),
          },
        },
        documentRef,
      );
      const phText = domCore.createSvgElement(
        "text",
        {
          className: "wf-collapsed-label",
          attrs: {
            x: lane.placeholder.x + 10,
            y: lane.placeholder.y + Math.round(lane.placeholder.height / 2),
            "dominant-baseline": "middle",
            "aria-hidden": "true",
            "data-role": "dag-collapsed-placeholder-label",
            "data-wave-id": attributeText(laneId, 80),
          },
          text: lane.placeholder.label || `${laneId} (collapsed)`,
        },
        documentRef,
      );
      domCore.appendChildren(svg, [phRect, phText], documentRef);
    }
  }

  // Wave dependency edges (filtered to rendered lanes).
  const waveEdgeRecords = [];
  const rawWaveEdges = Array.isArray(layout.waveEdges) ? layout.waveEdges : [];
  for (const edge of rawWaveEdges) {
    if (!edge || typeof edge.d !== "string") {
      continue;
    }
    if (!renderedLaneIds.has(edge.source) || !renderedLaneIds.has(edge.target)) {
      continue;
    }
    const path = domCore.createSvgElement(
      "path",
      {
        className: "wf-wave-edge",
        attrs: {
          d: edge.d,
          fill: "none",
          ...(markerRef ? { "marker-end": `url(#${idPrefix}-arrow)` } : {}),
          focusable: "false",
          "aria-hidden": "true",
          "data-role": "dag-wave-edge",
          "data-edge-id": attributeText(edge.id || `wave_dependency:${edge.source}->${edge.target}`, 160),
          "data-source": attributeText(edge.source, 80),
          "data-target": attributeText(edge.target, 80),
        },
      },
      documentRef,
    );
    waveEdgeRecords.push({ element: path, source: edge.source, target: edge.target });
    domCore.appendChildren(svg, [path], documentRef);
  }

  // Task dependency edges.
  const edgeRecords = [];
  for (const edge of plan.edges || []) {
    if (!edge || typeof edge.d !== "string") {
      continue;
    }
    const isSelected = Boolean(selectionId) && (edge.source === selectionId || edge.target === selectionId);
    const path = domCore.createSvgElement(
      "path",
      {
        className: `wf-edge${isSelected ? " is-selected" : ""}`,
        attrs: {
          d: edge.d,
          fill: "none",
          ...(markerRef ? { "marker-end": `url(#${idPrefix}-arrow)` } : {}),
          focusable: "false",
          "aria-hidden": "true",
          "data-role": "dag-edge",
          "data-edge-id": attributeText(edge.id || `task_dependency:${edge.source}->${edge.target}`, 160),
          "data-source": attributeText(edge.source, 80),
          "data-target": attributeText(edge.target, 80),
          "data-source-wave": attributeText(edge.sourceWave || "", 80),
          "data-target-wave": attributeText(edge.targetWave || "", 80),
          "data-selected": isSelected ? "true" : "false",
        },
      },
      documentRef,
    );
    edgeRecords.push({
      element: path,
      source: edge.source,
      target: edge.target,
      id: edge.id || `task_dependency:${edge.source}->${edge.target}`,
    });
    domCore.appendChildren(svg, [path], documentRef);
  }

  // Task nodes (one focusable rect + one non-focusable visible label).
  const nodeElements = new Map();
  const orderedIds = [];
  const currentWaveId = model.currentWave || null;
  let activeNodeId = null;

  function clampNodeIndex(index) {
    if (orderedIds.length === 0) {
      return -1;
    }
    if (index < 0) {
      return 0;
    }
    if (index >= orderedIds.length) {
      return orderedIds.length - 1;
    }
    return index;
  }

  function nodeMeta(taskId) {
    const record = nodeElements.get(taskId);
    if (!record) {
      return null;
    }
    const node = record.node;
    return {
      id: taskId,
      node,
      source: "graph-node",
      originElement: record.rect,
      focusKey: record.rect.getAttribute
        ? record.rect.getAttribute("data-focus-key")
        : `workflow:graph-node:${taskId}`,
    };
  }

  function setRovingFocus(taskId, focusOptions = {}) {
    const focusOpts = isPlainObject(focusOptions) ? focusOptions : {};
    const targetId = nodeElements.has(taskId)
      ? taskId
      : orderedIds.length > 0
        ? orderedIds[0]
        : null;
    activeNodeId = targetId;
    for (const [id, record] of nodeElements.entries()) {
      const tabIndex = id === targetId ? "0" : "-1";
      if (record.rect.getAttribute && record.rect.getAttribute("tabindex") === tabIndex) {
        // already set
      } else if (typeof record.rect.setAttribute === "function") {
        domCore.setAttributeSafe(record.rect, "tabindex", tabIndex);
      }
    }
    if (targetId && nodeElements.has(targetId)) {
      const target = nodeElements.get(targetId);
      if (typeof svg.setAttribute === "function") {
        domCore.setAttributeSafe(svg, "aria-activedescendant", target.rect.getAttribute("id") || "");
        domCore.setAttributeSafe(svg, "data-active-node", targetId);
      }
      if (focusOpts.focus === true) {
        domCore.focusElement(target.rect);
      }
      if (typeof opts.onActiveChange === "function") {
        try {
          opts.onActiveChange(targetId);
        } catch {
          // Callback failures must never break graph focus handling.
        }
      }
    }
    return targetId;
  }

  function setSelection(nextSelectedId, selectionOptions = {}) {
    const selectionOpts = isPlainObject(selectionOptions) ? selectionOptions : {};
    const selected = typeof nextSelectedId === "string" && nextSelectedId ? nextSelectedId : null;
    for (const [id, record] of nodeElements.entries()) {
      const isSelected = id === selected;
      const base = record.baseClass;
      const nextClass = isSelected ? `${base} is-selected` : base;
      if (record.rect.getAttribute && record.rect.getAttribute("class") !== nextClass) {
        if (typeof record.rect.setAttribute === "function") {
          domCore.setAttributeSafe(record.rect, "class", nextClass);
        }
      }
      if (typeof record.rect.setAttribute === "function") {
        domCore.setAttributeSafe(record.rect, "aria-pressed", isSelected ? "true" : "false");
        domCore.setAttributeSafe(record.rect, "data-selected", isSelected ? "true" : "false");
      }
    }
    for (const edge of edgeRecords) {
      const isSelected = Boolean(selected) && (edge.source === selected || edge.target === selected);
      if (typeof edge.element.setAttribute === "function") {
        domCore.setAttributeSafe(
          edge.element,
          "class",
          `wf-edge${isSelected ? " is-selected" : ""}`,
        );
        domCore.setAttributeSafe(edge.element, "data-selected", isSelected ? "true" : "false");
      }
    }
    if (typeof svg.setAttribute === "function") {
      domCore.setAttributeSafe(svg, "data-selected-task", selected || "");
    }
    if (selectionOpts.updateRoving !== false && selected && nodeElements.has(selected)) {
      setRovingFocus(selected, { focus: false });
    }
    return selected;
  }

  function focusNode(taskId) {
    if (!nodeElements.has(taskId)) {
      return false;
    }
    setRovingFocus(taskId, { focus: true });
    return true;
  }

  function moveNodeFocus(fromId, key) {
    const index = orderedIds.indexOf(fromId);
    if (index === -1) {
      return null;
    }
    let nextIndex = index;
    if (key === "ArrowRight" || key === "ArrowDown") {
      nextIndex = clampNodeIndex(index + 1);
    } else if (key === "ArrowLeft" || key === "ArrowUp") {
      nextIndex = clampNodeIndex(index - 1);
    } else if (key === "Home") {
      nextIndex = 0;
    } else if (key === "End") {
      nextIndex = orderedIds.length - 1;
    } else {
      return null;
    }
    const nextId = orderedIds[nextIndex];
    setRovingFocus(nextId, { focus: true });
    return nextId;
  }

  function handleNodeKeydown(event, taskId) {
    if (!event || typeof event !== "object") {
      return { handled: false };
    }
    const key = typeof event.key === "string" ? event.key : "";
    const navigationKeys = ["ArrowRight", "ArrowLeft", "ArrowUp", "ArrowDown", "Home", "End"];
    if (navigationKeys.includes(key)) {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      if (typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      const nextId = moveNodeFocus(taskId, key);
      return { handled: true, action: "move", taskId: nextId };
    }
    if (key === "Enter" || key === " " || key === "Spacebar") {
      if (typeof event.preventDefault === "function") {
        event.preventDefault();
      }
      if (typeof event.stopPropagation === "function") {
        event.stopPropagation();
      }
      if (typeof opts.onSelect === "function") {
        try {
          opts.onSelect(taskId, nodeMeta(taskId) || { id: taskId, source: "graph-node", event });
        } catch {
          // Callback failures must not break the graph.
        }
      }
      return { handled: true, action: "select", taskId };
    }
    return { handled: false };
  }

  for (const layoutNode of plan.nodes) {
    const taskId = layoutNode.id;
    if (typeof taskId !== "string" || !taskId) {
      continue;
    }
    const node = model.nodeById && model.nodeById[taskId] ? model.nodeById[taskId] : layoutNode;
    const freshness = nodeFreshnessMeta(node, layoutNode);
    const gate = nodeGateMeta(node, layoutNode);
    const verification = nodeVerificationMeta(node);
    const status = String((node && node.status) || layoutNode.status || "UNKNOWN").toUpperCase();
    const statusLabel = (node && node.statusLabel) || formatCore.formatStatusLabel(status);
    const statusTone = (node && node.statusTone) || status.toLowerCase();
    const selected = selectionId === taskId;
    const inCurrentWave = Boolean(currentWaveId) && ((node && node.wave) || layoutNode.wave) === currentWaveId;
    const hasOverride = Boolean(node && node.hasOverride);
    const statusIcon = taskStatusIcon(status);
    const wave = (node && node.wave) || layoutNode.wave || "";
    const baseClass = [
      "wf-node",
      `tone-${safeDomId(statusTone, "unknown")}`,
      `freshness-${freshness.tone}`,
      `gate-${gate.tone}`,
      hasOverride ? "has-override" : "",
      inCurrentWave ? "in-current-wave" : "",
    ]
      .filter(Boolean)
      .join(" ");
    const accessibleLabel = buildNodeAccessibleLabel(node, layoutNode, {
      currentWave: currentWaveId,
      selected,
    });
    const tooltip = buildNodeTooltip(node, layoutNode, { currentWave: currentWaveId });
    const rectId = `${idPrefix}-node-${safeDomId(taskId, "task")}`;

    const rect = domCore.createSvgElement(
      "rect",
      {
        className: selected ? `${baseClass} is-selected` : baseClass,
        attrs: {
          id: rectId,
          x: layoutNode.x,
          y: layoutNode.y,
          width: Math.max(1, layoutNode.width),
          height: Math.max(1, layoutNode.height),
          rx: 8,
          ry: 8,
          tabindex: "0",
          role: "button",
          "aria-label": attributeText(accessibleLabel, 6000),
          "aria-pressed": selected ? "true" : "false",
          "aria-roledescription": "task node",
          "aria-keyshortcuts": "Enter Space",
          title: attributeText(tooltip, 3000),
          "data-role": "dag-node",
          "data-task-id": attributeText(taskId, 80),
          "data-id": attributeText(taskId, 80),
          "data-wave": attributeText(wave, 80),
          "data-status": attributeText(status, 40),
          "data-freshness-state": attributeText(freshness.state, 40),
          "data-freshness-reason": attributeText(freshness.reasonCode || "", 120),
          "data-last-evidence": attributeText(
            (node && (node.lastEvidenceAt || node.last_evidence_at)) || "",
            120,
          ),
          "data-gate-status": attributeText(gate.status, 40),
          "data-selected": selected ? "true" : "false",
          "data-has-override": hasOverride ? "true" : "false",
          "data-current-wave": inCurrentWave ? "true" : "false",
          "data-focus-key": `workflow:graph-node:${attributeText(taskId, 80)}`,
        },
      },
      documentRef,
    );

    const visualLabel = buildNodeVisualLabel(node, layoutNode, semanticLevel, labelMaxChars);
    const text = domCore.createSvgElement(
      "text",
      {
        className: "wf-node-label",
        attrs: {
          x: layoutNode.x + 10,
          y: layoutNode.y + Math.round(layoutNode.height / 2),
          "dominant-baseline": "middle",
          "aria-hidden": "true",
          "data-role": "dag-node-label",
          "data-task-id": attributeText(taskId, 80),
        },
        text: visualLabel,
      },
      documentRef,
    );

    const record = {
      rect,
      text,
      node,
      layoutNode,
      baseClass,
      statusIcon,
      statusLabel,
      verification,
    };
    nodeElements.set(taskId, record);
    orderedIds.push(taskId);

    if (typeof rect.addEventListener === "function") {
      rect.addEventListener("click", (event) => {
        if (typeof opts.shouldSuppressActivation === "function") {
          let suppress = false;
          try {
            suppress = opts.shouldSuppressActivation(event) === true;
          } catch {
            suppress = false;
          }
          if (suppress) {
            return;
          }
        }
        if (typeof opts.onSelect === "function") {
          try {
            opts.onSelect(taskId, { ...nodeMeta(taskId), event });
          } catch {
            // Callback failures must not break the graph.
          }
        }
      });
      rect.addEventListener("keydown", (event) => {
        handleNodeKeydown(event, taskId);
      });
    }

    domCore.appendChildren(svg, [rect, text], documentRef);
  }

  if (orderedIds.length > 0) {
    const initialActive = selectionId && nodeElements.has(selectionId)
      ? selectionId
      : orderedIds[0];
    setRovingFocus(initialActive, { focus: false });
    setSelection(selectionId, { updateRoving: false });
  }

  function updateViewport(nextViewport) {
    if (!isPlainObject(nextViewport)) {
      return false;
    }
    const nextBox = toSvgViewBox(nextViewport);
    if (typeof svg.setAttribute === "function") {
      domCore.setAttributeSafe(svg, "viewBox", nextBox.viewBox);
      domCore.setAttributeSafe(svg, "data-zoom", String(nextViewport.zoom));
      domCore.setAttributeSafe(svg, "data-pan-x", String(nextViewport.panX));
      domCore.setAttributeSafe(svg, "data-pan-y", String(nextViewport.panY));
      domCore.setAttributeSafe(
        svg,
        "data-semantic-zoom",
        nextViewport.semanticZoom ? nextViewport.semanticZoom.level : semanticLevel,
      );
      domCore.setAttributeSafe(
        svg,
        "data-zoom-percent",
        String(nextViewport.zoomPercent !== undefined ? nextViewport.zoomPercent : Math.round(nextViewport.zoom * 100)),
      );
    }
    return true;
  }

  const domElementCount = countDomElements(svg);
  const renderMs = nowMs() - start;
  const stats = {
    renderMode,
    nodeCount: plan.nodes.length,
    totalNodeCount: Array.isArray(model.nodes) ? model.nodes.length : 0,
    edgeCount: plan.edges.length,
    totalEdgeCount: Array.isArray(model.edges) ? model.edges.length : 0,
    waveEdgeCount: waveEdgeRecords.length,
    laneCount: visibleLanes.length,
    totalLaneCount: Array.isArray(model.waves) ? model.waves.length : 0,
    groupCount: Array.isArray(plan.groups) ? plan.groups.length : 0,
    omittedNodes: plan.omitted.nodes,
    omittedEdges: plan.omitted.edges,
    omittedLanes: plan.omitted.lanes,
    omittedGroups: plan.omitted.groups,
    domNodeCount: domElementCount,
    domElementCount,
    bounded: plan.bounded,
    withinBudget: plan.withinBudget,
    largeGraph: plan.budget.largeGraph,
    semanticLevel,
    semanticLabelMode: semanticZoom.labelMode,
    budget: { ...renderState.budget },
  };
  const timings = {
    ...renderState.timings,
    renderMs,
    totalMs: nowMs() - start,
  };

  return {
    version: DAG_RENDER_VERSION,
    element: svg,
    svg,
    model,
    filterResult,
    layout,
    plan,
    collapseState: renderState.collapseState,
    viewport,
    semanticZoom,
    semanticLevel,
    renderMode,
    stats,
    timings,
    nodeElements,
    edgeElements: edgeRecords,
    waveEdgeElements: waveEdgeRecords,
    orderedIds,
    activeNodeId,
    setSelection,
    setRovingFocus,
    focusNode,
    getNodeElement: (taskId) => {
      const record = nodeElements.get(taskId);
      return record ? record.rect : null;
    },
    getActiveNodeId: () => activeNodeId,
    updateViewport,
    handleNodeKeydown,
    moveNodeFocus,
  };
}

export const renderWorkflowGraphSvg = renderWorkflowGraph;

/**
 * Integrated workflow graph render path used by the workflow view and the
 * performance harness. Returns the rendered wrapper element with measured
 * timings, node/edge/lane counts, render mode and DOM node count.
 *
 * Accepts `(doc, options)` or `(options)` where `options.document` is set.
 */
export function renderIntegratedWorkflow(docOrOptions, maybeOptions) {
  const start = nowMs();
  let doc;
  let options;
  if (
    docOrOptions &&
    typeof docOrOptions === "object" &&
    typeof docOrOptions.createElement === "function"
  ) {
    doc = docOrOptions;
    options = isPlainObject(maybeOptions) ? maybeOptions : {};
  } else if (isPlainObject(docOrOptions)) {
    options = docOrOptions;
    doc = options.document || null;
  } else {
    options = isPlainObject(maybeOptions) ? maybeOptions : {};
    doc = options.document || null;
  }
  const graph = renderWorkflowGraph(doc, options);
  const wrapper = domCore.createElement(
    "div",
    {
      className: "wf-integrated-render",
      attrs: {
        "data-role": "workflow-integrated-render",
        "data-render-mode": graph.renderMode,
        "data-node-count": String(graph.stats.nodeCount),
        "data-edge-count": String(graph.stats.edgeCount),
        "data-lane-count": String(graph.stats.laneCount),
        "data-bounded": graph.stats.bounded ? "true" : "false",
        "data-dom-nodes": String(graph.stats.domElementCount + 1),
      },
    },
    doc,
  );
  wrapper.appendChild(graph.element);
  const domElementCount = countDomElements(wrapper);
  const domNodes = countDomNodes(wrapper);
  const stats = {
    ...graph.stats,
    domElementCount,
    domNodeCount: domElementCount,
    domTotalNodes: domNodes.total,
  };
  const timings = {
    ...graph.timings,
    integratedRenderMs: nowMs() - start,
    totalMs: nowMs() - start,
  };
  const result = {
    ...graph,
    element: wrapper,
    graphElement: graph.element,
    stats,
    timings,
  };
  if (options.container && typeof options.container.appendChild === "function") {
    options.container.appendChild(wrapper);
  }
  return result;
}

export const renderWorkflowDAG = renderWorkflowGraph;
export const renderIntegratedWorkflowGraph = renderIntegratedWorkflow;

export default {
  DAG_RENDER_VERSION,
  DEFAULT_RENDER_BUDGET,
  DEFAULT_RENDER_LAYOUT_OPTIONS,
  GRAPH_LABEL_LIMITS,
  GRAPH_NODE_LABEL_CHAR_WIDTH,
  GRAPH_NODE_LABEL_FONT_SIZE,
  GRAPH_NODE_LABEL_MAX_WIDTH,
  GRAPH_NODE_LABEL_PADDING_X,
  RENDER_MODES,
  SEMANTIC_ZOOM,
  TASK_STATUS_ICONS,
  attributeText,
  buildNodeAccessibleLabel,
  buildNodeTooltip,
  buildNodeVisualLabel,
  buildRenderState,
  countDomElements,
  countDomNodes,
  estimateLabelWidthPx,
  getChildNodes,
  normalizeRenderBudget,
  renderIntegratedWorkflow,
  renderIntegratedWorkflowGraph,
  renderWorkflowDAG,
  renderWorkflowGraph,
  renderWorkflowGraphSvg,
  truncateLabel,
};
