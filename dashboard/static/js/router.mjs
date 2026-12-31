/**
 * Hash router for the dashboard shell.
 *
 * Wraps the pure route grammar in `routes.mjs` with location/hashchange
 * integration, navigation, subscription and route-change deduplication. The
 * router works with an injected window/location/history for Node tests and
 * degrades to an in-memory route when no browser location exists. It never
 * performs network I/O or DOM writes beyond updating the location hash.
 */
import { RouteError, parseHashRoute, serializeRoute } from "./routes.mjs";

function defaultWindow() {
  if (typeof globalThis !== "undefined" && globalThis.window) {
    return globalThis.window;
  }
  return null;
}

function routeKey(route) {
  if (!route || typeof route !== "object") {
    return "";
  }
  if (route.ok) {
    return route.hash || serializeRoute(route);
  }
  const raw = typeof route.raw === "string" ? route.raw : "";
  const code = route.error && typeof route.error.code === "string" ? route.error.code : "unknown";
  return `invalid:${raw}:${code}`;
}

function normalizeTargetHash(target) {
  if (typeof target !== "string" || !target) {
    throw new RouteError("invalid_route", "Navigation target must be a non-empty hash string or route object.");
  }
  if (target.startsWith("#")) {
    return target;
  }
  if (target.startsWith("/")) {
    return `#${target}`;
  }
  return `#/${target}`;
}

/**
 * Determine whether a raw location hash is an application route hash.
 *
 * Only the empty hash (or bare `#`), `#/` and `#/...` routes belong to the
 * application router. In-document fragments such as `#main-content` (skip
 * link) and `#section-id` (Markdown fragment links) are ignored by the router
 * so they never replace the current route with an Unknown route error.
 *
 * @param {unknown} hash
 * @returns {boolean}
 */
export function isRouteHash(hash) {
  if (hash === null || hash === undefined) {
    return true;
  }
  if (typeof hash !== "string") {
    return false;
  }
  return hash === "" || hash === "#" || hash.startsWith("#/");
}

/**
 * Create a hash router.
 *
 * Options: `window`, `location`, `history`, `eventTarget`, `initialHash`.
 * Methods: `start()`, `stop()`, `subscribe(fn)`, `navigate(target, opts)`,
 * `handleHashChange(hash?)`, `getCurrent()`, `getCurrentHash()`,
 * `parseCurrent()`, `isStarted()`.
 *
 * @param {object} [options]
 */
export function createHashRouter(options = {}) {
  const win = options.window !== undefined ? options.window : defaultWindow();
  const location = options.location !== undefined
    ? options.location
    : (win && win.location ? win.location : null);
  const history = options.history !== undefined
    ? options.history
    : (win && win.history ? win.history : null);
  const eventTarget = options.eventTarget !== undefined ? options.eventTarget : win;
  const listeners = new Set();
  let started = false;
  let hashListener = null;

  const initialInput = options.initialHash !== undefined
    ? options.initialHash
    : (location && typeof location.hash === "string" ? location.hash : "");
  let fallbackHash = typeof initialInput === "string" ? initialInput : "";
  let current = parseHashRoute(initialInput);

  function readLocationHash() {
    if (location && typeof location.hash === "string") {
      return location.hash;
    }
    return fallbackHash;
  }

  function emit(route, meta) {
    const snapshot = { ...route };
    for (const listener of Array.from(listeners)) {
      try {
        listener(snapshot, meta || {});
      } catch {
        // One failing subscriber must not break navigation or other subscribers.
      }
    }
  }

  function applyRoute(route, meta = {}) {
    const previousKey = routeKey(current);
    const nextKey = routeKey(route);
    const changed = previousKey !== nextKey;
    current = route;
    if (changed || meta.force === true || meta.source === "start") {
      emit(route, meta);
      return true;
    }
    return false;
  }

  function handleHashChange(explicitHash) {
    const input = explicitHash !== undefined ? explicitHash : readLocationHash();
    if (!isRouteHash(input)) {
      // Ignore skip-link and Markdown in-document fragments while preserving
      // the current route/view.
      return false;
    }
    const route = parseHashRoute(input);
    return applyRoute(route, { source: "hashchange" });
  }

  function start() {
    if (!started) {
      started = true;
      if (eventTarget && typeof eventTarget.addEventListener === "function") {
        hashListener = () => {
          handleHashChange();
        };
        eventTarget.addEventListener("hashchange", hashListener);
      }
    }
    const initialHash = readLocationHash();
    const route = parseHashRoute(isRouteHash(initialHash) ? initialHash : "");
    current = route;
    emit(route, { source: "start" });
    return { ...route };
  }

  function stop() {
    if (started && hashListener && eventTarget && typeof eventTarget.removeEventListener === "function") {
      try {
        eventTarget.removeEventListener("hashchange", hashListener);
      } catch {
        // Listener cleanup is best effort.
      }
    }
    started = false;
    hashListener = null;
  }

  function subscribe(listener) {
    if (typeof listener !== "function") {
      throw new TypeError("Router listener must be a function.");
    }
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }

  function navigate(target, navOptions = {}) {
    const opts = navOptions && typeof navOptions === "object" ? navOptions : {};
    let route;
    let hash;
    if (typeof target === "string") {
      const normalized = normalizeTargetHash(target);
      route = parseHashRoute(normalized);
      hash = route.ok ? route.hash : normalized;
    } else {
      const serialized = serializeRoute(target);
      route = parseHashRoute(serialized);
      hash = serialized;
    }
    const replace = opts.replace === true;
    if (replace && history && typeof history.replaceState === "function") {
      try {
        history.replaceState(null, "", hash);
      } catch {
        if (location) {
          location.hash = hash;
        }
      }
      if (location && location.hash !== hash) {
        location.hash = hash;
      }
    } else if (location) {
      location.hash = hash;
    } else {
      fallbackHash = hash;
    }
    applyRoute(route, { source: "navigate", force: opts.force === true });
    return { ...route };
  }

  function getCurrent() {
    return { ...current };
  }

  function getCurrentHash() {
    if (!current) {
      return "";
    }
    if (current.ok && typeof current.hash === "string") {
      return current.hash;
    }
    return typeof current.raw === "string" ? current.raw : "";
  }

  function parseCurrent() {
    const actual = readLocationHash();
    if (!isRouteHash(actual)) {
      // A non-route fragment must not be parsed as unknown_route.
      return { ...current };
    }
    return parseHashRoute(actual);
  }

  return {
    start,
    stop,
    subscribe,
    navigate,
    handleHashChange,
    isRouteHash,
    getCurrent,
    getCurrentHash,
    parseCurrent,
    isStarted: () => started,
  };
}

export default createHashRouter;
