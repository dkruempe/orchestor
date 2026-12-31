/**
 * Read-only SSE client wrapper for `/api/projects/<projectId>/events`.
 *
 * Responsibilities (docs/dashboard-api.md §8, FR-016):
 *   - connect with EventSource and expose connected / reconnecting / disconnected
 *     states plus a polite aria-live status hook;
 *   - track `Last-Event-ID` (`<epoch>:<sequence>`) and compare the epoch,
 *     sequence and revision carried by `connected` and `state_changed` events;
 *   - bounded exponential backoff using the server's `retry_ms` guidance;
 *   - refetch canonical endpoints on reconnect / epoch change / revision change
 *     (the server keeps no event log and never replays missed events);
 *   - suppress duplicate sequences and duplicate revisions, and coalesce rapid
 *     `state_changed` bursts into a single refetch notification;
 *   - fall back to bounded read-only polling of `/api/projects` (canonical
 *     per-project revision, no orchctl spawn) when EventSource is unsupported
 *     or errors repeatedly;
 *   - clean up EventSource listeners, timers and callbacks on stop;
 *   - keep no client storage (no localStorage/sessionStorage/IndexedDB/cookies)
 *     and never send credentials.
 *
 * All transports (EventSource factory, fetch, timers) are injectable so the
 * state machine is deterministic and testable in Node and the browser harness.
 */
import { ANNOUNCEMENT_CHANNEL, CONNECTION_MESSAGES } from "./state.mjs";
import { formatDisplayText } from "./format.mjs";
import { fetchEnvelope } from "./api.mjs";
import { setAttributeSafe, setText } from "./dom.mjs";

export const SSE_STATES = Object.freeze(["connected", "reconnecting", "polling", "disconnected"]);

export const POLLING_MESSAGE = "Live stream unavailable; polling for updates automatically.";

export const DEFAULT_RETRY_MS = 2000;
export const MIN_RETRY_MS = 100;
export const MAX_RETRY_MS = 30000;
export const DEFAULT_MAX_RECONNECT_ATTEMPTS = 5;
export const DEFAULT_POLL_INTERVAL_MS = 2000;
export const MIN_POLL_INTERVAL_MS = 500;
export const MAX_POLL_INTERVAL_MS = 60000;
export const DEFAULT_COALESCE_MS = 50;
export const DEFAULT_POLL_TIMEOUT_MS = 10000;
export const SSE_PROJECTS_POLL_PATH = "/api/projects";

const PROJECT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;
const SECRET_PROJECT_NAME_RE =
  /^(?:\.env(?:\.|$)|\.netrc$|\.npmrc$|secrets\.ya?ml$|credentials\.json$|id_(?:rsa|ed25519|ecdsa|dsa)|.*(?:token|secret|password|credential).*|.*\.(?:pem|key|p12|pfx|p8|jks)$)/i;
const REVISION_RE = /^sha256:[0-9a-f]{64}$/;
const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;
const ALLOWED_CHANGED_DOMAINS = Object.freeze([
  "project",
  "stage",
  "tasks",
  "waves",
  "reviews",
  "history",
  "model_lock",
  "approvals",
  "blockers",
  "decisions",
  "failures",
]);
const ALLOWED_DOMAIN_SET = new Set(ALLOWED_CHANGED_DOMAINS);

const STATUS_LABELS = Object.freeze({
  connected: "Live updates connected",
  reconnecting: "Live updates reconnecting",
  polling: "Live updates via polling",
  disconnected: "Live updates disconnected",
});

export class SseClientError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "SseClientError";
    this.code = code;
  }
}

function isPlainObject(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    return false;
  }
  const proto = Object.getPrototypeOf(value);
  return proto === Object.prototype || proto === null;
}

function clampNumber(value, min, max, fallback) {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    return fallback;
  }
  return Math.min(max, Math.max(min, value));
}

function nonNegativeInteger(value, fallback) {
  return Number.isInteger(value) && value >= 0 ? value : fallback;
}

function normalizeProjectId(projectId) {
  if (typeof projectId !== "string" || !PROJECT_ID_RE.test(projectId)) {
    throw new SseClientError(
      "invalid_project_id",
      "Project id must be a canonical dashboard project identifier.",
    );
  }
  if (SECRET_PROJECT_NAME_RE.test(projectId)) {
    throw new SseClientError(
      "invalid_project_id",
      "Project id must not reference a secret or credential-like path name.",
    );
  }
  return projectId;
}

