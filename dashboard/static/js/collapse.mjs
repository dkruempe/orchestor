/**
 * Wave/group collapse state, semantic zoom and bounded large-graph helpers
 * for the Phase 3 workflow view (T-027).
 *
 * Contract coverage: FR-022 (large-graph usability), FR-021 (semantic zoom),
 * FR-018 (stable deterministic layout), US-008, NFR-003/NFR-004/NFR-005.
 *
 * Properties:
 *   - collapse/expand state is serializable and deterministic; it preserves
 *     selection/filter context across toggles and SSE refreshes;
 *   - recompute merges collapse + filter visibility into dag-layout options
 *     and keeps dag-layout bounds/positions/hidden metadata/topology signature
 *     authoritative;
 *   - semantic zoom thresholds/label simplification reuse dag-layout's
 *     SEMANTIC_ZOOM and getSemanticZoomLevel;
 *   - bounded DOM/progressive render plans cap nodes/edges/lanes/groups and
 *     estimated DOM elements while always retaining the selected task;
 *   - pure module: no DOM, timers, storage, network or mutation of inputs.
 */
import {
  DAG_LAYOUT_VERSION,
  SEMANTIC_ZOOM,
  getSemanticZoomLevel,
  layoutDag,
  normalizeCollapseState,
} from "./dag-layout.mjs";

export const COLLAPSE_VERSION = "1.0";
export const LARGE_GRAPH_TASK_THRESHOLD = 150;
export const LARGE_GRAPH_NODE_THRESHOLD = 150;

export const DEFAULT_LARGE_GRAPH_BUDGET = Object.freeze({
  maxRenderedNodes: 320,
  maxRenderedEdges: 320,
  maxRenderedLanes: 24,
  maxRenderedGroups: 8,
  maxDomElements: 1200,
  batchSize: 60,
  largeGraphThreshold: LARGE_GRAPH_TASK_THRESHOLD,
  maxLabelChars: 120,
});

export const SEMANTIC_ZOOM_THRESHOLDS = Object.freeze({
  overviewMax: SEMANTIC_ZOOM.thresholds.overviewMax,
  compactMax: SEMANTIC_ZOOM.thresholds.compactMax,
});

export const SEMANTIC_ZOOM_LEVELS = Object.freeze(
  SEMANTIC_ZOOM.levels.map((level) => Object.freeze({ ...level })),
);

