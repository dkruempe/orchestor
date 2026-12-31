"""Central configuration, numeric limits/budgets and test seams for the dashboard.

All production entry points keep repository paths fixed to the repository root and
``dashboard/static``.  Tests inject isolated roots through :class:`DashboardConfig`;
there are intentionally no production arbitrary-path CLI flags.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping

# --------------------------------------------------------------------------- identity
DASHBOARD_VERSION = "1.0.0"
VERSION = DASHBOARD_VERSION
API_VERSION = "v1"
STATE_SCHEMA_VERSION = 1

# --------------------------------------------------------------------------- network / loopback
DEFAULT_PORT = 8787
DEFAULT_HOST = "127.0.0.1"
LOOPBACK_BIND_HOSTS = ("127.0.0.1", "::1")
LOOPBACK_HOST_NAMES = ("127.0.0.1", "localhost", "::1")
# Alias used by host-header validation: names that may appear in Host (with the active port).
LOOPBACK_HOSTS = LOOPBACK_HOST_NAMES
LOOPBACK_ONLY = True
LOCALHOST_ONLY = True

# --------------------------------------------------------------------------- paths
DEFAULT_DATA_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_STATIC_ROOT = DEFAULT_DATA_ROOT / "dashboard" / "static"
DEFAULT_STATIC_DIRNAME = "static"

# --------------------------------------------------------------------------- freshness
FRESHNESS_ACTIVE_TTL_SECONDS = 120
FRESHNESS_STALE_TTL_SECONDS = 600
FRESHNESS_THRESHOLDS = {
    "active_ttl_seconds": FRESHNESS_ACTIVE_TTL_SECONDS,
    "stale_ttl_seconds": FRESHNESS_STALE_TTL_SECONDS,
}

# --------------------------------------------------------------------------- activity
ACTIVITY_DEFAULT_LIMIT = 100
ACTIVITY_MAX_LIMIT = 500
ACTIVITY_LIMIT_BUDGET_MS = {100: 150, 500: 300}
ACTIVITY_P95_BUDGET_MS = {100: 150, 500: 300}
ACTIVITY_BODY_BUDGET_BYTES = {100: 256 * 1024, 500: 512 * 1024}
ACTIVITY_PAYLOAD_BUDGET_BYTES = ACTIVITY_BODY_BUDGET_BYTES
ACTIVITY_BODY_BUDGET_100_BYTES = 256 * 1024
ACTIVITY_BODY_BUDGET_500_BYTES = 512 * 1024
ACTIVITY_P95_BUDGET_100_MS = 150
ACTIVITY_P95_BUDGET_500_MS = 300

# --------------------------------------------------------------------------- document / payload caps
DOCUMENT_SIZE_CAP_BYTES = 1024 * 1024
MAX_DOCUMENT_BYTES = DOCUMENT_SIZE_CAP_BYTES
DOCUMENT_SIZE_CAP = DOCUMENT_SIZE_CAP_BYTES
MAX_STATE_FILE_BYTES = 64 * 1024 * 1024
MAX_CONFIG_FILE_BYTES = 2 * 1024 * 1024
WORKFLOW_MAX_PAYLOAD_BYTES = 1024 * 1024
TASK_DETAIL_MAX_PAYLOAD_BYTES = 128 * 1024
DETAIL_MAX_PAYLOAD_BYTES = TASK_DETAIL_MAX_PAYLOAD_BYTES

# --------------------------------------------------------------------------- latency / interaction budgets (ms)
PROJECTS_P95_BUDGET_MS = 250
PROJECT_DETAIL_P95_BUDGET_MS = 300
WORKFLOW_P95_BUDGET_MS = 500
LAYOUT_300_NODES_BUDGET_MS = 150
INITIAL_RENDER_300_NODES_BUDGET_MS = 3000
SSE_CHANGE_PROPAGATION_BUDGET_MS = 2000
FILTER_TRANSFORM_BUDGET_MS = 50
FILTER_UI_UPDATE_BUDGET_MS = 100

# --------------------------------------------------------------------------- SSE
SSE_POLL_INTERVAL_SECONDS = 1.0
SSE_HEARTBEAT_SECONDS = 15.0
SSE_RETRY_MS = 2000
SSE_MAX_CONNECTIONS_PER_PROJECT = 32
SSE_CONNECTION_CAP = SSE_MAX_CONNECTIONS_PER_PROJECT
SSE_WRITE_TIMEOUT_SECONDS = 5.0

# --------------------------------------------------------------------------- HTTP hardening
HTTP_MAX_WORKERS = 64
HTTP_CONNECTION_CAP = 64
HTTP_SOCKET_READ_TIMEOUT_SECONDS = 5.0
HTTP_SOCKET_WRITE_TIMEOUT_SECONDS = 5.0
HTTP_MAX_REQUEST_LINE_BYTES = 8192
HTTP_MAX_HEADER_BYTES = 16384
HTTP_MAX_HEADERS = 100
HTTP_MAX_BODY_BYTES = 64 * 1024
HTTP_MAX_PATH_LENGTH = 2048
HTTP_MAX_QUERY_LENGTH = 2048
HTTP_MAX_QUERY_PARAMS = 32

# --------------------------------------------------------------------------- read-only engine adapter
ORCHCTL_COMBINED_DEADLINE_SECONDS = 3.0
ORCHCTL_TIMEOUT_SECONDS = ORCHCTL_COMBINED_DEADLINE_SECONDS
ORCHCTL_SEMAPHORE_MAX = 2
ORCHCTL_MAX_CONCURRENCY = ORCHCTL_SEMAPHORE_MAX
ORCHCTL_DEBOUNCE_SECONDS = 5.0
ORCHCTL_CACHE_TTL_SECONDS = 10.0
ORCHCTL_CACHE_MAX_ENTRIES = 128
ORCHCTL_MAX_OUTPUT_BYTES = 256 * 1024
ORCHCTL_READONLY_SUBCOMMANDS = ("validate", "recover", "status")

# --------------------------------------------------------------------------- security headers
API_NO_STORE_CACHE_CONTROL = "no-store"
API_NO_STORE_HEADERS = {"Cache-Control": API_NO_STORE_CACHE_CONTROL}
STATIC_CACHE_CONTROL = "public, max-age=60"
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "font-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)
CSP_HEADER = CONTENT_SECURITY_POLICY
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Resource-Policy": "same-origin",
    "X-Permitted-Cross-Domain-Policies": "none",
}
SECURITY_HEADER_STRINGS = SECURITY_HEADERS

# --------------------------------------------------------------------------- phases / routes
PHASE2 = "phase2"
PHASE3 = "phase3"
PHASE_TAGS = (PHASE2, PHASE3)
ROUTE_PHASES = PHASE_TAGS
ALLOWED_HTTP_METHODS = ("GET", "HEAD")
MUTATING_HTTP_METHODS = ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT")

PHASE2_ROUTE_PATTERNS = (
    "/",
    "/static/{assetPath}",
    "/api/health",
    "/api/projects",
    "/api/projects/{projectId}",
    "/api/projects/{projectId}/health",
    "/api/projects/{projectId}/model-lock",
    "/api/projects/{projectId}/agents",
    "/api/projects/{projectId}/delegations",
    "/api/projects/{projectId}/activity",
    "/api/projects/{projectId}/documents",
    "/api/projects/{projectId}/documents/{docId}",
    "/api/projects/{projectId}/events",
)
PHASE3_ROUTE_PATTERNS = (
    "/api/projects/{projectId}/workflow",
    "/api/projects/{projectId}/tasks/{taskId}",
    "/api/projects/{projectId}/reviews",
)
ROUTE_ALLOWLISTS: Mapping[str, tuple[str, ...]] = {
    PHASE2: PHASE2_ROUTE_PATTERNS,
    PHASE3: PHASE3_ROUTE_PATTERNS,
}

# --------------------------------------------------------------------------- allowlists / redaction keys
FIXED_PROJECT_DOCUMENTS = (
    "IDEA.md",
    "REQUIREMENTS.md",
    "ASSUMPTIONS.md",
    "ARCHITECTURE.md",
    "PLAN.md",
    "WAVES.md",
    "EXECUTION_DAG.md",
    "STATE.md",
    "RECOVERY.md",
    "DECISIONS.md",
    "REVIEWS/index.md",
    "FINAL_ACCEPTANCE.md",
)
PROJECT_DOCUMENT_ALLOWLIST = FIXED_PROJECT_DOCUMENTS
QUALITY_DOCUMENT_PREFIX = "QUALITY/"
TASKS_DOCUMENT_PREFIX = "TASKS/"

SESSION_IDENTITY_KEYS = frozenset(
    {
        "session",
        "session_id",
        "source_session",
        "source_session_id",
        "parent_session",
        "parent_session_id",
        "child_session",
        "child_session_id",
        "orchestrator_sessions",
        "session_ref",
    }
)
SESSION_LIST_KEYS = frozenset({"orchestrator_sessions"})
TOKEN_HASH_FIELDS = frozenset({"plugin_token_sha256", "token_sha256", "runtime_token_sha256"})
SENSITIVE_FIELD_KEYS = frozenset(
    set(SESSION_IDENTITY_KEYS) | set(TOKEN_HASH_FIELDS) | {"plugin_token", "runtime_token", "token"}
)

ACTIVITY_QUERY_PARAMS = ("limit", "before", "type")
REVIEW_QUERY_PARAMS = ("phase", "wave", "dimension", "reviewer", "verdict")
DOCUMENT_QUERY_PARAMS: tuple[str, ...] = ()
ALLOWED_QUERY_PARAMS: Mapping[str, tuple[str, ...]] = {
    "activity": ACTIVITY_QUERY_PARAMS,
    "reviews": REVIEW_QUERY_PARAMS,
    "documents": DOCUMENT_QUERY_PARAMS,
}

PROJECT_DETAIL_FIELDS = (
    "project_id",
    "idea",
    "stage",
    "profile",
    "plan_version",
    "approved_plan_version",
    "current_wave",
    "created_at",
    "updated_at",
    "accepted_at",
    "tasks",
    "waves",
    "metrics",
    "blockers",
    "approvals",
    "decisions",
    "failures",
    "open_blocking_findings",
    "model_lock",
    "next_actions",
)
ACTIVITY_EVENT_FIELDS = ("at", "event", "details", "cursor", "ordinal")
REVIEW_FIELDS = (
    "id",
    "phase",
    "reviewer",
    "dimension",
    "verdict",
    "summary",
    "file",
    "created_at",
    "findings",
    "plan_version",
    "wave",
    "wave_generation",
    "round",
)
FINDING_FIELDS = (
    "id",
    "review_id",
    "severity",
    "category",
    "description",
    "evidence",
    "component",
    "fix",
    "acceptance",
    "status",
    "resolution",
    "resolved_at",
)
TASK_DETAIL_FIELDS = (
    "id",
    "title",
    "objective",
    "description",
    "expected_output",
    "inputs",
    "acceptance_criteria",
    "covers",
    "owned_paths",
    "depends_on",
    "dependents",
    "wave",
    "agent_profile",
    "agent",
    "assignment_override",
    "model",
    "model_lock_version",
    "model_verification",
    "complexity",
    "risk",
    "testing_required",
    "review_required",
    "status",
    "freshness",
    "attempts",
    "started_at",
    "completed_at",
    "files_changed",
    "deliverables",
    "tests",
    "failure",
    "summary",
    "notes",
)

STATIC_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def is_loopback_bind_host(host: str) -> bool:
    """True only for loopback bind addresses (localhost is not a bind address)."""
    return host in LOOPBACK_BIND_HOSTS


def is_loopback_host_name(host: str) -> bool:
    """True for Host header hostnames accepted for a loopback-bound server."""
    return host in LOOPBACK_HOST_NAMES


@dataclass(frozen=True)
class DashboardConfig:
    """Injectable test seam for roots, clock and loopback listener settings."""

    data_root: Path = DEFAULT_DATA_ROOT
    static_root: Path = DEFAULT_STATIC_ROOT
    clock: Callable[[], datetime] = utc_now
    port: int = DEFAULT_PORT
    host: str = DEFAULT_HOST

    def __post_init__(self) -> None:
        if isinstance(self.port, bool) or not isinstance(self.port, int) or not 0 <= self.port <= 65535:
            raise ValueError("port must be an integer between 0 and 65535")
        if self.host not in LOOPBACK_BIND_HOSTS:
            raise ValueError("host must be a loopback bind address")
        if not callable(self.clock):
            raise TypeError("clock must be callable")
        object.__setattr__(self, "data_root", Path(self.data_root))
        object.__setattr__(self, "static_root", Path(self.static_root))
