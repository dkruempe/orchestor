"""Read-only Phase 3 workflow, task detail and review-gate read models.

Contract: ``docs/dashboard-api.md`` sections 6.11, 6.12 and 6.13.

Design constraints
------------------
* Every projection is derived from one read-only canonical snapshot loaded
  through :mod:`dashboard.projects_api` / :mod:`dashboard.store`; no files are
  written, no process is spawned and no token/secret path is opened here.
* Workflow construction reuses the single-pass ``SnapshotIndex`` built by the
  store (history/observations/delegation checks/reviews/findings by task and
  wave).  Freshness classification and gate summarization are delegated to
  :mod:`dashboard.freshness` and :mod:`dashboard.gates`; neither is
  reimplemented.  The result is O(T + H + R) in tasks/history/reviews with no
  per-node full-history scan.
* Task ids are validated with :mod:`dashboard.paths` before any filesystem
  access.  Malformed/traversal-like task ids raise structured ``400
  invalid_task_id`` errors; unknown valid ids raise ``404 not_found`` without
  filesystem access beyond the canonical snapshot.
* Review filters are validated strictly (unknown/duplicate parameters ->
  ``400 invalid_request``; invalid enum/pattern values -> ``400
  invalid_filter``).  Gate summaries always describe the current canonical
  scopes regardless of query filters and are labeled derived/authoritative.
* Every payload is recursively redacted at the boundary with
  :func:`dashboard.redaction.redact` using the injected data root so full
  session ids, token paths/hashes/values and absolute paths never leave the
  module.  Raw result file contents are never read.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qsl

from . import errors, freshness, gates, paths, projects_api, redaction
from .config import (
    FINDING_FIELDS,
    REVIEW_FIELDS,
    REVIEW_QUERY_PARAMS,
    TASK_DETAIL_FIELDS,
    DashboardConfig,
    utc_now,
)
from .errors import DashboardError, sanitize_error_text, status_for_error

# --------------------------------------------------------------------------- contract labels

DERIVED = True
AUTHORITATIVE = False
NO_PLAN_MESSAGE = "No plan is loaded for this project."
PLAN_STATUS_LOADED = "LOADED"
PLAN_STATUS_NO_PLAN = "NO_PLAN"
WORKFLOW_AUTHORITY_NOTE = (
    "Derived workflow view from state.json and project config; authoritative "
    "lifecycle and gate enforcement remain in orchestration/orchctl.py."
)
TASK_DETAIL_AUTHORITY_NOTE = (
    "Freshness and related scopes are derived views; canonical task state and "
    "orchctl gates remain authoritative."
)
REVIEWS_AUTHORITY_NOTE = gates.AUTHORITY_NOTE

WORKFLOW_DATA_FIELDS = (
    "project_id",
    "stage",
    "plan_version",
    "approved_plan_version",
    "current_wave",
    "has_plan",
    "plan_status",
    "empty_message",
    "wave_order",
    "nodes",
    "edges",
    "wave_edges",
    "waves",
    "agent_assignments",
    "freshness_summary",
    "derived",
    "authority_note",
)
WORKFLOW_NODE_FIELDS = (
    "id",
    "title",
    "objective",
    "wave",
    "status",
    "freshness",
    "agent_profile",
    "agent",
    "assignment_override",
    "model",
    "model_lock_version",
    "model_verification",
    "complexity",
    "risk",
    "owned_paths",
    "depends_on",
    "dependents",
    "testing_required",
    "review_required",
    "attempts",
    "started_at",
    "completed_at",
    "review_gate_summary",
)
WAVE_OBJECT_FIELDS = (
    "id",
    "objective",
    "status",
    "depends_on",
    "task_ids",
    "generation",
    "plan_review_gates",
    "required_dimensions",
    "gate_summary",
    "is_current",
    "started_at",
    "accepted_at",
    "agent_assignment_summary",
)
AGENT_ASSIGNMENT_FIELDS = (
    "task_id",
    "wave",
    "agent_profile",
    "agent",
    "assignment_override",
    "model",
    "model_lock_version",
    "model_verification",
    "status",
)
REVIEWS_DATA_FIELDS = (
    "project_id",
    "filters",
    "reviews",
    "review_count",
    "gate_summary",
    "derived",
    "authoritative",
    "authority_note",
    "blocking_severities",
)
TASK_DETAIL_EXTRA_FIELDS = (
    "related_reviews",
    "related_findings",
    "derived",
    "authority_note",
)
NOTES_LIST_KEYS = (
    "findings",
    "risks",
    "assumptions",
    "dependencies",
    "recommended_next_actions",
)
NODE_REVIEW_GATE_SUMMARY_FIELDS = (
    "wave_id",
    "gate_status",
    "required_dimensions",
    "missing_dimensions",
    "failed_dimensions",
    "effective_open_blocking_findings_count",
)
REVIEW_RECORD_FIELDS = tuple(REVIEW_FIELDS)
FINDING_RECORD_FIELDS = tuple(FINDING_FIELDS)

_REVIEW_PHASES = frozenset({"planning", "execution", "final"})
_REVIEW_VERDICTS = frozenset({"PASS", "FAIL"})
_DIMENSION_RE = re.compile(r"^[a-z][a-z0-9_-]{0,63}$")
_REVIEWER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_QUERY_PARAM_NAMES = frozenset(REVIEW_QUERY_PARAMS)
_UNSET = object()


# --------------------------------------------------------------------------- small helpers


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _list_of_strings(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item for item in value if isinstance(item, str)]


def _copy_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return []


def _sorted_unique_strings(value: Any) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return sorted({item for item in value if isinstance(item, str) and item})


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


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return bool(value)


def _objective(task: Mapping[str, Any]) -> str:
    value = task.get("objective")
    if isinstance(value, str):
        return value
    return ""


def _attempts(task: Mapping[str, Any]) -> int:
    value = task.get("attempts")
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return 0


def _assignment_override(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, Mapping):
        return None
    return {
        "from": raw.get("from"),
        "to": raw.get("to"),
        "reason": raw.get("reason"),
    }


def _finalize(data: dict[str, Any], data_root: Any) -> dict[str, Any]:
    redacted = redaction.redact(data, data_root=data_root)
    return redacted if isinstance(redacted, dict) else data


def _task_ids(tasks: Mapping[str, Any]) -> list[str]:
    return sorted(
        tid
        for tid, task in tasks.items()
        if isinstance(tid, str) and isinstance(task, Mapping)
    )


def _task_dependencies(task: Mapping[str, Any]) -> list[str]:
    return _sorted_unique_strings(task.get("depends_on"))


def _dependents_map(
    tasks: Mapping[str, Any], task_ids: Sequence[str]
) -> dict[str, list[str]]:
    dependents: dict[str, list[str]] = {tid: [] for tid in task_ids}
    for tid in task_ids:
        task = tasks.get(tid)
        if not isinstance(task, Mapping):
            continue
        for dep in _task_dependencies(task):
            if dep in dependents:
                dependents[dep].append(tid)
    for values in dependents.values():
        values.sort()
    return dependents


def _wave_order(state: Mapping[str, Any], waves: Mapping[str, Any]) -> list[str]:
    raw_order = state.get("wave_order")
    result: list[str] = []
    if isinstance(raw_order, list):
        for wid in raw_order:
            if (
                isinstance(wid, str)
                and wid not in result
                and isinstance(waves.get(wid), Mapping)
            ):
                result.append(wid)
        return result
    for wid in sorted(waves):
        if isinstance(wid, str) and isinstance(waves[wid], Mapping):
            result.append(wid)
    return result


def _plan_review_gates(
    state: Mapping[str, Any], wave_id: str, wave: Mapping[str, Any]
) -> list[str]:
    plan = state.get("plan")
    plan_wave: Mapping[str, Any] | None = None
    if isinstance(plan, Mapping):
        plan_waves = plan.get("waves")
        if isinstance(plan_waves, Mapping):
            candidate = plan_waves.get(wave_id)
            if isinstance(candidate, Mapping):
                plan_wave = candidate
        elif isinstance(plan_waves, list):
            for item in plan_waves:
                if isinstance(item, Mapping) and item.get("id") == wave_id:
                    plan_wave = item
                    break
    if isinstance(plan_wave, Mapping) and "review_gates" in plan_wave:
        return _list_of_strings(plan_wave.get("review_gates"))
    return _list_of_strings(wave.get("review_gates"))


def _has_plan(
    state: Mapping[str, Any], task_ids: Sequence[str], wave_order: Sequence[str]
) -> bool:
    if state.get("plan") is None:
        return False
    return bool(task_ids) or bool(wave_order)


def _execution_summary_map(gate_summaries: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    result: dict[str, Mapping[str, Any]] = {}
    execution = gate_summaries.get("execution")
    if isinstance(execution, list):
        for item in execution:
            if isinstance(item, Mapping) and isinstance(item.get("wave"), str):
                result[item["wave"]] = item
    return result


def _node_review_gate_summary(
    wave_id: Any,
    summary: Mapping[str, Any] | None,
    required_dimensions: Sequence[str],
) -> dict[str, Any]:
    if isinstance(summary, Mapping):
        required = _list_of_strings(summary.get("required_dimensions")) or list(
            required_dimensions
        )
        missing = _list_of_strings(summary.get("missing_dimensions"))
        failed = _list_of_strings(summary.get("failed_dimensions"))
        count = summary.get("effective_open_blocking_findings_count")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            count = 0
        gate_status = summary.get("gate_status")
        if not isinstance(gate_status, str) or not gate_status:
            gate_status = "PENDING"
        return {
            "wave_id": wave_id,
            "gate_status": gate_status,
            "required_dimensions": required,
            "missing_dimensions": missing,
            "failed_dimensions": failed,
            "effective_open_blocking_findings_count": count,
        }
    required = list(required_dimensions)
    return {
        "wave_id": wave_id,
        "gate_status": "PENDING",
        "required_dimensions": required,
        "missing_dimensions": list(required),
        "failed_dimensions": [],
        "effective_open_blocking_findings_count": 0,
    }


def _project_review(review: Mapping[str, Any]) -> dict[str, Any]:
    raw_findings = review.get("findings")
    findings_raw = (
        [item for item in raw_findings if isinstance(item, Mapping)]
        if isinstance(raw_findings, list)
        else []
    )
    findings = [_project_finding(finding, review) for finding in findings_raw]
    findings.sort(key=lambda item: str(item.get("id") or ""))
    return {
        "id": review.get("id"),
        "phase": review.get("phase"),
        "reviewer": review.get("reviewer"),
        "dimension": review.get("dimension"),
        "verdict": review.get("verdict"),
        "summary": review.get("summary"),
        "file": review.get("file"),
        "created_at": _normalize_iso(review.get("created_at")),
        "findings": findings,
        "plan_version": review.get("plan_version"),
        "wave": review.get("wave"),
        "wave_generation": review.get("wave_generation"),
        "round": review.get("round"),
    }


def _project_finding(
    finding: Mapping[str, Any], review: Mapping[str, Any] | None
) -> dict[str, Any]:
    review_id = finding.get("review_id")
    if review_id is None and isinstance(review, Mapping):
        review_id = review.get("id")
    return {
        "id": finding.get("id"),
        "review_id": review_id,
        "severity": finding.get("severity"),
        "category": finding.get("category"),
        "description": finding.get("description"),
        "evidence": finding.get("evidence"),
        "component": finding.get("component"),
        "fix": finding.get("fix"),
        "acceptance": finding.get("acceptance"),
        "status": finding.get("status"),
        "resolution": finding.get("resolution"),
        "resolved_at": _normalize_iso(finding.get("resolved_at")),
    }


def _review_sort_key(review: Mapping[str, Any]) -> tuple[str, str]:
    return (str(review.get("created_at") or ""), str(review.get("id") or ""))


# --------------------------------------------------------------------------- query validation


def _reject_no_query(query: Any, params: Any, query_params: Any) -> None:
    for source in (query, params, query_params):
        if source is None:
            continue
        if isinstance(source, str):
            text = source[1:] if source.startswith("?") else source
            if text:
                raise DashboardError(
                    "invalid_request",
                    "query parameters are not allowed for this route",
                    status=400,
                )
            continue
        if isinstance(source, Mapping):
            if len(source) > 0:
                raise DashboardError(
                    "invalid_request",
                    "query parameters are not allowed for this route",
                    status=400,
                )
            continue
        if isinstance(source, Sequence) and not isinstance(source, (bytes, bytearray)):
            if len(source) > 0:
                raise DashboardError(
                    "invalid_request",
                    "query parameters are not allowed for this route",
                    status=400,
                )
            continue
        raise DashboardError(
            "invalid_request",
            "query parameters are not allowed for this route",
            status=400,
        )


def reject_workflow_query_params(
    *, query: Any = None, params: Any = None, query_params: Any = None
) -> None:
    """Raise ``400 invalid_request`` when a workflow query parameter is supplied."""
    _reject_no_query(query, params, query_params)


def reject_task_query_params(
    *, query: Any = None, params: Any = None, query_params: Any = None
) -> None:
    """Raise ``400 invalid_request`` when a task-detail query parameter is supplied."""
    _reject_no_query(query, params, query_params)


def _invalid_query(
    code: str,
    message: str,
    *,
    field: str,
    data_root: Any,
    revision: str | None,
) -> DashboardError:
    return DashboardError(
        code,
        message,
        status=status_for_error(code) if code in errors.ERROR_STATUS else 400,
        details={"field": field},
        revision=revision,
        data_root=data_root,
    )


def _iter_query_pairs(source: Any) -> list[tuple[Any, Any]]:
    if source is None:
        return []
    if isinstance(source, str):
        text = source[1:] if source.startswith("?") else source
        if not text:
            return []
        return list(parse_qsl(text, keep_blank_values=True))
    if isinstance(source, Mapping):
        pairs: list[tuple[Any, Any]] = []
        for key, value in source.items():
            if isinstance(value, (list, tuple)):
                for item in value:
                    pairs.append((key, item))
            else:
                pairs.append((key, value))
        return pairs
    if isinstance(source, Sequence) and not isinstance(source, (bytes, bytearray)):
        pairs = []
        for item in source:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                raise ValueError("query parameter pairs must be (name, value) 2-tuples")
            pairs.append((item[0], item[1]))
        return pairs
    raise ValueError("query parameters must be a query string, mapping or pair sequence")


def _collect_review_pairs(
    sources: Sequence[Any],
    explicit: Sequence[tuple[str, Any, bool]],
) -> list[tuple[Any, Any]]:
    pairs: list[tuple[Any, Any]] = []
    for source in sources:
        if source is None:
            continue
        try:
            pairs.extend(_iter_query_pairs(source))
        except ValueError as exc:
            raise DashboardError("invalid_request", str(exc), status=400) from None
    for name, value, present in explicit:
        if present and value is not None:
            pairs.append((name, value))
    return pairs


def validate_reviews_query(
    query: Any = None,
    *,
    params: Any = None,
    query_params: Any = None,
    phase: Any = _UNSET,
    wave: Any = _UNSET,
    dimension: Any = _UNSET,
    reviewer: Any = _UNSET,
    verdict: Any = _UNSET,
    data_root: Any = None,
    revision: str | None = None,
) -> dict[str, Any]:
    """Validate review query filters without touching the filesystem.

    Returns ``{"phase", "wave", "dimension", "reviewer", "verdict"}`` with
    ``None`` for unprovided filters.  Unknown or duplicate parameter names raise
    ``400 invalid_request``; invalid enum/pattern values raise ``400
    invalid_filter``.
    """
    pairs = _collect_review_pairs(
        (query, params, query_params),
        (
            ("phase", phase, phase is not _UNSET),
            ("wave", wave, wave is not _UNSET),
            ("dimension", dimension, dimension is not _UNSET),
            ("reviewer", reviewer, reviewer is not _UNSET),
            ("verdict", verdict, verdict is not _UNSET),
        ),
    )
    values: dict[str, Any] = {}
    seen: set[str] = set()
    for raw_key, raw_value in pairs:
        key = raw_key if isinstance(raw_key, str) else str(raw_key)
        if key not in _QUERY_PARAM_NAMES:
            raise _invalid_query(
                "invalid_request",
                "unknown query parameter",
                field=key,
                data_root=data_root,
                revision=revision,
            )
        if key in seen:
            raise _invalid_query(
                "invalid_request",
                "duplicate query parameter",
                field=key,
                data_root=data_root,
                revision=revision,
            )
        seen.add(key)
        values[key] = raw_value

    parsed: dict[str, Any] = {
        "phase": None,
        "wave": None,
        "dimension": None,
        "reviewer": None,
        "verdict": None,
    }
    if "phase" in values:
        raw = values["phase"]
        if not isinstance(raw, str) or raw not in _REVIEW_PHASES:
            raise _invalid_query(
                "invalid_filter",
                "phase must be one of planning, execution or final",
                field="phase",
                data_root=data_root,
                revision=revision,
            )
        parsed["phase"] = raw
    if "wave" in values:
        raw = values["wave"]
        if not isinstance(raw, str):
            raise _invalid_query(
                "invalid_filter",
                "wave must match the canonical wave id pattern",
                field="wave",
                data_root=data_root,
                revision=revision,
            )
        try:
            parsed["wave"] = paths.validate_wave_id(raw)
        except paths.PathValidationError:
            raise _invalid_query(
                "invalid_filter",
                "wave must match the canonical wave id pattern",
                field="wave",
                data_root=data_root,
                revision=revision,
            ) from None
    if "dimension" in values:
        raw = values["dimension"]
        if not isinstance(raw, str) or _DIMENSION_RE.fullmatch(raw) is None:
            raise _invalid_query(
                "invalid_filter",
                "dimension must match ^[a-z][a-z0-9_-]{0,63}$",
                field="dimension",
                data_root=data_root,
                revision=revision,
            )
        parsed["dimension"] = raw
    if "reviewer" in values:
        raw = values["reviewer"]
        if not isinstance(raw, str) or _REVIEWER_RE.fullmatch(raw) is None:
            raise _invalid_query(
                "invalid_filter",
                "reviewer must match ^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$",
                field="reviewer",
                data_root=data_root,
                revision=revision,
            )
        parsed["reviewer"] = raw
    if "verdict" in values:
        raw = values["verdict"]
        if not isinstance(raw, str) or raw not in _REVIEW_VERDICTS:
            raise _invalid_query(
                "invalid_filter",
                "verdict must be PASS or FAIL",
                field="verdict",
                data_root=data_root,
                revision=revision,
            )
        parsed["verdict"] = raw
    return parsed


# --------------------------------------------------------------------------- workflow model


def workflow_data_for_snapshot(
    snapshot: Any,
    *,
    data_root: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the workflow ``data`` object from one loaded snapshot (no I/O)."""
    root = data_root if data_root is not None else getattr(snapshot, "data_root", None)
    clock_fn = clock if callable(clock) else utc_now
    state = snapshot.state if isinstance(getattr(snapshot, "state", None), Mapping) else {}
    tasks = snapshot.tasks if isinstance(getattr(snapshot, "tasks", None), Mapping) else {}
    waves = snapshot.waves if isinstance(getattr(snapshot, "waves", None), Mapping) else {}
    task_ids = _task_ids(tasks)
    wave_order = _wave_order(state, waves)

    now_dt = freshness.resolve_now(clock_fn)
    thresholds = freshness.normalize_thresholds()
    evaluated_at = freshness.format_utc_timestamp(now_dt)

    if not _has_plan(state, task_ids, wave_order):
        zero_counts = {name: 0 for name in freshness.FRESHNESS_STATES}
        data = {
            "project_id": snapshot.project_id,
            "stage": state.get("stage"),
            "plan_version": state.get("plan_version", 0),
            "approved_plan_version": state.get("approved_plan_version"),
            "current_wave": state.get("current_wave"),
            "has_plan": False,
            "plan_status": PLAN_STATUS_NO_PLAN,
            "empty_message": NO_PLAN_MESSAGE,
            "wave_order": [],
            "nodes": [],
            "edges": [],
            "wave_edges": [],
            "waves": [],
            "agent_assignments": [],
            "freshness_summary": {
                "evaluated_at": evaluated_at,
                "thresholds": dict(thresholds),
                "total_tasks": 0,
                "counts": zero_counts,
            },
            "derived": DERIVED,
            "authority_note": WORKFLOW_AUTHORITY_NOTE,
        }
        return _finalize(data, root)

    config = snapshot.config if isinstance(getattr(snapshot, "config", None), Mapping) else {}
    gate_summaries = gates.summarize_gates(state, config)
    execution_by_wave = _execution_summary_map(gate_summaries)
    required_dimensions = gates.required_dimensions(config, gates.SCOPE_EXECUTION)
    dependents_map = _dependents_map(tasks, task_ids)
    index = getattr(snapshot, "index", None)

    # One freshness classification per task using the shared index and a single
    # precomputed gate summary; no per-node history scan.
    freshness_by_id: dict[str, dict[str, Any]] = {}
    freshness_counts = {name: 0 for name in freshness.FRESHNESS_STATES}
    for tid in task_ids:
        task = tasks[tid]
        task_view = task if task.get("id") == tid else {**task, "id": tid}
        result = freshness.classify_freshness(
            snapshot,
            task_view,
            index,
            now=now_dt,
            thresholds=thresholds,
            gate_summary=gate_summaries,
        )
        freshness_by_id[tid] = result
        state_name = result.get("state")
        if state_name in freshness_counts:
            freshness_counts[state_name] += 1

    wave_summaries: dict[str, dict[str, Any]] = {
        wid: {"by_agent": {}, "by_profile": {}, "overrides": 0} for wid in wave_order
    }
    nodes: list[dict[str, Any]] = []
    agent_assignments: list[dict[str, Any]] = []
    for tid in task_ids:
        task = tasks[tid]
        wave_id = task.get("wave")
        override = _assignment_override(task.get("assignment_override"))
        execution_summary = (
            execution_by_wave.get(wave_id) if isinstance(wave_id, str) else None
        )
        node = {
            "id": tid,
            "title": task.get("title"),
            "objective": _objective(task),
            "wave": wave_id,
            "status": task.get("status"),
            "freshness": freshness_by_id[tid],
            "agent_profile": task.get("agent_profile"),
            "agent": task.get("agent"),
            "assignment_override": override,
            "model": task.get("model"),
            "model_lock_version": task.get("model_lock_version"),
            "model_verification": task.get("model_verification"),
            "complexity": task.get("complexity"),
            "risk": task.get("risk"),
            "owned_paths": _copy_list(task.get("owned_paths")),
            "depends_on": _task_dependencies(task),
            "dependents": dependents_map.get(tid, []),
            "testing_required": _flag(task.get("testing_required")),
            "review_required": _flag(task.get("review_required")),
            "attempts": _attempts(task),
            "started_at": _normalize_iso(task.get("started_at")),
            "completed_at": _normalize_iso(task.get("completed_at")),
            "review_gate_summary": _node_review_gate_summary(
                wave_id, execution_summary, required_dimensions
            ),
        }
        nodes.append(node)
        agent_assignments.append(
            {
                "task_id": tid,
                "wave": wave_id,
                "agent_profile": task.get("agent_profile"),
                "agent": task.get("agent"),
                "assignment_override": override,
                "model": task.get("model"),
                "model_lock_version": task.get("model_lock_version"),
                "model_verification": task.get("model_verification"),
                "status": task.get("status"),
            }
        )
        summary = wave_summaries.get(wave_id) if isinstance(wave_id, str) else None
        if summary is not None:
            profile = task.get("agent_profile")
            agent = task.get("agent")
            if isinstance(profile, str) and profile:
                summary["by_profile"][profile] = summary["by_profile"].get(profile, 0) + 1
            if agent is not None:
                agent_name = agent if isinstance(agent, str) else str(agent)
                if agent_name:
                    summary["by_agent"][agent_name] = summary["by_agent"].get(agent_name, 0) + 1
            if agent is not None and agent != profile:
                summary["overrides"] += 1

    edge_pairs: set[tuple[str, str]] = set()
    for tid in task_ids:
        for dep in _task_dependencies(tasks[tid]):
            if dep in tasks and isinstance(tasks.get(dep), Mapping):
                edge_pairs.add((dep, tid))
    edges = [
        {
            "id": f"task_dependency:{source}->{target}",
            "source": source,
            "target": target,
            "kind": "task_dependency",
        }
        for source, target in sorted(edge_pairs)
    ]

    wave_objects: list[dict[str, Any]] = []
    wave_edge_pairs: set[tuple[str, str]] = set()
    for wid in wave_order:
        wave = waves[wid]
        execution_summary = execution_by_wave.get(wid)
        if execution_summary is None:
            execution_summary = gates.execution_gate_summary(state, wid, config)
        summary = wave_summaries[wid]
        wave_objects.append(
            {
                "id": wid,
                "objective": wave.get("objective"),
                "status": wave.get("status"),
                "depends_on": _list_of_strings(wave.get("depends_on")),
                "task_ids": _list_of_strings(wave.get("tasks")),
                "generation": wave.get("generation"),
                "plan_review_gates": _plan_review_gates(state, wid, wave),
                "required_dimensions": list(required_dimensions),
                "gate_summary": execution_summary,
                "is_current": wid == state.get("current_wave"),
                "started_at": _normalize_iso(wave.get("started_at")),
                "accepted_at": _normalize_iso(wave.get("accepted_at")),
                "agent_assignment_summary": {
                    "by_agent": {
                        key: summary["by_agent"][key]
                        for key in sorted(summary["by_agent"])
                    },
                    "by_profile": {
                        key: summary["by_profile"][key]
                        for key in sorted(summary["by_profile"])
                    },
                    "overrides": summary["overrides"],
                },
            }
        )
        for dep in _list_of_strings(wave.get("depends_on")):
            if dep in waves and isinstance(waves.get(dep), Mapping):
                wave_edge_pairs.add((dep, wid))
    wave_edges = [
        {"source": source, "target": target, "kind": "wave_dependency"}
        for source, target in sorted(wave_edge_pairs)
    ]

    data = {
        "project_id": snapshot.project_id,
        "stage": state.get("stage"),
        "plan_version": state.get("plan_version", 0),
        "approved_plan_version": state.get("approved_plan_version"),
        "current_wave": state.get("current_wave"),
        "has_plan": True,
        "plan_status": PLAN_STATUS_LOADED,
        "empty_message": None,
        "wave_order": wave_order,
        "nodes": nodes,
        "edges": edges,
        "wave_edges": wave_edges,
        "waves": wave_objects,
        "agent_assignments": agent_assignments,
        "freshness_summary": {
            "evaluated_at": evaluated_at,
            "thresholds": dict(thresholds),
            "total_tasks": len(task_ids),
            "counts": freshness_counts,
        },
        "derived": DERIVED,
        "authority_note": WORKFLOW_AUTHORITY_NOTE,
    }
    return _finalize(data, root)