/**
 * Build and validate the same-origin SSE URL for a project.
 *
 * @param {unknown} projectId
 * @returns {string}
 */
export function buildEventsUrl(projectId) {
  const id = normalizeProjectId(projectId);
  return `/api/projects/${id}/events`;
}

/**
 * Normalize a connection state label.
 *
 * @param {unknown} state
 * @returns {"connected"|"reconnecting"|"disconnected"}
 */
export function normalizeSseState(state) {
  const value = typeof state === "string" ? state.trim().toLowerCase() : "";
  return SSE_STATES.includes(value) ? value : "disconnected";
}

/**
 * Polite aria-live status description derived from state/format helpers.
 *
 * `polling` is a distinct working fallback state: EventSource is unavailable
 * or exhausted but bounded polling continues to refetch canonical data, so it
 * must not use the true-disconnection stale/reconnect message.
 *
 * @param {unknown} state
 * @returns {{state: string, label: string, message: string, ariaLive: string, channel: string, connected: boolean, polling: boolean}}
 */
export function getConnectionStatusInfo(state) {
  const normalized = normalizeSseState(state);
  let rawMessage;
  if (normalized === "polling") {
    rawMessage = POLLING_MESSAGE;
  } else if (Object.prototype.hasOwnProperty.call(CONNECTION_MESSAGES, normalized)) {
    rawMessage = CONNECTION_MESSAGES[normalized];
  } else {
    rawMessage = CONNECTION_MESSAGES.disconnected;
  }
  const message = formatDisplayText(rawMessage, {
    fallback: normalized === "polling" ? POLLING_MESSAGE : CONNECTION_MESSAGES.disconnected,
  });
  return {
    state: normalized,
    label: STATUS_LABELS[normalized],
    message,
    ariaLive: ANNOUNCEMENT_CHANNEL,
    channel: ANNOUNCEMENT_CHANNEL,
    connected: normalized === "connected",
    polling: normalized === "polling",
  };
}

/**
 * Apply the connection status as inert text plus polite aria-live attributes.
 * Uses DOM text/attribute helpers only (no markup sinks).
 *
 * @param {Element} element
 * @param {unknown} state
 * @returns {Element|null}
 */
export function renderSseStatusInto(element, state) {
  if (!element) {
    return null;
  }
  const info = getConnectionStatusInfo(state);
  setText(element, info.message);
  try {
    setAttributeSafe(element, "aria-live", info.ariaLive);
    setAttributeSafe(element, "role", "status");
    setAttributeSafe(element, "data-connection", info.state);
  } catch {
    // Detached or restricted elements still receive the safe status text.
  }
  return element;
}

/**
 * Bounded exponential backoff delay (deterministic, no jitter).
 *
 * Attempt 1 uses the server retry guidance; each later attempt doubles until
 * capped at `maxRetryMs` (never above MAX_RETRY_MS).
 *
 * @param {number} attempt
 * @param {{retryMs?: number, maxRetryMs?: number}} [options]
 * @returns {number}
 */
export function computeBackoffDelay(attempt, options = {}) {
  const normalizedAttempt =
    Number.isInteger(attempt) && attempt > 0 ? attempt : 1;
  const maxRetryMs = clampNumber(
    options && options.maxRetryMs,
    MIN_RETRY_MS,
    MAX_RETRY_MS,
    MAX_RETRY_MS,
  );
  const baseRetryMs = clampNumber(
    options && options.retryMs,
    MIN_RETRY_MS,
    maxRetryMs,
    Math.min(DEFAULT_RETRY_MS, maxRetryMs),
  );
  const exponent = Math.min(normalizedAttempt - 1, 10);
  return Math.min(maxRetryMs, Math.round(baseRetryMs * 2 ** exponent));
}

/**
 * Parse an SSE event id of the form `<epoch>:<sequence>`.
 *
 * @param {unknown} raw
 * @returns {{epoch: string, sequence: number}|null}
 */
export function parseEventId(raw) {
  if (typeof raw !== "string") {
    return null;
  }
  const trimmed = raw.trim();
  if (!trimmed || trimmed.length > 512) {
    return null;
  }
  const separator = trimmed.lastIndexOf(":");
  if (separator <= 0 || separator === trimmed.length - 1) {
    return null;
  }
  const epoch = trimmed.slice(0, separator);
  const sequenceText = trimmed.slice(separator + 1);
  if (!/^[0-9]{1,15}$/.test(sequenceText)) {
    return null;
  }
  const sequence = Number.parseInt(sequenceText, 10);
  if (!Number.isSafeInteger(sequence) || sequence < 0) {
    return null;
  }
  if (!isValidEpoch(epoch)) {
    return null;
  }
  return { epoch, sequence };
}

