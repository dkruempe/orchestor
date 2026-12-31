/**
 * DOM-agnostic workflow filter state and update helpers.
 *
 * Built on top of the pure `filters.mjs` module (T-025): normalizes filter
 * values, derives synchronized result counts/chips/empty-state, parses and
 * serializes URL query state, preserves view/selection/focus/filter state
 * across SSE refreshes and produces polite, coalescible announcement text.
 *
 * This module is pure and deterministic: no DOM, timers, storage, network or
 * mutation of inputs. `workflow-filters.mjs` and the integrated workflow view
 * (T-028) consume these helpers for both DOM rendering and view-state sync.
 */
import {
  FILTER_KEYS,
  FILTER_LABELS,
  FILTER_URL_PARAMS,
  FILTERED_EMPTY_MESSAGE,
  buildFilterChips,
  buildFilterFacets,
  clearFilter,
  clearFilters,
  createFilterUrlState,
  createFilters,
  filterWorkflow,
  parseFilters,
  preserveStateAcrossRefresh,
  serializeFilters,
  updateFilter,
} from "./filters.mjs";
import { formatStatusLabel } from "./format.mjs";

export const FILTER_UI_VERSION = "1.0";
export const WORKFLOW_VIEW_NAME = "workflow";
export const FILTER_UI_UPDATE_BUDGET_MS = 100;
export const FILTER_ANNOUNCEMENT_COALESCE_KEY = "workflow-filters";
export const FILTER_FOCUS_PREFIX = "workflow-filter";
export const FILTER_INPUT_COALESCE_MS = 120;
export const DEFAULT_FILTER_INPUT_DEBOUNCE_MS = FILTER_INPUT_COALESCE_MS;
export const FILTER_SCHEDULER_VERSION = "1.0";
export const FILTER_SEARCH_FIELDS = Object.freeze(["id", "title", "objective"]);

export const FILTER_UI_BUDGET = Object.freeze({
  tasks: 300,
  filterTransformMs: 50,
  uiUpdateMs: FILTER_UI_UPDATE_BUDGET_MS,
  inputCoalesceMs: FILTER_INPUT_COALESCE_MS,
  targetMs: FILTER_UI_UPDATE_BUDGET_MS,
  target: "<100ms",
});
export const FILTER_UI_UPDATE_BUDGET_METADATA = FILTER_UI_BUDGET;

/**
 * Canonical control definitions shared by the filter UI and tests. Order
 * matches `FILTER_KEYS` and `FILTER_LABELS` from `filters.mjs`.
 */
export const FILTER_CONTROL_DEFINITIONS = Object.freeze(
  [
    {
      key: "query",
      param: FILTER_URL_PARAMS.query,
      label: FILTER_LABELS.query,
      kind: "search",
      inputType: "search",
      allLabel: null,
      placeholder: "Search task id, title or objective",
      description: "Matches task id, title and objective. Multiple words are combined with AND.",
    },
    {
      key: "status",
      param: FILTER_URL_PARAMS.status,
      label: FILTER_LABELS.status,
      kind: "select",
      allLabel: "All statuses",
      description: "Filter by exact task status.",
    },
    {
      key: "freshness",
      param: FILTER_URL_PARAMS.freshness,
      label: FILTER_LABELS.freshness,
      kind: "select",
      allLabel: "All freshness states",
      description: "Filter by exact evidence-based freshness state.",
    },
    {
      key: "wave",
      param: FILTER_URL_PARAMS.wave,
      label: FILTER_LABELS.wave,
      kind: "select",
      allLabel: "All waves",
      description: "Filter by exact wave id.",
    },
    {
      key: "agent",
      param: FILTER_URL_PARAMS.agent,
      label: FILTER_LABELS.agent,
      kind: "select",
      allLabel: "All agents",
      description: "Filter by exact assigned agent (including overrides).",
    },
    {
      key: "agentProfile",
      param: FILTER_URL_PARAMS.agentProfile,
      label: FILTER_LABELS.agentProfile,
      kind: "select",
      allLabel: "All agent profiles",
      description: "Filter by exact planned agent profile.",
    },
    {
      key: "reviewGate",
      param: FILTER_URL_PARAMS.reviewGate,
      label: FILTER_LABELS.reviewGate,
      kind: "select",
      allLabel: "All review gates",
      description: "Filter by exact derived review-gate status.",
    },
  ].map((definition) => Object.freeze(definition)),
);

export const FILTER_SELECT_KEYS = Object.freeze(
  FILTER_CONTROL_DEFINITIONS.filter((definition) => definition.kind === "select").map(
    (definition) => definition.key,
  ),
);

const CONTROL_BY_KEY = new Map(
  FILTER_CONTROL_DEFINITIONS.map((definition) => [definition.key, definition]),
);

const FILTER_KEY_ALIASES = Object.freeze({
  query: "query",
  q: "query",
  search: "query",
  status: "status",
  freshness: "freshness",
  freshness_state: "freshness",
  freshnessstate: "freshness",
  wave: "wave",
  agent: "agent",
  assigned_agent: "agent",
  assignedagent: "agent",
  agent_profile: "agentProfile",
  agentprofile: "agentProfile",
  profile: "agentProfile",
  gate: "reviewGate",
  review_gate: "reviewGate",
  reviewgate: "reviewGate",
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

function cloneValue(value, seen = new WeakMap()) {
  if (Array.isArray(value)) {
    if (seen.has(value)) {
      return seen.get(value);
    }
    const out = [];
    seen.set(value, out);
    for (const item of value) {
      out.push(cloneValue(item, seen));
    }
    return out;
  }
  if (value instanceof Date) {
    return new Date(value.getTime());
  }
  if (isPlainObject(value)) {
    if (seen.has(value)) {
      return seen.get(value);
    }
    const out = {};
    seen.set(value, out);
    for (const [key, item] of Object.entries(value)) {
      out[key] = cloneValue(item, seen);
    }
    return out;
  }
  return value;
}

function deepEqual(left, right) {
  if (Object.is(left, right)) {
    return true;
  }
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
      return false;
    }
    for (let index = 0; index < left.length; index += 1) {
      if (!deepEqual(left[index], right[index])) {
        return false;
      }
    }
    return true;
  }
  if (left instanceof Date || right instanceof Date) {
    return left instanceof Date && right instanceof Date && left.getTime() === right.getTime();
  }
  if (isPlainObject(left) && isPlainObject(right)) {
    const leftKeys = Object.keys(left);
    const rightKeys = Object.keys(right);
    if (leftKeys.length !== rightKeys.length) {
      return false;
    }
    for (const key of leftKeys) {
      if (!Object.prototype.hasOwnProperty.call(right, key)) {
        return false;
      }
      if (!deepEqual(left[key], right[key])) {
        return false;
      }
    }
    return true;
  }
  return false;
}

