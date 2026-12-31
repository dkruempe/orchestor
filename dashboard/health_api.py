"""Read-only project health read model (Phase 2, FR-004 / US-002).

Contract: ``docs/dashboard-api.md`` section 6.4.

This module combines state-derived summaries (open blockers, pending approvals,
open blocking findings, freshness) with canonical read-only ``orchctl`` output
obtained exclusively through :class:`dashboard.orchctl_adapter.OrchctlAdapter`:

* ``validate`` -> ``validation`` ({ok, errors, warnings, counts}),
* ``recover`` -> ``next_actions``,
* ``status`` -> ``model_lock`` summary, canonical ``model_consistency`` object,
  and the ``engine`` cache/fingerprint/revision/refresh metadata block.

Model consistency is never reimplemented here: the canonical adapter payload is
carried through unchanged apart from recursive boundary redaction.  Engine,
lock, timeout, saturation and malformed-output failures raise sanitized
``DashboardError`` values (``lock_unavailable``/``engine_timeout``/
``engine_degraded``/``service_unavailable``), and no degraded/transient result is
cached by this module (cache policy lives solely in the adapter, which caches
only successful canonical results).

State-derived fields and all three engine payloads (``validate``, ``recover``,
``status``) are composed through :func:`dashboard.projects_api.compose_consistent_snapshot`:
every adapter result must match the loaded snapshot revision and share one
input fingerprint, or the snapshot and engine calls are reloaded and retried
once before a sanitized structured transient 503 is returned.  ``engine.revision``
and the success envelope revision therefore always name the same canonical state
revision as every embedded state/engine field.

Public API
----------
``build_project_health(config_or_root, project_id, *, adapter=None, clock=None) -> dict``
    ``data`` object for ``GET /api/projects/{projectId}/health``.
``build_project_health_response(config_or_root, project_id, *, adapter=None, clock=None) -> dict``
    Full success envelope (revision = canonical state revision).
"""
from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from . import errors, freshness, projects_api, redaction
from .config import (
    DashboardConfig,
    ORCHCTL_CACHE_TTL_SECONDS,
    ORCHCTL_COMBINED_DEADLINE_SECONDS,
    ORCHCTL_DEBOUNCE_SECONDS,
    ORCHCTL_SEMAPHORE_MAX,
)
from .errors import DashboardError
from .orchctl_adapter import AdapterResult, OrchctlAdapter

# --------------------------------------------------------------------------- contract strings / fields

HEALTH_LIMITATIONS = [
    "Validation and model consistency are read-only orchctl output; authoritative gate enforcement remains in orchestrator/orchctl.py.",
    "VERIFIED is dispatch/runtime-metadata level, not provider-side attestation.",
    "Freshness is evidence-age based, not live process liveness.",
]
HEALTH_TOP_FIELDS = (
    "project_id",
    "status",
    "degraded",
    "validation",
    "model_lock",
    "model_consistency",
    "open_blockers",
    "pending_approvals",
    "open_blocking_findings",
    "freshness",
    "next_actions",
    "engine",
    "limitations",
)
VALIDATION_FIELDS = ("ok", "errors", "warnings", "counts")
HEALTH_MODEL_LOCK_FIELDS = ("model_id", "version", "runtime_enforcement", "migrations")
ENGINE_FIELDS = (
    "cached_at",
    "fingerprint",
    "revision",
    "refreshing",
    "cache_status",
    "cache_ttl_seconds",
    "debounce_seconds",
    "combined_deadline_seconds",
    "semaphore_max",
)


# --------------------------------------------------------------------------- helpers


def _malformed_engine(snapshot: Any, data_root: Path | str) -> None:
    raise DashboardError(
        "engine_degraded",
        "engine returned malformed output",
        status=503,
        revision=getattr(snapshot, "revision", None),
        data_root=data_root,
    )


def _validation_payload(
    result: AdapterResult,
    snapshot: Any,
    data_root: Path | str,
) -> dict[str, Any]:
    raw = result.validation
    if not isinstance(raw, Mapping) or not isinstance(raw.get("ok"), bool):
        _malformed_engine(snapshot, data_root)
    assert isinstance(raw, Mapping)
    raw_errors = raw.get("errors")
    raw_warnings = raw.get("warnings")
    if not isinstance(raw_errors, list) or not isinstance(raw_warnings, list):
        _malformed_engine(snapshot, data_root)
    errors_list = [
        redaction.scrub_engine_text(item if isinstance(item, str) else str(item), data_root=data_root)
        for item in raw_errors
    ]
    warnings_list = [
        redaction.scrub_engine_text(item if isinstance(item, str) else str(item), data_root=data_root)
        for item in raw_warnings
    ]
    raw_counts = raw.get("counts") if isinstance(raw.get("counts"), Mapping) else {}

    def _count(key: str, fallback: int) -> int:
        value = raw_counts.get(key)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return fallback
        return value

    payload = {
        "ok": raw.get("ok") is True,
        "errors": errors_list,
        "warnings": warnings_list,
        "counts": {
            "errors": _count("errors", len(errors_list)),
            "warnings": _count("warnings", len(warnings_list)),
        },
    }
    redacted = redaction.redact(payload, data_root=data_root)
    if not isinstance(redacted, Mapping):
        return payload
    return {field: redacted.get(field) for field in VALIDATION_FIELDS}


