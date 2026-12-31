/**
 * Bounded DAG viewport helpers for the Phase 3 workflow view (T-027).
 *
 * Contract coverage: FR-021 (zoom/pan/fit/reset + keyboard equivalents),
 * FR-022 (large-graph usability), US-008/US-011, NFR-005 (reduced motion,
 * accessible control names/states, focus indication).
 *
 * Properties:
 *   - zoom is bounded to 0.25x..3x (matching dag-layout semantic zoom);
 *   - pan is bounded to the layout bounds so the graph can never be lost;
 *   - fit-to-view and reset are deterministic for a 300-node layout;
 *   - keyboard mapping uses +/- (and =), - (and _), 0/R reset, F fit and
 *     Arrow keys pan; Ctrl/Meta/Alt chords and editable targets are ignored
 *     so browser zoom, assistive-technology quick keys and form typing are not
 *     intercepted;
 *   - reduced-motion preference is exposed as a flag and transition metadata;
 *   - selection/filters are preserved across every viewport operation;
 *   - wheel handlers report preventDefault intent (attach with passive:false)
 *     and pan gestures distinguish drags from node activation clicks.
 */
import {
  SEMANTIC_ZOOM,
  getSemanticZoomLevel,
} from "./dag-layout.mjs";

export const VIEWPORT_VERSION = "1.0";
export const ZOOM_MIN = 0.25;
export const ZOOM_MAX = 3;
export const ZOOM_DEFAULT = 1;
export const ZOOM_STEP = 1.25;
export const WHEEL_ZOOM_FACTOR = 1.1;
export const PAN_STEP_PX = 80;
export const SHIFT_PAN_MULTIPLIER = 3;
export const DRAG_THRESHOLD_PX = 4;
export const DEFAULT_VIEWPORT_WIDTH = 960;
export const DEFAULT_VIEWPORT_HEIGHT = 600;
export const DEFAULT_FIT_PADDING = 24;
export const VIEWPORT_MOTION_TRANSITION_MS = 150;
export const VIEWPORT_REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";
export const VIEWPORT_WHEEL_LISTENER_OPTIONS = Object.freeze({ passive: false });

export const VIEWPORT_KEYBOARD_MAP = Object.freeze({
  "+": "zoom-in",
  "=": "zoom-in",
  "-": "zoom-out",
  "_": "zoom-out",
  "0": "reset",
  r: "reset",
  R: "reset",
  f: "fit",
  F: "fit",
  Home: "fit",
  ArrowLeft: "pan-left",
  ArrowRight: "pan-right",
  ArrowUp: "pan-up",
  ArrowDown: "pan-down",
});

/**
 * Non-conflicting viewport keys safe to handle while a DAG task node has
 * focus. Arrow/Home/End/Enter/Space stay owned by the node keyboard model
 * (roving navigation/selection) and are deliberately excluded here so T-063
 * can forward node-focused keys without breaking node activation.
 */
export const VIEWPORT_NODE_KEY_MAP = Object.freeze({
  "+": "zoom-in",
  "=": "zoom-in",
  "-": "zoom-out",
  "_": "zoom-out",
  "0": "reset",
  r: "reset",
  R: "reset",
  f: "fit",
  F: "fit",
});

export const VIEWPORT_KEYBOARD_HELP =
  "Viewport keys (when the graph, a focused task node or the viewport controls are focused): + or = zoom in; - or _ zoom out; 0 or R reset; F fit to view; Arrow keys pan (Shift pans farther); task node keys keep Arrow/Home/End/Enter/Space for node navigation and focus stays on the node. Ctrl/Meta/Alt combinations are reserved by the browser.";

export const VIEWPORT_PERSIST_DEFAULT_DELAY_MS = 120;
export const VIEWPORT_PERSIST_WHEEL_DELAY_MS = 180;

function childNodesToArray(node) {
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
  const rawLength = typeof list.length === "number" ? list.length : Number.NaN;
  if (Number.isFinite(rawLength)) {
    const length = Math.max(0, Math.floor(rawLength));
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
        child = list[index];
      }
      if (child !== null && child !== undefined) {
        out.push(child);
      }
    }
    return out;
  }
  if (
    typeof Symbol !== "undefined" &&
    typeof list[Symbol.iterator] === "function"
  ) {
    try {
      return Array.from(list);
    } catch {
      return out;
    }
  }
  return out;
}

export const VIEWPORT_ZOOM_BOUNDS = Object.freeze({
  min: ZOOM_MIN,
  max: ZOOM_MAX,
  default: ZOOM_DEFAULT,
  step: ZOOM_STEP,
  semanticMin: SEMANTIC_ZOOM.minZoom,
  semanticMax: SEMANTIC_ZOOM.maxZoom,
});

export const VIEWPORT_CONTROL_DEFINITIONS = Object.freeze([
  Object.freeze({
    action: "zoom-in",
    label: "Zoom in",
    ariaLabel: "Zoom in",
    shortcut: "+",
    keyShortcuts: "+ =",
    description: "Zoom in (keyboard + or =)",
  }),
  Object.freeze({
    action: "zoom-out",
    label: "Zoom out",
    ariaLabel: "Zoom out",
    shortcut: "-",
    keyShortcuts: "- _",
    description: "Zoom out (keyboard - or _)",
  }),
  Object.freeze({
    action: "fit",
    label: "Fit to view",
    ariaLabel: "Fit graph to view",
    shortcut: "F",
    keyShortcuts: "F Home",
    description: "Fit the graph within the viewport",
  }),
  Object.freeze({
    action: "reset",
    label: "Reset view",
    ariaLabel: "Reset zoom and pan",
    shortcut: "0",
    keyShortcuts: "0 R",
    description: "Reset zoom to 100% and pan to the origin",
  }),
]);

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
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

function roundValue(value, digits = 4) {
  const factor = 10 ** digits;
  const rounded = Math.round(finiteNumber(value, 0) * factor) / factor;
  return rounded === 0 ? 0 : rounded;
}

function clampNumber(value, min, max) {
  const numeric = finiteNumber(value, min);
  if (numeric < min) {
    return min;
  }
  if (numeric > max) {
    return max;
  }
  return numeric;
}

export function clampZoom(value) {
  if (
    typeof value !== "number" &&
    !(typeof value === "string" && value.trim() !== "")
  ) {
    return ZOOM_DEFAULT;
  }
  const numeric = typeof value === "number" ? value : Number.parseFloat(value);
  if (!Number.isFinite(numeric)) {
    return ZOOM_DEFAULT;
  }
  return roundValue(clampNumber(numeric, ZOOM_MIN, ZOOM_MAX));
}