function resolveSchedulerNow(options) {
  const opts = isPlainObject(options) ? options : {};
  if (typeof opts.now === "function") {
    return opts.now;
  }
  if (typeof opts.clock === "function") {
    return opts.clock;
  }
  if (isPlainObject(opts.clock) && typeof opts.clock.now === "function") {
    return () => opts.clock.now();
  }
  if (
    typeof globalThis !== "undefined" &&
    globalThis.performance &&
    typeof globalThis.performance.now === "function"
  ) {
    return () => globalThis.performance.now();
  }
  return () => Date.now();
}

function resolveSchedulerTimers(options) {
  const opts = isPlainObject(options) ? options : {};
  const timerApi = isPlainObject(opts.timer) ? opts.timer : {};
  let setTimeoutFn = null;
  if (typeof opts.setTimeout === "function") {
    setTimeoutFn = opts.setTimeout;
  } else if (typeof timerApi.setTimeout === "function") {
    setTimeoutFn = timerApi.setTimeout.bind(timerApi);
  } else if (typeof globalThis !== "undefined" && typeof globalThis.setTimeout === "function") {
    setTimeoutFn = (fn, ms) => globalThis.setTimeout(fn, ms);
  }
  let clearTimeoutFn = null;
  if (typeof opts.clearTimeout === "function") {
    clearTimeoutFn = opts.clearTimeout;
  } else if (typeof timerApi.clearTimeout === "function") {
    clearTimeoutFn = timerApi.clearTimeout.bind(timerApi);
  } else if (
    typeof globalThis !== "undefined" &&
    typeof globalThis.clearTimeout === "function"
  ) {
    clearTimeoutFn = (id) => globalThis.clearTimeout(id);
  }
  return { setTimeoutFn, clearTimeoutFn };
}

/**
 * Deterministic coalescing/debounce scheduler for rapid filter input updates.
 *
 * The returned object exposes `schedule`, `scheduleFilter` (alias),
 * `applyNow`, `flush`, `cancel`, `isPending`, `getPendingRequest`,
 * `getSnapshot` and `dispose`. `setTimeout`/`clearTimeout`/`now`/`clock` and
 * `apply`/`merge` are injectable so tests can drive timers/clock manually.
 * It never references DOM, storage or network APIs.
 *
 * @param {object} [options]
 * @returns {object}
 */