export const LARGE_GRAPH_STRATEGY = Object.freeze({
  full: "full",
  progressive: "progressive",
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

function nonNegativeInteger(value, fallback = 0) {
  const numeric = finiteNumber(value, NaN);
  if (!Number.isFinite(numeric) || numeric < 0) {
    return fallback;
  }
  return Math.floor(numeric);
}

function clampPositiveInteger(value, fallback, min = 1, max = 100000) {
  const numeric = finiteNumber(value, NaN);
  if (!Number.isFinite(numeric)) {
    return fallback;
  }
  const rounded = Math.floor(numeric);
  if (rounded < min) {
    return min;
  }
  if (rounded > max) {
    return max;
  }
  return rounded;
}

function cleanIdList(values) {
  if (!Array.isArray(values)) {
    return [];
  }
  const seen = new Set();
  for (const item of values) {
    if (typeof item !== "string" && typeof item !== "number") {
      continue;
    }
    const text = String(item).trim();
    if (text) {
      seen.add(text);
    }
  }
  return Array.from(seen).sort(cmpCodePoint);
}

function normalizeStateInput(state) {
  const src = isPlainObject(state) ? state : {};
  const normalized = normalizeCollapseState({
    waveIds: Array.isArray(src.waves)
      ? src.waves
      : Array.isArray(src.collapsedWaveIds)
        ? src.collapsedWaveIds
        : Array.isArray(src.collapsedWaves)
          ? src.collapsedWaves
          : [],
    groupIds: Array.isArray(src.groups)
      ? src.groups
      : Array.isArray(src.collapsedGroupIds)
        ? src.collapsedGroupIds
        : Array.isArray(src.collapsedGroups)
          ? src.collapsedGroups
          : [],
  });
  return { waves: normalized.waves, groups: normalized.groups };
}

function extractSelectionId(selection) {
  if (typeof selection === "string" && selection) {
    return selection;
  }
  if (isPlainObject(selection)) {
    for (const field of ["taskId", "task_id", "nodeId", "id"]) {
      if (typeof selection[field] === "string" && selection[field]) {
        return selection[field];
      }
    }
  }
  return null;
}

function safeControlId(prefix, id) {
  const safe = String(id || "").replace(/[^A-Za-z0-9_-]/g, "_");
  return `${prefix}-${safe || "item"}`;
}

function normalizeBudgetOptions(raw) {
  const src = isPlainObject(raw) ? raw : {};
  const base = DEFAULT_LARGE_GRAPH_BUDGET;
  return {
    maxRenderedNodes: clampPositiveInteger(src.maxRenderedNodes, base.maxRenderedNodes, 1, 100000),
    maxRenderedEdges: clampPositiveInteger(src.maxRenderedEdges, base.maxRenderedEdges, 0, 200000),
    maxRenderedLanes: clampPositiveInteger(src.maxRenderedLanes, base.maxRenderedLanes, 1, 10000),
    maxRenderedGroups: clampPositiveInteger(src.maxRenderedGroups, base.maxRenderedGroups, 0, 10000),
    maxDomElements: clampPositiveInteger(src.maxDomElements, base.maxDomElements, 1, 1000000),
    batchSize: clampPositiveInteger(src.batchSize, base.batchSize, 1, 10000),
    largeGraphThreshold: clampPositiveInteger(
      src.largeGraphThreshold,
      base.largeGraphThreshold,
      1,
      100000,
    ),
    maxLabelChars: clampPositiveInteger(src.maxLabelChars, base.maxLabelChars, 8, 1000),
  };
}

function normalizedLayoutLike(raw) {
  if (!isPlainObject(raw)) {
    return null;
  }
  if (raw.layout && isPlainObject(raw.layout)) {
    return raw.layout;
  }
  if (Array.isArray(raw.nodes) || Array.isArray(raw.edges) || Array.isArray(raw.lanes)) {
    return raw;
  }
  if (Array.isArray(raw.lanes) || Array.isArray(raw.waveOrder)) {
    return raw;
  }
  return raw;
}

function layoutModelShape(layout) {
  const src = isPlainObject(layout) ? layout : {};
  const nodes = Array.isArray(src.nodes) ? src.nodes : [];
  const edges = Array.isArray(src.edges) ? src.edges : [];
  const lanes = Array.isArray(src.lanes) ? src.lanes : [];
  const groups = Array.isArray(src.groups) ? src.groups : [];
  const hiddenNodes = Array.isArray(src.hiddenNodeIds)
    ? src.hiddenNodeIds
    : Array.isArray(src.hiddenNodes)
      ? src.hiddenNodes.map((item) => (isPlainObject(item) ? item.id : item)).filter(Boolean)
      : [];
  return { nodes, edges, lanes, groups, hiddenNodes };
}

// --------------------------------------------------------------------------- collapse state

export function createCollapseState(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const combined = {
    waves: [
      ...(Array.isArray(opts.waves) ? opts.waves : []),
      ...(Array.isArray(opts.collapsedWaveIds) ? opts.collapsedWaveIds : []),
      ...(Array.isArray(opts.collapsedWaves) ? opts.collapsedWaves : []),
    ],
    groups: [
      ...(Array.isArray(opts.groups) ? opts.groups : []),
      ...(Array.isArray(opts.collapsedGroupIds) ? opts.collapsedGroupIds : []),
      ...(Array.isArray(opts.collapsedGroups) ? opts.collapsedGroups : []),
    ],
  };
  if (opts.collapsed !== undefined) {
    const nested = normalizeCollapseState(
      isPlainObject(opts.collapsed) || Array.isArray(opts.collapsed) ? opts.collapsed : null,
    );
    combined.waves.push(...nested.waves);
    combined.groups.push(...nested.groups);
  }
  const normalized = normalizeCollapseState(combined);
  const budget = normalizeBudgetOptions(opts.budget);
  return {
    version: COLLAPSE_VERSION,
    waves: normalized.waves.slice(),
    groups: normalized.groups.slice(),
    collapsedWaveIds: normalized.waves.slice(),
    collapsedGroupIds: normalized.groups.slice(),
    waveGroups: Array.isArray(opts.waveGroups) ? opts.waveGroups : [],
    selection: opts.selection === undefined ? null : opts.selection,
    filters: opts.filters === undefined ? null : opts.filters,
    revision: typeof opts.revision === "string" ? opts.revision : null,
    budget,
    lastAction: typeof opts.lastAction === "string" ? opts.lastAction : null,
  };
}

export const createWaveCollapseState = createCollapseState;

export function collapseStateFromLayout(layout, options = {}) {
  const src = isPlainObject(layout) ? layout : {};
  const collapsed = isPlainObject(src.collapsed) ? src.collapsed : {};
  return createCollapseState({
    ...(isPlainObject(options) ? options : {}),
    waves: Array.isArray(collapsed.waves) ? collapsed.waves : [],
    groups: Array.isArray(collapsed.groups) ? collapsed.groups : [],
  });
}

function commitCollapse(prev, patch = {}) {
  const base = isPlainObject(prev) ? prev : createCollapseState();
  const next = isPlainObject(patch) ? patch : {};
  const waves = next.waves !== undefined
    ? cleanIdList(next.waves)
    : cleanIdList(base.waves);
  const groups = next.groups !== undefined
    ? cleanIdList(next.groups)
    : cleanIdList(base.groups);
  return {
    version: COLLAPSE_VERSION,
    waves,
    groups,
    collapsedWaveIds: waves.slice(),
    collapsedGroupIds: groups.slice(),
    waveGroups: next.waveGroups !== undefined
      ? next.waveGroups
      : Array.isArray(base.waveGroups)
        ? base.waveGroups
        : [],
    selection: next.selection !== undefined ? next.selection : base.selection,
    filters: next.filters !== undefined ? next.filters : base.filters,
    revision: next.revision !== undefined
      ? typeof next.revision === "string"
        ? next.revision
        : null
      : base.revision,
    budget: next.budget !== undefined ? normalizeBudgetOptions(next.budget) : normalizeBudgetOptions(base.budget),
    lastAction: typeof next.action === "string" ? next.action : base.lastAction,
  };
}

export function isWaveCollapsed(state, waveId) {
  if (typeof waveId !== "string" || !waveId) {
    return false;
  }
  const normalized = normalizeStateInput(state);
  return normalized.waves.includes(waveId);
}

export function isGroupCollapsed(state, groupId) {
  if (typeof groupId !== "string" || !groupId) {
    return false;
  }
  const normalized = normalizeStateInput(state);
  return normalized.groups.includes(groupId);
}

export function setWaveCollapsed(state, waveId, collapsed) {
  if (typeof waveId !== "string" || !waveId.trim()) {
    return isPlainObject(state) ? state : createCollapseState();
  }
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  const current = normalizeStateInput(prev);
  const id = waveId.trim();
  const set = new Set(current.waves);
  if (collapsed) {
    if (set.has(id)) {
      return prev;
    }
    set.add(id);
  } else {
    if (!set.has(id)) {
      return prev;
    }
    set.delete(id);
  }
  return commitCollapse(prev, {
    waves: Array.from(set),
    action: collapsed ? "collapse-wave" : "expand-wave",
  });
}

export const collapseWave = (state, waveId) => setWaveCollapsed(state, waveId, true);
export const expandWave = (state, waveId) => setWaveCollapsed(state, waveId, false);

export function toggleWaveCollapse(state, waveId) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  return setWaveCollapsed(prev, waveId, !isWaveCollapsed(prev, waveId));
}

export const toggleWave = toggleWaveCollapse;
export const toggleWaveCollapsed = toggleWaveCollapse;

export function setGroupCollapsed(state, groupId, collapsed) {
  if (typeof groupId !== "string" || !groupId.trim()) {
    return isPlainObject(state) ? state : createCollapseState();
  }
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  const current = normalizeStateInput(prev);
  const id = groupId.trim();
  const set = new Set(current.groups);
  if (collapsed) {
    if (set.has(id)) {
      return prev;
    }
    set.add(id);
  } else {
    if (!set.has(id)) {
      return prev;
    }
    set.delete(id);
  }
  return commitCollapse(prev, {
    groups: Array.from(set),
    action: collapsed ? "collapse-group" : "expand-group",
  });
}

export const collapseGroup = (state, groupId) => setGroupCollapsed(state, groupId, true);
export const expandGroup = (state, groupId) => setGroupCollapsed(state, groupId, false);

export function toggleGroupCollapse(state, groupId) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  return setGroupCollapsed(prev, groupId, !isGroupCollapsed(prev, groupId));
}

