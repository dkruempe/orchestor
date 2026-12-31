/**
 * Pure client state store, revision-aware refresh merge helpers and polite
 * aria-live announcement queue.
 *
 * This module has no DOM, timer, storage or network dependencies. The
 * announcement queue is a deterministic state machine driven by an injectable
 * clock so bursts and throttling can be tested without real time.
 */

export const ANNOUNCEMENT_CHANNEL = "polite";

export const CONNECTION_MESSAGES = Object.freeze({
  connected: "Live updates connected.",
  reconnecting: "Live updates reconnecting.",
  disconnected: "Live updates disconnected.",
});

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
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

function deepEqualValue(left, right) {
  if (Object.is(left, right)) {
    return true;
  }
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right) || left.length !== right.length) {
      return false;
    }
    for (let i = 0; i < left.length; i += 1) {
      if (!deepEqualValue(left[i], right[i])) {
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
      if (!deepEqualValue(left[key], right[key])) {
        return false;
      }
    }
    return true;
  }
  return false;
}

function normalizeContextToken(value, label) {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value !== "string") {
    throw new TypeError(`${label} must be a string or null`);
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return null;
  }
  if (trimmed.length > 256) {
    throw new RangeError(`${label} is too long`);
  }
  return trimmed;
}

export function makeViewStateKey(projectId, view) {
  const projectPart = typeof projectId === "string" && projectId ? projectId : "*";
  const viewPart = typeof view === "string" && view ? view : "*";
  return `${projectPart}::${viewPart}`;
}

function defaultViewState() {
  return {
    filters: {},
    selection: null,
    focus: null,
    revision: null,
  };
}

function normalizeViewState(raw) {
  const base = defaultViewState();
  if (!isPlainObject(raw)) {
    return base;
  }
  const cloned = cloneValue(raw);
  const next = { ...base, ...cloned };
  next.filters = isPlainObject(cloned.filters) ? cloned.filters : {};
  if (!Object.prototype.hasOwnProperty.call(next, "selection")) {
    next.selection = null;
  }
  if (!Object.prototype.hasOwnProperty.call(next, "focus")) {
    next.focus = null;
  }
  if (!Object.prototype.hasOwnProperty.call(next, "revision")) {
    next.revision = null;
  }
  return next;
}

/**
 * Revision dedupe decision used by SSE refresh handlers.
 *
 * Returns false only when both revisions are non-empty strings and equal.
 * Missing/null revisions cannot be compared and therefore apply.
 *
 * @param {unknown} previousRevision
 * @param {unknown} nextRevision
 * @returns {boolean}
 */
export function shouldApplyRevision(previousRevision, nextRevision) {
  if (typeof previousRevision !== "string" || previousRevision.length === 0) {
    return true;
  }
  if (typeof nextRevision !== "string" || nextRevision.length === 0) {
    return true;
  }
  return previousRevision !== nextRevision;
}

function defaultItemKey(item) {
  if (item === null || item === undefined) {
    return null;
  }
  if (typeof item === "string" || typeof item === "number") {
    return String(item);
  }
  if (typeof item !== "object") {
    return String(item);
  }
  if (item.cursor !== undefined && item.cursor !== null) {
    return String(item.cursor);
  }
  if (item.ordinal !== undefined && item.ordinal !== null) {
    return `h:${item.ordinal}`;
  }
  if (item.id !== undefined && item.id !== null) {
    return String(item.id);
  }
  if (item.key !== undefined && item.key !== null) {
    return String(item.key);
  }
  return null;
}

/**
 * Merge item lists by stable key without duplicates.
 *
 * Existing order is kept; incoming duplicate keys replace values in place when
 * preferIncoming is true. New incoming keys append, or prepend when prependNew
 * is true (useful for newest-first event lists).
 *
 * @param {Array<unknown>} existing
 * @param {Array<unknown>} incoming
 * @param {object|Function} [options]
 * @returns {Array<unknown>}
 */
