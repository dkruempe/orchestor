/**
 * Phase 2 activity timeline view and shared views-c helpers.
 *
 * Consumes `GET /api/projects/{projectId}/activity` (newest-first canonical
 * history with limit/cursor pagination and optional event-type filter) and
 * integrates the read-only SSE client for live refetches. Refetched pages are
 * merged by canonical cursor/ordinal without duplicates; pagination uses the
 * server `before` cursor and bounded page sizes (100/500). View filters, focus,
 * and scroll position are preserved across SSE refreshes.
 *
 * Bounded timeline contract (F-227/F-230):
 *   - Retains at most `MAX_RETAINED_EVENTS` (1000) newest canonical events in
 *     view state; older-page merges and refreshes are trimmed to that window.
 *   - Renders at most `MAX_RENDERED_EVENT_NODES` (200) event nodes in the DOM.
 *   - Older-page loads append only new items and SSE refreshes prepend/patch
 *     only new or changed events; unchanged rendered nodes keep their DOM
 *     identity (no full timeline rebuild).
 *   - Refreshes whose changed domains exclude `history` are skipped.
 *   - Documented interaction budgets: initial render <250 ms and
 *     refresh/load-more <100 ms on a 2000-event multi-page fixture.
 *
 * Announcements use the shared polite state queue with initial-load
 * suppression and coalescing; when the shell provides its live-region queue,
 * announcements are routed through the single persistent shell live region so
 * no duplicate view live region is rendered.
 *
 * All state strings are rendered as inert text through `dom.mjs`; details are
 * recursively scrubbed on the client as defense in depth. No mutation controls
 * exist: only read-only filter, page-size, load-more and refetch controls.
 */
import * as domCore from "../dom.mjs";
import * as formatCore from "../format.mjs";
import * as routesCore from "../routes.mjs";
import * as stylesCore from "../styles.mjs";
import * as stateCore from "../state.mjs";
import * as sseCore from "../sse-client.mjs";
import * as appCore from "../app.mjs";
import {
  buildProjectApiPath,
  captureFocusKey,
  cleanText,
  formatScalar,
  formatTimestamp,
  isPlainObject,
  normalizeViewError,
  renderBadgeRow,
  renderDefinitionList,
  renderLinkNav,
  renderStatusBadge,
  renderStatusPanel,
  replaceContainer,
  resolveApiGet,
  resolveProjectId,
  restoreFocusKey,
} from "./projects.mjs";

export const VIEW_STYLESHEET = "/static/css/views-c.css";
export const VIEW_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(VIEW_STYLESHEET);
export const styles = Object.freeze([VIEW_MODULE_STYLESHEET]);

export const ACTIVITY_API_SUFFIX = "/activity";
export const ACTIVITY_DEFAULT_LIMIT = 100;
export const ACTIVITY_MAX_LIMIT = 500;
export const ACTIVITY_LIMIT_OPTIONS = Object.freeze([100, 500]);
export const ACTIVITY_ORDER = "newest_first";
export const ACTIVITY_EVENT_TYPE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
export const ACTIVITY_CURSOR_RE = /^h:([0-9]+)$/;
export const ACTIVITY_LIMITATION =
  "Activity is a read-only view of canonical history; SSE notifications only trigger canonical refetches and are not a second event store.";

// Concrete retention/rendering caps and documented interaction budgets (ms).
// Retained view state is bounded to the newest 1000 events; the DOM timeline
// renders at most 200 event nodes regardless of how many retained pages load.
export const MAX_RETAINED_EVENTS = 1000;
export const MAX_RENDERED_EVENT_NODES = 200;
export const ACTIVITY_RENDER_BUDGET_MS = 250;
export const ACTIVITY_REFRESH_BUDGET_MS = 100;

const SENSITIVE_KEY_RE = /(token|secret|password|credential|api[_-]?key|private[_-]?key)/i;
const SESSION_KEY_RE = /(^|[_-])session([_-]|$)/i;
const ERROR_CODE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const MAX_DETAIL_DEPTH = 4;
const MAX_DETAIL_KEYS = 50;
const MAX_DETAIL_ITEMS = 20;
const MAX_DETAIL_TEXT = 600;

// --------------------------------------------------------------------------- shared views-c helpers

/**
 * Load the views-c stylesheet through the injected styles.mjs loader.
 *
 * @param {object} [context]
 * @param {Document} [doc]
 * @returns {Promise<unknown>}
 */
export function ensureViewsCStylesheet(context = {}, doc) {
  const stylesApi =
    context && context.styles && typeof context.styles.loadStylesheet === "function"
      ? context.styles
      : stylesCore;
  const documentRef = doc || (context && context.document) || null;
  if (!stylesApi || typeof stylesApi.loadStylesheet !== "function") {
    return Promise.resolve(null);
  }
  if (!documentRef || typeof documentRef.createElement !== "function") {
    return Promise.resolve(null);
  }
  if (!documentRef.defaultView && stylesApi === stylesCore) {
    // Avoid creating a real loader link/timer for injected DOM fakes.
    return Promise.resolve(null);
  }
  try {
    const result = stylesApi.loadStylesheet(VIEW_STYLESHEET, { doc: documentRef });
    if (result && typeof result.then === "function") {
      return result.catch(() => null);
    }
    return Promise.resolve(result === undefined ? null : result);
  } catch {
    return Promise.resolve(null);
  }
}

/**
 * Build project-scoped recovery/related links for views-c.
 *
 * @param {unknown} projectId
 * @param {Array<{view: string, label?: string, isActive?: boolean}>} [extraViews]
 */
export function buildViewRecoveryLinks(projectId, extraViews = []) {
  const links = [{ label: "Back to projects", href: routesCore.PROJECTS_HASH }];
  if (routesCore.isValidProjectId(projectId)) {
    links.push({
      label: "Project overview",
      href: routesCore.projectViewHref(projectId, "overview"),
    });
    for (const entry of Array.isArray(extraViews) ? extraViews : []) {
      if (!entry || typeof entry !== "object" || !routesCore.isKnownView(entry.view)) {
        continue;
      }
      links.push({
        label: cleanText(entry.label, {
          fallback: routesCore.getViewLabel(entry.view),
          maxLength: 80,
        }),
        href: routesCore.projectViewHref(projectId, entry.view),
      });
    }
  }
  return links;
}

/**
 * Create a read-only type=button control (filter, page-size, load-more, refetch).
 *
 * @param {Document} doc
 * @param {object} options
 * @returns {Element}
 */
export function createControlButton(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const label = cleanText(opts.label, { fallback: "Action", maxLength: 120 }) || "Action";
  const rawRole = typeof opts.role === "string" ? opts.role.trim() : "";
  const role = ERROR_CODE_RE.test(rawRole) ? rawRole : "control";
  const attrs = {
    type: "button",
    "data-role": role,
  };
  if (typeof opts.focusKey === "string" && opts.focusKey) {
    attrs["data-focus-key"] = cleanText(opts.focusKey, { fallback: "", maxLength: 180 });
  }
  if (opts.pressed === true || opts.pressed === false) {
    attrs["aria-pressed"] = opts.pressed ? "true" : "false";
  }
  if (typeof opts.ariaLabel === "string" && opts.ariaLabel) {
    attrs["aria-label"] = cleanText(opts.ariaLabel, { fallback: label, maxLength: 300 });
  }
  if (opts.disabled === true) {
    attrs.disabled = true;
  }
  if (opts.attrs && isPlainObject(opts.attrs)) {
    for (const [name, value] of Object.entries(opts.attrs)) {
      if (name === "type" || name === "data-role" || name === "disabled") {
        continue;
      }
      attrs[name] = value;
    }
  }
  const className = opts.className
    ? cleanText(opts.className, { fallback: "vc-control", maxLength: 120 })
    : "vc-control";
  const createOptions = {
    className,
    attrs,
    text: label,
  };
  if (typeof opts.onClick === "function") {
    createOptions.on = {
      click(event) {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        opts.onClick(event);
      },
    };
  }
  return domCore.createElement("button", createOptions, doc);
}

export function renderViewHeader(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const refs = isPlainObject(opts.refs) ? opts.refs : null;
  const header = domCore.createElement("header", { className: "view-header" }, doc);
  if (refs) {
    refs.header = header;
  }
  const headingId = cleanText(opts.headingId, { fallback: "", maxLength: 80 });
  domCore.appendChildren(
    header,
    [
      domCore.createElement("h2", {
        attrs: headingId ? { id: headingId } : {},
        text: cleanText(opts.title, { fallback: "View", maxLength: 120 }),
      }, doc),
    ],
    doc,
  );
  if (opts.projectLine) {
    domCore.appendChildren(
      header,
      [domCore.createElement("p", {
        className: "project-id-line",
        text: cleanText(opts.projectLine, { fallback: "", maxLength: 300 }),
      }, doc)],
      doc,
    );
  }
  if (Array.isArray(opts.badges) && opts.badges.length > 0) {
    const row = renderBadgeRow(doc, opts.badges, {
      role: opts.badgeRole || "view-badges",
    });
    if (row) {
      if (refs) {
        refs.badgeRow = row;
      }
      domCore.appendChildren(header, [row], doc);
    }
  }
  if (opts.intro) {
    const introEl = domCore.createElement("p", {
      className: "view-intro",
      text: cleanText(opts.intro, { fallback: "", maxLength: 600 }),
    }, doc);
    if (refs) {
      refs.intro = introEl;
    }
    domCore.appendChildren(header, [introEl], doc);
  }
  for (const note of Array.isArray(opts.notes) ? opts.notes : []) {
    const text = cleanText(note, { fallback: "", maxLength: 500 });
    if (text) {
      domCore.appendChildren(
        header,
        [domCore.createElement("p", {
          className: "limitation-note",
          text,
        }, doc)],
        doc,
      );
    }
  }
  return header;
}

export function renderViewSection(doc, id, heading, children, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const headingId = cleanText(id, { fallback: "vc-section-heading", maxLength: 80 });
  const sectionAttrs = {
    "aria-labelledby": headingId,
    ...(opts.role ? { "data-role": cleanText(opts.role, { fallback: "section", maxLength: 80 }) } : {}),
  };
  if (typeof opts.focusKey === "string" && opts.focusKey) {
    sectionAttrs["data-focus-key"] = cleanText(opts.focusKey, { fallback: "", maxLength: 160 });
  }
  if (opts.tabIndex !== undefined && opts.tabIndex !== null) {
    sectionAttrs.tabindex = String(opts.tabIndex);
  }
  const section = domCore.createElement(
    "section",
    {
      className: `view-section vc-section${opts.className ? ` ${cleanText(opts.className, { fallback: "", maxLength: 80 })}` : ""}`,
      attrs: sectionAttrs,
    },
    doc,
  );
  domCore.appendChildren(
    section,
    [
      domCore.createElement("h3", {
        attrs: { id: headingId },
        text: cleanText(heading, { fallback: "", maxLength: 120 }),
      }, doc),
    ],
    doc,
  );
  if (opts.description) {
    domCore.appendChildren(
      section,
      [domCore.createElement("p", {
        className: "section-note",
        text: cleanText(opts.description, { fallback: "", maxLength: 500 }),
      }, doc)],
      doc,
    );
  }
  domCore.appendChildren(section, Array.isArray(children) ? children : [children], doc);
  return section;
}

export function renderClockMeta(doc, label, value) {
  const p = domCore.createElement("p", {
    className: "vc-meta-line",
    text: `${cleanText(label, { fallback: "Meta", maxLength: 60 })}: ${cleanText(value, { fallback: "—", maxLength: 400 })}`,
  }, doc);
  return p;
}

// --------------------------------------------------------------------------- activity model helpers

