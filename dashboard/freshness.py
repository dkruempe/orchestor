"""Pure, deterministic nine-state freshness classifier (FR-017 / US-009).

Freshness is a derived view over one canonical project snapshot and its
single-pass index.  ``ACTIVE`` means *fresh corroborating evidence within the
active TTL* -- it never proves that an OpenCode process is still alive and an
``IN_PROGRESS`` task status by itself never yields ``ACTIVE``.

Design constraints:

* Pure and deterministic: no filesystem, subprocess, environment or network
  access.  Every age calculation uses the injected ``now`` clock and the
  injected ``thresholds`` (defaults from ``dashboard.config``).
* Review-gate scoping is delegated exclusively to ``dashboard.gates`` through
  the injectable ``gates_provider`` (default: the imported ``gates`` module).
  This module contains no duplicated gate scoping logic.
* Evidence timestamps are parsed as UTC ISO-8601 and normalized to
  ``+00:00``.  Missing/invalid individual timestamps are ignored.  For
  ``IN_PROGRESS`` tasks the corroborating evidence timestamp is the maximum
  parseable UTC timestamp across the five documented sources: project
  ``updated_at``, task ``started_at``, matching indexed history events,
  matching runtime observations and matching delegation checks.
* Rule precedence matches ``docs/dashboard-api.md`` section 7.2:
  UNKNOWN (uninterpretable) -> FAILED -> BLOCKED -> REVIEWING -> COMPLETED ->
  WAITING -> IN_PROGRESS sub-rules -> UNKNOWN (fallback).

Every classification returns exactly ``{state, reason, evidence_at,
thresholds}``.
"""
from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from . import gates
from .config import FRESHNESS_THRESHOLDS, utc_now

# --------------------------------------------------------------------------- states / reasons

ACTIVE = "ACTIVE"
WAITING = "WAITING"
IDLE = "IDLE"
COMPLETED = "COMPLETED"
FAILED = "FAILED"
BLOCKED = "BLOCKED"
REVIEWING = "REVIEWING"
STALE = "STALE"
UNKNOWN = "UNKNOWN"

FRESHNESS_STATES = (
    ACTIVE,
    WAITING,
    IDLE,
    COMPLETED,
    FAILED,
    BLOCKED,
    REVIEWING,
    STALE,
    UNKNOWN,
)
ALL_STATES = FRESHNESS_STATES

REASON_FRESH_EVIDENCE = "fresh_evidence_within_active_ttl"
REASON_FRESH_EVIDENCE_CLOCK_SKEW = "fresh_evidence_future_timestamp_clock_skew"
REASON_EVIDENCE_OLDER_THAN_ACTIVE = "evidence_older_than_active_ttl"
REASON_EVIDENCE_OLDER_THAN_STALE = "evidence_older_than_stale_ttl"
REASON_NO_CURRENT_ASSIGNMENT = "no_current_assignment"
REASON_PENDING_TASK = "pending_task"
REASON_PENDING_WAVE_DEPS = "pending_wave_awaiting_dependencies"
REASON_REQUESTED_APPROVAL = "requested_human_approval"
REASON_TASK_COMPLETED = "task_completed_no_pending_gate"
REASON_TASK_FAILED = "task_failed"
REASON_TASK_BLOCKED = "task_blocked"
REASON_MODEL_MISMATCH = "model_verification_mismatch"
REASON_OPEN_VIOLATION = "open_model_lock_violation"
REASON_PROJECT_STAGE_REVIEW = "project_stage_review"
REASON_COMPLETED_PENDING_GATES = "completed_task_pending_required_review_gates"
REASON_MISSING_SESSION = "missing_session_id"
REASON_MISSING_TIMESTAMP = "missing_or_invalid_evidence_timestamp"
REASON_UNINTERPRETABLE = "uninterpretable_state"

