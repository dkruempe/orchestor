"""Read-only agent catalog and project-usage read model (Phase 2).

Contract: ``docs/dashboard-api.md`` section 6.6.

The canonical catalog ``orchestration/agent-catalog.json`` is read read-only
through :func:`dashboard.paths.safe_read_bytes` (no symlink following, no
secret paths).  Every catalog agent is returned sorted by ``id``; agents with
no project usage still appear with empty lists and zero counts.  Usage is
joined from the canonical project snapshot: tasks (profile vs assigned agent
and explicit override reason), reviews, planner roles, delegation checks,
runtime observations, verification levels and single-pass history activity
counts.

Missing/unreadable/invalid catalogs return a sanitized structured ``503
degraded`` error; no partial or fabricated agent list is ever returned.  All
output is recursively redacted before serialization and no file writes or
token/secret reads occur here.
"""
from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Callable

from . import delegations_api, errors, freshness, paths, projects_api, redaction
from .config import DashboardConfig, MAX_CONFIG_FILE_BYTES
from .errors import DashboardError

# --------------------------------------------------------------------------- contract strings / fields

CATALOG_REL = "orchestration/agent-catalog.json"
AGENTS_TOP_FIELDS = ("project_id", "catalog", "agent_count", "agents")
CATALOG_FIELDS = ("schema_version", "primary", "agent_count")
AGENT_FIELDS = (
    "id",
    "kind",
    "role",
    "specialty",
    "dimension",
    "allowed_delegates",
    "usage",
)
USAGE_FIELDS = (
    "profile_tasks",
    "assigned_tasks",
    "assignment_overrides",
    "reviews",
    "planner_roles",
    "delegation_checks",
    "runtime_observations",
    "verification_levels",
    "activity_count",
)
TASK_USAGE_FIELDS = (
    "task_id",
    "title",
    "wave",
    "status",
    "freshness",
    "agent_profile",
    "assigned_agent",
    "assignment_override",
    "model_verification",
    "attempts",
)
ASSIGNMENT_OVERRIDE_FIELDS = ("task_id", "agent_profile", "assigned_agent", "reason")
REVIEW_USAGE_FIELDS = (
    "review_id",
    "phase",
    "wave",
    "dimension",
    "verdict",
    "plan_version",
    "round",
    "wave_generation",
)
RUNTIME_OBSERVATION_FIELDS = (
    "id",
    "kind",
    "matched",
    "lock_version",
    "task_id",
    "observed_at",
)
VERIFICATION_LEVEL_KEYS = (
    "CONFIGURATION_VERIFIED",
    "VERIFIED",
    "UNVERIFIED",
    "MISMATCH",
)
PLANNER_ROLE_FIELDS = ("role", "plan_version")
ALTERNATIVE_ROLE_FIELDS = ("role", "alternative_id", "strategy")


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


def _catalog_error(snapshot: Any, data_root: Path | str, message: str) -> DashboardError:
    return DashboardError(
        "degraded",
        message,
        status=503,
        revision=getattr(snapshot, "revision", None),
        data_root=data_root,
    )