export function createFilterInputScheduler(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const rawDelay =
    opts.delayMs !== undefined
      ? Number(opts.delayMs)
      : opts.debounceMs !== undefined
        ? Number(opts.debounceMs)
        : FILTER_INPUT_COALESCE_MS;
  const delayMs = Number.isFinite(rawDelay) ? Math.max(0, Math.floor(rawDelay)) : FILTER_INPUT_COALESCE_MS;
  const now = resolveSchedulerNow(opts);
  const { setTimeoutFn, clearTimeoutFn } = resolveSchedulerTimers(opts);
  const mergeFn = typeof opts.merge === "function" ? opts.merge : (previous, next) => next;
  const applyFn = typeof opts.apply === "function" ? opts.apply : null;

  let pending = null;
  let tokenCounter = 0;
  let disposed = false;
  const stats = {
    scheduleCount: 0,
    coalesceCount: 0,
    appliedCount: 0,
    cancelledCount: 0,
    flushCount: 0,
    lastScheduledAt: null,
    lastAppliedAt: null,
    lastWaitMs: null,
    lastApplyMs: null,
    lastTiming: null,
    lastError: null,
  };

  function safeNow() {
    try {
      const value = Number(now());
      return Number.isFinite(value) ? value : 0;
    } catch {
      return 0;
    }
  }

  function clearEntryTimer(entry) {
    if (!entry) {
      return;
    }
    if (
      entry.timerId !== null &&
      entry.timerId !== undefined &&
      typeof clearTimeoutFn === "function"
    ) {
      try {
        clearTimeoutFn(entry.timerId);
      } catch {
        // Clearing a stale timer is best effort.
      }
    }
    entry.timerId = null;
  }

  function snapshot() {
    return {
      version: FILTER_SCHEDULER_VERSION,
      delayMs,
      disposed,
      pending: pending !== null,
      pendingCoalesced: pending ? pending.coalescedCount : 0,
      scheduledAt: pending ? pending.scheduledAt : null,
      timerArmed: Boolean(
        pending && pending.timerId !== null && pending.timerId !== undefined,
      ),
      scheduleCount: stats.scheduleCount,
      coalesceCount: stats.coalesceCount,
      appliedCount: stats.appliedCount,
      cancelledCount: stats.cancelledCount,
      flushCount: stats.flushCount,
      lastScheduledAt: stats.lastScheduledAt,
      lastAppliedAt: stats.lastAppliedAt,
      lastWaitMs: stats.lastWaitMs,
      lastApplyMs: stats.lastApplyMs,
      lastTiming: stats.lastTiming ? cloneValue(stats.lastTiming) : null,
      lastError: stats.lastError,
    };
  }

  function applyEntry(entry, reason) {
    const firedAt = safeNow();
    const waitMs = Math.max(0, firedAt - entry.scheduledAt);
    const applyStartedAt = safeNow();
    let result = null;
    let error = null;
    try {
      result = applyFn
        ? applyFn(entry.request, {
            reason,
            scheduledAt: entry.scheduledAt,
            firedAt,
            waitMs,
            coalescedCount: entry.coalescedCount,
          })
        : null;
    } catch (err) {
      error = err;
    }
    const appliedAt = safeNow();
    const applyMs = Math.max(0, appliedAt - applyStartedAt);
    stats.appliedCount += 1;
    stats.lastAppliedAt = appliedAt;
    stats.lastWaitMs = waitMs;
    stats.lastApplyMs = applyMs;
    stats.lastError = error ? String(error && error.message ? error.message : error) : null;
    const timing = {
      reason,
      delayMs,
      scheduledAt: entry.scheduledAt,
      firedAt,
      appliedAt,
      waitedMs: waitMs,
      applyMs,
      coalescedCount: entry.coalescedCount,
    };
    stats.lastTiming = timing;
    return {
      applied: error === null,
      error,
      result,
      request: entry.request,
      timing,
    };
  }

  function arm(entry) {
    if (disposed) {
      return;
    }
    if (typeof setTimeoutFn !== "function") {
      entry.timerId = null;
      return;
    }
    const token = entry.token;
    let timerId = null;
    try {
      timerId = setTimeoutFn(() => {
        if (disposed) {
          return;
        }
        if (!pending || pending !== entry || pending.token !== token) {
          return;
        }
        pending.timerId = null;
        pending = null;
        tokenCounter += 1;
        applyEntry(entry, "timer");
      }, delayMs);
    } catch {
      timerId = null;
    }
    if (pending === entry && entry.token === token) {
      entry.timerId = timerId;
    }
  }

  function schedule(request) {
    if (disposed) {
      return { scheduled: false, disposed: true, ...snapshot() };
    }
    const previous = pending;
    if (previous) {
      clearEntryTimer(previous);
      stats.coalesceCount += 1;
    } else {
      stats.scheduleCount += 1;
    }
    let merged = request;
    if (previous && typeof mergeFn === "function") {
      try {
        merged = mergeFn(previous.request, request);
      } catch {
        merged = request;
      }
    }
    const scheduledAt = safeNow();
    stats.lastScheduledAt = scheduledAt;
    const entry = {
      request: merged,
      token: ++tokenCounter,
      scheduledAt,
      coalescedCount: previous ? previous.coalescedCount + 1 : 0,
      timerId: null,
    };
    pending = entry;
    arm(entry);
    return {
      scheduled: true,
      coalesced: Boolean(previous),
      delayMs,
      scheduledAt,
      pendingCoalesced: entry.coalescedCount,
      ...snapshot(),
    };
  }

  function flushInternal(reason) {
    if (disposed) {
      return { applied: false, flushed: false, reason, timing: null, ...snapshot() };
    }
    if (!pending) {
      return { applied: false, flushed: false, reason, timing: null, ...snapshot() };
    }
    const entry = pending;
    clearEntryTimer(entry);
    pending = null;
    tokenCounter += 1;
    stats.flushCount += 1;
    const outcome = applyEntry(entry, reason);
    return {
      ...outcome,
      flushed: outcome.applied,
      pending: false,
      ...snapshot(),
      request: outcome.request,
      timing: outcome.timing,
    };
  }

  function flush() {
    return flushInternal("flush");
  }

  function applyNow(request) {
    if (disposed) {
      return { applied: false, pushed: false, ...snapshot() };
    }
    if (request !== undefined) {
      const hadPending = pending !== null;
      if (pending) {
        clearEntryTimer(pending);
        pending = null;
        tokenCounter += 1;
        stats.cancelledCount += 1;
      }
      const entry = {
        request,
        token: ++tokenCounter,
        scheduledAt: safeNow(),
        coalescedCount: 0,
        timerId: null,
      };
      const outcome = applyEntry(entry, "applyNow");
      return {
        ...outcome,
        appliedImmediate: true,
        cancelledPending: hadPending,
        pending: false,
        ...snapshot(),
        request: outcome.request,
        timing: outcome.timing,
      };
    }
    if (!pending) {
      return { applied: false, flushed: false, reason: "applyNow", timing: null, ...snapshot() };
    }
    return flushInternal("applyNow");
  }

  function cancel() {
    if (!pending) {
      return { cancelled: false, pending: false, ...snapshot() };
    }
    clearEntryTimer(pending);
    pending = null;
    tokenCounter += 1;
    stats.cancelledCount += 1;
    return { cancelled: true, pending: false, ...snapshot() };
  }

  function dispose() {
    const hadPending = pending !== null;
    disposed = true;
    if (pending) {
      clearEntryTimer(pending);
      pending = null;
      tokenCounter += 1;
      stats.cancelledCount += 1;
    }
    return { cancelled: hadPending, disposed: true, pending: false, ...snapshot() };
  }

  function isPending() {
    return pending !== null;
  }

  function getPendingRequest() {
    return pending ? cloneValue(pending.request) : null;
  }

  return {
    delayMs,
    schedule,
    scheduleFilter: schedule,
    applyNow,
    flush,
    cancel,
    dispose,
    isPending,
    getPendingRequest,
    getSnapshot: snapshot,
  };
}

export function schedule(scheduler, request) {
  if (!scheduler || typeof scheduler.schedule !== "function") {
    throw new TypeError("schedule requires a filter input scheduler");
  }
  return scheduler.schedule(request);
}

export function scheduleFilter(scheduler, request) {
  if (!scheduler || typeof scheduler.scheduleFilter !== "function") {
    throw new TypeError("scheduleFilter requires a filter input scheduler");
  }
  return scheduler.scheduleFilter(request);
}