/**
 * Extract finite `{x, y, width, height}` bounds from a dag-layout object,
 * a bounds object, or fall back to bounded defaults.
 */
export function extractLayoutBounds(source) {
  const raw = isPlainObject(source) ? source : {};
  const candidate = isPlainObject(raw.bounds) ? raw.bounds : raw;
  const width = finiteNumber(candidate.width, NaN);
  const height = finiteNumber(candidate.height, NaN);
  const safeWidth = Number.isFinite(width) && width > 0 ? width : 720;
  const safeHeight = Number.isFinite(height) && height > 0 ? height : 240;
  const x = finiteNumber(candidate.x, 0);
  const y = finiteNumber(candidate.y, 0);
  return {
    x,
    y,
    minX: finiteNumber(candidate.minX, 0),
    minY: finiteNumber(candidate.minY, 0),
    maxX: x + safeWidth,
    maxY: y + safeHeight,
    width: safeWidth,
    height: safeHeight,
  };
}

export function extractViewportSize(source) {
  const raw = isPlainObject(source) ? source : {};
  const widthCandidate =
    raw.width !== undefined
      ? raw.width
      : raw.viewportWidth !== undefined
        ? raw.viewportWidth
        : raw.w;
  const heightCandidate =
    raw.height !== undefined
      ? raw.height
      : raw.viewportHeight !== undefined
        ? raw.viewportHeight
        : raw.h;
  const width = finiteNumber(widthCandidate, NaN);
  const height = finiteNumber(heightCandidate, NaN);
  return {
    width: Number.isFinite(width) && width > 0 ? width : DEFAULT_VIEWPORT_WIDTH,
    height: Number.isFinite(height) && height > 0 ? height : DEFAULT_VIEWPORT_HEIGHT,
  };
}

function clampAxisPan(pan, scaledSize, viewportSize) {
  const viewport = finiteNumber(viewportSize, DEFAULT_VIEWPORT_WIDTH);
  const scaled = finiteNumber(scaledSize, 0);
  let min;
  let max;
  if (scaled <= viewport) {
    min = 0;
    max = viewport - scaled;
  } else {
    min = viewport - scaled;
    max = 0;
  }
  if (max < min) {
    const center = (viewport - scaled) / 2;
    min = center;
    max = center;
  }
  return roundValue(clampNumber(pan, min, max));
}

export function clampPan(panX, panY, bounds, viewport, zoom = ZOOM_DEFAULT) {
  const normalizedBounds = extractLayoutBounds(bounds);
  const normalizedViewport = extractViewportSize(viewport);
  const safeZoom = clampZoom(zoom);
  const scaledWidth = normalizedBounds.width * safeZoom;
  const scaledHeight = normalizedBounds.height * safeZoom;
  return {
    panX: clampAxisPan(panX, scaledWidth, normalizedViewport.width),
    panY: clampAxisPan(panY, scaledHeight, normalizedViewport.height),
  };
}

export function formatViewportTransform(zoom, panX, panY) {
  const scale = clampZoom(zoom);
  const x = roundValue(panX);
  const y = roundValue(panY);
  return {
    x,
    y,
    scale,
    translateX: x,
    translateY: y,
    transform: `translate(${x} ${y}) scale(${scale})`,
    svgTransform: `matrix(${scale} 0 0 ${scale} ${x} ${y})`,
  };
}

export function toSvgViewBox(state) {
  const src = isPlainObject(state) ? state : {};
  const zoom = clampZoom(src.zoom);
  const panX = finiteNumber(src.panX, 0);
  const panY = finiteNumber(src.panY, 0);
  const viewport = extractViewportSize(src.viewport);
  const x = roundValue(-panX / zoom);
  const y = roundValue(-panY / zoom);
  const width = roundValue(viewport.width / zoom);
  const height = roundValue(viewport.height / zoom);
  return {
    x,
    y,
    width,
    height,
    viewBox: `${x} ${y} ${width} ${height}`,
  };
}

export function getMotionPreference(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  let reduced = false;
  if (typeof opts.reducedMotion === "boolean") {
    reduced = opts.reducedMotion;
  } else if (typeof opts.matchMedia === "function") {
    try {
      const query = opts.matchMedia(VIEWPORT_REDUCED_MOTION_QUERY);
      reduced = Boolean(query && query.matches);
    } catch {
      reduced = false;
    }
  } else if (
    typeof globalThis !== "undefined" &&
    typeof globalThis.matchMedia === "function"
  ) {
    try {
      const query = globalThis.matchMedia(VIEWPORT_REDUCED_MOTION_QUERY);
      reduced = Boolean(query && query.matches);
    } catch {
      reduced = false;
    }
  }
  const durationMs = reduced
    ? 0
    : Math.max(0, finiteNumber(opts.transitionMs, VIEWPORT_MOTION_TRANSITION_MS));
  return {
    reducedMotion: reduced,
    shouldAnimate: !reduced,
    durationMs,
    transition: reduced ? "none" : `transform ${durationMs}ms ease`,
    mediaQuery: VIEWPORT_REDUCED_MOTION_QUERY,
  };
}

export function prefersReducedMotion(options = {}) {
  return getMotionPreference(options).reducedMotion;
}