# --------------------------------------------------------------------------- task detail


def _bucket(index: Any, attr: str, key: Any) -> list[Mapping[str, Any]]:
    if not isinstance(key, str) or not key:
        return []
    mapping = getattr(index, attr, None)
    if not isinstance(mapping, Mapping):
        return []
    values = mapping.get(key)
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        return []
    return [item for item in values if isinstance(item, Mapping)]


def _related_reviews_and_findings(
    snapshot: Any, task_id: str, task: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    index = getattr(snapshot, "index", None)
    review_candidates: list[Mapping[str, Any]] = list(
        _bucket(index, "reviews_by_task", task_id)
    )
    wave_id = task.get("wave")
    if isinstance(wave_id, str) and wave_id:
        review_candidates.extend(_bucket(index, "reviews_by_wave", wave_id))
    unique_reviews: list[Mapping[str, Any]] = []
    seen_reviews: set[Any] = set()
    for review in review_candidates:
        key = review.get("id")
        if not isinstance(key, str) or not key:
            key = id(review)
        if key in seen_reviews:
            continue
        seen_reviews.add(key)
        unique_reviews.append(review)
    unique_reviews.sort(key=_review_sort_key)
    related_reviews = [_project_review(review) for review in unique_reviews]

    finding_entries: list[tuple[Mapping[str, Any], Mapping[str, Any] | None]] = []
    for review in unique_reviews:
        raw_findings = review.get("findings")
        if isinstance(raw_findings, list):
            for finding in raw_findings:
                if isinstance(finding, Mapping):
                    finding_entries.append((finding, review))
    for finding in _bucket(index, "findings_by_task", task_id):
        finding_entries.append((finding, None))
    related_findings: list[dict[str, Any]] = []
    seen_findings: set[Any] = set()
    for finding, parent in finding_entries:
        key = finding.get("id")
        if not isinstance(key, str) or not key:
            key = id(finding)
        if key in seen_findings:
            continue
        seen_findings.add(key)
        related_findings.append(_project_finding(finding, parent))
    related_findings.sort(key=lambda item: str(item.get("id") or ""))
    return related_reviews, related_findings


def task_detail_data_for_snapshot(
    snapshot: Any,
    task_id: str,
    *,
    data_root: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build task-detail ``data`` from one loaded snapshot (no I/O)."""
    root = data_root if data_root is not None else getattr(snapshot, "data_root", None)
    clock_fn = clock if callable(clock) else utc_now
    state = snapshot.state if isinstance(getattr(snapshot, "state", None), Mapping) else {}
    tasks = snapshot.tasks if isinstance(getattr(snapshot, "tasks", None), Mapping) else {}
    task = tasks.get(task_id)
    if not isinstance(task, Mapping):
        raise DashboardError(
            "not_found",
            "task not found",
            status=404,
            revision=getattr(snapshot, "revision", None),
            data_root=root,
        )

    task_ids = _task_ids(tasks)
    dependents_map = _dependents_map(tasks, task_ids)
    config = snapshot.config if isinstance(getattr(snapshot, "config", None), Mapping) else {}
    gate_summaries = gates.summarize_gates(state, config)
    now_dt = freshness.resolve_now(clock_fn)
    thresholds = freshness.normalize_thresholds()
    task_view = task if task.get("id") == task_id else {**task, "id": task_id}
    task_freshness = freshness.classify_freshness(
        snapshot,
        task_view,
        getattr(snapshot, "index", None),
        now=now_dt,
        thresholds=thresholds,
        gate_summary=gate_summaries,
    )

    raw_notes = task.get("notes")
    notes_map = raw_notes if isinstance(raw_notes, Mapping) else {}
    notes = {
        key: _copy_list(notes_map.get(key)) for key in NOTES_LIST_KEYS
    }

    raw_tests = task.get("tests")
    tests: list[dict[str, Any]] = []
    if isinstance(raw_tests, list):
        for item in raw_tests:
            if not isinstance(item, Mapping):
                continue
            tests.append(
                {
                    "command": item.get("command"),
                    "exit_code": item.get("exit_code"),
                    "summary": item.get("summary"),
                    "output": item.get("output"),
                }
            )

    failure = task.get("failure")
    if isinstance(failure, Mapping):
        failure = dict(failure)

    related_reviews, related_findings = _related_reviews_and_findings(
        snapshot, task_id, task
    )

    override = _assignment_override(task.get("assignment_override"))
    raw = {
        "id": task_id,
        "title": task.get("title"),
        "objective": task.get("objective"),
        "description": task.get("description"),
        "expected_output": task.get("expected_output"),
        "inputs": _copy_list(task.get("inputs")),
        "acceptance_criteria": _copy_list(task.get("acceptance_criteria")),
        "covers": _copy_list(task.get("covers")),
        "owned_paths": _copy_list(task.get("owned_paths")),
        "depends_on": _task_dependencies(task),
        "dependents": dependents_map.get(task_id, []),
        "wave": task.get("wave"),
        "agent_profile": task.get("agent_profile"),
        "agent": task.get("agent"),
        "assignment_override": override,
        "model": task.get("model"),
        "model_lock_version": task.get("model_lock_version"),
        "model_verification": task.get("model_verification"),
        "complexity": task.get("complexity"),
        "risk": task.get("risk"),
        "testing_required": _flag(task.get("testing_required")),
        "review_required": _flag(task.get("review_required")),
        "status": task.get("status"),
        "freshness": task_freshness,
        "attempts": _attempts(task),
        "started_at": _normalize_iso(task.get("started_at")),
        "completed_at": _normalize_iso(task.get("completed_at")),
        "files_changed": _copy_list(task.get("files_changed")),
        "deliverables": _copy_list(task.get("deliverables")),
        "tests": tests,
        "failure": failure,
        "summary": task.get("summary"),
        "notes": notes,
        "related_reviews": related_reviews,
        "related_findings": related_findings,
        "derived": DERIVED,
        "authority_note": TASK_DETAIL_AUTHORITY_NOTE,
    }
    # Preserve exact contract keys and deterministic order.
    ordered = {field: raw.get(field) for field in TASK_DETAIL_FIELDS}
    for field in TASK_DETAIL_EXTRA_FIELDS:
        ordered[field] = raw.get(field)
    return _finalize(ordered, root)


# --------------------------------------------------------------------------- reviews


def _matches_filters(review: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    for field in REVIEW_QUERY_PARAMS:
        expected = filters.get(field)
        if expected is not None and review.get(field) != expected:
            return False
    return True


def reviews_data_for_snapshot(
    snapshot: Any,
    filters: Mapping[str, Any],
    *,
    data_root: Any = None,
) -> dict[str, Any]:
    """Build reviews ``data`` from one loaded snapshot and validated filters."""
    root = data_root if data_root is not None else getattr(snapshot, "data_root", None)
    state = snapshot.state if isinstance(getattr(snapshot, "state", None), Mapping) else {}
    config = snapshot.config if isinstance(getattr(snapshot, "config", None), Mapping) else {}
    reviews = snapshot.reviews if isinstance(getattr(snapshot, "reviews", None), list) else []
    normalized_filters = {
        field: filters.get(field) if field in filters else None
        for field in REVIEW_QUERY_PARAMS
    }
    selected = [
        review
        for review in reviews
        if isinstance(review, Mapping) and _matches_filters(review, normalized_filters)
    ]
    selected.sort(key=_review_sort_key)
    projected = [_project_review(review) for review in selected]
    gate_summary = gates.summarize_gates(state, config)
    data = {
        "project_id": snapshot.project_id,
        "filters": normalized_filters,
        "reviews": projected,
        "review_count": len(projected),
        "gate_summary": gate_summary,
        "derived": DERIVED,
        "authoritative": AUTHORITATIVE,
        "authority_note": REVIEWS_AUTHORITY_NOTE,
        "blocking_severities": gates.blocking_severities(config),
    }
    return _finalize(data, root)


# --------------------------------------------------------------------------- public builders


def build_workflow_data(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Return workflow ``data`` for ``GET /api/projects/{projectId}/workflow``."""
    data, _revision, _clock_fn, _root = _build_workflow(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        clock=clock,
    )
    return data


def build_workflow_response(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the workflow route."""
    data, revision, clock_fn, _root = _build_workflow(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        clock=clock,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


def _build_workflow(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> tuple[dict[str, Any], str, Callable[[], Any], Any]:
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    reject_workflow_query_params(query=query, params=params, query_params=query_params)
    snapshot = projects_api.load_project_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
    )
    data = workflow_data_for_snapshot(
        snapshot, data_root=data_root, clock=clock_fn
    )
    return data, snapshot.revision, clock_fn, data_root


def build_task_detail_data(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    task_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Return task-detail ``data`` for one canonical task."""
    data, _revision, _clock_fn, _root = _build_task_detail(
        config_or_root,
        project_id,
        task_id,
        query=query,
        params=params,
        query_params=query_params,
        clock=clock,
    )
    return data


def build_task_detail_response(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    task_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the task-detail route."""
    data, revision, clock_fn, _root = _build_task_detail(
        config_or_root,
        project_id,
        task_id,
        query=query,
        params=params,
        query_params=query_params,
        clock=clock,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


def _validate_task_id(task_id: Any, data_root: Any) -> str:
    try:
        return paths.validate_task_id(task_id)
    except paths.PathValidationError as exc:
        code = getattr(exc, "code", "invalid_task_id") or "invalid_task_id"
        message = "invalid task id"
        if code != "invalid_task_id":
            message = sanitize_error_text(
                getattr(exc, "message", message), data_root=data_root
            )
        raise DashboardError(
            code,
            message,
            status=status_for_error(code),
            data_root=data_root,
        ) from None


def _build_task_detail(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    task_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    clock: Callable[[], Any] | None = None,
) -> tuple[dict[str, Any], str, Callable[[], Any], Any]:
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    reject_task_query_params(query=query, params=params, query_params=query_params)
    # Validate the task id before any project/state filesystem access.
    valid_task_id = _validate_task_id(task_id, data_root)
    snapshot = projects_api.load_project_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
    )
    data = task_detail_data_for_snapshot(
        snapshot,
        valid_task_id,
        data_root=data_root,
        clock=clock_fn,
    )
    return data, snapshot.revision, clock_fn, data_root


def build_reviews_data(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    phase: Any = _UNSET,
    wave: Any = _UNSET,
    dimension: Any = _UNSET,
    reviewer: Any = _UNSET,
    verdict: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Return reviews ``data`` for ``GET /api/projects/{projectId}/reviews``."""
    data, _revision, _clock_fn, _root = _build_reviews(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        phase=phase,
        wave=wave,
        dimension=dimension,
        reviewer=reviewer,
        verdict=verdict,
        clock=clock,
    )
    return data


def build_reviews_response(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    phase: Any = _UNSET,
    wave: Any = _UNSET,
    dimension: Any = _UNSET,
    reviewer: Any = _UNSET,
    verdict: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> dict[str, Any]:
    """Build the full success envelope for the reviews route."""
    data, revision, clock_fn, _root = _build_reviews(
        config_or_root,
        project_id,
        query=query,
        params=params,
        query_params=query_params,
        phase=phase,
        wave=wave,
        dimension=dimension,
        reviewer=reviewer,
        verdict=verdict,
        clock=clock,
    )
    return errors.success_envelope(data, revision=revision, clock=clock_fn)


def _build_reviews(
    config_or_root: DashboardConfig | str | os.PathLike[str],
    project_id: str,
    *,
    query: Any = None,
    params: Any = None,
    query_params: Any = None,
    phase: Any = _UNSET,
    wave: Any = _UNSET,
    dimension: Any = _UNSET,
    reviewer: Any = _UNSET,
    verdict: Any = _UNSET,
    clock: Callable[[], Any] | None = None,
) -> tuple[dict[str, Any], str, Callable[[], Any], Any]:
    data_root, clock_fn = projects_api.resolve_context(config_or_root, clock)
    snapshot = projects_api.load_project_snapshot(
        config_or_root,
        project_id,
        data_root=data_root,
    )
    filters = validate_reviews_query(
        query,
        params=params,
        query_params=query_params,
        phase=phase,
        wave=wave,
        dimension=dimension,
        reviewer=reviewer,
        verdict=verdict,
        data_root=data_root,
        revision=snapshot.revision,
    )
    data = reviews_data_for_snapshot(snapshot, filters, data_root=data_root)
    return data, snapshot.revision, clock_fn, data_root


# --------------------------------------------------------------------------- aliases / exports

workflow_data = build_workflow_data
workflow_response = build_workflow_response
build_workflow = build_workflow_response
task_detail_data = build_task_detail_data
task_detail_response = build_task_detail_response
build_task_detail = build_task_detail_response
build_task_response = build_task_detail_response
task_data = build_task_detail_data
reviews_data = build_reviews_data
reviews_response = build_reviews_response
build_reviews = build_reviews_response
reviews_list_data = build_reviews_data

__all__ = [
    "AGENT_ASSIGNMENT_FIELDS",
    "AUTHORITATIVE",
    "DERIVED",
    "FINDING_RECORD_FIELDS",
    "NODE_REVIEW_GATE_SUMMARY_FIELDS",
    "NO_PLAN_MESSAGE",
    "PLAN_STATUS_LOADED",
    "PLAN_STATUS_NO_PLAN",
    "REVIEWS_AUTHORITY_NOTE",
    "REVIEWS_DATA_FIELDS",
    "REVIEW_RECORD_FIELDS",
    "TASK_DETAIL_AUTHORITY_NOTE",
    "TASK_DETAIL_EXTRA_FIELDS",
    "WAVE_OBJECT_FIELDS",
    "WORKFLOW_AUTHORITY_NOTE",
    "WORKFLOW_DATA_FIELDS",
    "WORKFLOW_NODE_FIELDS",
    "build_reviews",
    "build_reviews_data",
    "build_reviews_response",
    "build_task_detail",
    "build_task_detail_data",
    "build_task_detail_response",
    "build_task_response",
    "build_workflow",
    "build_workflow_data",
    "build_workflow_response",
    "reject_task_query_params",
    "reject_workflow_query_params",
    "reviews_data",
    "reviews_data_for_snapshot",
    "reviews_list_data",
    "reviews_response",
    "task_data",
    "task_detail_data",
    "task_detail_data_for_snapshot",
    "task_detail_response",
    "validate_reviews_query",
    "workflow_data",
    "workflow_data_for_snapshot",
    "workflow_response",
]