REVIEW_STAGES = frozenset({"PLAN_REVIEW", "FINAL_REVIEW"})
STATUS_PENDING = "PENDING"
STATUS_IN_PROGRESS = "IN_PROGRESS"
STATUS_COMPLETED = "COMPLETED"
STATUS_FAILED = "FAILED"
STATUS_BLOCKED = "BLOCKED"
KNOWN_TASK_STATUSES = frozenset(
    {STATUS_PENDING, STATUS_IN_PROGRESS, STATUS_COMPLETED, STATUS_FAILED, STATUS_BLOCKED}
)

DEFAULT_ACTIVE_TTL_SECONDS = FRESHNESS_THRESHOLDS["active_ttl_seconds"]
DEFAULT_STALE_TTL_SECONDS = FRESHNESS_THRESHOLDS["stale_ttl_seconds"]


# --------------------------------------------------------------------------- timestamps / thresholds


def parse_utc_timestamp(value: Any) -> datetime | None:
    """Parse an ISO-8601/UTC timestamp into an aware UTC datetime or ``None``.

    Accepts ``datetime`` objects and ISO-8601 strings (including a trailing
    ``Z``/``z``).  Naive values are interpreted as UTC; aware values are
    converted to UTC.  Numbers, booleans, empty strings and unparseable values
    return ``None`` so evidence aggregation can ignore them individually.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def format_utc_timestamp(value: datetime | None) -> str | None:
    """Normalize an aware/naive datetime to ISO-8601 UTC with ``+00:00``."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def normalize_thresholds(thresholds: Any = None) -> dict[str, int | float]:
    """Validate/normalize freshness TTL thresholds without mutating input."""
    result: dict[str, int | float] = {
        "active_ttl_seconds": DEFAULT_ACTIVE_TTL_SECONDS,
        "stale_ttl_seconds": DEFAULT_STALE_TTL_SECONDS,
    }
    if thresholds is None:
        return result
    if not isinstance(thresholds, Mapping):
        raise ValueError("thresholds must be a mapping")
    for key in ("active_ttl_seconds", "stale_ttl_seconds"):
        if key not in thresholds or thresholds[key] is None:
            continue
        value = thresholds[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        if not math.isfinite(float(value)) or value < 0:
            raise ValueError(f"{key} must be finite and non-negative")
        result[key] = value
    if result["active_ttl_seconds"] > result["stale_ttl_seconds"]:
        raise ValueError("active_ttl_seconds must be <= stale_ttl_seconds")
    return result


def resolve_now(now: Any = None) -> datetime:
    """Resolve an injected clock value (datetime, ISO string or callable) to UTC.

    When ``now`` is omitted the ``dashboard.config.utc_now`` seam is used; the
    classifier never calls ``datetime.now`` directly.
    """
    value = now
    if value is None:
        value = utc_now()
    elif callable(value):
        value = value()
    parsed = parse_utc_timestamp(value)
    if parsed is None:
        raise ValueError("now must be a UTC datetime, ISO timestamp or clock callable")
    return parsed


# --------------------------------------------------------------------------- snapshot / index access


def _state_of(snapshot: Any) -> Mapping[str, Any]:
    if isinstance(snapshot, Mapping):
        inner = snapshot.get("state")
        if isinstance(inner, Mapping):
            return inner
        return snapshot
    state = getattr(snapshot, "state", None)
    return state if isinstance(state, Mapping) else {}


def _config_of(snapshot: Any) -> Mapping[str, Any]:
    if isinstance(snapshot, Mapping):
        config = snapshot.get("config")
        return config if isinstance(config, Mapping) else {}
    config = getattr(snapshot, "config", None)
    return config if isinstance(config, Mapping) else {}


def _effective_index(snapshot: Any, index: Any) -> Any:
    if index is not None:
        return index
    if isinstance(snapshot, Mapping):
        return snapshot.get("index")
    return getattr(snapshot, "index", None)


def _records(value: Any) -> list[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        return [item for item in value.values() if isinstance(item, Mapping)]
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [item for item in value if isinstance(item, Mapping)]
    return []


def _lock_section(state: Mapping[str, Any], key: str) -> list[Mapping[str, Any]]:
    project = state.get("project")
    lock = project.get("model_lock") if isinstance(project, Mapping) else None
    values = lock.get(key) if isinstance(lock, Mapping) else None
    if not isinstance(values, list):
        values = state.get(key)
    if not isinstance(values, list):
        return []
    return [item for item in values if isinstance(item, Mapping)]


def _record_has_task(record: Any, task_id: str) -> bool:
    if not isinstance(record, Mapping):
        return False
    for key in ("task_id", "task"):
        if record.get(key) == task_id:
            return True
    task_ids = record.get("task_ids")
    if isinstance(task_ids, Sequence) and not isinstance(task_ids, (str, bytes, bytearray)):
        return task_id in task_ids
    return False


def _indexed_records(index: Any, attr: str, task_id: str) -> list[Mapping[str, Any]] | None:
    """Return indexed records for ``task_id`` or ``None`` when no index given."""
    if index is None:
        return None
    if isinstance(index, Mapping):
        mapping = index.get(attr)
    else:
        mapping = getattr(index, attr, None)
    if not isinstance(mapping, Mapping):
        return []
    values = mapping.get(task_id)
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray)):
        return []
    return [item for item in values if isinstance(item, Mapping)]