export function parseActivityCursor(value) {
  if (typeof value !== "string") {
    return { ok: false, code: "invalid_cursor", message: "Cursor must be of the form h:<ordinal>." };
  }
  const match = ACTIVITY_CURSOR_RE.exec(value.trim());
  if (!match) {
    return { ok: false, code: "invalid_cursor", message: "Cursor must be of the form h:<ordinal>." };
  }
  const ordinal = Number.parseInt(match[1], 10);
  if (!Number.isSafeInteger(ordinal) || ordinal < 0) {
    return { ok: false, code: "invalid_cursor", message: "Cursor ordinal is out of range." };
  }
  return { ok: true, cursor: `h:${ordinal}`, ordinal };
}

export function isValidActivityCursor(value) {
  return parseActivityCursor(value).ok;
}

export function normalizeActivityLimit(value, fallback = ACTIVITY_DEFAULT_LIMIT) {
  let parsed = null;
  if (typeof value === "number" && Number.isFinite(value) && Number.isInteger(value)) {
    parsed = value;
  } else if (typeof value === "string" && /^[0-9]+$/.test(value.trim())) {
    parsed = Number.parseInt(value.trim(), 10);
  }
  if (parsed === null || parsed < 1) {
    return fallback;
  }
  return Math.min(parsed, ACTIVITY_MAX_LIMIT);
}

export function normalizeActivityType(value) {
  if (value === null || value === undefined || value === "") {
    return null;
  }
  if (typeof value !== "string") {
    return null;
  }
  const trimmed = value.trim();
  return ACTIVITY_EVENT_TYPE_RE.test(trimmed) ? trimmed : null;
}

export function activityApiPath(projectId, options = {}) {
  return buildActivityApiPath(projectId, options);
}

/**
 * Build a validated activity API path with bounded limit, optional type filter
 * and an exclusive `before` cursor.
 *
 * @param {unknown} projectId
 * @param {{limit?: unknown, before?: unknown, type?: unknown}} [options]
 * @returns {string}
 */
export function buildActivityApiPath(projectId, options = {}) {
  const base = buildProjectApiPath(projectId, ACTIVITY_API_SUFFIX);
  const opts = isPlainObject(options) ? options : {};
  const limit = normalizeActivityLimit(opts.limit);
  const params = [`limit=${limit}`];
  if (opts.type !== undefined && opts.type !== null && opts.type !== "") {
    const type = normalizeActivityType(opts.type);
    if (!type) {
      const error = new Error("Event type filter is not valid.");
      error.name = "ActivityFilterError";
      error.code = "invalid_filter";
      throw error;
    }
    params.push(`type=${type}`);
  }
  if (opts.before !== undefined && opts.before !== null && opts.before !== "") {
    const parsed = parseActivityCursor(opts.before);
    if (!parsed.ok) {
      const error = new Error(parsed.message);
      error.name = "ActivityCursorError";
      error.code = "invalid_cursor";
      throw error;
    }
    params.push(`before=${parsed.cursor}`);
  }
  return `${base}?${params.join("&")}`;
}

function redactSessionishValue(value) {
  if (value === null || value === undefined || value === "") {
    return value === "" ? "" : "—";
  }
  if (Array.isArray(value)) {
    const items = value
      .slice(0, MAX_DETAIL_ITEMS)
      .map((item) => redactSessionishValue(item))
      .filter((item) => item !== "—" && item !== "");
    return items.length > 0 ? items.join(", ") : "<redacted-session>";
  }
  if (typeof value === "string") {
    const redacted = formatCore.redactSessionValue(value.trim());
    return redacted || "<redacted-session>";
  }
  return "<redacted-session>";
}

