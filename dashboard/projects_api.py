"""Read-only project listing and project detail read models (Phase 2).

Contract: ``docs/dashboard-api.md`` sections 6.2 and 6.3.

Design constraints
------------------
* ``/api/projects`` derives lightweight indicators exclusively from canonical
  ``state.json`` snapshots loaded through :mod:`dashboard.store`.  It never
  creates an adapter and never spawns ``orchctl``; the result is explicitly
  labeled ``readiness.lightweight == true`` and ``source == "state.json-only"``
  with ``lightweight_note`` present.
* Project detail derives canonical structured fields/rollups from the state
  snapshot and project/root config, while ``model_lock`` summary and
  ``next_actions`` strictly come from the canonical read-only adapter
  ``status`` output (no duplicated model-consistency logic and no fabricated
  summary on engine/lock failure).
* Detail, health and model-lock use :func:`compose_consistent_snapshot`: every
  adapter result must carry the loaded snapshot's state revision and a single
  consistent metadata-only input fingerprint.  On a mismatch the snapshot and
  adapter calls are reloaded and retried at most ``MAX_COMPOSITION_ATTEMPTS - 1``
  times; if still inconsistent, a sanitized structured transient 503 is raised
  without emitting state/engine fields from different observations.
* Project ids are validated through :mod:`dashboard.paths`.  Unknown,
  path-like and symlinked project ids return a sanitized ``404
  project_not_found`` error without revealing filesystem paths; secret path
  names are rejected with ``400 secret_path_rejected``; corrupt/unreadable
  state or config returns the structured ``503`` store error code.
* Every dynamic payload is recursively redacted at the boundary with
  :func:`dashboard.redaction.redact` / :func:`redact_text`; full session ids,
  token paths/hashes/values and absolute server paths never leave this module.
  No files are written and no direct file, secret or token access happens here
  (all reads go through ``store``/``paths``).

Public API
----------
``build_projects_list(config_or_root) -> dict``
    ``data`` object for ``GET /api/projects`` (section 6.2).
``build_projects_response(config_or_root) -> dict``
    Full success envelope for ``GET /api/projects`` (top-level revision null).
``build_project_detail(config_or_root, project_id, *, adapter=None, clock=None) -> dict``
    ``data`` object for ``GET /api/projects/{projectId}`` (section 6.3).
``build_project_detail_response(config_or_root, project_id, *, adapter=None, clock=None) -> dict``
    Full success envelope (revision = canonical state revision).
"""
from __future__ import annotations

import re
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from . import errors, freshness, gates, paths, redaction, store
from .config import DashboardConfig, PROJECT_DETAIL_FIELDS, utc_now
from .errors import DashboardError, sanitize_error_text, status_for_error
from .orchctl_adapter import (
    AdapterResult,
    OrchctlAdapter,
    compute_input_fingerprint,
)

# --------------------------------------------------------------------------- contract strings / constants

LIGHTWEIGHT_NOTE = (
    "Overview indicators are derived from canonical state without spawning orchctl validate; "
    "use /api/projects/{projectId}/health for authoritative validation output."
)
EMPTY_PROJECTS_MESSAGE = "No orchestration projects found under .autonomous/projects."
READINESS_SOURCE = "state.json-only"
TITLE_MAX_CHARS = 120
IDEA_SUMMARY_MAX_CHARS = 200
FAILURE_ITEMS_CAP = 20

# Initial composition plus at most one bounded retry when the adapter results
# do not agree with the loaded snapshot revision/input fingerprint.
MAX_COMPOSITION_ATTEMPTS = 2
COMPOSITION_TRANSIENT_CODE = "engine_degraded"
COMPOSITION_TRANSIENT_REASON = "state_or_input_changed"
COMPOSITION_TRANSIENT_MESSAGE = "state changed during read composition"

TASK_STATUS_KEYS = ("PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED")
WAVE_STATUS_KEYS = ("PENDING", "IN_PROGRESS", "ACCEPTED")
COUNTS_KEYS = (
    "tasks",
    "tasks_pending",
    "tasks_in_progress",
    "tasks_completed",
    "tasks_failed",
    "tasks_blocked",
    "waves",
    "waves_pending",
    "waves_in_progress",
    "waves_accepted",
    "reviews",
    "findings",
)
ATTENTION_STAGES = frozenset({"PLAN_REVIEW", "FINAL_REVIEW", "REMEDIATION"})
BLOCKER_FIELDS = (
    "id",
    "type",
    "description",
    "status",
    "created_at",
    "resolution",
    "resolved_at",
)
APPROVAL_FIELDS = (
    "id",
    "action",
    "details",
    "status",
    "requested_at",
    "granted_by",
    "new_model",
    "decided_at",
)
DECISION_FIELDS = ("id", "title", "status", "file")
FAILURE_FIELDS = ("id", "task_id", "type", "reason", "attempt", "at")
FINDING_FIELDS = ("id", "review_id", "severity", "status", "component", "description")
MODEL_LOCK_SUMMARY_FIELDS = (
    "model_id",
    "provider_id",
    "model",
    "variant",
    "version",
    "source",
    "created_at",
    "plugin_sha256",
    "runtime_enforcement",
    "migration_count",
    "consistency_overall",
    "consistency_pass",
    "runtime_coverage",
    "open_violations",
)
_LOCK_INTEGRITY_REQUIRED = (
    "model_id",
    "provider_id",
    "model",
    "variant",
    "version",
    "created_at",
    "source",
    "plugin_sha256",
    "migrations",
    "delegation_checks",
    "runtime_observations",
    "violations",
)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PATH_SEPARATORS = ("/", "\\", "%", "\x00")