function isValidEpoch(value) {
  if (typeof value !== "string") {
    return false;
  }
  const trimmed = value.trim();
  if (!trimmed || trimmed.length > 128) {
    return false;
  }
  if (CONTROL_CHARS_RE.test(trimmed)) {
    return false;
  }
  return true;
}

function parseEventPayload(event) {
  if (!event || typeof event !== "object") {
    return null;
  }
  let raw = event.data;
  if (typeof raw === "string") {
    if (!raw.trim() || raw.length > 65536) {
      return null;
    }
    try {
      raw = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  return isPlainObject(raw) ? raw : null;
}

function normalizeChangedDomains(value) {
  if (!Array.isArray(value)) {
    return [];
  }
  const seen = new Set();
  const out = [];
  for (const item of value) {
    if (typeof item !== "string" || !ALLOWED_DOMAIN_SET.has(item)) {
      continue;
    }
    if (!seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
    if (out.length >= 32) {
      break;
    }
  }
  return out;
}

function normalizeTimestamp(value) {
  if (typeof value !== "string" || value.length > 64 || CONTROL_CHARS_RE.test(value)) {
    return null;
  }
  return value;
}

function parseConnectedEvent(event, projectId, currentRetryMs, maxRetryMs) {
  const data = parseEventPayload(event);
  if (!data || data.project_id !== projectId) {
    return null;
  }
  const idParts = parseEventId(event.lastEventId);
  const epoch = isValidEpoch(data.epoch) ? data.epoch.trim() : (idParts ? idParts.epoch : null);
  const sequence = Number.isInteger(data.sequence) && data.sequence >= 0
    ? data.sequence
    : (idParts ? idParts.sequence : null);
  if (!epoch || sequence === null) {
    return null;
  }
  if (idParts && (idParts.epoch !== epoch || idParts.sequence !== sequence)) {
    return null;
  }
  let revision;
  if (data.revision === null) {
    revision = null;
  } else if (typeof data.revision === "string" && REVISION_RE.test(data.revision)) {
    revision = data.revision;
  } else {
    return null;
  }
  const retryMs = clampNumber(
    data.retry_ms,
    MIN_RETRY_MS,
    maxRetryMs,
    currentRetryMs,
  );
  return {
    epoch,
    sequence,
    revision,
    retryMs,
    eventId: `${epoch}:${sequence}`,
    timestamp: normalizeTimestamp(data.timestamp),
  };
}

function parseStateChangedEvent(event, projectId) {
  const data = parseEventPayload(event);
  if (!data || data.project_id !== projectId) {
    return null;
  }
  const idParts = parseEventId(event.lastEventId);
  const epoch = isValidEpoch(data.epoch) ? data.epoch.trim() : (idParts ? idParts.epoch : null);
  const sequence = Number.isInteger(data.sequence) && data.sequence >= 0
    ? data.sequence
    : (idParts ? idParts.sequence : null);
  if (!epoch || sequence === null) {
    return null;
  }
  if (idParts && (idParts.epoch !== epoch || idParts.sequence !== sequence)) {
    return null;
  }
  if (typeof data.revision !== "string" || !REVISION_RE.test(data.revision)) {
    return null;
  }
  return {
    epoch,
    sequence,
    revision: data.revision,
    changedDomains: normalizeChangedDomains(data.changed_domains),
    historyLength: Number.isInteger(data.history_length) && data.history_length >= 0
      ? data.history_length
      : null,
    timestamp: normalizeTimestamp(data.timestamp),
    eventId: `${epoch}:${sequence}`,
  };
}

function sanitizeErrorText(error) {
  const raw = error instanceof Error
    ? error.message
    : (error && typeof error === "object" && typeof error.message === "string"
      ? error.message
      : String(error ?? "Unknown error"));
  return formatDisplayText(raw, { fallback: "Error", maxLength: 200 });
}

function resolveTimers(options) {
  const source = options.timers && typeof options.timers === "object" ? options.timers : options;
  const setTimer = typeof source.setTimeout === "function"
    ? (fn, ms) => source.setTimeout(fn, ms)
    : (typeof globalThis !== "undefined" && typeof globalThis.setTimeout === "function"
      ? (fn, ms) => globalThis.setTimeout(fn, ms)
      : null);
  const clearTimer = typeof source.clearTimeout === "function"
    ? (id) => source.clearTimeout(id)
    : (typeof globalThis !== "undefined" && typeof globalThis.clearTimeout === "function"
      ? (id) => globalThis.clearTimeout(id)
      : null);
  return { setTimer, clearTimer };
}

function resolveEventSource(options) {
  if (typeof options.eventSourceFactory === "function") {
    return {
      supported: true,
      create: (url, meta) => options.eventSourceFactory(url, meta),
    };
  }
  let ctor;
  if (Object.prototype.hasOwnProperty.call(options, "EventSource")) {
    ctor = options.EventSource;
  } else if (Object.prototype.hasOwnProperty.call(options, "EventSourceImpl")) {
    ctor = options.EventSourceImpl;
  } else if (typeof globalThis !== "undefined") {
    ctor = globalThis.EventSource;
  }
  if (typeof ctor === "function") {
    return {
      supported: true,
      create: (url) => new ctor(url, { withCredentials: false }),
    };
  }
  return { supported: false, create: null };
}

function mergeChangedDomains(left, right) {
  const seen = new Set();
  const out = [];
  for (const item of [...(left || []), ...(right || [])]) {
    if (typeof item === "string" && ALLOWED_DOMAIN_SET.has(item) && !seen.has(item)) {
      seen.add(item);
      out.push(item);
    }
  }
  return out;
}

function mergeRefetchInfo(previous, next) {
  if (!previous) {
    return next;
  }
  return {
    ...next,
    changedDomains: mergeChangedDomains(previous.changedDomains, next.changedDomains),
    changed_domains: mergeChangedDomains(
      previous.changedDomains || previous.changed_domains,
      next.changedDomains || next.changed_domains,
    ),
    coalescedCount: (previous.coalescedCount || 1) + 1,
    reasons: Array.from(new Set([...(previous.reasons || []), ...(next.reasons || [next.reason])])),
  };
}

/**
 * Create a deterministic SSE client for one project.
 *
 * Options:
 *   - `eventSourceFactory(url, meta)` or `EventSource` constructor; pass
 *     `EventSource: null` to simulate an unsupported environment;
 *   - `fetchImpl` for the polling fallback (GET `/api/projects` only);
 *   - `timers` (`{setTimeout, clearTimeout}`) for deterministic timers;
 *   - `onRefetch(info)` callback invoked on reconnect/epoch/revision/polling
 *     changes and coalesced `state_changed` events (may be async);
 *   - `onStatusChange(info)`, `announcementQueue` (`announceConnection`) or
 *     `announce(message, options)` for status/aria-live notifications;
 *   - `retryMs`, `maxRetryMs`, `maxReconnectAttempts`, `pollIntervalMs`,
 *     `pollTimeoutMs`, `coalesceMs`.
 *
 * @param {string} projectId
 * @param {object} [options]
 */
export function createSseClient(projectId, options = {}) {
  const id = normalizeProjectId(projectId);
  const opts = options && typeof options === "object" ? options : {};
  const url = buildEventsUrl(id);
  const { setTimer, clearTimer } = resolveTimers(opts);
  const eventSourceTransport = resolveEventSource(opts);

  const maxRetryMs = clampNumber(opts.maxRetryMs, MIN_RETRY_MS, MAX_RETRY_MS, MAX_RETRY_MS);
  let retryMs = clampNumber(opts.retryMs, MIN_RETRY_MS, maxRetryMs, Math.min(DEFAULT_RETRY_MS, maxRetryMs));
  const maxReconnectAttempts = clampNumber(
    nonNegativeInteger(opts.maxReconnectAttempts, DEFAULT_MAX_RECONNECT_ATTEMPTS),
    0,
    20,
    DEFAULT_MAX_RECONNECT_ATTEMPTS,
  );
  const pollIntervalMs = clampNumber(
    opts.pollIntervalMs,
    MIN_POLL_INTERVAL_MS,
    MAX_POLL_INTERVAL_MS,
    DEFAULT_POLL_INTERVAL_MS,
  );
  const pollTimeoutMs = clampNumber(opts.pollTimeoutMs, 1, 120000, DEFAULT_POLL_TIMEOUT_MS);
  const coalesceMs = clampNumber(opts.coalesceMs, 0, 2000, DEFAULT_COALESCE_MS);
  const fetchImpl = typeof opts.fetchImpl === "function" ? opts.fetchImpl : null;
  const refetchCallback = typeof opts.onRefetch === "function"
    ? opts.onRefetch
    : (typeof opts.onStateChanged === "function" ? opts.onStateChanged : null);

  let active = false;
  let status = "disconnected";
  let eventSource = null;
  let eventSourceListeners = [];
  let reconnectTimer = null;
  let pollTimer = null;
  let coalesceTimer = null;
  let reconnectAttempt = 0;
  let pollingActive = false;
  let activeEpoch = null;
  let lastSequence = null;
  let lastEventId = null;
  let lastRevision = null;
  let streamWasDown = false;
  let pendingChange = null;
  let pendingRefetch = null;
  let refetchInFlight = null;
  let refetchCount = 0;
  let lastRefetch = null;
  let lastRefetchError = null;
  let lastPollError = null;
  let lastFactoryMeta = null;
  const statusListeners = new Set();

  function clearTimerHandle(idValue) {
    if (idValue === null || idValue === undefined) {
      return;
    }
    if (clearTimer) {
      try {
        clearTimer(idValue);
      } catch {
        // Timer cleanup must never break client teardown.
      }
    }
  }

  function clearReconnectTimer() {
    if (reconnectTimer !== null) {
      clearTimerHandle(reconnectTimer);
      reconnectTimer = null;
    }
  }

  function stopPolling() {
    if (pollTimer !== null) {
      clearTimerHandle(pollTimer);
      pollTimer = null;
    }
    pollingActive = false;
  }

  function clearCoalesceTimer() {
    if (coalesceTimer !== null) {
      clearTimerHandle(coalesceTimer);
      coalesceTimer = null;
    }
  }

  function statusPayload(reason) {
    return { ...getConnectionStatusInfo(status), reason: reason || null };
  }

  function notifyStatus(reason) {
    const info = statusPayload(reason);
    for (const listener of Array.from(statusListeners)) {
      try {
        listener({ ...info });
      } catch {
        // Status listeners are isolated from client state.
      }
    }
    if (typeof opts.onStatusChange === "function") {
      try {
        opts.onStatusChange({ ...info });
      } catch {
        // Callback failures must not break the SSE state machine.
      }
    }
    const announcementQueue = opts.announcementQueue;
    if (announcementQueue && info.state === "polling") {
      // state.mjs CONNECTION_MESSAGES has no polling key; announce the
      // distinct polling fallback message through the generic queue entry.
      try {
        if (typeof announcementQueue.announce === "function") {
          announcementQueue.announce(info.message, { kind: "connection", coalesceKey: "connection" });
        } else if (typeof announcementQueue.announceConnection === "function") {
          announcementQueue.announceConnection(info.state);
        }
      } catch {
        // Announcement failures are non-fatal.
      }
    } else if (announcementQueue && typeof announcementQueue.announceConnection === "function") {
      try {
        announcementQueue.announceConnection(info.state);
      } catch {
        // Announcement failures are non-fatal.
      }
    } else if (typeof opts.announce === "function") {
      try {
        opts.announce(info.message, { kind: "connection", coalesceKey: "connection" });
      } catch {
        // Announcement failures are non-fatal.
      }
    }
  }

  function setStatus(next, reason) {
    const normalized = normalizeSseState(next);
    if (normalized === status) {
      return false;
    }
    status = normalized;
    notifyStatus(reason);
    return true;
  }

  function cleanupEventSource() {
    const es = eventSource;
    const listeners = eventSourceListeners;
    eventSource = null;
    eventSourceListeners = [];
    for (const [target, type, handler] of listeners) {
      if (target && typeof target.removeEventListener === "function") {
        try {
          target.removeEventListener(type, handler);
        } catch {
          // Listener cleanup is best effort.
        }
      }
    }
    if (es && typeof es.close === "function") {
      try {
        es.close();
      } catch {
        // Closing an already-closed EventSource is harmless.
      }
    }
  }

  function bindEventSourceEvent(es, type, handler) {
    es.addEventListener(type, handler);
    eventSourceListeners.push([es, type, handler]);
  }

  function triggerRefetch(info) {
    const normalized = {
      projectId: id,
      project_id: id,
      ...info,
    };
    pendingRefetch = mergeRefetchInfo(pendingRefetch, normalized);
    if (refetchInFlight) {
      return refetchInFlight;
    }
    refetchInFlight = (async () => {
      while (pendingRefetch && active) {
        const next = pendingRefetch;
        pendingRefetch = null;
        refetchCount += 1;
        lastRefetch = next;
        if (refetchCallback) {
          try {
            await refetchCallback(next);
          } catch (error) {
            lastRefetchError = sanitizeErrorText(error);
          }
        }
      }
    })().finally(() => {
      refetchInFlight = null;
    });
    return refetchInFlight;
  }

  function scheduleCoalescedStateChange(payload) {
    if (!pendingChange) {
      pendingChange = {
        revision: payload.revision,
        epoch: payload.epoch,
        sequence: payload.sequence,
        changedDomains: payload.changedDomains.slice(),
        historyLength: payload.historyLength,
        timestamp: payload.timestamp,
        eventCount: 1,
      };
    } else {
      pendingChange.revision = payload.revision;
      pendingChange.epoch = payload.epoch;
      pendingChange.sequence = payload.sequence;
      pendingChange.changedDomains = mergeChangedDomains(
        pendingChange.changedDomains,
        payload.changedDomains,
      );
      pendingChange.historyLength = payload.historyLength;
      pendingChange.timestamp = payload.timestamp;
      pendingChange.eventCount += 1;
    }
    if (coalesceMs <= 0) {
      flushCoalescedStateChange();
      return;
    }
    if (coalesceTimer === null) {
      coalesceTimer = setTimer(() => {
        coalesceTimer = null;
        flushCoalescedStateChange();
      }, coalesceMs);
    }
  }

  function flushCoalescedStateChange() {
    clearCoalesceTimer();
    if (!pendingChange || !active) {
      pendingChange = null;
      return;
    }
    const change = pendingChange;
    pendingChange = null;
    void triggerRefetch({
      reason: "state_changed",
      reasons: ["state_changed"],
      revision: change.revision,
      epoch: change.epoch,
      sequence: change.sequence,
      changedDomains: change.changedDomains.slice(),
      changed_domains: change.changedDomains.slice(),
      historyLength: change.historyLength,
      history_length: change.historyLength,
      timestamp: change.timestamp,
      coalescedEvents: change.eventCount,
      lastEventId: lastEventId,
    });
  }

  function handleConnectedEvent(es, event) {
    if (!active || (es && eventSource !== es)) {
      return;
    }
    const payload = parseConnectedEvent(event, id, retryMs, maxRetryMs);
    if (!payload) {
      return;
    }
    retryMs = payload.retryMs;
    const previousEpoch = activeEpoch;
    const previousRevision = lastRevision;
    const reasons = [];
    if (streamWasDown) {
      reasons.push("reconnect");
    }
    if (previousEpoch !== null && payload.epoch !== previousEpoch) {
      reasons.push("epoch_changed");
    }
    if (previousRevision !== null && payload.revision !== previousRevision) {
      reasons.push("revision_changed");
    }
    activeEpoch = payload.epoch;
    lastSequence = payload.sequence;
    lastEventId = payload.eventId;
    lastRevision = payload.revision;
    streamWasDown = false;
    reconnectAttempt = 0;
    clearReconnectTimer();
    stopPolling();
    setStatus("connected", reasons.length > 0 ? "connected_refetch" : "connected");
    if (reasons.length > 0) {
      const primaryReason = reasons.includes("epoch_changed")
        ? "epoch_changed"
        : reasons.includes("revision_changed")
          ? "revision_changed"
          : "reconnect";
      void triggerRefetch({
        reason: primaryReason,
        reasons,
        revision: payload.revision,
        epoch: payload.epoch,
        sequence: payload.sequence,
        previousRevision,
        previousEpoch,
        lastEventId: payload.eventId,
        retryMs,
      });
    }
  }

  function handleStateChangedEvent(es, event) {
    if (!active || (es && eventSource !== es)) {
      return;
    }
    const payload = parseStateChangedEvent(event, id);
    if (!payload) {
      return;
    }
    if (activeEpoch !== null && payload.epoch !== activeEpoch) {
      // Stale epoch (e.g. delayed event from before a server restart).
      return;
    }
    if (activeEpoch === null) {
      activeEpoch = payload.epoch;
    }
    if (lastSequence !== null && payload.sequence <= lastSequence) {
      // Duplicate or out-of-order sequence within the active epoch.
      return;
    }
    lastSequence = payload.sequence;
    lastEventId = payload.eventId;
    if (lastRevision !== null && payload.revision === lastRevision) {
      // Duplicate revision suppression: sequence advanced, no refetch.
      return;
    }
    lastRevision = payload.revision;
    streamWasDown = false;
    scheduleCoalescedStateChange(payload);
  }

  function handleOpen(es) {
    if (!active || (es && eventSource !== es)) {
      return;
    }
    // The transport is open; the server's `connected` event follows with the
    // authoritative revision/epoch and performs reconnect refetch decisions.
    clearReconnectTimer();
    stopPolling();
    setStatus("connected", "open");
  }

  function handleEventSourceError(es) {
    if (!active || (es && eventSource !== es)) {
      return;
    }
    cleanupEventSource();
    streamWasDown = true;
    startPollingFallback();
    if (reconnectAttempt >= maxReconnectAttempts) {
      clearReconnectTimer();
      if (!setStatus("polling", "reconnect_exhausted")) {
        notifyStatus("reconnect_exhausted");
      }
      return;
    }
    reconnectAttempt += 1;
    setStatus("reconnecting", "error");
    const delay = computeBackoffDelay(reconnectAttempt, { retryMs, maxRetryMs });
    clearReconnectTimer();
    reconnectTimer = setTimer(() => {
      reconnectTimer = null;
      if (!active) {
        return;
      }
      openEventSource();
    }, delay);
  }

  function handleTransportUnavailable(reason) {
    cleanupEventSource();
    streamWasDown = true;
    startPollingFallback();
    clearReconnectTimer();
    if (!setStatus("polling", reason)) {
      notifyStatus(reason);
    }
  }

  function openEventSource() {
    if (!active) {
      return;
    }
    cleanupEventSource();
    const meta = Object.freeze({
      projectId: id,
      url,
      lastEventId: lastEventId || null,
      epoch: activeEpoch,
      sequence: lastSequence,
      revision: lastRevision,
    });
    lastFactoryMeta = meta;
    let es;
    try {
      es = eventSourceTransport.create(url, meta);
    } catch {
      handleTransportUnavailable("event_source_failed");
      return;
    }
    if (!es || typeof es.addEventListener !== "function") {
      if (es && typeof es.close === "function") {
        try {
          es.close();
        } catch {
          // Ignore close errors for unusable transports.
        }
      }
      handleTransportUnavailable("event_source_unavailable");
      return;
    }
    eventSource = es;
    bindEventSourceEvent(es, "open", () => handleOpen(es));
    bindEventSourceEvent(es, "error", () => handleEventSourceError(es));
    bindEventSourceEvent(es, "connected", (event) => handleConnectedEvent(es, event));
    bindEventSourceEvent(es, "state_changed", (event) => handleStateChangedEvent(es, event));
  }

  async function fetchProjectRevision() {
    const envelope = await fetchEnvelope(SSE_PROJECTS_POLL_PATH, {
      fetchImpl: fetchImpl || undefined,
      timeoutMs: pollTimeoutMs,
    });
    const data = envelope && envelope.data;
    const projects = data && Array.isArray(data.projects) ? data.projects : [];
    const entry = projects.find((item) => isPlainObject(item) && item.project_id === id);
    if (!entry) {
      return { revision: null, missing: true, degraded: true };
    }
    const revision =
      typeof entry.revision === "string" && REVISION_RE.test(entry.revision)
        ? entry.revision
        : null;
    return { revision, missing: false, degraded: entry.degraded === true };
  }

  async function pollOnce(requestOptions = {}) {
    const manual = requestOptions && requestOptions.manual === true;
    if (!active) {
      return null;
    }
    try {
      const result = await fetchProjectRevision();
      lastPollError = null;
      if (!active || (!manual && !pollingActive)) {
        return result;
      }
      if (result.revision) {
        const changed = lastRevision === null || result.revision !== lastRevision;
        if (changed) {
          const previousRevision = lastRevision;
          lastRevision = result.revision;
          void triggerRefetch({
            reason: "polling",
            reasons: [previousRevision === null ? "polling_fallback" : "revision_changed"],
            revision: result.revision,
            previousRevision,
            pollingActive: true,
          });
        }
      }
      return result;
    } catch (error) {
      lastPollError = sanitizeErrorText(error);
      return null;
    }
  }

  function scheduleNextPoll() {
    if (pollTimer !== null) {
      clearTimerHandle(pollTimer);
      pollTimer = null;
    }
    if (!active || !pollingActive) {
      return;
    }
    pollTimer = setTimer(() => {
      pollTimer = null;
      if (!active || !pollingActive) {
        return;
      }
      void pollOnce().finally(() => {
        if (active && pollingActive) {
          scheduleNextPoll();
        }
      });
    }, pollIntervalMs);
  }

  function startPollingFallback() {
    if (!active || pollingActive) {
      return;
    }
    pollingActive = true;
    scheduleNextPoll();
  }

  function start() {
    if (active) {
      return client;
    }
    active = true;
    reconnectAttempt = 0;
    lastPollError = null;
    pendingChange = null;
    pendingRefetch = null;
    if (lastRevision !== null) {
      streamWasDown = true;
    }
    if (eventSourceTransport.supported) {
      setStatus("reconnecting", "connecting");
      openEventSource();
    } else {
      startPollingFallback();
      if (!setStatus("polling", "unsupported")) {
        notifyStatus("unsupported");
      }
    }
    return client;
  }

  function stop() {
    if (!active) {
      return client;
    }
    active = false;
    clearReconnectTimer();
    stopPolling();
    clearCoalesceTimer();
    pendingChange = null;
    pendingRefetch = null;
    cleanupEventSource();
    reconnectAttempt = 0;
    setStatus("disconnected", "stopped");
    return client;
  }

  function subscribeStatus(listener) {
    if (typeof listener !== "function") {
      return () => {};
    }
    statusListeners.add(listener);
    return () => {
      statusListeners.delete(listener);
    };
  }

  function getState() {
    return {
      projectId: id,
      url,
      status,
      connectionState: status,
      connected: status === "connected",
      active,
      ariaLive: ANNOUNCEMENT_CHANNEL,
      retryMs,
      minRetryMs: MIN_RETRY_MS,
      maxRetryMs,
      reconnectAttempt,
      maxReconnectAttempts,
      backoffDelays: Array.from({ length: maxReconnectAttempts }, (_, index) =>
        computeBackoffDelay(index + 1, { retryMs, maxRetryMs }),
      ),
      pollIntervalMs,
      pollTimeoutMs,
      pollingActive,
      coalesceMs,
      lastEventId,
      epoch: activeEpoch,
      sequence: lastSequence,
      lastRevision,
      streamWasDown,
      lastFactoryMeta: lastFactoryMeta ? { ...lastFactoryMeta } : null,
      pendingStateChange: pendingChange
        ? {
          revision: pendingChange.revision,
          epoch: pendingChange.epoch,
          sequence: pendingChange.sequence,
          changedDomains: pendingChange.changedDomains.slice(),
          eventCount: pendingChange.eventCount,
        }
        : null,
      refetchCount,
      refetchInFlight: Boolean(refetchInFlight),
      lastRefetch: lastRefetch
        ? {
          ...lastRefetch,
          changedDomains: Array.isArray(lastRefetch.changedDomains)
            ? lastRefetch.changedDomains.slice()
            : [],
        }
        : null,
      lastRefetchError,
      lastPollError,
    };
  }

  const client = {
    projectId: id,
    url,
    start,
    stop,
    close: stop,
    destroy: stop,
    pollNow: () => pollOnce({ manual: true }),
    getState,
    getStatus: () => status,
    getConnectionStatusInfo: () => getConnectionStatusInfo(status),
    subscribeStatus,
  };
  return client;
}

export default {
  DEFAULT_COALESCE_MS,
  DEFAULT_MAX_RECONNECT_ATTEMPTS,
  DEFAULT_POLL_INTERVAL_MS,
  DEFAULT_POLL_TIMEOUT_MS,
  DEFAULT_RETRY_MS,
  MAX_POLL_INTERVAL_MS,
  MAX_RETRY_MS,
  MIN_POLL_INTERVAL_MS,
  MIN_RETRY_MS,
  POLLING_MESSAGE,
  SSE_PROJECTS_POLL_PATH,
  SSE_STATES,
  SseClientError,
  buildEventsUrl,
  computeBackoffDelay,
  createSseClient,
  getConnectionStatusInfo,
  normalizeSseState,
  parseEventId,
  renderSseStatusInto,
};