def _history_for_task(state: Mapping[str, Any], index: Any, task_id: str) -> list[Mapping[str, Any]]:
    indexed = _indexed_records(index, "history_by_task", task_id)
    if indexed is not None:
        return indexed
    return [
        event
        for event in _records(state.get("history"))
        if _record_has_task(event.get("details"), task_id)
    ]


def _observations_for_task(
    state: Mapping[str, Any], index: Any, task_id: str
) -> list[Mapping[str, Any]]:
    indexed = _indexed_records(index, "observations_by_task", task_id)
    if indexed is not None:
        return indexed
    return [
        observation
        for observation in _lock_section(state, "runtime_observations")
        if _record_has_task(observation, task_id)
    ]


def _delegation_checks_for_task(
    state: Mapping[str, Any], index: Any, task_id: str
) -> list[Mapping[str, Any]]:
    indexed = _indexed_records(index, "delegation_checks_by_task", task_id)
    if indexed is not None:
        return indexed
    return [
        check
        for check in _lock_section(state, "delegation_checks")
        if _record_has_task(check, task_id)
    ]


# --------------------------------------------------------------------------- evidence aggregation


def _max_timestamp(values: Sequence[datetime]) -> datetime | None:
    return max(values) if values else None


def _project_updated_at(state: Mapping[str, Any]) -> datetime | None:
    project = state.get("project")
    if isinstance(project, Mapping):
        parsed = parse_utc_timestamp(project.get("updated_at"))
        if parsed is not None:
            return parsed
    return parse_utc_timestamp(state.get("updated_at"))


def _corroborating_timestamps(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    index: Any,
    task_id: str,
) -> list[datetime]:
    """Five-source corroborating evidence timestamps for an IN_PROGRESS task."""
    values: list[datetime] = []

    def add(value: Any) -> None:
        parsed = parse_utc_timestamp(value)
        if parsed is not None:
            values.append(parsed)

    add(_project_updated_at(state))
    add(task.get("started_at"))
    for event in _history_for_task(state, index, task_id):
        add(event.get("at"))
    for observation in _observations_for_task(state, index, task_id):
        add(observation.get("observed_at"))
    for check in _delegation_checks_for_task(state, index, task_id):
        add(check.get("at"))
    return values


