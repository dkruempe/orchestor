/**
 * Pure workflow filtering, search, chips, facet and URL-state helpers.
 *
 * - filters: free-text query over task id/title/objective plus exact-match
 *   filters for status, freshness state, wave, assigned agent, agent profile
 *   and review-gate state; combined filters use AND semantics;
 * - graph and table models are projected from the same matched node set so
 *   they cannot drift;
 * - filter state is normalized, serializable to/from URL query strings and
 *   preserved across SSE/data refreshes;
 * - pure and deterministic: no DOM, storage, timers or network; input objects
 *   are never mutated.
 */
import { FRESHNESS_STATES, formatStatusLabel } from "./format.mjs";

export const FILTER_BUDGET_MS = 50;
export const FILTERED_EMPTY_MESSAGE = "No tasks match the active filters.";
export const NO_PLAN_EMPTY_MESSAGE = "No plan is loaded for this project.";

export const FILTER_KEYS = Object.freeze([
  "query",
  "status",
  "freshness",
  "wave",
  "agent",
  "agentProfile",
  "reviewGate",
]);

export const FILTER_URL_PARAMS = Object.freeze({
  query: "q",
  status: "status",
  freshness: "freshness",
  wave: "wave",
  agent: "agent",
  agentProfile: "agent_profile",
  reviewGate: "gate",
});

export const FILTER_LABELS = Object.freeze({
  query: "Search",
  status: "Status",
  freshness: "Freshness",
  wave: "Wave",
  agent: "Agent",
  agentProfile: "Agent profile",
  reviewGate: "Review gate",
});

export const DEFAULT_FILTERS = Object.freeze({
  query: "",
  status: "",
  freshness: "",
  wave: "",
  agent: "",
  agentProfile: "",
  reviewGate: "",
});

export const EMPTY_FILTERS = DEFAULT_FILTERS;
export const FILTER_SEARCH_FIELDS = Object.freeze(["id", "title", "objective"]);

const PARAM_TO_KEY = Object.freeze({
  q: "query",
  query: "query",
  search: "query",
  status: "status",
  freshness: "freshness",
  freshness_state: "freshness",
  wave: "wave",
  agent: "agent",
  assigned_agent: "agent",
  agent_profile: "agentProfile",
  agentprofile: "agentProfile",
  profile: "agentProfile",
  gate: "reviewGate",
  review_gate: "reviewGate",
  reviewgate: "reviewGate",
});

const UPPER_KEYS = new Set(["status", "freshness", "reviewGate"]);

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

function cleanFilterValue(value, upper = false) {
  if (value === null || value === undefined) {
    return "";
  }
  let text = typeof value === "string" ? value : String(value);
  text = text.replace(/[\u0000-\u001f\u007f]/g, " ").trim();
  if (upper) {
    text = text.toUpperCase();
    if (text === "ALL" || text === "*") {
      return "";
    }
  }
  return text;
}

function normalizeQuery(value) {
  if (value === null || value === undefined) {
    return "";
  }
  const text = String(value)
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  return text.slice(0, 240);
}