export function mergeByKey(existing = [], incoming = [], options = {}) {
  const opts = typeof options === "function" ? { getKey: options } : (options || {});
  const getKey = typeof opts.getKey === "function" ? opts.getKey : defaultItemKey;
  const preferIncoming = opts.preferIncoming !== false;
  const prependNew = opts.prependNew === true;
  const existingList = Array.isArray(existing) ? existing : [];
  const incomingList = Array.isArray(incoming) ? incoming : [];
  const order = [];
  const map = new Map();
  const addExisting = (item) => {
    const rawKey = getKey(item);
    if (rawKey === null || rawKey === undefined || rawKey === "") {
      return;
    }
    const key = typeof rawKey === "string" ? rawKey : String(rawKey);
    if (map.has(key)) {
      if (preferIncoming) {
        map.set(key, item);
      }
      return;
    }
    map.set(key, item);
    order.push(key);
  };
  for (const item of existingList) {
    addExisting(item);
  }
  const newKeys = [];
  for (const item of incomingList) {
    const rawKey = getKey(item);
    if (rawKey === null || rawKey === undefined || rawKey === "") {
      continue;
    }
    const key = typeof rawKey === "string" ? rawKey : String(rawKey);
    if (map.has(key)) {
      if (preferIncoming) {
        map.set(key, item);
      }
      continue;
    }
    map.set(key, item);
    newKeys.push(key);
  }
  const resultKeys = prependNew ? [...newKeys, ...order] : [...order, ...newKeys];
  return resultKeys.map((key) => map.get(key));
}

export function getActivityEventKey(event) {
  if (!event || typeof event !== "object") {
    return null;
  }
  if (typeof event.cursor === "string" && event.cursor) {
    return event.cursor;
  }
  if (Number.isInteger(event.ordinal)) {
    return `h:${event.ordinal}`;
  }
  return null;
}

/**
 * Merge newest-first activity events, deduping by canonical cursor/ordinal.
 *
 * @param {Array<object>} existing
 * @param {Array<object>} incoming
 * @returns {Array<object>}
 */
export function mergeActivityEvents(existing = [], incoming = []) {
  return mergeByKey(existing, incoming, {
    getKey: getActivityEventKey,
    prependNew: true,
    preferIncoming: true,
  });
}

/**
 * Create a per-view state store preserving project/view context, filters,
 * selection and focus across data refreshes.
 *
 * @param {object} [initial]
 */