function selectionIdFrom(selection) {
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

export function createViewportState(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const bounds = extractLayoutBounds(opts.layout || opts.bounds || null);
  const viewport = extractViewportSize(
    opts.viewport ||
      (opts.viewportWidth !== undefined || opts.viewportHeight !== undefined
        ? { width: opts.viewportWidth, height: opts.viewportHeight }
        : null),
  );
  const zoom = clampZoom(opts.zoom === undefined ? ZOOM_DEFAULT : opts.zoom);
  const requestedPanX = finiteNumber(opts.panX, 0);
  const requestedPanY = finiteNumber(opts.panY, 0);
  const pan = clampPan(requestedPanX, requestedPanY, bounds, viewport, zoom);
  const motion = getMotionPreference(opts);
  const semanticZoom = getSemanticZoomLevel(zoom);
  const state = {
    version: VIEWPORT_VERSION,
    bounds,
    viewport,
    zoom,
    panX: pan.panX,
    panY: pan.panY,
    minZoom: ZOOM_MIN,
    maxZoom: ZOOM_MAX,
    defaultZoom: ZOOM_DEFAULT,
    zoomStep: ZOOM_STEP,
    selection: opts.selection === undefined ? null : opts.selection,
    filters: opts.filters === undefined ? null : opts.filters,
    selectedTaskId:
      typeof opts.selectedTaskId === "string"
        ? opts.selectedTaskId
        : selectionIdFrom(opts.selection) ||
          (typeof opts.selection === "string" ? opts.selection : null),
    focusKey: typeof opts.focusKey === "string" ? opts.focusKey : null,
    revision: typeof opts.revision === "string" ? opts.revision : null,
    reducedMotion: motion.reducedMotion,
    motion,
    semanticZoom: {
      ...semanticZoom,
      thresholds: { ...SEMANTIC_ZOOM.thresholds },
      levels: SEMANTIC_ZOOM.levels.map((level) => ({ ...level })),
    },
    lastAction: typeof opts.lastAction === "string" ? opts.lastAction : null,
  };
  return finalizeViewportState(state);
}

function finalizeViewportState(state) {
  const zoom = clampZoom(state.zoom);
  const pan = clampPan(state.panX, state.panY, state.bounds, state.viewport, zoom);
  const transform = formatViewportTransform(zoom, pan.panX, pan.panY);
  const viewBox = toSvgViewBox({ ...state, zoom, panX: pan.panX, panY: pan.panY });
  return {
    ...state,
    zoom,
    panX: pan.panX,
    panY: pan.panY,
    zoomPercent: Math.round(zoom * 100),
    zoomLabel: `${Math.round(zoom * 100)}% zoom`,
    atMinZoom: zoom <= ZOOM_MIN,
    atMaxZoom: zoom >= ZOOM_MAX,
    canZoomIn: zoom < ZOOM_MAX,
    canZoomOut: zoom > ZOOM_MIN,
    isDefault: zoom === ZOOM_DEFAULT && pan.panX === 0 && pan.panY === 0,
    semanticZoom: {
      ...getSemanticZoomLevel(zoom),
      thresholds: { ...SEMANTIC_ZOOM.thresholds },
      levels: SEMANTIC_ZOOM.levels.map((level) => ({ ...level })),
    },
    transform,
    svgViewBox: viewBox,
  };
}

function commitViewport(prev, patch = {}) {
  const base = isPlainObject(prev) ? prev : createViewportState();
  const nextPatch = isPlainObject(patch) ? patch : {};
  const bounds = nextPatch.bounds !== undefined
    ? extractLayoutBounds(nextPatch.bounds)
    : base.bounds;
  const viewport = nextPatch.viewport !== undefined
    ? extractViewportSize(nextPatch.viewport)
    : base.viewport;
  const zoom =
    nextPatch.zoom !== undefined ? clampZoom(nextPatch.zoom) : clampZoom(base.zoom);
  const motion = nextPatch.motion !== undefined
    ? nextPatch.motion
    : nextPatch.reducedMotion !== undefined
      ? getMotionPreference({ reducedMotion: Boolean(nextPatch.reducedMotion) })
      : base.motion;
  const next = {
    ...base,
    bounds,
    viewport,
    zoom,
    panX: nextPatch.panX !== undefined ? finiteNumber(nextPatch.panX, base.panX) : base.panX,
    panY: nextPatch.panY !== undefined ? finiteNumber(nextPatch.panY, base.panY) : base.panY,
    lastAction:
      typeof nextPatch.action === "string" && nextPatch.action
        ? nextPatch.action
        : base.lastAction,
  };
  if (motion) {
    next.motion = motion;
    next.reducedMotion = Boolean(motion.reducedMotion);
  }
  if (nextPatch.selection !== undefined) {
    next.selection = nextPatch.selection;
    next.selectedTaskId =
      selectionIdFrom(nextPatch.selection) ||
      (typeof nextPatch.selectedTaskId === "string"
        ? nextPatch.selectedTaskId
        : next.selectedTaskId);
  }
  if (nextPatch.filters !== undefined) {
    next.filters = nextPatch.filters;
  }
  if (nextPatch.focusKey !== undefined) {
    next.focusKey = nextPatch.focusKey;
  }
  if (nextPatch.revision !== undefined) {
    next.revision = nextPatch.revision;
  }
  return finalizeViewportState(next);
}

export function zoomAtPoint(state, nextZoom, point = null, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const targetZoom = clampZoom(nextZoom);
  if (targetZoom === prev.zoom) {
    return finalizeViewportState({ ...prev, lastAction: options.action || "zoom" });
  }
  const viewport = extractViewportSize(prev.viewport);
  const anchor = isPlainObject(point) ? point : {};
  const screenX = finiteNumber(anchor.x, viewport.width / 2);
  const screenY = finiteNumber(anchor.y, viewport.height / 2);
  const worldX = (screenX - prev.panX) / prev.zoom;
  const worldY = (screenY - prev.panY) / prev.zoom;
  const nextPanX = screenX - worldX * targetZoom;
  const nextPanY = screenY - worldY * targetZoom;
  return commitViewport(prev, {
    zoom: targetZoom,
    panX: nextPanX,
    panY: nextPanY,
    action: options.action || (targetZoom > prev.zoom ? "zoom-in" : "zoom-out"),
  });
}

export function zoomBy(state, factor, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const safeFactor = finiteNumber(factor, 1);
  if (safeFactor <= 0 || safeFactor === 1) {
    return prev;
  }
  const opts = isPlainObject(options) ? options : {};
  const targetZoom = clampZoom(prev.zoom * safeFactor);
  return zoomAtPoint(prev, targetZoom, opts.anchor || opts.point || null, {
    action: opts.action || (safeFactor > 1 ? "zoom-in" : "zoom-out"),
  });
}

export function zoomIn(state, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const factor = clampNumber(
    isPlainObject(options) ? options.factor : undefined,
    1,
    10,
  );
  const actualFactor = isPlainObject(options) && options.factor !== undefined ? factor : ZOOM_STEP;
  if (prev.zoom >= ZOOM_MAX) {
    return finalizeViewportState({ ...prev, lastAction: "zoom-in" });
  }
  return zoomBy(prev, actualFactor, { ...(isPlainObject(options) ? options : {}), action: "zoom-in" });
}

export function zoomOut(state, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const factor = clampNumber(
    isPlainObject(options) ? options.factor : undefined,
    1,
    10,
  );
  const actualFactor = isPlainObject(options) && options.factor !== undefined ? factor : ZOOM_STEP;
  if (prev.zoom <= ZOOM_MIN) {
    return finalizeViewportState({ ...prev, lastAction: "zoom-out" });
  }
  return zoomBy(prev, 1 / actualFactor, {
    ...(isPlainObject(options) ? options : {}),
    action: "zoom-out",
  });
}

export function panTo(state, panX, panY, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  return commitViewport(prev, {
    panX,
    panY,
    action: isPlainObject(options) && options.action ? options.action : "pan",
  });
}

export function panBy(state, deltaX, deltaY, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const dx = finiteNumber(deltaX, 0);
  const dy = finiteNumber(deltaY, 0);
  if (dx === 0 && dy === 0) {
    return prev;
  }
  return commitViewport(prev, {
    panX: prev.panX + dx,
    panY: prev.panY + dy,
    action: isPlainObject(options) && options.action ? options.action : "pan",
  });
}

/**
 * Pan the viewport in a direction. Moving the view left/up shifts content
 * right/down (increases pan); right/down shifts content left/up (decreases
 * pan).
 */
export function panDirection(state, direction, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const opts = isPlainObject(options) ? options : {};
  const baseStep = Math.max(0, finiteNumber(opts.step, PAN_STEP_PX));
  const step = baseStep * (opts.far === true ? SHIFT_PAN_MULTIPLIER : 1);
  const dir = typeof direction === "string" ? direction.toLowerCase() : "";
  if (dir === "left") {
    return panBy(prev, step, 0, { action: "pan-left" });
  }
  if (dir === "right") {
    return panBy(prev, -step, 0, { action: "pan-right" });
  }
  if (dir === "up") {
    return panBy(prev, 0, step, { action: "pan-up" });
  }
  if (dir === "down") {
    return panBy(prev, 0, -step, { action: "pan-down" });
  }
  return prev;
}

export function resetViewport(state, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const opts = isPlainObject(options) ? options : {};
  const zoom = clampZoom(opts.zoom === undefined ? ZOOM_DEFAULT : opts.zoom);
  return commitViewport(prev, {
    zoom,
    panX: opts.panX === undefined ? 0 : opts.panX,
    panY: opts.panY === undefined ? 0 : opts.panY,
    action: "reset",
  });
}

export function fitToBounds(state, options = {}) {
  const prev = isPlainObject(state) ? state : createViewportState();
  const opts = isPlainObject(options) ? options : {};
  const bounds = extractLayoutBounds(
    opts.layout || opts.bounds || prev.bounds,
  );
  const viewport = extractViewportSize(opts.viewport || prev.viewport);
  const rawPadding = finiteNumber(opts.padding, DEFAULT_FIT_PADDING);
  const padding = clampNumber(
    rawPadding,
    0,
    Math.max(0, Math.min(viewport.width, viewport.height) / 4),
  );
  const availableWidth = Math.max(1, viewport.width - padding * 2);
  const availableHeight = Math.max(1, viewport.height - padding * 2);
  const fitZoom = clampZoom(
    Math.min(availableWidth / bounds.width, availableHeight / bounds.height),
  );
  const panX = (viewport.width - bounds.width * fitZoom) / 2;
  const panY = (viewport.height - bounds.height * fitZoom) / 2;
  return commitViewport(prev, {
    bounds,
    viewport,
    zoom: fitZoom,
    panX,
    panY,
    action: "fit",
  });
}

export const resetView = resetViewport;
export const fitViewport = fitToBounds;

export function getViewportControls(state) {
  const src = isPlainObject(state) ? state : createViewportState();
  const zoom = clampZoom(src.zoom);
  return VIEWPORT_CONTROL_DEFINITIONS.map((definition) => {
    let disabled = false;
    if (definition.action === "zoom-in") {
      disabled = zoom >= ZOOM_MAX;
    } else if (definition.action === "zoom-out") {
      disabled = zoom <= ZOOM_MIN;
    }
    return {
      ...definition,
      disabled,
      "aria-disabled": disabled ? "true" : "false",
      "aria-label": definition.ariaLabel,
      "aria-keyshortcuts": definition.keyShortcuts,
      title: `${definition.label} (${definition.shortcut})`,
    };
  });
}

export function getViewportStateDescription(state) {
  const src = isPlainObject(state) ? state : createViewportState();
  return `Zoom ${src.zoomPercent}%. Pan ${src.panX}, ${src.panY}.`;
}

export function getViewportControlState(state) {
  const src = isPlainObject(state) ? state : createViewportState();
  return {
    zoom: src.zoom,
    zoomPercent: src.zoomPercent,
    zoomLabel: src.zoomLabel,
    panX: src.panX,
    panY: src.panY,
    ariaLabel: `Zoom ${src.zoomPercent} percent`,
    description: getViewportStateDescription(src),
    canZoomIn: src.zoom < ZOOM_MAX,
    canZoomOut: src.zoom > ZOOM_MIN,
    atMinZoom: src.zoom <= ZOOM_MIN,
    atMaxZoom: src.zoom >= ZOOM_MAX,
  };
}

function isEditableTarget(target) {
  if (!target || typeof target !== "object") {
    return false;
  }
  const tag = String(target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") {
    return true;
  }
  if (typeof target.getAttribute === "function") {
    if (target.getAttribute("contenteditable") === "true") {
      return true;
    }
    if (tag === "input") {
      return true;
    }
  }
  if (target.isContentEditable === true) {
    return true;
  }
  return false;
}

function isEventWithinRegion(event, region) {
  if (!region) {
    return true;
  }
  const target = event && typeof event === "object" ? event.target : null;
  if (!target) {
    return false;
  }
  if (target === region) {
    return true;
  }
  if (typeof region.contains === "function") {
    try {
      return Boolean(region.contains(target));
    } catch {
      return false;
    }
  }
  let node = target;
  let guard = 0;
  while (node && guard < 32) {
    guard += 1;
    if (node === region) {
      return true;
    }
    node = node.parentNode || null;
  }
  return false;
}

/**
 * Resolve the documented viewport action for an event/keyboard key, or null
 * when the key is unbound, a browser/AT chord, an editable target or outside
 * the optional region. Pass `{ nodeFocus: true }` to use only the
 * node-safe mapping (zoom/fit/reset, never Arrow/Home/End/Enter/Space).
 */
export function getViewportKeyAction(event, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  if (!event || typeof event !== "object") {
    return null;
  }
  if (event.defaultPrevented === true) {
    return null;
  }
  if (event.ctrlKey === true || event.metaKey === true || event.altKey === true) {
    return null;
  }
  if (isEditableTarget(event.target)) {
    return null;
  }
  if (opts.region && !isEventWithinRegion(event, opts.region)) {
    return null;
  }
  const key = typeof event.key === "string" ? event.key : "";
  const map = opts.nodeFocus === true ? VIEWPORT_NODE_KEY_MAP : VIEWPORT_KEYBOARD_MAP;
  const action = Object.prototype.hasOwnProperty.call(map, key) ? map[key] : null;
  if (!action) {
    return null;
  }
  if ((action === "fit" || action === "reset") && opts.allowLetterShortcuts === false) {
    if (key !== "0" && key !== "Home") {
      return null;
    }
  }
  if (action.startsWith("pan-") && opts.allowArrowPan === false) {
    return null;
  }
  if (action === "fit" && key === "Home" && opts.allowHomeShortcut === false) {
    return null;
  }
  return action;
}

export function shouldHandleViewportKey(event, options = {}) {
  return getViewportKeyAction(event, options) !== null;
}

function applyViewportAction(state, action, event, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const anchor = opts.anchor || opts.point || null;
  if (action === "zoom-in") {
    return zoomIn(state, { anchor, factor: opts.factor });
  }
  if (action === "zoom-out") {
    return zoomOut(state, { anchor, factor: opts.factor });
  }
  if (action === "reset") {
    return resetViewport(state, opts.resetOptions);
  }
  if (action === "fit") {
    return fitToBounds(state, opts.fitOptions);
  }
  if (action === "pan-left") {
    return panDirection(state, "left", {
      step: opts.panStep || PAN_STEP_PX,
      far: Boolean(event && event.shiftKey),
    });
  }
  if (action === "pan-right") {
    return panDirection(state, "right", {
      step: opts.panStep || PAN_STEP_PX,
      far: Boolean(event && event.shiftKey),
    });
  }
  if (action === "pan-up") {
    return panDirection(state, "up", {
      step: opts.panStep || PAN_STEP_PX,
      far: Boolean(event && event.shiftKey),
    });
  }
  if (action === "pan-down") {
    return panDirection(state, "down", {
      step: opts.panStep || PAN_STEP_PX,
      far: Boolean(event && event.shiftKey),
    });
  }
  return state;
}

export function handleViewportKeydown(event, state = null, options = {}) {
  const prev = state && isPlainObject(state) ? state : createViewportState();
  const opts = isPlainObject(options) ? options : {};
  const action = getViewportKeyAction(event, opts);
  if (!action) {
    return {
      handled: false,
      action: null,
      state: prev,
      preventDefault: false,
      key: event && typeof event.key === "string" ? event.key : null,
    };
  }
  const key = event.key;
  const nextState = applyViewportAction(prev, action, event, opts);
  if (opts.preventDefault !== false && event && typeof event.preventDefault === "function") {
    try {
      event.preventDefault();
    } catch {
      // best effort
    }
  }
  if (typeof opts.onAction === "function") {
    try {
      opts.onAction(action, nextState, event);
    } catch {
      // callbacks must not break viewport control
    }
  }
  if (typeof opts.onStateChange === "function") {
    try {
      opts.onStateChange(nextState, action, event);
    } catch {
      // callbacks must not break viewport control
    }
  }
  return {
    handled: true,
    action,
    state: nextState,
    preventDefault: opts.preventDefault !== false,
    key,
    selectionPreserved: nextState.selection === prev.selection,
    filtersPreserved: nextState.filters === prev.filters,
  };
}

export const handleViewportKeyboard = handleViewportKeydown;

/**
 * Forward a key event from a focused task node to the viewport handler.
 * Only the documented node-safe keys (+ = - _ 0 r R f F) are handled; node
 * navigation/activation keys (Arrow/Home/End/Enter/Space) are returned
 * unhandled with no default prevention so the node keyboard model keeps
 * ownership and activation is unaffected.
 */
export function handleViewportNodeKeydown(event, state = null, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  return handleViewportKeydown(event, state, {
    ...opts,
    nodeFocus: true,
    allowArrowPan: false,
    allowHomeShortcut: false,
  });
}

export function handleViewportWheel(event, state = null, options = {}) {
  const prev = state && isPlainObject(state) ? state : createViewportState();
  const opts = isPlainObject(options) ? options : {};
  if (!event || typeof event !== "object" || opts.allowWheel === false || opts.wheelMode === "none") {
    return {
      handled: false,
      action: null,
      state: prev,
      preventDefault: false,
      pageScrollPrevented: false,
    };
  }
  const deltaY = finiteNumber(event.deltaY, 0);
  if (deltaY === 0) {
    return {
      handled: false,
      action: "wheel",
      state: prev,
      preventDefault: false,
      pageScrollPrevented: false,
    };
  }
  const anchor = isPlainObject(opts.anchor)
    ? opts.anchor
    : event.clientX !== undefined || event.clientY !== undefined
      ? { x: finiteNumber(event.clientX, prev.viewport.width / 2), y: finiteNumber(event.clientY, prev.viewport.height / 2) }
      : null;
  const factor = deltaY < 0 ? WHEEL_ZOOM_FACTOR : 1 / WHEEL_ZOOM_FACTOR;
  const nextState = zoomBy(prev, factor, {
    anchor,
    action: "wheel-zoom",
  });
  if (opts.preventDefault !== false && typeof event.preventDefault === "function") {
    try {
      event.preventDefault();
    } catch {
      // best effort
    }
  }
  if (typeof opts.onAction === "function") {
    try {
      opts.onAction("wheel-zoom", nextState, event);
    } catch {
      // ignore
    }
  }
  return {
    handled: true,
    action: "wheel-zoom",
    state: nextState,
    preventDefault: opts.preventDefault !== false,
    pageScrollPrevented: opts.preventDefault !== false,
    deltaY,
  };
}

export const handleWheel = handleViewportWheel;

export function preventWheelPageScroll(event, enabled = true) {
  if (!enabled || !event || typeof event !== "object") {
    return false;
  }
  if (typeof event.preventDefault === "function") {
    try {
      event.preventDefault();
    } catch {
      return false;
    }
    return true;
  }
  return false;
}

export function createPanGesture(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const threshold = Math.max(
    0,
    finiteNumber(opts.threshold, DRAG_THRESHOLD_PX),
  );
  const gesture = {
    version: VIEWPORT_VERSION,
    threshold,
    active: false,
    pointerId: null,
    startX: 0,
    startY: 0,
    lastX: 0,
    lastY: 0,
    dx: 0,
    dy: 0,
    distance: 0,
    dragged: false,
    lastEndWasDrag: false,
  };

  gesture.start = (x, y, pointerId = null, event = null) => {
    gesture.active = true;
    gesture.pointerId = pointerId;
    gesture.startX = finiteNumber(x, 0);
    gesture.startY = finiteNumber(y, 0);
    gesture.lastX = gesture.startX;
    gesture.lastY = gesture.startY;
    gesture.dx = 0;
    gesture.dy = 0;
    gesture.distance = 0;
    gesture.dragged = false;
    gesture.lastEndWasDrag = false;
    if (opts.preventDefaultOnStart === true && event) {
      preventWheelPageScroll(event, true);
    }
    return gesture.getState();
  };
  gesture.move = (x, y, event = null) => {
    if (!gesture.active) {
      return {
        active: false,
        dragged: false,
        deltaX: 0,
        deltaY: 0,
        dx: 0,
        dy: 0,
        suppressClick: false,
        pageScrollPrevented: false,
      };
    }
    const px = finiteNumber(x, gesture.lastX);
    const py = finiteNumber(y, gesture.lastY);
    const deltaX = px - gesture.lastX;
    const deltaY = py - gesture.lastY;
    gesture.lastX = px;
    gesture.lastY = py;
    gesture.dx = px - gesture.startX;
    gesture.dy = py - gesture.startY;
    gesture.distance = Math.hypot(gesture.dx, gesture.dy);
    if (gesture.distance > threshold) {
      gesture.dragged = true;
    }
    let pageScrollPrevented = false;
    if (gesture.dragged && event) {
      pageScrollPrevented = preventWheelPageScroll(event, true);
    }
    return {
      active: true,
      dragged: gesture.dragged,
      deltaX,
      deltaY,
      dx: gesture.dx,
      dy: gesture.dy,
      suppressClick: gesture.dragged,
      pageScrollPrevented,
    };
  };
  gesture.end = (x, y, event = null) => {
    if (!gesture.active) {
      return {
        active: false,
        wasDragging: false,
        suppressClick: gesture.lastEndWasDrag,
        dx: gesture.dx,
        dy: gesture.dy,
        pageScrollPrevented: false,
      };
    }
    if (x !== undefined || y !== undefined) {
      gesture.move(x, y, null);
    }
    const wasDragging = gesture.dragged;
    gesture.active = false;
    gesture.lastEndWasDrag = wasDragging;
    let pageScrollPrevented = false;
    if (wasDragging && event) {
      pageScrollPrevented = preventWheelPageScroll(event, true);
      if (typeof event.stopPropagation === "function") {
        try {
          event.stopPropagation();
        } catch {
          // best effort
        }
      }
    }
    return {
      active: false,
      wasDragging,
      suppressClick: wasDragging,
      dx: gesture.dx,
      dy: gesture.dy,
      pageScrollPrevented,
    };
  };
  gesture.cancel = () => {
    const wasDragging = gesture.dragged;
    gesture.active = false;
    gesture.pointerId = null;
    gesture.dragged = false;
    gesture.lastEndWasDrag = false;
    return { cancelled: true, wasDragging };
  };
  gesture.isDragging = () => Boolean(gesture.active && gesture.dragged);
  gesture.didDrag = () => Boolean(gesture.dragged || gesture.lastEndWasDrag);
  gesture.getState = () => ({
    version: gesture.version,
    threshold: gesture.threshold,
    active: gesture.active,
    pointerId: gesture.pointerId,
    startX: gesture.startX,
    startY: gesture.startY,
    lastX: gesture.lastX,
    lastY: gesture.lastY,
    dx: gesture.dx,
    dy: gesture.dy,
    distance: gesture.distance,
    dragged: gesture.dragged,
    lastEndWasDrag: gesture.lastEndWasDrag,
  });
  return gesture;
}

export function shouldSuppressNodeActivation(gesture) {
  if (!gesture) {
    return false;
  }
  if (typeof gesture.didDrag === "function") {
    return Boolean(gesture.didDrag());
  }
  if (isPlainObject(gesture)) {
    return Boolean(gesture.dragged || gesture.lastEndWasDrag || gesture.suppressClick);
  }
  return false;
}

export function suppressAccidentalNodeActivation(event, gesture) {
  if (!shouldSuppressNodeActivation(gesture)) {
    return false;
  }
  if (event && typeof event === "object") {
    if (typeof event.preventDefault === "function") {
      try {
        event.preventDefault();
      } catch {
        // best effort
      }
    }
    if (typeof event.stopPropagation === "function") {
      try {
        event.stopPropagation();
      } catch {
        // best effort
      }
    }
  }
  return true;
}

export const suppressNodeActivation = suppressAccidentalNodeActivation;

export function panFromGesture(state, deltaX, deltaY) {
  return panBy(state, deltaX, deltaY, { action: "pan" });
}

/**
 * Coalesce view-state persistence for zoom/pan/wheel interactions. Wheel and
 * pointermove changes are debounced into a single persisted write; release
 * actions (`pointerup`, `pointercancel`, `keyboard`, `action`) flush
 * immediately. Uses injectable clocks/timers for deterministic tests.
 */
export function createViewportPersistenceScheduler(options = {}) {
  const opts = isPlainObject(options) ? options : {};
  const persist =
    typeof opts.persist === "function"
      ? opts.persist
      : typeof opts.persistViewport === "function"
        ? opts.persistViewport
        : null;
  const delayMs = Math.max(
    0,
    finiteNumber(
      opts.delayMs !== undefined ? opts.delayMs : opts.idleDelayMs,
      VIEWPORT_PERSIST_DEFAULT_DELAY_MS,
    ),
  );
  const wheelDelayMs = Math.max(
    0,
    finiteNumber(opts.wheelDelayMs, VIEWPORT_PERSIST_WHEEL_DELAY_MS),
  );
  const immediateReasons = new Set(
    Array.isArray(opts.immediateReasons)
      ? opts.immediateReasons.filter((item) => typeof item === "string")
      : ["pointerup", "pointercancel", "keyboard", "action", "flush"],
  );
  const now =
    typeof opts.now === "function"
      ? opts.now
      : () =>
          typeof globalThis !== "undefined" &&
          globalThis.performance &&
          typeof globalThis.performance.now === "function"
            ? globalThis.performance.now()
            : Date.now();
  const setTimeoutFn =
    typeof opts.setTimeout === "function"
      ? opts.setTimeout
      : typeof globalThis !== "undefined" && typeof globalThis.setTimeout === "function"
        ? globalThis.setTimeout.bind(globalThis)
        : null;
  const clearTimeoutFn =
    typeof opts.clearTimeout === "function"
      ? opts.clearTimeout
      : typeof globalThis !== "undefined" && typeof globalThis.clearTimeout === "function"
        ? globalThis.clearTimeout.bind(globalThis)
        : null;

  let timer = null;
  let pendingState = null;
  let pendingReason = null;
  let scheduledAt = null;
  let scheduledCount = 0;
  let coalescedCount = 0;
  let persistedCount = 0;
  let lastPersistedAt = null;
  let lastPersistedReason = null;

  function clearTimer() {
    if (timer !== null && clearTimeoutFn) {
      try {
        clearTimeoutFn(timer);
      } catch {
        // best effort
      }
    }
    timer = null;
  }

  function flush() {
    clearTimer();
    if (!pendingState) {
      return {
        persisted: false,
        state: null,
        reason: null,
        coalescedCount,
      };
    }
    const state = pendingState;
    const reason = pendingReason || "idle";
    const at = now();
    const meta = {
      reason,
      scheduledAt,
      waitedMs: scheduledAt !== null ? Math.max(0, at - scheduledAt) : 0,
      coalescedCount,
    };
    pendingState = null;
    pendingReason = null;
    scheduledAt = null;
    persistedCount += 1;
    lastPersistedAt = at;
    lastPersistedReason = reason;
    if (persist) {
      try {
        persist(state, meta);
      } catch {
        // Persistence callbacks must never break viewport interaction.
      }
    }
    return { persisted: true, state, reason, meta, coalescedCount };
  }

  function schedule(state, reason = "change") {
    if (!state || typeof state !== "object") {
      return { scheduled: false, persisted: false, delayMs: 0 };
    }
    const normalizedReason =
      typeof reason === "string" && reason ? reason : "change";
    scheduledCount += 1;
    if (pendingState) {
      coalescedCount += 1;
    } else {
      scheduledAt = now();
    }
    pendingState = state;
    pendingReason = normalizedReason;
    if (immediateReasons.has(normalizedReason)) {
      const result = flush();
      return {
        scheduled: true,
        immediate: true,
        persisted: result.persisted,
        delayMs: 0,
        reason: result.reason,
        state: result.state,
        coalescedCount,
      };
    }
    const isWheel =
      normalizedReason === "wheel" ||
      normalizedReason === "wheel-zoom" ||
      normalizedReason === "wheelZoom";
    const delay = isWheel ? wheelDelayMs : delayMs;
    if (timer === null && setTimeoutFn) {
      timer = setTimeoutFn(() => {
        timer = null;
        flush();
      }, delay);
    }
    return {
      scheduled: true,
      immediate: false,
      persisted: false,
      delayMs: delay,
      reason: normalizedReason,
      state: null,
      coalescedCount,
    };
  }

  function cancel() {
    clearTimer();
    const hadPending = pendingState !== null;
    pendingState = null;
    pendingReason = null;
    scheduledAt = null;
    return { cancelled: hadPending, coalescedCount };
  }

  function getSnapshot() {
    return {
      pending: pendingState !== null,
      hasPending: pendingState !== null,
      pendingReason,
      timerScheduled: timer !== null,
      scheduledCount,
      coalescedCount,
      persistedCount,
      lastPersistedAt,
      lastPersistedReason,
      delayMs,
      wheelDelayMs,
    };
  }

  return {
    version: VIEWPORT_VERSION,
    delayMs,
    wheelDelayMs,
    schedule,
    scheduleNow(state, reason = "action") {
      return schedule(state, reason);
    },
    flush,
    persistNow: flush,
    cancel,
    getSnapshot,
    getState: getSnapshot,
    dispose: cancel,
  };
}

export function renderViewportControls(doc, options = {}) {
  const opts = isPlainObject(options) ? options : {};
  if (!doc || typeof doc.createElement !== "function") {
    throw new TypeError("Viewport controls require a document.");
  }
  const idPrefix =
    typeof opts.idPrefix === "string" && opts.idPrefix.trim()
      ? opts.idPrefix.trim()
      : "workflow-viewport";
  let currentState = opts.state && isPlainObject(opts.state)
    ? opts.state
    : createViewportState(opts);
  const toolbar = doc.createElement("div");
  toolbar.setAttribute("class", "wf-viewport-controls");
  toolbar.setAttribute("role", "toolbar");
  toolbar.setAttribute("aria-label", "Graph viewport controls");
  toolbar.setAttribute("data-role", "viewport-controls");
  toolbar.setAttribute("data-viewport-reduced-motion", currentState.reducedMotion ? "true" : "false");
  const helpId = `${idPrefix}-help`;
  const statusId = `${idPrefix}-status`;
  const buttons = new Map();
  for (const control of getViewportControls(currentState)) {
    const button = doc.createElement("button");
    button.setAttribute("type", "button");
    button.setAttribute("class", "wf-viewport-control");
    button.setAttribute("data-role", "viewport-control");
    button.setAttribute("data-viewport-action", control.action);
    button.setAttribute("aria-label", control.ariaLabel);
    button.setAttribute("aria-keyshortcuts", control.keyShortcuts);
    button.setAttribute("title", control.title);
    button.setAttribute("aria-describedby", helpId);
    if (control.disabled) {
      button.setAttribute("disabled", "");
      button.setAttribute("aria-disabled", "true");
      button.disabled = true;
    } else {
      button.setAttribute("aria-disabled", "false");
    }
    button.textContent = control.label;
    if (typeof button.addEventListener === "function") {
      button.addEventListener("click", (event) => {
        if (event && typeof event.preventDefault === "function") {
          event.preventDefault();
        }
        const effectiveState =
          toolbar._viewportState && isPlainObject(toolbar._viewportState)
            ? toolbar._viewportState
            : currentState;
        if (typeof opts.onAction === "function") {
          opts.onAction(control.action, effectiveState, event);
        }
      });
    }
    buttons.set(control.action, button);
    toolbar.appendChild(button);
  }
  const status = doc.createElement("span");
  status.setAttribute("id", statusId);
  status.setAttribute("class", "wf-viewport-status");
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.setAttribute("aria-atomic", "true");
  status.setAttribute("data-role", "viewport-status");
  status.setAttribute("data-zoom-percent", String(currentState.zoomPercent));
  status.textContent = getViewportStateDescription(currentState);
  toolbar.appendChild(status);
  const help = doc.createElement("p");
  help.setAttribute("id", helpId);
  help.setAttribute("class", "wf-viewport-help");
  help.setAttribute("data-role", "viewport-help");
  help.textContent = opts.helpText || VIEWPORT_KEYBOARD_HELP;
  toolbar.appendChild(help);
  toolbar._viewportButtons = buttons;
  toolbar._viewportStatus = status;
  toolbar._viewportState = currentState;
  if (typeof toolbar.addEventListener === "function") {
    toolbar.addEventListener("keydown", (event) => {
      const effectiveState =
        toolbar._viewportState && isPlainObject(toolbar._viewportState)
          ? toolbar._viewportState
          : currentState;
      const result = handleViewportKeydown(event, effectiveState, {
        ...opts,
        region: toolbar,
        onAction: (action, nextState, keyEvent) => {
          currentState = nextState;
          toolbar._viewportState = nextState;
          syncViewportControls(toolbar, nextState);
          if (typeof opts.onAction === "function") {
            opts.onAction(action, nextState, keyEvent);
          }
        },
      });
      if (result && result.state) {
        currentState = result.state;
        toolbar._viewportState = result.state;
      }
      return result;
    });
  }
  return toolbar;
}

export function syncViewportControls(root, state) {
  if (!root || !isPlainObject(state)) {
    return root;
  }
  const controls = getViewportControls(state);
  const byAction = new Map(controls.map((control) => [control.action, control]));
  const buttons = root._viewportButtons instanceof Map
    ? root._viewportButtons
    : new Map();
  let status = root._viewportStatus || null;
  if ((buttons.size === 0 || !status) && typeof root.childNodes !== "undefined") {
    // Traverse minimal DOM if helper data is unavailable; supports arrays,
    // real NodeList/HTMLCollection and array-like childNodes safely.
    const visit = (node) => {
      if (!node) return;
      if (node.nodeType === 1 && typeof node.getAttribute === "function") {
        const action = node.getAttribute("data-viewport-action");
        if (action && !buttons.has(action)) {
          buttons.set(action, node);
        }
        if (!status && node.getAttribute("data-role") === "viewport-status") {
          status = node;
        }
      }
      for (const child of childNodesToArray(node)) {
        visit(child);
      }
    };
    visit(root);
    try {
      if (!(root._viewportButtons instanceof Map)) {
        root._viewportButtons = buttons;
      }
      if (!root._viewportStatus && status) {
        root._viewportStatus = status;
      }
    } catch {
      // read-only roots are still updated when buttons were discovered
    }
  }
  for (const [action, button] of buttons.entries()) {
    const control = byAction.get(action);
    if (!control) {
      continue;
    }
    if (typeof button.textContent !== "undefined" && button.textContent !== control.label) {
      button.textContent = control.label;
    }
    if (typeof button.setAttribute === "function") {
      button.setAttribute("aria-label", control.ariaLabel);
      button.setAttribute("aria-keyshortcuts", control.keyShortcuts);
      button.setAttribute("title", control.title);
      button.setAttribute("aria-disabled", control.disabled ? "true" : "false");
    }
    if (control.disabled) {
      button.disabled = true;
      if (typeof button.setAttribute === "function") {
        button.setAttribute("disabled", "");
      }
    } else {
      button.disabled = false;
      if (typeof button.removeAttribute === "function") {
        button.removeAttribute("disabled");
      }
    }
  }
  if (status) {
    const description = getViewportStateDescription(state);
    if (status.textContent !== description) {
      status.textContent = description;
    }
    if (typeof status.setAttribute === "function") {
      status.setAttribute("data-zoom-percent", String(state.zoomPercent));
      status.setAttribute("aria-label", getViewportControlState(state).ariaLabel);
    }
  }
  if (typeof root.setAttribute === "function") {
    root.setAttribute("data-viewport-reduced-motion", state.reducedMotion ? "true" : "false");
  }
  try {
    root._viewportState = state;
  } catch {
    // best effort
  }
  return root;
}

export default {
  DEFAULT_FIT_PADDING,
  DEFAULT_VIEWPORT_HEIGHT,
  DEFAULT_VIEWPORT_WIDTH,
  DRAG_THRESHOLD_PX,
  PAN_STEP_PX,
  SHIFT_PAN_MULTIPLIER,
  VIEWPORT_CONTROL_DEFINITIONS,
  VIEWPORT_KEYBOARD_HELP,
  VIEWPORT_KEYBOARD_MAP,
  VIEWPORT_MOTION_TRANSITION_MS,
  VIEWPORT_NODE_KEY_MAP,
  VIEWPORT_PERSIST_DEFAULT_DELAY_MS,
  VIEWPORT_PERSIST_WHEEL_DELAY_MS,
  VIEWPORT_REDUCED_MOTION_QUERY,
  VIEWPORT_VERSION,
  VIEWPORT_WHEEL_LISTENER_OPTIONS,
  VIEWPORT_ZOOM_BOUNDS,
  WHEEL_ZOOM_FACTOR,
  ZOOM_DEFAULT,
  ZOOM_MAX,
  ZOOM_MIN,
  ZOOM_STEP,
  clampPan,
  clampZoom,
  createPanGesture,
  createViewportPersistenceScheduler,
  createViewportState,
  extractLayoutBounds,
  extractViewportSize,
  fitToBounds,
  fitViewport,
  formatViewportTransform,
  getMotionPreference,
  getViewportControlState,
  getViewportControls,
  getViewportKeyAction,
  getViewportStateDescription,
  handleViewportKeydown,
  handleViewportKeyboard,
  handleViewportNodeKeydown,
  handleViewportWheel,
  handleWheel,
  panBy,
  panDirection,
  panFromGesture,
  panTo,
  prefersReducedMotion,
  preventWheelPageScroll,
  renderViewportControls,
  resetView,
  resetViewport,
  shouldHandleViewportKey,
  shouldSuppressNodeActivation,
  suppressAccidentalNodeActivation,
  suppressNodeActivation,
  syncViewportControls,
  toSvgViewBox,
  zoomAtPoint,
  zoomBy,
  zoomIn,
  zoomOut,
};
