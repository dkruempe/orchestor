"""Unit and parity tests for derived review-gate summarization (T-003).

Coverage:
* planning scoped to current plan_version, global effective blocking findings;
* execution scoped to wave + generation, wave-id-wide across generations blockers;
* final scoped to final_round, global effective blocking findings;
* required dimensions from project config, present/missing/PASS/FAIL semantics;
* configured blocking severities, resolved/non-blocking findings, redaction;
* gate_status precedence (FAIL over PENDING, effective blockers fail a PASS);
* ``wave_has_pending_required_gates`` with completed tasks and precomputed summaries;
* self-contained local builders only: this module deliberately imports no
  T-006 fixture modules so it runs standalone with T-001/T-002/T-003 outputs
  (fixture-backed gate parity tests live in ``dashboard.tests.test_fixtures``).
"""
from __future__ import annotations

import ast
import copy
import json
import shutil
import unittest
from pathlib import Path
from typing import Any

from dashboard import gates

PLAN_DIMS = ("architecture", "feasibility", "security", "performance")
WAVE_DIMS = ("code", "testing", "security")
FINAL_DIMS = ("user_acceptance",)


def _config(
    *,
    blocking: tuple[str, ...] | None = ("Blocker", "High", "Mid"),
    plan_dims: tuple[str, ...] = PLAN_DIMS,
    wave_dims: tuple[str, ...] = WAVE_DIMS,
    final_dims: tuple[str, ...] = FINAL_DIMS,
) -> dict[str, Any]:
    quality: dict[str, Any] = {
        "plan_required_review_dimensions": list(plan_dims),
        "wave_required_review_dimensions": list(wave_dims),
        "final_required_review_dimensions": list(final_dims),
    }
    if blocking is not None:
        quality["blocking_severities"] = list(blocking)
    return {"quality": quality}


def _finding(
    fid: str,
    *,
    severity: str = "High",
    status: str = "OPEN",
    description: str = "finding description",
    component: str = "task T-001",
) -> dict[str, Any]:
    return {
        "id": fid,
        "severity": severity,
        "status": status,
        "category": "testing",
        "description": description,
        "evidence": "REVIEWS/index.md",
        "component": component,
        "fix": "fix",
        "acceptance": "acceptance",
    }


def _review(
    rid: str,
    *,
    phase: str,
    dimension: str,
    verdict: str,
    findings: list[dict[str, Any]] | None = None,
    plan_version: int | None = None,
    wave: str | None = None,
    wave_generation: int | None = None,
    round_number: int | None = None,
    created_at: str = "2026-12-30T12:00:00+00:00",
    reviewer: str = "reviewer",
) -> dict[str, Any]:
    review: dict[str, Any] = {
        "id": rid,
        "phase": phase,
        "reviewer": reviewer,
        "dimension": dimension,
        "verdict": verdict,
        "summary": "summary",
        "file": f".autonomous/projects/proj/REVIEWS/{phase}/{rid}.json",
        "created_at": created_at,
        "findings": [
            {**finding, "review_id": finding.get("review_id", rid)}
            for finding in (findings or [])
        ],
    }
    if plan_version is not None:
        review["plan_version"] = plan_version
    if wave is not None:
        review["wave"] = wave
    if wave_generation is not None:
        review["wave_generation"] = wave_generation
    if round_number is not None:
        review["round"] = round_number
    return review


def _state(
    reviews: list[dict[str, Any]] | None = None,
    *,
    plan_version: int = 2,
    final_round: int = 0,
    waves: dict[str, Any] | None = None,
    wave_order: list[str] | None = None,
) -> dict[str, Any]:
    waves = waves if waves is not None else {}
    return {
        "plan_version": plan_version,
        "final_round": final_round,
        "stage": "EXECUTING",
        "waves": waves,
        "wave_order": list(wave_order) if wave_order is not None else list(waves.keys()),
        "tasks": {},
        "reviews": list(reviews or []),
    }


def _projection_fields(finding: dict[str, Any]) -> list[str]:
    return ["id", "review_id", "severity", "status", "component", "description"]


# --------------------------------------------------------------------------- pure tests