def _migration_count(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, list):
        return len(value)
    return 0


def _model_lock_payload(
    result: AdapterResult,
    snapshot: Any,
    data_root: Path | str,
) -> dict[str, Any]:
    lock = result.model_lock
    if not isinstance(lock, Mapping):
        _malformed_engine(snapshot, data_root)
    assert isinstance(lock, Mapping)
    raw = {
        "model_id": lock.get("model_id"),
        "version": lock.get("version"),
        "runtime_enforcement": lock.get("runtime_enforcement"),
        "migrations": _migration_count(lock.get("migrations")),
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        return raw
    return {field: redacted.get(field) for field in HEALTH_MODEL_LOCK_FIELDS}


def _model_consistency_payload(
    result: AdapterResult,
    snapshot: Any,
    data_root: Path | str,
) -> dict[str, Any]:
    raw = result.model_consistency
    if not isinstance(raw, Mapping) or "overall" not in raw or "pass" not in raw:
        _malformed_engine(snapshot, data_root)
    assert isinstance(raw, Mapping)
    redacted = redaction.redact(dict(raw), data_root=data_root)
    if not isinstance(redacted, dict):
        _malformed_engine(snapshot, data_root)
    return redacted


def _next_actions_payload(
    result: AdapterResult,
    data_root: Path | str,
) -> list[str]:
    actions = result.next_actions
    if not isinstance(actions, list):
        return []
    payload: list[str] = []
    for action in actions:
        text = action if isinstance(action, str) else str(action)
        payload.append(redaction.scrub_engine_text(text, data_root=data_root))
    redacted = redaction.redact(payload, data_root=data_root)
    if isinstance(redacted, list):
        return [str(item) for item in redacted]
    return payload


def _numeric(meta: Mapping[str, Any], key: str, fallback: int | float) -> int | float:
    value = meta.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return fallback
    return value


def _engine_block(
    meta: Mapping[str, Any] | None,
    *,
    snapshot_revision: str,
    data_root: Path | str,
) -> dict[str, Any]:
    meta_dict = meta if isinstance(meta, Mapping) else {}
    cached_at = meta_dict.get("cached_at")
    fingerprint = meta_dict.get("fingerprint")
    revision = meta_dict.get("revision")
    if not isinstance(revision, str) or not revision:
        revision = snapshot_revision
    cache_status = meta_dict.get("cache_status")
    if not isinstance(cache_status, str) or not cache_status:
        cache_status = "miss"
    raw = {
        "cached_at": cached_at if isinstance(cached_at, str) else None,
        "fingerprint": fingerprint if isinstance(fingerprint, str) else None,
        "revision": revision,
        "refreshing": bool(meta_dict.get("refreshing", False)),
        "cache_status": cache_status,
        "cache_ttl_seconds": float(
            _numeric(meta_dict, "cache_ttl_seconds", ORCHCTL_CACHE_TTL_SECONDS)
        ),
        "debounce_seconds": float(
            _numeric(meta_dict, "debounce_seconds", ORCHCTL_DEBOUNCE_SECONDS)
        ),
        "combined_deadline_seconds": float(
            _numeric(
                meta_dict,
                "combined_deadline_seconds",
                ORCHCTL_COMBINED_DEADLINE_SECONDS,
            )
        ),
        "semaphore_max": int(
            _numeric(meta_dict, "semaphore_max", ORCHCTL_SEMAPHORE_MAX)
        ),
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        return raw
    return {field: redacted.get(field) for field in ENGINE_FIELDS}


def _freshness_payload(snapshot: Any, clock_fn: Callable[[], Any]) -> dict[str, Any]:
    summary = freshness.summarize_freshness(snapshot, now=clock_fn)
    raw_counts = summary.get("counts") if isinstance(summary, Mapping) else {}
    if not isinstance(raw_counts, Mapping):
        raw_counts = {}
    raw_thresholds = summary.get("thresholds") if isinstance(summary, Mapping) else {}
    thresholds = dict(raw_thresholds) if isinstance(raw_thresholds, Mapping) else {}
    return {
        "evaluated_at": summary.get("evaluated_at") if isinstance(summary, Mapping) else None,
        "thresholds": thresholds,
        "total_tasks": int(summary.get("total_tasks", 0) or 0) if isinstance(summary, Mapping) else 0,
        "counts": {
            name: int(raw_counts.get(name, 0) or 0)
            for name in freshness.FRESHNESS_STATES
        },
    }


def _check_adapter_result(
    result: AdapterResult,
    snapshot: Any,
    data_root: Path | str,
) -> None:
    if not result.ok:
        projects_api.raise_adapter_failure(
            result,
            data_root=data_root,
            revision=getattr(snapshot, "revision", None),
        )


def _health_from_snapshot(
    snapshot: Any,
    *,
    validate_result: AdapterResult,
    recover_result: AdapterResult,
    status_result: AdapterResult,
    data_root: Path | str,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    validation = _validation_payload(validate_result, snapshot, data_root)
    model_lock = _model_lock_payload(status_result, snapshot, data_root)
    model_consistency = _model_consistency_payload(status_result, snapshot, data_root)
    next_actions = _next_actions_payload(recover_result, data_root)

    validation_ok = validation.get("ok") is True
    consistency_overall = model_consistency.get("overall")
    consistency_pass = model_consistency.get("pass") is True
    consistency_degraded = (
        bool(status_result.degraded)
        or not consistency_pass
        or consistency_overall not in ("VERIFIED", "CONFIGURATION_VERIFIED")
    )
    degraded = bool(
        validate_result.degraded
        or not validation_ok
        or consistency_degraded
    )
    status = "DEGRADED" if degraded else "OK"

    all_blockers = projects_api.project_blockers(snapshot, data_root)
    open_blocker_items = [item for item in all_blockers if item.get("status") == "OPEN"]
    all_approvals = projects_api.project_approvals(snapshot, data_root)
    pending_approval_items = [
        item for item in all_approvals if item.get("status") == "REQUESTED"
    ]
    finding_items = projects_api.project_open_blocking_findings(snapshot, data_root)

    data = {
        "project_id": snapshot.project_id,
        "status": status,
        "degraded": degraded,
        "validation": validation,
        "model_lock": model_lock,
        "model_consistency": model_consistency,
        "open_blockers": {
            "count": len(open_blocker_items),
            "items": open_blocker_items,
        },
        "pending_approvals": {
            "count": len(pending_approval_items),
            "items": pending_approval_items,
        },
        "open_blocking_findings": {
            "count": len(finding_items),
            "items": finding_items,
        },
        "freshness": _freshness_payload(snapshot, clock_fn),
        "next_actions": next_actions,
        "engine": _engine_block(
            status_result.meta,
            snapshot_revision=snapshot.revision,
            data_root=data_root,
        ),
        "limitations": list(HEALTH_LIMITATIONS),
    }
    redacted = redaction.redact(data, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    result = {field: redacted.get(field) for field in HEALTH_TOP_FIELDS}
    # Preserve exact limitation strings after boundary redaction (they contain no secrets).
    result["limitations"] = list(HEALTH_LIMITATIONS)
    return result


def _health_result(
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
        validate_result = adapter_obj.validate(snapshot.project_id)
        _check_adapter_result(validate_result, snapshot, data_root)
        guard.check(validate_result)
        recover_result = adapter_obj.recover(snapshot.project_id)
        _check_adapter_result(recover_result, snapshot, data_root)
        guard.check(recover_result)
        status_result = adapter_obj.status(snapshot.project_id)
        _check_adapter_result(status_result, snapshot, data_root)
        guard.check(status_result)
        return [validate_result, recover_result, status_result]

    def build(
        snapshot: Any,
        results: list[AdapterResult],
    ) -> dict[str, Any]:
        validate_result, recover_result, status_result = results
        return _health_from_snapshot(
            snapshot,
            validate_result=validate_result,
            recover_result=recover_result,
            status_result=status_result,
            data_root=data_root,
            clock_fn=clock_fn,
        )

    return projects_api.compose_consistent_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
        clock_fn=clock_fn,
        adapter=adapter,
        invoke=invoke,
        build=build,
    )


def build_project_health(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects/{projectId}/health``."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, _revision = _health_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return data


def build_project_health_response(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    adapter: OrchctlAdapter | None = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for ``GET /api/projects/{projectId}/health``."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, revision = _health_result(
        config_or_root,
        project_id,
        adapter=adapter,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


# Friendly aliases used by route/integration tasks.
health_data = build_project_health
project_health_data = build_project_health
project_health_response = build_project_health_response


__all__ = [
    "ENGINE_FIELDS",
    "HEALTH_LIMITATIONS",
    "HEALTH_MODEL_LOCK_FIELDS",
    "HEALTH_TOP_FIELDS",
    "VALIDATION_FIELDS",
    "build_project_health",
    "build_project_health_response",
    "health_data",
    "project_health_data",
    "project_health_response",
]