function sanitizeDetailValue(value, depth, key = null) {
  if (key && SENSITIVE_KEY_RE.test(key)) {
    return null;
  }
  if (key && SESSION_KEY_RE.test(key)) {
    return redactSessionishValue(value);
  }
  if (value === null || value === undefined) {
    return "—";
  }
  if (typeof value === "string") {
    const formatted = formatCore.formatDisplayText(value, {
      fallback: "—",
      maxLength: MAX_DETAIL_TEXT,
    });
    return formatted.trim() ? formatted : "—";
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? String(value) : "—";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (depth >= MAX_DETAIL_DEPTH) {
    return "…";
  }
  if (Array.isArray(value)) {
    const items = [];
    for (const item of value.slice(0, MAX_DETAIL_ITEMS)) {
      const safe = sanitizeDetailValue(item, depth + 1, null);
      if (safe !== null && safe !== "—" && safe !== "") {
        items.push(safe);
      }
    }
    return items.length > 0 ? items.join(", ") : "—";
  }
  if (isPlainObject(value)) {
    const parts = [];
    for (const nestedKey of Object.keys(value).sort().slice(0, MAX_DETAIL_KEYS)) {
      if (SENSITIVE_KEY_RE.test(nestedKey)) {
        continue;
      }
      const safe = sanitizeDetailValue(value[nestedKey], depth + 1, nestedKey);
      if (safe === null) {
        continue;
      }
      const label = formatCore.formatDisplayText(nestedKey, { fallback: "field", maxLength: 80 });
      parts.push(`${label}: ${safe}`);
    }
    return parts.length > 0 ? parts.join("; ") : "—";
  }
  return "—";
}

/**
 * Recursively validate and redact activity event details into inert rows.
 *
 * @param {unknown} details
 * @returns {Array<{key: string, value: string}>}
 */
export function normalizeActivityDetails(details) {
  if (!isPlainObject(details)) {
    return [];
  }
  const rows = [];
  for (const rawKey of Object.keys(details).sort().slice(0, MAX_DETAIL_KEYS)) {
    if (SENSITIVE_KEY_RE.test(rawKey)) {
      continue;
    }
    const key = formatCore.formatDisplayText(rawKey, { fallback: "field", maxLength: 80 });
    const value = sanitizeDetailValue(details[rawKey], 0, rawKey);
    if (value === null) {
      continue;
    }
    rows.push({ key: key || "field", value: value === "" ? "—" : value });
  }
  return rows;
}

/**
 * Normalize one canonical activity event into a safe view model entry.
 * Malformed events without a valid ordinal/cursor are skipped (never invented).
 *
 * @param {unknown} rawEvent
 * @param {{now?: unknown}} [options]
 * @returns {object|null}
 */
export function normalizeActivityEvent(rawEvent, options = {}) {
  if (!isPlainObject(rawEvent)) {
    return null;
  }
  const opts = isPlainObject(options) ? options : {};
  let ordinal = Number.isInteger(rawEvent.ordinal) && rawEvent.ordinal >= 0 ? rawEvent.ordinal : null;
  let cursor = null;
  const parsedCursor = parseActivityCursor(rawEvent.cursor);
  if (parsedCursor.ok) {
    cursor = parsedCursor.cursor;
    if (ordinal === null) {
      ordinal = parsedCursor.ordinal;
    }
  } else if (ordinal !== null) {
    cursor = `h:${ordinal}`;
  }
  if (cursor === null || ordinal === null) {
    return null;
  }
  const rawType = typeof rawEvent.event === "string" ? rawEvent.event.trim() : "";
  const eventType = ACTIVITY_EVENT_TYPE_RE.test(rawType) ? rawType : "unknown_event";
  const atDate = formatCore.parseTimestamp(rawEvent.at);
  const atUtc = formatTimestamp(rawEvent.at, "Unknown time");
  const atIso = atDate ? atDate.toISOString() : null;
  const atRelative = atDate ? formatCore.formatRelativeAge(atDate, { now: opts.now, fallback: "" }) : "";
  const details = normalizeActivityDetails(rawEvent.details);
  return {
    key: cursor,
    cursor,
    ordinal,
    eventType,
    at: atUtc,
    atIso,
    atRelative,
    details,
    ariaLabel: `Event ordinal ${ordinal}, type ${eventType}, ${atUtc}`,
  };
}

function buildActivityModelFromParts(parts) {
  const input = isPlainObject(parts) ? parts : {};
  const rawEvents = Array.isArray(input.events) ? input.events.slice() : [];
  // Retain at most the newest MAX_RETAINED_EVENTS events in view state/model.
  const events = rawEvents.length > MAX_RETAINED_EVENTS
    ? rawEvents.slice(0, MAX_RETAINED_EVENTS)
    : rawEvents;
  const validProjectId = routesCore.isValidProjectId(input.projectId) ? input.projectId : null;
  const projectId = validProjectId || (routesCore.isValidProjectId(input.requestedProjectId) ? input.requestedProjectId : null);
  const validId = Boolean(projectId);
  const displayId = cleanText(projectId || input.displayId || "Unknown project", {
    fallback: "Unknown project",
    maxLength: 128,
  });
  const filterType = normalizeActivityType(input.filterType);
  const limit = normalizeActivityLimit(input.limit);
  const nextBeforeParsed = parseActivityCursor(input.nextBefore);
  const totalHistory =
    Number.isInteger(input.totalHistory) && input.totalHistory >= 0
      ? input.totalHistory
      : events.length;
  const hasMore = input.hasMore === true && nextBeforeParsed.ok;
  const nextBefore = hasMore ? nextBeforeParsed.cursor : null;
  const knownTypes = new Set();
  if (Array.isArray(input.knownTypes)) {
    for (const item of input.knownTypes) {
      const type = normalizeActivityType(item);
      if (type) {
        knownTypes.add(type);
      }
    }
  }
  for (const event of events) {
    if (event && typeof event.eventType === "string" && ACTIVITY_EVENT_TYPE_RE.test(event.eventType)) {
      knownTypes.add(event.eventType);
    }
  }
  if (filterType) {
    knownTypes.add(filterType);
  }
  const eventTypes = Array.from(knownTypes).sort();
  const filtered = filterType !== null;
  const empty = events.length === 0;
  let emptyMessage = "";
  if (empty) {
    emptyMessage = filtered
      ? `No activity events match event type "${filterType}".`
      : "No activity events recorded yet.";
    if (!filtered && totalHistory > 0) {
      emptyMessage = "No canonical activity events are available for this page.";
    }
  }
  const loadedCount = events.length;
  const renderedCount = Math.min(loadedCount, MAX_RENDERED_EVENT_NODES);
  const orderLabel = "Newest first";
  const summary = filtered
    ? `Showing ${loadedCount} loaded event${loadedCount === 1 ? "" : "s"} of ${totalHistory} total history event${totalHistory === 1 ? "" : "s"}; filter type ${filterType}.`
    : `Showing ${loadedCount} loaded event${loadedCount === 1 ? "" : "s"} of ${totalHistory} total history event${totalHistory === 1 ? "" : "s"}.`;
  return {
    kind: "activity",
    malformed: input.malformed === true,
    projectId,
    validId,
    displayId,
    events,
    loadedCount,
    renderedCount,
    renderedLimit: MAX_RENDERED_EVENT_NODES,
    retainedLimit: MAX_RETAINED_EVENTS,
    count: loadedCount,
    totalHistory,
    filterType,
    filtered,
    eventTypes,
    limit,
    limitOptions: ACTIVITY_LIMIT_OPTIONS.slice(),
    before: isValidActivityCursor(input.before) ? parseActivityCursor(input.before).cursor : null,
    nextBefore,
    hasMore,
    order: ACTIVITY_ORDER,
    orderLabel,
    empty,
    emptyMessage,
    summary,
    revision: typeof input.revision === "string" ? input.revision : null,
    limitation: ACTIVITY_LIMITATION,
  };
}

export function buildActivityViewModel(data, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const malformed = !isPlainObject(data) || !Array.isArray(data.events);
  const source = isPlainObject(data) ? data : {};
  const rawEvents = Array.isArray(source.events) ? source.events : [];
  const events = [];
  for (const rawEvent of rawEvents) {
    const normalized = normalizeActivityEvent(rawEvent, { now: opts.now });
    if (normalized) {
      events.push(normalized);
    }
  }
  events.sort((left, right) => right.ordinal - left.ordinal);
  const requestedProjectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  const sourceProjectId = routesCore.isValidProjectId(source.project_id) ? source.project_id : null;
  return buildActivityModelFromParts({
    malformed,
    projectId: sourceProjectId || requestedProjectId,
    requestedProjectId,
    displayId: source.project_id || opts.projectId,
    events,
    filterType: opts.filterType,
    knownTypes: Array.isArray(opts.knownTypes)
      ? opts.knownTypes
      : events.map((event) => event.eventType),
    limit: source.limit === undefined ? opts.limit : source.limit,
    before: source.before,
    nextBefore: source.next_before,
    hasMore: source.has_more === true,
    totalHistory: source.total_history,
    revision: typeof opts.revision === "string" ? opts.revision : (typeof source.revision === "string" ? source.revision : null),
  });
}

/**
 * Merge a refetched newest-first page into an existing loaded timeline.
 *
 * Dedupes by canonical cursor/ordinal. If a full page of newer events no
 * longer overlaps the existing newest event, the loaded window is reset to the
 * incoming page so no ordinal gap can be hidden.
 *
 * @param {Array<object>} existing
 * @param {Array<object>} incoming
 * @param {{limit?: unknown, existingHasMore?: boolean}} [options]
 */
export function mergeActivityPage(existing = [], incoming = [], options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const existingList = Array.isArray(existing) ? existing : [];
  const incomingList = Array.isArray(incoming) ? incoming : [];
  const limit = normalizeActivityLimit(opts.limit);
  if (existingList.length === 0) {
    const cappedIncoming = capActivityEvents(incomingList);
    return {
      events: cappedIncoming,
      reset: true,
      gap: false,
      added: incomingList.length,
      duplicates: 0,
      removed: incomingList.length - cappedIncoming.length,
    };
  }
  if (incomingList.length === 0) {
    const cappedExisting = capActivityEvents(existingList);
    return {
      events: cappedExisting,
      reset: false,
      gap: false,
      added: 0,
      duplicates: 0,
      removed: existingList.length - cappedExisting.length,
    };
  }
  const existingByKey = new Map();
  for (const event of existingList) {
    if (event && typeof event.key === "string") {
      existingByKey.set(event.key, event);
    }
  }
  // Loop/reduce min-max computation instead of spreading arrays into
  // Math.max/Math.min (avoids RangeError on very large histories).
  let highestExisting = null;
  for (const event of existingList) {
    if (event && Number.isInteger(event.ordinal)) {
      if (highestExisting === null || event.ordinal > highestExisting) {
        highestExisting = event.ordinal;
      }
    }
  }
  let lowestIncoming = null;
  for (const event of incomingList) {
    if (event && Number.isInteger(event.ordinal)) {
      if (lowestIncoming === null || event.ordinal < lowestIncoming) {
        lowestIncoming = event.ordinal;
      }
    }
  }
  const gap =
    incomingList.length >= limit &&
    highestExisting !== null &&
    lowestIncoming !== null &&
    lowestIncoming > highestExisting;
  if (gap) {
    const cappedIncoming = capActivityEvents(incomingList);
    return {
      events: cappedIncoming,
      reset: true,
      gap: true,
      added: incomingList.length,
      duplicates: 0,
      removed: existingList.length + (incomingList.length - cappedIncoming.length),
    };
  }
  const incomingNew = incomingList.filter((event) => event && !existingByKey.has(event.key));
  const merged = stateCore.mergeActivityEvents(existingList, incomingList);
  merged.sort((left, right) => right.ordinal - left.ordinal);
  const capped = capActivityEvents(merged);
  const duplicateCount = incomingList.length - incomingNew.length;
  return {
    events: capped,
    reset: false,
    gap: false,
    added: incomingNew.length,
    duplicates: duplicateCount,
    removed: merged.length - capped.length,
  };
}

/**
 * Retain at most the newest `MAX_RETAINED_EVENTS` (or the given lower cap)
 * events from an already newest-first list.
 *
 * @param {Array<object>} events
 * @param {number} [maxEvents]
 * @returns {Array<object>}
 */
export function capActivityEvents(events = [], maxEvents = MAX_RETAINED_EVENTS) {
  const list = Array.isArray(events) ? events.filter(Boolean) : [];
  const cap = Number.isInteger(maxEvents) && maxEvents > 0
    ? Math.min(maxEvents, MAX_RETAINED_EVENTS)
    : MAX_RETAINED_EVENTS;
  if (list.length <= cap) {
    return list.slice();
  }
  return list.slice(0, cap);
}

/**
 * Append an older page using the canonical `before` cursor without duplicates.
 *
 * @param {Array<object>} existing
 * @param {Array<object>} older
 */
export function mergeActivityOlderPage(existing = [], older = []) {
  const existingList = Array.isArray(existing) ? existing : [];
  const olderList = Array.isArray(older) ? older : [];
  const existingKeys = new Set(
    existingList.filter((event) => event && typeof event.key === "string").map((event) => event.key),
  );
  const added = olderList.filter((event) => event && !existingKeys.has(event.key));
  const merged = stateCore.mergeByKey(existingList, olderList, {
    getKey: (event) => (event && typeof event.key === "string" ? event.key : stateCore.getActivityEventKey(event)),
    prependNew: false,
    preferIncoming: true,
  });
  merged.sort((left, right) => right.ordinal - left.ordinal);
  const capped = capActivityEvents(merged);
  return {
    events: capped,
    added: added.length,
    duplicates: olderList.length - added.length,
    removed: merged.length - capped.length,
  };
}

// --------------------------------------------------------------------------- aria-live announcer

function resolveTimerSource(options = {}) {
  const source = options && options.timers && typeof options.timers === "object"
    ? options.timers
    : null;
  const setTimer = source && typeof source.setTimeout === "function"
    ? (fn, ms) => source.setTimeout(fn, ms)
    : (typeof globalThis !== "undefined" && typeof globalThis.setTimeout === "function"
      ? (fn, ms) => globalThis.setTimeout(fn, ms)
      : null);
  const clearTimer = source && typeof source.clearTimeout === "function"
    ? (id) => source.clearTimeout(id)
    : (typeof globalThis !== "undefined" && typeof globalThis.clearTimeout === "function"
      ? (id) => globalThis.clearTimeout(id)
      : null);
  return { setTimer, clearTimer };
}

/**
 * Create a polite aria-live announcer backed by the shared state queue.
 *
 * Initial-load announcements are suppressed until `completeInitialLoad()`.
 * Refresh announcements coalesce; connection transitions are announced once
 * per change; delivery is throttled by the queue and written to the live
 * region via textContent.
 */
export function createActivityAnnouncer(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const nowFn =
    typeof opts.now === "function"
      ? opts.now
      : (typeof opts.clock === "function" ? opts.clock : () => Date.now());
  const queue =
    opts.queue && typeof opts.queue.announceRefresh === "function"
      ? opts.queue
      : stateCore.createAnnouncementQueue({
        suppressInitial: opts.suppressInitial !== false,
        maxQueue: Number.isInteger(opts.maxQueue) && opts.maxQueue > 0 ? opts.maxQueue : 4,
        minIntervalMs:
          typeof opts.minIntervalMs === "number" && Number.isFinite(opts.minIntervalMs) && opts.minIntervalMs >= 0
            ? opts.minIntervalMs
            : 1000,
        now: nowFn,
      });
  const { setTimer, clearTimer } = resolveTimerSource(opts);
  const scheduling = opts.scheduling === true;
  let liveRegion = null;
  let lastText = "";
  let timer = null;
  let microtaskPending = false;
  let destroyed = false;

  function setLiveRegion(element) {
    liveRegion = element || null;
    if (liveRegion && lastText) {
      domCore.setText(liveRegion, lastText);
    }
  }

  function clearScheduled() {
    if (timer !== null) {
      if (clearTimer) {
        try {
          clearTimer(timer);
        } catch {
          // Timer cleanup is best effort.
        }
      }
      timer = null;
    }
  }

  function flush(nowValue) {
    if (destroyed) {
      return null;
    }
    const text = queue.drain(nowValue);
    if (text !== null && text !== undefined) {
      lastText = text;
      if (liveRegion) {
        domCore.setText(liveRegion, text);
      }
      return text;
    }
    return null;
  }

  function drainAvailable() {
    let guard = 0;
    while (queue.nextDelay() === 0 && guard < 16) {
      const text = flush();
      if (text === null) {
        break;
      }
      guard += 1;
    }
  }

  function scheduleTimer() {
    if (destroyed) {
      return;
    }
    if (timer !== null) {
      clearScheduled();
    }
    const delay = queue.nextDelay();
    if (delay === null || delay <= 0 || !scheduling || !setTimer) {
      return;
    }
    timer = setTimer(() => {
      timer = null;
      if (destroyed) {
        return;
      }
      drainAvailable();
      scheduleTimer();
    }, delay);
    if (timer && typeof timer === "object" && typeof timer.unref === "function") {
      try {
        timer.unref();
      } catch {
        // Timer unref is an optional Node convenience.
      }
    }
  }

  function scheduleDeferred() {
    if (destroyed || microtaskPending) {
      return;
    }
    microtaskPending = true;
    const run = () => {
      microtaskPending = false;
      if (destroyed) {
        return;
      }
      drainAvailable();
      scheduleTimer();
    };
    if (typeof queueMicrotask === "function") {
      queueMicrotask(run);
    } else if (typeof Promise !== "undefined") {
      Promise.resolve().then(run);
    } else {
      run();
    }
  }

  function scheduleImmediate() {
    if (destroyed) {
      return;
    }
    drainAvailable();
    scheduleTimer();
  }

  function schedule() {
    scheduleDeferred();
  }

  function announceRefresh(update = {}) {
    if (destroyed) {
      return false;
    }
    const result = queue.announceRefresh(update);
    scheduleDeferred();
    return result;
  }

  function announceConnection(state) {
    if (destroyed) {
      return false;
    }
    const normalized = typeof state === "string" ? state.trim().toLowerCase() : "";
    let result;
    if (normalized === "polling") {
      // The shared state queue only knows connected/reconnecting/disconnected;
      // carry the distinct polling fallback message through the generic entry.
      result = queue.announce(sseCore.POLLING_MESSAGE, {
        kind: "connection",
        coalesceKey: "connection",
      });
    } else {
      result = queue.announceConnection(normalized);
    }
    if (result === true) {
      scheduleImmediate();
    } else {
      scheduleDeferred();
    }
    return result;
  }

  function completeInitialLoad() {
    if (destroyed) {
      return { alreadyReady: true, connectionAnnounced: false };
    }
    const result = queue.completeInitialLoad();
    if (result && result.connectionAnnounced) {
      scheduleImmediate();
    } else {
      scheduleDeferred();
    }
    return result;
  }

  function reset() {
    clearScheduled();
    queue.reset();
    lastText = "";
    if (liveRegion) {
      domCore.setText(liveRegion, "");
    }
  }

  function destroy() {
    destroyed = true;
    clearScheduled();
    liveRegion = null;
  }

  function getLastText() {
    return lastText;
  }

  return {
    queue,
    setLiveRegion,
    flush,
    schedule,
    announceRefresh,
    announceConnection,
    completeInitialLoad,
    reset,
    destroy,
    getLastText,
    getSnapshot: () => ({ ...queue.getSnapshot(), lastText }),
  };
}

/**
 * Create an announcer facade that defers to the shell's persistent live
 * region/queue (avoiding a duplicate view live region and duplicate
 * announcements).
 */
function createShellBackedActivityAnnouncer(context) {
  return {
    setLiveRegion() {},
    flush(nowValue) {
      return typeof context.flushAnnouncements === "function"
        ? context.flushAnnouncements(nowValue)
        : null;
    },
    announceRefresh(update) {
      return typeof context.announceRefresh === "function" ? context.announceRefresh(update) : false;
    },
    announceConnection(state) {
      return typeof context.announceConnection === "function" ? context.announceConnection(state) : false;
    },
    completeInitialLoad() {
      // The shell owns initial-load completion after the first route/view load.
      return { alreadyReady: true, connectionAnnounced: false };
    },
    reset() {},
    destroy() {},
    getLastText() {
      return typeof context.getAnnouncementText === "function" ? context.getAnnouncementText() : "";
    },
    getSnapshot() {
      return typeof context.getAnnouncementSnapshot === "function"
        ? context.getAnnouncementSnapshot()
        : { queueLength: 0 };
    },
  };
}

// --------------------------------------------------------------------------- rendering helpers

export function renderConnectionBanner(doc, state, refs = {}) {
  const normalized = sseCore.normalizeSseState(state);
  const presentation = appCore.getConnectionPresentation(normalized);
  const info = sseCore.getConnectionStatusInfo(normalized);
  const wrapper = domCore.createElement(
    "section",
    {
      className: `vc-connection tone-${presentation.tone}`,
      attrs: {
        "data-role": "connection-status",
        "data-connection": presentation.state,
        "data-tone": presentation.tone,
        "aria-label": "Live update connection status",
      },
    },
    doc,
  );
  const badge = domCore.createElement(
    "span",
    {
      className: `status-badge vc-connection-badge tone-${presentation.tone}`,
      attrs: {
        "data-status": presentation.state,
        "data-tone": presentation.tone,
        role: "img",
        "aria-label": `${presentation.label}: ${info.message}`,
      },
    },
    doc,
  );
  const icon = domCore.createElement("span", {
    className: "status-icon",
    attrs: { "aria-hidden": "true" },
    text: presentation.icon,
  }, doc);
  const label = domCore.createElement("span", {
    className: "status-label",
    text: presentation.label,
  }, doc);
  domCore.appendChildren(badge, [icon, " ", label], doc);
  const bannerText = presentation.banner || `${presentation.label}.`;
  const banner = domCore.createElement(
    "p",
    {
      className: `vc-connection-text${presentation.banner ? " vc-banner-text" : ""}`,
      attrs: {
        "data-role": "activity-connection-banner",
        "data-connection": presentation.state,
        "data-tone": presentation.tone,
      },
      text: bannerText,
    },
    doc,
  );
  if (presentation.state === "connected") {
    try {
      banner.setAttribute("hidden", "true");
    } catch {
      // Hidden attribute is best effort on restricted elements.
    }
  }
  domCore.appendChildren(wrapper, [badge, banner], doc);
  refs.connectionStatus = wrapper;
  refs.connectionBadge = badge;
  refs.connectionIcon = icon;
  refs.connectionLabel = label;
  refs.connectionBanner = banner;
  return wrapper;
}

function setElementHidden(element, hidden) {
  if (!element) {
    return;
  }
  const value = Boolean(hidden);
  if (value) {
    if (typeof element.setAttribute === "function") {
      try {
        element.setAttribute("hidden", "true");
      } catch {
        // Ignore restricted elements.
      }
    }
  } else if (typeof element.removeAttribute === "function") {
    try {
      element.removeAttribute("hidden");
    } catch {
      // Ignore restricted elements.
    }
  }
}

function applyConnectionToRefs(refs, state) {
  if (!refs || !refs.connectionStatus) {
    return;
  }
  const normalized = sseCore.normalizeSseState(state);
  const presentation = appCore.getConnectionPresentation(normalized);
  const info = sseCore.getConnectionStatusInfo(normalized);
  try {
    domCore.setAttributeSafe(refs.connectionStatus, "data-connection", presentation.state);
    domCore.setAttributeSafe(refs.connectionStatus, "data-tone", presentation.tone);
    domCore.setAttributeSafe(refs.connectionStatus, "class", `vc-connection tone-${presentation.tone}`);
  } catch {
    // Attribute updates are best effort.
  }
  if (refs.connectionBadge) {
    try {
      domCore.setAttributeSafe(refs.connectionBadge, "data-status", presentation.state);
      domCore.setAttributeSafe(refs.connectionBadge, "data-tone", presentation.tone);
      domCore.setAttributeSafe(refs.connectionBadge, "class", `status-badge vc-connection-badge tone-${presentation.tone}`);
      domCore.setAttributeSafe(refs.connectionBadge, "aria-label", `${presentation.label}: ${info.message}`);
    } catch {
      // Attribute updates are best effort.
    }
  }
  if (refs.connectionIcon) {
    domCore.setText(refs.connectionIcon, presentation.icon);
  }
  if (refs.connectionLabel) {
    domCore.setText(refs.connectionLabel, presentation.label);
  }
  if (refs.connectionBanner) {
    domCore.setText(refs.connectionBanner, presentation.banner || `${presentation.label}.`);
    try {
      domCore.setAttributeSafe(refs.connectionBanner, "data-connection", presentation.state);
      domCore.setAttributeSafe(refs.connectionBanner, "data-tone", presentation.tone);
    } catch {
      // Attribute updates are best effort.
    }
    setElementHidden(refs.connectionBanner, presentation.state === "connected");
  }
}

function renderActivityEvent(doc, event) {
  const li = domCore.createElement(
    "li",
    {
      className: "vc-timeline-item",
      attrs: {
        "data-role": "activity-event-item",
        "data-cursor": event.cursor,
        "data-ordinal": String(event.ordinal),
        "data-event-type": event.eventType,
      },
    },
    doc,
  );
  const article = domCore.createElement(
    "article",
    {
      className: "vc-event",
      attrs: {
        "data-role": "activity-event",
        "data-cursor": event.cursor,
        "data-ordinal": String(event.ordinal),
        "data-event-type": event.eventType,
        "aria-label": event.ariaLabel,
      },
    },
    doc,
  );
  const header = domCore.createElement("div", { className: "vc-event-header" }, doc);
  const typeNode = domCore.createElement("h4", {
    className: "vc-event-type",
    text: event.eventType,
  }, doc);
  const badges = domCore.createElement("div", { className: "vc-event-meta" }, doc);
  const ordinalBadge = domCore.createElement("span", {
    className: "vc-ordinal-badge",
    attrs: {
      "data-role": "event-ordinal",
      "aria-label": `History ordinal ${event.ordinal}`,
      role: "img",
    },
    text: `#${event.ordinal}`,
  }, doc);
  const cursorNode = domCore.createElement("span", {
    className: "vc-cursor mono",
    attrs: { "data-role": "event-cursor" },
    text: `Cursor ${event.cursor}`,
  }, doc);
  domCore.appendChildren(badges, [ordinalBadge, " ", cursorNode], doc);
  domCore.appendChildren(header, [typeNode, badges], doc);

  const timeAttrs = { "data-role": "event-time" };
  if (event.atIso) {
    timeAttrs.datetime = event.atIso;
  }
  const timeNode = domCore.createElement("time", {
    className: "vc-event-time",
    attrs: timeAttrs,
    text: event.at,
  }, doc);
  const timeLine = domCore.createElement("p", { className: "vc-event-time-line" }, doc);
  domCore.appendChildren(timeLine, [timeNode], doc);
  if (event.atRelative) {
    domCore.appendChildren(timeLine, [` (${event.atRelative})`], doc);
  }

  const detailsChildren = [];
  if (event.details.length === 0) {
    detailsChildren.push(domCore.createElement("p", {
      className: "empty-message vc-no-details",
      text: "No details recorded.",
    }, doc));
  } else {
    detailsChildren.push(
      renderDefinitionList(
        doc,
        event.details.map((row) => ({ label: row.key, value: row.value })),
        {
          className: "definition-list vc-details",
          ariaLabel: `Details for event ${event.cursor}`,
        },
      ),
    );
  }
  const detailsSection = domCore.createElement("div", { className: "vc-event-details" }, doc);
  domCore.appendChildren(detailsSection, detailsChildren, doc);

  domCore.appendChildren(article, [header, timeLine, detailsSection], doc);
  domCore.appendChildren(li, [article], doc);
  return li;
}

function renderFilterControls(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const group = domCore.createElement("div", {
    className: "vc-filter-group",
    attrs: { role: "group", "aria-label": "Filter activity by event type" },
  }, doc);
  if (isPlainObject(opts.refs)) {
    opts.refs.filterGroup = group;
  }
  const types = ["all", ...model.eventTypes];
  for (const type of types) {
    const value = type === "all" ? null : type;
    const pressed = value === null ? model.filterType === null : model.filterType === value;
    const label = type === "all" ? "All types" : type;
    domCore.appendChildren(
      group,
      [
        createControlButton(doc, {
          label,
          role: "filter-event-type",
          className: pressed ? "vc-control vc-chip is-active" : "vc-control vc-chip",
          focusKey: `vc:activity:filter:${type}`,
          pressed,
          attrs: { "data-event-type": type },
          ariaLabel: value === null ? "Show all event types" : `Filter by event type ${type}`,
          onClick: () => {
            if (typeof opts.onFilterType === "function") {
              opts.onFilterType(value);
            }
          },
        }),
      ],
      doc,
    );
  }
  return group;
}

function renderLimitControls(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const group = domCore.createElement("div", {
    className: "vc-filter-group",
    attrs: { role: "group", "aria-label": "Activity page size" },
  }, doc);
  if (isPlainObject(opts.refs)) {
    opts.refs.limitGroup = group;
  }
  for (const option of model.limitOptions) {
    const pressed = model.limit === option;
    domCore.appendChildren(
      group,
      [
        createControlButton(doc, {
          label: `${option} per page`,
          role: "page-size",
          className: pressed ? "vc-control vc-chip is-active" : "vc-control vc-chip",
          focusKey: `vc:activity:limit:${option}`,
          pressed,
          attrs: { "data-limit": String(option) },
          ariaLabel: `Show ${option} events per page`,
          onClick: () => {
            if (typeof opts.onLimitChange === "function") {
              opts.onLimitChange(option);
            }
          },
        }),
      ],
      doc,
    );
  }
  return group;
}

function renderNoticePanel(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(opts.error);
  const kind = opts.kind || (info.degraded ? "degraded" : "error");
  const panel = renderStatusPanel(doc, kind, {
    title: opts.title || (info.degraded ? "Activity refresh degraded" : "Activity refresh failed"),
    detail: opts.detail || info.message,
    errorCode: info.code,
    limitation: opts.limitation || ACTIVITY_LIMITATION,
    recoveryLinks: Array.isArray(opts.recoveryLinks) ? opts.recoveryLinks : [],
  });
  if (typeof opts.onRetry === "function") {
    domCore.appendChildren(
      panel,
      [
        createControlButton(doc, {
          label: opts.retryLabel || "Retry",
          role: opts.retryRole || "retry",
          focusKey: opts.retryFocusKey || "vc:activity:retry",
          onClick: opts.onRetry,
        }),
      ],
      doc,
    );
  }
  return panel;
}

function buildActivityBadges(model) {
  const badges = [
    {
      key: "activity-loaded",
      label: `${model.loadedCount} loaded event${model.loadedCount === 1 ? "" : "s"}`,
      icon: "≡",
      tone: "completed",
      description: `${model.loadedCount} activity events are retained in the loaded window.`,
    },
    {
      key: "activity-total",
      label: `${model.totalHistory} total`,
      icon: "Σ",
      tone: "derived",
      description: `${model.totalHistory} canonical history events exist.`,
    },
  ];
  if (model.filtered) {
    badges.push({
      key: `activity-filter:${model.filterType}`,
      label: `Filter: ${model.filterType}`,
      icon: "◇",
      tone: "waiting",
      description: `Only events of type ${model.filterType} are shown.`,
    });
  }
  return badges;
}

function activityEventSignature(event) {
  if (!event || typeof event !== "object") {
    return "";
  }
  return JSON.stringify([
    event.key,
    event.cursor,
    event.ordinal,
    event.eventType,
    event.at,
    event.atIso,
    event.atRelative,
    event.ariaLabel,
    Array.isArray(event.details) ? event.details.map((row) => [row.key, row.value]) : [],
  ]);
}

function renderedWindowNote(model) {
  if (model.loadedCount <= model.renderedCount) {
    return `Bounded timeline: showing all ${model.loadedCount} loaded event${model.loadedCount === 1 ? "" : "s"} (retains up to ${MAX_RETAINED_EVENTS}; renders up to ${MAX_RENDERED_EVENT_NODES} event nodes).`;
  }
  return `Bounded timeline: rendering the newest ${model.renderedCount} of ${model.loadedCount} loaded events (retains up to ${MAX_RETAINED_EVENTS}; renders up to ${MAX_RENDERED_EVENT_NODES} event nodes).`;
}

function buildFilterChildren(doc, model, opts) {
  return [
    domCore.createElement("p", {
      className: "section-note",
      text: "Read-only event-type filter and bounded page size. Changing a filter reloads the newest canonical page.",
    }, doc),
    domCore.createElement("h4", { text: "Event type" }, doc),
    renderFilterControls(doc, model, opts),
    domCore.createElement("h4", { text: "Page size" }, doc),
    renderLimitControls(doc, model, opts),
  ];
}

function buildPaginationChildren(doc, model, opts) {
  const loadMoreChildren = [];
  if (model.hasMore && model.nextBefore) {
    const loadingMore = opts.loadingMore === true;
    loadMoreChildren.push(
      createControlButton(doc, {
        label: loadingMore ? "Loading older events..." : "Load older events",
        role: "load-more",
        className: "vc-control vc-load-more",
        focusKey: "vc:activity:load-more",
        disabled: loadingMore,
        attrs: { "data-before": model.nextBefore },
        ariaLabel: `Load older events before cursor ${model.nextBefore}`,
        onClick: () => {
          if (!loadingMore && typeof opts.onLoadMore === "function") {
            opts.onLoadMore();
          }
        },
      }),
    );
    loadMoreChildren.push(
      domCore.createElement("p", {
        className: "section-note",
        text: `Next page uses exclusive cursor before ${model.nextBefore}.`,
      }, doc),
    );
  } else if (!model.empty) {
    loadMoreChildren.push(
      domCore.createElement("p", {
        className: "section-note vc-end-message",
        attrs: { "data-role": "activity-end-message" },
        text: "End of matching history. No older events remain to load.",
      }, doc),
    );
  } else {
    loadMoreChildren.push(
      domCore.createElement("p", {
        className: "section-note vc-end-message",
        attrs: { "data-role": "activity-end-message" },
        text: "No older events to load.",
      }, doc),
    );
  }
  return loadMoreChildren;
}

function buildPaginationSection(doc, model, opts) {
  return renderViewSection(doc, "activity-pagination-heading", "Pagination", buildPaginationChildren(doc, model, opts), {
    role: "activity-pagination",
    description: "Cursor pagination uses the canonical exclusive upper bound h:<ordinal> with a maximum page size of 500 events.",
  });
}

export function renderActivityView(doc, model, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const safeModel = isPlainObject(model) ? model : buildActivityViewModel({}, opts);
  const refs = isPlainObject(opts.refs) ? opts.refs : {};
  const renderedEvents = safeModel.events.slice(0, MAX_RENDERED_EVENT_NODES);
  const section = domCore.createElement(
    "section",
    {
      className: "views-c activity-view",
      attrs: {
        "data-role": "activity-view",
        "aria-labelledby": "activity-view-heading",
      },
    },
    doc,
  );
  refs.section = section;
  refs.eventNodes = new Map();

  domCore.appendChildren(
    section,
    [
      renderViewHeader(doc, {
        headingId: "activity-view-heading",
        title: "Activity",
        projectLine: `Project: ${safeModel.displayId}`,
        badges: buildActivityBadges(safeModel),
        badgeRole: "activity-badges",
        intro: safeModel.summary,
        notes: [
          safeModel.limitation,
          `Order: ${safeModel.orderLabel} (canonical history ordinal descending).`,
          `Bounded view: retains up to ${MAX_RETAINED_EVENTS} newest events and renders up to ${MAX_RENDERED_EVENT_NODES} event nodes.`,
        ],
        refs,
      }),
    ],
    doc,
  );

  if (opts.includeLiveRegion !== false) {
    const liveRegion = domCore.createElement("div", {
      className: "visually-hidden",
      attrs: {
        "data-role": "activity-live-region",
        role: "status",
        "aria-live": "polite",
        "aria-atomic": "true",
      },
      text: typeof opts.liveText === "string" ? opts.liveText : "",
    }, doc);
    refs.liveRegion = liveRegion;
    domCore.appendChildren(section, [liveRegion], doc);
  }

  // Connection status/banner is owned by the persistent shell header/banner;
  // Activity never renders a duplicate connection banner.

  if (opts.refreshError) {
    domCore.appendChildren(
      section,
      [
        renderNoticePanel(doc, {
          error: opts.refreshError,
          title: opts.refreshError.degraded
            ? "Activity refresh degraded"
            : "Activity refresh failed",
          detail: `${normalizeViewError(opts.refreshError).message} Showing previously loaded activity events.`,
          onRetry: opts.onRetry,
          retryLabel: "Refetch activity",
          retryRole: "refetch",
          retryFocusKey: "vc:activity:refetch",
          recoveryLinks: buildViewRecoveryLinks(safeModel.projectId, [{ view: "health" }]),
        }),
      ],
      doc,
    );
  }

  const filtersSection = renderViewSection(
    doc,
    "activity-filters-heading",
    "Filters",
    buildFilterChildren(doc, safeModel, opts),
    {
      role: "activity-filters",
    },
  );
  refs.filtersSection = filtersSection;
  domCore.appendChildren(section, [filtersSection], doc);

  const timelineChildren = [];
  if (opts.loadMoreError) {
    timelineChildren.push(
      renderNoticePanel(doc, {
        error: opts.loadMoreError,
        title: opts.loadMoreError.degraded
          ? "Loading older events degraded"
          : "Loading older events failed",
        detail: `${normalizeViewError(opts.loadMoreError).message} Previously loaded events remain visible.`,
        onRetry: opts.onRetry,
        retryLabel: "Retry loading older events",
        retryRole: "retry",
        retryFocusKey: "vc:activity:load-more",
        recoveryLinks: [],
      }),
    );
  }
  if (safeModel.empty) {
    timelineChildren.push(
      renderStatusPanel(doc, "empty", {
        title: safeModel.filtered ? "No matching events" : "No activity events",
        detail: safeModel.emptyMessage,
        limitation: safeModel.limitation,
      }),
    );
    if (safeModel.filtered && typeof opts.onFilterType === "function") {
      timelineChildren.push(
        createControlButton(doc, {
          label: "Clear event-type filter",
          role: "clear-filter",
          focusKey: "vc:activity:filter:all",
          onClick: () => opts.onFilterType(null),
        }),
      );
    }
  } else {
    const list = domCore.createElement(
      "ol",
      {
        className: "vc-timeline",
        attrs: {
          "data-role": "activity-timeline",
          "aria-label": `Activity timeline, newest first (${safeModel.loadedCount} loaded of ${safeModel.totalHistory}, showing ${renderedEvents.length} rendered)`,
        },
      },
      doc,
    );
    for (const event of renderedEvents) {
      const node = renderActivityEvent(doc, event);
      refs.eventNodes.set(event.key, {
        node,
        signature: activityEventSignature(event),
      });
      if (typeof opts.onEventNodeCreated === "function") {
        opts.onEventNodeCreated(event, node);
      }
      domCore.appendChildren(list, [node], doc);
    }
    refs.timelineList = list;
    timelineChildren.push(list);
    const windowNote = domCore.createElement("p", {
      className: "section-note vc-window-note",
      attrs: { "data-role": "activity-rendered-window" },
      text: renderedWindowNote(safeModel),
    }, doc);
    refs.windowNote = windowNote;
    timelineChildren.push(windowNote);
  }

  const timelineSection = renderViewSection(doc, "activity-timeline-heading", "Timeline", timelineChildren, {
    role: "activity-timeline-section",
    focusKey: "vc:activity:timeline",
    tabIndex: -1,
  });
  refs.timelineSection = timelineSection;
  const paginationSection = buildPaginationSection(doc, safeModel, opts);
  refs.paginationSection = paginationSection;
  domCore.appendChildren(section, [timelineSection, paginationSection], doc);

  if (safeModel.validId) {
    const links = [
      { view: "activity", isActive: true },
      { view: "overview" },
      { view: "health" },
      { view: "documents" },
    ];
    const navLinks = links.map((entry) => ({
      label: routesCore.getViewLabel(entry.view),
      href: routesCore.projectViewHref(safeModel.projectId, entry.view),
      view: entry.view,
      isActive: entry.isActive === true,
      focusKey: `vc:activity:view:${entry.view}`,
    }));
    domCore.appendChildren(
      section,
      [
        renderLinkNav(doc, navLinks, {
          ariaLabel: "Activity related project views",
          role: "activity-links",
          heading: "Related views",
          className: "view-links vc-links",
        }),
      ],
      doc,
    );
  }

  return section;
}

export function renderActivityLoading(doc, projectId = "") {
  const suffix = projectId ? ` for project ${projectId}` : "";
  return renderStatusPanel(doc, "loading", {
    title: "Loading activity",
    detail: `Reading the canonical newest-first activity timeline${suffix} from the local read-only API.`,
    limitation: ACTIVITY_LIMITATION,
  });
}

export function renderActivityEmpty(doc, data, options = {}) {
  const model = buildActivityViewModel(data, options);
  return renderStatusPanel(doc, "empty", {
    title: "No activity events",
    detail: model.emptyMessage,
    limitation: ACTIVITY_LIMITATION,
  });
}

export function renderActivityError(doc, error, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const info = normalizeViewError(error);
  const projectId = routesCore.isValidProjectId(opts.projectId) ? opts.projectId : null;
  return renderNoticePanel(doc, {
    error,
    kind: info.degraded ? "degraded" : "error",
    title: info.degraded ? "Activity unavailable (degraded)" : "Unable to load activity",
    detail: info.message,
    limitation: ACTIVITY_LIMITATION,
    recoveryLinks: buildViewRecoveryLinks(projectId, [
      { view: "health", label: "Project health" },
      { view: "overview", label: "Project overview" },
    ]),
    onRetry: opts.onRetry,
    retryLabel: "Retry loading activity",
    retryRole: "retry",
    retryFocusKey: "vc:activity:retry",
  });
}

// --------------------------------------------------------------------------- mount

function readViewState(context, projectId) {
  try {
    if (typeof context.getViewState === "function") {
      const value = context.getViewState("activity", projectId);
      if (isPlainObject(value)) {
        return value;
      }
    }
    if (
      context.stateStore &&
      typeof context.stateStore.getViewState === "function"
    ) {
      const value = context.stateStore.getViewState("activity", projectId);
      if (isPlainObject(value)) {
        return value;
      }
    }
  } catch {
    // State persistence is best effort.
  }
  return {};
}

function isRealBrowserDocument(doc) {
  if (!doc) {
    return false;
  }
  if (doc.defaultView && typeof doc.defaultView === "object") {
    return true;
  }
  return (
    typeof globalThis !== "undefined" &&
    typeof globalThis.window !== "undefined" &&
    globalThis.document === doc
  );
}

function captureScrollPosition(container, doc, context) {
  const win =
    (context && context.window) ||
    (doc && doc.defaultView) ||
    (typeof globalThis !== "undefined" ? globalThis.window : null);
  let windowY = 0;
  if (win && typeof win.scrollY === "number" && Number.isFinite(win.scrollY)) {
    windowY = win.scrollY;
  } else if (win && typeof win.pageYOffset === "number" && Number.isFinite(win.pageYOffset)) {
    windowY = win.pageYOffset;
  }
  const containerTop =
    container && typeof container.scrollTop === "number" && Number.isFinite(container.scrollTop)
      ? container.scrollTop
      : 0;
  return { windowY, containerTop };
}

function restoreScrollPosition(position, container, doc, context) {
  if (!position) {
    return;
  }
  const win =
    (context && context.window) ||
    (doc && doc.defaultView) ||
    (typeof globalThis !== "undefined" ? globalThis.window : null);
  if (win && typeof win.scrollTo === "function") {
    try {
      win.scrollTo(0, position.windowY);
    } catch {
      // Scroll restoration is best effort.
    }
  } else if (win && typeof win.scrollY === "number") {
    try {
      win.scrollY = position.windowY;
    } catch {
      // Scroll restoration is best effort.
    }
  }
  if (container && typeof container.scrollTop === "number") {
    try {
      container.scrollTop = position.containerTop;
    } catch {
      // Scroll restoration is best effort.
    }
  }
}

function normalizeApiResult(result) {
  if (
    isPlainObject(result) &&
    result.ok === true &&
    Object.prototype.hasOwnProperty.call(result, "data") &&
    Object.prototype.hasOwnProperty.call(result, "revision")
  ) {
    return { data: result.data, revision: typeof result.revision === "string" ? result.revision : null };
  }
  return { data: result, revision: null };
}

function normalizeDomains(domains) {
  const input = Array.isArray(domains) ? domains : (typeof domains === "string" ? [domains] : []);
  const seen = new Set();
  const out = [];
  for (const item of input) {
    if (typeof item !== "string") {
      continue;
    }
    const cleaned = item.trim().toLowerCase().replace(/[^a-z0-9_-]/g, "");
    if (cleaned && !seen.has(cleaned)) {
      seen.add(cleaned);
      out.push(cleaned);
    }
  }
  return out;
}

export async function mount(container, context = {}) {
  const ctx = isPlainObject(context) ? context : {};
  const doc =
    (container && container.ownerDocument) ||
    ctx.document ||
    (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!container || !doc) {
    throw new Error("Activity view requires a container and document.");
  }
  function perfNow() {
    if (typeof performance !== "undefined" && typeof performance.now === "function") {
      return performance.now();
    }
    return Date.now();
  }
  const apiGet = resolveApiGet(ctx);
  const apiGetEnvelope = typeof ctx.apiGetEnvelope === "function"
    ? (path) => ctx.apiGetEnvelope(path)
    : null;
  async function fetchActivityResult(path) {
    if (apiGetEnvelope) {
      return apiGetEnvelope(path);
    }
    return apiGet(path);
  }
  const shellQueueMode =
    typeof ctx.announceRefresh === "function" && typeof ctx.announceConnection === "function";
  const projectId = resolveProjectId(ctx);
  const state = {
    destroyed: false,
    generation: 0,
    loadMoreToken: 0,
    loadingMore: false,
    events: [],
    meta: {
      before: null,
      nextBefore: null,
      hasMore: false,
      totalHistory: 0,
      order: ACTIVITY_ORDER,
    },
    knownTypes: [],
    renderedTypesKey: "",
    filterType: null,
    limit: ACTIVITY_DEFAULT_LIMIT,
    revision: null,
    connection: "disconnected",
    initialConnectionDone: false,
    lastConnectionState: "disconnected",
    previousModel: null,
    initialError: null,
    refreshError: null,
    loadMoreError: null,
    initialResult: null,
    sse: null,
    sseUnsubscribe: null,
    refs: {},
    liveText: "",
    metrics: {
      fullRenders: 0,
      incrementalPatches: 0,
      eventNodesCreated: 0,
      eventNodesReused: 0,
      eventNodesRemoved: 0,
      refreshRequests: 0,
      skippedRefreshes: 0,
      initialRenderMs: null,
      lastRefreshMs: null,
      lastLoadMoreMs: null,
    },
  };
  const timers = ctx.timers && typeof ctx.timers === "object" ? ctx.timers : null;
  const announcer = shellQueueMode
    ? createShellBackedActivityAnnouncer(ctx)
    : createActivityAnnouncer({
      now: typeof ctx.clock === "function"
        ? ctx.clock
        : (typeof ctx.nowMs === "function" ? ctx.nowMs : undefined),
      minIntervalMs:
        typeof ctx.announcementMinIntervalMs === "number" ? ctx.announcementMinIntervalMs : 1000,
      maxQueue: Number.isInteger(ctx.announcementMaxQueue) ? ctx.announcementMaxQueue : 4,
      timers,
      scheduling: Boolean(timers) || isRealBrowserDocument(doc),
    });

  void ensureViewsCStylesheet(ctx, doc);

  if (!projectId) {
    const invalid = {
      code: "invalid_project_id",
      message: "Project id is invalid or not allowed.",
      status: 0,
    };
    replaceContainer(container, [renderActivityError(doc, invalid, { projectId: null, onRetry: null })]);
    return {
      refresh: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      retry: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      loadMore: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      setFilterType: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      setLimit: () => Promise.resolve({ ok: false, reason: "invalid_project_id" }),
      flushAnnouncements: () => null,
      getAnnouncements: () => announcer.getSnapshot(),
      getState: () => ({ projectId: null }),
      getRenderStats: () => ({ ...state.metrics, retainedEvents: 0, renderedNodes: 0 }),
      unmount() {
        state.destroyed = true;
        announcer.destroy();
      },
      getModel: () => null,
    };
  }

  const viewState = readViewState(ctx, projectId);
  const initialType =
    viewState.filters && isPlainObject(viewState.filters)
      ? normalizeActivityType(viewState.filters.type)
      : null;
  state.filterType = initialType;
  state.limit = normalizeActivityLimit(
    viewState.limit !== undefined
      ? viewState.limit
      : (viewState.filters && viewState.filters.limit !== undefined
        ? viewState.filters.limit
        : ctx.limit),
  );
  state.revision =
    typeof viewState.revision === "string" && viewState.revision
      ? viewState.revision
      : (typeof ctx.revision === "string" && ctx.revision ? ctx.revision : null);

  function updateViewState(patch) {
    if (!isPlainObject(patch)) {
      return;
    }
    try {
      if (typeof ctx.updateViewState === "function") {
        ctx.updateViewState(patch);
      } else if (ctx.stateStore && typeof ctx.stateStore.updateViewState === "function") {
        ctx.stateStore.updateViewState("activity", patch, projectId);
      }
    } catch {
      // State persistence is best effort and never blocks rendering.
    }
  }

  function currentFilters() {
    const current = readViewState(ctx, projectId);
    return current.filters && isPlainObject(current.filters) ? { ...current.filters } : {};
  }

  function persistState(extra = {}) {
    const filters = currentFilters();
    if (state.filterType) {
      filters.type = state.filterType;
    } else {
      delete filters.type;
    }
    if (state.limit !== ACTIVITY_DEFAULT_LIMIT) {
      filters.limit = state.limit;
    } else {
      delete filters.limit;
    }
    const patch = { filters, limit: state.limit };
    if (typeof state.revision === "string" && state.revision) {
      patch.revision = state.revision;
    }
    updateViewState({ ...patch, ...extra });
  }

  function composeModel() {
    const model = buildActivityModelFromParts({
      projectId,
      requestedProjectId: projectId,
      displayId: projectId,
      events: state.events,
      filterType: state.filterType,
      knownTypes: state.knownTypes,
      limit: state.limit,
      before: state.meta.before,
      nextBefore: state.meta.nextBefore,
      hasMore: state.meta.hasMore,
      totalHistory: state.meta.totalHistory,
      revision: state.revision,
    });
    state.previousModel = model;
    return model;
  }

  function rememberTypes(model, pageEvents) {
    const set = new Set(state.knownTypes);
    for (const item of Array.isArray(model.eventTypes) ? model.eventTypes : []) {
      const normalized = normalizeActivityType(item);
      if (normalized) {
        set.add(normalized);
      }
    }
    for (const event of Array.isArray(pageEvents) ? pageEvents : []) {
      if (event && normalizeActivityType(event.eventType)) {
        set.add(event.eventType);
      }
    }
    state.knownTypes = Array.from(set).sort();
  }

  function interactiveOptions(extra = {}) {
    return {
      loadingMore: state.loadingMore,
      onFilterType: (type) => {
        void setFilterType(type);
      },
      onLimitChange: (limit) => {
        void setLimit(limit);
      },
      onLoadMore: () => {
        void loadMore();
      },
      onRetry: () => {
        void retry();
      },
      ...extra,
    };
  }

  function replaceNode(parent, oldNode, newNode) {
    if (!parent || !oldNode || !newNode) {
      return false;
    }
    if (typeof parent.replaceChild === "function") {
      try {
        parent.replaceChild(newNode, oldNode);
        return true;
      } catch {
        // Fall back to manual removal/insertion below.
      }
    }
    const children = Array.isArray(parent.childNodes) ? parent.childNodes : [];
    const index = children.indexOf(oldNode);
    if (index < 0) {
      return false;
    }
    if (typeof parent.removeChild === "function") {
      parent.removeChild(oldNode);
    }
    if (typeof parent.insertBefore === "function") {
      const reference = parent.childNodes[index] || null;
      parent.insertBefore(newNode, reference);
      return true;
    }
    if (typeof parent.appendChild === "function") {
      parent.appendChild(newNode);
      return true;
    }
    return false;
  }

  function renderView(options = {}) {
    const opts = isPlainObject(options) ? options : {};
    const focusKey = opts.focusKey !== undefined ? opts.focusKey : captureFocusKey(container, doc);
    const scroll = opts.scroll || captureScrollPosition(container, doc, ctx);
    const model = composeModel();
    state.refs = {};
    state.renderedTypesKey = model.eventTypes.join("|");
    const view = renderActivityView(doc, model, {
      ...interactiveOptions(),
      liveText: announcer.getLastText(),
      loadingMore: state.loadingMore,
      refreshError: state.refreshError,
      loadMoreError: state.loadMoreError,
      now: ctx.now,
      includeLiveRegion: !shellQueueMode,
      refs: state.refs,
      onEventNodeCreated: () => {
        state.metrics.eventNodesCreated += 1;
      },
    });
    replaceContainer(container, [view]);
    announcer.setLiveRegion(state.refs.liveRegion || null);
    const restored = restoreFocusKey(container, focusKey);
    if (!restored && focusKey === "vc:activity:load-more") {
      restoreFocusKey(container, "vc:activity:timeline");
    }
    restoreScrollPosition(scroll, container, doc, ctx);
    state.metrics.fullRenders += 1;
  }

  function updateBadgeRow(model) {
    const refs = state.refs;
    if (!refs || !refs.header || !refs.badgeRow) {
      return;
    }
    const nextRow = renderBadgeRow(doc, buildActivityBadges(model), { role: "activity-badges" });
    if (nextRow && replaceNode(refs.header, refs.badgeRow, nextRow)) {
      refs.badgeRow = nextRow;
    }
  }

  function updateFiltersSection(model) {
    const refs = state.refs;
    if (!refs || !refs.section || !refs.filtersSection) {
      return;
    }
    const typesKey = model.eventTypes.join("|");
    if (typesKey === state.renderedTypesKey) {
      return;
    }
    const nextSection = renderViewSection(
      doc,
      "activity-filters-heading",
      "Filters",
      buildFilterChildren(doc, model, interactiveOptions()),
      { role: "activity-filters" },
    );
    if (replaceNode(refs.section, refs.filtersSection, nextSection)) {
      refs.filtersSection = nextSection;
      state.renderedTypesKey = typesKey;
    }
  }

  function reconcileTimeline(model) {
    const refs = state.refs;
    const list = refs && refs.timelineList;
    if (!list || typeof list.appendChild !== "function") {
      return false;
    }
    const desired = model.events.slice(0, MAX_RENDERED_EVENT_NODES);
    const existingMap = refs.eventNodes instanceof Map ? refs.eventNodes : new Map();
    const nextMap = new Map();
    for (const event of desired) {
      const signature = activityEventSignature(event);
      const existing = existingMap.get(event.key);
      if (existing && existing.node && existing.signature === signature) {
        nextMap.set(event.key, existing);
        state.metrics.eventNodesReused += 1;
      } else {
        const node = renderActivityEvent(doc, event);
        nextMap.set(event.key, { node, signature });
        state.metrics.eventNodesCreated += 1;
      }
    }
    for (const [key, entry] of existingMap.entries()) {
      const next = nextMap.get(key);
      if (!next || next.node !== entry.node) {
        if (entry.node && entry.node.parentNode === list && typeof list.removeChild === "function") {
          list.removeChild(entry.node);
          state.metrics.eventNodesRemoved += 1;
        }
      }
    }
    for (let index = 0; index < desired.length; index += 1) {
      const key = desired[index].key;
      const node = nextMap.get(key).node;
      const current = list.childNodes[index] || null;
      if (current === node) {
        continue;
      }
      if (typeof list.insertBefore === "function") {
        list.insertBefore(node, current);
      } else {
        if (node.parentNode === list && typeof list.removeChild === "function") {
          list.removeChild(node);
        }
        list.appendChild(node);
      }
    }
    refs.eventNodes = nextMap;
    try {
      domCore.setAttributeSafe(
        list,
        "aria-label",
        `Activity timeline, newest first (${model.loadedCount} loaded of ${model.totalHistory}, showing ${desired.length} rendered)`,
      );
    } catch {
      // Attribute update is best effort on restricted elements.
    }
    return true;
  }

  function renderIncremental(options = {}) {
    const opts = isPlainObject(options) ? options : {};
    const refs = state.refs;
    if (
      !refs ||
      !refs.section ||
      !container.childNodes ||
      container.childNodes[0] !== refs.section
    ) {
      return false;
    }
    const model = composeModel();
    if (model.empty) {
      return false;
    }
    const focusKey = opts.focusKey !== undefined ? opts.focusKey : captureFocusKey(container, doc);
    const scroll = opts.scroll || captureScrollPosition(container, doc, ctx);
    if (!reconcileTimeline(model)) {
      return false;
    }
    if (refs.intro) {
      domCore.setText(refs.intro, model.summary);
    }
    updateBadgeRow(model);
    updateFiltersSection(model);
    if (refs.windowNote) {
      domCore.setText(refs.windowNote, renderedWindowNote(model));
    }
    if (refs.paginationSection && refs.section) {
      const nextPagination = buildPaginationSection(doc, model, interactiveOptions());
      if (!replaceNode(refs.section, refs.paginationSection, nextPagination)) {
        return false;
      }
      refs.paginationSection = nextPagination;
    }
    state.metrics.incrementalPatches += 1;
    const restored = restoreFocusKey(container, focusKey);
    if (!restored && focusKey === "vc:activity:load-more") {
      restoreFocusKey(container, "vc:activity:timeline");
    }
    restoreScrollPosition(scroll, container, doc, ctx);
    return true;
  }

  function patchPaginationForLoading() {
    const refs = state.refs;
    if (!refs || !refs.section || !refs.paginationSection) {
      return false;
    }
    const model = composeModel();
    const nextPagination = buildPaginationSection(doc, model, interactiveOptions());
    if (!replaceNode(refs.section, refs.paginationSection, nextPagination)) {
      return false;
    }
    refs.paginationSection = nextPagination;
    return true;
  }

  function renderInitialError(error, focusKey, scroll) {
    const info = normalizeViewError(error);
    state.initialError = info;
    replaceContainer(container, [
      renderActivityError(doc, error, {
        projectId,
        onRetry: () => {
          void retry();
        },
      }),
    ]);
    restoreFocusKey(container, focusKey);
    restoreScrollPosition(scroll, container, doc, ctx);
  }

  async function loadFirstPage(options = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const startedAt = perfNow();
    const opts = isPlainObject(options) ? options : {};
    const refresh = opts.refresh === true && state.events.length > 0;
    const focusKey =
      opts.focusKey !== undefined ? opts.focusKey : captureFocusKey(container, doc);
    const scroll = opts.scroll || captureScrollPosition(container, doc, ctx);
    const generation = ++state.generation;
    const hadRefreshError = Boolean(state.refreshError) || Boolean(state.loadMoreError);
    state.loadMoreToken += 1;
    state.loadingMore = false;
    state.loadMoreError = null;
    state.refreshError = null;
    state.initialError = null;
    domCore.setAttributeSafe(container, "aria-busy", "true");
    if (!refresh && !state.previousModel) {
      replaceContainer(container, [renderActivityLoading(doc, projectId)]);
    }
    try {
      const path = buildActivityApiPath(projectId, {
        limit: state.limit,
        type: state.filterType,
        before: null,
      });
      state.metrics.refreshRequests += 1;
      const rawResult = await fetchActivityResult(path);
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const resolved = normalizeApiResult(rawResult);
      const data = resolved.data;
      if (!isPlainObject(data) || !Array.isArray(data.events)) {
        const shapeError = new Error("Activity response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const revision =
        typeof opts.revision === "string" && opts.revision
          ? opts.revision
          : (resolved.revision || state.revision);
      if (revision) {
        state.revision = revision;
      }
      const pageModel = buildActivityViewModel(data, {
        projectId,
        filterType: state.filterType,
        knownTypes: state.knownTypes,
        limit: state.limit,
        now: ctx.now,
        revision,
      });
      rememberTypes(pageModel, pageModel.events);
      let mergeResult = null;
      if (refresh) {
        const existingHasMore = state.meta.hasMore;
        mergeResult = mergeActivityPage(state.events, pageModel.events, {
          limit: state.limit,
          existingHasMore,
        });
        state.events = capActivityEvents(mergeResult.events);
        state.meta.totalHistory = pageModel.totalHistory;
        if (mergeResult.reset || mergeResult.gap) {
          state.meta.nextBefore = pageModel.nextBefore;
          state.meta.hasMore = pageModel.hasMore;
        } else if (existingHasMore) {
          // Keep the older-page cursor already loaded; new events only extend
          // the top of the timeline.
          state.meta.nextBefore = state.meta.nextBefore || pageModel.nextBefore;
          state.meta.hasMore = true;
          if (!state.meta.nextBefore) {
            state.meta.nextBefore = pageModel.nextBefore;
            state.meta.hasMore = pageModel.hasMore;
          }
        } else {
          state.meta.nextBefore = null;
          state.meta.hasMore = false;
        }
      } else {
        state.events = capActivityEvents(pageModel.events);
        state.meta = {
          before: null,
          nextBefore: pageModel.nextBefore,
          hasMore: pageModel.hasMore,
          totalHistory: pageModel.totalHistory,
          order: pageModel.order,
        };
      }
      state.meta.order = pageModel.order;
      persistState();
      let rendered = false;
      if (refresh && !hadRefreshError) {
        rendered = renderIncremental({ focusKey, scroll });
      }
      if (!rendered) {
        renderView({ focusKey, scroll });
      }
      domCore.setAttributeSafe(container, "aria-busy", "false");
      const elapsed = perfNow() - startedAt;
      if (refresh) {
        state.metrics.lastRefreshMs = elapsed;
      } else {
        state.metrics.initialRenderMs = elapsed;
      }
      return {
        ok: true,
        model: state.previousModel,
        merged: mergeResult,
        revision: state.revision,
      };
    } catch (error) {
      if (state.destroyed || generation !== state.generation) {
        return { ok: false, reason: "superseded" };
      }
      const info = normalizeViewError(error);
      domCore.setAttributeSafe(container, "aria-busy", "false");
      if (state.events.length > 0 || state.previousModel) {
        state.refreshError = info;
        renderView({ focusKey, scroll });
      } else {
        renderInitialError(error, focusKey, scroll);
      }
      return { ok: false, error: info };
    }
  }

  async function loadMore() {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    if (state.loadingMore) {
      return { ok: false, reason: "in_flight" };
    }
    if (!state.meta.hasMore || !state.meta.nextBefore) {
      return { ok: false, reason: "no_more" };
    }
    const startedAt = perfNow();
    const before = state.meta.nextBefore;
    const focusKey = captureFocusKey(container, doc);
    const scroll = captureScrollPosition(container, doc, ctx);
    const listGeneration = state.generation;
    const token = ++state.loadMoreToken;
    const hadLoadMoreError = Boolean(state.loadMoreError);
    state.loadingMore = true;
    state.loadMoreError = null;
    if (!patchPaginationForLoading()) {
      renderView({ focusKey, scroll });
    } else {
      restoreScrollPosition(scroll, container, doc, ctx);
    }
    try {
      const path = buildActivityApiPath(projectId, {
        limit: state.limit,
        type: state.filterType,
        before,
      });
      state.metrics.refreshRequests += 1;
      const rawResult = await fetchActivityResult(path);
      if (
        state.destroyed ||
        token !== state.loadMoreToken ||
        listGeneration !== state.generation
      ) {
        return { ok: false, reason: "superseded" };
      }
      const resolved = normalizeApiResult(rawResult);
      const data = resolved.data;
      if (!isPlainObject(data) || !Array.isArray(data.events)) {
        const shapeError = new Error("Activity page response was not in the expected shape.");
        shapeError.code = "invalid_response";
        shapeError.name = "ApiError";
        throw shapeError;
      }
      const revision =
        typeof resolved.revision === "string" && resolved.revision
          ? resolved.revision
          : state.revision;
      if (revision) {
        state.revision = revision;
      }
      const pageModel = buildActivityViewModel(data, {
        projectId,
        filterType: state.filterType,
        knownTypes: state.knownTypes,
        limit: state.limit,
        now: ctx.now,
        revision,
      });
      rememberTypes(pageModel, pageModel.events);
      const merged = mergeActivityOlderPage(state.events, pageModel.events);
      state.events = capActivityEvents(merged.events);
      state.meta.totalHistory = pageModel.totalHistory;
      const noProgress =
        pageModel.hasMore &&
        pageModel.nextBefore !== null &&
        pageModel.nextBefore === before;
      if (noProgress) {
        state.meta.hasMore = false;
        state.meta.nextBefore = null;
        const cursorError = new Error("Server returned a non-advancing activity cursor.");
        cursorError.code = "invalid_cursor";
        cursorError.name = "ApiError";
        state.loadMoreError = normalizeViewError(cursorError);
      } else {
        state.meta.hasMore = pageModel.hasMore;
        state.meta.nextBefore = pageModel.hasMore ? pageModel.nextBefore : null;
      }
      state.loadingMore = false;
      persistState();
      let rendered = false;
      if (!hadLoadMoreError && !noProgress) {
        rendered = renderIncremental({ focusKey, scroll });
      }
      if (!rendered) {
        renderView({ focusKey, scroll });
      }
      state.metrics.lastLoadMoreMs = perfNow() - startedAt;
      return {
        ok: true,
        model: state.previousModel,
        added: merged.added,
        duplicates: merged.duplicates,
      };
    } catch (error) {
      if (
        state.destroyed ||
        token !== state.loadMoreToken ||
        listGeneration !== state.generation
      ) {
        return { ok: false, reason: "superseded" };
      }
      state.loadingMore = false;
      state.loadMoreError = normalizeViewError(error);
      renderView({ focusKey, scroll });
      return { ok: false, error: state.loadMoreError };
    }
  }

  async function setFilterType(nextType) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    let normalized = null;
    if (nextType !== null && nextType !== undefined && nextType !== "") {
      normalized = normalizeActivityType(nextType);
      if (!normalized) {
        const info = {
          code: "invalid_filter",
          message: "Event type filter is not valid.",
          status: 400,
          degraded: false,
        };
        state.refreshError = info;
        if (state.previousModel) {
          renderView({});
        }
        return { ok: false, error: info };
      }
    }
    if (normalized === state.filterType) {
      return { ok: true, unchanged: true };
    }
    state.filterType = normalized;
    state.events = [];
    state.meta = {
      before: null,
      nextBefore: null,
      hasMore: false,
      totalHistory: 0,
      order: ACTIVITY_ORDER,
    };
    state.previousModel = null;
    state.refreshError = null;
    state.loadMoreError = null;
    persistState();
    const focusKey = captureFocusKey(container, doc);
    const scroll = captureScrollPosition(container, doc, ctx);
    return loadFirstPage({ focusKey, scroll });
  }

  async function setLimit(nextLimit) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const normalized = normalizeActivityLimit(nextLimit);
    if (normalized === state.limit) {
      return { ok: true, unchanged: true };
    }
    state.limit = normalized;
    state.events = [];
    state.meta = {
      before: null,
      nextBefore: null,
      hasMore: false,
      totalHistory: 0,
      order: ACTIVITY_ORDER,
    };
    state.previousModel = null;
    state.refreshError = null;
    state.loadMoreError = null;
    persistState();
    const focusKey = captureFocusKey(container, doc);
    const scroll = captureScrollPosition(container, doc, ctx);
    return loadFirstPage({ focusKey, scroll });
  }

  async function retry() {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const focusKey = captureFocusKey(container, doc);
    if (state.loadMoreError && state.events.length > 0 && state.meta.hasMore) {
      state.loadMoreError = null;
      return loadMore();
    }
    return loadFirstPage({
      refresh: state.events.length > 0,
      focusKey,
    });
  }

  async function refreshFromSource(info = {}) {
    if (state.destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const payload = isPlainObject(info) ? info : {};
    const revision = typeof payload.revision === "string" ? payload.revision : undefined;
    const domains = normalizeDomains(
      Array.isArray(payload.changedDomains)
        ? payload.changedDomains
        : (Array.isArray(payload.changed_domains)
          ? payload.changed_domains
          : (typeof payload.changedDomains === "string"
            ? [payload.changedDomains]
            : (typeof payload.changed_domains === "string" ? [payload.changed_domains] : []))),
    );
    if (domains.length > 0 && !domains.includes("history")) {
      // Non-history changes do not affect the activity timeline; skip the
      // refetch and DOM rebuild entirely.
      state.metrics.skippedRefreshes += 1;
      return { ok: false, skipped: true, reason: "domain_not_relevant", domains: domains.slice() };
    }
    if (!domains.includes("history")) {
      domains.push("history");
    }
    const result = await loadFirstPage({
      refresh: true,
      revision,
      focusKey: captureFocusKey(container, doc),
    });
    if (result.ok) {
      announcer.announceRefresh({
        domains,
        revision: result.revision || state.revision,
        projectId,
      });
    }
    return result;
  }

  function handleSseStatus(info) {
    if (state.destroyed) {
      return;
    }
    const rawState = isPlainObject(info)
      ? (info.state || info.connectionState)
      : info;
    const normalized = sseCore.normalizeSseState(rawState);
    state.connection = normalized;
    if (typeof ctx.setConnectionState === "function") {
      try {
        ctx.setConnectionState(normalized);
      } catch {
        // Shell status updates are best effort.
      }
    }
    if (shellQueueMode) {
      if (typeof ctx.setConnectionState !== "function") {
        announcer.announceConnection(normalized);
      }
      return;
    }
    if (!state.initialConnectionDone) {
      if (normalized === "connected" || normalized === "disconnected" || normalized === "polling") {
        state.initialConnectionDone = true;
        state.lastConnectionState = normalized;
      }
      return;
    }
    if (normalized === state.lastConnectionState) {
      return;
    }
    state.lastConnectionState = normalized;
    announcer.announceConnection(normalized);
  }

  function setupSse() {
    if (state.sse) {
      return;
    }
    let client = null;
    let created = false;
    if (ctx.sseClient && typeof ctx.sseClient === "object") {
      client = ctx.sseClient;
    } else {
      const autoCreate =
        ctx.sse !== false &&
        ctx.disableSse !== true &&
        (ctx.enableSse === true ||
          typeof ctx.eventSourceFactory === "function" ||
          typeof ctx.createSseClient === "function" ||
          isRealBrowserDocument(doc));
      if (autoCreate) {
        const factory =
          typeof ctx.createSseClient === "function"
            ? ctx.createSseClient
            : sseCore.createSseClient;
        try {
          client = factory(projectId, {
            eventSourceFactory: ctx.eventSourceFactory,
            EventSource: ctx.EventSource,
            fetchImpl: ctx.fetchImpl,
            timers: ctx.timers,
            retryMs: ctx.retryMs,
            maxRetryMs: ctx.maxRetryMs,
            maxReconnectAttempts: ctx.maxReconnectAttempts,
            pollIntervalMs: ctx.pollIntervalMs,
            pollTimeoutMs: ctx.pollTimeoutMs,
            coalesceMs: ctx.coalesceMs,
            onRefetch: (info) => refreshFromSource(info),
            onStatusChange: (info) => handleSseStatus(info),
          });
          created = true;
        } catch {
          client = null;
        }
      }
    }
    if (!client) {
      return;
    }
    state.sse = client;
    if (!created) {
      if (typeof client.subscribeStatus === "function") {
        try {
          const unsubscribe = client.subscribeStatus((info) => handleSseStatus(info));
          state.sseUnsubscribe = typeof unsubscribe === "function" ? unsubscribe : null;
        } catch {
          // Status subscription is best effort.
        }
      }
      try {
        const currentStatus =
          typeof client.getStatus === "function"
            ? client.getStatus()
            : (typeof client.getState === "function" && client.getState()
              ? client.getState().status
              : null);
        if (currentStatus) {
          handleSseStatus({ state: currentStatus });
        }
      } catch {
        // Current status sync is best effort.
      }
    }
    if (typeof client.start === "function") {
      try {
        client.start();
      } catch {
        // Client start failures leave the connection status unchanged.
      }
    }
  }

  function renderedNodeCount() {
    const list = state.refs && state.refs.timelineList;
    if (list && Array.isArray(list.childNodes)) {
      return list.childNodes.length;
    }
    return state.refs && state.refs.eventNodes instanceof Map ? state.refs.eventNodes.size : 0;
  }

  state.initialResult = await loadFirstPage({});
  if (!state.destroyed) {
    announcer.completeInitialLoad();
    const fatalInitial =
      state.initialError &&
      (state.initialError.code === "invalid_project_id" ||
        state.initialError.code === "project_not_found");
    if (!fatalInitial) {
      setupSse();
    }
  }

  return {
    refresh(info = {}) {
      if (state.destroyed) {
        return Promise.resolve({ ok: false, reason: "unmounted" });
      }
      return refreshFromSource(info);
    },
    retry() {
      return retry();
    },
    loadMore() {
      return loadMore();
    },
    setFilterType(type) {
      return setFilterType(type);
    },
    setLimit(limit) {
      return setLimit(limit);
    },
    flushAnnouncements(nowValue) {
      return announcer.flush(nowValue);
    },
    getAnnouncements() {
      return announcer.getSnapshot();
    },
    getConnectionState() {
      return state.connection;
    },
    getRenderStats() {
      return {
        ...state.metrics,
        retainedEvents: state.events.length,
        renderedNodes: renderedNodeCount(),
      };
    },
    getState() {
      return {
        projectId,
        filterType: state.filterType,
        limit: state.limit,
        events: state.events.map((event) => ({ cursor: event.cursor, ordinal: event.ordinal })),
        retainedCount: state.events.length,
        renderedCount: renderedNodeCount(),
        nextBefore: state.meta.nextBefore,
        hasMore: state.meta.hasMore,
        totalHistory: state.meta.totalHistory,
        revision: state.revision,
        connection: state.connection,
        loadingMore: state.loadingMore,
        refreshError: state.refreshError,
        loadMoreError: state.loadMoreError,
        renderStats: { ...state.metrics, retainedEvents: state.events.length, renderedNodes: renderedNodeCount() },
      };
    },
    unmount() {
      if (state.destroyed) {
        return;
      }
      // Publish a truthful neutral idle state to the shell BEFORE destroying
      // the view/stopping the SSE client so navigation Activity -> Documents
      // never leaves a stale connected/disconnected header/banner.
      if (typeof ctx.setConnectionState === "function") {
        try {
          ctx.setConnectionState("idle");
        } catch {
          // Shell status updates are best effort.
        }
      }
      state.connection = "disconnected";
      state.lastConnectionState = "disconnected";
      state.destroyed = true;
      state.generation += 1;
      state.loadMoreToken += 1;
      if (typeof state.sseUnsubscribe === "function") {
        try {
          state.sseUnsubscribe();
        } catch {
          // Unsubscribe cleanup is best effort.
        }
        state.sseUnsubscribe = null;
      }
      if (state.sse) {
        const client = state.sse;
        state.sse = null;
        for (const method of ["stop", "close", "destroy"]) {
          if (typeof client[method] === "function") {
            try {
              client[method]();
            } catch {
              // Client shutdown is best effort.
            }
            break;
          }
        }
      }
      announcer.destroy();
      state.refs = {};
    },
    getModel() {
      return state.previousModel;
    },
    lastResult: state.initialResult,
  };
}

export default {
  ACTIVITY_API_SUFFIX,
  ACTIVITY_DEFAULT_LIMIT,
  ACTIVITY_LIMITATION,
  ACTIVITY_LIMIT_OPTIONS,
  ACTIVITY_MAX_LIMIT,
  ACTIVITY_ORDER,
  ACTIVITY_RENDER_BUDGET_MS,
  ACTIVITY_REFRESH_BUDGET_MS,
  MAX_RENDERED_EVENT_NODES,
  MAX_RETAINED_EVENTS,
  VIEW_MODULE_STYLESHEET,
  VIEW_STYLESHEET,
  activityApiPath,
  buildActivityApiPath,
  buildActivityViewModel,
  buildViewRecoveryLinks,
  capActivityEvents,
  createActivityAnnouncer,
  createControlButton,
  ensureViewsCStylesheet,
  isValidActivityCursor,
  mergeActivityOlderPage,
  mergeActivityPage,
  mount,
  normalizeActivityDetails,
  normalizeActivityEvent,
  normalizeActivityLimit,
  normalizeActivityType,
  parseActivityCursor,
  renderActivityEmpty,
  renderActivityError,
  renderActivityLoading,
  renderActivityView,
  renderClockMeta,
  renderConnectionBanner,
  renderViewHeader,
  renderViewSection,
  styles,
};