class GateScopingTests(unittest.TestCase):
    def test_planning_scope_current_plan_version_and_global_effective_blockers(self) -> None:
        config = _config()
        old_open = _finding("F-000", severity="High", status="OPEN")
        arch_low = _finding("F-001", severity="Low", status="OPEN")
        arch_resolved = _finding("F-002", severity="Mid", status="RESOLVED")
        feasibility_mid = _finding("F-003", severity="Mid", status="OPEN")
        feasibility_low = _finding("F-004", severity="Low", status="OPEN")
        state = _state(
            [
                _review(
                    "RV-001",
                    phase="planning",
                    dimension="testing",
                    verdict="FAIL",
                    findings=[old_open],
                    plan_version=1,
                    created_at="2026-12-30T11:00:00+00:00",
                ),
                _review(
                    "RV-002",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    findings=[arch_low, arch_resolved],
                    plan_version=2,
                    created_at="2026-12-30T12:00:00+00:00",
                ),
                _review(
                    "RV-003",
                    phase="planning",
                    dimension="feasibility",
                    verdict="FAIL",
                    findings=[feasibility_mid, feasibility_low],
                    plan_version=2,
                    created_at="2026-12-30T12:01:00+00:00",
                ),
            ],
            plan_version=2,
        )
        snapshot_state = copy.deepcopy(state)
        snapshot_config = copy.deepcopy(config)

        summary = gates.planning_gate_summary(state, config)

        self.assertEqual(state, snapshot_state, "gate summarization must not mutate state")
        self.assertEqual(config, snapshot_config, "gate summarization must not mutate config")
        self.assertEqual(summary["scope"], "planning")
        self.assertEqual(summary["plan_version"], 2)
        self.assertIsNone(summary["wave"])
        self.assertIsNone(summary["wave_generation"])
        self.assertIsNone(summary["round"])
        self.assertEqual(summary["required_dimensions"], list(PLAN_DIMS))
        self.assertEqual(summary["scoped_review_ids"], ["RV-002", "RV-003"])
        self.assertEqual(
            summary["dimensions"],
            {
                "architecture": {"verdict": "PASS", "review_ids": ["RV-002"]},
                "feasibility": {"verdict": "FAIL", "review_ids": ["RV-003"]},
                "security": {"verdict": "MISSING", "review_ids": []},
                "performance": {"verdict": "MISSING", "review_ids": []},
            },
        )
        self.assertEqual(summary["present_dimensions"], ["architecture"])
        self.assertEqual(summary["missing_dimensions"], ["security", "performance"])
        self.assertEqual(summary["failed_dimensions"], ["feasibility"])
        self.assertEqual(summary["gate_status"], "FAIL")

        scoped_ids = [f["id"] for f in summary["scoped_open_findings"]]
        self.assertEqual(scoped_ids, ["F-001", "F-003", "F-004"])
        self.assertEqual(summary["scoped_open_findings_count"], 3)
        effective_ids = [f["id"] for f in summary["effective_open_blocking_findings"]]
        self.assertEqual(effective_ids, ["F-000", "F-003"])
        self.assertEqual(summary["effective_open_blocking_findings_count"], 2)
        self.assertEqual(summary["effective_scope"], "global")
        self.assertIs(summary["derived"], True)
        self.assertIs(summary["authoritative"], False)
        self.assertIn("orchestration/orchctl.py", summary["authority_note"])

    def test_planning_all_required_pass_but_global_open_blocker_fails(self) -> None:
        config = _config(plan_dims=("architecture", "testing"))
        passing = [
            _review(
                "RV-001",
                phase="planning",
                dimension="architecture",
                verdict="PASS",
                plan_version=1,
            ),
            _review(
                "RV-002",
                phase="planning",
                dimension="testing",
                verdict="PASS",
                plan_version=1,
            ),
        ]
        state = _state(passing, plan_version=1)

        clean = gates.planning_gate_summary(state, config)
        self.assertEqual(clean["gate_status"], "PASS")
        self.assertEqual(clean["present_dimensions"], ["architecture", "testing"])
        self.assertEqual(clean["missing_dimensions"], [])
        self.assertEqual(clean["failed_dimensions"], [])
        self.assertEqual(clean["effective_open_blocking_findings_count"], 0)

        # A resolved blocker in an old plan version does not gate.
        old_resolved = _review(
            "RV-003",
            phase="planning",
            dimension="testing",
            verdict="FAIL",
            findings=[_finding("F-010", severity="High", status="RESOLVED")],
            plan_version=0,
        )
        state["reviews"].append(old_resolved)
        self.assertEqual(
            gates.planning_gate_summary(state, config)["gate_status"], "PASS"
        )

        # An open blocking finding from any phase/revision blocks planning globally,
        # even when every required current-version dimension is PASS.
        cross_phase = _review(
            "RV-004",
            phase="execution",
            dimension="security",
            verdict="FAIL",
            findings=[_finding("F-011", severity="Mid", status="OPEN")],
            wave="W1",
            wave_generation=0,
        )
        state["reviews"].append(cross_phase)
        blocked = gates.planning_gate_summary(state, config)
        self.assertEqual(blocked["present_dimensions"], ["architecture", "testing"])
        self.assertEqual(blocked["failed_dimensions"], [])
        self.assertEqual(blocked["effective_open_blocking_findings_count"], 1)
        self.assertEqual(
            [f["id"] for f in blocked["effective_open_blocking_findings"]], ["F-011"]
        )
        self.assertEqual(blocked["gate_status"], "FAIL")

    def test_execution_scope_wave_generation_and_wave_wide_effective_findings(self) -> None:
        config = _config(wave_dims=WAVE_DIMS)
        state = _state(
            [
                _review(
                    "RV-100",
                    phase="planning",
                    dimension="testing",
                    verdict="FAIL",
                    findings=[_finding("F-100", severity="High", status="OPEN")],
                    plan_version=2,
                ),
                _review(
                    "RV-101",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    findings=[
                        _finding("F-101", severity="High", status="OPEN", description="old gen")
                    ],
                    wave="W1",
                    wave_generation=1,
                    created_at="2026-12-30T11:00:00+00:00",
                ),
                _review(
                    "RV-102",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    findings=[_finding("F-102", severity="Low", status="OPEN")],
                    wave="W1",
                    wave_generation=2,
                    created_at="2026-12-30T12:00:00+00:00",
                ),
                _review(
                    "RV-103",
                    phase="execution",
                    dimension="testing",
                    verdict="FAIL",
                    findings=[_finding("F-103", severity="Mid", status="OPEN")],
                    wave="W1",
                    wave_generation=2,
                    created_at="2026-12-30T12:01:00+00:00",
                ),
                _review(
                    "RV-104",
                    phase="execution",
                    dimension="security",
                    verdict="FAIL",
                    findings=[_finding("F-104", severity="High", status="OPEN")],
                    wave="W2",
                    wave_generation=1,
                ),
            ],
            plan_version=2,
            waves={
                "W1": {"id": "W1", "status": "IN_PROGRESS", "generation": 2},
                "W2": {"id": "W2", "status": "PENDING", "generation": 1},
            },
            wave_order=["W1", "W2"],
        )

        w1 = gates.execution_gate_summary(state, "W1", config)
        self.assertEqual(w1["scope"], "execution")
        self.assertEqual(w1["plan_version"], 2)
        self.assertEqual(w1["wave"], "W1")
        self.assertEqual(w1["wave_generation"], 2)
        self.assertIsNone(w1["round"])
        self.assertEqual(w1["required_dimensions"], list(WAVE_DIMS))
        self.assertEqual(w1["scoped_review_ids"], ["RV-102", "RV-103"])
        self.assertEqual(
            w1["dimensions"],
            {
                "code": {"verdict": "PASS", "review_ids": ["RV-102"]},
                "testing": {"verdict": "FAIL", "review_ids": ["RV-103"]},
                "security": {"verdict": "MISSING", "review_ids": []},
            },
        )
        self.assertEqual(w1["present_dimensions"], ["code"])
        self.assertEqual(w1["missing_dimensions"], ["security"])
        self.assertEqual(w1["failed_dimensions"], ["testing"])
        # Old-generation and other-wave/planning findings never enter the scoped set.
        self.assertEqual(
            [f["id"] for f in w1["scoped_open_findings"]], ["F-102", "F-103"]
        )
        self.assertEqual(w1["scoped_open_findings_count"], 2)
        # Effective scope is wave-id-wide across generations, not other waves/phases.
        self.assertEqual(
            [f["id"] for f in w1["effective_open_blocking_findings"]],
            ["F-101", "F-103"],
        )
        self.assertEqual(w1["effective_open_blocking_findings_count"], 2)
        self.assertEqual(w1["effective_scope"], "wave_id_wide_across_generations")
        self.assertEqual(w1["gate_status"], "FAIL")

        w2 = gates.execution_gate_summary(state, "W2", config)
        self.assertEqual(
            [f["id"] for f in w2["effective_open_blocking_findings"]], ["F-104"]
        )
        self.assertEqual(
            [f["id"] for f in w2["scoped_open_findings"]], ["F-104"]
        )
        self.assertEqual(w2["failed_dimensions"], ["security"])

        # Old-generation PASS review must not satisfy a current-generation dimension.
        state_without_current_code = copy.deepcopy(state)
        state_without_current_code["reviews"] = [
            r for r in state_without_current_code["reviews"] if r["id"] != "RV-102"
        ]
        w1_missing_code = gates.execution_gate_summary(state_without_current_code, "W1", config)
        self.assertEqual(w1_missing_code["dimensions"]["code"]["verdict"], "MISSING")
        self.assertIn("code", w1_missing_code["missing_dimensions"])
        self.assertEqual(w1_missing_code["scoped_review_ids"], ["RV-103"])
        # The old-generation open finding still blocks the wave gate effectively.
        self.assertEqual(
            [f["id"] for f in w1_missing_code["effective_open_blocking_findings"]],
            ["F-101", "F-103"],
        )

    def test_execution_pass_ignores_old_generation_and_resolved_findings(self) -> None:
        config = _config(wave_dims=WAVE_DIMS)
        state = _state(
            [
                _review(
                    "RV-200",
                    phase="execution",
                    dimension="security",
                    verdict="FAIL",
                    findings=[
                        _finding("F-200", severity="High", status="RESOLVED"),
                        _finding("F-201", severity="Low", status="OPEN", description="old low"),
                    ],
                    wave="W1",
                    wave_generation=1,
                ),
                _review(
                    "RV-201",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    findings=[_finding("F-202", severity="Low", status="OPEN")],
                    wave="W1",
                    wave_generation=2,
                ),
                _review(
                    "RV-202",
                    phase="execution",
                    dimension="testing",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
                _review(
                    "RV-203",
                    phase="execution",
                    dimension="security",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
            ],
            waves={"W1": {"id": "W1", "status": "IN_PROGRESS", "generation": 2}},
            wave_order=["W1"],
        )

        summary = gates.execution_gate_summary(state, "W1", config)
        self.assertEqual(summary["gate_status"], "PASS")
        self.assertEqual(summary["present_dimensions"], ["code", "security", "testing"])
        self.assertEqual(summary["missing_dimensions"], [])
        self.assertEqual(summary["failed_dimensions"], [])
        self.assertEqual(summary["scoped_review_ids"], ["RV-201", "RV-202", "RV-203"])
        self.assertEqual(
            [f["id"] for f in summary["scoped_open_findings"]], ["F-202"]
        )
        self.assertEqual(summary["scoped_open_findings_count"], 1)
        self.assertEqual(summary["effective_open_blocking_findings"], [])
        self.assertEqual(summary["effective_open_blocking_findings_count"], 0)

    def test_final_scope_round_pass_precedence_and_global_blockers(self) -> None:
        config = _config(final_dims=FINAL_DIMS)
        state = _state(
            [
                _review(
                    "RV-300",
                    phase="planning",
                    dimension="testing",
                    verdict="FAIL",
                    findings=[_finding("F-300", severity="High", status="OPEN")],
                    plan_version=2,
                ),
                _review(
                    "RV-301",
                    phase="execution",
                    dimension="security",
                    verdict="FAIL",
                    findings=[_finding("F-301", severity="High", status="OPEN")],
                    wave="W1",
                    wave_generation=1,
                ),
                _review(
                    "RV-302",
                    phase="final",
                    dimension="user_acceptance",
                    verdict="FAIL",
                    findings=[_finding("F-302", severity="High", status="OPEN")],
                    round_number=1,
                    created_at="2026-12-30T11:00:00+00:00",
                ),
                _review(
                    "RV-303",
                    phase="final",
                    dimension="user_acceptance",
                    verdict="FAIL",
                    findings=[_finding("F-303", severity="Mid", status="OPEN")],
                    round_number=2,
                    created_at="2026-12-30T12:00:00+00:00",
                ),
            ],
            plan_version=2,
            final_round=2,
            waves={"W1": {"id": "W1", "status": "ACCEPTED", "generation": 1}},
            wave_order=["W1"],
        )

        failed = gates.final_gate_summary(state, config)
        self.assertEqual(failed["scope"], "final")
        self.assertEqual(failed["plan_version"], 2)
        self.assertIsNone(failed["wave"])
        self.assertIsNone(failed["wave_generation"])
        self.assertEqual(failed["round"], 2)
        self.assertEqual(failed["required_dimensions"], ["user_acceptance"])
        self.assertEqual(failed["scoped_review_ids"], ["RV-303"])
        self.assertEqual(
            failed["dimensions"],
            {"user_acceptance": {"verdict": "FAIL", "review_ids": ["RV-303"]}},
        )
        self.assertEqual(failed["failed_dimensions"], ["user_acceptance"])
        self.assertEqual(failed["missing_dimensions"], [])
        self.assertEqual(
            [f["id"] for f in failed["scoped_open_findings"]], ["F-303"]
        )
        # Global effective scope picks up the old final round, planning and execution.
        self.assertEqual(
            [f["id"] for f in failed["effective_open_blocking_findings"]],
            ["F-300", "F-301", "F-302", "F-303"],
        )
        self.assertEqual(failed["effective_open_blocking_findings_count"], 4)
        self.assertEqual(failed["effective_scope"], "global")
        self.assertEqual(failed["gate_status"], "FAIL")

        # PASS review in the current final round takes verdict precedence, but the
        # global open blockers still fail the final gate (matching orchctl).
        pass_review = _review(
            "RV-304",
            phase="final",
            dimension="user_acceptance",
            verdict="PASS",
            findings=[_finding("F-304", severity="Low", status="OPEN")],
            round_number=2,
            created_at="2026-12-30T12:01:00+00:00",
        )
        state["reviews"].append(pass_review)
        precedence = gates.final_gate_summary(state, config)
        self.assertEqual(
            precedence["dimensions"]["user_acceptance"]["verdict"], "PASS"
        )
        self.assertEqual(
            precedence["dimensions"]["user_acceptance"]["review_ids"], ["RV-303", "RV-304"]
        )
        self.assertEqual(precedence["present_dimensions"], ["user_acceptance"])
        self.assertEqual(precedence["failed_dimensions"], [])
        self.assertEqual(
            [f["id"] for f in precedence["scoped_open_findings"]], ["F-303", "F-304"]
        )
        self.assertEqual(precedence["effective_open_blocking_findings_count"], 4)
        self.assertEqual(precedence["gate_status"], "FAIL")

        # Resolve every blocking finding; only a Low scoped finding remains open.
        for review in state["reviews"]:
            for finding in review["findings"]:
                if finding["severity"] in ("Blocker", "High", "Mid"):
                    finding["status"] = "RESOLVED"
        clean = gates.final_gate_summary(state, config)
        self.assertEqual(clean["effective_open_blocking_findings"], [])
        self.assertEqual(clean["effective_open_blocking_findings_count"], 0)
        self.assertEqual(clean["scoped_open_findings_count"], 1)
        self.assertEqual(clean["gate_status"], "PASS")

    def test_missing_and_fail_dimension_statuses_and_precedence(self) -> None:
        config = _config(plan_dims=("architecture", "feasibility", "security"))
        state = _state(
            [
                _review(
                    "RV-400",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    findings=[_finding("F-400", severity="Low", status="OPEN")],
                    plan_version=1,
                )
            ],
            plan_version=1,
        )
        pending = gates.planning_gate_summary(state, config)
        self.assertEqual(pending["gate_status"], "PENDING")
        self.assertEqual(pending["present_dimensions"], ["architecture"])
        self.assertEqual(pending["missing_dimensions"], ["feasibility", "security"])
        self.assertEqual(pending["failed_dimensions"], [])
        self.assertEqual(pending["dimensions"]["feasibility"]["verdict"], "MISSING")

        state["reviews"].append(
            _review(
                "RV-401",
                phase="planning",
                dimension="feasibility",
                verdict="FAIL",
                findings=[_finding("F-401", severity="Mid", status="OPEN")],
                plan_version=1,
            )
        )
        failed_while_missing = gates.planning_gate_summary(state, config)
        self.assertEqual(failed_while_missing["gate_status"], "FAIL")
        self.assertEqual(failed_while_missing["missing_dimensions"], ["security"])
        self.assertEqual(failed_while_missing["failed_dimensions"], ["feasibility"])
        self.assertEqual(failed_while_missing["effective_open_blocking_findings_count"], 1)

        state["reviews"].append(
            _review(
                "RV-402",
                phase="planning",
                dimension="security",
                verdict="PASS",
                plan_version=1,
            )
        )
        still_failed = gates.planning_gate_summary(state, config)
        self.assertEqual(still_failed["missing_dimensions"], [])
        self.assertEqual(still_failed["failed_dimensions"], ["feasibility"])
        self.assertEqual(still_failed["present_dimensions"], ["architecture", "security"])
        self.assertEqual(still_failed["gate_status"], "FAIL")

    def test_blocking_severities_and_required_dimensions_come_from_config(self) -> None:
        # Custom blocking severities: only Blocker blocks.
        config = _config(blocking=("Blocker",), plan_dims=("architecture",))
        state = _state(
            [
                _review(
                    "RV-500",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    findings=[
                        _finding("F-500", severity="High", status="OPEN"),
                        _finding("F-501", severity="Mid", status="OPEN"),
                    ],
                    plan_version=1,
                )
            ],
            plan_version=1,
        )
        high_mid = gates.planning_gate_summary(state, config)
        self.assertEqual(high_mid["effective_open_blocking_findings"], [])
        self.assertEqual(high_mid["scoped_open_findings_count"], 2)
        self.assertEqual(high_mid["gate_status"], "PASS")

        state["reviews"][0]["findings"].append(_finding("F-502", severity="Blocker", status="OPEN"))
        blocker = gates.planning_gate_summary(state, config)
        self.assertEqual(
            [f["id"] for f in blocker["effective_open_blocking_findings"]], ["F-502"]
        )
        self.assertEqual(blocker["effective_open_blocking_findings_count"], 1)
        self.assertEqual(blocker["gate_status"], "FAIL")

        # Empty blocking list disables blocking findings entirely.
        no_blocking = gates.planning_gate_summary(
            state, _config(blocking=(), plan_dims=("architecture",))
        )
        self.assertEqual(no_blocking["effective_open_blocking_findings"], [])
        self.assertEqual(no_blocking["gate_status"], "PASS")

        # Missing config keys fall back to canonical defaults.
        self.assertEqual(
            gates.blocking_severities({}), ["Blocker", "High", "Mid"]
        )
        self.assertEqual(
            gates.blocking_severities({"quality": {"blocking_severities": ["High"]}}),
            ["High"],
        )
        self.assertEqual(
            gates.required_dimensions({}, "planning"),
            list(gates.DEFAULT_PLAN_REQUIRED_DIMENSIONS),
        )
        self.assertEqual(
            gates.required_dimensions({}, "execution"),
            ["code", "testing", "security"],
        )
        self.assertEqual(
            gates.required_dimensions({}, "final"), ["user_acceptance"]
        )

        # Custom required dimensions drive missing/failed/present sets.
        custom = _config(plan_dims=("custom-dim",))
        custom_state = _state(
            [
                _review(
                    "RV-501",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    plan_version=1,
                )
            ],
            plan_version=1,
        )
        custom_summary = gates.planning_gate_summary(custom_state, custom)
        self.assertEqual(custom_summary["required_dimensions"], ["custom-dim"])
        self.assertEqual(custom_summary["missing_dimensions"], ["custom-dim"])
        self.assertEqual(custom_summary["present_dimensions"], ["architecture"])
        self.assertEqual(custom_summary["gate_status"], "PENDING")

        # Explicit unconfigured scope key in quality falls back to defaults per scope.
        partial = _config(plan_dims=("architecture",))
        partial["quality"].pop("wave_required_review_dimensions")
        self.assertEqual(
            gates.required_dimensions(partial, "execution"),
            ["code", "testing", "security"],
        )

    def test_finding_projections_are_redacted_counts_accurate_and_inputs_untouched(self) -> None:
        config = _config(plan_dims=("architecture",))
        raw_finding = _finding(
            "F-600",
            severity="High",
            status="OPEN",
            description=(
                "leak ses_CANARY_SESSION_ABC at /home/canary/secret/file.txt and "
                "token_path=.opencode/plugins/.runtime-token"
            ),
            component="task T-001 session_id=plain-canary-session",
        )
        resolved = _finding(
            "F-601",
            severity="Blocker",
            status="RESOLVED",
            description="resolved blocker ses_RESOLVED_CANARY",
        )
        low = _finding(
            "F-602",
            severity="Low",
            status="OPEN",
            description="low advisory note",
            component="wave W1",
        )
        state = _state(
            [
                _review(
                    "RV-600",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    findings=[raw_finding, resolved, low],
                    plan_version=1,
                )
            ],
            plan_version=1,
        )
        snapshot_state = copy.deepcopy(state)
        snapshot_config = copy.deepcopy(config)

        summary = gates.planning_gate_summary(state, config)
        self.assertEqual(state, snapshot_state)
        self.assertEqual(config, snapshot_config)

        self.assertEqual(
            [f["id"] for f in summary["scoped_open_findings"]], ["F-600", "F-602"]
        )
        self.assertEqual(summary["scoped_open_findings_count"], 2)
        self.assertEqual(
            [f["id"] for f in summary["effective_open_blocking_findings"]], ["F-600"]
        )
        self.assertEqual(summary["effective_open_blocking_findings_count"], 1)
        self.assertEqual(summary["gate_status"], "FAIL")

        for finding in (
            summary["scoped_open_findings"] + summary["effective_open_blocking_findings"]
        ):
            self.assertEqual(list(finding.keys()), _projection_fields(finding))
            self.assertIn(finding["severity"], ("High", "Low"))
            self.assertIn(finding["status"], ("OPEN",))
        effective_finding = summary["effective_open_blocking_findings"][0]
        self.assertEqual(effective_finding["id"], "F-600")
        self.assertEqual(effective_finding["review_id"], "RV-600")
        self.assertEqual(effective_finding["severity"], "High")
        self.assertEqual(effective_finding["status"], "OPEN")

        dumped = json.dumps(summary, sort_keys=True)
        for raw in (
            "ses_CANARY_SESSION_ABC",
            "/home/canary/secret/file.txt",
            ".runtime-token",
            "plain-canary-session",
            "ses_RESOLVED_CANARY",
        ):
            self.assertNotIn(raw, dumped, f"raw canary remained in output: {raw}")
        for placeholder in (
            "ses_<redacted>",
            "<path>",
            "<token-path>",
            "<redacted-session>",
        ):
            self.assertIn(placeholder, dumped)

        # Direct helper exports use the same redacted projection and filtering.
        direct_effective = gates.effective_open_blocking_findings(
            state, config, "planning"
        )
        self.assertEqual(direct_effective, summary["effective_open_blocking_findings"])
        direct_scoped = gates.open_findings_for_reviews(
            gates.scoped_reviews(state, "planning")
        )
        self.assertEqual(direct_scoped, summary["scoped_open_findings"])

    def test_summarize_gates_all_scopes_wave_order_and_no_plan(self) -> None:
        config = _config(
            plan_dims=("architecture",),
            wave_dims=("code", "testing"),
            final_dims=("user_acceptance",),
        )
        state = _state(
            [
                _review(
                    "RV-700",
                    phase="planning",
                    dimension="architecture",
                    verdict="PASS",
                    plan_version=1,
                ),
                _review(
                    "RV-701",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    wave="W2",
                    wave_generation=1,
                ),
                _review(
                    "RV-702",
                    phase="execution",
                    dimension="testing",
                    verdict="PASS",
                    wave="W2",
                    wave_generation=1,
                ),
            ],
            plan_version=1,
            waves={
                "W2": {"id": "W2", "status": "IN_PROGRESS", "generation": 1},
                "W1": {"id": "W1", "status": "ACCEPTED", "generation": 3},
            },
            wave_order=["W1", "W2"],
        )
        summary = gates.summarize_gates(state, config)
        self.assertEqual(list(summary.keys()), ["planning", "execution", "final"])
        self.assertEqual([w["wave"] for w in summary["execution"]], ["W1", "W2"])
        self.assertEqual(summary["planning"]["gate_status"], "PASS")
        self.assertEqual(summary["execution"][0]["gate_status"], "PENDING")
        self.assertEqual(summary["execution"][0]["wave_generation"], 3)
        self.assertEqual(summary["execution"][1]["gate_status"], "PASS")
        self.assertEqual(summary["final"]["gate_status"], "PENDING")
        for scope_summary in [summary["planning"], *summary["execution"], summary["final"]]:
            self.assertIs(scope_summary["derived"], True)
            self.assertIs(scope_summary["authoritative"], False)
            self.assertIn("orchestration/orchctl.py", scope_summary["authority_note"])

        # No-plan state yields empty execution list and PENDING planning/final.
        no_plan = gates.summarize_gates(
            {"plan_version": 0, "final_round": 0, "reviews": [], "waves": {}, "wave_order": []},
            config,
        )
        self.assertEqual(no_plan["execution"], [])
        self.assertEqual(no_plan["planning"]["gate_status"], "PENDING")
        self.assertEqual(no_plan["final"]["gate_status"], "PENDING")
        self.assertEqual(no_plan["planning"]["missing_dimensions"], ["architecture"])
        self.assertEqual(no_plan["final"]["missing_dimensions"], ["user_acceptance"])

    def test_review_gate_summary_dispatcher_and_purity(self) -> None:
        config = _config()
        state = _state(
            waves={"W1": {"id": "W1", "status": "IN_PROGRESS", "generation": 1}},
            wave_order=["W1"],
        )
        self.assertEqual(
            gates.review_gate_summary(state, config, "planning"),
            gates.planning_gate_summary(state, config),
        )
        self.assertEqual(
            gates.review_gate_summary(state, config, "execution", "W1"),
            gates.execution_gate_summary(state, "W1", config),
        )
        self.assertEqual(
            gates.review_gate_summary(state, config, "final"),
            gates.final_gate_summary(state, config),
        )
        with self.assertRaises(ValueError):
            gates.review_gate_summary(state, config, "execution")
        with self.assertRaises(ValueError):
            gates.review_gate_summary(state, config, "unknown")

        source = Path(gates.__file__).read_text(encoding="utf-8")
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
        }
        forbidden_names = {"open", "eval", "exec", "compile", "__import__"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], forbidden_imports)
            elif isinstance(node, ast.ImportFrom):
                root = (node.module or "").split(".")[0]
                self.assertNotIn(root, forbidden_imports)
                self.assertIn(
                    node.module or "",
                    {"__future__", "collections.abc", "typing", "redaction", ""},
                )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, forbidden_names)
        self.assertNotIn("open(", source)