# Process-local observational adapter reuse keyed by (data_root, clock identity).
# This mirrors the in-memory adapter cache semantics: when callers do not inject
# a shared adapter, repeated read requests for the same root/clock reuse the
# bounded adapter cache instead of spawning per request.  No persistent state.
_DEFAULT_ADAPTERS: dict[tuple[str, int], OrchctlAdapter] = {}
_DEFAULT_ADAPTERS_LOCK = threading.RLock()


# --------------------------------------------------------------------------- context / errors


def resolve_context(
    config_or_root: DashboardConfig | str | Path,
    clock: Callable[[], Any] | None = None,
) -> tuple[Path, Callable[[], Any]]:
    """Resolve the data root and injectable clock for a read model call."""
    if isinstance(config_or_root, DashboardConfig):
        data_root = paths.resolve_root(config_or_root.data_root)
        effective_clock = clock if clock is not None else config_or_root.clock
    else:
        data_root = paths.resolve_root(config_or_root)
        effective_clock = clock if clock is not None else utc_now
    return data_root, effective_clock


def clear_default_adapters() -> None:
    """Drop module-local default adapter instances (in-memory only)."""
    with _DEFAULT_ADAPTERS_LOCK:
        _DEFAULT_ADAPTERS.clear()


def make_adapter(
    config_or_root: DashboardConfig | str | Path,
    clock: Callable[[], Any] | None = None,
    *,
    adapter: OrchctlAdapter | None = None,
) -> OrchctlAdapter:
    """Return the injected adapter or a shared per-(root, clock) adapter."""
    if adapter is not None:
        return adapter
    data_root, clock_fn = resolve_context(config_or_root, clock)
    key = (str(data_root), id(clock_fn))
    with _DEFAULT_ADAPTERS_LOCK:
        existing = _DEFAULT_ADAPTERS.get(key)
        if existing is not None:
            return existing
        if isinstance(config_or_root, DashboardConfig):
            if clock is not None:
                created = OrchctlAdapter(config_or_root, clock=clock_fn)
            else:
                created = OrchctlAdapter(config_or_root)
        else:
            created = OrchctlAdapter(str(data_root), clock=clock_fn)
        _DEFAULT_ADAPTERS[key] = created
        return created


def _is_path_like_project_id(value: Any) -> bool:
    if not isinstance(value, str) or not value:
        return False
    if value in (".", ".."):
        return True
    if any(separator in value for separator in _PATH_SEPARATORS):
        return True
    if value.startswith("/"):
        return True
    if len(value) >= 2 and value[1] == ":" and value[0].isalpha():
        return True
    return False


def _raise_project_id_failure(
    exc: paths.PathValidationError,
    project_id: Any,
    data_root: Path,
) -> None:
    code = getattr(exc, "code", "invalid_project_id")
    if code == "secret_path_rejected" or (
        isinstance(project_id, str) and paths.is_secret_path(project_id)
    ):
        raise DashboardError(
            "secret_path_rejected",
            "secret, env or token paths are not allowed",
            status=400,
            data_root=data_root,
        ) from None
    if _is_path_like_project_id(project_id):
        raise DashboardError(
            "project_not_found",
            "project not found",
            status=404,
            data_root=data_root,
        ) from None
    if code == "invalid_project_id":
        raise DashboardError(
            "invalid_project_id",
            "invalid project id",
            status=400,
            data_root=data_root,
        ) from None
    raise DashboardError(
        code,
        sanitize_error_text(getattr(exc, "message", "invalid project id"), data_root=data_root),
        status=status_for_error(code),
        data_root=data_root,
    ) from None


def _raise_store_failure(exc: Exception, data_root: Path) -> None:
    code = getattr(exc, "code", "corrupt_state") or "corrupt_state"
    message = getattr(exc, "message", None) or code.replace("_", " ")
    if code in ("project_not_found", "not_found", "symlink_rejected"):
        raise DashboardError(
            "project_not_found",
            "project not found",
            status=404,
            data_root=data_root,
        ) from None
    if code == "secret_path_rejected":
        raise DashboardError(
            "secret_path_rejected",
            "secret, env or token paths are not allowed",
            status=400,
            data_root=data_root,
        ) from None
    raise DashboardError(
        code,
        sanitize_error_text(message, data_root=data_root),
        status=status_for_error(code),
        data_root=data_root,
    ) from None


