"""Pure, derived review-gate summarization for the dashboard.

This module is the single helper for review-gate scoping and effective open
blocking finding semantics.  It mirrors the read-only gate rules enforced by
``orchestration/orchctl.py`` without mutating state or duplicating lifecycle
enforcement:

* Planning dimensions/reviews are scoped to ``phase == "planning"`` and the
  current ``state.plan_version``.  Effective open blocking findings are global
  (every review in state, regardless of phase or scope).
* Execution dimensions/reviews are scoped to ``phase == "execution"`` for one
  wave and its current ``wave.generation``.  Effective open blocking findings
  are wave-id-wide across all generations (``review.wave == wave_id``).
* Final dimensions/reviews are scoped to ``phase == "final"`` and the current
  ``state.final_round``.  Effective open blocking findings are global.
* Blocking severities and required dimensions come from the project config
  snapshot (with safe canonical defaults when a key is absent).

Outputs are labeled derived, carry a note that ``orchctl`` remains the
authoritative gate enforcer, and redact finding projections so full session
identifiers, token data and absolute filesystem paths never leave the module.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .redaction import redact

# --------------------------------------------------------------------------- labels / constants
AUTHORITY_NOTE = (
    "Derived view; authoritative gate enforcement remains in orchestration/orchctl.py."
)
DERIVED = True
AUTHORITATIVE = False

SCOPE_PLANNING = "planning"
SCOPE_EXECUTION = "execution"
SCOPE_FINAL = "final"
REVIEW_SCOPES = (SCOPE_PLANNING, SCOPE_EXECUTION, SCOPE_FINAL)

EFFECTIVE_SCOPE_GLOBAL = "global"
EFFECTIVE_SCOPE_WAVE_WIDE = "wave_id_wide_across_generations"

BLOCKING_SEVERITIES_DEFAULT = ("Blocker", "High", "Mid")
DEFAULT_PLAN_REQUIRED_DIMENSIONS = (
    "architecture",
    "feasibility",
    "security",
    "performance",
    "maintainability",
    "testing",
    "execution-parallelism",
    "ux-ui",
)
DEFAULT_WAVE_REQUIRED_DIMENSIONS = ("code", "testing", "security")
DEFAULT_FINAL_REQUIRED_DIMENSIONS = ("user_acceptance",)

_REQUIRED_DIMENSION_KEYS = {
    SCOPE_PLANNING: "plan_required_review_dimensions",
    SCOPE_EXECUTION: "wave_required_review_dimensions",
    SCOPE_FINAL: "final_required_review_dimensions",
}
_REQUIRED_DIMENSION_DEFAULTS = {
    SCOPE_PLANNING: DEFAULT_PLAN_REQUIRED_DIMENSIONS,
    SCOPE_EXECUTION: DEFAULT_WAVE_REQUIRED_DIMENSIONS,
    SCOPE_FINAL: DEFAULT_FINAL_REQUIRED_DIMENSIONS,
}
_FINDING_PROJECTION_FIELDS = (
    "id",
    "review_id",
    "severity",
    "status",
    "component",
    "description",
)


# --------------------------------------------------------------------------- basic coercions


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _quality(config: Any) -> dict[str, Any]:
    return _as_dict(_as_dict(config).get("quality"))


def _dedupe_strings(values: Iterable[Any]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        if isinstance(value, str) and value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


# --------------------------------------------------------------------------- config helpers


def blocking_severities(config: Any) -> list[str]:
    """Return configured blocking severities in configuration order.

    Mirrors ``orchctl.blocking_severities``: when the config omits the key the
    canonical default ``["Blocker", "High", "Mid"]`` is used.
    """
    raw = _quality(config).get("blocking_severities")
    if isinstance(raw, (list, tuple)):
        severities = _dedupe_strings(raw)
        if severities:
            return severities
        # An explicit empty list configures no blocking severities.
        return []
    return list(BLOCKING_SEVERITIES_DEFAULT)


def required_dimensions(config: Any, scope: str) -> list[str]:
    """Return required review dimensions for ``scope`` from project config."""
    if scope not in _REQUIRED_DIMENSION_KEYS:
        raise ValueError(f"unknown gate scope: {scope!r}")
    raw = _quality(config).get(_REQUIRED_DIMENSION_KEYS[scope])
    if isinstance(raw, (list, tuple)):
        return _dedupe_strings(raw)
    return list(_REQUIRED_DIMENSION_DEFAULTS[scope])


def wave_generation(state: Any, wave_id: str) -> Any:
    """Return the canonical generation for ``wave_id`` (or ``None`` if absent)."""
    waves = _as_dict(state).get("waves")
    wave: Any = None
    if isinstance(waves, Mapping):
        wave = waves.get(wave_id)
    elif isinstance(waves, list):
        for item in waves:
            if isinstance(item, Mapping) and item.get("id") == wave_id:
                wave = item
                break
    if isinstance(wave, Mapping):
        return wave.get("generation")
    return None


def _wave_order(state: Any) -> list[str]:
    state_dict = _as_dict(state)
    raw = state_dict.get("wave_order")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, str)]
    waves = state_dict.get("waves")
    if isinstance(waves, Mapping):
        return [str(key) for key in waves.keys()]
    if isinstance(waves, list):
        return [
            str(item.get("id"))
            for item in waves
            if isinstance(item, Mapping) and isinstance(item.get("id"), str)
        ]
    return []


# --------------------------------------------------------------------------- review selection


def _reviews(state: Any) -> list[dict[str, Any]]:
    return [
        review
        for review in _as_list(_as_dict(state).get("reviews"))
        if isinstance(review, dict)
    ]


def _review_sort_key(review: Mapping[str, Any]) -> tuple[str, str]:
    return (str(review.get("created_at") or ""), str(review.get("id") or ""))


def _review_id(review: Mapping[str, Any]) -> str:
    value = review.get("id")
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _plan_version(state: Any) -> Any:
    state_dict = _as_dict(state)
    return state_dict.get("plan_version", 0)


def _final_round(state: Any) -> Any:
    state_dict = _as_dict(state)
    return state_dict.get("final_round", 0)


def _matches_planning_scope(review: Mapping[str, Any], state: Any) -> bool:
    return (
        review.get("phase") == SCOPE_PLANNING
        and review.get("plan_version") == _plan_version(state)
    )


def _matches_execution_scope(
    review: Mapping[str, Any], state: Any, wave_id: str
) -> bool:
    return (
        review.get("phase") == SCOPE_EXECUTION
        and review.get("wave") == wave_id
        and review.get("wave_generation") == wave_generation(state, wave_id)
    )


def _matches_final_scope(review: Mapping[str, Any], state: Any) -> bool:
    return (
        review.get("phase") == SCOPE_FINAL
        and review.get("round") == _final_round(state)
    )


def scoped_reviews(
    state: Any, scope: str, wave_id: str | None = None
) -> list[dict[str, Any]]:
    """Return canonical reviews matching the dimension scope for ``scope``.

    Results are deterministically sorted by ``(created_at, id)``.
    """
    if scope == SCOPE_PLANNING:
        selected = [r for r in _reviews(state) if _matches_planning_scope(r, state)]
    elif scope == SCOPE_EXECUTION:
        if not isinstance(wave_id, str) or not wave_id:
            raise ValueError("wave_id is required for execution gate scope")
        selected = [
            r for r in _reviews(state) if _matches_execution_scope(r, state, wave_id)
        ]
    elif scope == SCOPE_FINAL:
        selected = [r for r in _reviews(state) if _matches_final_scope(r, state)]
    else:
        raise ValueError(f"unknown gate scope: {scope!r}")
    return sorted(selected, key=_review_sort_key)


def _effective_reviews(
    state: Any, scope: str, wave_id: str | None = None
) -> list[dict[str, Any]]:
    """Return reviews in the effective open-blocking-finding scope."""
    if scope in (SCOPE_PLANNING, SCOPE_FINAL):
        return _reviews(state)
    if scope == SCOPE_EXECUTION:
        if not isinstance(wave_id, str) or not wave_id:
            raise ValueError("wave_id is required for execution gate scope")
        # Wave-id-wide across generations and phases, matching orchctl wave-accept.
        return [r for r in _reviews(state) if r.get("wave") == wave_id]
    raise ValueError(f"unknown gate scope: {scope!r}")


# --------------------------------------------------------------------------- findings / projections


def _redacted_finding(
    review: Mapping[str, Any], finding: Mapping[str, Any]
) -> dict[str, Any]:
    review_id = finding.get("review_id")
    if review_id is None:
        review_id = review.get("id")
    raw = {
        "id": finding.get("id"),
        "review_id": review_id,
        "severity": finding.get("severity"),
        "status": finding.get("status"),
        "component": finding.get("component"),
        "description": finding.get("description"),
    }
    redacted = redact(raw)
    # Keep the documented projection fields present even if redaction drops a
    # sensitive key; all values are strings/None for deterministic consumers.
    if not isinstance(redacted, dict):
        redacted = {}
    return {field: redacted.get(field) for field in _FINDING_PROJECTION_FIELDS}


def _finding_sort_key(finding: Mapping[str, Any]) -> tuple[str, str]:
    return (str(finding.get("id") or ""), str(finding.get("review_id") or ""))


def open_findings_for_reviews(
    reviews: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Return redacted OPEN findings from ``reviews`` sorted by finding id."""
    projections: list[dict[str, Any]] = []
    for review in reviews:
        for finding in _as_list(review.get("findings")):
            if not isinstance(finding, dict):
                continue
            if finding.get("status") != "OPEN":
                continue
            projections.append(_redacted_finding(review, finding))
    return sorted(projections, key=_finding_sort_key)