export function createViewStateStore(initial = {}) {
  let projectId = normalizeContextToken(initial.projectId, "projectId");
  let view = normalizeContextToken(initial.view, "view");
  const views = new Map();
  if (isPlainObject(initial.views)) {
    for (const [key, value] of Object.entries(initial.views)) {
      views.set(key, normalizeViewState(value));
    }
  }

  function readInternal(viewName, projectName) {
    const key = makeViewStateKey(projectName, viewName);
    return normalizeViewState(views.get(key));
  }

  function writeInternal(viewName, projectName, next) {
    const key = makeViewStateKey(projectName, viewName);
    const normalized = normalizeViewState(next);
    views.set(key, normalized);
    return cloneValue(normalized);
  }

  function getContext() {
    return { projectId, view };
  }

  function setContext(updates = {}) {
    if (!isPlainObject(updates)) {
      throw new TypeError("context updates must be an object");
    }
    if (Object.prototype.hasOwnProperty.call(updates, "projectId")) {
      projectId = normalizeContextToken(updates.projectId, "projectId");
    }
    if (Object.prototype.hasOwnProperty.call(updates, "view")) {
      view = normalizeContextToken(updates.view, "view");
    }
    return getContext();
  }

  function setProject(nextProjectId) {
    return setContext({ projectId: nextProjectId });
  }

  function setView(nextView) {
    return setContext({ view: nextView });
  }

  function getSnapshot() {
    const viewEntries = {};
    for (const [key, value] of views.entries()) {
      viewEntries[key] = cloneValue(value);
    }
    return { projectId, view, views: viewEntries };
  }

  function getViewState(viewName = view, projectName = projectId) {
    return cloneValue(readInternal(viewName, projectName));
  }

  function updateViewState(viewName, patch, projectName = projectId) {
    if (!isPlainObject(patch)) {
      throw new TypeError("view state patch must be an object");
    }
    const previous = readInternal(viewName, projectName);
    const safePatch = {};
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined) {
        continue;
      }
      safePatch[key] = cloneValue(value);
    }
    const next = normalizeViewState({ ...previous, ...safePatch });
    if (!Object.prototype.hasOwnProperty.call(safePatch, "filters")) {
      next.filters = cloneValue(previous.filters);
    }
    if (!Object.prototype.hasOwnProperty.call(safePatch, "selection")) {
      next.selection = cloneValue(previous.selection);
    }
    if (!Object.prototype.hasOwnProperty.call(safePatch, "focus")) {
      next.focus = cloneValue(previous.focus);
    }
    if (!Object.prototype.hasOwnProperty.call(safePatch, "revision")) {
      next.revision = previous.revision;
    }
    return writeInternal(viewName, projectName, next);
  }

  function setFilters(viewName, filters, projectName = projectId) {
    if (!isPlainObject(filters)) {
      throw new TypeError("filters must be an object");
    }
    return updateViewState(viewName, { filters: cloneValue(filters) }, projectName);
  }

  function updateFilter(viewName, name, value, projectName = projectId) {
    if (typeof name !== "string" || !name) {
      throw new TypeError("filter name must be a non-empty string");
    }
    const previous = readInternal(viewName, projectName);
    const filters = cloneValue(previous.filters);
    if (value === null || value === undefined || value === "") {
      delete filters[name];
    } else {
      filters[name] = cloneValue(value);
    }
    return updateViewState(viewName, { filters }, projectName);
  }

  function clearFilters(viewName, projectName = projectId) {
    return updateViewState(viewName, { filters: {} }, projectName);
  }

  function getFilters(viewName = view, projectName = projectId) {
    return cloneValue(readInternal(viewName, projectName).filters);
  }

  function setSelection(viewName, selection, projectName = projectId) {
    return updateViewState(viewName, { selection: selection === undefined ? null : selection }, projectName);
  }

  function setFocus(viewName, focus, projectName = projectId) {
    return updateViewState(viewName, { focus: focus === undefined ? null : focus }, projectName);
  }

  function applyRefresh(options = {}) {
    if (!isPlainObject(options)) {
      throw new TypeError("refresh options must be an object");
    }
    const viewName = options.view === undefined ? view : normalizeContextToken(options.view, "view");
    const projectName = options.projectId === undefined
      ? projectId
      : normalizeContextToken(options.projectId, "projectId");
    const previous = readInternal(viewName, projectName);
    const incomingRevision = options.revision;
    if (
      incomingRevision !== undefined &&
      incomingRevision !== null &&
      typeof incomingRevision !== "string"
    ) {
      throw new TypeError("revision must be a string, null, or undefined");
    }
    if (!shouldApplyRevision(previous.revision, incomingRevision)) {
      return {
        applied: false,
        reason: "duplicate_revision",
        state: cloneValue(previous),
        selectionPreserved: true,
        focusPreserved: true,
        filtersPreserved: true,
      };
    }
    const nextRevision = incomingRevision === undefined ? previous.revision : incomingRevision;
    let partial = {};
    if (typeof options.merge === "function") {
      const merged = options.merge(cloneValue(previous), cloneValue(options.payload), {
        view: viewName,
        projectId: projectName,
        revision: nextRevision,
      });
      if (merged !== undefined && merged !== null) {
        if (!isPlainObject(merged)) {
          throw new TypeError("refresh merge must return a plain object");
        }
        partial = cloneValue(merged);
      }
    } else if (isPlainObject(options.payload)) {
      partial = cloneValue(options.payload);
    }
    const safePartial = {};
    for (const [key, value] of Object.entries(partial)) {
      if (value === undefined) {
        continue;
      }
      safePartial[key] = value;
    }
    const next = normalizeViewState({ ...previous, ...safePartial, revision: nextRevision });
    if (
      !Object.prototype.hasOwnProperty.call(safePartial, "filters") ||
      !isPlainObject(safePartial.filters)
    ) {
      next.filters = cloneValue(previous.filters);
    }
    if (!Object.prototype.hasOwnProperty.call(safePartial, "selection")) {
      next.selection = cloneValue(previous.selection);
    }
    if (!Object.prototype.hasOwnProperty.call(safePartial, "focus")) {
      next.focus = cloneValue(previous.focus);
    }
    if (!Object.prototype.hasOwnProperty.call(safePartial, "revision")) {
      next.revision = nextRevision;
    }
    writeInternal(viewName, projectName, next);
    return {
      applied: true,
      reason: "applied",
      state: cloneValue(next),
      selectionPreserved: deepEqualValue(previous.selection, next.selection),
      focusPreserved: deepEqualValue(previous.focus, next.focus),
      filtersPreserved: deepEqualValue(previous.filters, next.filters),
    };
  }

  return {
    getContext,
    setContext,
    setProject,
    setView,
    getSnapshot,
    getViewState,
    updateViewState,
    setFilters,
    updateFilter,
    clearFilters,
    getFilters,
    setSelection,
    setFocus,
    applyRefresh,
  };
}

