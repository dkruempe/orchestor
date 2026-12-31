/**
 * Accessible workflow filter/search UI component (Phase 3, FR-020 / US-008).
 *
 * Renders labeled, keyboard-operable controls for free-text search plus exact
 * filters for status, freshness, wave, assigned agent, agent profile and
 * review-gate status. Shows active-filter chips with remove buttons, result
 * counts, clear-all, an accessible empty-result message and a polite live
 * region (routed through the shell announcement queue when available).
 *
 * The component separates DOM rendering from the pure filter state in
 * `filter-state.mjs` / `filters.mjs`:
 *   - `mount(container, options)` builds the controls and returns a handle;
 *   - `update(target, update)` (or handle.update/refresh) updates model/filter
 *     state in place without rebuilding inputs, preserving focus, selection,
 *     filters and collapsed state across SSE refreshes;
 *   - view state and serialized URL query are persisted through the shell
 *     state store (`updateViewState`) when provided.
 *
 * All DOM is created through safe helpers (`dom.mjs`): text nodes only, no
 * markup-string sinks and no external resources. CSS is loaded through
 * `styles.mjs` (`/static/css/filters.css`) without editing index.html.
 */
import * as domCore from "../dom.mjs";
import * as stylesCore from "../styles.mjs";
import * as filterState from "../filter-state.mjs";
import { createFilters, parseFilters } from "../filters.mjs";

export const FILTERS_STYLESHEET = "/static/css/filters.css";
export const FILTERS_MODULE_STYLESHEET = stylesCore.normalizeStylesheetPath(FILTERS_STYLESHEET);
export const styles = Object.freeze([FILTERS_MODULE_STYLESHEET]);
export const FILTERS_MODULE_VERSION = "1.0";
export const FILTER_TARGET_SIZE_PX = 24;
export const FILTER_UI_BUDGET_MS = filterState.FILTER_UI_UPDATE_BUDGET_MS;
export const FILTER_UI_BUDGET = filterState.FILTER_UI_BUDGET;
export const FILTER_INPUT_COALESCE_MS = filterState.FILTER_INPUT_COALESCE_MS;
export const FILTER_SEARCH_FIELDS = filterState.FILTER_SEARCH_FIELDS;
export const DEFAULT_FILTERS_ID_PREFIX = "workflow-filter";
export const WORKFLOW_FILTERS_HEADING = "Filter workflow";
export const WORKFLOW_FILTERS_INSTRUCTIONS =
  "Search task id, title or objective and combine exact filters. Filters update the workflow immediately and persist across refreshes. Clear a chip or use Clear all filters to reset.";
export const NO_ACTIVE_FILTERS_MESSAGE = "No filters active.";
export const FILTER_EMPTY_TITLE_FILTERED = "No matching tasks";
export const FILTER_EMPTY_TITLE_NO_PLAN = "No plan loaded";

export const FILTER_CONTROL_DEFINITIONS = filterState.FILTER_CONTROL_DEFINITIONS;
export const CLEAR_ALL_FOCUS_KEY = filterState.CLEAR_ALL_FOCUS_KEY;
const CONTROL_DEFINITION_BY_KEY = new Map(
  FILTER_CONTROL_DEFINITIONS.map((definition) => [definition.key, definition]),
);

const handlesByContainer = new WeakMap();
let instanceCounter = 0;

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function resolveDocument(container, context) {
  return (
    (container && container.ownerDocument) ||
    (context && context.document) ||
    (typeof globalThis !== "undefined" && globalThis.document ? globalThis.document : null)
  );
}

function resolveStylesApi(context, doc) {
  const ctx = isPlainObject(context) ? context : {};
  if (typeof ctx.loadStylesheet === "function") {
    return { load: ctx.loadStylesheet, custom: true };
  }
  if (ctx.styles && typeof ctx.styles.loadStylesheet === "function") {
    return { load: ctx.styles.loadStylesheet.bind(ctx.styles), custom: ctx.styles !== stylesCore };
  }
  return { load: stylesCore.loadStylesheet, custom: false };
}

/**
 * Load `filters.css` through the injected `styles.mjs` loader (or context
 * override). Failures never block mounting.
 *
 * @param {object} [context]
 * @param {Document} [doc]
 * @returns {Promise<unknown>}
 */
export function ensureFiltersStylesheet(context = {}, doc) {
  const ctx = isPlainObject(context) ? context : {};
  const documentRef = doc || ctx.document || null;
  const { load, custom } = resolveStylesApi(ctx, documentRef);
  if (typeof load !== "function") {
    return Promise.resolve(null);
  }
  if (!documentRef || typeof documentRef.createElement !== "function") {
    return Promise.resolve(null);
  }
  if (!custom && !documentRef.defaultView) {
    // Avoid creating a real loader link/timer for injected DOM fakes.
    return Promise.resolve(null);
  }
  try {
    const result = load(FILTERS_STYLESHEET, { doc: documentRef });
    if (result && typeof result.then === "function") {
      return result.catch(() => null);
    }
    return Promise.resolve(result === undefined ? null : result);
  } catch {
    return Promise.resolve(null);
  }
}

function setHidden(element, hidden) {
  if (!element) {
    return;
  }
  const value = Boolean(hidden);
  if ("hidden" in element) {
    try {
      element.hidden = value;
    } catch {
      // Fall back to the attribute below.
    }
  }
  if (value) {
    if (typeof element.setAttribute === "function") {
      element.setAttribute("hidden", "");
    }
  } else if (typeof element.removeAttribute === "function") {
    element.removeAttribute("hidden");
  }
}

function setDisabled(element, disabled) {
  if (!element) {
    return;
  }
  const value = Boolean(disabled);
  element.disabled = value;
  try {
    if (value) {
      domCore.setAttributeSafe(element, "disabled", "");
      domCore.setAttributeSafe(element, "aria-disabled", "true");
    } else {
      if (typeof element.removeAttribute === "function") {
        element.removeAttribute("disabled");
      }
      domCore.setAttributeSafe(element, "aria-disabled", "false");
    }
  } catch {
    // State reflection is best effort.
  }
}

function normalizeSearchDraft(value) {
  if (value === null || value === undefined) {
    return "";
  }
  return String(value)
    .replace(/[\u0000-\u001f\u007f]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 240);
}

function parseDelayMs(value, fallback) {
  if (value === undefined || value === null) {
    return fallback;
  }
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? Math.floor(parsed) : fallback;
}