function normalizeSearchTextPart(value) {
  if (value === null || value === undefined) {
    return "";
  }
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
 * Build a deterministic, case/whitespace-normalized search haystack over the
 * canonical task id, title and T-061 node objective. Missing, null, empty or
 * non-scalar objective values contribute nothing and never throw.
 *
 * @param {object} node
 * @returns {string}
 */
export function buildNodeSearchText(node) {
  if (!isPlainObject(node)) {
    return "";
  }
  const pick = (...names) => {
    for (const name of names) {
      if (
        Object.prototype.hasOwnProperty.call(node, name) &&
        node[name] !== undefined &&
        node[name] !== null
      ) {
        return node[name];
      }
    }
    return "";
  };
  return [
    normalizeSearchTextPart(pick("id", "taskId")),
    normalizeSearchTextPart(pick("title")),
    normalizeSearchTextPart(pick("objective")),
  ]
    .filter(Boolean)
    .join(" ");
}

export const buildSearchText = buildNodeSearchText;
export const normalizeSearchText = normalizeSearchTextPart;

/**
 * Normalize any accepted filter input into a fresh filter state object.
 *
 * @param {unknown} [raw]
 * @returns {{query: string, status: string, freshness: string, wave: string, agent: string, agentProfile: string, reviewGate: string}}
 */
export function createFilters(raw) {
  if (typeof raw === "string") {
    return parseFilters(raw);
  }
  if (raw && typeof raw.entries === "function" && typeof raw.get === "function") {
    const obj = {};
    for (const [key, value] of raw.entries()) {
      obj[key] = value;
    }
    return createFilters(obj);
  }
  const source = isPlainObject(raw) ? raw : {};
  const pick = (...keys) => {
    for (const key of keys) {
      if (Object.prototype.hasOwnProperty.call(source, key) && source[key] !== undefined) {
        return source[key];
      }
    }
    return "";
  };
  const result = {
    query: normalizeQuery(pick("query", "q", "search")),
    status: cleanFilterValue(pick("status"), true),
    freshness: cleanFilterValue(pick("freshness", "freshness_state", "freshnessState"), true),
    wave: cleanFilterValue(pick("wave")),
    agent: cleanFilterValue(pick("agent", "assigned_agent", "assignedAgent")),
    agentProfile: cleanFilterValue(pick("agentProfile", "agent_profile")),
    reviewGate: cleanFilterValue(pick("reviewGate", "review_gate", "gate"), true),
  };
  return result;
}

export const normalizeFilters = createFilters;
export const normalizeFilterState = createFilters;
export const clearFilters = () => createFilters({});
export const emptyFilters = () => createFilters({});

export function updateFilter(filters, key, value) {
  const next = createFilters(filters);
  if (FILTER_KEYS.includes(key)) {
    const raw = { ...next, [key]: value };
    return createFilters(raw);
  }
  const canonical = PARAM_TO_KEY[String(key).toLowerCase()];
  if (canonical) {
    return createFilters({ ...next, [canonical]: value });
  }
  return next;
}

export const setFilter = updateFilter;

export function clearFilter(filters, key) {
  const next = createFilters(filters);
  if (FILTER_KEYS.includes(key)) {
    next[key] = "";
    return createFilters(next);
  }
  const canonical = PARAM_TO_KEY[String(key).toLowerCase()];
  if (canonical) {
    next[canonical] = "";
    return createFilters(next);
  }
  return next;
}

export function countActiveFilters(filters) {
  const normalized = createFilters(filters);
  let count = 0;
  for (const key of FILTER_KEYS) {
    if (normalized[key]) {
      count += 1;
    }
  }
  return count;
}

export function hasActiveFilters(filters) {
  return countActiveFilters(filters) > 0;
}

/**
 * Build active-filter chips with accessible labels and removal metadata.
 *
 * @param {unknown} filters
 * @returns {Array<object>}
 */
export function buildFilterChips(filters) {
  const normalized = createFilters(filters);
  const chips = [];
  for (const key of FILTER_KEYS) {
    const value = normalized[key];
    if (!value) {
      continue;
    }
    const label = FILTER_LABELS[key];
    const displayValue = key === "query" ? `"${value}"` : value;
    chips.push({
      key,
      param: FILTER_URL_PARAMS[key],
      value,
      label,
      displayValue,
      text: `${label}: ${displayValue}`,
      ariaLabel: `Remove filter ${label}: ${displayValue}`,
      removeAction: { type: "clear-filter", key },
      removable: true,
    });
  }
  return chips;
}

export const buildActiveFilterChips = buildFilterChips;

/**
 * Serialize filters to a canonical URL query string (without leading `?`).
 *
 * @param {unknown} filters
 * @param {{leadingQuestionMark?: boolean}} [options]
 * @returns {string}
 */
export function serializeFilters(filters, options = {}) {
  const normalized = createFilters(filters);
  const params = new URLSearchParams();
  for (const key of FILTER_KEYS) {
    const value = normalized[key];
    if (value) {
      params.append(FILTER_URL_PARAMS[key], value);
    }
  }
  const query = params.toString();
  const opts = isPlainObject(options) ? options : {};
  if (opts.leadingQuestionMark && query) {
    return `?${query}`;
  }
  return query;
}

export const serializeFilterQuery = serializeFilters;
export const filtersToQueryString = serializeFilters;

function assignParam(target, rawKey, rawValue) {
  if (typeof rawKey !== "string" || rawValue === null || rawValue === undefined) {
    return;
  }
  const key = PARAM_TO_KEY[rawKey.trim().toLowerCase()];
  if (!key) {
    return;
  }
  const value = typeof rawValue === "string" ? rawValue : String(rawValue);
  target[key] = value;
}

/**
 * Parse filters from a URL query string, hash route query, object, or
 * URLSearchParams. Unknown parameters are ignored; absent filters are empty.
 *
 * @param {unknown} input
 * @returns {object}
 */
export function parseFilters(input) {
  const collected = {};
  if (input === null || input === undefined) {
    return createFilters({});
  }
  if (typeof input === "string") {
    let text = input.trim();
    if (!text) {
      return createFilters({});
    }
    const questionIndex = text.indexOf("?");
    const looksLikeRouteOrUrl =
      text.startsWith("#") ||
      text.startsWith("/") ||
      /^[a-z][a-z0-9+.-]*:\/\//i.test(text);
    if (looksLikeRouteOrUrl) {
      text = questionIndex >= 0 ? text.slice(questionIndex + 1) : "";
    } else if (text.startsWith("?")) {
      text = text.slice(1);
    }
    if (!text) {
      return createFilters({});
    }
    const params = new URLSearchParams(text);
    for (const [key, value] of params.entries()) {
      assignParam(collected, key, value);
    }
    return createFilters(collected);
  }
  if (typeof input.entries === "function") {
    for (const [key, value] of input.entries()) {
      assignParam(collected, key, value);
    }
    return createFilters(collected);
  }
  if (isPlainObject(input)) {
    for (const [key, value] of Object.entries(input)) {
      if (Array.isArray(value)) {
        if (value.length > 0) {
          assignParam(collected, key, value[value.length - 1]);
        }
      } else if (value instanceof Set) {
        const values = Array.from(value);
        if (values.length > 0) {
          assignParam(collected, key, values[values.length - 1]);
        }
      } else {
        assignParam(collected, key, value);
      }
    }
    return createFilters(collected);
  }
  if (Array.isArray(input)) {
    for (const pair of input) {
      if (Array.isArray(pair) && pair.length >= 2) {
        assignParam(collected, pair[0], pair[1]);
      }
    }
    return createFilters(collected);
  }
  return createFilters({});
}

export const parseFilterQuery = parseFilters;
export const filtersFromQuery = parseFilters;

export function createFilterUrlState(filters) {
  const normalized = createFilters(filters);
  const queryString = serializeFilters(normalized);
  const params = {};
  for (const key of FILTER_KEYS) {
    if (normalized[key]) {
      params[FILTER_URL_PARAMS[key]] = normalized[key];
    }
  }
  return {
    filters: normalized,
    queryString,
    query: queryString,
    hashQuery: queryString ? `?${queryString}` : "",
    params,
  };
}

function nodeField(node, names, fallback = "") {
  for (const name of names) {
    if (Object.prototype.hasOwnProperty.call(node, name) && node[name] !== undefined && node[name] !== null) {
      return node[name];
    }
  }
  return fallback;
}

function nodeFreshness(node) {
  const value = nodeField(node, ["freshnessState", "freshness"]);
  if (typeof value === "string") {
    return value.toUpperCase();
  }
  if (isPlainObject(value) && typeof value.state === "string") {
    return value.state.toUpperCase();
  }
  return "";
}

function nodeGate(node) {
  const explicit = nodeField(node, ["gateStatus", "reviewGate", "gate"]);
  if (typeof explicit === "string" && explicit) {
    return explicit.toUpperCase();
  }
  const summary = nodeField(node, ["reviewGateSummary", "review_gate_summary"]);
  if (isPlainObject(summary)) {
    const status = summary.gate_status ?? summary.gateStatus;
    if (typeof status === "string") {
      return status.toUpperCase();
    }
  }
  return "";
}

function nodeSearchText(node) {
  return buildNodeSearchText(node);
}

function getModelNodes(model) {
  if (Array.isArray(model?.nodes)) {
    return model.nodes.filter((node) => isPlainObject(node) && typeof node.id === "string");
  }
  if (isPlainObject(model?.nodeById)) {
    return Object.keys(model.nodeById)
      .sort(cmpCodePoint)
      .map((id) => model.nodeById[id])
      .filter((node) => isPlainObject(node) && typeof node.id === "string");
  }
  return [];
}

function getModelTableRows(model, matchedNodes) {
  if (Array.isArray(model?.tableRows)) {
    return model.tableRows;
  }
  return matchedNodes.map((node) => ({
    nodeId: node.id,
    id: node.id,
    title: node.title || "",
    wave: node.wave || "",
    status: node.status || "UNKNOWN",
    freshness: nodeFreshness(node),
  }));
}

/**
 * Facet counts/options over all nodes in a model (deterministic sort).
 *
 * @param {object} model
 * @returns {object}
 */
export function buildFilterFacets(model) {
  const nodes = getModelNodes(model);
  const counters = {
    status: new Map(),
    freshness: new Map(),
    wave: new Map(),
    agent: new Map(),
    agentProfile: new Map(),
    reviewGate: new Map(),
  };
  const bump = (map, value) => {
    if (typeof value !== "string" || !value) {
      return;
    }
    map.set(value, (map.get(value) || 0) + 1);
  };
  let unassigned = 0;
  for (const node of nodes) {
    bump(counters.status, String(node.status || "UNKNOWN").toUpperCase());
    bump(counters.freshness, nodeFreshness(node));
    const wave = nodeField(node, ["waveId", "wave"]);
    bump(counters.wave, typeof wave === "string" ? wave : "");
    const agent = nodeField(node, ["agent", "assigned_agent", "assignedAgent"]);
    if (typeof agent === "string" && agent) {
      bump(counters.agent, agent);
    } else {
      unassigned += 1;
    }
    bump(
      counters.agentProfile,
      String(nodeField(node, ["agentProfile", "agent_profile"]) || ""),
    );
    bump(counters.reviewGate, nodeGate(node));
  }
  const toList = (map, labelFn) =>
    Array.from(map.keys())
      .sort(cmpCodePoint)
      .map((value) => ({ value, label: labelFn(value), count: map.get(value) }));
  return {
    total: nodes.length,
    status: toList(counters.status, (value) => formatStatusLabel(value)),
    freshness: toList(counters.freshness, (value) => formatStatusLabel(value)),
    wave: toList(counters.wave, (value) => value),
    agent: toList(counters.agent, (value) => value),
    agentProfile: toList(counters.agentProfile, (value) => value),
    reviewGate: toList(counters.reviewGate, (value) => formatStatusLabel(value)),
    unassignedAgents: unassigned,
  };
}

function normalizeModelForFilter(model) {
  const source = isPlainObject(model) ? model : {};
  return source;
}

function nodeMatches(node, filters, tokens, cache) {
  if (filters.status) {
    const status = String(cache.status).toUpperCase();
    if (status !== filters.status) {
      return false;
    }
  }
  if (filters.freshness && cache.freshness !== filters.freshness) {
    return false;
  }
  if (filters.wave && cache.wave !== filters.wave) {
    return false;
  }
  if (filters.agent && cache.agent !== filters.agent) {
    return false;
  }
  if (filters.agentProfile && cache.agentProfile !== filters.agentProfile) {
    return false;
  }
  if (filters.reviewGate && cache.reviewGate !== filters.reviewGate) {
    return false;
  }
  if (tokens.length > 0) {
    for (const token of tokens) {
      if (!cache.haystack.includes(token)) {
        return false;
      }
    }
  }
  return true;
}

/**
 * Apply filters to a DAG model and return synchronized graph/table/chips/counts.
 *
 * @param {object} model model from `buildDagModel`
 * @param {unknown} [filters]
 * @param {{includeFacets?: boolean}} [options]
 * @returns {object}
 */
export function filterWorkflow(model, filters, options = {}) {
  const source = normalizeModelForFilter(model);
  const normalized = createFilters(filters);
  const opts = isPlainObject(options) ? options : {};
  const tokens = normalized.query
    ? normalized.query.toLowerCase().split(/\s+/).filter(Boolean)
    : [];
  const allNodes = getModelNodes(source);
  const allRows = getModelTableRows(source, allNodes);

  const matchedNodes = [];
  const matchedIds = [];
  const matchedSet = new Set();
  const matchedByField = {
    status: {},
    freshness: {},
    wave: {},
    agent: {},
    agentProfile: {},
    reviewGate: {},
  };
  const sourceIds = [];
  for (let index = 0; index < allNodes.length; index += 1) {
    const node = allNodes[index];
    const id = node.id;
    sourceIds.push(id);
    const waveValue = nodeField(node, ["waveId", "wave"]);
    const agentValue = nodeField(node, ["agent", "assigned_agent", "assignedAgent"]);
    const cache = {
      status: String(node.status || "UNKNOWN").toUpperCase(),
      freshness: nodeFreshness(node),
      wave: typeof waveValue === "string" ? waveValue : "",
      agent: typeof agentValue === "string" ? agentValue : "",
      agentProfile: String(nodeField(node, ["agentProfile", "agent_profile"]) || ""),
      reviewGate: nodeGate(node),
      haystack: nodeSearchText(node),
    };
    if (!nodeMatches(node, normalized, tokens, cache)) {
      continue;
    }
    matchedNodes.push(node);
    matchedIds.push(id);
    matchedSet.add(id);
    const bump = (field, value) => {
      if (!value) {
        return;
      }
      matchedByField[field][value] = (matchedByField[field][value] || 0) + 1;
    };
    bump("status", cache.status);
    bump("freshness", cache.freshness);
    bump("wave", cache.wave);
    bump("agent", cache.agent);
    bump("agentProfile", cache.agentProfile);
    bump("reviewGate", cache.reviewGate);
  }
  // Preserve canonical id order even if a model object supplied nodeById only.
  if (!Array.isArray(source.nodes)) {
    const order = new Map(matchedIds.map((id, index) => [id, index]));
    matchedNodes.sort((a, b) => order.get(a.id) - order.get(b.id));
    matchedIds.sort((a, b) => order.get(a) - order.get(b));
  }

  const matchedRows = allRows.filter((row) => {
    const id = row && typeof row.nodeId === "string" ? row.nodeId : row && row.id;
    return matchedSet.has(id);
  });
  const allEdges = Array.isArray(source.edges) ? source.edges : [];
  const matchedEdges = allEdges.filter(
    (edge) =>
      isPlainObject(edge) &&
      matchedSet.has(edge.source) &&
      matchedSet.has(edge.target),
  );
  const visibleWaveIds = new Set();
  for (const node of matchedNodes) {
    const waveValue = nodeField(node, ["waveId", "wave"]);
    if (typeof waveValue === "string" && waveValue) {
      visibleWaveIds.add(waveValue);
    }
  }
  const allWaveEdges = Array.isArray(source.waveEdges) ? source.waveEdges : [];
  const matchedWaveEdges = allWaveEdges.filter(
    (edge) =>
      isPlainObject(edge) &&
      visibleWaveIds.has(edge.source) &&
      visibleWaveIds.has(edge.target),
  );
  const sourceWaves = Array.isArray(source.waves) ? source.waves : [];
  const matchedByWave = new Map();
  for (const node of matchedNodes) {
    const waveValue = nodeField(node, ["waveId", "wave"]);
    if (typeof waveValue === "string" && waveValue) {
      if (!matchedByWave.has(waveValue)) {
        matchedByWave.set(waveValue, []);
      }
      matchedByWave.get(waveValue).push(node.id);
    }
  }
  const filteredWaves = sourceWaves.map((wave) => {
    const laneId = typeof wave.id === "string" ? wave.id : String(wave.id ?? "");
    const visibleTaskIds = matchedByWave.get(laneId) || [];
    const visibleTaskIdSet = new Set(visibleTaskIds);
    const allTaskIds = Array.isArray(wave.task_ids) ? wave.task_ids : [];
    return {
      id: laneId,
      status: wave.status || "UNKNOWN",
      statusLabel: wave.statusLabel || formatStatusLabel(wave.status || "UNKNOWN"),
      isCurrent: Boolean(wave.isCurrent || wave.is_current),
      taskCount: allTaskIds.length,
      matchedCount: visibleTaskIds.length,
      taskIds: visibleTaskIds.slice(),
      hiddenTaskIds: allTaskIds.filter((taskId) => !visibleTaskIdSet.has(taskId)),
      visible: visibleTaskIds.length > 0,
    };
  });

  const totalCount = allNodes.length;
  const matchedCount = matchedNodes.length;
  const hiddenCount = totalCount - matchedCount;
  const noPlan = Boolean(source.noPlan || source.hasPlan === false || source.isEmpty && totalCount === 0);
  const isNoPlanEmpty = noPlan || (totalCount === 0 && !hasActiveFilters(normalized));
  const isFilteredEmpty = matchedCount === 0 && !isNoPlanEmpty;
  const isEmpty = matchedCount === 0;
  const emptyMessage = isEmpty
    ? isNoPlanEmpty
      ? typeof source.emptyMessage === "string" && source.emptyMessage
        ? source.emptyMessage
        : NO_PLAN_EMPTY_MESSAGE
      : FILTERED_EMPTY_MESSAGE
    : null;
  const emptyState = isEmpty
    ? {
        empty: true,
        filtered: isFilteredEmpty,
        noPlan: isNoPlanEmpty,
        message: emptyMessage,
        title: isNoPlanEmpty ? "No plan loaded" : "No matching tasks",
        ariaLive: emptyMessage,
      }
    : { empty: false, filtered: false, noPlan: false, message: null, title: null, ariaLive: null };

  const normalizedForChips = createFilters(normalized);
  const chips = buildFilterChips(normalizedForChips);
  const activeCount = chips.length;
  const queryString = serializeFilters(normalizedForChips);
  const facets = opts.includeFacets === false ? null : buildFilterFacets(source);
  const resultCountLabel =
    totalCount === 0
      ? "0 tasks"
      : activeCount === 0
        ? `${totalCount} task${totalCount === 1 ? "" : "s"}`
        : `${matchedCount} of ${totalCount} task${totalCount === 1 ? "" : "s"}`;
  const summaryText =
    totalCount === 0
      ? noPlan
        ? "No plan is loaded."
        : "No tasks are available."
      : isEmpty
        ? `No tasks match the active filters (${totalCount} total).`
        : activeCount === 0
          ? `Showing all ${totalCount} task${totalCount === 1 ? "" : "s"}.`
          : `Showing ${matchedCount} of ${totalCount} task${totalCount === 1 ? "" : "s"}.`;
  const graph = {
    nodeIds: matchedIds.slice(),
    nodes: matchedNodes.slice(),
    edges: matchedEdges.slice(),
    waveEdges: matchedWaveEdges.slice(),
    waves: filteredWaves,
    visibleNodeIds: matchedIds.slice(),
    hiddenNodeIds: sourceIds.filter((id) => !matchedSet.has(id)),
  };
  const table = {
    rows: matchedRows.slice(),
    rowIds: matchedRows.map((row) => (row && typeof row.nodeId === "string" ? row.nodeId : row && row.id)),
    columns: Array.isArray(source.table?.columns) ? source.table.columns.slice() : [],
    count: matchedRows.length,
    total: allRows.length,
  };
  const url = {
    query: queryString,
    queryString,
    hashQuery: queryString ? `?${queryString}` : "",
    params: Object.fromEntries(
      FILTER_KEYS.filter((key) => normalizedForChips[key]).map((key) => [
        FILTER_URL_PARAMS[key],
        normalizedForChips[key],
      ]),
    ),
  };

  return {
    filters: normalizedForChips,
    activeFilters: chips.map((chip) => ({
      key: chip.key,
      param: chip.param,
      value: chip.value,
      label: chip.label,
      displayValue: chip.displayValue,
    })),
    activeCount,
    hasActiveFilters: activeCount > 0,
    chips,
    facets,
    totalCount,
    matchedCount,
    hiddenCount,
    resultCountLabel,
    resultCount: matchedCount,
    summaryText,
    nodeIds: matchedIds.slice(),
    nodes: matchedNodes.slice(),
    tableRows: matchedRows.slice(),
    edges: matchedEdges.slice(),
    waveEdges: matchedWaveEdges.slice(),
    waves: filteredWaves,
    graph,
    table,
    counts: {
      total: totalCount,
      matched: matchedCount,
      hidden: hiddenCount,
      edges: matchedEdges.length,
      waveEdges: matchedWaveEdges.length,
      visibleWaves: visibleWaveIds.size,
      ...matchedByField,
    },
    isEmpty,
    isFilteredEmpty,
    isNoPlanEmpty,
    emptyMessage,
    emptyState,
    url,
    queryString,
    urlState: url,
  };
}

export const applyFilters = filterWorkflow;
export const filterModel = filterWorkflow;
export const filterDagModel = filterWorkflow;

/**
 * Preserve filter/selection/focus/collapse view state across a data refresh
 * (for example an SSE `state_changed` refetch). Filters are retained even when
 * a value temporarily has no facet matches; selection is never dropped.
 *
 * @param {object} previousState
 * @param {object} nextModel
 * @param {{includeFacets?: boolean}} [options]
 * @returns {object}
 */
export function preserveStateAcrossRefresh(previousState, nextModel, options = {}) {
  const previous = isPlainObject(previousState) ? previousState : {};
  const filters = createFilters(
    previous.filters !== undefined ? previous.filters : previous,
  );
  const selection = Object.prototype.hasOwnProperty.call(previous, "selection")
    ? previous.selection
    : null;
  const result = filterWorkflow(nextModel, filters, options);
  const selectedId =
    typeof selection === "string"
      ? selection
      : isPlainObject(selection)
        ? selection.taskId ?? selection.id ?? selection.nodeId ?? null
        : null;
  const selectionPreserved = true;
  const selectionVisible =
    selectedId === null ? true : new Set(result.nodeIds).has(String(selectedId));
  return {
    model: nextModel,
    filters,
    selection,
    selectionPreserved,
    selectionVisible,
    focus: Object.prototype.hasOwnProperty.call(previous, "focus") ? previous.focus : null,
    collapsed: Object.prototype.hasOwnProperty.call(previous, "collapsed")
      ? previous.collapsed
      : null,
    result,
    preserved: ["filters", "selection", "focus", "collapsed"],
    url: result.url,
  };
}

export const preserveFilterStateAcrossRefresh = preserveStateAcrossRefresh;
export const applyWorkflowRefresh = preserveStateAcrossRefresh;

export { FRESHNESS_STATES };

export default {
  DEFAULT_FILTERS,
  EMPTY_FILTERS,
  FILTERED_EMPTY_MESSAGE,
  FILTER_BUDGET_MS,
  FILTER_KEYS,
  FILTER_LABELS,
  FILTER_SEARCH_FIELDS,
  FILTER_URL_PARAMS,
  NO_PLAN_EMPTY_MESSAGE,
  applyFilters,
  applyWorkflowRefresh,
  buildActiveFilterChips,
  buildFilterChips,
  buildFilterFacets,
  buildNodeSearchText,
  buildSearchText,
  clearFilter,
  clearFilters,
  countActiveFilters,
  createFilterUrlState,
  createFilters,
  emptyFilters,
  filterDagModel,
  filterModel,
  filterWorkflow,
  filtersFromQuery,
  filtersToQueryString,
  hasActiveFilters,
  normalizeFilterState,
  normalizeFilters,
  normalizeSearchText,
  parseFilterQuery,
  parseFilters,
  preserveFilterStateAcrossRefresh,
  preserveStateAcrossRefresh,
  serializeFilterQuery,
  serializeFilters,
  setFilter,
  updateFilter,
};
