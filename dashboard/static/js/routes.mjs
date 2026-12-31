/**
 * Pure hash route grammar for the dashboard shell.
 *
 * Supported routes (client-side only; the server serves `/` and `/static/**`):
 *   #/projects
 *   #/projects/<projectId>/(overview|health|model-lock|agents|delegations|activity|documents|workflow)
 *
 * Parsing, validation and serialization are pure and DOM/network-free so they
 * can be exercised from Node and the restricted browser harness. Project ids
 * follow the canonical server pattern (letters/digits/dots/underscores/hyphens,
 * starting alphanumeric, max 128 chars) and reject secret-like names. No
 * percent-encoding, whitespace, control characters, query strings, fragments or
 * traversal segments are accepted.
 */

export const PROJECTS_HASH = "#/projects";
export const ROUTE_RECOVERY_HASH = PROJECTS_HASH;
export const PROJECT_ID_MAX_LENGTH = 128;
export const PROJECT_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/;

export const PROJECT_VIEWS = Object.freeze([
  "overview",
  "health",
  "model-lock",
  "agents",
  "delegations",
  "activity",
  "documents",
  "workflow",
]);
export const VIEWS = PROJECT_VIEWS;
export const DEFAULT_VIEW = "overview";
export const PHASE2_VIEWS = Object.freeze([
  "overview",
  "health",
  "model-lock",
  "agents",
  "delegations",
  "activity",
  "documents",
]);
export const PHASE3_VIEWS = Object.freeze(["workflow"]);

export const ROUTE_VIEW_LABELS = Object.freeze({
  overview: "Overview",
  health: "Health",
  "model-lock": "Model lock",
  agents: "Agents",
  delegations: "Delegations",
  activity: "Activity",
  documents: "Documents",
  workflow: "Workflow",
});
export const VIEW_LABELS = ROUTE_VIEW_LABELS;

const SECRET_BASENAMES = new Set(["secrets.yaml", "secrets.yml", "credentials.json"]);
const SECRET_SUFFIXES = [".pem", ".key", ".p12", ".pfx", ".p8", ".jks"];
const SECRET_PREFIXES = ["id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"];
const CONTROL_RE = /[\u0000-\u001f\u007f]/;
const WHITESPACE_RE = /\s/;

export class RouteError extends Error {
  constructor(code, message) {
    super(message);
    this.name = "RouteError";
    this.code = code;
  }
}

/**
 * True for secret/env/key/runtime-token basenames that must never be used as a
 * project id even if they match the character pattern.
 *
 * @param {unknown} value
 * @returns {boolean}
 */
export function isSecretProjectName(value) {
  if (typeof value !== "string" || !value) {
    return true;
  }
  const lower = value.toLowerCase();
  if (lower === ".runtime-token" || lower === ".env" || lower.startsWith(".env.") || lower.endsWith(".env")) {
    return true;
  }
  if (lower.includes(".env.")) {
    return true;
  }
  if (lower === ".netrc" || lower === ".npmrc" || SECRET_BASENAMES.has(lower) || lower.includes("credentials.json")) {
    return true;
  }
  if (SECRET_PREFIXES.some((prefix) => lower.startsWith(prefix))) {
    return true;
  }
  if (SECRET_SUFFIXES.some((suffix) => lower.endsWith(suffix))) {
    return true;
  }
  return false;
}

/**
 * Validate a canonical project id without throwing.
 *
 * @param {unknown} value
 * @returns {boolean}
 */
export function isValidProjectId(value) {
  if (typeof value !== "string" || value.length === 0 || value.length > PROJECT_ID_MAX_LENGTH) {
    return false;
  }
  if (!PROJECT_ID_RE.test(value)) {
    return false;
  }
  if (isSecretProjectName(value)) {
    return false;
  }
  return true;
}

export function validateProjectId(value) {
  if (!isValidProjectId(value)) {
    throw new RouteError("invalid_project_id", "Project id is invalid or not allowed.");
  }
  return value;
}

export function isKnownView(view) {
  return typeof view === "string" && PROJECT_VIEWS.includes(view);
}

export function validateView(view) {
  if (!isKnownView(view)) {
    throw new RouteError("unknown_view", `Unknown project view: ${String(view)}`);
  }
  return view;
}

export function getViewLabel(view) {
  if (typeof view === "string" && Object.prototype.hasOwnProperty.call(ROUTE_VIEW_LABELS, view)) {
    return ROUTE_VIEW_LABELS[view];
  }
  return "Unknown view";
}

function normalizeRawHash(raw) {
  const text = typeof raw === "string" ? raw : "";
  if (!text) {
    return "";
  }
  if (text.startsWith("#")) {
    return text;
  }
  if (text.startsWith("/")) {
    return `#${text}`;
  }
  return `#/${text}`;
}

function invalidRoute(raw, code, message) {
  return {
    ok: false,
    kind: "unknown",
    name: "unknown",
    projectId: null,
    view: null,
    hash: normalizeRawHash(raw),
    raw: typeof raw === "string" ? raw : "",
    error: { code, message },
    recoveryHash: ROUTE_RECOVERY_HASH,
  };
}

function projectsRoute(raw) {
  return {
    ok: true,
    kind: "projects",
    name: "projects",
    projectId: null,
    view: null,
    hash: PROJECTS_HASH,
    raw: typeof raw === "string" ? raw : "",
  };
}

/**
 * Parse a location hash (or a string/object with `.hash`) into a route object.
 *
 * Invalid routes return `{ ok: false, kind: "unknown", error: { code, message },
 * recoveryHash }` instead of throwing so the shell can render an accessible
 * recovery state.
 *
 * @param {string|{hash?: string}|null|undefined} input
 * @returns {object}
 */
