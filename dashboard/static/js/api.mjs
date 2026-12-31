/**
 * Same-origin read-only API client for the dashboard contract.
 *
 * The client only issues GET requests to same-origin `/api/...` paths, never
 * sends cookies or credentials, never follows redirects, parses the documented
 * five-key response envelope and converts structured/transport errors into
 * safe ApiError instances whose text never exposes secrets, session ids or
 * filesystem paths. No third-party dependencies are used.
 */

export const DEFAULT_TIMEOUT_MS = 15000;
export const MAX_ERROR_MESSAGE_LENGTH = 500;
export const MAX_API_PATH_LENGTH = 2048;

const REVISION_RE = /^sha256:[0-9a-f]{64}$/;
const ERROR_CODE_RE = /^[a-z][a-z0-9_-]{0,63}$/;
const CONTROL_RE = /[\u0000-\u001f\u007f]/g;
const WHITESPACE_RE = /\s+/g;
const SESSION_RE = /ses_[A-Za-z0-9_-]+/g;
const TOKEN_PATH_RE = /\.opencode[\\/]plugins[\\/]\.runtime-token/g;
const TOKEN_HASH_ASSIGN_RE = /((?:plugin_|runtime_)?token_sha256)\s*[:=]\s*['"]?[0-9a-fA-F]{8,}['"]?/gi;
const TOKEN_ASSIGN_RE = /(token|secret|password|credential|api[_-]?key|private[_-]?key)(\s*[:=]\s*)([^\s,;]+)/gi;
const WIN_ABS_PATH_RE = /(^|[^A-Za-z0-9])[A-Za-z]:[\\/][^\s'"<>|,;:()\[\]{}]*/g;
const POSIX_ABS_PATH_RE = /(^|[\s'"=:(,])\/(?:home|Users|tmp|var|etc|root|opt|srv|mnt|workspace|private|usr|bin|sbin|lib)\/[^\s'"<>|,;:()\[\]{}]*/g;
const SENSITIVE_KEY_RE = /(token|secret|password|credential|api[_-]?key|private[_-]?key)/i;
const SESSION_KEY_RE = /(^|[_-])session([_-]|$)/i;

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

/**
 * Sanitize arbitrary error text into a single-line safe message.
 *
 * @param {unknown} value
 * @param {number} [maxLength]
 * @returns {string}
 */
export function sanitizeErrorMessage(value, maxLength = MAX_ERROR_MESSAGE_LENGTH) {
  let text;
  if (value === null || value === undefined) {
    text = "Request failed.";
  } else if (typeof value === "string") {
    text = value;
  } else if (value instanceof Error) {
    text = value.message || "Request failed.";
  } else {
    text = String(value);
  }
  if (!text.trim()) {
    return "Request failed.";
  }
  if (text.includes("Traceback")) {
    text = "Server error.";
  }
  text = text.replace(SESSION_RE, "ses_<redacted>");
  text = text.replace(TOKEN_PATH_RE, "<token-path>");
  text = text.replace(TOKEN_HASH_ASSIGN_RE, "<redacted>");
  text = text.replace(TOKEN_ASSIGN_RE, (_match, key, separator) => `${key}${separator}<redacted>`);
  text = text.replace(WIN_ABS_PATH_RE, "$1<path>");
  text = text.replace(POSIX_ABS_PATH_RE, "$1<path>");
  text = text.replace(CONTROL_RE, " ").replace(WHITESPACE_RE, " ").trim();
  const limit = Number.isInteger(maxLength) && maxLength > 0
    ? Math.min(maxLength, 2000)
    : MAX_ERROR_MESSAGE_LENGTH;
  if (text.length > limit) {
    text = `${text.slice(0, Math.max(0, limit - 3))}...`;
  }
  return text || "Request failed.";
}

function redactSessionValueForDetails(value) {
  if (value === null || value === undefined || value === "") {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => redactSessionValueForDetails(item));
  }
  if (typeof value === "string") {
    return value.startsWith("ses_") ? "ses_<redacted>" : "<redacted-session>";
  }
  return "<redacted-session>";
}

/**
 * Recursively sanitize optional error.details for safe client display.
 *
 * Sensitive token/secret keys are omitted, session-like keys are redacted,
 * depth is bounded to four levels and long collections are truncated.
 *
 * @param {unknown} value
 * @param {number} [depth]
 * @param {Set<object>} [seen]
 * @returns {unknown}
 */
export function sanitizeErrorDetails(value, depth = 0, seen = new Set()) {
  if (depth > 4) {
    return "<truncated>";
  }
  if (value === null || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string") {
    return sanitizeErrorMessage(value, MAX_ERROR_MESSAGE_LENGTH);
  }
  if (Array.isArray(value)) {
    return value.slice(0, 50).map((item) => sanitizeErrorDetails(item, depth + 1, seen));
  }
  if (typeof value === "object") {
    if (seen.has(value)) {
      return "<truncated>";
    }
    seen.add(value);
    const out = {};
    let count = 0;
    for (const [key, item] of Object.entries(value)) {
      if (count >= 50) {
        break;
      }
      if (SENSITIVE_KEY_RE.test(key)) {
        continue;
      }
      if (SESSION_KEY_RE.test(key)) {
        out[key] = redactSessionValueForDetails(item);
        count += 1;
        continue;
      }
      out[key] = sanitizeErrorDetails(item, depth + 1, seen);
      count += 1;
    }
    seen.delete(value);
    return out;
  }
  return null;
}

/**
 * Structured client-side API/transport error.
 */
export class ApiError extends Error {
  constructor(options = {}) {
    const safeMessage = sanitizeErrorMessage(options.message);
    super(safeMessage);
    this.name = "ApiError";
    const rawCode = typeof options.code === "string" ? options.code.trim() : "";
    this.code = ERROR_CODE_RE.test(rawCode) ? rawCode : "internal_error";
    this.status = Number.isInteger(options.status) ? options.status : 0;
    this.details = options.details === undefined ? null : options.details;
    this.revision = options.revision === undefined ? null : options.revision;
    this.generatedAt = options.generatedAt === undefined ? null : options.generatedAt;
    this.kind = typeof options.kind === "string" ? options.kind : "api";
    this.isAbort = Boolean(options.isAbort);
    this.ok = false;
  }
}

export function isApiError(error) {
  return Boolean(
    error &&
      typeof error === "object" &&
      error.name === "ApiError" &&
      typeof error.code === "string" &&
      typeof error.status === "number",
  );
}

export function isAbortError(error) {
  if (!error || typeof error !== "object") {
    return false;
  }
  if (error.name === "AbortError") {
    return true;
  }
  return Boolean(
    isApiError(error) &&
      (error.isAbort ||
        error.code === "request_aborted" ||
        error.code === "request_timeout"),
  );
}

/**
 * Validate that a revision is either null or a canonical sha256 revision.
 *
 * @param {unknown} value
 * @returns {boolean}
 */
export function isValidRevision(value) {
  return value === null || (typeof value === "string" && REVISION_RE.test(value));
}

/**
 * Validate a same-origin API path before any fetch call.
 *
 * Only `/api/...` paths are accepted; absolute/protocol-relative URLs,
 * cross-origin paths, backslashes, control characters, fragments, duplicate
 * slashes and dot/traversal path segments are rejected.
 *
 * @param {unknown} path
 * @returns {string}
 */
export function validateSameOriginPath(path) {
  const fail = () => {
    throw new ApiError({
      code: "invalid_url",
      message: "Request path must be a same-origin /api path.",
      kind: "invalid",
    });
  };
  if (typeof path !== "string" || path.length === 0 || path.length > MAX_API_PATH_LENGTH) {
    fail();
  }
  if (path !== path.trim()) {
    fail();
  }
  if (/[\u0000-\u0020\u007f\\#]/.test(path)) {
    fail();
  }
  if (!path.startsWith("/api/")) {
    fail();
  }
  if (path.startsWith("//") || path.includes("//") || path.includes("://")) {
    fail();
  }
  const pathOnly = path.split("?")[0];
  if (pathOnly.length < 5 || !pathOnly.startsWith("/api/")) {
    fail();
  }
  const segments = pathOnly.slice(1).split("/");
  for (const segment of segments) {
    if (!segment || segment === "." || segment === "..") {
      fail();
    }
    if (/%2e|%2f|%5c/i.test(segment)) {
      fail();
    }
  }
  return path;
}

/**
 * Normalize a success envelope or throw a structured ApiError.
 *
 * @param {unknown} payload
 * @param {{status?: number, etag?: string|null}} [meta]
 * @returns {object}
 */
export function parseEnvelope(payload, meta = {}) {
  const status = Number.isInteger(meta.status) ? meta.status : 200;
  const etag = typeof meta.etag === "string" ? meta.etag : null;
  const invalid = (message) => {
    throw new ApiError({
      code: "invalid_response",
      message,
      status,
      kind: "invalid",
    });
  };
  if (!isPlainObject(payload)) {
    invalid("Server returned an invalid response envelope.");
  }
  for (const key of ["ok", "data", "error", "generated_at", "revision"]) {
    if (!Object.prototype.hasOwnProperty.call(payload, key)) {
      invalid("Server returned an incomplete response envelope.");
    }
  }
  if (typeof payload.ok !== "boolean") {
    invalid("Server returned an invalid response envelope.");
  }
  if (!isValidRevision(payload.revision)) {
    invalid("Server returned an invalid revision.");
  }
  const generatedAt = payload.generated_at;
  if (
    typeof generatedAt !== "string" ||
    !generatedAt.trim() ||
    generatedAt.length > 64 ||
    Number.isNaN(Date.parse(generatedAt))
  ) {
    invalid("Server returned an invalid generated_at timestamp.");
  }
  if (payload.ok === true) {
    if (payload.error !== null) {
      invalid("Server returned an invalid success envelope.");
    }
    return {
      ok: true,
      data: payload.data,
      error: null,
      generated_at: generatedAt,
      generatedAt,
      revision: payload.revision,
      status,
      etag,
    };
  }
  if (payload.data !== null) {
    invalid("Server returned an invalid error envelope.");
  }
  const errorPayload = payload.error;
  if (
    !isPlainObject(errorPayload) ||
    typeof errorPayload.code !== "string" ||
    !errorPayload.code.trim() ||
    typeof errorPayload.message !== "string" ||
    !errorPayload.message.trim()
  ) {
    invalid("Server returned an invalid error envelope.");
  }
  const rawCode = errorPayload.code.trim();
  const code = ERROR_CODE_RE.test(rawCode) ? rawCode : "internal_error";
  const details = Object.prototype.hasOwnProperty.call(errorPayload, "details") && errorPayload.details !== undefined
    ? sanitizeErrorDetails(errorPayload.details)
    : null;
  throw new ApiError({
    code,
    message: errorPayload.message,
    status,
    details,
    revision: payload.revision,
    generatedAt,
    kind: "api",
  });
}

export function httpStatusErrorCode(status) {
  switch (status) {
    case 400:
      return "invalid_request";
    case 403:
      return "forbidden";
    case 404:
      return "not_found";
    case 405:
      return "method_not_allowed";
    case 413:
      return "payload_too_large";
    case 415:
      return "unsupported_media_type";
    case 500:
      return "internal_error";
    case 503:
      return "service_unavailable";
    default:
      return status ? `http_${status}` : "network_error";
  }
}

function httpStatusError(status) {
  const safeStatus = Number.isInteger(status) ? status : 0;
  return new ApiError({
    code: httpStatusErrorCode(safeStatus),
    message: safeStatus ? `Request failed with HTTP ${safeStatus}.` : "Unable to reach the dashboard API.",
    status: safeStatus,
    kind: safeStatus ? "api" : "network",
  });
}

function mapAbort(cause) {
  if (cause === "timeout") {
    return new ApiError({
      code: "request_timeout",
      message: "Request timed out.",
      kind: "timeout",
      isAbort: true,
    });
  }
  return new ApiError({
    code: "request_aborted",
    message: "Request was cancelled.",
    kind: "abort",
    isAbort: true,
  });
}

function mapFetchFailure(error, abortCause, externalSignal) {
  if (abortCause) {
    return mapAbort(abortCause);
  }
  if (externalSignal && externalSignal.aborted) {
    return mapAbort("abort");
  }
  if (error && error.name === "AbortError") {
    return mapAbort("abort");
  }
  return new ApiError({
    code: "network_error",
    message: "Unable to reach the dashboard API.",
    kind: "network",
  });
}

function normalizeTimeout(value) {
  if (value === undefined) {
    return DEFAULT_TIMEOUT_MS;
  }
  if (value === null) {
    return 0;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    if (value <= 0) {
      return 0;
    }
    return Math.min(value, 300000);
  }
  return DEFAULT_TIMEOUT_MS;
}

function readHeader(response, name) {
  try {
    if (response && response.headers && typeof response.headers.get === "function") {
      const value = response.headers.get(name);
      return typeof value === "string" ? value : null;
    }
  } catch {
    return null;
  }
  return null;
}

async function readResponseText(response) {
  if (response && typeof response.text === "function") {
    const text = await response.text();
    return typeof text === "string" ? text : "";
  }
  if (response && typeof response.json === "function") {
    const parsed = await response.json();
    return JSON.stringify(parsed);
  }
  throw new Error("unreadable response");
}

/**
 * Fetch and validate a contract envelope from a same-origin /api path.
 *
 * Error envelopes, HTTP error statuses, malformed bodies, network failures,
 * external aborts and timeouts reject with ApiError. Only GET is allowed.
 *
 * @param {string} path
 * @param {object} [options]
 * @returns {Promise<object>}
 */
export async function fetchEnvelope(path, options = {}) {
  const normalizedPath = validateSameOriginPath(path);
  const method = options.method === undefined ? "GET" : String(options.method).toUpperCase();
  if (method !== "GET") {
    throw new ApiError({
      code: "invalid_method",
      message: "Only read-only GET requests are supported.",
      kind: "invalid",
    });
  }
  const fetchImpl = typeof options.fetchImpl === "function"
    ? options.fetchImpl
    : (typeof globalThis !== "undefined" && typeof globalThis.fetch === "function"
        ? globalThis.fetch.bind(globalThis)
        : null);
  if (!fetchImpl) {
    throw new ApiError({
      code: "network_error",
      message: "Unable to reach the dashboard API.",
      kind: "network",
    });
  }
  const timeoutMs = normalizeTimeout(options.timeoutMs);
  const externalSignal = options.signal || null;
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  let abortCause = null;
  let timer = null;
  let abortHandler = null;
  const onAbort = (cause) => {
    if (!abortCause) {
      abortCause = cause;
      if (controller) {
        try {
          controller.abort();
        } catch {
          // Ignore abort implementation errors.
        }
      }
    }
  };
  try {
    if (externalSignal) {
      if (externalSignal.aborted) {
        throw mapAbort("abort");
      }
      abortHandler = () => onAbort("abort");
      if (typeof externalSignal.addEventListener === "function") {
        externalSignal.addEventListener("abort", abortHandler, { once: true });
      }
    }
    if (controller && timeoutMs > 0 && typeof setTimeout === "function") {
      timer = setTimeout(() => onAbort("timeout"), timeoutMs);
    }
    const headers = { Accept: "application/json" };
    if (typeof options.ifNoneMatch === "string" && options.ifNoneMatch) {
      headers["If-None-Match"] = options.ifNoneMatch;
    }
    let response;
    try {
      response = await fetchImpl(normalizedPath, {
        method: "GET",
        mode: "same-origin",
        credentials: "omit",
        cache: "no-store",
        redirect: "error",
        referrerPolicy: "no-referrer",
        headers,
        signal: controller ? controller.signal : (externalSignal || undefined),
      });
    } catch (error) {
      throw mapFetchFailure(error, abortCause, externalSignal);
    }
    if (abortCause) {
      throw mapAbort(abortCause);
    }
    if (!response || typeof response !== "object") {
      throw new ApiError({
        code: "invalid_response",
        message: "Server returned an invalid response.",
        kind: "invalid",
      });
    }
    const status = Number.isInteger(response.status) ? response.status : 0;
    const etag = readHeader(response, "etag");
    if (status === 304) {
      return {
        ok: true,
        notModified: true,
        data: null,
        error: null,
        generated_at: null,
        generatedAt: null,
        revision: null,
        status: 304,
        etag,
      };
    }
    let text;
    try {
      text = await readResponseText(response);
    } catch {
      if (abortCause) {
        throw mapAbort(abortCause);
      }
      if (externalSignal && externalSignal.aborted) {
        throw mapAbort("abort");
      }
      throw new ApiError({
        code: "invalid_response",
        message: "Server returned an invalid response.",
        status,
        kind: "invalid",
      });
    }
    if (abortCause) {
      throw mapAbort(abortCause);
    }
    if (!text || !text.trim()) {
      if (status >= 200 && status < 300) {
        throw new ApiError({
          code: "invalid_response",
          message: "Server returned an empty response.",
          status,
          kind: "invalid",
        });
      }
      throw httpStatusError(status);
    }
    let payload;
    try {
      payload = JSON.parse(text);
    } catch {
      if (status >= 200 && status < 300) {
        throw new ApiError({
          code: "invalid_response",
          message: "Server returned a non-JSON response.",
          status,
          kind: "invalid",
        });
      }
      throw httpStatusError(status);
    }
    if (status >= 200 && status < 300) {
      return parseEnvelope(payload, { status, etag });
    }
    if (isPlainObject(payload) && payload.ok === false) {
      parseEnvelope(payload, { status, etag });
    }
    throw httpStatusError(status);
  } finally {
    if (timer !== null && typeof clearTimeout === "function") {
      clearTimeout(timer);
    }
    if (
      externalSignal &&
      abortHandler &&
      typeof externalSignal.removeEventListener === "function"
    ) {
      try {
        externalSignal.removeEventListener("abort", abortHandler);
      } catch {
        // Ignore listener cleanup errors.
      }
    }
  }
}

/**
 * Convenience helper returning only envelope.data for a successful GET.
 *
 * @param {string} path
 * @param {object} [options]
 * @returns {Promise<unknown>}
 */
export async function apiGet(path, options = {}) {
  const envelope = await fetchEnvelope(path, options);
  return envelope.notModified ? null : envelope.data;
}

export const apiGetEnvelope = fetchEnvelope;

export default {
  ApiError,
  DEFAULT_TIMEOUT_MS,
  apiGet,
  apiGetEnvelope,
  fetchEnvelope,
  httpStatusErrorCode,
  isAbortError,
  isApiError,
  isValidRevision,
  parseEnvelope,
  sanitizeErrorDetails,
  sanitizeErrorMessage,
  validateSameOriginPath,
};