def _task_local_timestamps(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    index: Any,
    task_id: str,
) -> list[datetime]:
    """Task-attributable evidence timestamps (excludes project updated_at)."""
    values: list[datetime] = []

    def add(value: Any) -> None:
        parsed = parse_utc_timestamp(value)
        if parsed is not None:
            values.append(parsed)

    add(task.get("started_at"))
    add(task.get("completed_at"))
    failure = task.get("failure")
    if isinstance(failure, Mapping):
        add(failure.get("at"))
    for event in _history_for_task(state, index, task_id):
        add(event.get("at"))
    for observation in _observations_for_task(state, index, task_id):
        add(observation.get("observed_at"))
    for check in _delegation_checks_for_task(state, index, task_id):
        add(check.get("at"))
    return values


def _completed_evidence(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    index: Any,
    task_id: str,
) -> datetime | None:
    completed = parse_utc_timestamp(task.get("completed_at"))
    if completed is not None:
        started = parse_utc_timestamp(task.get("started_at"))
        if started is not None and started > completed:
            return started
        return completed
    return _max_timestamp(_task_local_timestamps(state, task, index, task_id))


def _evidence_for_status(
    state: Mapping[str, Any],
    task: Mapping[str, Any],
    index: Any,
    task_id: str,
    status: str,
) -> datetime | None:
    if status == STATUS_PENDING:
        return None
    if status == STATUS_IN_PROGRESS:
        return _max_timestamp(_corroborating_timestamps(state, task, index, task_id))
    if status == STATUS_COMPLETED:
        return _completed_evidence(state, task, index, task_id)
    return _max_timestamp(_task_local_timestamps(state, task, index, task_id))


# --------------------------------------------------------------------------- rule helpers


def _open_violation_applies(
    state: Mapping[str, Any], task: Mapping[str, Any], task_id: str
) -> bool:
    task_session = task.get("session_id")
    for violation in _lock_section(state, "violations"):
        if violation.get("status") != "OPEN":
            continue
        if violation.get("task_id") == task_id:
            return True
        violation_session = violation.get("session_id")
        if (
            isinstance(violation_session, str)
            and violation_session
            and isinstance(task_session, str)
            and task_session
            and violation_session == task_session
        ):
            return True
    return False


def _wave_record(state: Mapping[str, Any], wave_id: str) -> Mapping[str, Any] | None:
    waves = state.get("waves")
    if isinstance(waves, Mapping):
        wave = waves.get(wave_id)
        return wave if isinstance(wave, Mapping) else None
    if isinstance(waves, Sequence) and not isinstance(waves, (str, bytes, bytearray)):
        for wave in waves:
            if isinstance(wave, Mapping) and wave.get("id") == wave_id:
                return wave
    return None


def _wave_pending_awaiting_dependencies(state: Mapping[str, Any], task: Mapping[str, Any]) -> bool:
    wave_id = task.get("wave")
    if not isinstance(wave_id, str) or not wave_id:
        return False
    wave = _wave_record(state, wave_id)
    if wave is None or wave.get("status") != "PENDING":
        return False
    depends_on = wave.get("depends_on")
    if not isinstance(depends_on, Sequence) or isinstance(depends_on, (str, bytes, bytearray)):
        return False
    dependencies = [dep for dep in depends_on if isinstance(dep, str) and dep]
    if not dependencies:
        return False
    for dep_id in dependencies:
        dep = _wave_record(state, dep_id)
        if dep is None or dep.get("status") != "ACCEPTED":
            return True
    return False


def _has_requested_approval(state: Mapping[str, Any]) -> bool:
    return any(
        approval.get("status") == "REQUESTED" for approval in _records(state.get("approvals"))
    )


