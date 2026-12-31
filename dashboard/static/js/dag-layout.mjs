/**
 * Deterministic iterative wave-lane layout for the Phase 3 workflow DAG.
 *
 * - waves become ordered lanes/groups; task nodes are placed per wave in
 *   deterministic topological order (ties broken by task id);
 * - graph traversal is iterative O(V + E) using Kahn's algorithm with sorted
 *   adjacency and a sorted initial queue (no recursion); deterministic
 *   ordering adds local sorts; cycles fall back to deterministic id order;
 * - positions depend only on topology and layout options, not on status or
 *   freshness, so unchanged topology keeps positions stable across refreshes;
 * - collapse/expand and filter visibility produce deterministic recomputed
 *   layouts with explicit hidden-node/edge metadata;
 * - SVG-ready output: node rects/positions, lane/group rects, edge path `d`
 *   strings, bounds, semantic zoom/label variants and serialization legend
 *   metadata (waves are dependency groups, never proof of parallel execution).
 */
import { SERIALIZATION_LEGEND } from "./dag-model.mjs";
import { escapeHtml } from "./format.mjs";

export const DAG_LAYOUT_VERSION = "1.0";
export const DAG_LAYOUT_BUDGET_MS = 150;
export const DEFAULT_LAYOUT_OPTIONS = Object.freeze({
  margin: 40,
  laneGap: 24,
  laneHeaderHeight: 44,
  lanePadding: 16,
  nodeWidth: 176,
  nodeHeight: 64,
  nodeGapX: 24,
  nodeGapY: 20,
  nodesPerRow: 16,
  minLaneWidth: 640,
  minCanvasWidth: 720,
  minCanvasHeight: 240,
  collapsedHeight: 88,
  collapsedPlaceholderHeight: 44,
  groupHeaderHeight: 32,
  groupGap: 20,
  rightGutter: 56,
  zoom: 1,
});

export const SEMANTIC_ZOOM = Object.freeze({
  minZoom: 0.25,
  maxZoom: 3,
  defaultZoom: 1,
  thresholds: Object.freeze({ overviewMax: 0.5, compactMax: 0.85 }),
  levels: Object.freeze([
    Object.freeze({
      level: "overview",
      labelMode: "id-only",
      maxZoom: 0.5,
      showTitle: false,
      showStatus: false,
      showFreshness: false,
      showAgent: false,
      showGate: false,
      showEdges: true,
    }),
    Object.freeze({
      level: "compact",
      labelMode: "id-status",
      maxZoom: 0.85,
      showTitle: false,
      showStatus: true,
      showFreshness: true,
      showAgent: false,
      showGate: true,
      showEdges: true,
    }),
    Object.freeze({
      level: "detail",
      labelMode: "full",
      maxZoom: 3,
      showTitle: true,
      showStatus: true,
      showFreshness: true,
      showAgent: true,
      showGate: true,
      showEdges: true,
    }),
  ]),
});