class WavePendingRequiredGateTests(unittest.TestCase):
    def _pending_state(self, reviews: list[dict[str, Any]]) -> dict[str, Any]:
        return _state(
            reviews,
            plan_version=1,
            waves={"W1": {"id": "W1", "status": "IN_PROGRESS", "generation": 2}},
            wave_order=["W1"],
        )

    def _completed_task_state(self, reviews: list[dict[str, Any]]) -> dict[str, Any]:
        state = self._pending_state(reviews)
        state["tasks"] = {
            "T-001": {"id": "T-001", "wave": "W1", "status": "COMPLETED"},
            "T-002": {"id": "T-002", "wave": "W1", "status": "COMPLETED"},
        }
        return state

    def test_completed_task_wave_with_missing_reviews_is_pending(self) -> None:
        config = _config(wave_dims=("code", "testing"))
        state = self._completed_task_state([])
        self.assertTrue(
            any(t["status"] == "COMPLETED" for t in state["tasks"].values())
        )
        summary = gates.execution_gate_summary(state, "W1", config)
        self.assertEqual(summary["gate_status"], "PENDING")
        self.assertEqual(summary["missing_dimensions"], ["code", "testing"])
        self.assertTrue(
            gates.wave_has_pending_required_gates(state, "W1", config)
        )

    def test_wave_pending_true_for_missing_failed_and_effective_blockers(self) -> None:
        config = _config(wave_dims=("code", "testing"))
        # Only one required dimension PASS: still pending missing testing.
        state = self._completed_task_state(
            [
                _review(
                    "RV-800",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                )
            ]
        )
        self.assertTrue(gates.wave_has_pending_required_gates(state, "W1", config))

        # Required PASS dimensions, but an old-generation open blocking finding
        # keeps the wave gate FAIL -> pending.
        passing_state = self._completed_task_state(
            [
                _review(
                    "RV-801",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
                _review(
                    "RV-802",
                    phase="execution",
                    dimension="testing",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
                _review(
                    "RV-803",
                    phase="execution",
                    dimension="security",
                    verdict="FAIL",
                    findings=[_finding("F-800", severity="High", status="OPEN")],
                    wave="W1",
                    wave_generation=1,
                ),
            ]
        )
        blocked = gates.execution_gate_summary(passing_state, "W1", config)
        self.assertEqual(blocked["gate_status"], "FAIL")
        self.assertEqual(blocked["effective_open_blocking_findings_count"], 1)
        self.assertTrue(
            gates.wave_has_pending_required_gates(passing_state, "W1", config)
        )

        # Resolving the old-generation blocker makes the wave required gates PASS.
        for review in passing_state["reviews"]:
            for finding in review["findings"]:
                finding["status"] = "RESOLVED"
        clean = gates.execution_gate_summary(passing_state, "W1", config)
        self.assertEqual(clean["gate_status"], "PASS")
        self.assertFalse(
            gates.wave_has_pending_required_gates(passing_state, "W1", config)
        )

        # FAIL dimension without open blocker still keeps the gate pending/unsatisfied.
        state["reviews"].append(
            _review(
                "RV-804",
                phase="execution",
                dimension="testing",
                verdict="FAIL",
                findings=[_finding("F-801", severity="High", status="RESOLVED")],
                wave="W1",
                wave_generation=2,
            )
        )
        failed = gates.execution_gate_summary(state, "W1", config)
        self.assertEqual(failed["gate_status"], "FAIL")
        self.assertEqual(failed["effective_open_blocking_findings_count"], 0)
        self.assertTrue(gates.wave_has_pending_required_gates(state, "W1", config))

    def test_gate_summary_parameter_forms_and_unknown_wave(self) -> None:
        config = _config(wave_dims=("code", "testing"))
        pending_state = self._completed_task_state([])
        full = gates.summarize_gates(pending_state, config)
        execution_scope = full["execution"][0]
        self.assertTrue(gates.wave_has_pending_required_gates(pending_state, "W1", config, full))
        self.assertTrue(
            gates.wave_has_pending_required_gates(
                pending_state, "W1", config, full["execution"]
            )
        )
        self.assertTrue(
            gates.wave_has_pending_required_gates(
                pending_state, "W1", config, execution_scope
            )
        )
        self.assertTrue(
            gates.wave_has_pending_required_gates(
                pending_state, "W1", config, {"W1": execution_scope}
            )
        )
        self.assertTrue(
            gates.wave_has_pending_required_gates(
                pending_state,
                "W1",
                config,
                [{"id": "W1", "gate_summary": execution_scope}],
            )
        )

        passing_state = self._completed_task_state(
            [
                _review(
                    "RV-900",
                    phase="execution",
                    dimension="code",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
                _review(
                    "RV-901",
                    phase="execution",
                    dimension="testing",
                    verdict="PASS",
                    wave="W1",
                    wave_generation=2,
                ),
            ]
        )
        passing_full = gates.summarize_gates(passing_state, config)
        passing_scope = passing_full["execution"][0]
        self.assertFalse(
            gates.wave_has_pending_required_gates(passing_state, "W1", config, passing_full)
        )
        self.assertFalse(
            gates.wave_has_pending_required_gates(
                passing_state, "W1", config, passing_full["execution"]
            )
        )
        self.assertFalse(
            gates.wave_has_pending_required_gates(passing_state, "W1", config, passing_scope)
        )
        self.assertFalse(
            gates.wave_has_pending_required_gates(
                passing_state, "W1", config, {"W1": passing_scope}
            )
        )

        # Unknown wave has no current-generation PASS reviews -> pending (safe).
        self.assertTrue(
            gates.wave_has_pending_required_gates(passing_state, "W-UNKNOWN", config)
        )


def tearDownModule() -> None:
    """Remove Python cache directories created by the allowed unittest command.

    The project permits ``python3 -m unittest ...`` without ``-B``, so importing
    dashboard test modules writes ``__pycache__`` under ``dashboard`` and
    ``dashboard/tests``.  Removing only those generated cache directories keeps
    the repository workspace limited to owned source changes; no project state,
    fixtures or canonical files are touched.
    """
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