export const toggleGroup = toggleGroupCollapse;

export function collapseAllWaves(state, waveIds = null) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  const ids = Array.isArray(waveIds)
    ? cleanIdList(waveIds)
    : Array.isArray(prev.waveIds)
      ? cleanIdList(prev.waveIds)
      : [];
  if (ids.length === 0) {
    return prev;
  }
  return commitCollapse(prev, { waves: ids, action: "collapse-all-waves" });
}

export function expandAllWaves(state) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  if (normalizeStateInput(prev).waves.length === 0) {
    return prev;
  }
  return commitCollapse(prev, { waves: [], action: "expand-all-waves" });
}

export function collapseAllGroups(state, groupIds = null) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  const ids = Array.isArray(groupIds)
    ? cleanIdList(groupIds)
    : Array.isArray(prev.groupIds)
      ? cleanIdList(prev.groupIds)
      : [];
  if (ids.length === 0) {
    return prev;
  }
  return commitCollapse(prev, { groups: ids, action: "collapse-all-groups" });
}

export function expandAllGroups(state) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  if (normalizeStateInput(prev).groups.length === 0) {
    return prev;
  }
  return commitCollapse(prev, { groups: [], action: "expand-all-groups" });
}

export function updateCollapseContext(state, context = {}) {
  const prev = isPlainObject(state) ? state : createCollapseState(state);
  const ctx = isPlainObject(context) ? context : {};
  const patch = { action: "context" };
  let changed = false;
  for (const field of ["selection", "filters", "revision", "waveGroups", "budget"]) {
    if (ctx[field] !== undefined) {
      patch[field] = ctx[field];
      changed = true;
    }
  }
  if (!changed) {
    return prev;
  }
  return commitCollapse(prev, patch);
}

export function selectionVisibility(layout, selectionOrId) {
  const layoutLike = normalizedLayoutLike(layout);
  const taskId = extractSelectionId(selectionOrId);
  if (!layoutLike || !taskId) {
    return { taskId: taskId || null, hidden: false, reason: null };
  }
  const shape = layoutModelShape(layoutLike);
  const hiddenNodeSet = new Set(shape.hiddenNodes);
  if (hiddenNodeSet.has(taskId)) {
    const hiddenEntry = Array.isArray(layoutLike.hiddenNodes)
      ? layoutLike.hiddenNodes.find((item) => isPlainObject(item) && item.id === taskId)
      : null;
    return {
      taskId,
      hidden: true,
      reason: hiddenEntry && typeof hiddenEntry.reason === "string" ? hiddenEntry.reason : "collapsed",
    };
  }
  const visibleNodeIds = new Set(
    shape.nodes
      .filter((node) => isPlainObject(node) && typeof node.id === "string")
      .map((node) => node.id),
  );
  if (visibleNodeIds.has(taskId)) {
    return { taskId, hidden: false, reason: null };
  }
  return { taskId, hidden: false, reason: null };
}