export const AXES_SEMANTICS = Object.freeze({
  x: "Deterministic order within a wave lane (topological order, then task id).",
  y: "Wave order and dependency grouping.",
  timeAxis: false,
  parallelExecutionImplied: false,
  note: "Position is not a timeline and horizontal placement does not imply parallel execution.",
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

function integerOption(value, fallback, min, max) {
  const numeric = typeof value === "number" ? value : Number.parseFloat(value);
  if (!Number.isFinite(numeric)) {
    return fallback;
  }
  const rounded = Math.round(numeric);
  if (rounded < min) {
    return min;
  }
  if (rounded > max) {
    return max;
  }
  return rounded;
}

function normalizeOptions(raw) {
  const source = isPlainObject(raw) ? raw : {};
  const base = DEFAULT_LAYOUT_OPTIONS;
  const zoomRaw = typeof source.zoom === "number" && Number.isFinite(source.zoom)
    ? source.zoom
    : Number.parseFloat(source.zoom);
  const zoom = Number.isFinite(zoomRaw)
    ? Math.min(SEMANTIC_ZOOM.maxZoom, Math.max(SEMANTIC_ZOOM.minZoom, zoomRaw))
    : SEMANTIC_ZOOM.defaultZoom;
  return {
    margin: integerOption(source.margin, base.margin, 0, 400),
    laneGap: integerOption(source.laneGap, base.laneGap, 0, 400),
    laneHeaderHeight: integerOption(source.laneHeaderHeight, base.laneHeaderHeight, 0, 400),
    lanePadding: integerOption(source.lanePadding, base.lanePadding, 0, 200),
    nodeWidth: integerOption(source.nodeWidth, base.nodeWidth, 24, 1200),
    nodeHeight: integerOption(source.nodeHeight, base.nodeHeight, 16, 800),
    nodeGapX: integerOption(source.nodeGapX, base.nodeGapX, 0, 400),
    nodeGapY: integerOption(source.nodeGapY, base.nodeGapY, 0, 400),
    nodesPerRow: integerOption(source.nodesPerRow, base.nodesPerRow, 1, 200),
    minLaneWidth: integerOption(source.minLaneWidth, base.minLaneWidth, 0, 10000),
    minCanvasWidth: integerOption(source.minCanvasWidth, base.minCanvasWidth, 0, 20000),
    minCanvasHeight: integerOption(source.minCanvasHeight, base.minCanvasHeight, 0, 20000),
    collapsedHeight: integerOption(source.collapsedHeight, base.collapsedHeight, 1, 1000),
    collapsedPlaceholderHeight: integerOption(
      source.collapsedPlaceholderHeight,
      base.collapsedPlaceholderHeight,
      1,
      1000,
    ),
    groupHeaderHeight: integerOption(source.groupHeaderHeight, base.groupHeaderHeight, 0, 400),
    groupGap: integerOption(source.groupGap, base.groupGap, 0, 400),
    rightGutter: integerOption(source.rightGutter, base.rightGutter, 0, 600),
    zoom,
  };
}

function toIdSet(value) {
  if (!value) {
    return new Set();
  }
  if (value instanceof Set) {
    return new Set(
      Array.from(value)
        .filter((item) => typeof item === "string" && item.trim())
        .map((item) => item.trim()),
    );
  }
  if (Array.isArray(value)) {
    return new Set(
      value
        .filter((item) => typeof item === "string" && item.trim())
        .map((item) => item.trim()),
    );
  }
  return new Set();
}

/**
 * Normalize collapse state from arrays/objects/Sets into deterministic sets.
 *
 * Accepts:
 *   `["W1"]`, `{ waves: ["W1"], groups: ["G1"] }`,
 *   `{ collapsedWaveIds, collapsedGroupIds }`, or `{ collapsedWaves }`.
 *
 * @param {unknown} raw
 * @returns {{waves: string[], groups: string[], waveSet: Set<string>, groupSet: Set<string>}}
 */
export function normalizeCollapseState(raw) {
  let waveValues = [];
  let groupValues = [];
  if (raw instanceof Set || Array.isArray(raw)) {
    waveValues = Array.isArray(raw) ? raw : Array.from(raw);
  } else if (isPlainObject(raw)) {
    if (Array.isArray(raw.waveIds) || raw.waveIds instanceof Set) {
      waveValues = waveValues.concat(Array.from(raw.waveIds));
    }
    if (Array.isArray(raw.collapsedWaveIds) || raw.collapsedWaveIds instanceof Set) {
      waveValues = waveValues.concat(Array.from(raw.collapsedWaveIds));
    }
    if (Array.isArray(raw.collapsedWaves) || raw.collapsedWaves instanceof Set) {
      waveValues = waveValues.concat(Array.from(raw.collapsedWaves));
    }
    if (Array.isArray(raw.waves) || raw.waves instanceof Set) {
      waveValues = waveValues.concat(Array.from(raw.waves));
    }
    if (Array.isArray(raw.groupIds) || raw.groupIds instanceof Set) {
      groupValues = groupValues.concat(Array.from(raw.groupIds));
    }
    if (Array.isArray(raw.collapsedGroupIds) || raw.collapsedGroupIds instanceof Set) {
      groupValues = groupValues.concat(Array.from(raw.collapsedGroupIds));
    }
    if (Array.isArray(raw.groups) || raw.groups instanceof Set) {
      groupValues = groupValues.concat(Array.from(raw.groups));
    }
  }
  const clean = (values) =>
    Array.from(
      new Set(
        values
          .filter((item) => typeof item === "string" && item.trim())
          .map((item) => item.trim()),
      ),
    ).sort(cmpCodePoint);
  const waves = clean(waveValues);
  const groups = clean(groupValues);
  return {
    waves,
    groups,
    waveSet: new Set(waves),
    groupSet: new Set(groups),
  };
}

function normalizeWaveGroups(raw) {
  if (!Array.isArray(raw)) {
    return [];
  }
  const seen = new Set();
  const groups = [];
  for (const item of raw) {
    if (!isPlainObject(item) || typeof item.id !== "string" || !item.id.trim()) {
      continue;
    }
    const id = item.id.trim();
    if (seen.has(id)) {
      continue;
    }
    seen.add(id);
    const waveIds = Array.from(
      new Set(
        (Array.isArray(item.waveIds) ? item.waveIds : Array.isArray(item.wave_ids) ? item.wave_ids : [])
          .filter((wid) => typeof wid === "string" && wid.trim())
          .map((wid) => wid.trim()),
      ),
    );
    const labelRaw = typeof item.label === "string" && item.label.trim() ? item.label.trim() : id;
    groups.push({
      id,
      label: labelRaw,
      labelHtml: escapeHtml(labelRaw),
      waveIds,
      waveSet: new Set(waveIds),
    });
  }
  return groups;
}

function computeTopologicalOrder(model) {
  const ids = Array.isArray(model.nodes)
    ? model.nodes
        .filter((node) => isPlainObject(node) && typeof node.id === "string" && node.id)
        .map((node) => node.id)
    : [];
  const uniqueIds = Array.from(new Set(ids)).sort(cmpCodePoint);
  const idSet = new Set(uniqueIds);
  const adjacency = new Map(uniqueIds.map((id) => [id, []]));
  const indegree = new Map(uniqueIds.map((id) => [id, 0]));
  const seenEdges = new Set();
  for (const edge of Array.isArray(model.edges) ? model.edges : []) {
    if (!isPlainObject(edge)) {
      continue;
    }
    const source = edge.source;
    const target = edge.target;
    if (!idSet.has(source) || !idSet.has(target)) {
      continue;
    }
    const key = `${source}\u0000${target}`;
    if (seenEdges.has(key)) {
      continue;
    }
    seenEdges.add(key);
    adjacency.get(source).push(target);
    indegree.set(target, indegree.get(target) + 1);
  }
  for (const targets of adjacency.values()) {
    targets.sort(cmpCodePoint);
  }
  const queue = uniqueIds.filter((id) => indegree.get(id) === 0);
  const order = [];
  const rank = new Map();
  let head = 0;
  while (head < queue.length) {
    const id = queue[head];
    head += 1;
    rank.set(id, order.length);
    order.push(id);
    const targets = adjacency.get(id) || [];
    for (const target of targets) {
      const remaining = indegree.get(target) - 1;
      indegree.set(target, remaining);
      if (remaining === 0) {
        queue.push(target);
      }
    }
  }
  const cyclicNodeIds = [];
  for (const id of uniqueIds) {
    if (!rank.has(id)) {
      cyclicNodeIds.push(id);
      rank.set(id, order.length);
      order.push(id);
    }
  }
  return { order, rank, cyclicNodeIds };
}

function fnv1aHex(text) {
  let hash = 0x811c9dc5;
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 0x01000193) >>> 0;
  }
  return hash.toString(16).padStart(8, "0");
}