def _blocking_open_findings(
    reviews: Sequence[Mapping[str, Any]], severities: set[str]
) -> list[dict[str, Any]]:
    if not severities:
        return []
    projections: list[dict[str, Any]] = []
    for review in reviews:
        for finding in _as_list(review.get("findings")):
            if not isinstance(finding, dict):
                continue
            if finding.get("status") != "OPEN":
                continue
            if finding.get("severity") not in severities:
                continue
            projections.append(_redacted_finding(review, finding))
    return sorted(projections, key=_finding_sort_key)


def effective_open_blocking_findings(
    state: Any,
    config: Any,
    scope: str = SCOPE_PLANNING,
    wave_id: str | None = None,
) -> list[dict[str, Any]]:
    """Return redacted OPEN blocking findings in the effective scope.

    Planning/final use all reviews in state (global).  Execution uses all
    reviews whose ``wave`` equals ``wave_id`` regardless of generation.
    """
    return _blocking_open_findings(
        _effective_reviews(state, scope, wave_id),
        set(blocking_severities(config)),
    )


# --------------------------------------------------------------------------- gate summaries


def _build_gate_summary(
    state: Any,
    config: Any,
    *,
    scope: str,
    wave_id: str | None,
    required: Sequence[str],
    scoped: Sequence[Mapping[str, Any]],
    effective_reviews: Sequence[Mapping[str, Any]],
    effective_scope: str,
) -> dict[str, Any]:
    scoped_sorted = sorted(scoped, key=_review_sort_key)

    # Required dimensions first (preserving config order), then any additional
    # dimensions that have scoped reviews, sorted for deterministic output.
    dimension_names: list[str] = []
    seen_dims: set[str] = set()
    for dim in required:
        if dim not in seen_dims:
            dimension_names.append(dim)
            seen_dims.add(dim)
    extra_dims = sorted(
        {
            review.get("dimension")
            for review in scoped_sorted
            if isinstance(review.get("dimension"), str)
            and review.get("dimension")
            and review.get("dimension") not in seen_dims
        }
    )
    dimension_names.extend(extra_dims)

    dimensions: dict[str, dict[str, Any]] = {}
    for dim in dimension_names:
        dim_reviews = [r for r in scoped_sorted if r.get("dimension") == dim]
        if any(r.get("verdict") == "PASS" for r in dim_reviews):
            verdict = "PASS"
        elif any(r.get("verdict") == "FAIL" for r in dim_reviews):
            verdict = "FAIL"
        else:
            verdict = "MISSING"
        review_ids = [
            _review_id(r) for r in dim_reviews if r.get("id") is not None
        ]
        dimensions[dim] = {"verdict": verdict, "review_ids": review_ids}

    present = sorted(
        dim for dim in dimension_names if dimensions[dim]["verdict"] == "PASS"
    )
    missing = [
        dim
        for dim in required
        if dim not in dimensions or dimensions[dim]["verdict"] == "MISSING"
    ]
    failed = sorted(
        dim
        for dim in required
        if dim in dimensions and dimensions[dim]["verdict"] == "FAIL"
    )

    scoped_open = open_findings_for_reviews(scoped_sorted)
    effective_blocking = _blocking_open_findings(
        effective_reviews, set(blocking_severities(config))
    )

    all_required_pass = all(
        dimensions.get(dim, {}).get("verdict") == "PASS" for dim in required
    )
    if failed or effective_blocking:
        gate_status = "FAIL"
    elif all_required_pass:
        gate_status = "PASS"
    else:
        gate_status = "PENDING"

    plan_version = _plan_version(state)
    if scope == SCOPE_PLANNING:
        summary_plan_version = plan_version
        summary_wave: str | None = None
        summary_generation: Any = None
        summary_round: Any = None
    elif scope == SCOPE_EXECUTION:
        summary_plan_version = plan_version
        summary_wave = wave_id
        summary_generation = wave_generation(state, wave_id) if wave_id else None
        summary_round = None
    else:
        summary_plan_version = plan_version
        summary_wave = None
        summary_generation = None
        summary_round = _final_round(state)

    return {
        "scope": scope,
        "plan_version": summary_plan_version,
        "wave": summary_wave,
        "wave_generation": summary_generation,
        "round": summary_round,
        "required_dimensions": list(required),
        "dimensions": dimensions,
        "present_dimensions": present,
        "missing_dimensions": missing,
        "failed_dimensions": failed,
        "gate_status": gate_status,
        "scoped_review_ids": [
            _review_id(review)
            for review in scoped_sorted
            if review.get("id") is not None
        ],
        "scoped_open_findings": scoped_open,
        "scoped_open_findings_count": len(scoped_open),
        "effective_open_blocking_findings": effective_blocking,
        "effective_open_blocking_findings_count": len(effective_blocking),
        "effective_scope": effective_scope,
        "derived": DERIVED,
        "authoritative": AUTHORITATIVE,
        "authority_note": AUTHORITY_NOTE,
    }