export function parseHashRoute(input) {
  let raw;
  if (input && typeof input === "object" && typeof input.hash === "string") {
    raw = input.hash;
  } else if (input === null || input === undefined) {
    raw = "";
  } else if (typeof input === "string") {
    raw = input;
  } else {
    return invalidRoute("", "unknown_route", "Route must be a hash string.");
  }

  if (raw === "" || raw === "#" || raw === "#/" || raw === "/") {
    return projectsRoute(raw);
  }
  if (raw.indexOf("#", 1) !== -1) {
    return invalidRoute(raw, "unknown_route", "Route must contain a single hash prefix.");
  }
  if (
    CONTROL_RE.test(raw) ||
    WHITESPACE_RE.test(raw) ||
    raw.includes("\\") ||
    raw.includes("?") ||
    raw.includes("%") ||
    raw.includes("//")
  ) {
    return invalidRoute(raw, "unknown_route", "Route contains invalid characters or duplicate slashes.");
  }

  let path = raw;
  if (path.startsWith("#")) {
    path = path.slice(1);
  }
  if (!path.startsWith("/")) {
    return invalidRoute(raw, "unknown_route", "Route must start with #/.");
  }
  const body = path.slice(1);
  if (!body) {
    return projectsRoute(raw);
  }
  if (body.endsWith("/")) {
    return invalidRoute(raw, "unknown_route", "Route must not end with a slash.");
  }
  const segments = body.split("/");
  if (segments.length === 1 && segments[0] === "projects") {
    return projectsRoute(raw);
  }
  if (segments[0] !== "projects") {
    return invalidRoute(raw, "unknown_route", `Unknown route: ${body}`);
  }
  if (segments.length === 2) {
    return invalidRoute(raw, "unknown_route", "Project route is missing a view segment.");
  }
  if (segments.length !== 3) {
    return invalidRoute(raw, "unknown_route", "Route has an unexpected number of segments.");
  }
  const projectId = segments[1];
  const view = segments[2];
  if (!isValidProjectId(projectId)) {
    return invalidRoute(raw, "invalid_project_id", "Project id is invalid or not allowed.");
  }
  if (!isKnownView(view)) {
    return invalidRoute(raw, "unknown_view", `Unknown project view: ${view}`);
  }
  return {
    ok: true,
    kind: "project",
    name: "project",
    projectId,
    view,
    hash: `#/projects/${projectId}/${view}`,
    raw,
  };
}

export function parseLocationHash(locationLike) {
  if (locationLike && typeof locationLike === "object" && typeof locationLike.hash === "string") {
    return parseHashRoute(locationLike.hash);
  }
  return parseHashRoute(locationLike);
}

/**
 * Validate a route object without throwing.
 *
 * @param {unknown} route
 * @returns {{ok: boolean, code?: string, message?: string}}
 */
export function validateRoute(route) {
  if (!route || typeof route !== "object") {
    return { ok: false, code: "invalid_route", message: "Route must be an object." };
  }
  if (route.ok === false) {
    const code = route.error && typeof route.error.code === "string" ? route.error.code : "invalid_route";
    const message = route.error && typeof route.error.message === "string"
      ? route.error.message
      : "Route is invalid.";
    return { ok: false, code, message };
  }
  if (route.kind === "projects" || route.name === "projects") {
    return { ok: true };
  }
  const hasProject = typeof route.projectId === "string" && route.projectId.length > 0;
  const hasView = typeof route.view === "string" && route.view.length > 0;
  if (!hasProject && !hasView) {
    return { ok: false, code: "invalid_route", message: "Route requires projectId and view." };
  }
  if (!hasProject || !isValidProjectId(route.projectId)) {
    return { ok: false, code: "invalid_project_id", message: "Project id is invalid or not allowed." };
  }
  if (!hasView || !isKnownView(route.view)) {
    return { ok: false, code: "unknown_view", message: "Route view is not recognized." };
  }
  return { ok: true };
}

/**
 * Serialize a valid route object to a canonical hash. Throws RouteError for
 * invalid input so callers cannot produce a malformed link.
 *
 * @param {object} route
 * @returns {string}
 */
export function serializeRoute(route) {
  if (route && typeof route === "object" && (route.kind === "projects" || route.name === "projects")) {
    return PROJECTS_HASH;
  }
  const validation = validateRoute(route);
  if (!validation.ok) {
    throw new RouteError(validation.code || "invalid_route", validation.message || "Invalid route.");
  }
  return `#/projects/${route.projectId}/${route.view}`;
}

export function projectViewHref(projectId, view = DEFAULT_VIEW) {
  validateProjectId(projectId);
  validateView(view);
  return `#/projects/${projectId}/${view}`;
}

export function getProjectViewLinks(projectId, activeView = null) {
  validateProjectId(projectId);
  return PROJECT_VIEWS.map((view) => ({
    view,
    label: getViewLabel(view),
    href: projectViewHref(projectId, view),
    isActive: view === activeView,
    isPhase3: view === "workflow",
  }));
}

export default {
  DEFAULT_VIEW,
  PHASE2_VIEWS,
  PHASE3_VIEWS,
  PROJECTS_HASH,
  PROJECT_ID_MAX_LENGTH,
  PROJECT_ID_RE,
  PROJECT_VIEWS,
  ROUTE_RECOVERY_HASH,
  ROUTE_VIEW_LABELS,
  RouteError,
  VIEWS,
  VIEW_LABELS,
  getProjectViewLinks,
  getViewLabel,
  isKnownView,
  isSecretProjectName,
  isValidProjectId,
  parseHashRoute,
  parseLocationHash,
  projectViewHref,
  serializeRoute,
  validateProjectId,
  validateRoute,
  validateView,
};