function computeTopologySignature(model, waveOrder) {
  const parts = [`v:${DAG_LAYOUT_VERSION}`, `waves:${waveOrder.join(",")}`];
  const nodes = Array.isArray(model.nodes) ? model.nodes : [];
  const nodeIds = nodes.map((node) => node.id).filter((id) => typeof id === "string").sort(cmpCodePoint);
  parts.push(`nodes:${nodeIds.join(",")}`);
  const waves = Array.isArray(model.waves) ? model.waves : [];
  const waveParts = waves
    .map((wave) => {
      const taskIds = Array.isArray(wave.task_ids) ? wave.task_ids.slice().sort(cmpCodePoint) : [];
      return `${wave.id}=${taskIds.join(",")}`;
    })
    .sort(cmpCodePoint);
  parts.push(`membership:${waveParts.join(";")}`);
  const edges = (Array.isArray(model.edges) ? model.edges : [])
    .map((edge) => `${edge.source}->${edge.target}`)
    .sort(cmpCodePoint);
  parts.push(`edges:${edges.join(",")}`);
  const waveEdges = (Array.isArray(model.waveEdges) ? model.waveEdges : [])
    .map((edge) => `${edge.source}->${edge.target}`)
    .sort(cmpCodePoint);
  parts.push(`waveEdges:${waveEdges.join(",")}`);
  const joined = parts.join("|");
  return `fnv1a32:${fnv1aHex(joined)}`;
}

/**
 * Semantic zoom level metadata for a zoom scale.
 *
 * @param {number} scale
 * @returns {object}
 */
export function getSemanticZoomLevel(scale) {
  const numeric = typeof scale === "number" && Number.isFinite(scale) ? scale : Number.parseFloat(scale);
  const clamped = Number.isFinite(numeric)
    ? Math.min(SEMANTIC_ZOOM.maxZoom, Math.max(SEMANTIC_ZOOM.minZoom, numeric))
    : SEMANTIC_ZOOM.defaultZoom;
  const levels = SEMANTIC_ZOOM.levels;
  let selected = levels[levels.length - 1];
  if (clamped <= SEMANTIC_ZOOM.thresholds.overviewMax) {
    selected = levels[0];
  } else if (clamped <= SEMANTIC_ZOOM.thresholds.compactMax) {
    selected = levels[1];
  }
  return {
    ...selected,
    zoom: clamped,
    minZoom: SEMANTIC_ZOOM.minZoom,
    maxZoom: SEMANTIC_ZOOM.maxZoom,
    thresholds: SEMANTIC_ZOOM.thresholds,
    levels: levels.map((level) => ({ ...level })),
  };
}

function labelVariantsForNode(node, laneId) {
  const id = String(node.id);
  const idHtml = escapeHtml(id);
  const title = typeof node.title === "string" ? node.title : "";
  const titleHtml = typeof node.titleHtml === "string" ? node.titleHtml : escapeHtml(title);
  const status = typeof node.status === "string" ? node.status : "UNKNOWN";
  const statusLabel = typeof node.statusLabel === "string" ? node.statusLabel : status;
  const freshness = typeof node.freshnessState === "string" ? node.freshnessState : "UNKNOWN";
  const agent = node.assigned_agent || node.agent || node.agentProfile || "unassigned";
  const gate = typeof node.gateStatus === "string" ? node.gateStatus : "PENDING";
  const overviewText = id;
  const compactText = `${id} · ${statusLabel} · ${freshness} · gate ${gate}`;
  const detailText = `${id} — ${title} · ${statusLabel} · ${freshness} · ${agent} · gate ${gate}`;
  return {
    overview: { text: overviewText, html: idHtml },
    compact: {
      text: compactText,
      html: `${idHtml} · ${escapeHtml(statusLabel)} · ${escapeHtml(freshness)} · gate ${escapeHtml(gate)}`,
    },
    detail: {
      text: detailText,
      html: `${idHtml} — ${titleHtml} · ${escapeHtml(statusLabel)} · ${escapeHtml(freshness)} · ${escapeHtml(agent)} · gate ${escapeHtml(gate)}`,
    },
    laneId,
  };
}

function pathForEdge(sourceRect, targetRect, sourceLaneId, targetLaneId) {
  const sameLane = sourceLaneId === targetLaneId;
  if (sameLane) {
    const sourceCenterY = sourceRect.y + Math.round(sourceRect.height / 2);
    const targetCenterY = targetRect.y + Math.round(targetRect.height / 2);
    if (sourceCenterY === targetCenterY) {
      const x1 = sourceRect.x + sourceRect.width;
      const y1 = sourceCenterY;
      const x2 = targetRect.x;
      const y2 = targetCenterY;
      const direction = x2 >= x1 ? 1 : -1;
      const dx = direction * Math.max(16, Math.round(Math.abs(x2 - x1) * 0.4));
      return {
        x1,
        y1,
        x2,
        y2,
        path: `M ${x1} ${y1} C ${x1 + dx} ${y1} ${x2 - dx} ${y2} ${x2} ${y2}`,
      };
    }
  }
  const x1 = sourceRect.x + Math.round(sourceRect.width / 2);
  const y1 = sourceRect.y + sourceRect.height;
  const x2 = targetRect.x + Math.round(targetRect.width / 2);
  const y2 = targetRect.y;
  const verticalGap = y2 - y1;
  const direction = verticalGap >= 0 ? 1 : -1;
  const dy = direction * Math.max(18, Math.round(Math.abs(verticalGap) * 0.35));
  return {
    x1,
    y1,
    x2,
    y2,
    path: `M ${x1} ${y1} C ${x1} ${y1 + dy} ${x2} ${y2 - dy} ${x2} ${y2}`,
  };
}