def planning_gate_summary(state: Any, config: Any) -> dict[str, Any]:
    """Summarize the current plan-version review gate."""
    return _build_gate_summary(
        state,
        config,
        scope=SCOPE_PLANNING,
        wave_id=None,
        required=required_dimensions(config, SCOPE_PLANNING),
        scoped=scoped_reviews(state, SCOPE_PLANNING),
        effective_reviews=_effective_reviews(state, SCOPE_PLANNING),
        effective_scope=EFFECTIVE_SCOPE_GLOBAL,
    )


def execution_gate_summary(
    state: Any, wave_id: str, config: Any
) -> dict[str, Any]:
    """Summarize one wave's current-generation execution review gate."""
    return _build_gate_summary(
        state,
        config,
        scope=SCOPE_EXECUTION,
        wave_id=wave_id,
        required=required_dimensions(config, SCOPE_EXECUTION),
        scoped=scoped_reviews(state, SCOPE_EXECUTION, wave_id),
        effective_reviews=_effective_reviews(state, SCOPE_EXECUTION, wave_id),
        effective_scope=EFFECTIVE_SCOPE_WAVE_WIDE,
    )


def final_gate_summary(state: Any, config: Any) -> dict[str, Any]:
    """Summarize the current final-round acceptance review gate."""
    return _build_gate_summary(
        state,
        config,
        scope=SCOPE_FINAL,
        wave_id=None,
        required=required_dimensions(config, SCOPE_FINAL),
        scoped=scoped_reviews(state, SCOPE_FINAL),
        effective_reviews=_effective_reviews(state, SCOPE_FINAL),
        effective_scope=EFFECTIVE_SCOPE_GLOBAL,
    )