function resolveInputCoalesceOptions(opts) {
  const raw = isPlainObject(opts) ? opts : {};
  const explicitDelay =
    raw.debounceMs !== undefined
      ? raw.debounceMs
      : raw.filterDebounceMs !== undefined
        ? raw.filterDebounceMs
        : raw.inputCoalesceMs !== undefined
          ? raw.inputCoalesceMs
          : raw.coalesceMs;
  const delayMs = parseDelayMs(explicitDelay, filterState.FILTER_INPUT_COALESCE_MS);
  let enabled = false;
  if (raw.coalesceInput === true || raw.coalesceSearch === true || raw.debounceInput === true) {
    enabled = true;
  }
  if (explicitDelay !== undefined) {
    enabled = true;
  }
  if (raw.coalesceInput === false) {
    enabled = false;
  }
  const timerApi = isPlainObject(raw.timer) ? raw.timer : {};
  const setTimeoutFn =
    typeof raw.setTimeout === "function"
      ? raw.setTimeout
      : typeof timerApi.setTimeout === "function"
        ? timerApi.setTimeout.bind(timerApi)
        : undefined;
  const clearTimeoutFn =
    typeof raw.clearTimeout === "function"
      ? raw.clearTimeout
      : typeof timerApi.clearTimeout === "function"
        ? timerApi.clearTimeout.bind(timerApi)
        : undefined;
  const nowFn =
    typeof raw.now === "function"
      ? raw.now
      : typeof raw.clock === "function"
        ? raw.clock
        : isPlainObject(raw.clock) && typeof raw.clock.now === "function"
          ? () => raw.clock.now()
          : undefined;
  return { enabled, delayMs, setTimeout: setTimeoutFn, clearTimeout: clearTimeoutFn, now: nowFn };
}

/**
 * Return child nodes as a plain array from Arrays, real NodeList/HTMLCollection
 * objects, and non-Array array-like objects exposing `length`/`item`/indexes.
 * Null-safe: missing/invalid childNodes yield an empty list.
 */