function waveEdgePath(sourceLane, targetLane, routeX) {
  const x1 = sourceLane.x + sourceLane.width;
  const y1 = sourceLane.anchorY;
  const x2 = targetLane.x + targetLane.width;
  const y2 = targetLane.anchorY;
  return {
    x1,
    y1,
    x2,
    y2,
    path: `M ${x1} ${y1} H ${routeX} V ${y2} H ${x2}`,
  };
}

/**
 * Compute a deterministic wave-lane layout for a DAG model.
 *
 * @param {object} model model from `buildDagModel`
 * @param {object} [rawOptions]
 * @returns {object}
 */
export function layoutDag(model, rawOptions = {}) {
  const source = isPlainObject(model) ? model : {};
  const opts = normalizeOptions(rawOptions);
  const rawNodes = Array.isArray(source.nodes) ? source.nodes.filter(isPlainObject) : [];
  const rawWaves = Array.isArray(source.waves) ? source.waves.filter(isPlainObject) : [];

  const nodeById = new Map();
  for (const node of rawNodes) {
    if (typeof node.id === "string" && node.id && !nodeById.has(node.id)) {
      nodeById.set(node.id, node);
    }
  }
  const nodeIds = Array.from(nodeById.keys()).sort(cmpCodePoint);

  const waveById = new Map();
  for (const wave of rawWaves) {
    if (typeof wave.id === "string" && wave.id && !waveById.has(wave.id)) {
      waveById.set(wave.id, wave);
    }
  }
  const waveIdsFromModel = Array.isArray(source.waveOrder) && source.waveOrder.length > 0
    ? source.waveOrder
    : Array.from(waveById.keys()).sort(cmpCodePoint);
  const waveOrder = [];
  const seenWaves = new Set();
  for (const wid of waveIdsFromModel) {
    if (typeof wid === "string" && wid && !seenWaves.has(wid)) {
      seenWaves.add(wid);
      waveOrder.push(wid);
    }
  }
  for (const wid of Array.from(waveById.keys()).sort(cmpCodePoint)) {
    if (!seenWaves.has(wid)) {
      seenWaves.add(wid);
      waveOrder.push(wid);
    }
  }
  // Nodes whose wave is not declared still belong to a deterministic synthetic lane.
  const undeclaredWaves = new Set();
  for (const node of rawNodes) {
    const waveId = typeof node.wave === "string" && node.wave ? node.wave : "__unassigned__";
    if (!seenWaves.has(waveId)) {
      undeclaredWaves.add(waveId);
    }
  }
  for (const wid of Array.from(undeclaredWaves).sort(cmpCodePoint)) {
    seenWaves.add(wid);
    waveOrder.push(wid);
  }

  const nodesByLane = new Map(waveOrder.map((wid) => [wid, []]));
  for (const id of nodeIds) {
    const node = nodeById.get(id);
    const laneId = typeof node.wave === "string" && node.wave ? node.wave : "__unassigned__";
    if (!nodesByLane.has(laneId)) {
      nodesByLane.set(laneId, []);
    }
    nodesByLane.get(laneId).push(node);
  }

  const topo = computeTopologicalOrder(source);
  for (const laneNodes of nodesByLane.values()) {
    laneNodes.sort((a, b) => {
      const ra = topo.rank.has(a.id) ? topo.rank.get(a.id) : Number.MAX_SAFE_INTEGER;
      const rb = topo.rank.has(b.id) ? topo.rank.get(b.id) : Number.MAX_SAFE_INTEGER;
      if (ra !== rb) {
        return ra - rb;
      }
      return cmpCodePoint(a.id, b.id);
    });
  }

  const baseCollapse = normalizeCollapseState(rawOptions);
  const nestedCollapse = normalizeCollapseState(
    isPlainObject(rawOptions?.collapsed) || Array.isArray(rawOptions?.collapsed)
      ? rawOptions.collapsed
      : null,
  );
  const collapse = {
    waves: Array.from(new Set([...baseCollapse.waves, ...nestedCollapse.waves])).sort(cmpCodePoint),
    groups: Array.from(new Set([...baseCollapse.groups, ...nestedCollapse.groups])).sort(cmpCodePoint),
  };
  collapse.waveSet = new Set(collapse.waves);
  collapse.groupSet = new Set(collapse.groups);
  const waveGroups = normalizeWaveGroups(rawOptions?.waveGroups);
  const groupByWave = new Map();
  for (const group of waveGroups) {
    for (const wid of group.waveIds) {
      if (!groupByWave.has(wid)) {
        groupByWave.set(wid, group);
      }
    }
  }
  const filteredVisible = rawOptions?.visibleNodeIds || rawOptions?.filteredNodeIds
    ? toIdSet(rawOptions.visibleNodeIds || rawOptions.filteredNodeIds)
    : null;
  const filteredProvided = Boolean(filteredVisible);

  let maxVisiblePerLane = 0;
  for (const wid of waveOrder) {
    const laneNodes = nodesByLane.get(wid) || [];
    const group = groupByWave.get(wid);
    const groupCollapsed = Boolean(group && collapse.groupSet.has(group.id));
    const waveCollapsed = collapse.waveSet.has(wid);
    const visibleCount = groupCollapsed || waveCollapsed
      ? 0
      : laneNodes.filter((node) => !filteredProvided || filteredVisible.has(node.id)).length;
    if (visibleCount > maxVisiblePerLane) {
      maxVisiblePerLane = visibleCount;
    }
  }
  const maxCols = Math.max(1, Math.min(opts.nodesPerRow, maxVisiblePerLane || 1));
  const laneWidth = Math.max(
    opts.minLaneWidth,
    maxCols * opts.nodeWidth + Math.max(0, maxCols - 1) * opts.nodeGapX + opts.lanePadding * 2,
  );
  const laneX = opts.margin;
  const routeX = laneX + laneWidth + Math.min(opts.rightGutter, 24);
  const canvasWidth = Math.max(
    opts.minCanvasWidth,
    opts.margin * 2 + laneWidth + opts.rightGutter,
  );

  const laneRecords = new Map();
  const groupRecords = new Map();
  const hiddenNodes = [];
  const nodePositions = new Map();
  let cursorY = opts.margin;

  const markLaneHidden = (wid, reason) => {
    const laneNodes = nodesByLane.get(wid) || [];
    for (const node of laneNodes) {
      hiddenNodes.push({ id: node.id, wave: wid, reason });
    }
  };

  const processLane = (wid) => {
    const laneNodes = nodesByLane.get(wid) || [];
    const waveMeta = waveById.get(wid) || {};
    const group = groupByWave.get(wid) || null;
    const groupCollapsed = Boolean(group && collapse.groupSet.has(group.id));
    const waveCollapsed = collapse.waveSet.has(wid);
    const collapsed = groupCollapsed || waveCollapsed;
    const collapsedBy = groupCollapsed ? "group" : waveCollapsed ? "wave" : null;
    const visibleLaneNodes = collapsed
      ? []
      : laneNodes.filter((node) => !filteredProvided || filteredVisible.has(node.id));
    if (collapsed) {
      markLaneHidden(wid, groupCollapsed ? "collapsed-group" : "collapsed-wave");
    } else if (filteredProvided) {
      for (const node of laneNodes) {
        if (!filteredVisible.has(node.id)) {
          hiddenNodes.push({ id: node.id, wave: wid, reason: "filtered" });
        }
      }
    }
    let height;
    let placeholder = null;
    let rows = [];
    if (collapsed) {
      height = opts.collapsedHeight;
      placeholder = {
        x: laneX + opts.lanePadding,
        y: cursorY + opts.laneHeaderHeight,
        width: Math.max(120, Math.min(laneWidth - opts.lanePadding * 2, 280)),
        height: opts.collapsedPlaceholderHeight,
        kind: "collapsed-wave",
        waveId: wid,
        label: `${wid} (${laneNodes.length} tasks collapsed)`,
        labelHtml: `${escapeHtml(wid)} (${laneNodes.length} tasks collapsed)`,
        collapsedBy,
      };
    } else {
      const perRow = opts.nodesPerRow;
      const rowCount = Math.max(1, Math.ceil(visibleLaneNodes.length / perRow));
      const contentRows = visibleLaneNodes.length === 0 ? 0 : rowCount;
      height =
        opts.laneHeaderHeight +
        opts.lanePadding * 2 +
        contentRows * opts.nodeHeight +
        Math.max(0, contentRows - 1) * opts.nodeGapY;
      for (let index = 0; index < visibleLaneNodes.length; index += 1) {
        const node = visibleLaneNodes[index];
        const row = Math.floor(index / perRow);
        const col = index % perRow;
        const x = laneX + opts.lanePadding + col * (opts.nodeWidth + opts.nodeGapX);
        const y =
          cursorY +
          opts.laneHeaderHeight +
          opts.lanePadding +
          row * (opts.nodeHeight + opts.nodeGapY);
        const rect = {
          id: node.id,
          nodeId: node.id,
          wave: wid,
          laneId: wid,
          row,
          col,
          indexInLane: index,
          x,
          y,
          width: opts.nodeWidth,
          height: opts.nodeHeight,
          centerX: x + Math.round(opts.nodeWidth / 2),
          centerY: y + Math.round(opts.nodeHeight / 2),
        };
        nodePositions.set(node.id, rect);
        rows.push({ row, col, nodeId: node.id, x, y });
      }
    }
    const lane = {
      id: wid,
      laneId: wid,
      waveId: wid,
      label: String(waveMeta.id || wid),
      labelHtml: escapeHtml(String(waveMeta.id || wid)),
      title: typeof waveMeta.objective === "string" ? waveMeta.objective : "",
      titleHtml: typeof waveMeta.objectiveHtml === "string"
        ? waveMeta.objectiveHtml
        : escapeHtml(typeof waveMeta.objective === "string" ? waveMeta.objective : ""),
      objective: typeof waveMeta.objective === "string" ? waveMeta.objective : "",
      objectiveHtml: typeof waveMeta.objectiveHtml === "string"
        ? waveMeta.objectiveHtml
        : escapeHtml(typeof waveMeta.objective === "string" ? waveMeta.objective : ""),
      status: typeof waveMeta.status === "string" ? waveMeta.status : "UNKNOWN",
      statusLabel: typeof waveMeta.statusLabel === "string" ? waveMeta.statusLabel : String(waveMeta.status || "Unknown"),
      gateStatus: typeof waveMeta.gateStatus === "string" ? waveMeta.gateStatus : "PENDING",
      gateLabel: typeof waveMeta.gateLabel === "string" ? waveMeta.gateLabel : "Gate pending",
      gateTone: typeof waveMeta.gateTone === "string" ? waveMeta.gateTone : "pending",
      isCurrent: Boolean(waveMeta.isCurrent || waveMeta.is_current || source.currentWave === wid),
      groupId: group ? group.id : null,
      groupLabel: group ? group.label : null,
      x: laneX,
      y: cursorY,
      width: laneWidth,
      height,
      header: {
        x: laneX,
        y: cursorY,
        width: laneWidth,
        height: opts.laneHeaderHeight,
      },
      anchorY: cursorY + Math.round(height / 2),
      allNodeIds: laneNodes.map((node) => node.id),
      nodeIds: visibleLaneNodes.map((node) => node.id),
      taskCount: laneNodes.length,
      visibleTaskCount: visibleLaneNodes.length,
      collapsed,
      collapsedBy,
      hidden: Boolean(groupCollapsed && group?.hiddenLane),
      placeholder,
      rows,
      rowCount: visibleLaneNodes.length === 0 ? 0 : Math.ceil(visibleLaneNodes.length / opts.nodesPerRow),
    };
    laneRecords.set(wid, lane);
    return lane;
  };

  // Group state is resolved before placing lanes so collapsed groups emit one block.
  const groupPlacementDone = new Set();
  for (const wid of waveOrder) {
    const group = groupByWave.get(wid);
    if (group) {
      if (groupPlacementDone.has(group.id)) {
        continue;
      }
      groupPlacementDone.add(group.id);
      const groupLaneIds = waveOrder.filter((candidate) => groupByWave.get(candidate)?.id === group.id);
      const collapsed = collapse.groupSet.has(group.id);
      if (collapsed) {
        const blockY = cursorY;
        const blockHeight = opts.groupHeaderHeight + opts.collapsedHeight;
        const placeholder = {
          x: laneX + opts.lanePadding,
          y: blockY + opts.groupHeaderHeight + Math.round((opts.collapsedHeight - opts.collapsedPlaceholderHeight) / 2),
          width: Math.max(140, Math.min(laneWidth - opts.lanePadding * 2, 360)),
          height: opts.collapsedPlaceholderHeight,
          kind: "collapsed-group",
          groupId: group.id,
          waveIds: groupLaneIds,
          label: `${group.label} (${groupLaneIds.length} waves collapsed)`,
          labelHtml: `${group.labelHtml} (${groupLaneIds.length} waves collapsed)`,
        };
        for (const laneId of groupLaneIds) {
          const laneNodes = nodesByLane.get(laneId) || [];
          for (const node of laneNodes) {
            hiddenNodes.push({ id: node.id, wave: laneId, reason: "collapsed-group" });
          }
          const waveMeta = waveById.get(laneId) || {};
          const lane = {
            id: laneId,
            laneId,
            waveId: laneId,
            label: String(waveMeta.id || laneId),
            labelHtml: escapeHtml(String(waveMeta.id || laneId)),
            title: typeof waveMeta.objective === "string" ? waveMeta.objective : "",
            titleHtml: typeof waveMeta.objectiveHtml === "string"
              ? waveMeta.objectiveHtml
              : escapeHtml(typeof waveMeta.objective === "string" ? waveMeta.objective : ""),
            objective: typeof waveMeta.objective === "string" ? waveMeta.objective : "",
            objectiveHtml: typeof waveMeta.objectiveHtml === "string"
              ? waveMeta.objectiveHtml
              : escapeHtml(typeof waveMeta.objective === "string" ? waveMeta.objective : ""),
            status: typeof waveMeta.status === "string" ? waveMeta.status : "UNKNOWN",
            statusLabel: typeof waveMeta.statusLabel === "string" ? waveMeta.statusLabel : String(waveMeta.status || "Unknown"),
            gateStatus: typeof waveMeta.gateStatus === "string" ? waveMeta.gateStatus : "PENDING",
            gateLabel: typeof waveMeta.gateLabel === "string" ? waveMeta.gateLabel : "Gate pending",
            gateTone: typeof waveMeta.gateTone === "string" ? waveMeta.gateTone : "pending",
            isCurrent: Boolean(waveMeta.isCurrent || waveMeta.is_current || source.currentWave === laneId),
            groupId: group.id,
            groupLabel: group.label,
            x: laneX,
            y: blockY + opts.groupHeaderHeight,
            width: laneWidth,
            height: opts.collapsedHeight,
            header: {
              x: laneX,
              y: blockY + opts.groupHeaderHeight,
              width: laneWidth,
              height: opts.laneHeaderHeight,
            },
            anchorY: placeholder.y + Math.round(placeholder.height / 2),
            allNodeIds: laneNodes.map((node) => node.id),
            nodeIds: [],
            taskCount: laneNodes.length,
            visibleTaskCount: 0,
            collapsed: true,
            collapsedBy: "group",
            hidden: true,
            placeholder,
            rows: [],
            rowCount: 0,
          };
          laneRecords.set(laneId, lane);
        }
        const groupRecord = {
          id: group.id,
          label: group.label,
          labelHtml: group.labelHtml,
          waveIds: groupLaneIds,
          laneIds: groupLaneIds,
          collapsed: true,
          x: laneX,
          y: blockY,
          width: laneWidth,
          height: blockHeight,
          header: {
            x: laneX,
            y: blockY,
            width: laneWidth,
            height: opts.groupHeaderHeight,
          },
          placeholder,
        };
        groupRecords.set(group.id, groupRecord);
        cursorY = blockY + blockHeight + opts.groupGap;
        continue;
      }
      const groupStartY = cursorY;
      const header = {
        x: laneX,
        y: groupStartY,
        width: laneWidth,
        height: opts.groupHeaderHeight,
      };
      cursorY += opts.groupHeaderHeight;
      let laneCount = 0;
      for (const laneId of groupLaneIds) {
        const lane = processLane(laneId);
        cursorY += lane.height + opts.laneGap;
        laneCount += 1;
      }
      const groupHeight = cursorY - groupStartY - (laneCount > 0 ? opts.laneGap : 0);
      const groupRecord = {
        id: group.id,
        label: group.label,
        labelHtml: group.labelHtml,
        waveIds: groupLaneIds,
        laneIds: groupLaneIds,
        collapsed: false,
        x: laneX,
        y: groupStartY,
        width: laneWidth,
        height: Math.max(opts.groupHeaderHeight, groupHeight),
        header,
        placeholder: null,
      };
      groupRecords.set(group.id, groupRecord);
      if (opts.groupGap > opts.laneGap) {
        cursorY += opts.groupGap - opts.laneGap;
      }
      continue;
    }
    const lane = processLane(wid);
    cursorY += lane.height + opts.laneGap;
  }

  const lanes = waveOrder
    .map((wid) => laneRecords.get(wid))
    .filter((lane) => Boolean(lane));
  const contentHeight = Math.max(
    0,
    cursorY - (lanes.length > 0 || groupRecords.size > 0 ? opts.laneGap : 0) - opts.margin,
  );
  const canvasHeight = Math.max(opts.minCanvasHeight, opts.margin + contentHeight + opts.margin);
  const bounds = {
    x: 0,
    y: 0,
    minX: 0,
    minY: 0,
    maxX: canvasWidth,
    maxY: canvasHeight,
    width: canvasWidth,
    height: canvasHeight,
  };

  hiddenNodes.sort((a, b) => cmpCodePoint(a.id, b.id));
  const hiddenReasonById = new Map();
  for (const item of hiddenNodes) {
    if (!hiddenReasonById.has(item.id)) {
      hiddenReasonById.set(item.id, item.reason);
    }
  }
  const hiddenNodeIds = hiddenNodes.map((item) => item.id);

  const semanticZoom = getSemanticZoomLevel(opts.zoom);
  const layoutNodes = [];
  const positions = {};
  for (const wid of waveOrder) {
    const lane = laneRecords.get(wid);
    if (!lane) {
      continue;
    }
    const laneNodes = nodesByLane.get(wid) || [];
    for (const node of laneNodes) {
      const rect = nodePositions.get(node.id);
      if (!rect) {
        continue;
      }
      const variants = labelVariantsForNode(node, wid);
      const labelVariant = variants[semanticZoom.level === "detail" ? "detail" : semanticZoom.level] || variants.detail;
      const layoutNode = {
        ...rect,
        title: typeof node.title === "string" ? node.title : "",
        titleHtml: typeof node.titleHtml === "string" ? node.titleHtml : escapeHtml(String(node.title || "")),
        status: typeof node.status === "string" ? node.status : "UNKNOWN",
        statusLabel: typeof node.statusLabel === "string" ? node.statusLabel : String(node.status || "Unknown"),
        freshness: typeof node.freshnessState === "string" ? node.freshnessState : "UNKNOWN",
        freshnessLabel: typeof node.freshnessLabel === "string" ? node.freshnessLabel : "Unknown",
        freshnessTone: typeof node.freshnessTone === "string" ? node.freshnessTone : "unknown",
        agent: node.assigned_agent || node.agent || null,
        agentProfile: node.agentProfile || node.agent_profile || null,
        gateStatus: typeof node.gateStatus === "string" ? node.gateStatus : "PENDING",
        gateLabel: typeof node.gateLabel === "string" ? node.gateLabel : "Gate pending",
        gateTone: typeof node.reviewGateSummary?.gateTone === "string"
          ? node.reviewGateSummary.gateTone
          : "pending",
        isCurrentWave: Boolean(lane.isCurrent),
        label: node.id,
        labelHtml: escapeHtml(node.id),
        compactLabel: variants.compact.text,
        compactLabelHtml: variants.compact.html,
        detailedLabel: variants.detail.text,
        detailedLabelHtml: variants.detail.html,
        activeLabel: labelVariant.text,
        activeLabelHtml: labelVariant.html,
        labelVariants: variants,
        displayLabel: typeof node.displayLabel === "string" ? node.displayLabel : node.id,
        displayLabelHtml: typeof node.displayLabelHtml === "string"
          ? node.displayLabelHtml
          : escapeHtml(node.id),
        ariaLabel: typeof node.ariaLabel === "string" ? node.ariaLabel : String(node.id),
        hidden: false,
      };
      layoutNodes.push(layoutNode);
      positions[node.id] = {
        x: rect.x,
        y: rect.y,
        width: rect.width,
        height: rect.height,
        centerX: rect.centerX,
        centerY: rect.centerY,
        row: rect.row,
        col: rect.col,
        laneId: wid,
      };
    }
  }
  const sortedPositions = {};
  for (const id of Object.keys(positions).sort(cmpCodePoint)) {
    sortedPositions[id] = positions[id];
  }
  const visibleNodeSet = new Set(layoutNodes.map((node) => node.id));

  const renderedEdges = [];
  const hiddenEdges = [];
  const rawEdges = Array.isArray(source.edges) ? source.edges : [];
  for (const edge of rawEdges) {
    if (!isPlainObject(edge) || typeof edge.source !== "string" || typeof edge.target !== "string") {
      continue;
    }
    const sourceNode = nodeById.get(edge.source);
    const targetNode = nodeById.get(edge.target);
    if (!sourceNode || !targetNode) {
      continue;
    }
    if (!visibleNodeSet.has(edge.source) || !visibleNodeSet.has(edge.target)) {
      hiddenEdges.push({
        id: edge.id || `task_dependency:${edge.source}->${edge.target}`,
        source: edge.source,
        target: edge.target,
        kind: edge.kind || "task_dependency",
        reason:
          hiddenReasonById.get(edge.source) ||
          hiddenReasonById.get(edge.target) ||
          "filtered",
      });
      continue;
    }
    const sourceRect = nodePositions.get(edge.source);
    const targetRect = nodePositions.get(edge.target);
    const sourceLaneId = sourceRect.laneId;
    const targetLaneId = targetRect.laneId;
    const geometry = pathForEdge(sourceRect, targetRect, sourceLaneId, targetLaneId);
    renderedEdges.push({
      id: edge.id || `task_dependency:${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      kind: edge.kind || "task_dependency",
      sourceWave: sourceLaneId,
      targetWave: targetLaneId,
      crossWave: sourceLaneId !== targetLaneId,
      laneIds: [sourceLaneId, targetLaneId],
      ...geometry,
      d: geometry.path,
      label: typeof edge.label === "string" ? edge.label : `${edge.source} → ${edge.target}`,
      labelHtml: typeof edge.labelHtml === "string"
        ? edge.labelHtml
        : `${escapeHtml(edge.source)} → ${escapeHtml(edge.target)}`,
      marker: "arrow",
      visible: true,
    });
  }
  renderedEdges.sort((a, b) => {
    const bySource = cmpCodePoint(a.source, b.source);
    return bySource !== 0 ? bySource : cmpCodePoint(a.target, b.target);
  });
  hiddenEdges.sort((a, b) => cmpCodePoint(a.id, b.id));

  const waveEdgeOutput = [];
  const hiddenWaveEdges = [];
  for (const edge of Array.isArray(source.waveEdges) ? source.waveEdges : []) {
    if (!isPlainObject(edge) || typeof edge.source !== "string" || typeof edge.target !== "string") {
      continue;
    }
    const sourceLane = laneRecords.get(edge.source);
    const targetLane = laneRecords.get(edge.target);
    if (!sourceLane || !targetLane) {
      hiddenWaveEdges.push({
        id: edge.id || `wave_dependency:${edge.source}->${edge.target}`,
        source: edge.source,
        target: edge.target,
        reason: "missing_lane",
      });
      continue;
    }
    const geometry = waveEdgePath(sourceLane, targetLane, routeX);
    waveEdgeOutput.push({
      id: edge.id || `wave_dependency:${edge.source}->${edge.target}`,
      source: edge.source,
      target: edge.target,
      kind: edge.kind || "wave_dependency",
      sourceLaneId: sourceLane.id,
      targetLaneId: targetLane.id,
      ...geometry,
      d: geometry.path,
      label: typeof edge.label === "string" ? edge.label : `${edge.source} → ${edge.target}`,
      labelHtml: typeof edge.labelHtml === "string"
        ? edge.labelHtml
        : `${escapeHtml(edge.source)} → ${escapeHtml(edge.target)}`,
      marker: "arrow",
      visible: true,
    });
  }
  waveEdgeOutput.sort((a, b) => {
    const bySource = cmpCodePoint(a.source, b.source);
    return bySource !== 0 ? bySource : cmpCodePoint(a.target, b.target);
  });

  const groups = Array.from(groupRecords.values());
  const topologySignature = computeTopologySignature(source, waveOrder);
  const legend = {
    serializationNote: SERIALIZATION_LEGEND,
    wavesRepresent: "Dependency order and grouping",
    parallelExecutionImplied: false,
    sharedTreeWriters: "serialized",
    dashboardScheduling: false,
    axes: { ...AXES_SEMANTICS },
  };

  return {
    version: DAG_LAYOUT_VERSION,
    topologySignature,
    empty: layoutNodes.length === 0,
    noPlan: Boolean(source.noPlan),
    options: opts,
    bounds,
    canvas: { width: canvasWidth, height: canvasHeight },
    lanes,
    groups,
    nodes: layoutNodes,
    nodeCount: layoutNodes.length,
    positions: sortedPositions,
    hiddenNodeIds,
    hiddenNodes,
    hiddenEdges,
    edges: renderedEdges,
    waveEdges: waveEdgeOutput,
    hiddenWaveEdges,
    collapsed: {
      waves: collapse.waves.slice(),
      groups: collapse.groups.slice(),
    },
    counts: {
      lanes: lanes.length,
      groups: groups.length,
      nodes: nodeIds.length,
      visibleNodes: layoutNodes.length,
      hiddenNodes: hiddenNodeIds.length,
      edges: rawEdges.length,
      visibleEdges: renderedEdges.length,
      hiddenEdges: hiddenEdges.length,
      waveEdges: waveEdgeOutput.length,
      visibleWaveEdges: waveEdgeOutput.length,
    },
    topologicalOrder: topo.order,
    cyclicNodeIds: topo.cyclicNodeIds.slice(),
    semanticZoom: {
      ...semanticZoom,
      thresholds: { ...SEMANTIC_ZOOM.thresholds },
      levels: SEMANTIC_ZOOM.levels.map((level) => ({ ...level })),
    },
    serialization: {
      topologySignature,
      waveOrder: waveOrder.slice(),
      nodeOrder: layoutNodes.map((node) => node.id),
      edgeOrder: renderedEdges.map((edge) => edge.id),
      waveEdgeOrder: waveEdgeOutput.map((edge) => edge.id),
      positionOrder: Object.keys(sortedPositions),
    },
    legend,
    axes: { ...AXES_SEMANTICS },
  };
}

export const buildDagLayout = layoutDag;
export const computeDagLayout = layoutDag;
export const layoutWorkflow = layoutDag;

export default {
  AXES_SEMANTICS,
  DAG_LAYOUT_BUDGET_MS,
  DAG_LAYOUT_VERSION,
  DEFAULT_LAYOUT_OPTIONS,
  SEMANTIC_ZOOM,
  buildDagLayout,
  computeDagLayout,
  getSemanticZoomLevel,
  layoutDag,
  layoutWorkflow,
  normalizeCollapseState,
};
