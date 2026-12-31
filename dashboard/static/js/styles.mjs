/**
 * Dynamic same-origin stylesheet loader.
 *
 * View modules use loadStylesheet("/static/...css") to load their CSS without
 * editing index.html. Only validated `/static/...css` paths are accepted;
 * cross-origin, protocol-relative, absolute, traversal, encoded, query or
 * dotfile paths are rejected. Links are deduplicated per document by
 * normalized path and concurrent calls share one promise.
 */

const STYLESHEET_PREFIX = "/static/";
const MAX_STYLESHEET_PATH_LENGTH = 512;
const SEGMENT_RE = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
const DEFAULT_TIMEOUT_MS = 15000;
const registries = new WeakMap();

export class StylesheetError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "StylesheetError";
    this.code = code;
  }
}

/**
 * Validate and normalize a same-origin stylesheet path.
 *
 * @param {unknown} href
 * @returns {string}
 */
export function normalizeStylesheetPath(href) {
  const fail = () => {
    throw new StylesheetError(
      "invalid_stylesheet_path",
      "Stylesheet path must be a safe same-origin /static/...css path.",
    );
  };
  if (
    typeof href !== "string" ||
    href.length === 0 ||
    href.length > MAX_STYLESHEET_PATH_LENGTH
  ) {
    fail();
  }
  if (href !== href.trim()) {
    fail();
  }
  if (/[\u0000-\u0020\u007f\\?#%]/.test(href)) {
    fail();
  }
  if (href.startsWith("//") || href.includes("://") || !href.startsWith(STYLESHEET_PREFIX)) {
    fail();
  }
  if (href.includes("//")) {
    fail();
  }
  const relative = href.slice(STYLESHEET_PREFIX.length);
  if (!relative || relative.endsWith("/")) {
    fail();
  }
  const segments = relative.split("/");
  for (const segment of segments) {
    if (!segment || segment === "." || segment === "..") {
      fail();
    }
    if (segment.startsWith(".")) {
      fail();
    }
    if (!SEGMENT_RE.test(segment)) {
      fail();
    }
  }
  if (!href.endsWith(".css")) {
    fail();
  }
  return href;
}

export function isSafeStylesheetPath(href) {
  try {
    normalizeStylesheetPath(href);
    return true;
  } catch {
    return false;
  }
}

export const validateStylesheetPath = normalizeStylesheetPath;

function getRegistry(doc) {
  if (!doc || (typeof doc !== "object" && typeof doc !== "function")) {
    return null;
  }
  let registry = registries.get(doc);
  if (!registry) {
    registry = { pending: new Map(), loaded: new Map() };
    registries.set(doc, registry);
  }
  return registry;
}

function getAttributeValue(element, name) {
  if (!element || typeof element.getAttribute !== "function") {
    return null;
  }
  try {
    const value = element.getAttribute(name);
    return typeof value === "string" ? value : null;
  } catch {
    return null;
  }
}

function findExistingStylesheetLink(doc, normalized) {
  const links = [];
  if (doc && typeof doc.querySelectorAll === "function") {
    try {
      const found = doc.querySelectorAll('link[rel="stylesheet"]');
      if (found) {
        for (const link of Array.from(found)) {
          links.push(link);
        }
      }
    } catch {
      // Fall back to scanning head children below.
    }
  }
  if (links.length === 0 && doc && doc.head && doc.head.childNodes) {
    for (const child of Array.from(doc.head.childNodes)) {
      if (
        child &&
        child.nodeType === 1 &&
        typeof child.tagName === "string" &&
        child.tagName.toLowerCase() === "link"
      ) {
        links.push(child);
      }
    }
  }
  for (const link of links) {
    const rel = String(getAttributeValue(link, "rel") || "")
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
    if (!rel.includes("stylesheet")) {
      continue;
    }
    const rawHref = getAttributeValue(link, "href");
    if (typeof rawHref !== "string") {
      continue;
    }
    try {
      if (normalizeStylesheetPath(rawHref) === normalized) {
        return link;
      }
    } catch {
      // Ignore non-loader or external link elements.
    }
  }
  return null;
}

function removeLink(link) {
  if (
    link &&
    link.parentNode &&
    typeof link.parentNode.removeChild === "function"
  ) {
    try {
      link.parentNode.removeChild(link);
    } catch {
      // Removing a detached/detached-like node is harmless.
    }
  }
}

/**
 * Load a same-origin stylesheet once per document and path.
 *
 * @param {string} href
 * @param {{doc?: Document, timeoutMs?: number}} [options]
 * @returns {Promise<HTMLLinkElement>}
 */
export function loadStylesheet(href, options = {}) {
  let normalized;
  try {
    normalized = normalizeStylesheetPath(href);
  } catch (error) {
    return Promise.reject(error);
  }
  const opts = options && typeof options === "object" ? options : {};
  const doc = opts.doc || (typeof globalThis !== "undefined" ? globalThis.document : null);
  if (!doc || typeof doc.createElement !== "function") {
    return Promise.reject(
      new StylesheetError(
        "stylesheet_document_unavailable",
        "A document is required to load stylesheets.",
      ),
    );
  }
  const registry = getRegistry(doc);
  if (!registry) {
    return Promise.reject(
      new StylesheetError(
        "stylesheet_document_unavailable",
        "A document is required to load stylesheets.",
      ),
    );
  }
  if (registry.loaded.has(normalized)) {
    return Promise.resolve(registry.loaded.get(normalized));
  }
  if (registry.pending.has(normalized)) {
    return registry.pending.get(normalized);
  }
  const existing = findExistingStylesheetLink(doc, normalized);
  if (existing) {
    registry.loaded.set(normalized, existing);
    return Promise.resolve(existing);
  }

  let resolvePromise;
  let rejectPromise;
  const promise = new Promise((resolve, reject) => {
    resolvePromise = resolve;
    rejectPromise = reject;
  });
  registry.pending.set(normalized, promise);

  let link = null;
  let timer = null;
  let settled = false;

  const cleanup = () => {
    if (timer !== null && typeof clearTimeout === "function") {
      clearTimeout(timer);
      timer = null;
    }
    if (link && typeof link.removeEventListener === "function") {
      try {
        link.removeEventListener("load", onLoad);
        link.removeEventListener("error", onError);
      } catch {
        // Listener cleanup is best effort.
      }
    }
  };

  const fail = (error) => {
    if (settled) {
      return;
    }
    settled = true;
    cleanup();
    removeLink(link);
    if (registry.pending.get(normalized) === promise) {
      registry.pending.delete(normalized);
    }
    rejectPromise(error);
  };

  const onLoad = () => {
    if (settled) {
      return;
    }
    settled = true;
    cleanup();
    if (link && typeof link.setAttribute === "function") {
      try {
        link.setAttribute("data-stylesheet-loader", "loaded");
      } catch {
        // The marker is informational only.
      }
    }
    registry.loaded.set(normalized, link);
    if (registry.pending.get(normalized) === promise) {
      registry.pending.delete(normalized);
    }
    resolvePromise(link);
  };

  const onError = () => {
    fail(new StylesheetError("stylesheet_load_failed", "Stylesheet failed to load."));
  };

  try {
    link = doc.createElement("link");
    if (!link || typeof link.setAttribute !== "function") {
      throw new Error("link creation failed");
    }
    link.setAttribute("rel", "stylesheet");
    link.setAttribute("href", normalized);
    link.setAttribute("data-stylesheet-loader", "pending");
    if (typeof link.addEventListener !== "function") {
      throw new Error("link listeners unavailable");
    }
    link.addEventListener("load", onLoad);
    link.addEventListener("error", onError);
    const container = doc.head || doc.documentElement || doc.body || null;
    if (!container || typeof container.appendChild !== "function") {
      throw new Error("document head unavailable");
    }
    container.appendChild(link);
    const timeoutMs = typeof opts.timeoutMs === "number" && Number.isFinite(opts.timeoutMs)
      ? opts.timeoutMs
      : DEFAULT_TIMEOUT_MS;
    if (!settled && timeoutMs > 0 && typeof setTimeout === "function") {
      timer = setTimeout(() => {
        fail(new StylesheetError("stylesheet_timeout", "Stylesheet load timed out."));
      }, Math.min(timeoutMs, 60000));
    }
  } catch {
    fail(new StylesheetError("stylesheet_load_failed", "Stylesheet could not be loaded."));
  }
  return promise;
}

/**
 * Clear loader caches for a document (test/teardown helper).
 *
 * @param {Document} doc
 */
export function resetStylesheetLoader(doc) {
  if (!doc || (typeof doc !== "object" && typeof doc !== "function")) {
    return;
  }
  registries.delete(doc);
}

export default {
  StylesheetError,
  isSafeStylesheetPath,
  loadStylesheet,
  normalizeStylesheetPath,
  resetStylesheetLoader,
  validateStylesheetPath,
};