export function preserveCollapseAcrossRefresh(previousState, nextModelOrLayout, options = {}) {
  const prev = isPlainObject(previousState)
    ? previousState
    : createCollapseState(previousState);
  const opts = isPlainObject(options) ? options : {};
  const previousWaves = normalizeStateInput(prev).waves;
  const previousGroups = normalizeStateInput(prev).groups;
  const layoutLike = normalizedLayoutLike(nextModelOrLayout);
  let existingWaveIds = null;
  let existingGroupIds = null;
  if (layoutLike) {
    if (Array.isArray(layoutLike.lanes)) {
      existingWaveIds = new Set(
        layoutLike.lanes
          .map((lane) => (isPlainObject(lane) ? lane.waveId || lane.id : null))
          .filter((id) => typeof id === "string" && id),
      );
    } else if (Array.isArray(layoutLike.waveOrder)) {
      existingWaveIds = new Set(layoutLike.waveOrder.filter((id) => typeof id === "string"));
    } else if (Array.isArray(layoutLike.waves)) {
      existingWaveIds = new Set(
        layoutLike.waves
          .map((wave) => (isPlainObject(wave) ? wave.id : wave))
          .filter((id) => typeof id === "string"),
      );
    }
    if (Array.isArray(layoutLike.groups)) {
      existingGroupIds = new Set(
        layoutLike.groups
          .map((group) => (isPlainObject(group) ? group.id : null))
          .filter((id) => typeof id === "string" && id),
      );
    } else if (Array.isArray(layoutLike.waveGroups)) {
      existingGroupIds = new Set(
        layoutLike.waveGroups
          .map((group) => (isPlainObject(group) ? group.id : null))
          .filter((id) => typeof id === "string" && id),
      );
    }
  }
  if (Array.isArray(opts.waveIds)) {
    existingWaveIds = new Set(cleanIdList(opts.waveIds));
  }
  if (Array.isArray(opts.groupIds)) {
    existingGroupIds = new Set(cleanIdList(opts.groupIds));
  }
  const prune = opts.pruneMissing !== false;
  const waves = prune && existingWaveIds
    ? previousWaves.filter((id) => existingWaveIds.has(id))
    : previousWaves.slice();
  const groups = prune && existingGroupIds
    ? previousGroups.filter((id) => existingGroupIds.has(id))
    : previousGroups.slice();
  const selection = opts.selection !== undefined ? opts.selection : prev.selection;
  const filters = opts.filters !== undefined ? opts.filters : prev.filters;
  const revision = opts.revision !== undefined
    ? typeof opts.revision === "string"
      ? opts.revision
      : null
    : prev.revision;
  const visibility = layoutLike
    ? selectionVisibility(layoutLike, selection)
    : { taskId: extractSelectionId(selection), hidden: false, reason: null };
  const next = commitCollapse(prev, {
    waves,
    groups,
    selection,
    filters,
    revision,
    action: "refresh",
  });
  return {
    ...next,
    selectionHiddenByCollapse: visibility.hidden,
    selectionHiddenReason: visibility.reason,
    removedWaves: previousWaves.filter((id) => !waves.includes(id)),
    removedGroups: previousGroups.filter((id) => !groups.includes(id)),
    selectionPreserved: true,
    filtersPreserved: true,
    collapsedPreserved: true,
  };
}

export const preserveCollapseState = preserveCollapseAcrossRefresh;
export const preserveSelectionAndFilters = preserveCollapseAcrossRefresh;

// --------------------------------------------------------------------------- layout recompute

export function applyCollapseStateToLayoutOptions(state, options = {}) {
  const normalized = normalizeStateInput(state);
  const opts = isPlainObject(options) ? options : {};
  const merged = {
    ...opts,
    collapsedWaveIds: normalized.waves.slice(),
    collapsedGroupIds: normalized.groups.slice(),
    collapsed: {
      waves: normalized.waves.slice(),
      groups: normalized.groups.slice(),
    },
  };
  if (Array.isArray(opts.visibleNodeIds)) {
    merged.visibleNodeIds = opts.visibleNodeIds.slice();
  } else if (Array.isArray(opts.filteredNodeIds)) {
    merged.filteredNodeIds = opts.filteredNodeIds.slice();
  } else if (isPlainObject(opts.filterResult) && Array.isArray(opts.filterResult.nodeIds)) {
    merged.visibleNodeIds = opts.filterResult.nodeIds.slice();
  }
  if (!Array.isArray(merged.waveGroups) && Array.isArray(state && state.waveGroups)) {
    merged.waveGroups = state.waveGroups;
  }
  return merged;
}