def summarize_gates(state: Any, config: Any) -> dict[str, Any]:
    """Return the full derived gate summary for all canonical scopes."""
    return {
        "planning": planning_gate_summary(state, config),
        "execution": [
            execution_gate_summary(state, wave_id, config)
            for wave_id in _wave_order(state)
        ],
        "final": final_gate_summary(state, config),
    }


def review_gate_summary(
    state: Any,
    config: Any,
    scope: str,
    wave_id: str | None = None,
) -> dict[str, Any]:
    """Dispatch to the requested gate summary scope."""
    if scope == SCOPE_PLANNING:
        return planning_gate_summary(state, config)
    if scope == SCOPE_EXECUTION:
        if not isinstance(wave_id, str) or not wave_id:
            raise ValueError("wave_id is required for execution gate scope")
        return execution_gate_summary(state, wave_id, config)
    if scope == SCOPE_FINAL:
        return final_gate_summary(state, config)
    raise ValueError(f"unknown gate scope: {scope!r}")


# --------------------------------------------------------------------------- pending-gate helper


def _extract_wave_gate_summary(
    gate_summary: Any, wave_id: str
) -> Mapping[str, Any] | None:
    if gate_summary is None:
        return None

    def as_gate(value: Any) -> Mapping[str, Any] | None:
        if not isinstance(value, Mapping):
            return None
        if "gate_status" in value or (
            "scope" in value and "required_dimensions" in value
        ):
            return value
        inner = value.get("gate_summary")
        if isinstance(inner, Mapping):
            return inner
        return None

    if isinstance(gate_summary, Mapping):
        direct = as_gate(gate_summary)
        if direct is not None and direct.get("scope") == SCOPE_EXECUTION:
            if direct.get("wave") == wave_id:
                return direct
            return None
        if "execution" in gate_summary:
            execution = gate_summary.get("execution")
            if isinstance(execution, Mapping):
                candidate = as_gate(execution.get(wave_id))
                if candidate is not None:
                    return candidate
            elif isinstance(execution, Sequence) and not isinstance(
                execution, (str, bytes, bytearray)
            ):
                for item in execution:
                    candidate = as_gate(item)
                    if candidate is not None and candidate.get("wave") == wave_id:
                        return candidate
            return None
        # Mapping wave_id -> GateScope or WaveObject-shaped mapping.
        if wave_id in gate_summary:
            return as_gate(gate_summary.get(wave_id))
        # A full summary that uses a different key name but includes scopes.
        if direct is not None:
            return direct if direct.get("wave") == wave_id else None
        return None

    if isinstance(gate_summary, Sequence) and not isinstance(
        gate_summary, (str, bytes, bytearray)
    ):
        for item in gate_summary:
            candidate = as_gate(item)
            if candidate is not None and candidate.get("wave") == wave_id:
                return candidate
        # Fall back to WaveObject entries that carry nested gate summaries.
        for item in gate_summary:
            if isinstance(item, Mapping) and item.get("id") == wave_id:
                inner = item.get("gate_summary")
                if isinstance(inner, Mapping):
                    return inner
    return None


