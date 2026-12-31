"""Unit and fixture tests for the nine-state freshness classifier (T-004 / FR-017).

Coverage:
* all nine freshness states with exact state/reason/evidence_at/thresholds;
* deterministic TTL boundaries (==active ACTIVE, active+1s IDLE, ==stale IDLE,
  stale+1s STALE), custom thresholds, future clock skew and injected clock;
* evidence timestamp maximum across project updated_at, task started_at,
  matching indexed history events, runtime observations and delegation checks;
* missing/invalid timestamps, timezone normalization, non-matching records;
* precedence across UNKNOWN/FAILED/BLOCKED/REVIEWING/COMPLETED/WAITING/
  IN_PROGRESS sub-rules; model MISMATCH and open model-lock violations;
* review-gate interplay exclusively through dashboard.gates;
* summary helper counts and contract keys;
* T-006 fixtures (healthy, large/scale, open-model-violation, empty-delegations,
  blockers-approvals-findings) using real read-only snapshots;
* static purity: imports gates helper, no duplicated gate scoping, no I/O or
  direct wall-clock calls.
"""
from __future__ import annotations

import ast
import copy
import shutil
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from dashboard import freshness, gates, store
from dashboard.config import DashboardConfig
from dashboard.tests import fixtures

BASE = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
DEFAULT_THRESHOLDS = {"active_ttl_seconds": 120, "stale_ttl_seconds": 600}
FIXTURE_NOW = datetime.fromisoformat(fixtures.FIXTURE_CLOCK)


def iso(seconds: int | float = 0) -> str:
    return (BASE + timedelta(seconds=seconds)).isoformat()


def _time_value(value: Any) -> Any:
    if isinstance(value, int) and not isinstance(value, bool):
        return iso(value)
    return value


def quality_config(
    *,
    wave_dims: tuple[str, ...] = ("code", "testing"),
    blocking: tuple[str, ...] = ("Blocker", "High", "Mid"),
) -> dict[str, Any]:
    return {
        "quality": {
            "plan_required_review_dimensions": ["architecture"],
            "wave_required_review_dimensions": list(wave_dims),
            "final_required_review_dimensions": ["user_acceptance"],
            "blocking_severities": list(blocking),
        }
    }


def base_state(**overrides: Any) -> dict[str, Any]:
    state: dict[str, Any] = {
        "schema_version": 1,
        "project_id": "test-project",
        "stage": "EXECUTING",
        "current_wave": "W1",
        "plan_version": 1,
        "approved_plan_version": 1,
        "final_round": 0,
        "wave_order": ["W1"],
        "waves": {
            "W1": {
                "id": "W1",
                "status": "IN_PROGRESS",
                "generation": 1,
                "depends_on": [],
                "tasks": ["T-001"],
            }
        },
        "tasks": {},
        "reviews": [],
        "history": [],
        "approvals": [],
        "blockers": [],
        "project": {
            "model_lock": {
                "model_id": "provider/model#default",
                "version": 1,
                "runtime_observations": [],
                "delegation_checks": [],
                "violations": [],
            }
        },
    }
    state.update(overrides)
    return state


def make_task(status: str, **overrides: Any) -> dict[str, Any]:
    task: dict[str, Any] = {
        "id": "T-001",
        "wave": "W1",
        "status": status,
        "agent": None,
        "agent_profile": "backend-engineer",
        "session_id": None,
        "started_at": None,
        "completed_at": None,
        "model_verification": None,
        "model": None,
        "attempts": 0,
    }
    task.update(overrides)
    return task


def fresh_in_progress(**overrides: Any) -> dict[str, Any]:
    task = make_task(
        "IN_PROGRESS",
        agent="backend-engineer",
        session_id="ses_fixture_child",
        started_at=iso(0),
        model_verification="VERIFIED",
    )
    task.update(overrides)
    return task