export function recomputeCollapseLayout(model, state, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const collapse = isPlainObject(state) ? state : createCollapseState(state);
  const layoutOptions = applyCollapseStateToLayoutOptions(collapse, opts.layoutOptions || opts);
  const layout = layoutDag(model, layoutOptions);
  const visibility = selectionVisibility(layout, collapse.selection);
  const filters = opts.filters !== undefined ? opts.filters : collapse.filters;
  return {
    layout,
    state: commitCollapse(collapse, {
      waves: normalizeStateInput(collapse).waves,
      groups: normalizeStateInput(collapse).groups,
      selection: collapse.selection,
      filters,
      action: "recompute",
    }),
    collapse: collapse,
    selection: collapse.selection,
    filters,
    selectionPreserved: true,
    filtersPreserved: true,
    selectionHiddenByCollapse: visibility.hidden,
    selectionHiddenReason: visibility.reason,
    hiddenNodeIds: Array.isArray(layout.hiddenNodeIds) ? layout.hiddenNodeIds.slice() : [],
    hiddenEdges: Array.isArray(layout.hiddenEdges) ? layout.hiddenEdges.slice() : [],
    topologySignature: layout.topologySignature,
    semanticZoom: layout.semanticZoom,
    bounds: layout.bounds,
    deterministic: true,
  };
}

export const layoutWithCollapse = recomputeCollapseLayout;
export const recomputeCollapse = recomputeCollapseLayout;

// --------------------------------------------------------------------------- semantic zoom

export function getSemanticZoomMode(zoom) {
  const level = getSemanticZoomLevel(zoom);
  return {
    zoom: level.zoom,
    level: level.level,
    labelMode: level.labelMode,
    showTitle: level.showTitle,
    showStatus: level.showStatus,
    showFreshness: level.showFreshness,
    showAgent: level.showAgent,
    showGate: level.showGate,
    showEdges: level.showEdges,
    thresholds: { ...SEMANTIC_ZOOM_THRESHOLDS },
    minZoom: level.minZoom,
    maxZoom: level.maxZoom,
  };
}

export function getSemanticZoomThresholds() {
  return { ...SEMANTIC_ZOOM_THRESHOLDS };
}

export function simplifyNodeLabel(node, zoom = 1, options = {}) {
  const src = isPlainObject(node) ? node : {};
  const opts = isPlainObject(options) ? options : {};
  const mode = getSemanticZoomMode(zoom);
  const maxChars = Math.max(
    8,
    Math.floor(finiteNumber(opts.maxLabelChars, DEFAULT_LARGE_GRAPH_BUDGET.maxLabelChars)),
  );
  const id = typeof src.id === "string" && src.id ? src.id : "unknown";
  const variants = isPlainObject(src.labelVariants) ? src.labelVariants : null;
  let label;
  if (variants) {
    const variant =
      mode.level === "overview"
        ? variants.overview
        : mode.level === "compact"
          ? variants.compact
          : variants.detail;
    if (variant && typeof variant.text === "string" && variant.text) {
      label = variant.text;
    }
  }
  if (!label) {
    const statusLabel =
      typeof src.statusLabel === "string" && src.statusLabel
        ? src.statusLabel
        : typeof src.status === "string" && src.status
          ? src.status
          : "UNKNOWN";
    const freshness =
      typeof src.freshnessState === "string"
        ? src.freshnessState
        : isPlainObject(src.freshness) && typeof src.freshness.state === "string"
          ? src.freshness.state
          : typeof src.freshness === "string"
            ? src.freshness
            : "UNKNOWN";
    const gate =
      typeof src.gateLabel === "string" && src.gateLabel
        ? src.gateLabel
        : typeof src.gateStatus === "string"
          ? src.gateStatus
          : "PENDING";
    const title = typeof src.title === "string" ? src.title : "";
    if (mode.level === "overview") {
      label = id;
    } else if (mode.level === "compact") {
      label = `${id} · ${statusLabel} · ${freshness}`;
    } else {
      label = title ? `${id} — ${title} · ${statusLabel} · ${freshness} · ${gate}` : `${id} · ${statusLabel} · ${freshness} · ${gate}`;
    }
  }
  if (label.length > maxChars) {
    label = `${label.slice(0, Math.max(0, maxChars - 3))}...`;
  }
  return {
    id,
    label,
    level: mode.level,
    labelMode: mode.labelMode,
    maxChars,
    showTitle: mode.showTitle,
    showEdges: mode.showEdges,
  };
}

export function simplifyNodeLabels(nodes, zoom = 1, options = {}) {
  if (!Array.isArray(nodes)) {
    return [];
  }
  return nodes.map((node) => simplifyNodeLabel(node, zoom, options));
}

export const getSimplifiedLabel = simplifyNodeLabel;

// --------------------------------------------------------------------------- budget + progressive

export function estimateDomElements(layout) {
  const layoutLike = normalizedLayoutLike(layout);
  const shape = layoutModelShape(layoutLike);
  // Each node: shape + label; each edge: path; each lane/group: block + header.
  // Two static controls/legend placeholders are counted for a safe ceiling.
  return shape.nodes.length * 2 + shape.edges.length + shape.lanes.length * 2 + shape.groups.length * 2 + 2;
}