def _pending_required_gates(
    gates_provider: Any,
    state: Mapping[str, Any],
    wave_id: str,
    config: Mapping[str, Any],
    gate_summary: Any,
) -> bool:
    provider = gates_provider if gates_provider is not None else gates
    pending_fn = getattr(provider, "wave_has_pending_required_gates", None)
    if not callable(pending_fn):
        pending_fn = getattr(provider, "has_pending_required_gates", None)
    if not callable(pending_fn):
        if callable(provider):
            pending_fn = provider
        else:
            raise TypeError(
                "gates_provider must expose wave_has_pending_required_gates or be callable"
            )
    if gate_summary is None:
        return bool(pending_fn(state, wave_id, config))
    return bool(pending_fn(state, wave_id, config, gate_summary))


def _precomputed_gate_summary(
    snapshot: Any,
    state: Mapping[str, Any],
    config: Mapping[str, Any],
    gates_provider: Any,
) -> Any:
    if isinstance(snapshot, Mapping):
        attached = snapshot.get("gate_summary")
    else:
        attached = getattr(snapshot, "gate_summary", None)
    if attached is not None:
        return attached
    provider = gates_provider if gates_provider is not None else gates
    summarize_fn = getattr(provider, "summarize_gates", None)
    if callable(summarize_fn):
        return summarize_fn(state, config)
    return None


# --------------------------------------------------------------------------- classification


def _result(
    state: str,
    reason: str,
    evidence: datetime | None,
    thresholds: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "state": state,
        "reason": reason,
        "evidence_at": format_utc_timestamp(evidence),
        "thresholds": dict(thresholds),
    }


def _classify(
    snapshot: Any,
    task: Any,
    index: Any,
    gates_provider: Any,
    now_dt: datetime,
    thresholds_norm: Mapping[str, Any],
    *,
    gate_summary: Any = None,
) -> dict[str, Any]:
    state = _state_of(snapshot)
    config = _config_of(snapshot)
    effective_index = _effective_index(snapshot, index)

    # Rule 1 / fallback: uninterpretable task records.
    if not isinstance(task, Mapping):
        return _result(UNKNOWN, REASON_UNINTERPRETABLE, None, thresholds_norm)

    task_id = task.get("id")
    if not isinstance(task_id, str) or not task_id.strip():
        return _result(UNKNOWN, REASON_UNINTERPRETABLE, None, thresholds_norm)

    status = task.get("status")
    if not isinstance(status, str) or not status.strip():
        evidence = _max_timestamp(
            _task_local_timestamps(state, task, effective_index, task_id)
        )
        return _result(UNKNOWN, REASON_UNINTERPRETABLE, evidence, thresholds_norm)

    evidence = _evidence_for_status(state, task, effective_index, task_id, status)

    # Rule 2: FAILED.
    if status == STATUS_FAILED:
        return _result(FAILED, REASON_TASK_FAILED, evidence, thresholds_norm)

    # Rule 3: BLOCKED (task status, model mismatch, open model-lock violation).
    if status == STATUS_BLOCKED:
        return _result(BLOCKED, REASON_TASK_BLOCKED, evidence, thresholds_norm)
    if task.get("model_verification") == "MISMATCH":
        return _result(BLOCKED, REASON_MODEL_MISMATCH, evidence, thresholds_norm)
    if _open_violation_applies(state, task, task_id):
        return _result(BLOCKED, REASON_OPEN_VIOLATION, evidence, thresholds_norm)

    # Rule 4: REVIEWING (project stage or completed task with pending gates).
    stage = state.get("stage")
    if isinstance(stage, str) and stage in REVIEW_STAGES:
        return _result(REVIEWING, REASON_PROJECT_STAGE_REVIEW, evidence, thresholds_norm)

    if status == STATUS_COMPLETED:
        wave_id = task.get("wave")
        if not isinstance(wave_id, str) or not wave_id:
            return _result(UNKNOWN, REASON_UNINTERPRETABLE, evidence, thresholds_norm)
        if _pending_required_gates(
            gates_provider, state, wave_id, config, gate_summary
        ):
            return _result(
                REVIEWING, REASON_COMPLETED_PENDING_GATES, evidence, thresholds_norm
            )
        # Rule 5: COMPLETED.
        return _result(COMPLETED, REASON_TASK_COMPLETED, evidence, thresholds_norm)

    # Rule 6: WAITING (pending task, pending wave awaiting deps, requested approval).
    if status == STATUS_PENDING:
        return _result(WAITING, REASON_PENDING_TASK, evidence, thresholds_norm)
    if _wave_pending_awaiting_dependencies(state, task):
        return _result(
            WAITING, REASON_PENDING_WAVE_DEPS, evidence, thresholds_norm
        )
    if _has_requested_approval(state):
        return _result(WAITING, REASON_REQUESTED_APPROVAL, evidence, thresholds_norm)

    # Rule 7: IN_PROGRESS sub-rules (strict order).
    if status == STATUS_IN_PROGRESS:
        session_id = task.get("session_id")
        if not isinstance(session_id, str) or not session_id.strip():
            return _result(UNKNOWN, REASON_MISSING_SESSION, evidence, thresholds_norm)
        agent = task.get("agent")
        if not isinstance(agent, str) or not agent.strip():
            return _result(IDLE, REASON_NO_CURRENT_ASSIGNMENT, evidence, thresholds_norm)
        if evidence is None:
            return _result(UNKNOWN, REASON_MISSING_TIMESTAMP, None, thresholds_norm)
        age_seconds = (now_dt - evidence).total_seconds()
        if age_seconds <= thresholds_norm["active_ttl_seconds"]:
            reason = (
                REASON_FRESH_EVIDENCE_CLOCK_SKEW
                if age_seconds < 0
                else REASON_FRESH_EVIDENCE
            )
            return _result(ACTIVE, reason, evidence, thresholds_norm)
        if age_seconds <= thresholds_norm["stale_ttl_seconds"]:
            return _result(
                IDLE, REASON_EVIDENCE_OLDER_THAN_ACTIVE, evidence, thresholds_norm
            )
        return _result(
            STALE, REASON_EVIDENCE_OLDER_THAN_STALE, evidence, thresholds_norm
        )

    # Rule 8: fallback UNKNOWN for unrecognized statuses.
    return _result(UNKNOWN, REASON_UNINTERPRETABLE, evidence, thresholds_norm)