def wave_has_pending_required_gates(
    state: Any,
    wave_id: str,
    config: Any,
    gate_summary: Any = None,
) -> bool:
    """True when a wave's current-generation required review gates are pending.

    A wave has pending required gates when its current-generation execution gate
    is not ``PASS`` (missing/failed required dimensions or effective open
    blocking findings).  Completed tasks in such a wave derive ``REVIEWING``
    freshness.  ``gate_summary`` may be a precomputed full summary, an execution
    list/mapping, or a single GateScope; passing it avoids recomputation.
    """
    extracted = _extract_wave_gate_summary(gate_summary, wave_id)
    summary = extracted if extracted is not None else execution_gate_summary(
        state, wave_id, config
    )
    status = summary.get("gate_status")
    if isinstance(status, str):
        return status != "PASS"
    # Defensive fallback for a caller-supplied partial summary.
    effective_count = summary.get("effective_open_blocking_findings_count", 0)
    failed = summary.get("failed_dimensions") or []
    missing = summary.get("missing_dimensions") or []
    required = summary.get("required_dimensions") or []
    dimensions = _as_dict(summary.get("dimensions"))
    all_required_pass = all(
        _as_dict(dimensions.get(dim)).get("verdict") == "PASS" for dim in required
    )
    return bool(effective_count or failed or missing or not all_required_pass)


# --------------------------------------------------------------------------- aliases / exports
summarize_planning_gates = planning_gate_summary
summarize_execution_gates = execution_gate_summary
summarize_final_gates = final_gate_summary
build_gate_summary = summarize_gates
gate_summary_for_scope = review_gate_summary
wave_gate_summary = execution_gate_summary
has_pending_required_gates = wave_has_pending_required_gates


__all__ = [
    "AUTHORITATIVE",
    "AUTHORITY_NOTE",
    "BLOCKING_SEVERITIES_DEFAULT",
    "DEFAULT_FINAL_REQUIRED_DIMENSIONS",
    "DEFAULT_PLAN_REQUIRED_DIMENSIONS",
    "DEFAULT_WAVE_REQUIRED_DIMENSIONS",
    "DERIVED",
    "EFFECTIVE_SCOPE_GLOBAL",
    "EFFECTIVE_SCOPE_WAVE_WIDE",
    "REVIEW_SCOPES",
    "SCOPE_EXECUTION",
    "SCOPE_FINAL",
    "SCOPE_PLANNING",
    "blocking_severities",
    "build_gate_summary",
    "effective_open_blocking_findings",
    "execution_gate_summary",
    "final_gate_summary",
    "gate_summary_for_scope",
    "has_pending_required_gates",
    "open_findings_for_reviews",
    "planning_gate_summary",
    "required_dimensions",
    "review_gate_summary",
    "scoped_reviews",
    "summarize_execution_gates",
    "summarize_final_gates",
    "summarize_gates",
    "summarize_planning_gates",
    "wave_gate_summary",
    "wave_generation",
    "wave_has_pending_required_gates",
]