def load_project_snapshot(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    data_root: Path | str | None = None,
) -> store.Snapshot:
    """Validate a project id and load its canonical snapshot read-only.

    Unknown, path-like and symlinked projects map to ``404 project_not_found``
    without filesystem path disclosure; corrupt/unreadable state/config keep
    their structured ``503`` codes.
    """
    if data_root is not None:
        root = paths.resolve_root(data_root)
    else:
        root, _clock = resolve_context(config_or_root)
    try:
        paths.validate_project_id(project_id)
    except paths.PathValidationError as exc:
        _raise_project_id_failure(exc, project_id, root)
    try:
        return store.load_snapshot(config_or_root, project_id)
    except DashboardError as exc:
        _raise_store_failure(exc, root)
    except paths.PathValidationError as exc:
        _raise_store_failure(exc, root)
    raise AssertionError("unreachable")  # pragma: no cover


def raise_adapter_failure(
    result: AdapterResult,
    *,
    data_root: Path | str,
    revision: str | None = None,
) -> None:
    """Raise a sanitized structured DashboardError for an adapter failure."""
    code = result.error_code or "engine_degraded"
    message = result.error_message or code.replace("_", " ")
    details = dict(result.details) if isinstance(result.details, Mapping) else None
    status = result.status_code if isinstance(result.status_code, int) and result.status_code >= 400 else status_for_error(code)
    raise DashboardError(
        code,
        message,
        status=status,
        details=details,
        revision=revision,
        data_root=data_root,
    )


# --------------------------------------------------------------------------- single-revision composition


class CompositionMismatch(Exception):
    """Internal signal that adapter output disagreed with the loaded snapshot."""


class CompositionGuard:
    """Pin every adapter result in one composition to one snapshot observation.

    The canonical snapshot supplies the state revision; the metadata-only input
    fingerprint is captured with the same sanctioned adapter helper (lstat/
    no-follow metadata; never token/secret contents).  Each accepted result must
    carry the snapshot revision and the same non-empty fingerprint, so state and
    engine fields in one response always describe one consistent observation.
    """

    def __init__(
        self,
        snapshot: store.Snapshot,
        snapshot_fingerprint: str | None,
    ) -> None:
        self._expected_revision = snapshot.revision
        self._expected_fingerprint = snapshot_fingerprint

    def check(self, result: AdapterResult) -> AdapterResult:
        meta = getattr(result, "meta", None)
        if not isinstance(meta, Mapping):
            raise CompositionMismatch()
        revision = meta.get("revision")
        fingerprint = meta.get("fingerprint")
        if (
            not isinstance(revision, str)
            or not revision
            or revision != self._expected_revision
        ):
            raise CompositionMismatch()
        if not isinstance(fingerprint, str) or not fingerprint:
            raise CompositionMismatch()
        if self._expected_fingerprint is None:
            self._expected_fingerprint = fingerprint
        elif fingerprint != self._expected_fingerprint:
            raise CompositionMismatch()
        return result


def _snapshot_input_fingerprint(
    data_root: Path | str,
    project_id: str,
) -> str | None:
    """Return the metadata-only engine input fingerprint, or None if unavailable.

    Uses only the sanctioned adapter fingerprint helper.  Invalid/symlinked
    inputs raise in the adapter itself with a structured error; returning None
    here lets that path report its own sanitized failure while the guard still
    requires all adapter results to share one non-empty fingerprint.
    """
    try:
        return compute_input_fingerprint(data_root, project_id)
    except paths.PathValidationError:
        return None
    except OSError:
        return None


def _raise_composition_transient(data_root: Path | str) -> None:
    raise DashboardError(
        COMPOSITION_TRANSIENT_CODE,
        COMPOSITION_TRANSIENT_MESSAGE,
        status=503,
        details={"reason": COMPOSITION_TRANSIENT_REASON},
        revision=None,
        data_root=data_root,
    )


def compose_consistent_snapshot(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    data_root: Path | str,
    clock_fn: Callable[[], Any],
    adapter: OrchctlAdapter | None,
    invoke: Callable[
        [store.Snapshot, OrchctlAdapter, CompositionGuard],
        list[AdapterResult],
    ],
    build: Callable[[store.Snapshot, list[AdapterResult]], dict[str, Any]],
) -> tuple[dict[str, Any], str]:
    """Compose a read model from one snapshot revision and matching adapter output.

    Loads a fresh snapshot and metadata-only input fingerprint, then runs
    ``invoke`` with a :class:`CompositionGuard`.  ``invoke`` must call
    ``guard.check(result)`` immediately after every successful adapter call and
    keep existing adapter failure handling (raising structured errors for
    ``not result.ok``).  On a revision/fingerprint mismatch the attempt is
    abandoned and the whole composition is reloaded and retried at most
    ``MAX_COMPOSITION_ATTEMPTS - 1`` times.  If agreement cannot be reached, a
    sanitized structured transient 503 is raised with no partial/mixed fields.
    """
    for _attempt in range(MAX_COMPOSITION_ATTEMPTS):
        snapshot = load_project_snapshot(
            config_or_root, project_id, data_root=data_root
        )
        snapshot_fingerprint = _snapshot_input_fingerprint(
            data_root, snapshot.project_id
        )
        adapter_obj = make_adapter(config_or_root, clock_fn, adapter=adapter)
        guard = CompositionGuard(snapshot, snapshot_fingerprint)
        try:
            results = invoke(snapshot, adapter_obj, guard)
        except CompositionMismatch:
            continue
        return build(snapshot, results), snapshot.revision
    _raise_composition_transient(data_root)
    raise AssertionError("unreachable")  # pragma: no cover