def classify_freshness(
    snapshot: Any,
    task: Any,
    index: Any,
    gates_provider: Any = None,
    now: Any = None,
    thresholds: Any = None,
    *,
    gate_summary: Any = None,
) -> dict[str, Any]:
    """Classify one task into exactly one of the nine freshness states.

    Returns ``{state, reason, evidence_at, thresholds}``.  ``gate_summary`` is
    an optional precomputed ``gates.summarize_gates`` output used by the
    batch/summary helpers to avoid recomputing gate scopes per task.
    """
    thresholds_norm = normalize_thresholds(thresholds)
    now_dt = resolve_now(now)
    return _classify(
        snapshot,
        task,
        index,
        gates_provider,
        now_dt,
        thresholds_norm,
        gate_summary=gate_summary,
    )


def _iter_state_tasks(state: Mapping[str, Any]) -> list[tuple[str, Any]]:
    tasks = state.get("tasks")
    if isinstance(tasks, Mapping):
        keys = sorted(key for key in tasks.keys() if isinstance(key, str))
        return [(key, tasks[key]) for key in keys]
    if isinstance(tasks, Sequence) and not isinstance(tasks, (str, bytes, bytearray)):
        items: list[tuple[str, Any]] = []
        for task in tasks:
            if isinstance(task, Mapping) and isinstance(task.get("id"), str):
                items.append((task["id"], task))
        return sorted(items, key=lambda pair: pair[0])
    return []