export function applyNow(scheduler, request) {
  if (!scheduler || typeof scheduler.applyNow !== "function") {
    throw new TypeError("applyNow requires a filter input scheduler");
  }
  return scheduler.applyNow(request);
}

export function flush(scheduler) {
  if (!scheduler || typeof scheduler.flush !== "function") {
    throw new TypeError("flush requires a filter input scheduler");
  }
  return scheduler.flush();
}

export function cancel(scheduler) {
  if (!scheduler || typeof scheduler.cancel !== "function") {
    throw new TypeError("cancel requires a filter input scheduler");
  }
  return scheduler.cancel();
}

function normalizeRevision(value) {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function normalizeProjectId(value) {
  if (typeof value !== "string" || !value.trim()) {
    return null;
  }
  const trimmed = value.trim();
  return trimmed.length > 128 ? trimmed.slice(0, 128) : trimmed;
}

function normalizeView(value) {
  return typeof value === "string" && value.trim() ? value.trim() : WORKFLOW_VIEW_NAME;
}

function sanitizeAnnouncement(text, maxLength = 240) {
  if (text === null || text === undefined) {
    return "";
  }
  let value = String(text).replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
  if (value.length > maxLength) {
    value = `${value.slice(0, Math.max(0, maxLength - 3))}...`;
  }
  return value;
}

export function canonicalFilterKey(key) {
  if (typeof key !== "string" || !key.trim()) {
    return null;
  }
  if (FILTER_KEYS.includes(key)) {
    return key;
  }
  const normalized = key.trim().toLowerCase();
  return FILTER_KEY_ALIASES[normalized] || null;
}

function selectionKey(selection) {
  if (typeof selection === "string" && selection) {
    return selection;
  }
  if (isPlainObject(selection)) {
    for (const field of ["taskId", "id", "nodeId", "task_id"]) {
      if (typeof selection[field] === "string" && selection[field]) {
        return selection[field];
      }
    }
  }
  return null;
}

export function filterControlFocusKey(key) {
  const canonical = canonicalFilterKey(key) || String(key || "");
  return `${FILTER_FOCUS_PREFIX}:${canonical}`;
}

export function filterChipFocusKey(key) {
  const canonical = canonicalFilterKey(key) || String(key || "");
  return `${FILTER_FOCUS_PREFIX}:chip:${canonical}`;
}

export const CLEAR_ALL_FOCUS_KEY = `${FILTER_FOCUS_PREFIX}:clear-all`;

/**
 * Decorate active-filter chips with DOM focus keys and removal metadata.
 *
 * @param {unknown} filters
 * @returns {Array<object>}
 */
export function buildFilterUiChips(filters) {
  const normalized = createFilters(filters);
  return buildFilterChips(normalized).map((chip) => ({
    key: chip.key,
    param: chip.param,
    value: chip.value,
    label: chip.label,
    displayValue: chip.displayValue,
    text: chip.text,
    ariaLabel: chip.ariaLabel,
    removeLabel: chip.ariaLabel,
    removeAction: { ...chip.removeAction },
    removable: true,
    focusKey: filterChipFocusKey(chip.key),
  }));
}

export const getActiveFilterChips = buildFilterUiChips;

/**
 * Build ordered, deterministic select-option metadata for the filter controls.
 * Uses model facets when available and always includes the current filter
 * value so a persisted/URL filter that currently has zero matches stays
 * visible and removable.
 *
 * @param {unknown} source filter state, filter result or DAG model
 * @param {unknown} [filtersOverride]
 * @returns {object}
 */
export function buildFilterControlOptions(source, filtersOverride) {
  const src = isPlainObject(source) ? source : {};
  let filters;
  if (filtersOverride !== undefined) {
    filters = createFilters(filtersOverride);
  } else if (isPlainObject(src.filters)) {
    filters = createFilters(src.filters);
  } else {
    filters = createFilters({});
  }
  let facets = null;
  if (isPlainObject(src.facets)) {
    facets = src.facets;
  } else if (isPlainObject(src.result) && isPlainObject(src.result.facets)) {
    facets = src.result.facets;
  } else if (src.model && (Array.isArray(src.model.nodes) || isPlainObject(src.model.nodeById))) {
    facets = buildFilterFacets(src.model);
  } else if (Array.isArray(src.nodes) || isPlainObject(src.nodeById)) {
    facets = buildFilterFacets(src);
  }

  const result = {};
  for (const key of FILTER_SELECT_KEYS) {
    const definition = CONTROL_BY_KEY.get(key);
    const current = filters[key] || "";
    const byValue = new Map();
    const facetList = facets && Array.isArray(facets[key]) ? facets[key] : [];
    for (const entry of facetList) {
      if (!isPlainObject(entry) || typeof entry.value !== "string" || !entry.value) {
        continue;
      }
      const label =
        typeof entry.label === "string" && entry.label
          ? entry.label
          : key === "agent" || key === "agentProfile" || key === "wave"
            ? entry.value
            : formatStatusLabel(entry.value);
      byValue.set(entry.value, {
        value: entry.value,
        label,
        count: typeof entry.count === "number" && Number.isFinite(entry.count) ? entry.count : 0,
      });
    }
    if (current && !byValue.has(current)) {
      byValue.set(current, {
        value: current,
        label:
          key === "agent" || key === "agentProfile" || key === "wave"
            ? current
            : formatStatusLabel(current),
        count: 0,
      });
    }
    const options = Array.from(byValue.values())
      .sort((left, right) => cmpCodePoint(left.value, right.value))
      .map((entry) => ({
        ...entry,
        selected: entry.value === current,
      }));
    result[key] = {
      key,
      param: definition.param,
      label: definition.label,
      allLabel: definition.allLabel,
      all: {
        value: "",
        label: definition.allLabel,
        selected: current === "",
      },
      options,
    };
  }
  return result;
}

export const getFilterControlOptions = buildFilterControlOptions;

function emptyCounts() {
  return { total: 0, matched: 0, hidden: 0, edges: 0, waveEdges: 0, visibleWaves: 0 };
}

function composeFilterState(base, overrides = {}) {
  const prev = isPlainObject(base) ? base : {};
  const opts = isPlainObject(overrides) ? overrides : {};
  const filters = createFilters(
    Object.prototype.hasOwnProperty.call(opts, "filters") ? opts.filters : prev.filters,
  );
  const model = Object.prototype.hasOwnProperty.call(opts, "model")
    ? opts.model
    : (prev.model === undefined ? null : prev.model);
  let result = null;
  if (Object.prototype.hasOwnProperty.call(opts, "result")) {
    result = opts.result === undefined ? null : opts.result;
  } else if (model) {
    result = filterWorkflow(model, filters, {
      includeFacets: opts.includeFacets !== false,
    });
  }

  const chips = buildFilterUiChips(filters);
  const urlState = createFilterUrlState(filters);
  const selection = cloneValue(
    Object.prototype.hasOwnProperty.call(opts, "selection")
      ? opts.selection
      : prev.selection === undefined
        ? null
        : prev.selection,
  );
  const focus = cloneValue(
    Object.prototype.hasOwnProperty.call(opts, "focus")
      ? opts.focus
      : prev.focus === undefined
        ? null
        : prev.focus,
  );
  const collapsed = cloneValue(
    Object.prototype.hasOwnProperty.call(opts, "collapsed")
      ? opts.collapsed
      : prev.collapsed === undefined
        ? null
        : prev.collapsed,
  );
  const revision = normalizeRevision(
    Object.prototype.hasOwnProperty.call(opts, "revision") ? opts.revision : prev.revision,
  );
  const projectId = normalizeProjectId(
    Object.prototype.hasOwnProperty.call(opts, "projectId") ? opts.projectId : prev.projectId,
  );
  const view = normalizeView(
    Object.prototype.hasOwnProperty.call(opts, "view") ? opts.view : prev.view,
  );
  const lastRefresh = Object.prototype.hasOwnProperty.call(opts, "refreshInfo")
    ? opts.refreshInfo
    : (prev.lastRefresh || null);
  const refreshInfo = isPlainObject(lastRefresh) ? cloneValue(lastRefresh) : null;

  const totalCount = result ? result.totalCount : 0;
  const matchedCount = result ? result.matchedCount : 0;
  const hiddenCount = result ? result.hiddenCount : 0;
  const isEmpty = result ? Boolean(result.isEmpty) : false;
  const isFilteredEmpty = result ? Boolean(result.isFilteredEmpty) : false;
  const isNoPlanEmpty = result ? Boolean(result.isNoPlanEmpty) : false;
  const emptyMessage = result ? result.emptyMessage : null;
  const emptyState = result
    ? cloneValue(result.emptyState)
    : {
        empty: false,
        filtered: false,
        noPlan: false,
        message: null,
        title: null,
        ariaLive: null,
      };
  const selectedId = selectionKey(selection);
  const selectionVisible = result
    ? selectedId === null || new Set(result.nodeIds).has(String(selectedId))
    : true;
  const filtersPreserved = refreshInfo ? Boolean(refreshInfo.filtersPreserved) : true;
  const selectionPreserved = refreshInfo ? Boolean(refreshInfo.selectionPreserved) : true;
  const focusPreserved = refreshInfo ? Boolean(refreshInfo.focusPreserved) : true;
  const collapsedPreserved = refreshInfo ? Boolean(refreshInfo.collapsedPreserved) : true;
  const viewPreserved = refreshInfo ? Boolean(refreshInfo.viewPreserved) : true;

  const state = {
    version: FILTER_UI_VERSION,
    projectId,
    view,
    model: model || null,
    hasModel: Boolean(model),
    filters,
    queryString: urlState.queryString,
    query: urlState.queryString,
    url: {
      query: urlState.queryString,
      queryString: urlState.queryString,
      hashQuery: urlState.hashQuery,
      params: cloneValue(urlState.params),
    },
    urlState: cloneValue(urlState),
    chips,
    activeFilters: chips.map((chip) => ({
      key: chip.key,
      param: chip.param,
      value: chip.value,
      label: chip.label,
      displayValue: chip.displayValue,
      text: chip.text,
    })),
    activeCount: chips.length,
    hasActiveFilters: chips.length > 0,
    activeFilterKeys: chips.map((chip) => chip.key),
    result: result || null,
    facets: result && result.facets ? cloneValue(result.facets) : null,
    totalCount,
    matchedCount,
    hiddenCount,
    resultCount: matchedCount,
    resultCountLabel: result ? result.resultCountLabel : "0 tasks",
    summaryText: result ? result.summaryText : "",
    counts: result ? cloneValue(result.counts) : emptyCounts(),
    isEmpty,
    isFilteredEmpty,
    isNoPlanEmpty,
    emptyMessage,
    emptyState,
    selection,
    selectionVisible,
    selectionPreserved,
    focus,
    focusPreserved,
    collapsed,
    collapsedPreserved,
    filtersPreserved,
    viewPreserved,
    preserved: refreshInfo && Array.isArray(refreshInfo.preserved)
      ? refreshInfo.preserved.slice()
      : ["filters", "selection", "focus", "collapsed", "view"],
    lastRefresh: refreshInfo,
    revision,
    lastChange: null,
    announcementText: typeof prev.announcementText === "string" ? prev.announcementText : "",
    announcement: isPlainObject(prev.announcement)
      ? cloneValue(prev.announcement)
      : {
          text: "",
          coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY,
          kind: "filter",
          shouldAnnounce: false,
        },
    budget: { ...FILTER_UI_BUDGET },
  };

  if (Object.prototype.hasOwnProperty.call(opts, "change")) {
    const change = isPlainObject(opts.change) ? cloneValue(opts.change) : opts.change;
    const text = buildFilterAnnouncementText(state, change);
    state.lastChange = change;
    state.announcementText = text;
    state.announcement = {
      text,
      coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY,
      kind: "filter",
      shouldAnnounce: Boolean(text),
      change,
    };
  }
  return state;
}

/**
 * Create a normalized workflow filter UI state.
 *
 * @param {object} [initial]
 * @returns {object}
 */
export function createFilterUiState(initial = {}) {
  const src = isPlainObject(initial) ? initial : {};
  let filters;
  if (src.filters !== undefined) {
    filters = createFilters(src.filters);
  } else if (src.filterQuery !== undefined) {
    filters = parseFilters(src.filterQuery);
  } else if (src.queryString !== undefined) {
    filters = parseFilters(src.queryString);
  } else if (src.urlQuery !== undefined) {
    filters = parseFilters(src.urlQuery);
  } else if (isPlainObject(src.url) && typeof src.url.queryString === "string") {
    filters = parseFilters(src.url.queryString);
  } else {
    filters = createFilters({});
  }
  const base = {
    projectId: src.projectId === undefined ? null : src.projectId,
    view: src.view === undefined ? WORKFLOW_VIEW_NAME : src.view,
    filters,
    model: src.model === undefined ? null : src.model,
    selection: src.selection === undefined ? null : src.selection,
    focus: src.focus === undefined ? null : src.focus,
    collapsed: src.collapsed === undefined ? null : src.collapsed,
    revision: src.revision === undefined ? null : src.revision,
  };
  const overrides = {
    filters,
    model: base.model,
    selection: base.selection,
    focus: base.focus,
    collapsed: base.collapsed,
    revision: base.revision,
    projectId: base.projectId,
    view: base.view,
    includeFacets: src.includeFacets !== false,
  };
  if (Object.prototype.hasOwnProperty.call(src, "result")) {
    overrides.result = src.result;
  }
  if (src.lastRefresh !== undefined) {
    overrides.refreshInfo = src.lastRefresh;
  }
  return composeFilterState(base, overrides);
}

export const createState = createFilterUiState;
export const normalizeFilterUiState = createFilterUiState;

/**
 * Replace all active filters (from a filter object, URL query string or hash).
 *
 * @param {object} state
 * @param {unknown} filtersOrQuery
 * @param {object} [options]
 * @returns {object}
 */
export function setFilterUiValues(state, filtersOrQuery, options = {}) {
  const prev = isPlainObject(state) ? state : createFilterUiState(state);
  const opts = isPlainObject(options) ? options : {};
  let nextFilters;
  if (typeof filtersOrQuery === "string") {
    nextFilters = parseFilters(filtersOrQuery);
  } else if (isPlainObject(filtersOrQuery) && isPlainObject(filtersOrQuery.filters)) {
    nextFilters = createFilters(filtersOrQuery.filters);
  } else {
    nextFilters = createFilters(filtersOrQuery);
  }
  if (deepEqual(prev.filters, nextFilters)) {
    return prev;
  }
  const change = opts.change || { type: "set-all" };
  return composeFilterState(prev, {
    filters: nextFilters,
    change,
    includeFacets: opts.includeFacets,
  });
}

export const setFilterValues = setFilterUiValues;

/**
 * Update one filter value (canonical key or URL alias). Returns the previous
 * state unchanged when the normalized value is identical.
 */
export function updateFilterUiValue(state, key, value, options = {}) {
  const prev = isPlainObject(state) ? state : createFilterUiState(state);
  const opts = isPlainObject(options) ? options : {};
  const canonical = canonicalFilterKey(key);
  if (!canonical) {
    return prev;
  }
  const nextFilters = updateFilter(prev.filters, canonical, value);
  if (deepEqual(prev.filters, nextFilters)) {
    return prev;
  }
  const change = opts.change || {
    type: "set",
    key: canonical,
    value: nextFilters[canonical],
  };
  return composeFilterState(prev, {
    filters: nextFilters,
    change,
    includeFacets: opts.includeFacets,
  });
}

export const updateFilterValue = updateFilterUiValue;
export const updateFilterState = updateFilterUiValue;
export const applyFilterChange = updateFilterUiValue;
export const setFilterValue = updateFilterUiValue;

/**
 * Remove one active filter value.
 */
export function removeFilterUiValue(state, key, options = {}) {
  const prev = isPlainObject(state) ? state : createFilterUiState(state);
  const opts = isPlainObject(options) ? options : {};
  const canonical = canonicalFilterKey(key);
  if (!canonical) {
    return prev;
  }
  const nextFilters = clearFilter(prev.filters, canonical);
  if (deepEqual(prev.filters, nextFilters)) {
    return prev;
  }
  const change = opts.change || { type: "remove", key: canonical };
  return composeFilterState(prev, {
    filters: nextFilters,
    change,
    includeFacets: opts.includeFacets,
  });
}

export const removeFilterValue = removeFilterUiValue;
export const clearFilterValue = removeFilterUiValue;
export const clearFilterState = removeFilterUiValue;

/**
 * Clear every active filter.
 */
export function clearAllFilterValues(state, options = {}) {
  const prev = isPlainObject(state) ? state : createFilterUiState(state);
  const opts = isPlainObject(options) ? options : {};
  const nextFilters = clearFilters();
  if (deepEqual(prev.filters, nextFilters)) {
    return prev;
  }
  const change = opts.change || { type: "clear-all" };
  return composeFilterState(prev, {
    filters: nextFilters,
    change,
    includeFacets: opts.includeFacets,
  });
}

export const clearAllFiltersState = clearAllFilterValues;
export const clearAllFilterUiState = clearAllFilterValues;

/**
 * Update view/selection/focus/revision metadata without changing filters or
 * recomputing a loaded workflow result.
 */
export function updateFilterUiMetadata(state, patch = {}) {
  const prev = isPlainObject(state) ? state : createFilterUiState(state);
  const safePatch = isPlainObject(patch) ? patch : {};
  const overrides = {
    filters: prev.filters,
    model: Object.prototype.hasOwnProperty.call(safePatch, "model") ? safePatch.model : prev.model,
  };
  if (!Object.prototype.hasOwnProperty.call(safePatch, "model")) {
    overrides.result = prev.result;
  }
  for (const field of ["selection", "focus", "collapsed", "revision", "projectId", "view"]) {
    if (Object.prototype.hasOwnProperty.call(safePatch, field)) {
      overrides[field] = safePatch[field];
    }
  }
  if (Object.prototype.hasOwnProperty.call(safePatch, "lastRefresh")) {
    overrides.refreshInfo = safePatch.lastRefresh;
  }
  return composeFilterState(prev, overrides);
}

export const updateFilterUiState = updateFilterUiMetadata;

function buildPreservedMetadata(prev, filters, preserved, refreshOptions = {}) {
  const opts = isPlainObject(refreshOptions) ? refreshOptions : {};
  return {
    selectionPreserved: true,
    selectionVisible: preserved.selectionVisible,
    filtersPreserved: deepEqual(prev.filters, filters),
    selectionBefore: cloneValue(prev.selection),
    focusBefore: cloneValue(prev.focus),
    collapsedBefore: cloneValue(prev.collapsed),
    focusPreserved: true,
    collapsedPreserved: deepEqual(prev.collapsed, preserved.collapsed),
    viewPreserved: true,
    selectionAfter: cloneValue(preserved.selection),
    focusAfter: cloneValue(preserved.focus),
    revision: opts.revision === undefined ? prev.revision : normalizeRevision(opts.revision),
    preserved: ["filters", "selection", "focus", "collapsed", "view"],
  };
}

/**
 * Apply a refreshed workflow model (for example after an SSE `state_changed`
 * refetch) while preserving filters, selection, focus, collapsed state and
 * view context. Focus metadata is preserved even when the selected task is
 * temporarily hidden by the active filters.
 *
 * @param {object} previousState
 * @param {object} nextModel
 * @param {object} [options]
 * @returns {object}
 */
export function refreshFilterUiState(previousState, nextModel, options = {}) {
  const prev = isPlainObject(previousState) ? previousState : createFilterUiState(previousState);
  const opts = isPlainObject(options) ? options : {};
  const filters = createFilters(prev.filters);
  const preserved = preserveStateAcrossRefresh(
    {
      filters,
      selection: prev.selection,
      focus: prev.focus,
      collapsed: prev.collapsed,
    },
    nextModel,
    { includeFacets: opts.includeFacets !== false },
  );
  const metadata = buildPreservedMetadata(prev, filters, preserved, opts);
  const revision = opts.revision !== undefined ? opts.revision : prev.revision;
  const selection = opts.selection !== undefined ? opts.selection : preserved.selection;
  const focus = opts.focus !== undefined ? opts.focus : preserved.focus;
  const collapsed = opts.collapsed !== undefined ? opts.collapsed : preserved.collapsed;
  const change = opts.change || { type: "refresh" };
  return composeFilterState(prev, {
    filters,
    model: nextModel,
    result: preserved.result,
    selection,
    focus,
    collapsed,
    revision,
    refreshInfo: metadata,
    change,
    includeFacets: opts.includeFacets,
  });
}

export const refreshFilterState = refreshFilterUiState;
export const updateFilterUiModel = refreshFilterUiState;
export const applyWorkflowRefreshToFilterState = refreshFilterUiState;

/**
 * Parse a URL/hash/query string into canonical filter state and URL pieces.
 *
 * @param {unknown} input
 * @returns {object}
 */
export function parseFilterUrl(input) {
  let raw = "";
  if (typeof input === "string") {
    raw = input.trim();
  } else if (input && typeof input === "object") {
    if (typeof input.hash === "string") {
      raw = input.hash.trim();
    } else if (typeof input.search === "string") {
      raw = input.search.trim();
    } else if (typeof input.url === "string") {
      raw = input.url.trim();
    }
  }
  let base = "";
  let queryText = raw;
  const questionIndex = raw.indexOf("?");
  const looksLikeRouteOrUrl =
    raw.startsWith("#") || raw.startsWith("/") || /^[a-z][a-z0-9+.-]*:\/\//i.test(raw);
  if (looksLikeRouteOrUrl) {
    if (questionIndex >= 0) {
      base = raw.slice(0, questionIndex);
      queryText = raw.slice(questionIndex + 1);
    } else {
      base = raw;
      queryText = "";
    }
  } else if (raw.startsWith("?")) {
    queryText = raw.slice(1);
  } else if (questionIndex >= 0) {
    queryText = raw.slice(questionIndex + 1);
  }
  const filters = parseFilters(queryText);
  const urlState = createFilterUrlState(filters);
  return {
    base,
    baseHash: base,
    routeHash: base,
    filters,
    queryString: urlState.queryString,
    hashQuery: urlState.hashQuery,
    params: cloneValue(urlState.params),
    urlState: cloneValue(urlState),
  };
}

/**
 * Serialize filters onto a base hash/URL (without a leading question mark or
 * with one when options.leadingQuestionMark is true for the query fragment).
 *
 * @param {string} base
 * @param {unknown} filtersOrState
 * @param {{leadingQuestionMark?: boolean}} [options]
 * @returns {string}
 */
export function serializeFilterUrl(base, filtersOrState, options = {}) {
  const baseText = typeof base === "string" ? base.split("?")[0] : "";
  const filters =
    isPlainObject(filtersOrState) && isPlainObject(filtersOrState.filters)
      ? createFilters(filtersOrState.filters)
      : createFilters(filtersOrState);
  const query = serializeFilters(filters, options);
  if (!query) {
    return baseText;
  }
  return baseText ? `${baseText}?${query}` : `?${query}`;
}

export const buildFilterUrl = serializeFilterUrl;
export const buildFilterHash = serializeFilterUrl;
export const serializeFilterHash = serializeFilterUrl;

/**
 * Round-trip helper for tests/integration: canonical URL/hash string.
 */
export function canonicalFilterUrl(input) {
  const parsed = parseFilterUrl(input);
  return serializeFilterUrl(parsed.base, parsed.filters);
}

/**
 * Build polite announcement text for a filter/result/refresh update.
 *
 * @param {object} state
 * @param {object|string|null} [change]
 * @returns {string}
 */
export function buildFilterAnnouncementText(state, change = null) {
  const src = isPlainObject(state) ? state : {};
  const result = isPlainObject(src.result) ? src.result : null;
  const summary =
    typeof src.summaryText === "string" && src.summaryText
      ? src.summaryText
      : result && typeof result.summaryText === "string"
        ? result.summaryText
        : "";
  const empty = src.isEmpty !== undefined ? Boolean(src.isEmpty) : Boolean(result && result.isEmpty);
  const emptyMessage =
    src.emptyMessage || (result && result.emptyMessage) || FILTERED_EMPTY_MESSAGE;
  const info = isPlainObject(change)
    ? change
    : typeof change === "string"
      ? { type: change }
      : null;
  let prefix = "";
  if (info) {
    const key = canonicalFilterKey(info.key);
    const label = key && FILTER_LABELS[key] ? FILTER_LABELS[key] : "";
    if (info.type === "set" && label) {
      prefix = `${label} filter applied. `;
    } else if ((info.type === "remove" || info.type === "clear") && label) {
      prefix = `${label} filter removed. `;
    } else if (info.type === "clear") {
      prefix = "Filter removed. ";
    } else if (info.type === "clear-all") {
      prefix = "All filters cleared. ";
    } else if (info.type === "set-all") {
      prefix = "Filters updated. ";
    } else if (info.type === "refresh") {
      prefix = "Workflow updated. ";
    }
  }
  let text;
  if (empty) {
    text = `${prefix}${emptyMessage}`.trim();
  } else if (summary) {
    text = `${prefix}${summary}`.trim();
  } else if (prefix) {
    text = prefix.trim();
  } else {
    text = "Filters updated.";
  }
  return sanitizeAnnouncement(text);
}

/**
 * Deliver an announcement through an optional shell `announce`/queue hook;
 * repeated updates coalesce under one key so rapid typing is not spammy.
 *
 * @param {object} state
 * @param {object|string|null} [change]
 * @param {{announce?: Function, queue?: object, text?: string}} [options]
 * @returns {{announced: boolean, text: string, coalesceKey: string}}
 */
export function announceFilterState(state, change = null, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const text = opts.text || buildFilterAnnouncementText(state, change);
  if (!text) {
    return { announced: false, text: "", coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY };
  }
  let announceFn = null;
  if (typeof opts.announce === "function") {
    announceFn = opts.announce;
  } else if (opts.queue && typeof opts.queue.announce === "function") {
    announceFn = opts.queue.announce.bind(opts.queue);
  }
  if (!announceFn) {
    return { announced: false, text, coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY };
  }
  const result = announceFn(text, {
    kind: "filter",
    coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY,
  });
  return {
    announced: result !== false,
    text,
    coalesceKey: FILTER_ANNOUNCEMENT_COALESCE_KEY,
  };
}

/**
 * Compact snapshot persisted in the shell view state store. The URL query is
 * also serializable via `serializeFilterUrl`; the shell hash router rejects
 * query strings in hashes, so the canonical sync target is documented view
 * state plus the serialized filter query.
 */
export function toFilterViewState(state) {
  const src = isPlainObject(state) ? state : createFilterUiState(state);
  return {
    filters: cloneValue(src.filters),
    filterQuery: src.queryString,
    queryString: src.queryString,
    selection: cloneValue(src.selection),
    focus: cloneValue(src.focus),
    collapsed: cloneValue(src.collapsed),
    revision: normalizeRevision(src.revision),
  };
}

export const filterStateToViewState = toFilterViewState;

export default {
  CLEAR_ALL_FOCUS_KEY,
  DEFAULT_FILTER_INPUT_DEBOUNCE_MS,
  FILTER_ANNOUNCEMENT_COALESCE_KEY,
  FILTER_CONTROL_DEFINITIONS,
  FILTER_FOCUS_PREFIX,
  FILTER_INPUT_COALESCE_MS,
  FILTER_SCHEDULER_VERSION,
  FILTER_SEARCH_FIELDS,
  FILTER_SELECT_KEYS,
  FILTER_UI_BUDGET,
  FILTER_UI_UPDATE_BUDGET_METADATA,
  FILTER_UI_UPDATE_BUDGET_MS,
  FILTER_UI_VERSION,
  WORKFLOW_VIEW_NAME,
  announceFilterState,
  applyNow,
  applyWorkflowRefreshToFilterState,
  applyFilterChange,
  buildFilterAnnouncementText,
  buildFilterControlOptions,
  buildFilterHash,
  buildFilterUiChips,
  buildFilterUrl,
  cancel,
  canonicalFilterKey,
  canonicalFilterUrl,
  clearAllFilterUiState,
  clearAllFilterValues,
  clearAllFiltersState,
  clearFilterState,
  clearFilterValue,
  createFilterInputScheduler,
  createFilterUiState,
  createState,
  filterChipFocusKey,
  filterControlFocusKey,
  filterStateToViewState,
  flush,
  getActiveFilterChips,
  getFilterControlOptions,
  normalizeFilterUiState,
  parseFilterUrl,
  refreshFilterState,
  refreshFilterUiState,
  removeFilterUiValue,
  removeFilterValue,
  schedule,
  scheduleFilter,
  serializeFilterHash,
  serializeFilterUrl,
  setFilterUiValues,
  setFilterValue,
  setFilterValues,
  toFilterViewState,
  updateFilterState,
  updateFilterUiMetadata,
  updateFilterUiModel,
  updateFilterUiState,
  updateFilterUiValue,
  updateFilterValue,
};