export function computeLargeGraphBudget(layoutOrModel, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const budget = normalizeBudgetOptions(opts.budget || opts);
  const layoutLike = normalizedLayoutLike(layoutOrModel);
  const shape = layoutModelShape(layoutLike);
  const counts = isPlainObject(layoutLike && layoutLike.counts) ? layoutLike.counts : {};
  const totalTasks = nonNegativeInteger(
    counts.nodes !== undefined
      ? counts.nodes
      : counts.tasks !== undefined
        ? counts.tasks
        : shape.nodes.length,
    shape.nodes.length,
  );
  const nodeCount = shape.nodes.length;
  const edgeCount = shape.edges.length;
  const laneCount = shape.lanes.length || nonNegativeInteger(counts.lanes, 0);
  const groupCount = shape.groups.length || nonNegativeInteger(counts.groups, 0);
  const estimated = estimateDomElements(layoutLike);
  const overBy = {
    nodes: Math.max(0, nodeCount - budget.maxRenderedNodes),
    edges: Math.max(0, edgeCount - budget.maxRenderedEdges),
    lanes: Math.max(0, laneCount - budget.maxRenderedLanes),
    groups: Math.max(0, groupCount - budget.maxRenderedGroups),
    domElements: Math.max(0, estimated - budget.maxDomElements),
  };
  const withinBudget =
    overBy.nodes === 0 &&
    overBy.edges === 0 &&
    overBy.lanes === 0 &&
    overBy.groups === 0 &&
    overBy.domElements === 0;
  const largeGraph =
    totalTasks >= budget.largeGraphThreshold || nodeCount >= LARGE_GRAPH_NODE_THRESHOLD;
  return {
    version: COLLAPSE_VERSION,
    layoutVersion: typeof layoutLike?.version === "string" ? layoutLike.version : DAG_LAYOUT_VERSION,
    budget,
    limits: { ...budget },
    total: {
      tasks: totalTasks,
      nodes: nodeCount,
      edges: edgeCount,
      lanes: laneCount,
      groups: groupCount,
      estimatedDomElements: estimated,
    },
    overBy,
    withinBudget,
    bounded: withinBudget,
    needsProgressive: !withinBudget,
    largeGraph,
    threshold: budget.largeGraphThreshold,
    strategy: withinBudget ? LARGE_GRAPH_STRATEGY.full : LARGE_GRAPH_STRATEGY.progressive,
    batchSize: budget.batchSize,
  };
}

export const buildLargeGraphBudget = computeLargeGraphBudget;

function collectPriorityIds(options, extra = []) {
  const opts = isPlainObject(options) ? options : {};
  const ids = [];
  const seen = new Set();
  const add = (value) => {
    if (typeof value === "string" && value && !seen.has(value)) {
      seen.add(value);
      ids.push(value);
    }
  };
  add(extractSelectionId(opts.selection));
  if (typeof opts.selectedTaskId === "string") {
    add(opts.selectedTaskId);
  }
  add(extractSelectionId(opts.state && opts.state.selection));
  if (Array.isArray(opts.priorityIds)) {
    for (const id of opts.priorityIds) {
      add(id);
    }
  }
  for (const id of extra) {
    add(id);
  }
  return ids;
}