def classify_tasks(
    snapshot: Any,
    index: Any = None,
    gates_provider: Any = None,
    now: Any = None,
    thresholds: Any = None,
) -> dict[str, dict[str, Any]]:
    """Classify every canonical task in the snapshot deterministically by task id."""
    thresholds_norm = normalize_thresholds(thresholds)
    now_dt = resolve_now(now)
    state = _state_of(snapshot)
    config = _config_of(snapshot)
    effective_index = _effective_index(snapshot, index)
    gate_summary = _precomputed_gate_summary(snapshot, state, config, gates_provider)
    results: dict[str, dict[str, Any]] = {}
    for task_id, task in _iter_state_tasks(state):
        results[task_id] = _classify(
            snapshot,
            task,
            effective_index,
            gates_provider,
            now_dt,
            thresholds_norm,
            gate_summary=gate_summary,
        )
    return results


def summarize_freshness(
    snapshot: Any,
    index: Any = None,
    gates_provider: Any = None,
    now: Any = None,
    thresholds: Any = None,
) -> dict[str, Any]:
    """Return the project freshness summary with all nine state counts."""
    thresholds_norm = normalize_thresholds(thresholds)
    now_dt = resolve_now(now)
    classified = classify_tasks(
        snapshot, index, gates_provider, now_dt, thresholds_norm
    )
    counts = {state: 0 for state in FRESHNESS_STATES}
    for result in classified.values():
        state = result.get("state")
        if state in counts:
            counts[state] += 1
    return {
        "evaluated_at": format_utc_timestamp(now_dt),
        "thresholds": dict(thresholds_norm),
        "total_tasks": len(classified),
        "counts": counts,
    }


# --------------------------------------------------------------------------- aliases / exports

classify_task = classify_freshness
classify_task_freshness = classify_freshness
task_freshness = classify_freshness
classify_project_tasks = classify_tasks
classify_project_freshness = summarize_freshness
freshness_summary = summarize_freshness
project_freshness = summarize_freshness
project_freshness_summary = summarize_freshness

__all__ = [
    "ACTIVE",
    "ALL_STATES",
    "BLOCKED",
    "COMPLETED",
    "DEFAULT_ACTIVE_TTL_SECONDS",
    "DEFAULT_STALE_TTL_SECONDS",
    "FAILED",
    "FRESHNESS_STATES",
    "IDLE",
    "KNOWN_TASK_STATUSES",
    "REASON_COMPLETED_PENDING_GATES",
    "REASON_EVIDENCE_OLDER_THAN_ACTIVE",
    "REASON_EVIDENCE_OLDER_THAN_STALE",
    "REASON_FRESH_EVIDENCE",
    "REASON_FRESH_EVIDENCE_CLOCK_SKEW",
    "REASON_MISSING_SESSION",
    "REASON_MISSING_TIMESTAMP",
    "REASON_MODEL_MISMATCH",
    "REASON_NO_CURRENT_ASSIGNMENT",
    "REASON_OPEN_VIOLATION",
    "REASON_PENDING_TASK",
    "REASON_PENDING_WAVE_DEPS",
    "REASON_PROJECT_STAGE_REVIEW",
    "REASON_REQUESTED_APPROVAL",
    "REASON_TASK_BLOCKED",
    "REASON_TASK_COMPLETED",
    "REASON_TASK_FAILED",
    "REASON_UNINTERPRETABLE",
    "REVIEWING",
    "REVIEW_STAGES",
    "STALE",
    "STATUS_BLOCKED",
    "STATUS_COMPLETED",
    "STATUS_FAILED",
    "STATUS_IN_PROGRESS",
    "STATUS_PENDING",
    "UNKNOWN",
    "WAITING",
    "classify_freshness",
    "classify_project_freshness",
    "classify_project_tasks",
    "classify_task",
    "classify_task_freshness",
    "classify_tasks",
    "format_utc_timestamp",
    "freshness_summary",
    "normalize_thresholds",
    "parse_utc_timestamp",
    "project_freshness",
    "project_freshness_summary",
    "resolve_now",
    "summarize_freshness",
    "task_freshness",
]