function cleanAnnouncementText(value, maxLength = 240) {
  if (value === null || value === undefined) {
    return "";
  }
  let text = String(value).replace(/[\u0000-\u001f\u007f]/g, " ").replace(/\s+/g, " ").trim();
  if (text.length > maxLength) {
    text = `${text.slice(0, Math.max(0, maxLength - 3))}...`;
  }
  return text;
}

function normalizeDomains(domains) {
  const input = typeof domains === "string" ? [domains] : (Array.isArray(domains) ? domains : []);
  const cleaned = new Set();
  for (const item of input) {
    if (typeof item !== "string") {
      continue;
    }
    const normalized = item.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (normalized) {
      cleaned.add(normalized);
    }
  }
  return Array.from(cleaned).sort().slice(0, 8);
}

function mergeDomains(left, right) {
  return normalizeDomains([...(left || []), ...(right || [])]);
}

export function formatRefreshAnnouncement(update = {}) {
  const info = update && typeof update === "object" ? update : {};
  const count = Number.isInteger(info.count) && info.count > 1 ? info.count : 1;
  const domains = normalizeDomains(info.domains);
  if (domains.length === 0) {
    return count > 1 ? `Dashboard data updated (${count} refreshes).` : "Dashboard data updated.";
  }
  const joined = domains.join(", ");
  return count > 1
    ? `Dashboard updated (${count} refreshes): ${joined}.`
    : `Dashboard updated: ${joined}.`;
}

function positiveInteger(value, fallback) {
  return Number.isInteger(value) && value > 0 ? value : fallback;
}

function nonNegativeNumber(value, fallback) {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : fallback;
}

function resolveNow(value, fallback) {
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (value instanceof Date && Number.isFinite(value.getTime())) {
    return value.getTime();
  }
  if (typeof fallback === "number" && Number.isFinite(fallback)) {
    return fallback;
  }
  return 0;
}

/**
 * Create a pure polite aria-live announcement queue.
 *
 * Properties:
 *  - initial-load refresh/info announcements are suppressed until
 *    completeInitialLoad() is called;
 *  - refresh announcements coalesce into one queued message per batch;
 *  - connection state transitions are announced once per actual change and
 *    duplicate states are ignored;
 *  - delivery is throttled by minIntervalMs and the queue is bounded to
 *    maxQueue entries (oldest dropped first).
 *
 * @param {object} [options]
 */