def make_review(
    rid: str,
    dimension: str,
    verdict: str,
    *,
    phase: str = "execution",
    wave: str | None = "W1",
    generation: int | None = 1,
    round_number: int | None = None,
    plan_version: int | None = None,
    findings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    review: dict[str, Any] = {
        "id": rid,
        "phase": phase,
        "reviewer": f"{dimension}-reviewer",
        "dimension": dimension,
        "verdict": verdict,
        "summary": "fixture review",
        "created_at": iso(1),
        "findings": list(findings or []),
    }
    if phase == "planning":
        review["plan_version"] = plan_version if plan_version is not None else 1
    elif phase == "execution":
        review["wave"] = wave
        review["wave_generation"] = generation
    else:
        review["round"] = round_number if round_number is not None else 0
    return review


def open_finding(
    fid: str, severity: str = "High", *, status: str = "OPEN"
) -> dict[str, Any]:
    return {
        "id": fid,
        "review_id": "RV-001",
        "severity": severity,
        "status": status,
        "category": "testing",
        "description": "fixture finding",
        "evidence": "REVIEWS/index.md",
        "component": "wave W1",
        "fix": "fix",
        "acceptance": "verify",
    }


def passing_wave_reviews() -> list[dict[str, Any]]:
    return [
        make_review("RV-001", "code", "PASS", wave="W1", generation=1),
        make_review("RV-002", "testing", "PASS", wave="W1", generation=1),
    ]


def passing_completed_state(**overrides: Any) -> dict[str, Any]:
    base = base_state(reviews=passing_wave_reviews())
    base.update(overrides)
    return base


def make_snapshot(
    state: dict[str, Any], cfg: dict[str, Any] | None = None
) -> types.SimpleNamespace:
    snapshot = types.SimpleNamespace(
        state=state,
        config=cfg if cfg is not None else quality_config(),
    )
    snapshot.index = store.build_index(state)
    return snapshot


def classify(
    task: Any,
    *,
    state: dict[str, Any] | None = None,
    snapshot: Any = None,
    cfg: dict[str, Any] | None = None,
    now: Any = BASE,
    thresholds: Any = None,
    gates_provider: Any = None,
    index: Any = None,
) -> dict[str, Any]:
    snap = snapshot if snapshot is not None else make_snapshot(state or base_state(), cfg)
    idx = snap.index if index is None else index
    return freshness.classify_freshness(
        snap,
        task,
        idx,
        gates_provider if gates_provider is not None else gates,
        now,
        thresholds,
    )


class RecordingGatesProvider:
    """Fake provider proving the classifier delegates all gate scoping."""

    def __init__(self, pending: bool, summary: Any = None) -> None:
        self.pending = pending
        self.summary = summary
        self.summary_calls: list[tuple[Any, Any]] = []
        self.calls: list[tuple[Any, str, Any, Any]] = []

    def summarize_gates(self, state: Any, config: Any) -> Any:
        self.summary_calls.append((state, config))
        return self.summary

    def wave_has_pending_required_gates(
        self, state: Any, wave_id: str, config: Any, gate_summary: Any = None
    ) -> bool:
        self.calls.append((state, wave_id, config, gate_summary))
        return self.pending


# --------------------------------------------------------------------------- state matrix


class StateMatrixTests(unittest.TestCase):
    def test_all_nine_states_and_trigger_matrix(self) -> None:
        violation_state = base_state(
            project={
                "model_lock": {
                    "model_id": "provider/model#default",
                    "version": 1,
                    "runtime_observations": [],
                    "delegation_checks": [],
                    "violations": [
                        {"id": "MV-001", "status": "OPEN", "task_id": "T-001"}
                    ],
                }
            }
        )
        cases: list[tuple[str, dict[str, Any], Any, Any, str, str, str | None]] = [
            (
                "ACTIVE_fresh_evidence",
                base_state(),
                fresh_in_progress(started_at=iso(0)),
                BASE + timedelta(seconds=120),
                "ACTIVE",
                "fresh_evidence_within_active_ttl",
                iso(0),
            ),
            (
                "WAITING_pending_task",
                base_state(),
                make_task("PENDING"),
                BASE,
                "WAITING",
                "pending_task",
                None,
            ),
            (
                "WAITING_pending_wave_awaiting_dependencies",
                base_state(
                    wave_order=["W1", "W2"],
                    waves={
                        "W1": {
                            "id": "W1",
                            "status": "IN_PROGRESS",
                            "generation": 1,
                            "depends_on": [],
                        },
                        "W2": {
                            "id": "W2",
                            "status": "PENDING",
                            "generation": 1,
                            "depends_on": ["W1"],
                        },
                    },
                ),
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "WAITING",
                "pending_wave_awaiting_dependencies",
                iso(0),
            ),
            (
                "WAITING_requested_human_approval",
                base_state(
                    approvals=[
                        {
                            "id": "AP-001",
                            "action": "production_deploy",
                            "status": "REQUESTED",
                            "requested_at": iso(5),
                        }
                    ]
                ),
                fresh_in_progress(started_at=iso(0)),
                BASE + timedelta(seconds=10),
                "WAITING",
                "requested_human_approval",
                iso(0),
            ),
            (
                "IDLE_no_current_assignment",
                base_state(),
                fresh_in_progress(agent=None, started_at=iso(0)),
                BASE,
                "IDLE",
                "no_current_assignment",
                iso(0),
            ),
            (
                "IDLE_evidence_older_than_active_ttl",
                base_state(),
                fresh_in_progress(started_at=iso(0)),
                BASE + timedelta(seconds=121),
                "IDLE",
                "evidence_older_than_active_ttl",
                iso(0),
            ),
            (
                "COMPLETED_no_pending_gate",
                passing_completed_state(),
                make_task("COMPLETED", started_at=iso(10), completed_at=iso(30)),
                BASE + timedelta(seconds=100),
                "COMPLETED",
                "task_completed_no_pending_gate",
                iso(30),
            ),
            (
                "FAILED_task_failed",
                base_state(
                    history=[
                        {
                            "at": iso(5),
                            "event": "task_failed",
                            "details": {"task": "T-001"},
                        }
                    ]
                ),
                make_task("FAILED", started_at=iso(0), failure={"at": iso(5)}),
                BASE + timedelta(seconds=10),
                "FAILED",
                "task_failed",
                iso(5),
            ),
            (
                "BLOCKED_task_blocked",
                base_state(
                    history=[
                        {
                            "at": iso(4),
                            "event": "task_blocked",
                            "details": {"task": "T-001"},
                        }
                    ]
                ),
                make_task("BLOCKED", started_at=iso(0), failure={"at": iso(4)}),
                BASE + timedelta(seconds=10),
                "BLOCKED",
                "task_blocked",
                iso(4),
            ),
            (
                "BLOCKED_model_verification_mismatch",
                base_state(),
                fresh_in_progress(model_verification="MISMATCH", started_at=iso(0)),
                BASE,
                "BLOCKED",
                "model_verification_mismatch",
                iso(0),
            ),
            (
                "BLOCKED_open_model_lock_violation",
                violation_state,
                fresh_in_progress(started_at=iso(0)),
                BASE,
                "BLOCKED",
                "open_model_lock_violation",
                iso(0),
            ),
            (
                "REVIEWING_project_stage_plan_review",
                base_state(stage="PLAN_REVIEW"),
                fresh_in_progress(started_at=iso(0)),
                BASE,
                "REVIEWING",
                "project_stage_review",
                iso(0),
            ),
            (
                "REVIEWING_project_stage_final_review",
                base_state(stage="FINAL_REVIEW"),
                fresh_in_progress(started_at=iso(0)),
                BASE,
                "REVIEWING",
                "project_stage_review",
                iso(0),
            ),
            (
                "REVIEWING_completed_task_pending_required_gates",
                base_state(),
                make_task("COMPLETED", completed_at=iso(30)),
                BASE,
                "REVIEWING",
                "completed_task_pending_required_review_gates",
                iso(30),
            ),
            (
                "STALE_evidence_older_than_stale_ttl",
                base_state(),
                fresh_in_progress(started_at=iso(0)),
                BASE + timedelta(seconds=601),
                "STALE",
                "evidence_older_than_stale_ttl",
                iso(0),
            ),
            (
                "UNKNOWN_missing_session_id",
                base_state(),
                fresh_in_progress(session_id=None, started_at=iso(0)),
                BASE,
                "UNKNOWN",
                "missing_session_id",
                iso(0),
            ),
            (
                "UNKNOWN_missing_evidence_timestamp",
                base_state(),
                fresh_in_progress(started_at=None),
                BASE,
                "UNKNOWN",
                "missing_or_invalid_evidence_timestamp",
                None,
            ),
            (
                "UNKNOWN_unrecognized_status",
                base_state(),
                make_task("PAUSED", started_at=iso(0)),
                BASE,
                "UNKNOWN",
                "uninterpretable_state",
                iso(0),
            ),
        ]
        for name, state, task, now, expected_state, expected_reason, evidence in cases:
            with self.subTest(case=name):
                result = classify(task, state=state, now=now)
                self.assertEqual(
                    result,
                    {
                        "state": expected_state,
                        "reason": expected_reason,
                        "evidence_at": evidence,
                        "thresholds": DEFAULT_THRESHOLDS,
                    },
                )
                self.assertIn(result["state"], freshness.FRESHNESS_STATES)


# --------------------------------------------------------------------------- boundaries / clock


class BoundaryAndClockTests(unittest.TestCase):
    def test_ttl_boundaries_are_deterministic_default(self) -> None:
        boundaries = [
            (-5, "ACTIVE", "fresh_evidence_future_timestamp_clock_skew"),
            (0, "ACTIVE", "fresh_evidence_within_active_ttl"),
            (120, "ACTIVE", "fresh_evidence_within_active_ttl"),
            (121, "IDLE", "evidence_older_than_active_ttl"),
            (600, "IDLE", "evidence_older_than_active_ttl"),
            (601, "STALE", "evidence_older_than_stale_ttl"),
        ]
        state = base_state()
        task = fresh_in_progress(started_at=iso(0))
        for age, expected_state, expected_reason in boundaries:
            with self.subTest(age_seconds=age):
                result = classify(
                    task, state=state, now=BASE + timedelta(seconds=age)
                )
                self.assertEqual(result["state"], expected_state)
                self.assertEqual(result["reason"], expected_reason)
                self.assertEqual(result["evidence_at"], iso(0))
                self.assertEqual(result["thresholds"], DEFAULT_THRESHOLDS)

    def test_custom_thresholds_boundaries_and_reporting(self) -> None:
        thresholds = {"active_ttl_seconds": 10, "stale_ttl_seconds": 20}
        cases = [
            (-1, "ACTIVE", "fresh_evidence_future_timestamp_clock_skew"),
            (10, "ACTIVE", "fresh_evidence_within_active_ttl"),
            (11, "IDLE", "evidence_older_than_active_ttl"),
            (20, "IDLE", "evidence_older_than_active_ttl"),
            (21, "STALE", "evidence_older_than_stale_ttl"),
        ]
        state = base_state()
        task = fresh_in_progress(started_at=iso(0))
        for age, expected_state, expected_reason in cases:
            with self.subTest(age_seconds=age):
                result = classify(
                    task,
                    state=state,
                    now=BASE + timedelta(seconds=age),
                    thresholds=thresholds,
                )
                self.assertEqual(result["state"], expected_state)
                self.assertEqual(result["reason"], expected_reason)
                self.assertEqual(result["thresholds"], thresholds)

        partial = classify(
            task,
            state=state,
            now=BASE,
            thresholds={"active_ttl_seconds": 5, "ignored": 999},
        )
        self.assertEqual(
            partial["thresholds"], {"active_ttl_seconds": 5, "stale_ttl_seconds": 600}
        )

        extended = classify(
            task,
            state=state,
            now=BASE,
            thresholds={"stale_ttl_seconds": 900},
        )
        self.assertEqual(
            extended["thresholds"],
            {"active_ttl_seconds": 120, "stale_ttl_seconds": 900},
        )

    def test_invalid_thresholds_raise_value_error_without_mutation(self) -> None:
        invalid: list[Any] = [
            [120, 600],
            120,
            {"active_ttl_seconds": True},
            {"active_ttl_seconds": "120"},
            {"active_ttl_seconds": -1},
            {"active_ttl_seconds": 700, "stale_ttl_seconds": 600},
            {"active_ttl_seconds": float("nan")},
            {"active_ttl_seconds": float("inf")},
        ]
        for thresholds in invalid:
            with self.subTest(thresholds=thresholds):
                with self.assertRaises(ValueError):
                    freshness.normalize_thresholds(thresholds)
        original = {"active_ttl_seconds": 30, "stale_ttl_seconds": 60}
        snapshot_copy = copy.deepcopy(original)
        normalized = freshness.normalize_thresholds(original)
        self.assertEqual(original, snapshot_copy)
        self.assertEqual(normalized, original)
        normalized["active_ttl_seconds"] = 999
        self.assertEqual(original, snapshot_copy)

    def test_injected_clock_changes_state_without_wall_clock(self) -> None:
        state = base_state()
        task = fresh_in_progress(started_at=iso(0))
        snap = make_snapshot(state)
        first = freshness.classify_freshness(snap, task, snap.index, gates, BASE, None)
        idle = freshness.classify_freshness(
            snap, task, snap.index, gates, BASE + timedelta(seconds=121), None
        )
        stale = freshness.classify_freshness(
            snap, task, snap.index, gates, BASE + timedelta(seconds=601), None
        )
        self.assertEqual(first["state"], "ACTIVE")
        self.assertEqual(idle["state"], "IDLE")
        self.assertEqual(stale["state"], "STALE")
        self.assertEqual(
            {first["evidence_at"], idle["evidence_at"], stale["evidence_at"]},
            {iso(0)},
        )
        first["thresholds"]["active_ttl_seconds"] = 1
        self.assertEqual(
            freshness.classify_freshness(snap, task, snap.index, gates, BASE, None)[
                "thresholds"
            ],
            DEFAULT_THRESHOLDS,
        )

    def test_future_timestamp_clock_skew_is_active_with_skew_reason(self) -> None:
        state = base_state()
        future = BASE + timedelta(seconds=300)
        task = fresh_in_progress(started_at=future.isoformat())
        result = classify(task, state=state, now=BASE + timedelta(seconds=100))
        self.assertEqual(result["state"], "ACTIVE")
        self.assertEqual(result["reason"], "fresh_evidence_future_timestamp_clock_skew")
        self.assertEqual(result["evidence_at"], future.isoformat())

    def test_now_inputs_timezone_normalization_and_invalid_now(self) -> None:
        state = base_state()
        task = fresh_in_progress(started_at="2026-12-30T12:00:00Z")
        result = classify(
            task, state=state, now="2026-12-30T14:02:00+02:00"
        )
        self.assertEqual(result["state"], "ACTIVE")
        self.assertEqual(result["evidence_at"], "2026-12-30T12:00:00+00:00")

        idle = classify(task, state=state, now="2026-12-30T12:02:01Z")
        self.assertEqual(idle["state"], "IDLE")
        self.assertEqual(idle["evidence_at"], "2026-12-30T12:00:00+00:00")

        callable_result = classify(
            task,
            state=state,
            now=lambda: BASE + timedelta(seconds=120),
        )
        self.assertEqual(callable_result["state"], "ACTIVE")

        naive_task = fresh_in_progress(started_at="2026-12-30T12:00:00")
        naive = classify(
            naive_task,
            state=state,
            now=datetime(2026, 12, 30, 12, 0, 0),
        )
        self.assertEqual(naive["state"], "ACTIVE")
        self.assertEqual(naive["evidence_at"], "2026-12-30T12:00:00+00:00")

        with self.assertRaises(ValueError):
            classify(task, state=state, now="not-a-timestamp")


# --------------------------------------------------------------------------- evidence sources


class EvidenceSourceTests(unittest.TestCase):
    @staticmethod
    def _source_state(
        *,
        project_updated: int | None = 10,
        started: int | None = 20,
        history_times: list[Any] | None = None,
        observation_times: list[Any] | None = None,
        check_times: list[Any] | None = None,
        extra_history: list[dict[str, Any]] | None = None,
        extra_observations: list[dict[str, Any]] | None = None,
        extra_checks: list[dict[str, Any]] | None = None,
        state_updated: Any = None,
        project_updated_raw: Any = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        history = [
            {
                "at": _time_value(value),
                "event": "task_progress",
                "details": {"task": "T-001"},
            }
            for value in (history_times if history_times is not None else [30])
        ]
        observations = [
            {"id": f"MO-{i}", "task_id": "T-001", "observed_at": _time_value(value)}
            for i, value in enumerate(
                observation_times if observation_times is not None else [40]
            )
        ]
        checks = [
            {"id": f"MD-{i}", "task_id": "T-001", "at": _time_value(value)}
            for i, value in enumerate(check_times if check_times is not None else [50])
        ]
        history.extend(extra_history or [])
        observations.extend(extra_observations or [])
        checks.extend(extra_checks or [])
        overrides: dict[str, Any] = {
            "history": history,
            "project": {
                "model_lock": {
                    "model_id": "provider/model#default",
                    "version": 1,
                    "runtime_observations": observations,
                    "delegation_checks": checks,
                    "violations": [],
                }
            },
        }
        if project_updated_raw is not None:
            overrides["project"]["updated_at"] = project_updated_raw
        elif project_updated is not None:
            overrides["project"]["updated_at"] = iso(project_updated)
        if state_updated is not None:
            overrides["updated_at"] = state_updated
        task_overrides: dict[str, Any] = {}
        if started is not None:
            task_overrides["started_at"] = iso(started)
        return base_state(**overrides), fresh_in_progress(**task_overrides)

    def test_evidence_timestamp_is_max_across_all_five_sources(self) -> None:
        state, task = self._source_state()
        now = BASE + timedelta(seconds=60)
        result = classify(task, state=state, now=now)
        self.assertEqual(result["evidence_at"], iso(50))
        self.assertEqual(result["state"], "ACTIVE")

        source_cases = [
            ("project_updated_at", {"project_updated": 200, "started": 10, "history_times": [20], "observation_times": [30], "check_times": [40]}),
            ("task_started_at", {"project_updated": 10, "started": 200, "history_times": [20], "observation_times": [30], "check_times": [40]}),
            ("history_event", {"project_updated": 10, "started": 20, "history_times": [200], "observation_times": [30], "check_times": [40]}),
            ("runtime_observation", {"project_updated": 10, "started": 20, "history_times": [30], "observation_times": [200], "check_times": [40]}),
            ("delegation_check", {"project_updated": 10, "started": 20, "history_times": [30], "observation_times": [40], "check_times": [200]}),
        ]
        for name, kwargs in source_cases:
            with self.subTest(source=name):
                state, task = self._source_state(**kwargs)
                case_result = classify(
                    task, state=state, now=BASE + timedelta(seconds=250)
                )
                self.assertEqual(case_result["evidence_at"], iso(200))
                self.assertEqual(case_result["state"], "ACTIVE")
                self.assertEqual(case_result["reason"], "fresh_evidence_within_active_ttl")

    def test_non_matching_and_invalid_source_records_are_ignored(self) -> None:
        state, task = self._source_state(
            extra_history=[
                {
                    "at": iso(400),
                    "event": "task_progress",
                    "details": {"task": "T-OTHER"},
                },
                {"at": "not-a-timestamp", "event": "task_progress", "details": {"task": "T-001"}},
            ],
            extra_observations=[
                {"id": "MO-X", "task_id": "T-OTHER", "observed_at": iso(500)},
                {"id": "MO-Y", "task_id": "T-001", "observed_at": 12345},
            ],
            extra_checks=[
                {"id": "MD-X", "task_id": "T-OTHER", "at": iso(600)},
                {"id": "MD-Y", "task_id": "T-001", "at": ""},
            ],
        )
        result = classify(task, state=state, now=BASE + timedelta(seconds=60))
        self.assertEqual(result["evidence_at"], iso(50))
        self.assertEqual(result["state"], "ACTIVE")

        history_state = base_state(
            history=[
                {"at": iso(30), "event": "task_progress", "details": {"task_id": "T-001"}},
                {
                    "at": iso(35),
                    "event": "task_progress",
                    "details": {"task_ids": ["T-OTHER", "T-001"]},
                },
                {"at": iso(999), "event": "task_progress", "details": {"task_ids": ["T-OTHER"]}},
            ]
        )
        history_only = classify(
            fresh_in_progress(started_at=None),
            state=history_state,
            now=BASE + timedelta(seconds=40),
        )
        self.assertEqual(history_only["evidence_at"], iso(35))

    def test_max_evidence_flips_stale_to_active(self) -> None:
        state, task = self._source_state(
            project_updated=10,
            started=20,
            history_times=[],
            observation_times=[],
            check_times=[650],
        )
        now = BASE + timedelta(seconds=700)
        active = classify(task, state=state, now=now)
        self.assertEqual(active["evidence_at"], iso(650))
        self.assertEqual(active["state"], "ACTIVE")

        state_no_check, task = self._source_state(
            project_updated=10,
            started=20,
            history_times=[],
            observation_times=[],
            check_times=[],
        )
        stale = classify(task, state=state_no_check, now=now)
        self.assertEqual(stale["evidence_at"], iso(20))
        self.assertEqual(stale["state"], "STALE")

    def test_missing_and_all_invalid_timestamps_yield_unknown(self) -> None:
        invalid_values = [None, "", "not-a-timestamp", 123, {}, [], True]
        state = base_state(
            updated_at="bad-updated-at",
            history=[
                {"at": value, "event": "task_progress", "details": {"task": "T-001"}}
                for value in invalid_values
            ],
            project={
                "model_lock": {
                    "model_id": "p/m#d",
                    "version": 1,
                    "runtime_observations": [
                        {"id": "MO", "task_id": "T-001", "observed_at": value}
                        for value in invalid_values
                    ],
                    "delegation_checks": [
                        {"id": "MD", "task_id": "T-001", "at": value}
                        for value in invalid_values
                    ],
                    "violations": [],
                }
            },
        )
        task = fresh_in_progress(started_at="also-invalid")
        result = classify(task, state=state, now=BASE)
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertEqual(result["reason"], "missing_or_invalid_evidence_timestamp")
        self.assertIsNone(result["evidence_at"])
        self.assertEqual(result["thresholds"], DEFAULT_THRESHOLDS)

        state_with_valid_check, _ = self._source_state(
            project_updated=None,
            started=None,
            history_times=["bad"],
            observation_times=[None],
            check_times=[iso(50)],
        )
        recovered = classify(
            fresh_in_progress(started_at=None),
            state=state_with_valid_check,
            now=BASE + timedelta(seconds=60),
        )
        self.assertEqual(recovered["state"], "ACTIVE")
        self.assertEqual(recovered["evidence_at"], iso(50))

    def test_project_updated_at_preference_and_fallback(self) -> None:
        state, task = self._source_state(
            project_updated_raw=None,
            started=None,
            history_times=[],
            observation_times=[],
            check_times=[],
            state_updated=iso(10),
        )
        state["project"]["updated_at"] = iso(30)
        result = classify(task, state=state, now=BASE + timedelta(seconds=40))
        self.assertEqual(result["evidence_at"], iso(30))

        state["project"]["updated_at"] = "invalid"
        fallback = classify(task, state=state, now=BASE + timedelta(seconds=40))
        self.assertEqual(fallback["evidence_at"], iso(10))

    def test_non_in_progress_evidence_and_timestamp_fallback_rules(self) -> None:
        # PENDING tasks expose no corroborating evidence timestamp.
        state = base_state(
            updated_at=iso(90),
            history=[
                {"at": iso(80), "event": "task_progress", "details": {"task": "T-001"}}
            ],
        )
        pending = classify(
            make_task("PENDING", started_at=iso(10)), state=state, now=BASE
        )
        self.assertEqual(pending["state"], "WAITING")
        self.assertIsNone(pending["evidence_at"])

        # COMPLETED uses completed_at over later project/history evidence.
        state = passing_completed_state(
            updated_at=iso(90),
            history=[
                {"at": iso(80), "event": "task_completed", "details": {"task": "T-001"}}
            ],
        )
        completed = classify(
            make_task("COMPLETED", started_at=iso(10), completed_at=iso(30)),
            state=state,
            now=BASE + timedelta(seconds=100),
        )
        self.assertEqual(completed["state"], "COMPLETED")
        self.assertEqual(completed["evidence_at"], iso(30))

        # Invalid/missing completed_at falls back to task-local maximum evidence.
        fallback_state = passing_completed_state(
            history=[
                {"at": iso(70), "event": "task_completed", "details": {"task": "T-001"}}
            ]
        )
        fallback = classify(
            make_task("COMPLETED", started_at=iso(10), completed_at="bogus"),
            state=fallback_state,
            now=BASE + timedelta(seconds=100),
        )
        self.assertEqual(fallback["state"], "COMPLETED")
        self.assertEqual(fallback["evidence_at"], iso(70))

        # FAILED/BLOCKED use task-local evidence and ignore newer project updated_at.
        failed_state = base_state(
            updated_at=iso(90),
            history=[
                {"at": iso(20), "event": "task_failed", "details": {"task": "T-001"}}
            ],
        )
        failed = classify(
            make_task("FAILED", started_at=iso(10), failure={"at": iso(15)}),
            state=failed_state,
            now=BASE,
        )
        self.assertEqual(failed["state"], "FAILED")
        self.assertEqual(failed["evidence_at"], iso(20))

        blocked_state = base_state(
            updated_at=iso(90),
            history=[
                {"at": iso(25), "event": "task_blocked", "details": {"task": "T-001"}}
            ],
        )
        blocked = classify(
            make_task("BLOCKED", started_at=iso(10), failure={"at": iso(20)}),
            state=blocked_state,
            now=BASE,
        )
        self.assertEqual(blocked["state"], "BLOCKED")
        self.assertEqual(blocked["evidence_at"], iso(25))


# --------------------------------------------------------------------------- models / violations


class ModelAndViolationTests(unittest.TestCase):
    @staticmethod
    def _state_with_violation(
        violations: list[dict[str, Any]], *, use_fallback: bool = False
    ) -> dict[str, Any]:
        state = base_state()
        if use_fallback:
            state["project"] = {}
            state["violations"] = violations
        else:
            state["project"]["model_lock"]["violations"] = violations
        return state

    def test_in_progress_never_active_without_session_clean_model_or_fresh_evidence(self) -> None:
        for bad_session in (None, "", "   ", 123):
            with self.subTest(session_id=bad_session):
                result = classify(
                    fresh_in_progress(session_id=bad_session, started_at=iso(0)),
                    state=base_state(),
                    now=BASE,
                )
                self.assertEqual(result["state"], "UNKNOWN")
                self.assertEqual(result["reason"], "missing_session_id")
                self.assertEqual(result["evidence_at"], iso(0))

        mismatch = classify(
            fresh_in_progress(model_verification="MISMATCH", started_at=iso(0)),
            state=base_state(),
            now=BASE,
        )
        self.assertEqual(mismatch["state"], "BLOCKED")
        self.assertEqual(mismatch["reason"], "model_verification_mismatch")

        violation_state = self._state_with_violation(
            [{"id": "MV-001", "status": "OPEN", "task_id": "T-001"}]
        )
        by_task = classify(
            fresh_in_progress(started_at=iso(0)),
            state=violation_state,
            now=BASE,
        )
        self.assertEqual(by_task["state"], "BLOCKED")
        self.assertEqual(by_task["reason"], "open_model_lock_violation")

        by_session_state = self._state_with_violation(
            [
                {
                    "id": "MV-002",
                    "status": "OPEN",
                    "task_id": "T-OTHER",
                    "session_id": "ses_fixture_child",
                }
            ]
        )
        by_session = classify(
            fresh_in_progress(started_at=iso(0)),
            state=by_session_state,
            now=BASE,
        )
        self.assertEqual(by_session["state"], "BLOCKED")
        self.assertEqual(by_session["reason"], "open_model_lock_violation")

        unrelated_state = self._state_with_violation(
            [
                {
                    "id": "MV-003",
                    "status": "OPEN",
                    "task_id": "T-OTHER",
                    "session_id": "ses_other_child",
                }
            ]
        )
        unrelated = classify(
            fresh_in_progress(started_at=iso(0)),
            state=unrelated_state,
            now=BASE,
        )
        self.assertEqual(unrelated["state"], "ACTIVE")

        resolved_state = self._state_with_violation(
            [
                {
                    "id": "MV-004",
                    "status": "RESOLVED",
                    "task_id": "T-001",
                    "session_id": "ses_fixture_child",
                }
            ]
        )
        resolved = classify(
            fresh_in_progress(started_at=iso(0)),
            state=resolved_state,
            now=BASE,
        )
        self.assertEqual(resolved["state"], "ACTIVE")

        for verification in ("VERIFIED", "CONFIGURATION_VERIFIED", "UNVERIFIED", None):
            with self.subTest(model_verification=verification):
                allowed = classify(
                    fresh_in_progress(
                        model_verification=verification, started_at=iso(0)
                    ),
                    state=base_state(),
                    now=BASE,
                )
                self.assertEqual(allowed["state"], "ACTIVE")

        stale = classify(
            fresh_in_progress(started_at=iso(0)),
            state=base_state(),
            now=BASE + timedelta(seconds=601),
        )
        self.assertEqual(stale["state"], "STALE")

        unassigned = classify(
            fresh_in_progress(agent=None, started_at=iso(0)),
            state=base_state(),
            now=BASE,
        )
        self.assertEqual(unassigned["state"], "IDLE")
        self.assertEqual(unassigned["reason"], "no_current_assignment")

        missing_session_stale = classify(
            fresh_in_progress(session_id=None, started_at=iso(0)),
            state=base_state(),
            now=BASE + timedelta(seconds=601),
        )
        self.assertEqual(missing_session_stale["state"], "UNKNOWN")
        self.assertEqual(missing_session_stale["reason"], "missing_session_id")

        fallback_state = self._state_with_violation(
            [{"id": "MV-005", "status": "OPEN", "task_id": "T-001"}],
            use_fallback=True,
        )
        fallback = classify(
            fresh_in_progress(started_at=iso(0)),
            state=fallback_state,
            now=BASE,
        )
        self.assertEqual(fallback["state"], "BLOCKED")
        self.assertEqual(fallback["reason"], "open_model_lock_violation")

    def test_status_mismatch_violation_precedence(self) -> None:
        open_violation = [{"id": "MV-001", "status": "OPEN", "task_id": "T-001"}]
        violation_state = self._state_with_violation(open_violation)

        blocked = classify(
            make_task("BLOCKED", model_verification="MISMATCH"),
            state=violation_state,
            now=BASE,
        )
        self.assertEqual((blocked["state"], blocked["reason"]), ("BLOCKED", "task_blocked"))

        failed = classify(
            make_task("FAILED", model_verification="MISMATCH"),
            state=base_state(stage="PLAN_REVIEW", project=violation_state["project"]),
            now=BASE,
        )
        self.assertEqual((failed["state"], failed["reason"]), ("FAILED", "task_failed"))

        both = classify(
            fresh_in_progress(model_verification="MISMATCH"),
            state=violation_state,
            now=BASE,
        )
        self.assertEqual(
            (both["state"], both["reason"]),
            ("BLOCKED", "model_verification_mismatch"),
        )

        pending_violation = classify(
            make_task("PENDING"),
            state=violation_state,
            now=BASE,
        )
        self.assertEqual(
            (pending_violation["state"], pending_violation["reason"]),
            ("BLOCKED", "open_model_lock_violation"),
        )

        completed_violation = classify(
            make_task("COMPLETED", started_at=iso(10), completed_at=iso(30)),
            state=passing_completed_state(project=violation_state["project"]),
            now=BASE,
        )
        self.assertEqual(
            (completed_violation["state"], completed_violation["reason"]),
            ("BLOCKED", "open_model_lock_violation"),
        )

        completed_stage_mismatch = classify(
            make_task("COMPLETED", completed_at=iso(30), model_verification="MISMATCH"),
            state=passing_completed_state(stage="FINAL_REVIEW"),
            now=BASE,
        )
        self.assertEqual(
            (completed_stage_mismatch["state"], completed_stage_mismatch["reason"]),
            ("BLOCKED", "model_verification_mismatch"),
        )


# --------------------------------------------------------------------------- gate interplay


class GateInterplayTests(unittest.TestCase):
    def test_completed_task_delegates_to_gates_provider(self) -> None:
        state = passing_completed_state()
        task = make_task("COMPLETED", started_at=iso(10), completed_at=iso(30))
        cfg = quality_config()

        pending_provider = RecordingGatesProvider(pending=True)
        pending_result = classify(
            task,
            state=state,
            cfg=cfg,
            now=BASE,
            gates_provider=pending_provider,
        )
        self.assertEqual(
            pending_result,
            {
                "state": "REVIEWING",
                "reason": "completed_task_pending_required_review_gates",
                "evidence_at": iso(30),
                "thresholds": DEFAULT_THRESHOLDS,
            },
        )
        self.assertEqual(len(pending_provider.calls), 1)
        self.assertEqual(pending_provider.calls[0][1], "W1")
        self.assertEqual(pending_provider.calls[0][2], cfg)
        self.assertIsNone(pending_provider.calls[0][3])

        clear_provider = RecordingGatesProvider(pending=False)
        clear_result = classify(
            task,
            state=state,
            cfg=cfg,
            now=BASE,
            gates_provider=clear_provider,
        )
        self.assertEqual(
            (clear_result["state"], clear_result["reason"]),
            ("COMPLETED", "task_completed_no_pending_gate"),
        )
        self.assertEqual(len(clear_provider.calls), 1)

    def test_summary_precomputes_gate_scopes_once(self) -> None:
        state = passing_completed_state(
            tasks={
                "T-001": make_task("COMPLETED", completed_at=iso(30)),
                "T-002": make_task("COMPLETED", id="T-002", completed_at=iso(30)),
                "T-003": make_task("PENDING", id="T-003"),
            }
        )
        snapshot = make_snapshot(state)
        sentinel = {"scope": "precomputed"}
        provider = RecordingGatesProvider(pending=False, summary=sentinel)
        summary = freshness.summarize_freshness(
            snapshot,
            snapshot.index,
            provider,
            BASE,
            None,
        )
        self.assertEqual(len(provider.summary_calls), 1)
        self.assertEqual(
            summary["counts"]["COMPLETED"], 2, summary
        )
        self.assertEqual(summary["counts"]["WAITING"], 1)
        self.assertEqual(len(provider.calls), 2)
        for call in provider.calls:
            self.assertEqual(call[1], "W1")
            self.assertIs(call[3], sentinel)

        # Direct classification does not precompute; gate helper receives no summary.
        direct_provider = RecordingGatesProvider(pending=False, summary=sentinel)
        direct = freshness.classify_freshness(
            snapshot,
            state["tasks"]["T-001"],
            snapshot.index,
            direct_provider,
            BASE,
            None,
        )
        self.assertEqual(direct["state"], "COMPLETED")
        self.assertEqual(len(direct_provider.summary_calls), 0)
        self.assertEqual(len(direct_provider.calls), 1)
        self.assertIsNone(direct_provider.calls[0][3])

    def test_real_gates_scoping_interplay(self) -> None:
        cfg = quality_config(wave_dims=("code", "testing"))
        task = make_task("COMPLETED", started_at=iso(10), completed_at=iso(30))

        def wave_state(reviews: list[dict[str, Any]]) -> dict[str, Any]:
            return base_state(
                reviews=reviews,
                waves={
                    "W1": {
                        "id": "W1",
                        "status": "IN_PROGRESS",
                        "generation": 2,
                        "depends_on": [],
                    }
                },
                wave_order=["W1"],
            )

        cases = [
            ("missing_reviews", [], "PENDING", "REVIEWING"),
            (
                "current_generation_pass",
                [
                    make_review("RV-101", "code", "PASS", wave="W1", generation=2),
                    make_review("RV-102", "testing", "PASS", wave="W1", generation=2),
                ],
                "PASS",
                "COMPLETED",
            ),
            (
                "old_generation_effective_blocker",
                [
                    make_review("RV-111", "code", "PASS", wave="W1", generation=2),
                    make_review("RV-112", "testing", "PASS", wave="W1", generation=2),
                    make_review(
                        "RV-113",
                        "security",
                        "FAIL",
                        wave="W1",
                        generation=0,
                        findings=[open_finding("F-113", "High")],
                    ),
                ],
                "FAIL",
                "REVIEWING",
            ),
            (
                "failed_current_dimension_resolved_finding",
                [
                    make_review("RV-121", "code", "PASS", wave="W1", generation=2),
                    make_review(
                        "RV-122",
                        "testing",
                        "FAIL",
                        wave="W1",
                        generation=2,
                        findings=[open_finding("F-122", "High", status="RESOLVED")],
                    ),
                ],
                "FAIL",
                "REVIEWING",
            ),
            (
                "planning_global_blocker_does_not_gate_execution",
                [
                    make_review("RV-131", "code", "PASS", wave="W1", generation=2),
                    make_review("RV-132", "testing", "PASS", wave="W1", generation=2),
                    make_review(
                        "RV-133",
                        "architecture",
                        "FAIL",
                        phase="planning",
                        plan_version=1,
                        findings=[open_finding("F-133", "High")],
                    ),
                ],
                "PASS",
                "COMPLETED",
            ),
            (
                "old_generation_pass_only",
                [
                    make_review("RV-141", "code", "PASS", wave="W1", generation=1),
                    make_review("RV-142", "testing", "PASS", wave="W1", generation=1),
                ],
                "PENDING",
                "REVIEWING",
            ),
        ]
        for name, reviews, expected_gate, expected_freshness in cases:
            with self.subTest(case=name):
                state = wave_state(reviews)
                gate_status = gates.execution_gate_summary(state, "W1", cfg)[
                    "gate_status"
                ]
                self.assertEqual(gate_status, expected_gate)
                result = classify(task, state=state, cfg=cfg, now=BASE)
                self.assertEqual(result["state"], expected_freshness)
                if expected_freshness == "COMPLETED":
                    self.assertEqual(result["reason"], "task_completed_no_pending_gate")
                else:
                    self.assertEqual(
                        result["reason"],
                        "completed_task_pending_required_review_gates",
                    )
                self.assertEqual(result["evidence_at"], iso(30))

    def test_stage_review_precedence_and_terminal_states(self) -> None:
        completed = make_task("COMPLETED", completed_at=iso(30))
        provider = RecordingGatesProvider(pending=False)
        for stage in ("PLAN_REVIEW", "FINAL_REVIEW"):
            with self.subTest(stage=stage):
                result = classify(
                    completed,
                    state=passing_completed_state(stage=stage),
                    now=BASE,
                    gates_provider=provider,
                )
                self.assertEqual(
                    (result["state"], result["reason"]),
                    ("REVIEWING", "project_stage_review"),
                )
                self.assertEqual(result["evidence_at"], iso(30))
        self.assertEqual(provider.calls, [])

        pending = classify(
            make_task("PENDING"), state=base_state(stage="PLAN_REVIEW"), now=BASE
        )
        self.assertEqual(
            (pending["state"], pending["reason"]), ("REVIEWING", "project_stage_review")
        )
        self.assertIsNone(pending["evidence_at"])

        in_progress = classify(
            fresh_in_progress(started_at=iso(0)),
            state=base_state(stage="FINAL_REVIEW"),
            now=BASE,
        )
        self.assertEqual(
            (in_progress["state"], in_progress["reason"]),
            ("REVIEWING", "project_stage_review"),
        )

        failed = classify(
            make_task("FAILED", started_at=iso(0)),
            state=base_state(stage="PLAN_REVIEW"),
            now=BASE,
        )
        self.assertEqual((failed["state"], failed["reason"]), ("FAILED", "task_failed"))

        blocked = classify(
            make_task("BLOCKED", started_at=iso(0)),
            state=base_state(stage="FINAL_REVIEW"),
            now=BASE,
        )
        self.assertEqual((blocked["state"], blocked["reason"]), ("BLOCKED", "task_blocked"))

    def test_completed_task_missing_wave_is_unknown(self) -> None:
        provider = RecordingGatesProvider(pending=False)
        for wave in (None, ""):
            with self.subTest(wave=wave):
                result = classify(
                    make_task("COMPLETED", wave=wave, completed_at=iso(30)),
                    state=base_state(),
                    now=BASE,
                    gates_provider=provider,
                )
                self.assertEqual(result["state"], "UNKNOWN")
                self.assertEqual(result["reason"], "uninterpretable_state")
                self.assertEqual(result["evidence_at"], iso(30))
        self.assertEqual(provider.calls, [])

        unknown_wave = classify(
            make_task("COMPLETED", wave="W-MISSING", completed_at=iso(30)),
            state=base_state(),
            now=BASE,
        )
        self.assertEqual(unknown_wave["state"], "REVIEWING")
        self.assertEqual(
            unknown_wave["reason"], "completed_task_pending_required_review_gates"
        )


# --------------------------------------------------------------------------- waiting / precedence


class WaitingAndPrecedenceTests(unittest.TestCase):
    def _wave_state(self, waves: Any, wave_order: list[str]) -> dict[str, Any]:
        return base_state(waves=waves, wave_order=wave_order)

    def test_wave_pending_awaiting_dependencies_variants(self) -> None:
        def w(wid: str, status: str, depends: list[str]) -> dict[str, Any]:
            return {
                "id": wid,
                "status": status,
                "generation": 1,
                "depends_on": depends,
            }

        cases: list[tuple[str, dict[str, Any], dict[str, Any], Any, str, str]] = [
            (
                "pending_wave_dep_not_accepted",
                {"W1": w("W1", "IN_PROGRESS", []), "W2": w("W2", "PENDING", ["W1"])},
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "WAITING",
                "pending_wave_awaiting_dependencies",
            ),
            (
                "pending_wave_dep_accepted",
                {"W1": w("W1", "ACCEPTED", []), "W2": w("W2", "PENDING", ["W1"])},
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "ACTIVE",
                "fresh_evidence_within_active_ttl",
            ),
            (
                "pending_wave_missing_dep_record",
                {"W2": w("W2", "PENDING", ["W0"])},
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "WAITING",
                "pending_wave_awaiting_dependencies",
            ),
            (
                "pending_wave_no_dependencies",
                {"W2": w("W2", "PENDING", [])},
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "ACTIVE",
                "fresh_evidence_within_active_ttl",
            ),
            (
                "in_progress_wave_with_unaccepted_dep",
                {"W1": w("W1", "IN_PROGRESS", []), "W2": w("W2", "IN_PROGRESS", ["W1"])},
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "ACTIVE",
                "fresh_evidence_within_active_ttl",
            ),
            (
                "pending_wave_multiple_deps_one_unaccepted",
                {
                    "W0": w("W0", "ACCEPTED", []),
                    "W1": w("W1", "PENDING", []),
                    "W2": w("W2", "PENDING", ["W0", "W1"]),
                },
                fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
                BASE,
                "WAITING",
                "pending_wave_awaiting_dependencies",
            ),
            (
                "task_missing_wave",
                {"W2": w("W2", "PENDING", ["W1"]), "W1": w("W1", "IN_PROGRESS", [])},
                fresh_in_progress(id="T-002", wave=None, started_at=iso(0)),
                BASE,
                "ACTIVE",
                "fresh_evidence_within_active_ttl",
            ),
        ]
        for name, waves, task, now, expected_state, expected_reason in cases:
            with self.subTest(case=name):
                state = self._wave_state(waves, list(waves.keys()))
                result = classify(task, state=state, now=now)
                self.assertEqual(result["state"], expected_state)
                self.assertEqual(result["reason"], expected_reason)

        list_state = self._wave_state(
            [
                w("W1", "IN_PROGRESS", []),
                w("W2", "PENDING", ["W1"]),
            ],
            ["W1", "W2"],
        )
        list_result = classify(
            fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
            state=list_state,
            now=BASE,
        )
        self.assertEqual(list_result["state"], "WAITING")
        self.assertEqual(list_result["reason"], "pending_wave_awaiting_dependencies")

    def test_requested_approval_detection_and_precedence(self) -> None:
        task = fresh_in_progress(started_at=iso(0))
        for approvals in (
            [{"id": "AP-1", "status": "GRANTED"}],
            [{"id": "AP-2", "status": "DENIED"}],
            None,
        ):
            with self.subTest(approvals=approvals):
                state = base_state(approvals=approvals)
                result = classify(task, state=state, now=BASE)
                self.assertEqual(result["state"], "ACTIVE")

        requested = classify(
            task,
            state=base_state(approvals=[{"id": "AP-3", "status": "REQUESTED"}]),
            now=BASE,
        )
        self.assertEqual(requested["state"], "WAITING")
        self.assertEqual(requested["reason"], "requested_human_approval")
        self.assertEqual(requested["evidence_at"], iso(0))

        mapping_requested = classify(
            task,
            state=base_state(
                approvals={"AP-4": {"id": "AP-4", "status": "REQUESTED"}}
            ),
            now=BASE,
        )
        self.assertEqual(mapping_requested["state"], "WAITING")
        self.assertEqual(mapping_requested["reason"], "requested_human_approval")

        pending_with_approval = classify(
            make_task("PENDING"),
            state=base_state(approvals=[{"id": "AP-3", "status": "REQUESTED"}]),
            now=BASE,
        )
        self.assertEqual(
            (pending_with_approval["state"], pending_with_approval["reason"]),
            ("WAITING", "pending_task"),
        )

        wave_state = base_state(
            waves={
                "W1": {
                    "id": "W1",
                    "status": "IN_PROGRESS",
                    "generation": 1,
                    "depends_on": [],
                },
                "W2": {
                    "id": "W2",
                    "status": "PENDING",
                    "generation": 1,
                    "depends_on": ["W1"],
                },
            },
            wave_order=["W1", "W2"],
            approvals=[{"id": "AP-3", "status": "REQUESTED"}],
        )
        wave_precedence = classify(
            fresh_in_progress(id="T-002", wave="W2", started_at=iso(0)),
            state=wave_state,
            now=BASE,
        )
        self.assertEqual(wave_precedence["state"], "WAITING")
        self.assertEqual(
            wave_precedence["reason"], "pending_wave_awaiting_dependencies"
        )

    def test_unknown_and_precedence_matrix(self) -> None:
        open_violation = base_state(
            project={
                "model_lock": {
                    "model_id": "p/m#d",
                    "version": 1,
                    "runtime_observations": [],
                    "delegation_checks": [],
                    "violations": [
                        {"id": "MV-001", "status": "OPEN", "task_id": "T-001"}
                    ],
                }
            }
        )
        cases: list[tuple[str, dict[str, Any], Any, str, str, str | None]] = [
            ("non_mapping_task_none", base_state(), None, "UNKNOWN", "uninterpretable_state", None),
            ("non_mapping_task_list", base_state(), [], "UNKNOWN", "uninterpretable_state", None),
            ("missing_task_id", base_state(), {"status": "FAILED"}, "UNKNOWN", "uninterpretable_state", None),
            ("missing_task_status", base_state(), {"id": "T-001"}, "UNKNOWN", "uninterpretable_state", None),
            ("non_string_status", base_state(), {"id": "T-001", "status": 123}, "UNKNOWN", "uninterpretable_state", None),
            (
                "unknown_status_task_local_evidence",
                base_state(updated_at=iso(90)),
                {"id": "T-001", "status": "PAUSED", "started_at": iso(10)},
                "UNKNOWN",
                "uninterpretable_state",
                iso(10),
            ),
            (
                "failed_beats_mismatch_violation_stage",
                base_state(stage="PLAN_REVIEW", project=open_violation["project"]),
                make_task("FAILED", model_verification="MISMATCH"),
                "FAILED",
                "task_failed",
                None,
            ),
            (
                "blocked_status_beats_mismatch_violation",
                open_violation,
                make_task("BLOCKED", model_verification="MISMATCH"),
                "BLOCKED",
                "task_blocked",
                None,
            ),
            (
                "completed_mismatch_beats_stage",
                passing_completed_state(stage="FINAL_REVIEW"),
                make_task("COMPLETED", completed_at=iso(30), model_verification="MISMATCH"),
                "BLOCKED",
                "model_verification_mismatch",
                iso(30),
            ),
            (
                "open_violation_beats_missing_session",
                open_violation,
                make_task("IN_PROGRESS"),
                "BLOCKED",
                "open_model_lock_violation",
                None,
            ),
            (
                "missing_session_beats_missing_agent_and_timestamp",
                base_state(),
                make_task("IN_PROGRESS"),
                "UNKNOWN",
                "missing_session_id",
                None,
            ),
            (
                "missing_agent_beats_missing_timestamp",
                base_state(),
                make_task("IN_PROGRESS", session_id="ses_x"),
                "IDLE",
                "no_current_assignment",
                None,
            ),
            (
                "missing_timestamp_after_session_and_agent",
                base_state(),
                make_task(
                    "IN_PROGRESS",
                    session_id="ses_x",
                    agent="backend-engineer",
                ),
                "UNKNOWN",
                "missing_or_invalid_evidence_timestamp",
                None,
            ),
            (
                "mismatch_beats_fresh_evidence",
                base_state(),
                fresh_in_progress(started_at=iso(0), model_verification="MISMATCH"),
                "BLOCKED",
                "model_verification_mismatch",
                iso(0),
            ),
            (
                "pending_ignores_started_at_evidence",
                base_state(),
                make_task("PENDING", started_at=iso(10)),
                "WAITING",
                "pending_task",
                None,
            ),
        ]
        for name, state, task, expected_state, expected_reason, evidence in cases:
            with self.subTest(case=name):
                result = classify(task, state=state, now=BASE)
                self.assertEqual(result["state"], expected_state)
                self.assertEqual(result["reason"], expected_reason)
                self.assertEqual(result["evidence_at"], evidence)


# --------------------------------------------------------------------------- summaries / contracts


class SummaryAndContractTests(unittest.TestCase):
    def test_summary_counts_all_nine_states(self) -> None:
        now = BASE + timedelta(seconds=800)
        state = base_state(
            wave_order=["W1", "W2"],
            waves={
                "W1": {
                    "id": "W1",
                    "status": "IN_PROGRESS",
                    "generation": 1,
                    "depends_on": [],
                },
                "W2": {
                    "id": "W2",
                    "status": "IN_PROGRESS",
                    "generation": 1,
                    "depends_on": ["W1"],
                },
            },
            reviews=passing_wave_reviews(),
            tasks={
                "T-001": fresh_in_progress(id="T-001", started_at=iso(780)),
                "T-002": make_task("PENDING", id="T-002"),
                "T-003": fresh_in_progress(id="T-003", started_at=iso(650)),
                "T-004": make_task(
                    "COMPLETED", id="T-004", started_at=iso(90), completed_at=iso(100)
                ),
                "T-005": make_task(
                    "FAILED", id="T-005", started_at=iso(10), failure={"at": iso(11)}
                ),
                "T-006": make_task(
                    "BLOCKED", id="T-006", started_at=iso(12), failure={"at": iso(13)}
                ),
                "T-007": make_task(
                    "COMPLETED",
                    id="T-007",
                    wave="W2",
                    started_at=iso(90),
                    completed_at=iso(100),
                ),
                "T-008": fresh_in_progress(id="T-008", started_at=iso(0)),
                "T-009": fresh_in_progress(
                    id="T-009", session_id=None, started_at=iso(780)
                ),
            },
        )
        snapshot = make_snapshot(state)
        results = freshness.classify_tasks(
            snapshot, snapshot.index, gates, now, None
        )
        self.assertEqual(sorted(results), [f"T-{i:03d}" for i in range(1, 10)])
        expected_states = {
            "T-001": "ACTIVE",
            "T-002": "WAITING",
            "T-003": "IDLE",
            "T-004": "COMPLETED",
            "T-005": "FAILED",
            "T-006": "BLOCKED",
            "T-007": "REVIEWING",
            "T-008": "STALE",
            "T-009": "UNKNOWN",
        }
        for task_id, expected_state in expected_states.items():
            self.assertEqual(results[task_id]["state"], expected_state, task_id)
        self.assertEqual(results["T-008"]["evidence_at"], iso(0))
        self.assertEqual(results["T-007"]["evidence_at"], iso(100))

        summary = freshness.summarize_freshness(
            snapshot, snapshot.index, gates, now, None
        )
        self.assertEqual(
            summary,
            {
                "evaluated_at": now.isoformat(),
                "thresholds": DEFAULT_THRESHOLDS,
                "total_tasks": 9,
                "counts": {state_name: 1 for state_name in freshness.FRESHNESS_STATES},
            },
        )

    def test_summary_empty_state_and_custom_thresholds(self) -> None:
        snapshot = make_snapshot(base_state(tasks={}))
        summary = freshness.summarize_freshness(
            snapshot,
            snapshot.index,
            gates,
            BASE + timedelta(seconds=5),
            {"active_ttl_seconds": 30, "stale_ttl_seconds": 90},
        )
        self.assertEqual(summary["total_tasks"], 0)
        self.assertEqual(summary["counts"], {state: 0 for state in freshness.FRESHNESS_STATES})
        self.assertEqual(summary["evaluated_at"], iso(5))
        self.assertEqual(
            summary["thresholds"],
            {"active_ttl_seconds": 30, "stale_ttl_seconds": 90},
        )

    def test_list_tasks_mapping_snapshot_aliases_and_purity(self) -> None:
        task_list = [
            make_task("PENDING", id="T-002"),
            fresh_in_progress(id="T-001", started_at=iso(0)),
        ]
        state = base_state(tasks=task_list)
        cfg = quality_config()
        snapshot = make_snapshot(state, cfg)
        state_before = copy.deepcopy(state)
        cfg_before = copy.deepcopy(cfg)
        task_before = copy.deepcopy(task_list[1])
        thresholds_before = copy.deepcopy(DEFAULT_THRESHOLDS)

        result = freshness.classify_freshness(
            {"state": state, "config": cfg, "index": store.build_index(state)},
            task_list[1],
            None,
            gates,
            BASE,
            dict(DEFAULT_THRESHOLDS),
        )
        self.assertEqual(
            set(result), {"state", "reason", "evidence_at", "thresholds"}
        )
        self.assertEqual(result["state"], "ACTIVE")
        self.assertEqual(result["thresholds"], DEFAULT_THRESHOLDS)
        self.assertEqual(state, state_before)
        self.assertEqual(cfg, cfg_before)
        self.assertEqual(task_list[1], task_before)

        classified = freshness.classify_tasks(
            snapshot, snapshot.index, gates, BASE, thresholds_before
        )
        self.assertEqual(list(classified), ["T-001", "T-002"])
        summary = freshness.summarize_freshness(
            snapshot, snapshot.index, gates, BASE, thresholds_before
        )
        self.assertEqual(summary["total_tasks"], 2)
        self.assertEqual(summary["counts"]["ACTIVE"], 1)
        self.assertEqual(summary["counts"]["WAITING"], 1)

        self.assertIs(freshness.classify_task, freshness.classify_freshness)
        self.assertIs(freshness.task_freshness, freshness.classify_freshness)
        self.assertIs(freshness.project_freshness_summary, freshness.summarize_freshness)
        self.assertIs(freshness.freshness_summary, freshness.summarize_freshness)
        self.assertIs(freshness.classify_project_tasks, freshness.classify_tasks)

    def test_thresholds_output_is_independent_copy(self) -> None:
        state = base_state()
        task = fresh_in_progress(started_at=iso(0))
        custom = {"active_ttl_seconds": 30, "stale_ttl_seconds": 60}
        first = classify(task, state=state, thresholds=custom)
        first["thresholds"]["active_ttl_seconds"] = 999
        second = classify(task, state=state, thresholds=custom)
        self.assertEqual(second["thresholds"], custom)


# --------------------------------------------------------------------------- fixture integration


class FixtureIntegrationTests(unittest.TestCase):
    def _temp_root(self) -> tempfile.TemporaryDirectory[str]:
        return tempfile.TemporaryDirectory(prefix="dashboard-freshness-test-")

    @staticmethod
    def _load(root: Path, project_id: str) -> Any:
        return store.load_snapshot(
            DashboardConfig(data_root=root, clock=lambda: FIXTURE_NOW), project_id
        )

    def test_healthy_fixture_matrix_evidence_and_summary(self) -> None:
        with self._temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            snapshot = self._load(root, info.project_id)
            results = freshness.classify_tasks(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(len(results), 20)
            expected = {
                "T-001": (
                    "COMPLETED",
                    "task_completed_no_pending_gate",
                    iso(62),
                ),
                "T-016": (
                    "REVIEWING",
                    "completed_task_pending_required_review_gates",
                    iso(265),
                ),
                "T-017": (
                    "ACTIVE",
                    "fresh_evidence_within_active_ttl",
                    iso(292),
                ),
                "T-018": ("WAITING", "pending_task", None),
                "T-019": ("FAILED", "task_failed", iso(253)),
                "T-020": ("BLOCKED", "task_blocked", iso(255)),
            }
            for task_id, (state_name, reason, evidence) in expected.items():
                declaration = results[task_id]
                self.assertEqual(declaration["state"], state_name, task_id)
                self.assertEqual(declaration["reason"], reason, task_id)
                self.assertEqual(declaration["evidence_at"], evidence, task_id)
                self.assertEqual(declaration["thresholds"], DEFAULT_THRESHOLDS)
                self.assertEqual(
                    set(declaration), {"state", "reason", "evidence_at", "thresholds"}
                )

            summary = freshness.summarize_freshness(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(
                summary,
                {
                    "evaluated_at": fixtures.FIXTURE_CLOCK,
                    "thresholds": DEFAULT_THRESHOLDS,
                    "total_tasks": 20,
                    "counts": {
                        "ACTIVE": 1,
                        "WAITING": 1,
                        "IDLE": 0,
                        "COMPLETED": 15,
                        "FAILED": 1,
                        "BLOCKED": 1,
                        "REVIEWING": 1,
                        "STALE": 0,
                        "UNKNOWN": 0,
                    },
                },
            )

            in_progress_task = snapshot.state["tasks"]["T-017"]
            direct = freshness.classify_freshness(
                snapshot,
                in_progress_task,
                snapshot.index,
                gates,
                FIXTURE_NOW,
                None,
            )
            self.assertEqual(direct, results["T-017"])
            idle = freshness.classify_freshness(
                snapshot,
                in_progress_task,
                snapshot.index,
                gates,
                FIXTURE_NOW + timedelta(seconds=113),
                None,
            )
            self.assertEqual(idle["state"], "IDLE")
            self.assertEqual(idle["evidence_at"], iso(292))
            stale = freshness.classify_freshness(
                snapshot,
                in_progress_task,
                snapshot.index,
                gates,
                FIXTURE_NOW + timedelta(seconds=593),
                None,
            )
            self.assertEqual(stale["state"], "STALE")
            self.assertEqual(stale["evidence_at"], iso(292))

    def test_large_fixture_matches_scale_fixture_freshness(self) -> None:
        with self._temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_large_root(root)
            snapshot = self._load(root, info.project_id)
            results = freshness.classify_tasks(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            scale_document = fixtures.build_scale_fixture_document()
            nodes = {node["id"]: node for node in scale_document["nodes"]}
            summary = freshness.summarize_freshness(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(len(results), 300)
            self.assertEqual(
                summary["counts"], scale_document["counts"]["freshness"]
            )
            self.assertEqual(summary["total_tasks"], 300)
            self.assertEqual(summary["evaluated_at"], fixtures.FIXTURE_CLOCK)
            self.assertEqual(
                summary["thresholds"], scale_document["thresholds"]
            )
            for task_id in (
                "T-001",
                "T-285",
                "T-286",
                "T-287",
                "T-288",
                "T-289",
                "T-290",
                "T-300",
            ):
                with self.subTest(task_id=task_id):
                    self.assertEqual(
                        results[task_id], nodes[task_id]["freshness"]
                    )
            for result in results.values():
                self.assertIn(result["state"], freshness.FRESHNESS_STATES)

    def test_open_model_violation_variant_blocks_referenced_task(self) -> None:
        with self._temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "open-model-violation")
            snapshot = self._load(root, info.project_id)
            results = freshness.classify_tasks(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(results["T-001"]["state"], "BLOCKED")
            self.assertEqual(
                results["T-001"]["reason"], "open_model_lock_violation"
            )
            self.assertEqual(results["T-001"]["evidence_at"], iso(62))
            self.assertEqual(results["T-017"]["state"], "ACTIVE")
            self.assertEqual(results["T-017"]["evidence_at"], iso(293))
            summary = freshness.summarize_freshness(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(summary["counts"]["BLOCKED"], 2)
            self.assertEqual(summary["counts"]["COMPLETED"], 14)

    def test_empty_delegations_variant_in_progress_missing_session(self) -> None:
        with self._temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-delegations")
            snapshot = self._load(root, info.project_id)
            task = snapshot.state["tasks"]["T-017"]
            result = freshness.classify_freshness(
                snapshot, task, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(result["state"], "UNKNOWN")
            self.assertEqual(result["reason"], "missing_session_id")
            self.assertEqual(result["evidence_at"], iso(292))

    def test_blockers_approvals_findings_variant_precedence(self) -> None:
        with self._temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(
                root, "blockers-approvals-findings"
            )
            snapshot = self._load(root, info.project_id)
            results = freshness.classify_tasks(
                snapshot, snapshot.index, gates, FIXTURE_NOW, None
            )
            self.assertEqual(results["T-017"]["state"], "WAITING")
            self.assertEqual(
                results["T-017"]["reason"], "requested_human_approval"
            )
            self.assertEqual(results["T-017"]["evidence_at"], iso(294))
            self.assertEqual(results["T-018"]["state"], "WAITING")
            self.assertEqual(results["T-018"]["reason"], "pending_task")
            self.assertIsNone(results["T-018"]["evidence_at"])
            self.assertEqual(results["T-016"]["state"], "REVIEWING")
            self.assertEqual(
                results["T-016"]["reason"],
                "completed_task_pending_required_review_gates",
            )
            # Rule 5 COMPLETED precedes WAITING(approval requested).
            self.assertEqual(results["T-001"]["state"], "COMPLETED")
            self.assertEqual(results["T-001"]["evidence_at"], iso(62))


# --------------------------------------------------------------------------- static contract


class StaticContractTests(unittest.TestCase):
    def test_freshness_module_imports_gates_and_has_no_io_or_wall_clock(self) -> None:
        source_path = Path(freshness.__file__)
        source = source_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_imports = {
            "os",
            "pathlib",
            "subprocess",
            "shutil",
            "tempfile",
            "socket",
            "io",
            "glob",
            "sys",
            "builtins",
            "json",
            "time",
            "random",
            "urllib",
            "http",
            "requests",
            "re",
        }
        allowed_from_roots = {
            "",
            "__future__",
            "collections",
            "datetime",
            "math",
            "typing",
            "config",
            "gates",
        }
        imports_gates = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertNotIn(root, forbidden_imports)
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                self.assertNotIn(root, forbidden_imports)
                self.assertIn(root, allowed_from_roots)
                if any(alias.name == "gates" for alias in node.names):
                    imports_gates = True
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    self.assertNotIn(
                        node.func.id, {"open", "eval", "exec", "compile", "__import__"}
                    )
            elif isinstance(node, ast.Attribute):
                if node.attr in {"now", "utcnow"} and isinstance(
                    node.value, ast.Name
                ):
                    self.assertNotEqual(node.value.id, "datetime")
        self.assertTrue(imports_gates, "freshness.py must import dashboard.gates")
        self.assertIn("wave_has_pending_required_gates", source)
        self.assertIn("_pending_required_gates", source)
        self.assertNotIn("open(", source)

        duplicated_gate_scoping = {
            "scoped_reviews",
            "execution_gate_summary",
            "planning_gate_summary",
            "final_gate_summary",
            "review_gate_summary",
            "effective_open_blocking_findings",
            "required_dimensions",
            "wave_generation",
            "summarize_gates",
            "open_findings_for_reviews",
        }
        defined_names = {
            node.name
            for node in tree.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        self.assertFalse(defined_names & duplicated_gate_scoping)

    def test_output_shape_constants_and_exact_states(self) -> None:
        self.assertEqual(
            freshness.FRESHNESS_STATES,
            (
                "ACTIVE",
                "WAITING",
                "IDLE",
                "COMPLETED",
                "FAILED",
                "BLOCKED",
                "REVIEWING",
                "STALE",
                "UNKNOWN",
            ),
        )
        result = classify(fresh_in_progress(started_at=iso(0)), state=base_state())
        self.assertEqual(set(result), {"state", "reason", "evidence_at", "thresholds"})
        self.assertEqual(set(result["thresholds"]), {"active_ttl_seconds", "stale_ttl_seconds"})
        self.assertTrue(result["reason"])
        self.assertTrue(all(ch.islower() or ch in "_-0123456789" for ch in result["reason"]))
        self.assertEqual(
            set(freshness.__all__),
            {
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
            },
        )


def tearDownModule() -> None:
    """Remove Python cache directories created by the allowed unittest command."""
    tests_dir = Path(__file__).resolve().parent
    dashboard_dir = tests_dir.parent
    for cache_dir in (dashboard_dir / "__pycache__", tests_dir / "__pycache__"):
        try:
            if cache_dir.is_dir() and not cache_dir.is_symlink():
                shutil.rmtree(cache_dir)
        except OSError:
            pass


if __name__ == "__main__":
    unittest.main()