function collectChildNodes(root) {
  const collection = root && root.childNodes;
  if (!collection) {
    return [];
  }
  if (Array.isArray(collection)) {
    return collection;
  }
  if (typeof collection === "string") {
    return [];
  }
  const out = [];
  if (typeof collection.length === "number") {
    const length = Math.max(0, Math.floor(collection.length));
    for (let index = 0; index < length; index += 1) {
      let child = null;
      if (typeof collection.item === "function") {
        try {
          child = collection.item(index);
        } catch {
          child = null;
        }
      }
      if ((child === null || child === undefined) && index < collection.length) {
        try {
          child = collection[index];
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
  if (
    typeof Symbol !== "undefined" &&
    typeof collection[Symbol.iterator] === "function"
  ) {
    try {
      return Array.from(collection);
    } catch {
      return out;
    }
  }
  return out;
}

function walkElements(root, out = []) {
  if (!root) {
    return out;
  }
  if (root.nodeType === 1) {
    out.push(root);
  }
  for (const child of collectChildNodes(root)) {
    walkElements(child, out);
  }
  return out;
}

function findByFocusKey(root, focusKey) {
  if (!root || typeof focusKey !== "string" || !focusKey) {
    return null;
  }
  for (const element of walkElements(root)) {
    if (
      typeof element.getAttribute === "function" &&
      element.getAttribute("data-focus-key") === focusKey
    ) {
      return element;
    }
  }
  return null;
}

function captureFocusKey(container, doc) {
  const active = domCore.getActiveElement(doc);
  if (!active) {
    return null;
  }
  let node = active;
  let guard = 0;
  while (node && guard < 16) {
    guard += 1;
    if (node === container) {
      return null;
    }
    if (typeof node.getAttribute === "function") {
      const key = node.getAttribute("data-focus-key");
      if (typeof key === "string" && key) {
        return key;
      }
    }
    node = node.parentNode || null;
  }
  return null;
}

function focusByKey(root, focusKey) {
  const element = findByFocusKey(root, focusKey);
  if (!element) {
    return false;
  }
  return domCore.focusElement(element);
}

function focusTargetOrFallback(root, focusKey) {
  if (focusByKey(root, focusKey)) {
    return true;
  }
  const chipPrefix = `${filterState.FILTER_FOCUS_PREFIX}:chip:`;
  if (typeof focusKey === "string" && focusKey.startsWith(chipPrefix)) {
    const key = focusKey.slice(chipPrefix.length);
    return focusByKey(root, filterState.filterControlFocusKey(key));
  }
  return false;
}

function controlId(prefix, key) {
  if (key === "agentProfile") {
    return `${prefix}-agent-profile`;
  }
  if (key === "reviewGate") {
    return `${prefix}-review-gate`;
  }
  return `${prefix}-${key}`;
}

function resolveInitialFilters(context, persisted, location) {
  if (context.filters !== undefined) {
    return createFilters(context.filters);
  }
  if (context.filterQuery !== undefined) {
    return parseFilters(context.filterQuery);
  }
  if (isPlainObject(context.state) && isPlainObject(context.state.filters)) {
    return createFilters(context.state.filters);
  }
  if (isPlainObject(persisted)) {
    if (persisted.filters !== undefined) {
      return createFilters(persisted.filters);
    }
    if (persisted.filterQuery !== undefined) {
      return parseFilters(persisted.filterQuery);
    }
    if (persisted.queryString !== undefined) {
      return parseFilters(persisted.queryString);
    }
  }
  const hash = location && typeof location.hash === "string" ? location.hash : "";
  if (hash.includes("?")) {
    return filterState.parseFilterUrl(hash).filters;
  }
  return createFilters({});
}

function readPersistedViewState(context, projectId) {
  const ctx = isPlainObject(context) ? context : {};
  try {
    if (typeof ctx.getViewState === "function") {
      const value = ctx.getViewState("workflow", projectId);
      if (isPlainObject(value)) {
        return value;
      }
    }
    if (ctx.stateStore && typeof ctx.stateStore.getViewState === "function") {
      const value = ctx.stateStore.getViewState("workflow", projectId);
      if (isPlainObject(value)) {
        return value;
      }
    }
  } catch {
    // View state read is best effort.
  }
  return isPlainObject(ctx.viewState) ? ctx.viewState : {};
}

function resolveLocation(context, doc) {
  if (context && context.location && typeof context.location === "object") {
    return context.location;
  }
  const win =
    (context && context.window) ||
    (doc && doc.defaultView) ||
    (typeof globalThis !== "undefined" ? globalThis.window : null);
  return win && win.location ? win.location : null;
}

function headingTagFor(level) {
  const value = Number(level);
  if (value === 2) {
    return "h2";
  }
  if (value === 4) {
    return "h4";
  }
  return "h3";
}

function nowMs() {
  if (typeof globalThis !== "undefined" && globalThis.performance && typeof globalThis.performance.now === "function") {
    return globalThis.performance.now();
  }
  return Date.now();
}

function normalizeScheduleOptions(options) {
  const opts = isPlainObject(options) ? options : {};
  return {
    source: typeof opts.source === "string" && opts.source ? opts.source : "user",
    announce: opts.announce !== undefined ? Boolean(opts.announce) : true,
    persist: opts.persist !== false && opts.persistViewState !== false,
    focusTarget: opts.focusTarget,
  };
}

function mergePendingFilterRequests(previous, next) {
  const prev = isPlainObject(previous) ? previous : {};
  const incoming = isPlainObject(next) ? next : {};
  const previousUpdates = isPlainObject(prev.updates) ? prev.updates : {};
  const incomingUpdates = isPlainObject(incoming.updates) ? incoming.updates : {};
  const order = [];
  const seen = new Set();
  const pushKey = (key) => {
    if (typeof key !== "string" || !key || seen.has(key)) {
      return;
    }
    seen.add(key);
    order.push(key);
  };
  for (const key of Array.isArray(prev.order) ? prev.order : Object.keys(previousUpdates)) {
    pushKey(key);
  }
  for (const key of Array.isArray(incoming.order) ? incoming.order : Object.keys(incomingUpdates)) {
    pushKey(key);
  }
  const updates = {};
  for (const key of order) {
    if (Object.prototype.hasOwnProperty.call(incomingUpdates, key)) {
      updates[key] = incomingUpdates[key];
    } else if (Object.prototype.hasOwnProperty.call(previousUpdates, key)) {
      updates[key] = previousUpdates[key];
    }
  }
  return {
    kind: "filter-update",
    updates,
    order,
    source:
      incoming.source !== undefined
        ? incoming.source
        : prev.source !== undefined
          ? prev.source
          : "user",
    announce: incoming.announce !== undefined ? incoming.announce : prev.announce,
    persist: incoming.persist !== undefined ? incoming.persist : prev.persist,
    focusTarget:
      incoming.focusTarget !== undefined ? incoming.focusTarget : prev.focusTarget,
  };
}

/**
 * Mount the workflow filter controls inside `container`.
 *
 * @param {Element} container
 * @param {object} [options] shell context + filter options (`model`, `filters`,
 *   `selection`, `collapsed`, `revision`, `onChange`, `announce`, `headingLevel`,
 *   `idPrefix`, `persistViewState`, `styles`, `document`, `window`, `stateStore`)
 * @returns {object} controller handle
 */
export function mount(container, options = {}) {
  if (!container || typeof container.appendChild !== "function") {
    throw new TypeError("Workflow filters require a container element with appendChild.");
  }
  const raw = isPlainObject(options) ? options : {};
  const ctx = isPlainObject(raw.context) ? { ...raw.context, ...raw } : raw;
  const doc = resolveDocument(container, ctx);
  if (
    !doc ||
    typeof doc.createElement !== "function" ||
    typeof doc.createTextNode !== "function"
  ) {
    throw new TypeError("Workflow filters require a document with DOM creation helpers.");
  }

  const opts = isPlainObject(ctx.filterOptions) ? { ...ctx, ...ctx.filterOptions } : ctx;
  const projectId =
    typeof opts.projectId === "string" && opts.projectId
      ? opts.projectId
      : ctx.route && typeof ctx.route.projectId === "string"
        ? ctx.route.projectId
        : null;
  const idPrefix =
    typeof opts.idPrefix === "string" && opts.idPrefix.trim()
      ? opts.idPrefix.trim()
      : `${DEFAULT_FILTERS_ID_PREFIX}-${++instanceCounter}`;
  const headingTag = headingTagFor(opts.headingLevel === undefined ? 3 : opts.headingLevel);
  const location = resolveLocation(opts, doc);
  const persisted = readPersistedViewState(opts, projectId);

  let state;
  if (
    isPlainObject(opts.state) &&
    isPlainObject(opts.state.filters) &&
    Array.isArray(opts.state.chips)
  ) {
    state = filterState.createFilterUiState({
      ...opts.state,
      projectId: projectId || opts.state.projectId,
      model: opts.model !== undefined ? opts.model : opts.state.model,
    });
  } else {
    const model =
      opts.model !== undefined
        ? opts.model
        : opts.workflowModel !== undefined
          ? opts.workflowModel
          : null;
    const initialFilters = resolveInitialFilters(opts, persisted, location);
    state = filterState.createFilterUiState({
      projectId,
      view: "workflow",
      filters: initialFilters,
      model,
      selection:
        opts.selection !== undefined
          ? opts.selection
          : persisted.selection !== undefined
            ? persisted.selection
            : isPlainObject(opts.state)
              ? opts.state.selection
              : null,
      focus:
        opts.focus !== undefined
          ? opts.focus
          : persisted.focus !== undefined
            ? persisted.focus
            : null,
      collapsed:
        opts.collapsed !== undefined
          ? opts.collapsed
          : persisted.collapsed !== undefined
            ? persisted.collapsed
            : isPlainObject(opts.state)
              ? opts.state.collapsed
              : null,
      revision: opts.revision !== undefined ? opts.revision : persisted.revision,
    });
  }

  void ensureFiltersStylesheet(opts, doc);

  let destroyed = false;
  let lastAnnouncedText = "";
  const listeners = new Set();
  const inputCoalesce = resolveInputCoalesceOptions(opts);
  let scheduler = null;

  const helpId = `${idPrefix}-instructions`;
  const resultsId = `${idPrefix}-results`;
  const headingId = `${idPrefix}-heading`;
  const countsId = `${idPrefix}-counts`;
  const emptyId = `${idPrefix}-empty`;
  const liveId = `${idPrefix}-live`;

  const refs = {
    controls: new Map(),
    selects: new Map(),
    optionSignatures: new Map(),
    clearAll: null,
    chipsList: null,
    counts: null,
    summary: null,
    empty: null,
    live: null,
  };

  function focusKeyForControl(key) {
    return filterState.filterControlFocusKey(key);
  }

  function focusKeyForChip(key) {
    return filterState.filterChipFocusKey(key);
  }

  function onChangePayload(source, change, announcement) {
    return {
      state,
      filters: state.filters,
      queryString: state.queryString,
      result: state.result,
      selection: state.selection,
      focus: state.focus,
      changed: source !== "refresh",
      source,
      change,
      announcement,
    };
  }

  function notifyChange(source, change, announcement) {
    const payload = onChangePayload(source, change, announcement);
    for (const listener of Array.from(listeners)) {
      try {
        listener(payload);
      } catch {
        // Subscriber errors must not break filter interaction.
      }
    }
    if (typeof opts.onChange === "function") {
      try {
        opts.onChange(payload);
      } catch {
        // Callback errors must not break filter interaction.
      }
    }
  }

  function persistViewState() {
    if (opts.persistViewState === false) {
      return;
    }
    const patch = filterState.toFilterViewState(state);
    const targetProjectId = projectId || (typeof opts.projectId === "string" ? opts.projectId : null);
    try {
      if (typeof opts.updateViewState === "function") {
        opts.updateViewState(patch, "workflow", targetProjectId);
      } else if (opts.stateStore && typeof opts.stateStore.updateViewState === "function") {
        opts.stateStore.updateViewState("workflow", patch, targetProjectId);
      }
    } catch {
      // Persistence is best effort and never blocks the controls.
    }
  }

  function emitAnnouncement(change, options = {}) {
    const text = state.announcementText || filterState.buildFilterAnnouncementText(state, change);
    if (!text) {
      return { announced: false, text: "", target: "none", coalesceKey: filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY };
    }
    if (!options.force && text === lastAnnouncedText) {
      return {
        announced: false,
        skippedDuplicate: true,
        text,
        target: "deduped",
        coalesceKey: filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY,
      };
    }
    const shellAnnounce = typeof opts.announce === "function" ? opts.announce : null;
    if (shellAnnounce) {
      const result = filterState.announceFilterState(state, change, {
        announce: shellAnnounce,
        text,
      });
      if (result.announced) {
        lastAnnouncedText = text;
      }
      return {
        ...result,
        target: "shell",
        skippedDuplicate: false,
      };
    }
    if (refs.live) {
      refs.live.textContent = text;
      lastAnnouncedText = text;
      return {
        announced: true,
        text,
        target: "local",
        coalesceKey: filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY,
        skippedDuplicate: false,
      };
    }
    return {
      announced: false,
      text,
      target: "none",
      coalesceKey: filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY,
      skippedDuplicate: false,
    };
  }

  function appendOption(select, value, label) {
    const option = domCore.createElement(
      "option",
      {
        attrs: { value },
        text: label,
      },
      doc,
    );
    select.appendChild(option);
    return option;
  }

  function syncSelectOptions(select, key) {
    const controlModels = filterState.buildFilterControlOptions(state);
    const model = controlModels[key];
    if (!model) {
      return;
    }
    const signatureData = {
      all: model.all.label,
      options: model.options.map((option) => [option.value, option.label, option.count]),
    };
    const signature = JSON.stringify(signatureData);
    if (refs.optionSignatures.get(key) !== signature) {
      domCore.clearElement(select);
      appendOption(select, "", model.all.label);
      for (const option of model.options) {
        const label =
          typeof option.count === "number"
            ? `${option.label} (${option.count})`
            : option.label;
        appendOption(select, option.value, label);
      }
      refs.optionSignatures.set(key, signature);
    }
    const desired = state.filters[key] || "";
    if (select.value !== desired) {
      select.value = desired;
    }
  }

  function syncControls() {
    const active = domCore.getActiveElement(doc);
    for (const definition of FILTER_CONTROL_DEFINITIONS) {
      const control = refs.controls.get(definition.key);
      if (!control) {
        continue;
      }
      if (definition.kind === "search") {
        const desired = state.filters.query || "";
        const current = typeof control.value === "string" ? control.value : "";
        const focusedDraftMatches = active === control && normalizeSearchDraft(current) === desired;
        if (!focusedDraftMatches && current !== desired) {
          control.value = desired;
        }
      } else {
        syncSelectOptions(control, definition.key);
      }
    }
    if (refs.clearAll) {
      setDisabled(refs.clearAll, state.activeCount === 0);
    }
  }

  function renderChips() {
    const list = refs.chipsList;
    if (!list) {
      return;
    }
    domCore.clearElement(list);
    if (state.chips.length === 0) {
      const emptyItem = domCore.createElement(
        "li",
        {
          className: "wf-filter-chip-empty",
          attrs: { "data-role": "no-active-filters" },
          text: NO_ACTIVE_FILTERS_MESSAGE,
        },
        doc,
      );
      list.appendChild(emptyItem);
      return;
    }
    for (const chip of state.chips) {
      const item = domCore.createElement(
        "li",
        {
          className: "wf-filter-chip",
          attrs: {
            "data-role": "filter-chip",
            "data-chip-key": chip.key,
            "data-param": chip.param,
          },
        },
        doc,
      );
      const text = domCore.createElement(
        "span",
        {
          className: "wf-filter-chip-text",
          text: chip.text,
        },
        doc,
      );
      const remove = domCore.createElement(
        "button",
        {
          className: "wf-filter-chip-remove",
          attrs: {
            type: "button",
            "aria-label": chip.ariaLabel,
            title: chip.ariaLabel,
            "data-role": "filter-chip-remove",
            "data-filter-key": chip.key,
            "data-chip-key": chip.key,
            "data-focus-key": chip.focusKey,
          },
          text: "×",
          on: {
            click(event) {
              if (event && typeof event.preventDefault === "function") {
                event.preventDefault();
              }
              handleRemoveChip(chip.key);
            },
          },
        },
        doc,
      );
      domCore.appendChildren(item, [text, remove], doc);
      list.appendChild(item);
    }
  }

  function setPendingIndicator(pending) {
    const root = refs.root;
    if (!root) {
      return;
    }
    try {
      domCore.setAttributeSafe(root, "data-filter-pending", pending ? "true" : "false");
    } catch {
      // Indicator reflection is best effort.
    }
  }

  function buildPendingRequestFromPatch(patch, defaults = {}) {
    const source = isPlainObject(patch) ? patch : {};
    const optionSource = normalizeScheduleOptions({ ...defaults, ...source });
    const updates = {};
    const order = [];
    const seen = new Set();
    const add = (key, value) => {
      const canonical = filterState.canonicalFilterKey(key);
      if (!canonical) {
        return;
      }
      if (!seen.has(canonical)) {
        seen.add(canonical);
        order.push(canonical);
      }
      updates[canonical] = value;
    };
    if (
      Object.prototype.hasOwnProperty.call(source, "filters") ||
      Object.prototype.hasOwnProperty.call(source, "filterQuery") ||
      Object.prototype.hasOwnProperty.call(source, "queryString")
    ) {
      const normalized =
        Object.prototype.hasOwnProperty.call(source, "filters")
          ? createFilters(source.filters)
          : parseFilters(
              Object.prototype.hasOwnProperty.call(source, "filterQuery")
                ? source.filterQuery
                : source.queryString,
            );
      for (const definition of FILTER_CONTROL_DEFINITIONS) {
        add(definition.key, normalized[definition.key] || "");
      }
    } else if (isPlainObject(source.updates)) {
      for (const [key, value] of Object.entries(source.updates)) {
        add(key, value);
      }
    } else if (Object.prototype.hasOwnProperty.call(source, "key")) {
      add(source.key, source.value === undefined ? "" : source.value);
    } else {
      for (const [key, value] of Object.entries(source)) {
        if (
          key === "source" ||
          key === "announce" ||
          key === "persist" ||
          key === "persistViewState" ||
          key === "focusTarget"
        ) {
          continue;
        }
        add(key, value);
      }
    }
    if (order.length === 0) {
      return null;
    }
    return {
      kind: "filter-update",
      updates,
      order,
      source: optionSource.source,
      announce: optionSource.announce,
      persist: optionSource.persist,
      focusTarget: optionSource.focusTarget,
    };
  }

  function applyScheduledRequest(request, meta = {}) {
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        updated: false,
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const payload = isPlainObject(request) ? request : {};
    const updates = isPlainObject(payload.updates) ? payload.updates : {};
    const order = Array.isArray(payload.order) ? payload.order : Object.keys(updates);
    const mergedFilters = { ...state.filters };
    let lastKey = null;
    for (const key of order) {
      if (!Object.prototype.hasOwnProperty.call(updates, key)) {
        continue;
      }
      const canonical = filterState.canonicalFilterKey(key);
      if (!canonical) {
        continue;
      }
      mergedFilters[canonical] = updates[key];
      lastKey = canonical;
    }
    const normalizedFilters = createFilters(mergedFilters);
    const change = lastKey
      ? { type: "set", key: lastKey, value: normalizedFilters[lastKey] }
      : { type: "set-all" };
    const next = filterState.setFilterUiValues(state, normalizedFilters, { change });
    if (next === state) {
      setPendingIndicator(false);
      return {
        ok: true,
        updated: false,
        state,
        result: state.result,
        announcement: { announced: false, text: "", target: "none" },
        budgetMs: FILTER_UI_BUDGET_MS,
        scheduled: true,
        meta,
      };
    }
    const outcome = applyState(next, {
      source: typeof payload.source === "string" && payload.source ? payload.source : "user",
      change: next.lastChange || change,
      announce: payload.announce !== false,
      focusTarget: payload.focusTarget,
      persist: payload.persist !== false,
      fromScheduler: true,
    });
    setPendingIndicator(false);
    return { ...outcome, scheduled: true, meta };
  }

  scheduler = filterState.createFilterInputScheduler({
    delayMs: inputCoalesce.delayMs,
    now: inputCoalesce.now,
    setTimeout: inputCoalesce.setTimeout,
    clearTimeout: inputCoalesce.clearTimeout,
    merge: mergePendingFilterRequests,
    apply: applyScheduledRequest,
  });

  function syncSummary() {
    if (refs.counts) {
      const text = state.resultCountLabel || "0 tasks";
      if (refs.counts.textContent !== text) {
        refs.counts.textContent = text;
      }
    }
    if (refs.summary) {
      const text = state.summaryText || "";
      if (refs.summary.textContent !== text) {
        refs.summary.textContent = text;
      }
      setHidden(refs.summary, !text);
    }
    if (refs.empty) {
      const empty = Boolean(state.isEmpty && state.emptyMessage);
      if (empty) {
        if (refs.empty.textContent !== state.emptyMessage) {
          refs.empty.textContent = state.emptyMessage;
        }
        domCore.setAttributeSafe(
          refs.empty,
          "data-empty-kind",
          state.isNoPlanEmpty ? "no-plan" : "filtered",
        );
        setHidden(refs.empty, false);
      } else {
        if (refs.empty.textContent !== "") {
          refs.empty.textContent = "";
        }
        if (typeof refs.empty.removeAttribute === "function") {
          refs.empty.removeAttribute("data-empty-kind");
        }
        setHidden(refs.empty, true);
      }
    }
    const root = refs.root;
    if (root) {
      domCore.setAttributeSafe(root, "data-filter-query", state.queryString);
      domCore.setAttributeSafe(root, "data-active-filter-count", String(state.activeCount));
      domCore.setAttributeSafe(root, "data-result-count", String(state.matchedCount));
      domCore.setAttributeSafe(root, "data-total-count", String(state.totalCount));
      domCore.setAttributeSafe(root, "data-empty", state.isEmpty ? "true" : "false");
      domCore.setAttributeSafe(
        root,
        "data-filter-pending",
        scheduler && scheduler.isPending() ? "true" : "false",
      );
    }
  }

  function render(options = {}) {
    const activeInside = domCore.containsFocus(container, doc);
    const captured = activeInside ? captureFocusKey(container, doc) : null;
    syncControls();
    renderChips();
    syncSummary();
    if (destroyed) {
      return;
    }
    if (options.focusTarget) {
      focusTargetOrFallback(refs.root, options.focusTarget);
      return;
    }
    if (activeInside && captured && !domCore.containsFocus(container, doc)) {
      focusTargetOrFallback(refs.root, captured);
    }
  }

  function buildDom() {
    const root = domCore.createElement(
      "section",
      {
        className: "wf-filters workflow-filters",
        attrs: {
          "data-role": "workflow-filters",
          "aria-labelledby": headingId,
        },
      },
      doc,
    );
    refs.root = root;

    const header = domCore.createElement(
      "div",
      { className: "wf-filters-header" },
      doc,
    );
    const heading = domCore.createElement(
      headingTag,
      {
        className: "wf-filters-heading",
        attrs: { id: headingId },
        text: WORKFLOW_FILTERS_HEADING,
      },
      doc,
    );
    const instructions = domCore.createElement(
      "p",
      {
        className: "wf-filters-help",
        attrs: { id: helpId },
        text: WORKFLOW_FILTERS_INSTRUCTIONS,
      },
      doc,
    );
    domCore.appendChildren(header, [heading, instructions], doc);
    root.appendChild(header);

    const controls = domCore.createElement(
      "div",
      {
        className: "wf-filter-controls",
        attrs: {
          role: "search",
          "aria-label": "Workflow filters",
          "data-role": "filter-controls",
        },
      },
      doc,
    );

    const fields = [];
    for (const definition of FILTER_CONTROL_DEFINITIONS) {
      const id = controlId(idPrefix, definition.key);
      const field = domCore.createElement(
        "div",
        {
          className: `wf-filter-field wf-filter-field-${definition.key}`,
          attrs: { "data-filter-field": definition.key },
        },
        doc,
      );
      const label = domCore.createElement(
        "label",
        {
          className: "wf-filter-label",
          attrs: { for: id },
          text: definition.label,
        },
        doc,
      );
      const commonAttrs = {
        id,
        name: definition.param,
        class: definition.kind === "search" ? "wf-filter-input" : "wf-filter-select",
        "data-role": definition.kind === "search" ? "filter-search" : "filter-select",
        "data-filter-key": definition.key,
        "data-focus-key": focusKeyForControl(definition.key),
        "aria-describedby": helpId,
        "aria-controls": resultsId,
      };
      let control;
      if (definition.kind === "search") {
        control = domCore.createElement(
          "input",
          {
            attrs: {
              ...commonAttrs,
              type: "search",
              placeholder: definition.placeholder,
              autocomplete: "off",
              spellcheck: "false",
              "aria-label": definition.label,
            },
            on: {
              input(event) {
                const value =
                  event && event.target && typeof event.target.value === "string"
                    ? event.target.value
                    : control.value;
                handleFilterInput(definition.key, value);
              },
            },
          },
          doc,
        );
      } else {
        control = domCore.createElement(
          "select",
          {
            attrs: {
              ...commonAttrs,
              "aria-label": definition.label,
            },
            on: {
              change(event) {
                const value =
                  event && event.target && typeof event.target.value === "string"
                    ? event.target.value
                    : control.value;
                handleFilterInput(definition.key, value);
              },
            },
          },
          doc,
        );
        refs.selects.set(definition.key, control);
      }
      refs.controls.set(definition.key, control);
      domCore.appendChildren(field, [label, control], doc);
      fields.push(field);
    }

    const actions = domCore.createElement(
      "div",
      { className: "wf-filter-actions" },
      doc,
    );
    refs.clearAll = domCore.createElement(
      "button",
      {
        className: "wf-filter-clear-all",
        attrs: {
          type: "button",
          "aria-label": "Clear all filters",
          "data-role": "filter-clear-all",
          "data-focus-key": CLEAR_ALL_FOCUS_KEY,
        },
        text: "Clear all filters",
        on: {
          click(event) {
            if (event && typeof event.preventDefault === "function") {
              event.preventDefault();
            }
            handleClearAll();
          },
        },
      },
      doc,
    );
    actions.appendChild(refs.clearAll);
    domCore.appendChildren(controls, [...fields, actions], doc);
    root.appendChild(controls);

    const activeSection = domCore.createElement(
      "div",
      { className: "wf-filter-active" },
      doc,
    );
    const activeHeading = domCore.createElement(
      "h4",
      { className: "wf-filters-subheading", text: "Active filters" },
      doc,
    );
    refs.chipsList = domCore.createElement(
      "ul",
      {
        className: "wf-filter-chips",
        attrs: {
          "data-role": "filter-chips",
          "aria-label": "Active workflow filters",
        },
      },
      doc,
    );
    domCore.appendChildren(activeSection, [activeHeading, refs.chipsList], doc);
    root.appendChild(activeSection);

    const results = domCore.createElement(
      "div",
      {
        className: "wf-filter-results",
        attrs: {
          id: resultsId,
          "data-role": "filter-results",
          "aria-describedby": emptyId,
        },
      },
      doc,
    );
    refs.counts = domCore.createElement(
      "p",
      {
        className: "wf-filter-counts",
        attrs: {
          id: countsId,
          "data-role": "filter-counts",
        },
        text: "0 tasks",
      },
      doc,
    );
    refs.summary = domCore.createElement(
      "p",
      {
        className: "wf-filter-summary",
        attrs: { "data-role": "filter-summary" },
      },
      doc,
    );
    refs.empty = domCore.createElement(
      "p",
      {
        className: "wf-filter-empty",
        attrs: {
          id: emptyId,
          "data-role": "filter-empty-state",
          role: "note",
        },
      },
      doc,
    );
    setHidden(refs.empty, true);
    domCore.appendChildren(results, [refs.counts, refs.summary, refs.empty], doc);
    root.appendChild(results);

    refs.live = domCore.createElement(
      "div",
      {
        className: "visually-hidden wf-filter-live",
        attrs: {
          id: liveId,
          "data-role": "filter-live-region",
          role: "status",
          "aria-live": "polite",
          "aria-atomic": "true",
        },
      },
      doc,
    );
    root.appendChild(refs.live);

    return root;
  }

  function applyState(nextState, options = {}) {
    if (!options.fromScheduler && scheduler && scheduler.isPending()) {
      scheduler.cancel();
      setPendingIndicator(false);
    }
    const previous = state;
    if (nextState === previous) {
      return {
        ok: true,
        updated: false,
        state,
        result: state.result,
        announcement: { announced: false, text: "", target: "none" },
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    state = nextState;
    render({ focusTarget: options.focusTarget });
    if (options.persist !== false) {
      persistViewState();
    }
    let announcement = { announced: false, text: "", target: "none", coalesceKey: filterState.FILTER_ANNOUNCEMENT_COALESCE_KEY };
    if (options.announce === true) {
      announcement = emitAnnouncement(options.change || state.lastChange);
    }
    notifyChange(options.source || "programmatic", options.change || state.lastChange, announcement);
    return {
      ok: true,
      updated: true,
      state,
      result: state.result,
      announcement,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }

  function handleFilterInput(key, value) {
    if (destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const definition = CONTROL_DEFINITION_BY_KEY.get(key);
    const coalesceThis =
      inputCoalesce.enabled &&
      definition &&
      (definition.kind === "search" || opts.coalesceSelects !== false);
    if (coalesceThis) {
      return handleScheduleFilter(key, value, { source: "user", announce: true });
    }
    if (inputCoalesce.enabled && scheduler.isPending()) {
      handleFlush();
    }
    const next = filterState.updateFilterUiValue(state, key, value);
    return applyState(next, {
      source: "user",
      change: next.lastChange || { type: "set", key },
      announce: true,
    });
  }

  function handleRemoveChip(key) {
    if (destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const previousKeys = state.chips.map((chip) => chip.key);
    const next = filterState.removeFilterUiValue(state, key);
    if (next === state) {
      if (scheduler && scheduler.isPending()) {
        scheduler.cancel();
        setPendingIndicator(false);
      }
      return { ok: true, updated: false, state, result: state.result, budgetMs: FILTER_UI_BUDGET_MS };
    }
    const newKeys = next.chips.map((chip) => chip.key);
    const removedIndex = previousKeys.indexOf(key);
    const nextChipKey =
      newKeys[removedIndex] !== undefined
        ? newKeys[removedIndex]
        : removedIndex > 0
          ? newKeys[removedIndex - 1]
          : undefined;
    const focusTarget = nextChipKey
      ? focusKeyForChip(nextChipKey)
      : focusKeyForControl(key);
    return applyState(next, {
      source: "user",
      change: next.lastChange || { type: "remove", key },
      announce: true,
      focusTarget,
    });
  }

  function handleClearAll() {
    if (destroyed) {
      return { ok: false, reason: "unmounted" };
    }
    const next = filterState.clearAllFilterValues(state);
    if (next === state) {
      if (scheduler && scheduler.isPending()) {
        scheduler.cancel();
        setPendingIndicator(false);
      }
      return { ok: true, updated: false, state, result: state.result, budgetMs: FILTER_UI_BUDGET_MS };
    }
    return applyState(next, {
      source: "user",
      change: next.lastChange || { type: "clear-all" },
      announce: true,
      focusTarget: focusKeyForControl("query"),
    });
  }

  function handleScheduleFilter(key, value, scheduleOptions = {}) {
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        scheduled: false,
        pending: false,
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const canonical = filterState.canonicalFilterKey(key);
    if (!canonical) {
      return {
        ok: false,
        reason: "unknown-filter",
        scheduled: false,
        pending: scheduler.isPending(),
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const normalizedOptions = normalizeScheduleOptions(scheduleOptions);
    const request = {
      kind: "filter-update",
      updates: { [canonical]: value },
      order: [canonical],
      source: normalizedOptions.source,
      announce: normalizedOptions.announce,
      persist: normalizedOptions.persist,
      focusTarget: normalizedOptions.focusTarget,
    };
    return enqueueScheduledRequest(request);
  }

  function enqueueScheduledRequest(request) {
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        scheduled: false,
        pending: false,
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    if (!request) {
      return {
        ok: false,
        reason: "invalid-schedule-request",
        scheduled: false,
        pending: scheduler.isPending(),
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const scheduled = scheduler.schedule(request);
    setPendingIndicator(true);
    const snapshot = scheduler.getSnapshot();
    return {
      ok: true,
      scheduled: true,
      pending: true,
      coalesced: Boolean(scheduled.coalesced),
      delayMs: scheduled.delayMs,
      scheduledAt: scheduled.scheduledAt,
      pendingCoalesced: scheduled.pendingCoalesced,
      timing: {
        scheduledAt: scheduled.scheduledAt,
        delayMs: scheduled.delayMs,
        coalescedCount: scheduled.pendingCoalesced,
      },
      scheduler: snapshot,
      state,
      result: state.result,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }

  function handleSchedule(requestOrKey, maybeValue, maybeOptions) {
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        scheduled: false,
        pending: false,
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    if (typeof requestOrKey === "string") {
      return handleScheduleFilter(requestOrKey, maybeValue, maybeOptions);
    }
    if (!isPlainObject(requestOrKey)) {
      return {
        ok: false,
        reason: "invalid-schedule-request",
        scheduled: false,
        pending: scheduler.isPending(),
        state,
        result: state.result,
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    if (Object.prototype.hasOwnProperty.call(requestOrKey, "key")) {
      return handleScheduleFilter(
        requestOrKey.key,
        requestOrKey.value,
        { ...requestOrKey, ...(isPlainObject(maybeOptions) ? maybeOptions : {}) },
      );
    }
    const request = buildPendingRequestFromPatch(
      requestOrKey,
      isPlainObject(maybeOptions) ? maybeOptions : {},
    );
    return enqueueScheduledRequest(request);
  }

  function finalizeScheduleOutcome(outcome, start, extra = {}) {
    const base = isPlainObject(outcome.result)
      ? outcome.result
      : {
          ok: true,
          updated: false,
          state,
          result: state.result,
          announcement: { announced: false, text: "", target: "none" },
          budgetMs: FILTER_UI_BUDGET_MS,
        };
    return {
      ...base,
      ...extra,
      ok: outcome.error ? false : base.ok !== false,
      applied: Boolean(outcome.applied),
      flushed: Boolean(outcome.flushed || extra.immediateApplied),
      timing: outcome.timing || null,
      scheduler: scheduler.getSnapshot(),
      state,
      result: state.result,
      durationMs: nowMs() - start,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }

  function handleApplyNow(applyOptions = {}) {
    const start = nowMs();
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        applied: false,
        flushed: false,
        state,
        result: state.result,
        timing: null,
        scheduler: scheduler.getSnapshot(),
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const patch = isPlainObject(applyOptions) ? applyOptions : {};
    const hasExplicit =
      Object.prototype.hasOwnProperty.call(patch, "key") ||
      Object.prototype.hasOwnProperty.call(patch, "filters") ||
      Object.prototype.hasOwnProperty.call(patch, "filterQuery") ||
      Object.prototype.hasOwnProperty.call(patch, "queryString") ||
      Object.prototype.hasOwnProperty.call(patch, "updates") ||
      Object.keys(patch).some((key) => filterState.canonicalFilterKey(key) !== null);
    if (hasExplicit) {
      const request = buildPendingRequestFromPatch(patch);
      if (!request) {
        return {
          ok: false,
          reason: "invalid-schedule-request",
          applied: false,
          flushed: false,
          state,
          result: state.result,
          scheduler: scheduler.getSnapshot(),
          budgetMs: FILTER_UI_BUDGET_MS,
        };
      }
      const outcome = scheduler.applyNow(request);
      setPendingIndicator(false);
      return finalizeScheduleOutcome(outcome, start, { immediateApplied: Boolean(outcome.applied) });
    }
    const outcome = scheduler.applyNow();
    setPendingIndicator(false);
    return finalizeScheduleOutcome(outcome, start);
  }

  function handleFlush() {
    const start = nowMs();
    if (destroyed) {
      return {
        ok: false,
        reason: "unmounted",
        applied: false,
        flushed: false,
        state,
        result: state.result,
        timing: null,
        scheduler: scheduler.getSnapshot(),
        budgetMs: FILTER_UI_BUDGET_MS,
      };
    }
    const outcome = scheduler.flush();
    setPendingIndicator(false);
    return finalizeScheduleOutcome(outcome, start);
  }

  function handleCancel() {
    const outcome = scheduler.cancel();
    setPendingIndicator(false);
    return {
      ok: true,
      cancelled: Boolean(outcome.cancelled),
      pending: false,
      scheduler: scheduler.getSnapshot(),
      state,
      result: state.result,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }

  function update(updateOptions = {}) {
    if (destroyed) {
      return { ok: false, reason: "unmounted", state, budgetMs: FILTER_UI_BUDGET_MS };
    }
    const start = nowMs();
    const patch = isPlainObject(updateOptions) ? updateOptions : {};
    const capturedFocus = domCore.containsFocus(container, doc)
      ? captureFocusKey(container, doc)
      : null;
    const base =
      capturedFocus !== null
        ? filterState.updateFilterUiMetadata(state, { focus: capturedFocus })
        : state;
    let next = base;
    let change = patch.change || null;
    const source = typeof patch.source === "string" && patch.source ? patch.source : "programmatic";
    let announce = patch.announce === true;

    if (patch.model !== undefined || patch.workflowModel !== undefined) {
      const model = patch.model !== undefined ? patch.model : patch.workflowModel;
      next = filterState.refreshFilterUiState(base, model, {
        revision: patch.revision,
        selection: patch.selection,
        focus: patch.focus !== undefined ? patch.focus : (capturedFocus !== null ? capturedFocus : state.focus),
        collapsed: patch.collapsed,
        change: change || { type: "refresh" },
        includeFacets: patch.includeFacets,
      });
      change = next.lastChange || change || { type: "refresh" };
      if (
        patch.filters !== undefined ||
        patch.filterQuery !== undefined ||
        patch.queryString !== undefined
      ) {
        const filtersInput =
          patch.filters !== undefined
            ? patch.filters
            : patch.filterQuery !== undefined
              ? patch.filterQuery
              : patch.queryString;
        next = filterState.setFilterUiValues(next, filtersInput, {
          change: patch.change || { type: "set-all" },
          includeFacets: patch.includeFacets,
        });
        change = next.lastChange || change;
      }
    } else if (
      patch.filters !== undefined ||
      patch.filterQuery !== undefined ||
      patch.queryString !== undefined
    ) {
      const filtersInput =
        patch.filters !== undefined
          ? patch.filters
          : patch.filterQuery !== undefined
            ? patch.filterQuery
            : patch.queryString;
      next = filterState.setFilterUiValues(base, filtersInput, {
        change: change || { type: "set-all" },
        includeFacets: patch.includeFacets,
      });
      change = next.lastChange || change;
    } else if (
      isPlainObject(patch.state) &&
      isPlainObject(patch.state.filters) &&
      Array.isArray(patch.state.chips)
    ) {
      next = filterState.createFilterUiState({
        ...patch.state,
        projectId: projectId || patch.state.projectId,
        model: patch.model !== undefined ? patch.model : patch.state.model,
      });
      change = patch.change || null;
    } else if (isPlainObject(patch.state) && isPlainObject(patch.state.filters)) {
      next = filterState.setFilterUiValues(base, patch.state.filters, {
        change: change || { type: "set-all" },
      });
      change = next.lastChange || change;
    }

    const metadataPatch = {};
    for (const field of ["selection", "focus", "collapsed", "revision", "projectId"]) {
      if (patch[field] !== undefined) {
        metadataPatch[field] = patch[field];
      }
    }
    if (Object.keys(metadataPatch).length > 0) {
      next = filterState.updateFilterUiMetadata(next, metadataPatch);
    }

    const result = applyState(next, {
      source,
      change,
      announce,
      focusTarget: patch.focusTarget,
      persist: patch.persistViewState !== false,
    });
    return {
      ...result,
      ok: true,
      durationMs: nowMs() - start,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }

  const root = buildDom();
  container.appendChild(root);
  render();
  persistViewState();

  const handle = {
    element: root,
    getElement() {
      return root;
    },
    getState() {
      return state;
    },
    getResult() {
      return state.result;
    },
    getQueryString() {
      return state.queryString;
    },
    getShareableHash(baseHash) {
      let base = typeof baseHash === "string" ? baseHash.split("?")[0] : "";
      if (!base && location && typeof location.hash === "string") {
        base = location.hash.split("?")[0];
      }
      return filterState.serializeFilterUrl(base, state.filters);
    },
    update,
    schedule(requestOrKey, maybeValue, maybeOptions) {
      return handleSchedule(requestOrKey, maybeValue, maybeOptions);
    },
    scheduleFilter(key, value, scheduleOptions = {}) {
      return handleScheduleFilter(key, value, scheduleOptions);
    },
    applyNow(applyOptions = {}) {
      return handleApplyNow(applyOptions);
    },
    flush() {
      return handleFlush();
    },
    cancel() {
      return handleCancel();
    },
    isScheduled() {
      return scheduler.isPending();
    },
    getScheduleState() {
      return scheduler.getSnapshot();
    },
    getScheduler() {
      return scheduler;
    },
    refresh(model, refreshOptions = {}) {
      return update({ ...(isPlainObject(refreshOptions) ? refreshOptions : {}), model });
    },
    updateModel(model, refreshOptions = {}) {
      return handle.refresh(model, refreshOptions);
    },
    setFilter(key, value, setOptions = {}) {
      if (destroyed) {
        return { ok: false, reason: "unmounted", state, budgetMs: FILTER_UI_BUDGET_MS };
      }
      const next = filterState.updateFilterUiValue(state, key, value);
      return applyState(next, {
        source: setOptions.source || "programmatic",
        change: next.lastChange,
        announce: setOptions.announce === true,
      });
    },
    removeFilter(key, removeOptions = {}) {
      if (destroyed) {
        return { ok: false, reason: "unmounted", state, budgetMs: FILTER_UI_BUDGET_MS };
      }
      const previousKeys = state.chips.map((chip) => chip.key);
      const next = filterState.removeFilterUiValue(state, key);
      const newKeys = next.chips.map((chip) => chip.key);
      const index = previousKeys.indexOf(key);
      const nextKey = newKeys[index] !== undefined ? newKeys[index] : newKeys[index - 1];
      return applyState(next, {
        source: removeOptions.source || "programmatic",
        change: next.lastChange,
        announce: removeOptions.announce === true,
        focusTarget: nextKey ? focusKeyForChip(nextKey) : focusKeyForControl(key),
      });
    },
    clearAll(clearOptions = {}) {
      return handleClearAll();
    },
    focus(key) {
      if (typeof key === "string" && key.startsWith(`${filterState.FILTER_FOCUS_PREFIX}:`)) {
        return focusByKey(root, key);
      }
      return focusByKey(root, focusKeyForControl(key || "query"));
    },
    subscribe(listener) {
      if (typeof listener !== "function") {
        return () => {};
      }
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    refreshViewState() {
      persistViewState();
    },
    unmount() {
      if (destroyed) {
        return;
      }
      destroyed = true;
      if (scheduler) {
        scheduler.cancel();
      }
      setPendingIndicator(false);
      lastAnnouncedText = "";
      listeners.clear();
      handlesByContainer.delete(container);
      if (
        root &&
        root.parentNode === container &&
        typeof container.removeChild === "function"
      ) {
        try {
          container.removeChild(root);
        } catch {
          // Detaching is best effort.
        }
      }
    },
  };
  handle.destroy = handle.unmount;
  handlesByContainer.set(container, handle);
  return handle;
}

export const mountWorkflowFilters = mount;
export const mountFilters = mount;

/**
 * Update a mounted filter component by handle, container element or root
 * element. Returns a no-op result when nothing is mounted.
 */
export function update(target, updateOptions = {}) {
  if (!target) {
    return { ok: false, reason: "not_mounted", budgetMs: FILTER_UI_BUDGET_MS };
  }
  if (typeof target.update === "function") {
    return target.update(updateOptions);
  }
  const handle = handlesByContainer.get(target);
  if (handle) {
    return handle.update(updateOptions);
  }
  return { ok: false, reason: "not_mounted", budgetMs: FILTER_UI_BUDGET_MS };
}

export function unmount(target) {
  if (!target) {
    return false;
  }
  if (typeof target.unmount === "function") {
    target.unmount();
    return true;
  }
  const handle = handlesByContainer.get(target);
  if (handle) {
    handle.unmount();
    return true;
  }
  return false;
}

export function getHandle(container) {
  return container ? handlesByContainer.get(container) || null : null;
}

function resolveHandle(target) {
  if (!target || (typeof target !== "object" && typeof target !== "function")) {
    return null;
  }
  if (
    typeof target.scheduleFilter === "function" &&
    typeof target.flush === "function"
  ) {
    return target;
  }
  return handlesByContainer.get(target) || null;
}

/**
 * Module-level coalesced schedule API for callers that hold a handle or
 * container. Accepts either `scheduleFilter(target, key, value, options)` or
 * `schedule(target, patchOrKey, valueOrOptions, options)`.
 */
export function schedule(target, requestOrKey, maybeValue, maybeOptions) {
  const handle = resolveHandle(target);
  if (!handle) {
    return {
      ok: false,
      reason: "not_mounted",
      scheduled: false,
      pending: false,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }
  if (typeof requestOrKey === "string") {
    return handle.scheduleFilter(requestOrKey, maybeValue, maybeOptions || {});
  }
  const options = isPlainObject(maybeOptions)
    ? maybeOptions
    : isPlainObject(maybeValue)
      ? maybeValue
      : {};
  return handle.schedule(requestOrKey, maybeValue, options);
}

export function scheduleFilter(target, key, value, options = {}) {
  const handle = resolveHandle(target);
  if (!handle) {
    return {
      ok: false,
      reason: "not_mounted",
      scheduled: false,
      pending: false,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }
  return handle.scheduleFilter(key, value, options);
}

export function applyNow(target, options = {}) {
  const handle = resolveHandle(target);
  if (!handle) {
    return {
      ok: false,
      reason: "not_mounted",
      applied: false,
      flushed: false,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }
  return handle.applyNow(options);
}

export function flush(target) {
  const handle = resolveHandle(target);
  if (!handle) {
    return {
      ok: false,
      reason: "not_mounted",
      applied: false,
      flushed: false,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }
  return handle.flush();
}

export function cancel(target) {
  const handle = resolveHandle(target);
  if (!handle) {
    return {
      ok: false,
      reason: "not_mounted",
      cancelled: false,
      pending: false,
      budgetMs: FILTER_UI_BUDGET_MS,
    };
  }
  return handle.cancel();
}

/**
 * Serialize active filters onto a base hash/URL for URL reflection/sharing.
 */
export function buildShareableHash(baseHash, filtersOrState) {
  return filterState.serializeFilterUrl(baseHash, filtersOrState);
}

export default {
  CLEAR_ALL_FOCUS_KEY,
  DEFAULT_FILTERS_ID_PREFIX,
  FILTERS_MODULE_STYLESHEET,
  FILTERS_MODULE_VERSION,
  FILTERS_STYLESHEET,
  FILTER_CONTROL_DEFINITIONS,
  FILTER_EMPTY_TITLE_FILTERED,
  FILTER_EMPTY_TITLE_NO_PLAN,
  FILTER_INPUT_COALESCE_MS,
  FILTER_SEARCH_FIELDS,
  FILTER_TARGET_SIZE_PX,
  FILTER_UI_BUDGET,
  FILTER_UI_BUDGET_MS,
  NO_ACTIVE_FILTERS_MESSAGE,
  WORKFLOW_FILTERS_HEADING,
  WORKFLOW_FILTERS_INSTRUCTIONS,
  applyNow,
  buildShareableHash,
  cancel,
  ensureFiltersStylesheet,
  flush,
  getHandle,
  mount,
  mountFilters,
  mountWorkflowFilters,
  schedule,
  scheduleFilter,
  styles,
  unmount,
  update,
};