export function planProgressiveRender(layoutOrModel, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const layoutLike = normalizedLayoutLike(layoutOrModel) || {};
  const shape = layoutModelShape(layoutLike);
  const budget = normalizeBudgetOptions(opts.budget || opts);
  const totalNodes = shape.nodes.length;
  const nodeById = new Map();
  const nodeIndex = new Map();
  shape.nodes.forEach((node, index) => {
    if (isPlainObject(node) && typeof node.id === "string" && !nodeById.has(node.id)) {
      nodeById.set(node.id, node);
      nodeIndex.set(node.id, index);
    }
  });
  const budgetMeta = computeLargeGraphBudget(layoutLike, { budget });
  const selection = opts.selection !== undefined
    ? opts.selection
    : opts.state && isPlainObject(opts.state)
      ? opts.state.selection
      : null;
  const filters = opts.filters !== undefined
    ? opts.filters
    : opts.state && isPlainObject(opts.state)
      ? opts.state.filters
      : null;
  const selectionId = extractSelectionId(selection) || (typeof opts.selectedTaskId === "string" ? opts.selectedTaskId : null);
  const priorityIds = collectPriorityIds(
    { ...opts, selection, selectedTaskId: selectionId },
    selectionId ? [selectionId] : [],
  ).filter((id) => nodeById.has(id));
  const prioritySet = new Set(priorityIds);
  const nonPriorityNodes = shape.nodes.filter(
    (node) => isPlainObject(node) && typeof node.id === "string" && !prioritySet.has(node.id),
  );
  const limit = budget.maxRenderedNodes;
  const offset = Math.max(0, Math.floor(finiteNumber(opts.offset, 0)));
  // Priority nodes are always retained, but when non-priority nodes remain we
  // reserve at least one slot for the advancing page window (when the budget
  // allows it). This guarantees a page either advances nextOffset strictly or
  // reports hasMore=false — never a non-advancing nextOffset with hasMore=true.
  const reserveWindowSlot = nonPriorityNodes.length > 0 && limit > 1 ? 1 : 0;
  const maxPrioritySlots = Math.max(0, limit - reserveWindowSlot);
  const prioritySlots = Math.min(priorityIds.length, maxPrioritySlots);
  const retainedPriorityIds = priorityIds.slice(0, prioritySlots);
  const windowSize = Math.max(0, limit - retainedPriorityIds.length);
  const windowNodes =
    windowSize > 0 ? nonPriorityNodes.slice(offset, offset + windowSize) : [];
  const includedIdSet = new Set([
    ...retainedPriorityIds,
    ...windowNodes
      .map((node) => (isPlainObject(node) ? node.id : null))
      .filter(Boolean),
  ]);
  const nextOffset = offset + windowNodes.length;
  const hasMoreNodes =
    windowNodes.length > 0 &&
    nextOffset > offset &&
    nextOffset < nonPriorityNodes.length;
  const includedNodes = shape.nodes.filter(
    (node) => isPlainObject(node) && includedIdSet.has(node.id),
  );

  const visibleEdges = shape.edges.filter(
    (edge) =>
      isPlainObject(edge) &&
      includedIdSet.has(edge.source) &&
      includedIdSet.has(edge.target),
  );
  const selectionEdgePriority = selectionId
    ? visibleEdges.filter((edge) => edge.source === selectionId || edge.target === selectionId)
    : [];
  const selectionEdgeSet = new Set(selectionEdgePriority);
  const otherEdges = visibleEdges.filter((edge) => !selectionEdgeSet.has(edge));
  const orderedEdgeCandidates = [...selectionEdgePriority, ...otherEdges];
  const retainedEdgeSet = new Set(orderedEdgeCandidates.slice(0, budget.maxRenderedEdges));
  const includedEdges = shape.edges.filter(
    (edge) =>
      retainedEdgeSet.has(edge) &&
      includedIdSet.has(edge.source) &&
      includedIdSet.has(edge.target),
  );

  const includedLaneIds = new Set();
  for (const node of includedNodes) {
    const laneId = isPlainObject(node) ? node.wave || node.laneId : null;
    if (typeof laneId === "string" && laneId) {
      includedLaneIds.add(laneId);
    }
  }
  const priorityLanes = shape.lanes.filter(
    (lane) => isPlainObject(lane) && includedLaneIds.has(lane.waveId || lane.id),
  );
  const priorityLaneSet = new Set(priorityLanes);
  const otherLanes = shape.lanes.filter((lane) => !priorityLaneSet.has(lane));
  const retainedLaneSet = new Set([...priorityLanes, ...otherLanes].slice(0, budget.maxRenderedLanes));
  const includedLanes = shape.lanes.filter((lane) => retainedLaneSet.has(lane));

  const includedGroups = shape.groups.slice(0, budget.maxRenderedGroups);

  const renderedNodeIds = includedNodes.map((node) => node.id);
  const renderedEdgeIds = includedEdges.map((edge) => edge.id || `${edge.source}->${edge.target}`);
  const selectionIncluded = selectionId ? renderedNodeIds.includes(selectionId) : false;
  const omitted = {
    nodes: Math.max(0, totalNodes - includedNodes.length),
    edges: Math.max(0, shape.edges.length - includedEdges.length),
    lanes: Math.max(0, shape.lanes.length - includedLanes.length),
    groups: Math.max(0, shape.groups.length - includedGroups.length),
  };
  const progressive = {
    offset,
    limit,
    batchSize: budget.batchSize,
    hasMore: hasMoreNodes,
    nextOffset: hasMoreNodes ? nextOffset : null,
    totalNodes,
    renderedNodes: includedNodes.length,
    priorityIds: retainedPriorityIds,
    priorityOnly: priorityIds.length >= limit && windowNodes.length === 0,
    windowSize: windowNodes.length,
    selectionId,
    selectionIncluded,
    pageIndex: Math.floor(offset / Math.max(1, budget.batchSize)),
  };
  return {
    version: COLLAPSE_VERSION,
    nodes: includedNodes,
    edges: includedEdges,
    lanes: includedLanes,
    groups: includedGroups,
    nodeIds: renderedNodeIds,
    edgeIds: renderedEdgeIds,
    counts: {
      nodes: includedNodes.length,
      edges: includedEdges.length,
      lanes: includedLanes.length,
      groups: includedGroups.length,
      omittedNodes: omitted.nodes,
      omittedEdges: omitted.edges,
      omittedLanes: omitted.lanes,
      omittedGroups: omitted.groups,
    },
    omitted,
    budget: budgetMeta,
    progressive,
    selection,
    filters,
    selectedTaskId: selectionId,
    selectionIncluded,
    selectionPreserved: true,
    filtersPreserved: true,
    withinBudget: omitted.nodes === 0 && omitted.edges === 0 && omitted.lanes === 0 && omitted.groups === 0,
    bounded:
      includedNodes.length <= budget.maxRenderedNodes &&
      includedEdges.length <= budget.maxRenderedEdges &&
      includedLanes.length <= budget.maxRenderedLanes &&
      includedGroups.length <= budget.maxRenderedGroups,
    deterministic: true,
  };
}

export const buildProgressiveRenderPlan = planProgressiveRender;
export const buildBoundedGraphPlan = planProgressiveRender;
export const computeLargeGraphPlan = planProgressiveRender;

// --------------------------------------------------------------------------- accessible collapse controls

