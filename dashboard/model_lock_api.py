"""Read-only model-lock visibility read model (Phase 2).

Contract: ``docs/dashboard-api.md`` section 6.5.

The consistency object is the canonical read-only ``orchctl status``
``model_consistency`` output obtained exclusively through
:class:`dashboard.orchctl_adapter.OrchctlAdapter`; this module never
reimplements consistency, agent-count, coverage, runtime-status or error
classification.  The canonical state snapshot supplies lock metadata,
migrations, violations and delegation evidence, all recursively redacted at the
boundary.

Runtime token path/value/hash fields are never read or emitted; the non-secret
``plugin_sha256`` integrity fingerprint is preserved.  A missing canonical lock
returns a structured ``UNKNOWN`` degraded payload instead of failing.

State-derived lock/migration/violation/delegation fields and the canonical
adapter ``status`` payload are composed through
:func:`dashboard.projects_api.compose_consistent_snapshot` so every response
field and the envelope revision describe one snapshot revision/input
fingerprint; a mismatch reloads and retries once, then fails with a sanitized
structured transient 503 rather than mixing revisions.
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from . import delegations_api, errors, freshness, projects_api, redaction
from .config import DashboardConfig
from .errors import DashboardError
from .orchctl_adapter import AdapterResult, OrchctlAdapter

# --------------------------------------------------------------------------- contract strings / fields

MODEL_LOCK_LIMITATIONS = [
    "VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
    "Runtime coverage reflects plugin observations and session verification; review coverage is separate from task coverage.",
    "Tasks without a recorded session_id are CONFIGURATION_VERIFIED only.",
]
MODEL_LOCK_MISSING_LIMITATIONS = [
    "Project model lock is missing from canonical state; lock metadata and consistency cannot be evaluated.",
    "VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
    "Tasks without a recorded session_id are CONFIGURATION_VERIFIED only.",
]
MODEL_LOCK_TOP_FIELDS = (
    "project_id",
    "status",
    "degraded",
    "degraded_reason",
    "model_id",
    "provider_id",
    "model",
    "variant",
    "version",
    "source",
    "created_at",
    "plugin_sha256",
    "runtime_enforcement",
    "migrations",
    "consistency",
    "violations",
    "delegation_checks",
    "limitations",
)
MIGRATION_FIELDS = (
    "version",
    "from_model_id",
    "to_model_id",
    "approval_id",
    "authorized_by",
    "reason",
    "at",
    "adr_id",
    "adr_file",
)
VIOLATION_FIELDS = (
    "id",
    "at",
    "lock_version",
    "expected_model_id",
    "actual_model_id",
    "agent",
    "task_id",
    "stage",
    "delegation_depth",
    "kind",
    "reason",
    "status",
    "remediation",
    "session",
    "resolution",
    "evidence",
    "resolved_at",
)
VIOLATIONS_TOP_FIELDS = ("open", "historical", "open_count", "historical_count")


# --------------------------------------------------------------------------- helpers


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


def _state_lock(state: Any) -> Mapping[str, Any] | None:
    if not isinstance(state, Mapping):
        return None
    project = state.get("project")
    if not isinstance(project, Mapping):
        return None
    lock = project.get("model_lock")
    return lock if isinstance(lock, Mapping) else None


def _lock_is_missing(lock: Mapping[str, Any] | None) -> bool:
    if not isinstance(lock, Mapping):
        return True
    model_id = lock.get("model_id")
    return not isinstance(model_id, str) or not model_id.strip()


def _project_records(
    records: list[Mapping[str, Any]],
    fields: tuple[str, ...],
    *,
    data_root: Path | str,
) -> list[dict[str, Any]]:
    redacted = redaction.redact(list(records), data_root=data_root)
    if not isinstance(redacted, list):
        redacted = []
    projected: list[dict[str, Any]] = []
    for item in redacted:
        if not isinstance(item, Mapping):
            continue
        projected.append({field: item.get(field) for field in fields})
    return projected


def _migration_sort_key(item: Mapping[str, Any], index: int) -> tuple[int, int, str, int]:
    version = item.get("version")
    if isinstance(version, int) and not isinstance(version, bool):
        return (0, version, "", index)
    return (1, 0, str(version or ""), index)


def project_migrations(snapshot: Any, data_root: Path | str) -> list[dict[str, Any]]:
    """Redacted canonical lock migrations sorted by ``version`` ascending."""
    lock = _state_lock(getattr(snapshot, "state", None))
    migrations = lock.get("migrations") if isinstance(lock, Mapping) else None
    if not isinstance(migrations, list):
        return []
    raw_items: list[tuple[tuple[int, int, str, int], dict[str, Any]]] = []
    for index, migration in enumerate(item for item in migrations if isinstance(item, Mapping)):
        raw = {field: migration.get(field) for field in MIGRATION_FIELDS}
        raw["at"] = _normalize_iso(raw.get("at"))
        raw_items.append((_migration_sort_key(raw, index), raw))
    raw_items.sort(key=lambda pair: pair[0])
    return _project_records(
        [raw for _key, raw in raw_items], MIGRATION_FIELDS, data_root=data_root
    )


def _violation_raw(violation: Mapping[str, Any]) -> dict[str, Any]:
    raw = {field: violation.get(field) for field in VIOLATION_FIELDS}
    session_value = violation.get("session_id")
    if session_value is None:
        session_value = violation.get("session")
    raw["session"] = session_value
    raw["at"] = _normalize_iso(raw.get("at"))
    raw["resolved_at"] = _normalize_iso(raw.get("resolved_at"))
    return raw


def _violation_sort_key(item: Mapping[str, Any]) -> tuple[str, str]:
    return (str(item.get("at") or ""), str(item.get("id") or ""))


def project_violations(snapshot: Any, data_root: Path | str) -> dict[str, Any]:
    """Redacted canonical model-lock violations split open/historical."""
    lock = _state_lock(getattr(snapshot, "state", None))
    violations = lock.get("violations") if isinstance(lock, Mapping) else None
    open_items: list[dict[str, Any]] = []
    historical_items: list[dict[str, Any]] = []
    if isinstance(violations, list):
        for violation in violations:
            if not isinstance(violation, Mapping):
                continue
            status = violation.get("status")
            raw = _violation_raw(violation)
            if status == "OPEN":
                open_items.append(raw)
            elif status in ("RESOLVED", "SUPERSEDED"):
                historical_items.append(raw)
    open_items.sort(key=_violation_sort_key)
    historical_items.sort(key=_violation_sort_key)
    open_redacted = _project_records(open_items, VIOLATION_FIELDS, data_root=data_root)
    historical_redacted = _project_records(
        historical_items, VIOLATION_FIELDS, data_root=data_root
    )
    raw_payload = {
        "open": open_redacted,
        "historical": historical_redacted,
        "open_count": len(open_redacted),
        "historical_count": len(historical_redacted),
    }
    redacted = redaction.redact(raw_payload, data_root=data_root)
    if not isinstance(redacted, Mapping):
        return raw_payload
    return {field: redacted.get(field) for field in VIOLATIONS_TOP_FIELDS}


def _empty_violations() -> dict[str, Any]:
    return {
        "open": [],
        "historical": [],
        "open_count": 0,
        "historical_count": 0,
    }


def _pick_scalar(
    state_lock: Mapping[str, Any] | None,
    adapter_lock: Mapping[str, Any],
    key: str,
) -> Any:
    if isinstance(state_lock, Mapping) and key in state_lock and state_lock.get(key) is not None:
        return state_lock.get(key)
    if isinstance(adapter_lock, Mapping):
        return adapter_lock.get(key)
    return None


def _finalize(
    raw: Mapping[str, Any],
    *,
    data_root: Path | str,
    limitations: list[str],
) -> dict[str, Any]:
    redacted = redaction.redact(dict(raw), data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    result = {field: redacted.get(field) for field in MODEL_LOCK_TOP_FIELDS}
    result["limitations"] = list(limitations)
    return result


def _adapter_payloads(
    status_result: AdapterResult,
    snapshot: Any,
    data_root: Path | str,
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    lock_view = status_result.model_lock
    consistency = status_result.model_consistency
    if (
        not isinstance(lock_view, Mapping)
        or not isinstance(consistency, Mapping)
        or "overall" not in consistency
        or "pass" not in consistency
    ):
        raise DashboardError(
            "engine_degraded",
            "engine returned malformed output",
            status=503,
            revision=getattr(snapshot, "revision", None),
            data_root=data_root,
        )
    return lock_view, consistency


def _model_lock_data(
    snapshot: Any,
    status_result: AdapterResult,
    data_root: Path | str,
) -> dict[str, Any]:
    lock_view, consistency = _adapter_payloads(status_result, snapshot, data_root)
    state_lock = _state_lock(snapshot.state)

    if _lock_is_missing(state_lock):
        raw = {
            "project_id": snapshot.project_id,
            "status": "UNKNOWN",
            "degraded": True,
            "degraded_reason": "model_lock_missing",
            "model_id": None,
            "provider_id": None,
            "model": None,
            "variant": None,
            "version": None,
            "source": None,
            "created_at": None,
            "plugin_sha256": None,
            "runtime_enforcement": None,
            "migrations": [],
            "consistency": None,
            "violations": _empty_violations(),
            "delegation_checks": [],
            "limitations": list(MODEL_LOCK_MISSING_LIMITATIONS),
        }
        return _finalize(
            raw,
            data_root=data_root,
            limitations=MODEL_LOCK_MISSING_LIMITATIONS,
        )

    consistency_redacted = redaction.redact(dict(consistency), data_root=data_root)
    if not isinstance(consistency_redacted, dict):
        consistency_redacted = {}
    runtime_enforcement = _pick_scalar(
        state_lock, lock_view, "runtime_enforcement"
    )
    if runtime_enforcement is None:
        runtime_enforcement = "local_plugin"
    raw = {
        "project_id": snapshot.project_id,
        "status": "OK",
        "degraded": False,
        "degraded_reason": None,
        "model_id": _pick_scalar(state_lock, lock_view, "model_id"),
        "provider_id": _pick_scalar(state_lock, lock_view, "provider_id"),
        "model": _pick_scalar(state_lock, lock_view, "model"),
        "variant": _pick_scalar(state_lock, lock_view, "variant"),
        "version": _pick_scalar(state_lock, lock_view, "version"),
        "source": _pick_scalar(state_lock, lock_view, "source"),
        "created_at": _normalize_iso(
            _pick_scalar(state_lock, lock_view, "created_at")
        ),
        "plugin_sha256": _pick_scalar(state_lock, lock_view, "plugin_sha256"),
        "runtime_enforcement": runtime_enforcement,
        "migrations": project_migrations(snapshot, data_root),
        "consistency": consistency_redacted,
        "violations": project_violations(snapshot, data_root),
        "delegation_checks": delegations_api.project_delegation_checks(
            snapshot, data_root
        ),
        "limitations": list(MODEL_LOCK_LIMITATIONS),
    }
    return _finalize(
        raw,
        data_root=data_root,
        limitations=MODEL_LOCK_LIMITATIONS,
    )


def _model_lock_result(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None,
    clock_fn: Callable[[], Any],
    data_root: Path,
) -> tuple[dict[str, Any], str]:
    def invoke(
        snapshot: Any,
        adapter_obj: OrchctlAdapter,
        guard: projects_api.CompositionGuard,
    ) -> list[AdapterResult]:
        status_result = adapter_obj.status(snapshot.project_id)
        if not status_result.ok:
            projects_api.raise_adapter_failure(
                status_result,
                data_root=data_root,
                revision=snapshot.revision,
            )
        guard.check(status_result)
        return [status_result]

    def build(
        snapshot: Any,
        results: list[AdapterResult],
    ) -> dict[str, Any]:
        return _model_lock_data(snapshot, results[0], data_root)

    return projects_api.compose_consistent_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
        clock_fn=clock_fn,
        adapter=adapter,
        invoke=invoke,
        build=build,
    )


def build_project_model_lock(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects/{projectId}/model-lock``."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, _revision = _model_lock_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return data


def build_project_model_lock_response(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the model-lock endpoint."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, revision = _model_lock_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


# Friendly aliases used by routes/integration tasks.
build_model_lock = build_project_model_lock
build_model_lock_response = build_project_model_lock_response
model_lock_data = build_project_model_lock
project_model_lock_data = build_project_model_lock
model_lock_response = build_project_model_lock_response
project_model_lock_response = build_project_model_lock_response


__all__ = [
    "MIGRATION_FIELDS",
    "MODEL_LOCK_LIMITATIONS",
    "MODEL_LOCK_MISSING_LIMITATIONS",
    "MODEL_LOCK_TOP_FIELDS",
    "VIOLATION_FIELDS",
    "VIOLATIONS_TOP_FIELDS",
    "build_model_lock",
    "build_model_lock_response",
    "build_project_model_lock",
    "build_project_model_lock_response",
    "model_lock_data",
    "model_lock_response",
    "project_migrations",
    "project_model_lock_data",
    "project_model_lock_response",
    "project_violations",
]