def _load_catalog(
    snapshot: Any,
    data_root: Path | str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        raw_bytes = paths.safe_read_bytes(
            data_root, CATALOG_REL, max_bytes=MAX_CONFIG_FILE_BYTES
        )
    except (paths.PathValidationError, OSError):
        raise _catalog_error(snapshot, data_root, "agent catalog is unavailable") from None
    try:
        catalog = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise _catalog_error(snapshot, data_root, "agent catalog is invalid") from None
    if not isinstance(catalog, dict):
        raise _catalog_error(snapshot, data_root, "agent catalog is invalid")
    agents = catalog.get("agents")
    if not isinstance(agents, dict) or not agents:
        raise _catalog_error(snapshot, data_root, "agent catalog is invalid")
    if any(not isinstance(entry, Mapping) for entry in agents.values()):
        raise _catalog_error(snapshot, data_root, "agent catalog is invalid")
    return catalog, agents


def _freshness_copy(result: Any) -> dict[str, Any]:
    if not isinstance(result, Mapping):
        return {
            "state": freshness.UNKNOWN,
            "reason": freshness.REASON_UNINTERPRETABLE,
            "evidence_at": None,
            "thresholds": {
                "active_ttl_seconds": freshness.DEFAULT_ACTIVE_TTL_SECONDS,
                "stale_ttl_seconds": freshness.DEFAULT_STALE_TTL_SECONDS,
            },
        }
    thresholds = result.get("thresholds")
    return {
        "state": result.get("state"),
        "reason": result.get("reason"),
        "evidence_at": result.get("evidence_at"),
        "thresholds": dict(thresholds) if isinstance(thresholds, Mapping) else {},
    }


def _assignment_override_payload(task: Mapping[str, Any]) -> dict[str, Any] | None:
    override = task.get("assignment_override")
    if not isinstance(override, Mapping):
        return None
    return {
        "from": override.get("from"),
        "to": override.get("to"),
        "reason": override.get("reason"),
    }


def _assignment_override_reason(task: Mapping[str, Any]) -> Any:
    override = task.get("assignment_override")
    if isinstance(override, Mapping):
        return override.get("reason")
    return None


def _task_usage(
    task_id: str,
    task: Mapping[str, Any],
    freshness_result: Any,
) -> dict[str, Any]:
    raw = {
        "task_id": task_id,
        "title": task.get("title"),
        "wave": task.get("wave"),
        "status": task.get("status"),
        "freshness": _freshness_copy(freshness_result),
        "agent_profile": task.get("agent_profile"),
        "assigned_agent": task.get("agent"),
        "assignment_override": _assignment_override_payload(task),
        "model_verification": task.get("model_verification"),
        "attempts": task.get("attempts"),
    }
    return {field: raw.get(field) for field in TASK_USAGE_FIELDS}


def _review_projection(review: Mapping[str, Any]) -> dict[str, Any]:
    raw = {
        "review_id": review.get("id"),
        "phase": review.get("phase"),
        "wave": review.get("wave"),
        "dimension": review.get("dimension"),
        "verdict": review.get("verdict"),
        "plan_version": review.get("plan_version"),
        "round": review.get("round"),
        "wave_generation": review.get("wave_generation"),
    }
    return {field: raw.get(field) for field in REVIEW_USAGE_FIELDS}


def _runtime_observation_projection(observation: Mapping[str, Any]) -> dict[str, Any]:
    raw = {
        "id": observation.get("id"),
        "kind": observation.get("kind"),
        "matched": observation.get("matched"),
        "lock_version": observation.get("lock_version"),
        "task_id": observation.get("task_id"),
        "observed_at": _normalize_iso(observation.get("observed_at")),
    }
    return {field: raw.get(field) for field in RUNTIME_OBSERVATION_FIELDS}


def _planner_role_sort_key(entry: Mapping[str, Any]) -> tuple[str, tuple[int, Any]]:
    if entry.get("role") == "planner":
        version = entry.get("plan_version")
        if isinstance(version, int) and not isinstance(version, bool):
            return ("planner", (0, version))
        return ("planner", (1, str(version or "")))
    return (
        "alternative_planner",
        (1, str(entry.get("alternative_id") or "")),
    )


def _build_usage_maps(
    snapshot: Any,
    data_root: Path | str,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    state = snapshot.state if isinstance(snapshot.state, Mapping) else {}
    tasks = snapshot.tasks if isinstance(snapshot.tasks, Mapping) else {}
    classified = freshness.classify_tasks(snapshot, now=clock_fn)
    profile_tasks: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    assigned_tasks: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    overrides: dict[str, list[dict[str, Any]]] = {}

    sorted_task_items = sorted(
        (
            (str(task_id), task)
            for task_id, task in tasks.items()
            if isinstance(task, Mapping)
        ),
        key=lambda pair: pair[0],
    )
    for task_id, task in sorted_task_items:
        fresh = classified.get(task_id)
        if not isinstance(fresh, Mapping):
            fresh = freshness.classify_freshness(
                snapshot, task, snapshot.index, now=clock_fn
            )
        usage = _task_usage(task_id, task, fresh)
        profile = task.get("agent_profile")
        assigned = task.get("agent")
        if isinstance(profile, str) and profile:
            profile_tasks.setdefault(profile, []).append((task_id, usage))
        if isinstance(assigned, str) and assigned:
            assigned_tasks.setdefault(assigned, []).append((task_id, usage))
        if assigned is not None and assigned != profile:
            entry = {
                "task_id": task_id,
                "agent_profile": profile,
                "assigned_agent": assigned,
                "reason": _assignment_override_reason(task),
            }
            for agent_id in (profile, assigned):
                if isinstance(agent_id, str) and agent_id:
                    overrides.setdefault(agent_id, []).append(entry)

    review_items: dict[str, list[tuple[tuple[str, str], dict[str, Any]]]] = {}
    for review in snapshot.reviews:
        if not isinstance(review, Mapping):
            continue
        reviewer = review.get("reviewer")
        if not isinstance(reviewer, str) or not reviewer:
            continue
        projected = _review_projection(review)
        sort_key = (
            str(review.get("created_at") or ""),
            str(projected.get("review_id") or ""),
        )
        review_items.setdefault(reviewer, []).append((sort_key, projected))
    reviews_by_reviewer: dict[str, list[dict[str, Any]]] = {}
    for reviewer, items in review_items.items():
        items.sort(key=lambda pair: pair[0])
        reviews_by_reviewer[reviewer] = [
            projected for _sort_key, projected in items
        ]

    planner_roles: dict[str, list[dict[str, Any]]] = {}
    plan = state.get("plan")
    if isinstance(plan, Mapping):
        planner = plan.get("planner")
        if isinstance(planner, str) and planner:
            version = plan.get("plan_version")
            if version is None:
                version = state.get("plan_version")
            planner_roles.setdefault(planner, []).append(
                {
                    "role": "planner",
                    "plan_version": version,
                }
            )
    recovery = state.get("recovery")
    alternatives = recovery.get("alternatives") if isinstance(recovery, Mapping) else None
    if isinstance(alternatives, list):
        for alternative in alternatives:
            if not isinstance(alternative, Mapping):
                continue
            planner = alternative.get("planner")
            if not isinstance(planner, str) or not planner:
                continue
            planner_roles.setdefault(planner, []).append(
                {
                    "role": "alternative_planner",
                    "alternative_id": alternative.get("id"),
                    "strategy": alternative.get("strategy"),
                }
            )
    for planner, entries in planner_roles.items():
        planner_roles[planner] = sorted(entries, key=_planner_role_sort_key)

    delegation_projection = delegations_api.project_delegation_checks(
        snapshot, data_root
    )
    delegations_by_agent: dict[str, list[dict[str, Any]]] = {}
    for check in delegation_projection:
        agent = check.get("agent")
        if isinstance(agent, str) and agent:
            delegations_by_agent.setdefault(agent, []).append(check)
    for agent, checks in delegations_by_agent.items():
        delegations_by_agent[agent] = sorted(
            checks,
            key=lambda item: (
                str(item.get("at") or ""),
                str(item.get("id") or ""),
            ),
        )

    observations_by_agent: dict[str, list[dict[str, Any]]] = {}
    for observation in snapshot.observations:
        if not isinstance(observation, Mapping):
            continue
        agent = observation.get("agent")
        if not isinstance(agent, str) or not agent:
            continue
        observations_by_agent.setdefault(agent, []).append(
            _runtime_observation_projection(observation)
        )
    for agent, observations in observations_by_agent.items():
        observations_by_agent[agent] = sorted(
            observations,
            key=lambda item: (
                str(item.get("observed_at") or ""),
                str(item.get("id") or ""),
            ),
        )

    verification_levels: dict[str, dict[str, int]] = {}
    for check in snapshot.delegation_checks:
        if not isinstance(check, Mapping):
            continue
        agent = check.get("agent")
        level = check.get("verification_level")
        if not isinstance(agent, str) or not agent:
            continue
        if level not in VERIFICATION_LEVEL_KEYS:
            continue
        counts = verification_levels.setdefault(
            agent, {key: 0 for key in VERIFICATION_LEVEL_KEYS}
        )
        counts[level] += 1

    activity_counts: dict[str, int] = {}
    for event in snapshot.history:
        if not isinstance(event, Mapping):
            continue
        details = event.get("details")
        if not isinstance(details, Mapping):
            continue
        matched: set[str] = set()
        for key in ("agent", "reviewer"):
            value = details.get(key)
            if isinstance(value, str) and value:
                matched.add(value)
        for agent in matched:
            activity_counts[agent] = activity_counts.get(agent, 0) + 1

    return {
        "profile_tasks": profile_tasks,
        "assigned_tasks": assigned_tasks,
        "overrides": overrides,
        "reviews": reviews_by_reviewer,
        "planner_roles": planner_roles,
        "delegations": delegations_by_agent,
        "observations": observations_by_agent,
        "verification_levels": verification_levels,
        "activity_counts": activity_counts,
    }


def _usage_for(agent_id: str, maps: Mapping[str, Any]) -> dict[str, Any]:
    profile_tasks_map = maps["profile_tasks"]
    assigned_tasks_map = maps["assigned_tasks"]
    overrides_map = maps["overrides"]
    reviews_map = maps["reviews"]
    planner_roles_map = maps["planner_roles"]
    delegations_map = maps["delegations"]
    observations_map = maps["observations"]
    verification_map = maps["verification_levels"]
    activity_counts = maps["activity_counts"]

    profile_items = profile_tasks_map.get(agent_id, [])
    assigned_items = assigned_tasks_map.get(agent_id, [])
    profile_tasks = [usage for _task_id, usage in profile_items]
    assigned_tasks = [usage for _task_id, usage in assigned_items]
    override_items = sorted(
        overrides_map.get(agent_id, []),
        key=lambda item: str(item.get("task_id") or ""),
    )
    assignment_overrides = [
        {field: item.get(field) for field in ASSIGNMENT_OVERRIDE_FIELDS}
        for item in override_items
    ]
    levels = verification_map.get(agent_id, {})
    verification_levels = {
        key: int(levels.get(key, 0) or 0) for key in VERIFICATION_LEVEL_KEYS
    }
    usage = {
        "profile_tasks": profile_tasks,
        "assigned_tasks": assigned_tasks,
        "assignment_overrides": assignment_overrides,
        "reviews": list(reviews_map.get(agent_id, [])),
        "planner_roles": list(planner_roles_map.get(agent_id, [])),
        "delegation_checks": list(delegations_map.get(agent_id, [])),
        "runtime_observations": list(observations_map.get(agent_id, [])),
        "verification_levels": verification_levels,
        "activity_count": int(activity_counts.get(agent_id, 0) or 0),
    }
    return {field: usage.get(field) for field in USAGE_FIELDS}


def _mapped_agent(
    agent_id: str,
    entry: Mapping[str, Any],
    maps: Mapping[str, Any],
) -> dict[str, Any]:
    raw_delegates = entry.get("can_delegate")
    allowed_delegates = (
        list(raw_delegates) if isinstance(raw_delegates, list) else []
    )
    raw = {
        "id": agent_id,
        "kind": entry.get("kind"),
        "role": entry.get("role"),
        "specialty": entry.get("specialty"),
        "dimension": entry.get("dimension"),
        "allowed_delegates": allowed_delegates,
        "usage": _usage_for(agent_id, maps),
    }
    return {field: raw.get(field) for field in AGENT_FIELDS}


def _agents_data(
    snapshot: Any,
    catalog: Mapping[str, Any],
    agents: Mapping[str, Any],
    data_root: Path | str,
    clock_fn: Callable[[], Any],
) -> dict[str, Any]:
    maps = _build_usage_maps(snapshot, data_root, clock_fn)
    mapped_agents = [
        _mapped_agent(agent_id, agents[agent_id], maps)
        for agent_id in sorted(agents.keys())
    ]
    catalog_meta = {
        "schema_version": catalog.get("schema_version"),
        "primary": catalog.get("primary"),
        "agent_count": len(mapped_agents),
    }
    raw = {
        "project_id": snapshot.project_id,
        "catalog": {field: catalog_meta.get(field) for field in CATALOG_FIELDS},
        "agent_count": len(mapped_agents),
        "agents": mapped_agents,
    }
    redacted = redaction.redact(raw, data_root=data_root)
    if not isinstance(redacted, Mapping):
        redacted = {}
    result = {field: redacted.get(field) for field in AGENTS_TOP_FIELDS}
    if not isinstance(result.get("agents"), list):
        result["agents"] = []
    result["agent_count"] = len(result["agents"])
    catalog_out = result.get("catalog")
    if not isinstance(catalog_out, Mapping):
        catalog_out = {
            "schema_version": catalog.get("schema_version"),
            "primary": catalog.get("primary"),
            "agent_count": len(result["agents"]),
        }
    result["catalog"] = {
        field: catalog_out.get(field) for field in CATALOG_FIELDS
    }
    result["catalog"]["agent_count"] = len(result["agents"])
    return result


def _agents_result(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock_fn: Callable[[], Any],
    data_root: Path,
) -> tuple[dict[str, Any], str]:
    snapshot = projects_api.load_project_snapshot(
        config_or_root, project_id, data_root=data_root
    )
    catalog, agents = _load_catalog(snapshot, data_root)
    data = _agents_data(snapshot, catalog, agents, data_root, clock_fn)
    return data, snapshot.revision


def build_project_agents(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the ``data`` payload for ``GET /api/projects/{projectId}/agents``."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, _revision = _agents_result(
        config_or_root,
        project_id,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return data


def build_project_agents_response(
    config_or_root: DashboardConfig | str | Path,
    project_id: str,
    *,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the agents endpoint."""
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    data, revision = _agents_result(
        config_or_root,
        project_id,
        clock_fn=clock_fn,
        data_root=data_root,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


# Friendly aliases used by routes/integration tasks.
build_agents = build_project_agents
build_agents_response = build_project_agents_response
agents_data = build_project_agents
project_agents_data = build_project_agents
agents_response = build_project_agents_response
project_agents_response = build_project_agents_response


__all__ = [
    "AGENTS_TOP_FIELDS",
    "AGENT_FIELDS",
    "ALTERNATIVE_ROLE_FIELDS",
    "ASSIGNMENT_OVERRIDE_FIELDS",
    "CATALOG_FIELDS",
    "CATALOG_REL",
    "PLANNER_ROLE_FIELDS",
    "REVIEW_USAGE_FIELDS",
    "RUNTIME_OBSERVATION_FIELDS",
    "TASK_USAGE_FIELDS",
    "USAGE_FIELDS",
    "VERIFICATION_LEVEL_KEYS",
    "agents_data",
    "agents_response",
    "build_agents",
    "build_agents_response",
    "build_project_agents",
    "build_project_agents_response",
    "project_agents_data",
    "project_agents_response",
]