export function getWaveCollapseControl(wave, state, options = {}) {
  const src = isPlainObject(wave) ? wave : {};
  const waveId =
    typeof src.waveId === "string"
      ? src.waveId
      : typeof src.id === "string"
        ? src.id
        : "";
  const collapsed = isWaveCollapsed(state, waveId);
  const taskCount = nonNegativeInteger(
    src.taskCount !== undefined ? src.taskCount : src.allNodeIds?.length,
    nonNegativeInteger(src.taskIds?.length, 0),
  );
  const visibleTaskCount = collapsed
    ? 0
    : nonNegativeInteger(
        src.visibleTaskCount !== undefined ? src.visibleTaskCount : src.nodeIds?.length,
        taskCount,
      );
  const label = collapsed ? `Expand wave ${waveId}` : `Collapse wave ${waveId}`;
  return {
    waveId,
    collapsed,
    expanded: !collapsed,
    taskCount,
    visibleTaskCount,
    hiddenCount: Math.max(0, taskCount - visibleTaskCount),
    label,
    ariaLabel: `${label} (${taskCount} task${taskCount === 1 ? "" : "s"})`,
    ariaExpanded: collapsed ? "false" : "true",
    ariaControls: safeControlId("dag-lane", waveId),
    dataWaveId: waveId,
    disabled: false,
    action: collapsed ? "expand-wave" : "collapse-wave",
    keyShortcuts: "Enter Space",
  };
}

export function getGroupCollapseControl(group, state) {
  const src = isPlainObject(group) ? group : {};
  const groupId = typeof src.id === "string" ? src.id : "";
  const collapsed = isGroupCollapsed(state, groupId);
  const waveIds = Array.isArray(src.waveIds) ? src.waveIds.slice() : [];
  const taskCount = nonNegativeInteger(src.taskCount, 0);
  const label = collapsed ? `Expand group ${src.label || groupId}` : `Collapse group ${src.label || groupId}`;
  return {
    groupId,
    collapsed,
    expanded: !collapsed,
    waveIds,
    taskCount,
    label,
    ariaLabel: `${label} (${waveIds.length} wave${waveIds.length === 1 ? "" : "s"})`,
    ariaExpanded: collapsed ? "false" : "true",
    ariaControls: safeControlId("dag-group", groupId),
    dataGroupId: groupId,
    disabled: false,
    action: collapsed ? "expand-group" : "collapse-group",
    keyShortcuts: "Enter Space",
  };
}

export function getWaveToggleControls(layout, state) {
  const layoutLike = normalizedLayoutLike(layout);
  const shape = layoutModelShape(layoutLike);
  return shape.lanes.map((lane) => getWaveCollapseControl(lane, state));
}

export const getCollapseControls = getWaveToggleControls;

export function getGroupToggleControls(layout, state) {
  const layoutLike = normalizedLayoutLike(layout);
  const shape = layoutModelShape(layoutLike);
  return shape.groups.map((group) => getGroupCollapseControl(group, state));
}

export function getCollapseSummary(layout, state) {
  const layoutLike = normalizedLayoutLike(layout);
  const shape = layoutModelShape(layoutLike);
  const normalized = normalizeStateInput(state);
  const visibleNodes = shape.nodes.length;
  const hiddenNodes = shape.hiddenNodes.length;
  return {
    collapsedWaves: normalized.waves.slice(),
    collapsedGroups: normalized.groups.slice(),
    collapsedWaveCount: normalized.waves.length,
    collapsedGroupCount: normalized.groups.length,
    visibleNodes,
    hiddenNodes,
    totalNodes: visibleNodes + hiddenNodes,
    visibleLanes: shape.lanes.length,
    hiddenEdges: Array.isArray(layoutLike && layoutLike.hiddenEdges)
      ? layoutLike.hiddenEdges.length
      : 0,
  };
}

export default {
  COLLAPSE_VERSION,
  DEFAULT_LARGE_GRAPH_BUDGET,
  LARGE_GRAPH_NODE_THRESHOLD,
  LARGE_GRAPH_STRATEGY,
  LARGE_GRAPH_TASK_THRESHOLD,
  SEMANTIC_ZOOM_LEVELS,
  SEMANTIC_ZOOM_THRESHOLDS,
  applyCollapseStateToLayoutOptions,
  buildBoundedGraphPlan,
  buildLargeGraphBudget,
  buildProgressiveRenderPlan,
  collapseAllGroups,
  collapseAllWaves,
  collapseGroup,
  collapseStateFromLayout,
  collapseWave,
  computeLargeGraphBudget,
  computeLargeGraphPlan,
  createCollapseState,
  createWaveCollapseState,
  estimateDomElements,
  expandAllGroups,
  expandAllWaves,
  expandGroup,
  expandWave,
  getCollapseControls,
  getCollapseSummary,
  getGroupCollapseControl,
  getGroupToggleControls,
  getSemanticZoomMode,
  getSemanticZoomThresholds,
  getSimplifiedLabel,
  getWaveCollapseControl,
  getWaveToggleControls,
  isGroupCollapsed,
  isWaveCollapsed,
  layoutWithCollapse,
  planProgressiveRender,
  preserveCollapseAcrossRefresh,
  preserveCollapseState,
  preserveSelectionAndFilters,
  recomputeCollapse,
  recomputeCollapseLayout,
  selectionVisibility,
  setGroupCollapsed,
  setWaveCollapsed,
  simplifyNodeLabel,
  simplifyNodeLabels,
  toggleGroup,
  toggleGroupCollapse,
  toggleWave,
  toggleWaveCollapse,
  toggleWaveCollapsed,
  updateCollapseContext,
};