export function createAnnouncementQueue(options = {}) {
  const maxQueue = positiveInteger(options.maxQueue, 4);
  const minIntervalMs = nonNegativeNumber(options.minIntervalMs, 1000);
  const nowFn = typeof options.now === "function" ? options.now : () => Date.now();
  const suppressInitial = options.suppressInitial !== false;
  let initialLoad = suppressInitial;
  let queue = [];
  let lastAnnounceAt = -Infinity;
  let suppressedInitial = 0;
  let dropped = 0;
  let coalesced = 0;
  let connectionState = null;
  let lastAnnouncedConnection = null;

  function enqueue(entry) {
    if (queue.length >= maxQueue) {
      queue.shift();
      dropped += 1;
    }
    queue.push(entry);
    return true;
  }

  function announce(message, announceOptions = {}) {
    const opts = isPlainObject(announceOptions) ? announceOptions : {};
    const kind = typeof opts.kind === "string" && opts.kind.trim()
      ? opts.kind.trim().toLowerCase()
      : "info";
    const text = cleanAnnouncementText(message);
    if (!text) {
      return false;
    }
    if (initialLoad && kind !== "error") {
      suppressedInitial += 1;
      return false;
    }
    const coalesceKey = typeof opts.coalesceKey === "string" && opts.coalesceKey
      ? opts.coalesceKey
      : null;
    if (coalesceKey) {
      const existing = queue.find((entry) => entry.coalesceKey === coalesceKey);
      if (existing) {
        existing.text = text;
        coalesced += 1;
        return true;
      }
    }
    return enqueue({ kind, text, coalesceKey });
  }

  function announceRefresh(update = {}) {
    if (initialLoad) {
      suppressedInitial += 1;
      return false;
    }
    const info = typeof update === "string"
      ? { domains: [update] }
      : (isPlainObject(update) ? update : {});
    const existingIndex = queue.findIndex((entry) => entry.kind === "refresh");
    if (existingIndex >= 0) {
      const entry = queue[existingIndex];
      entry.meta.count += 1;
      entry.meta.domains = mergeDomains(entry.meta.domains, info.domains);
      if (info.revision !== undefined && info.revision !== null) {
        entry.meta.revision = info.revision;
      }
      if (info.projectId !== undefined && info.projectId !== null) {
        entry.meta.projectId = info.projectId;
      }
      entry.text = formatRefreshAnnouncement(entry.meta);
      coalesced += 1;
      return true;
    }
    const meta = {
      count: 1,
      domains: normalizeDomains(info.domains),
      revision: info.revision === undefined ? null : info.revision,
      projectId: info.projectId === undefined ? null : info.projectId,
    };
    return enqueue({
      kind: "refresh",
      text: formatRefreshAnnouncement(meta),
      coalesceKey: null,
      meta,
    });
  }

  function announceConnection(state) {
    const normalized = typeof state === "string" ? state.trim().toLowerCase() : "";
    if (!Object.prototype.hasOwnProperty.call(CONNECTION_MESSAGES, normalized)) {
      return false;
    }
    if (normalized === connectionState) {
      return false;
    }
    connectionState = normalized;
    if (initialLoad) {
      if (normalized === "connected") {
        lastAnnouncedConnection = "connected";
      }
      return false;
    }
    if (normalized === lastAnnouncedConnection) {
      return false;
    }
    lastAnnouncedConnection = normalized;
    return enqueue({
      kind: "connection",
      text: CONNECTION_MESSAGES[normalized],
      coalesceKey: null,
      meta: { state: normalized },
    });
  }

  function completeInitialLoad() {
    if (!initialLoad) {
      return { alreadyReady: true, connectionAnnounced: false };
    }
    initialLoad = false;
    let connectionAnnounced = false;
    if (connectionState && connectionState !== lastAnnouncedConnection) {
      if (connectionState === "connected") {
        lastAnnouncedConnection = "connected";
      } else {
        lastAnnouncedConnection = connectionState;
        enqueue({
          kind: "connection",
          text: CONNECTION_MESSAGES[connectionState],
          coalesceKey: null,
          meta: { state: connectionState },
        });
        connectionAnnounced = true;
      }
    }
    return { alreadyReady: false, connectionAnnounced };
  }

  function drain(now = nowFn()) {
    if (queue.length === 0) {
      return null;
    }
    const current = resolveNow(now, nowFn());
    if (current - lastAnnounceAt < minIntervalMs) {
      return null;
    }
    const entry = queue.shift();
    lastAnnounceAt = current;
    return entry.text;
  }

  function nextDelay(now = nowFn()) {
    if (queue.length === 0) {
      return null;
    }
    if (lastAnnounceAt === -Infinity) {
      return 0;
    }
    const current = resolveNow(now, nowFn());
    const elapsed = current - lastAnnounceAt;
    if (elapsed >= minIntervalMs) {
      return 0;
    }
    return minIntervalMs - elapsed;
  }

  function reset() {
    initialLoad = suppressInitial;
    queue = [];
    lastAnnounceAt = -Infinity;
    suppressedInitial = 0;
    dropped = 0;
    coalesced = 0;
    connectionState = null;
    lastAnnouncedConnection = null;
  }

  function getSnapshot() {
    return {
      channel: ANNOUNCEMENT_CHANNEL,
      ariaLive: "polite",
      initialLoad,
      queue: queue.map((entry) => ({
        kind: entry.kind,
        text: entry.text,
        meta: entry.meta ? cloneValue(entry.meta) : null,
      })),
      queueLength: queue.length,
      maxQueue,
      minIntervalMs,
      lastAnnounceAt,
      suppressedInitial,
      coalesced,
      dropped,
      connectionState,
      lastAnnouncedConnection,
    };
  }

  return {
    channel: ANNOUNCEMENT_CHANNEL,
    ariaLive: "polite",
    maxQueue,
    minIntervalMs,
    announce,
    announceRefresh,
    announceConnection,
    completeInitialLoad,
    drain,
    nextDelay,
    getSnapshot,
    reset,
  };
}

export default {
  ANNOUNCEMENT_CHANNEL,
  CONNECTION_MESSAGES,
  createAnnouncementQueue,
  createViewStateStore,
  formatRefreshAnnouncement,
  getActivityEventKey,
  makeViewStateKey,
  mergeActivityEvents,
  mergeByKey,
  shouldApplyRevision,
};