# --------------------------------------------------------------------------- small projections


def _normalize_iso(value: Any) -> Any:
    if value is None:
        return None
    if not isinstance(value, str):
        return None
    if not value:
        return value
    parsed = freshness.parse_utc_timestamp(value)
    if parsed is None:
        return value
    return parsed.isoformat()


def _records(state: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    values = state.get(key)
    if isinstance(values, list):
        return [item for item in values if isinstance(item, Mapping)]
    if isinstance(values, Mapping):
        return [item for item in values.values() if isinstance(item, Mapping)]
    return []


def _projections(
    members: list[Mapping[str, Any]],
    fields: tuple[str, ...],
    *,
    data_root: Path | str,
    timestamp_fields: frozenset[str] = frozenset(),
) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for member in members:
        raw: dict[str, Any] = {}
        for field in fields:
            value = member.get(field)
            if field in timestamp_fields:
                value = _normalize_iso(value)
            raw[field] = value
        redacted = redaction.redact(raw, data_root=data_root)
        if not isinstance(redacted, Mapping):
            redacted = {}
        projected.append({field: redacted.get(field) for field in fields})
    return projected


def project_blockers(snapshot: store.Snapshot, data_root: Path | str) -> list[dict[str, Any]]:
    """Redacted canonical blockers sorted by ``id`` ascending."""
    items = _projections(
        _records(snapshot.state, "blockers"),
        BLOCKER_FIELDS,
        data_root=data_root,
        timestamp_fields=frozenset({"created_at", "resolved_at"}),
    )
    return sorted(items, key=lambda item: str(item.get("id") or ""))


def project_approvals(snapshot: store.Snapshot, data_root: Path | str) -> list[dict[str, Any]]:
    """Redacted canonical approvals sorted by ``id`` ascending."""
    items = _projections(
        _records(snapshot.state, "approvals"),
        APPROVAL_FIELDS,
        data_root=data_root,
        timestamp_fields=frozenset({"requested_at", "decided_at"}),
    )
    return sorted(items, key=lambda item: str(item.get("id") or ""))


def project_decisions(snapshot: store.Snapshot, data_root: Path | str) -> list[dict[str, Any]]:
    """Redacted canonical decisions sorted by ``id`` ascending."""
    items = _projections(
        _records(snapshot.state, "decisions"),
        DECISION_FIELDS,
        data_root=data_root,
    )
    return sorted(items, key=lambda item: str(item.get("id") or ""))


def project_failures(snapshot: store.Snapshot, data_root: Path | str) -> dict[str, Any]:
    """Failures summary: total count plus newest-first capped redacted items."""
    records = _records(snapshot.state, "failures")
    items = _projections(
        records,
        FAILURE_FIELDS,
        data_root=data_root,
        timestamp_fields=frozenset({"at"}),
    )
    items.sort(
        key=lambda item: (str(item.get("at") or ""), str(item.get("id") or "")),
        reverse=True,
    )
    return {"count": len(records), "items": items[:FAILURE_ITEMS_CAP]}


def project_open_blocking_findings(
    snapshot: store.Snapshot, data_root: Path | str
) -> list[dict[str, Any]]:
    """Global OPEN blocking findings (canonical gate helper) sorted/redacted."""
    raw = gates.effective_open_blocking_findings(
        snapshot.state,
        snapshot.config,
        scope=gates.SCOPE_PLANNING,
    )
    items = _projections(
        [item for item in raw if isinstance(item, Mapping)],
        FINDING_FIELDS,
        data_root=data_root,
    )
    return sorted(items, key=lambda item: str(item.get("id") or ""))


# --------------------------------------------------------------------------- state helpers


def _model_lock_of(state: Mapping[str, Any]) -> Mapping[str, Any] | None:
    project = state.get("project")
    if isinstance(project, Mapping):
        lock = project.get("model_lock")
        if isinstance(lock, Mapping):
            return lock
    return None


def _lock_section(state: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    project = state.get("project")
    lock = project.get("model_lock") if isinstance(project, Mapping) else None
    values = lock.get(key) if isinstance(lock, Mapping) else None
    if not isinstance(values, list):
        values = state.get(key)
    if not isinstance(values, list):
        return []
    return [item for item in values if isinstance(item, Mapping)]


def _open_violation_count(state: Mapping[str, Any]) -> int:
    return sum(
        1
        for violation in _lock_section(state, "violations")
        if violation.get("status") == "OPEN"
    )


def _lock_integrity_consistent(lock: Mapping[str, Any]) -> bool:
    if any(key not in lock for key in _LOCK_INTEGRITY_REQUIRED):
        return False
    raw_model_id = lock.get("model_id")
    if not isinstance(raw_model_id, str) or "/" not in raw_model_id:
        return False
    base, _, variant = raw_model_id.partition("#")
    provider, _, model_name = base.partition("/")
    if not provider or not model_name:
        return False
    if provider != lock.get("provider_id") or model_name != lock.get("model"):
        return False
    if (variant or "default") != lock.get("variant"):
        return False
    version = lock.get("version")
    migrations = lock.get("migrations")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        return False
    if not isinstance(migrations, list) or version != 1 + len(migrations):
        return False
    for key in ("delegation_checks", "runtime_observations", "violations"):
        if not isinstance(lock.get(key), list):
            return False
    plugin_sha = lock.get("plugin_sha256")
    if not isinstance(plugin_sha, str) or _HEX64_RE.fullmatch(plugin_sha) is None:
        return False
    return True


def _lightweight_consistency(state: Mapping[str, Any], lock: Mapping[str, Any] | None) -> str:
    if not isinstance(lock, Mapping):
        return "UNKNOWN"
    if _open_violation_count(state) > 0:
        return "MISMATCH"
    if not _lock_integrity_consistent(lock):
        return "CONFIGURATION_INCONSISTENT"
    return "CONFIGURATION_VERIFIED"


def _freshness_counts(snapshot: store.Snapshot, clock_fn: Callable[[], Any]) -> dict[str, int]:
    summary = freshness.summarize_freshness(snapshot, now=clock_fn)
    raw_counts = summary.get("counts") if isinstance(summary, Mapping) else {}
    if not isinstance(raw_counts, Mapping):
        raw_counts = {}
    return {name: int(raw_counts.get(name, 0) or 0) for name in freshness.FRESHNESS_STATES}


def _zero_counts() -> dict[str, int]:
    return {key: 0 for key in COUNTS_KEYS}


def _zero_freshness_counts() -> dict[str, int]:
    return {name: 0 for name in freshness.FRESHNESS_STATES}


def _readiness_health(
    *,
    degraded: bool,
    stage: Any,
    open_blockers: int,
    pending_approvals: int,
    open_blocking_findings: int,
    open_model_violations: int,
    consistency_overall: str,
    has_lock: bool,
) -> str:
    if degraded:
        return "DEGRADED"
    if (
        open_blockers > 0
        or open_model_violations > 0
        or consistency_overall == "MISMATCH"
        or stage == "BLOCKED"
    ):
        return "BLOCKED"
    if not has_lock:
        return "UNKNOWN"
    if (
        pending_approvals > 0
        or open_blocking_findings > 0
        or (isinstance(stage, str) and stage in ATTENTION_STAGES)
    ):
        return "ATTENTION"
    return "OK"


def _bounded_idea_fields(state: Mapping[str, Any], data_root: Path | str) -> tuple[str | None, str | None]:
    raw = state.get("idea")
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    redacted = redaction.redact_text(raw, data_root=data_root)
    lines = redacted.splitlines()
    first_line = lines[0].strip() if lines else ""
    title = first_line[:TITLE_MAX_CHARS] if first_line else None
    collapsed = " ".join(redacted.split())
    summary = collapsed[:IDEA_SUMMARY_MAX_CHARS] if collapsed else None
    return title, summary


# --------------------------------------------------------------------------- project summaries


def _counts_for_snapshot(snapshot: store.Snapshot) -> dict[str, int]:
    counts = _zero_counts()
    tasks = snapshot.tasks if isinstance(snapshot.tasks, Mapping) else {}
    waves = snapshot.waves if isinstance(snapshot.waves, Mapping) else {}
    counts["tasks"] = len(tasks)
    for task in tasks.values():
        status = task.get("status") if isinstance(task, Mapping) else None
        if status == "PENDING":
            counts["tasks_pending"] += 1
        elif status == "IN_PROGRESS":
            counts["tasks_in_progress"] += 1
        elif status == "COMPLETED":
            counts["tasks_completed"] += 1
        elif status == "FAILED":
            counts["tasks_failed"] += 1
        elif status == "BLOCKED":
            counts["tasks_blocked"] += 1
    counts["waves"] = len(waves)
    for wave in waves.values():
        status = wave.get("status") if isinstance(wave, Mapping) else None
        if status == "PENDING":
            counts["waves_pending"] += 1
        elif status == "IN_PROGRESS":
            counts["waves_in_progress"] += 1
        elif status == "ACCEPTED":
            counts["waves_accepted"] += 1
    counts["reviews"] = len(snapshot.reviews)
    counts["findings"] = len(snapshot.findings)
    return counts


def _degraded_entry(
    entry: store.ProjectEntry,
    data_root: Path | str,
) -> dict[str, Any]:
    error_code = entry.error_code or "degraded"
    error_message = sanitize_error_text(
        entry.error_message or error_code.replace("_", " "),
        data_root=data_root,
    )
    raw = {
        "project_id": entry.project_id,
        "degraded": True,
        "error_code": error_code,
        "error_message": error_message,
        "revision": None,
        "title": None,
        "idea_summary": None,
        "stage": None,
        "profile": None,
        "plan_version": None,
        "approved_plan_version": None,
        "current_wave": None,
        "created_at": None,
        "updated_at": None,
        "task_count": 0,
        "wave_count": 0,
        "counts": _zero_counts(),
        "readiness": {
            "lightweight": True,
            "source": READINESS_SOURCE,
            "health": "DEGRADED",
            "open_blockers": 0,
            "pending_approvals": 0,
            "open_blocking_findings": 0,
            "open_model_violations": 0,
            "model_consistency_overall": "UNKNOWN",
            "freshness_counts": _zero_freshness_counts(),
        },
        "model_lock": {
            "model_id": None,
            "version": None,
            "runtime_enforcement": None,
        },
    }
    redacted = redaction.redact(raw, data_root=data_root)
    return redacted if isinstance(redacted, dict) else raw


def _healthy_entry(
    entry: store.ProjectEntry,
    data_root: Path | str,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    snapshot = entry.snapshot
    assert snapshot is not None  # guarded by caller
    state = snapshot.state
    lock = _model_lock_of(state)
    title, idea_summary = _bounded_idea_fields(state, data_root)
    counts = _counts_for_snapshot(snapshot)
    blockers = _records(state, "blockers")
    approvals = _records(state, "approvals")
    open_blockers = sum(1 for blocker in blockers if blocker.get("status") == "OPEN")
    pending_approvals = sum(1 for approval in approvals if approval.get("status") == "REQUESTED")
    open_blocking_findings = len(
        gates.effective_open_blocking_findings(
            state,
            snapshot.config,
            scope=gates.SCOPE_PLANNING,
        )
    )
    open_model_violations = _open_violation_count(state)
    consistency_overall = _lightweight_consistency(state, lock)
    has_lock = isinstance(lock, Mapping)
    health = _readiness_health(
        degraded=False,
        stage=state.get("stage"),
        open_blockers=open_blockers,
        pending_approvals=pending_approvals,
        open_blocking_findings=open_blocking_findings,
        open_model_violations=open_model_violations,
        consistency_overall=consistency_overall,
        has_lock=has_lock,
    )
    if isinstance(lock, Mapping):
        model_lock = {
            "model_id": lock.get("model_id"),
            "version": lock.get("version"),
            "runtime_enforcement": lock.get("runtime_enforcement") or "local_plugin",
        }
    else:
        model_lock = {
            "model_id": None,
            "version": None,
            "runtime_enforcement": None,
        }
    raw = {
        "project_id": entry.project_id,
        "degraded": False,
        "error_code": None,
        "error_message": None,
        "revision": snapshot.revision,
        "title": title,
        "idea_summary": idea_summary,
        "stage": state.get("stage"),
        "profile": state.get("profile"),
        "plan_version": state.get("plan_version"),
        "approved_plan_version": state.get("approved_plan_version"),
        "current_wave": state.get("current_wave"),
        "created_at": _normalize_iso(state.get("created_at")),
        "updated_at": _normalize_iso(state.get("updated_at")),
        "task_count": counts["tasks"],
        "wave_count": counts["waves"],
        "counts": counts,
        "readiness": {
            "lightweight": True,
            "source": READINESS_SOURCE,
            "health": health,
            "open_blockers": open_blockers,
            "pending_approvals": pending_approvals,
            "open_blocking_findings": open_blocking_findings,
            "open_model_violations": open_model_violations,
            "model_consistency_overall": consistency_overall,
            "freshness_counts": _freshness_counts(snapshot, clock_fn),
        },
        "model_lock": model_lock,
    }
    redacted = redaction.redact(raw, data_root=data_root)
    return redacted if isinstance(redacted, dict) else raw


def _build_list_data(
    config_or_root: DashboardConfig | str | Path,
    data_root: Path,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    try:
        entries = store.list_projects(config_or_root)
    except DashboardError as exc:
        raise DashboardError(
            exc.code,
            sanitize_error_text(exc.message, data_root=data_root),
            status=exc.status,
            data_root=data_root,
        ) from None
    projects: list[dict[str, Any]] = []
    for entry in sorted(entries, key=lambda item: item.project_id):
        if entry.degraded or entry.snapshot is None:
            projects.append(_degraded_entry(entry, data_root))
        else:
            projects.append(_healthy_entry(entry, data_root, clock_fn))
    return {
        "projects": projects,
        "count": len(projects),
        "empty": len(projects) == 0,
        "empty_message": EMPTY_PROJECTS_MESSAGE if not projects else None,
        "lightweight_note": LIGHTWEIGHT_NOTE,
    }


def build_projects_list(
    config_or_root: DashboardConfig | str | Path,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects`` (state-only)."""
    data_root, clock_fn = resolve_context(config_or_root)
    return _build_list_data(config_or_root, data_root, clock_fn)


def build_projects_response(
    config_or_root: DashboardConfig | str | Path,
) -> dict[str, Any]:
    """Build the full success envelope for ``GET /api/projects``."""
    data_root, clock_fn = resolve_context(config_or_root)
    data = _build_list_data(config_or_root, data_root, clock_fn)
    return errors.success_envelope(data, revision=None, clock=clock_fn)


# --------------------------------------------------------------------------- project detail


def _metrics_for_snapshot(snapshot: store.Snapshot) -> dict[str, int]:
    state = snapshot.state
    raw_metrics = state.get("metrics") if isinstance(state.get("metrics"), Mapping) else {}
    tasks = snapshot.tasks if isinstance(snapshot.tasks, Mapping) else {}
    blocking = set(gates.blocking_severities(snapshot.config))
    completed = sum(
        1 for task in tasks.values() if isinstance(task, Mapping) and task.get("status") == "COMPLETED"
    )
    failed = sum(
        1
        for task in tasks.values()
        if isinstance(task, Mapping) and task.get("status") in ("FAILED", "BLOCKED")
    )
    resolved_blocking = sum(
        1
        for finding in snapshot.findings
        if isinstance(finding, Mapping)
        and finding.get("status") == "RESOLVED"
        and finding.get("severity") in blocking
    )
    fallbacks = {
        "tasks_completed": completed,
        "tasks_failed": failed,
        "retries": 0,
        "reviews": len(snapshot.reviews),
        "findings_total": len(snapshot.findings),
        "blocking_findings_resolved": resolved_blocking,
    }
    result: dict[str, int] = {}
    for key, fallback in fallbacks.items():
        value = raw_metrics.get(key)
        if isinstance(value, int) and not isinstance(value, bool):
            result[key] = value
        else:
            result[key] = fallback
    return result


def _migration_count(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, list):
        return len(value)
    return 0


def _model_lock_summary_from_adapter(
    result: AdapterResult,
    snapshot: store.Snapshot,
    data_root: Path | str,
) -> dict[str, Any]:
    lock = result.model_lock
    consistency = result.model_consistency
    if not isinstance(lock, Mapping) or not isinstance(consistency, Mapping):
        raise DashboardError(
            "engine_degraded",
            "engine returned malformed output",
            status=503,
            revision=snapshot.revision,
            data_root=data_root,
        )
    open_violations = consistency.get("mismatches")
    if isinstance(open_violations, bool) or not isinstance(open_violations, int) or open_violations < 0:
        open_violations = _open_violation_count(snapshot.state)
    raw = {
        "model_id": lock.get("model_id"),
        "provider_id": lock.get("provider_id"),
        "model": lock.get("model"),
        "variant": lock.get("variant"),
        "version": lock.get("version"),
        "source": lock.get("source"),
        "created_at": _normalize_iso(lock.get("created_at")),
        "plugin_sha256": lock.get("plugin_sha256"),
        "runtime_enforcement": lock.get("runtime_enforcement"),
        "migration_count": _migration_count(lock.get("migrations")),
        "consistency_overall": consistency.get("overall"),
        "consistency_pass": consistency.get("pass"),
        "runtime_coverage": consistency.get("runtime_coverage"),
        "open_violations": open_violations,
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    return {field: redacted.get(field) for field in MODEL_LOCK_SUMMARY_FIELDS}


def _next_actions_from_adapter(
    result: AdapterResult,
    data_root: Path | str,
) -> list[str]:
    actions = result.next_actions
    if not isinstance(actions, list):
        actions = []
    sanitized: list[str] = []
    for action in actions:
        text = action if isinstance(action, str) else str(action)
        sanitized.append(redaction.scrub_engine_text(text, data_root=data_root))
    return sanitized


def _detail_data_from_snapshot(
    snapshot: store.Snapshot,
    status_result: AdapterResult,
    data_root: Path | str,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    state = snapshot.state
    tasks = snapshot.tasks if isinstance(snapshot.tasks, Mapping) else {}
    waves = snapshot.waves if isinstance(snapshot.waves, Mapping) else {}

    by_status = {status: 0 for status in TASK_STATUS_KEYS}
    for task in tasks.values():
        status = task.get("status") if isinstance(task, Mapping) else None
        if isinstance(status, str) and status in by_status:
            by_status[status] += 1
    freshness_summary = freshness.summarize_freshness(snapshot, now=clock_fn)
    raw_freshness_counts = freshness_summary.get("counts") if isinstance(freshness_summary, Mapping) else {}
    if not isinstance(raw_freshness_counts, Mapping):
        raw_freshness_counts = {}
    task_freshness = {
        name: int(raw_freshness_counts.get(name, 0) or 0)
        for name in freshness.FRESHNESS_STATES
    }
    wave_by_status = {status: 0 for status in WAVE_STATUS_KEYS}
    for wave in waves.values():
        status = wave.get("status") if isinstance(wave, Mapping) else None
        if isinstance(status, str) and status in wave_by_status:
            wave_by_status[status] += 1

    findings = project_open_blocking_findings(snapshot, data_root)
    idea_raw = state.get("idea")
    idea_text = idea_raw if isinstance(idea_raw, str) else ""
    data = {
        "project_id": snapshot.project_id,
        "idea": redaction.redact_text(idea_text, data_root=data_root),
        "stage": state.get("stage"),
        "profile": state.get("profile"),
        "plan_version": state.get("plan_version"),
        "approved_plan_version": state.get("approved_plan_version"),
        "current_wave": state.get("current_wave"),
        "created_at": _normalize_iso(state.get("created_at")),
        "updated_at": _normalize_iso(state.get("updated_at")),
        "accepted_at": _normalize_iso(state.get("accepted_at")),
        "tasks": {
            "total": len(tasks),
            "by_status": by_status,
            "freshness": task_freshness,
        },
        "waves": {
            "total": len(waves),
            "by_status": wave_by_status,
            "current": state.get("current_wave"),
        },
        "metrics": _metrics_for_snapshot(snapshot),
        "blockers": project_blockers(snapshot, data_root),
        "approvals": project_approvals(snapshot, data_root),
        "decisions": project_decisions(snapshot, data_root),
        "failures": project_failures(snapshot, data_root),
        "open_blocking_findings": len(findings),
        "model_lock": _model_lock_summary_from_adapter(status_result, snapshot, data_root),
        "next_actions": _next_actions_from_adapter(status_result, data_root),
    }
    redacted = redaction.redact(data, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    return {field: redacted.get(field) for field in PROJECT_DETAIL_FIELDS}


def _detail_result(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None,
    clock_fn: Callable[[], Any],
    data_root: Path,
) -> tuple[dict[str, Any], str]:
    def invoke(
        snapshot: store.Snapshot,
        adapter_obj: OrchctlAdapter,
        guard: CompositionGuard,
    ) -> list[AdapterResult]:
        status_result = adapter_obj.status(snapshot.project_id)
        if not status_result.ok:
            raise_adapter_failure(
                status_result,
                data_root=data_root,
                revision=snapshot.revision,
            )
        guard.check(status_result)
        return [status_result]

    def build(
        snapshot: store.Snapshot,
        results: list[AdapterResult],
    ) -> dict[str, Any]:
        status_result = results[0]
        if not isinstance(status_result.model_lock, Mapping) or not isinstance(
            status_result.model_consistency, Mapping
        ):
            raise DashboardError(
                "engine_degraded",
                "engine returned malformed output",
                status=503,
                revision=snapshot.revision,
                data_root=data_root,
            )
        return _detail_data_from_snapshot(
            snapshot, status_result, data_root, clock_fn
        )

    return compose_consistent_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
        clock_fn=clock_fn,
        adapter=adapter,
        invoke=invoke,
        build=build,
    )


def build_project_detail(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects/{projectId}``."""
    data_root, clock_fn = resolve_context(config_or_root, clock)
    data, _revision = _detail_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return data


def build_project_detail_response(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for ``GET /api/projects/{projectId}``."""
    data_root, clock_fn = resolve_context(config_or_root, clock)
    data, revision = _detail_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


# Friendly aliases used by route/integration tasks.
list_projects_data = build_projects_list
projects_list_response = build_projects_response
project_detail_data = build_project_detail
project_detail_response = build_project_detail_response


__all__ = [
    "APPROVAL_FIELDS",
    "ATTENTION_STAGES",
    "BLOCKER_FIELDS",
    "COMPOSITION_TRANSIENT_CODE",
    "COMPOSITION_TRANSIENT_MESSAGE",
    "COMPOSITION_TRANSIENT_REASON",
    "COUNTS_KEYS",
    "DECISION_FIELDS",
    "EMPTY_PROJECTS_MESSAGE",
    "FAILURE_FIELDS",
    "FAILURE_ITEMS_CAP",
    "FINDING_FIELDS",
    "IDEA_SUMMARY_MAX_CHARS",
    "LIGHTWEIGHT_NOTE",
    "MAX_COMPOSITION_ATTEMPTS",
    "MODEL_LOCK_SUMMARY_FIELDS",
    "READINESS_SOURCE",
    "TASK_STATUS_KEYS",
    "TITLE_MAX_CHARS",
    "WAVE_STATUS_KEYS",
    "CompositionGuard",
    "CompositionMismatch",
    "build_project_detail",
    "build_project_detail_response",
    "build_projects_list",
    "build_projects_response",
    "clear_default_adapters",
    "compose_consistent_snapshot",
    "list_projects_data",
    "load_project_snapshot",
    "make_adapter",
    "project_approvals",
    "project_blockers",
    "project_decisions",
    "project_detail_data",
    "project_detail_response",
    "project_failures",
    "project_open_blocking_findings",
    "projects_list_response",
    "raise_adapter_failure",
    "resolve_context",
]
