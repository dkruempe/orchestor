"""Tests for the Phase 2 project listing and project detail read models (T-009).

Covers healthy and empty listings, deterministic ordering, isolated
corrupt/missing/unreadable/symlink degradation, state-only lightweight
indicators with zero orchctl spawns, readiness-health precedence, canonical
project detail rollups/projections, freshness/gate/model-lock/adapter parity,
unknown/path-like/symlink 404 handling, structured 503 errors, redaction
canaries and read-only/no-direct-secret-access guarantees.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard import freshness, gates, orchctl_adapter, projects_api, redaction, store
from dashboard.config import DashboardConfig, PROJECT_DETAIL_FIELDS
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
PLUGIN_SHA = "c" * 64
TOKEN_SHA = "a" * 64
CANARY_SES = "ses_CANARY_project_detail_123"
CANARY_PLAIN = "plain-canary-project-detail-456"
CANARY_TOKEN_HASH = "e" * 64
CANARY_TOKEN_VALUE = "f" * 64


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_config(root: Path, clock: Any = None, **kwargs: Any) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
        **kwargs,
    )


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def fingerprint_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    result: dict[str, tuple[Any, ...]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        for name in sorted(dirnames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISDIR(st.st_mode):
                result[rel] = ("dir", st.st_mode & 0o777)
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    digest = "<unreadable>"
                result[rel] = ("file", digest, st.st_mode & 0o777, st.st_mtime_ns, st.st_size)
    return result


def canonical_consistency(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "overall": "CONFIGURATION_VERIFIED",
        "pass": True,
        "configured_agents": 29,
        "consistent_agents": 29,
        "delegation_checks": 0,
        "verified_delegations": 0,
        "configuration_verified_delegations": 0,
        "runtime_observations": 0,
        "runtime_verified_tasks": 0,
        "tasks_with_sessions": 0,
        "runtime_verified_reviews": 0,
        "reviews_with_sessions": 0,
        "tasks_without_sessions": 0,
        "runtime_coverage": "UNAVAILABLE",
        "mismatches": 0,
        "historical_violations": 0,
        "historical_mismatch_observations": 0,
        "runtime_status": "UNAVAILABLE",
        "runtime_evidence_source": "opencode experimental.model.resolve plugin hook (dispatch-level)",
        "latest_mismatch": None,
        "verification_levels": {
            "configuration": "fails on role/fallback model config, agent model pins, plugin hash drift, opencode.json mismatch",
            "delegation": "parent/child session-API resolved model checks (CONFIGURATION_VERIFIED); mismatch blocks",
            "runtime": "matching plugin model-resolve observation required for tasks with session_id (VERIFIED)",
        },
        "limitations": [
            "VERIFIED means OpenCode dispatch/runtime metadata matched the lock, not provider-side attestation.",
            "compaction/generate request kinds are registered under the same hook but were not independently triggered in V2.7 discovery.",
            "tasks without session_id (scripted harness) are CONFIGURATION_VERIFIED only.",
        ],
    }
    payload.update(overrides)
    return payload


def canonical_model_lock(project_id: str, **overrides: Any) -> dict[str, Any]:
    del project_id
    payload: dict[str, Any] = {
        "model_id": fixtures.MODEL_ID,
        "provider_id": fixtures.PROVIDER_ID,
        "model": fixtures.MODEL_NAME,
        "variant": fixtures.MODEL_VARIANT,
        "version": 1,
        "source": "opencode-session-api",
        "created_at": "2026-12-30T12:00:01+00:00",
        "plugin_sha256": PLUGIN_SHA,
        "runtime_enforcement": "local_plugin",
        "migrations": 0,
    }
    payload.update(overrides)
    return payload


def status_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "approved_plan_version": 1,
        "current_wave": "W4",
        "updated_at": "2026-12-30T12:05:00+00:00",
        "tasks": {"T-001": "IN_PROGRESS"},
        "waves": {"W4": "IN_PROGRESS"},
        "model_lock": canonical_model_lock(project_id),
        "model_consistency": canonical_consistency(),
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-002."],
    }
    payload.update(overrides)
    return payload


def validate_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "project_id": project_id,
        "stage": "EXECUTING",
        "errors": [],
        "warnings": [],
        "counts": {"errors": 0, "warnings": 0},
        "model_lock": canonical_model_lock(project_id),
        "model_consistency": canonical_consistency(),
    }
    payload.update(overrides)
    return payload


def recover_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "current_wave": "W4",
        "validation_errors": [],
        "warnings": [],
        "model_lock": canonical_model_lock(project_id),
        "model_consistency": canonical_consistency(),
        "model_remediation": {},
        "in_progress": [],
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-002."],
        "resume_from": "latest verified checkpoint",
    }
    payload.update(overrides)
    return payload


def outcome_for_payload(payload: dict[str, Any], exit_code: int = 0) -> orchctl_adapter.SpawnOutcome:
    return orchctl_adapter.SpawnOutcome(
        exit_code=exit_code,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
    )


class StubRunner:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self,
        argv: list[str],
        *,
        cwd: Any,
        env: Any,
        deadline_seconds: float,
        max_output_bytes: int,
    ) -> orchctl_adapter.SpawnOutcome:
        call = {
            "argv": list(argv),
            "cwd": cwd,
            "env": dict(env),
            "deadline_seconds": deadline_seconds,
            "max_output_bytes": max_output_bytes,
        }
        self.calls.append(call)
        return self.handler(call)


def payload_runner(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
    argv = call["argv"]
    pid = argv[argv.index("--project") + 1]
    subcommand = argv[-1]
    if subcommand == "validate":
        return outcome_for_payload(validate_payload(pid))
    if subcommand == "recover":
        return outcome_for_payload(recover_payload(pid))
    return outcome_for_payload(status_payload(pid))


def make_stub_adapter(
    root: Path,
    handler: Any = None,
    clock: Any = None,
) -> tuple[orchctl_adapter.OrchctlAdapter, StubRunner]:
    runner = StubRunner(handler or payload_runner)
    adapter = orchctl_adapter.OrchctlAdapter(make_config(root, clock=clock), runner=runner)
    return adapter, runner


class ProjectsListingTests(unittest.TestCase):
    def test_healthy_listing_exact_fields_counts_readiness_order_and_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            fixtures.add_project(root, "aaa-project", task_count=3, wave_count=1, event_count=5)
            cfg = make_config(root)

            data = projects_api.build_projects_list(cfg)
            self.assertEqual(
                set(data),
                {"projects", "count", "empty", "empty_message", "lightweight_note"},
            )
            self.assertEqual(data["count"], 2)
            self.assertFalse(data["empty"])
            self.assertIsNone(data["empty_message"])
            self.assertEqual(data["lightweight_note"], projects_api.LIGHTWEIGHT_NOTE)
            ids = [entry["project_id"] for entry in data["projects"]]
            self.assertEqual(ids, ["aaa-project", "fixture-project"])
            self.assertEqual(ids, sorted(ids))

            entry = data["projects"][1]
            self.assertEqual(
                set(entry),
                {
                    "project_id",
                    "degraded",
                    "error_code",
                    "error_message",
                    "revision",
                    "title",
                    "idea_summary",
                    "stage",
                    "profile",
                    "plan_version",
                    "approved_plan_version",
                    "current_wave",
                    "created_at",
                    "updated_at",
                    "task_count",
                    "wave_count",
                    "counts",
                    "readiness",
                    "model_lock",
                },
            )
            self.assertFalse(entry["degraded"])
            self.assertIsNone(entry["error_code"])
            self.assertIsNone(entry["error_message"])
            snapshot = store.load_snapshot(cfg, info.project_id)
            self.assertEqual(entry["revision"], snapshot.revision)
            state = info.state
            self.assertEqual(entry["title"], state["idea"][:120])
            self.assertEqual(entry["idea_summary"], " ".join(state["idea"].split())[:200])
            self.assertEqual(entry["stage"], state["stage"])
            self.assertEqual(entry["profile"], state["profile"])
            self.assertEqual(entry["plan_version"], state["plan_version"])
            self.assertEqual(entry["approved_plan_version"], state["approved_plan_version"])
            self.assertEqual(entry["current_wave"], state["current_wave"])
            self.assertEqual(entry["created_at"], state["created_at"])
            self.assertEqual(entry["updated_at"], state["updated_at"])
            self.assertEqual(entry["task_count"], 20)
            self.assertEqual(entry["wave_count"], 4)

            status_counts = {key: 0 for key in projects_api.TASK_STATUS_KEYS}
            for task in state["tasks"].values():
                status_counts[task["status"]] += 1
            wave_counts = {key: 0 for key in projects_api.WAVE_STATUS_KEYS}
            for wave in state["waves"].values():
                wave_counts[wave["status"]] += 1
            expected_counts = {
                "tasks": 20,
                "tasks_pending": status_counts["PENDING"],
                "tasks_in_progress": status_counts["IN_PROGRESS"],
                "tasks_completed": status_counts["COMPLETED"],
                "tasks_failed": status_counts["FAILED"],
                "tasks_blocked": status_counts["BLOCKED"],
                "waves": 4,
                "waves_pending": wave_counts["PENDING"],
                "waves_in_progress": wave_counts["IN_PROGRESS"],
                "waves_accepted": wave_counts["ACCEPTED"],
                "reviews": len(state["reviews"]),
                "findings": sum(len(review["findings"]) for review in state["reviews"]),
            }
            self.assertEqual(entry["counts"], expected_counts)
            readiness = entry["readiness"]
            self.assertEqual(
                set(readiness),
                {
                    "lightweight",
                    "source",
                    "health",
                    "open_blockers",
                    "pending_approvals",
                    "open_blocking_findings",
                    "open_model_violations",
                    "model_consistency_overall",
                    "freshness_counts",
                },
            )
            self.assertTrue(readiness["lightweight"])
            self.assertEqual(readiness["source"], "state.json-only")
            self.assertEqual(readiness["health"], "OK")
            self.assertEqual(readiness["open_blockers"], 0)
            self.assertEqual(readiness["pending_approvals"], 0)
            self.assertEqual(readiness["open_blocking_findings"], 0)
            self.assertEqual(readiness["open_model_violations"], 0)
            self.assertEqual(readiness["model_consistency_overall"], "CONFIGURATION_VERIFIED")
            expected_freshness = freshness.summarize_freshness(snapshot, now=lambda: FIXED_NOW)["counts"]
            self.assertEqual(readiness["freshness_counts"], expected_freshness)
            self.assertEqual(set(readiness["freshness_counts"]), set(freshness.FRESHNESS_STATES))
            self.assertEqual(
                entry["model_lock"],
                {
                    "model_id": fixtures.MODEL_ID,
                    "version": 1,
                    "runtime_enforcement": "local_plugin",
                },
            )

            serialized = json.dumps(data)
            for forbidden in (
                "history",
                "source_session_id",
                "orchestrator_sessions",
                "plugin_token_sha256",
                ".runtime-token",
                fixtures.ROOT_SESSION_ID,
                fixtures.CHILD_IN_PROGRESS_SESSION,
                str(root),
            ):
                self.assertNotIn(forbidden, serialized)

            response = projects_api.build_projects_response(cfg)
            self.assertEqual(set(response), {"ok", "data", "error", "generated_at", "revision"})
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertIsNone(response["revision"])
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)

    def test_empty_projects_state_returns_documented_ok_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_variant_root(root, "empty-projects")
            cfg = make_config(root)
            data = projects_api.build_projects_list(cfg)
            self.assertEqual(
                data,
                {
                    "projects": [],
                    "count": 0,
                    "empty": True,
                    "empty_message": "No orchestration projects found under .autonomous/projects.",
                    "lightweight_note": projects_api.LIGHTWEIGHT_NOTE,
                },
            )
            response = projects_api.build_projects_response(cfg)
            self.assertTrue(response["ok"])
            self.assertIsNone(response["revision"])
            self.assertEqual(response["data"], data)

    def test_degraded_entries_are_isolated_and_symlink_project_dirs_skipped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root, "healthy-project")
            project_ids = (
                "corrupt-json",
                "missing-state",
                "missing-fields",
                "symlink-state",
                "corrupt-config",
            )
            for pid in project_ids:
                fixtures.add_project(root, pid, task_count=3, wave_count=1, event_count=5)

            (root / ".autonomous/projects/corrupt-json/state.json").write_text("{not json\n", encoding="utf-8")
            (root / ".autonomous/projects/missing-state/state.json").unlink()
            missing_fields = read_json(root / ".autonomous/projects/missing-fields/state.json")
            missing_fields.pop("stage", None)
            missing_fields.pop("tasks", None)
            write_json(root / ".autonomous/projects/missing-fields/state.json", missing_fields)
            sym_state = root / ".autonomous/projects/symlink-state/state.json"
            outside_state = root / "outside-state.json"
            outside_state.write_bytes(sym_state.read_bytes())
            sym_state.unlink()
            sym_state.symlink_to(outside_state)
            (root / ".autonomous/projects/corrupt-config/config.json").write_text("{bad\n", encoding="utf-8")

            outside_project = root / "outside-linked-project"
            outside_project.mkdir()
            write_json(outside_project / "state.json", {"schema_version": 1, "project_id": "linked-project"})
            (root / ".autonomous/projects/linked-project").symlink_to(outside_project, target_is_directory=True)
            invalid_dir = root / ".autonomous/projects/.hidden"
            invalid_dir.mkdir()
            write_json(invalid_dir / "state.json", {"schema_version": 1, "project_id": ".hidden"})

            data = projects_api.build_projects_list(make_config(root))
            by_id = {entry["project_id"]: entry for entry in data["projects"]}
            self.assertEqual(
                sorted(by_id),
                sorted(
                    [
                        "healthy-project",
                        "corrupt-json",
                        "missing-state",
                        "missing-fields",
                        "symlink-state",
                        "corrupt-config",
                    ]
                ),
            )
            self.assertNotIn("linked-project", by_id)
            self.assertNotIn(".hidden", by_id)
            self.assertFalse(by_id["healthy-project"]["degraded"])
            self.assertEqual(by_id["healthy-project"]["readiness"]["health"], "OK")

            expected_codes = {
                "corrupt-json": "corrupt_state",
                "missing-state": "project_not_found",
                "missing-fields": "corrupt_state",
                "symlink-state": "symlink_rejected",
                "corrupt-config": "corrupt_config",
            }
            for pid, code in expected_codes.items():
                entry = by_id[pid]
                with self.subTest(pid=pid):
                    self.assertTrue(entry["degraded"])
                    self.assertEqual(entry["error_code"], code)
                    self.assertIsNone(entry["revision"])
                    self.assertEqual(
                        entry["model_lock"],
                        {"model_id": None, "version": None, "runtime_enforcement": None},
                    )
                    self.assertIsNone(entry["title"])
                    self.assertIsNone(entry["idea_summary"])
                    self.assertIsNone(entry["stage"])
                    self.assertIsNone(entry["profile"])
                    self.assertIsNone(entry["plan_version"])
                    self.assertIsNone(entry["approved_plan_version"])
                    self.assertIsNone(entry["current_wave"])
                    self.assertIsNone(entry["created_at"])
                    self.assertIsNone(entry["updated_at"])
                    self.assertEqual(entry["task_count"], 0)
                    self.assertEqual(entry["wave_count"], 0)
                    self.assertEqual(set(entry["counts"].values()), {0})
                    self.assertEqual(set(entry["readiness"]["freshness_counts"].values()), {0})
                    self.assertEqual(entry["readiness"]["health"], "DEGRADED")
                    self.assertEqual(entry["readiness"]["model_consistency_overall"], "UNKNOWN")
                    self.assertTrue(entry["error_message"])
                    self.assertEqual(entry["error_message"], entry["error_message"].strip())

            serialized = json.dumps(data)
            self.assertNotIn(str(root), serialized)
            self.assertNotIn("Traceback", serialized)
            self.assertNotIn("OUTSIDE", serialized)

    def test_unreadable_state_and_config_entries_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root, "ok-project")
            fixtures.add_project(root, "unreadable-state", task_count=3, wave_count=1, event_count=5)
            fixtures.add_project(root, "unreadable-config", task_count=3, wave_count=1, event_count=5)
            real_load = store.load_snapshot

            def fake_load(config_or_root: Any, pid: str) -> Any:
                if pid == "unreadable-state":
                    raise store.StoreError("state_unreadable", "project state is unreadable", project_id=pid)
                if pid == "unreadable-config":
                    raise store.StoreError("config_unreadable", "project config is unreadable", project_id=pid)
                return real_load(config_or_root, pid)

            with mock.patch.object(store, "load_snapshot", side_effect=fake_load):
                data = projects_api.build_projects_list(make_config(root))
            by_id = {entry["project_id"]: entry for entry in data["projects"]}
            self.assertFalse(by_id["ok-project"]["degraded"])
            self.assertTrue(by_id["unreadable-state"]["degraded"])
            self.assertEqual(by_id["unreadable-state"]["error_code"], "state_unreadable")
            self.assertEqual(by_id["unreadable-state"]["readiness"]["health"], "DEGRADED")
            self.assertTrue(by_id["unreadable-config"]["degraded"])
            self.assertEqual(by_id["unreadable-config"]["error_code"], "config_unreadable")
            self.assertEqual(by_id["unreadable-config"]["readiness"]["health"], "DEGRADED")
            self.assertNotIn(str(root), json.dumps(data))

    def test_readiness_health_precedence_and_missing_lock_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root, "p-ok")
            for pid in (
                "p-blocked-stage",
                "p-attention-approval",
                "p-plan-review",
                "p-open-blocker",
                "p-final-review",
                "p-remediation",
                "p-unknown-lock",
                "p-open-violation",
                "p-blocking-finding",
                "p-lock-missing-key",
                "p-lock-model-mismatch",
                "p-lock-version-mismatch",
                "p-lock-bad-plugin-sha",
                "p-lock-delegations-not-list",
            ):
                fixtures.add_project(root, pid, task_count=3, wave_count=1, event_count=5)

            def mutate(pid: str, func: Any) -> None:
                path = root / ".autonomous/projects" / pid / "state.json"
                state = read_json(path)
                func(state)
                write_json(path, state)

            mutate("p-blocked-stage", lambda s: s.__setitem__("stage", "BLOCKED"))
            mutate(
                "p-attention-approval",
                lambda s: s.__setitem__(
                    "approvals",
                    [
                        {
                            "id": "AP-001",
                            "action": "production_deploy",
                            "details": "Pending approval",
                            "status": "REQUESTED",
                            "requested_at": "2026-12-30T12:00:00+00:00",
                            "granted_by": None,
                            "new_model": None,
                            "decided_at": None,
                        }
                    ],
                ),
            )
            mutate("p-plan-review", lambda s: s.__setitem__("stage", "PLAN_REVIEW"))
            mutate(
                "p-open-blocker",
                lambda s: s.__setitem__(
                    "blockers",
                    [
                        {
                            "id": "B-OPEN",
                            "type": "technical",
                            "description": "Open listing blocker",
                            "status": "OPEN",
                            "created_at": "2026-12-30T12:00:00+00:00",
                            "resolution": None,
                            "resolved_at": None,
                        },
                        {
                            "id": "B-RESOLVED",
                            "type": "technical",
                            "description": "Resolved listing blocker",
                            "status": "RESOLVED",
                            "created_at": "2026-12-30T12:00:00+00:00",
                            "resolution": "done",
                            "resolved_at": "2026-12-30T12:01:00+00:00",
                        },
                    ],
                ),
            )
            mutate("p-final-review", lambda s: s.__setitem__("stage", "FINAL_REVIEW"))
            mutate("p-remediation", lambda s: s.__setitem__("stage", "REMEDIATION"))
            mutate("p-unknown-lock", lambda s: s.pop("project", None))
            mutate(
                "p-open-violation",
                lambda s: s["project"]["model_lock"]["violations"].append(
                    {
                        "id": "MV-OPEN",
                        "status": "OPEN",
                        "expected_model_id": fixtures.MODEL_ID,
                        "actual_model_id": fixtures.OTHER_MODEL_ID,
                    }
                ),
            )
            mutate(
                "p-lock-missing-key",
                lambda s: s["project"]["model_lock"].pop("plugin_sha256"),
            )
            mutate(
                "p-lock-model-mismatch",
                lambda s: s["project"]["model_lock"].__setitem__(
                    "model_id", f"other-provider/{fixtures.MODEL_NAME}#default"
                ),
            )
            mutate(
                "p-lock-version-mismatch",
                lambda s: s["project"]["model_lock"].__setitem__("version", 5),
            )
            mutate(
                "p-lock-bad-plugin-sha",
                lambda s: s["project"]["model_lock"].__setitem__(
                    "plugin_sha256", "not-a-64-hex-plugin-sha"
                ),
            )
            mutate(
                "p-lock-delegations-not-list",
                lambda s: s["project"]["model_lock"].__setitem__(
                    "delegation_checks", {}
                ),
            )

            def add_blocking_finding(state: dict[str, Any]) -> None:
                state["reviews"][0]["findings"].append(
                    {
                        "id": "F-BLOCKING",
                        "review_id": state["reviews"][0]["id"],
                        "severity": "High",
                        "category": "testing",
                        "description": "Open blocking finding",
                        "evidence": "PLAN.md",
                        "component": "wave W1",
                        "fix": "Fix it",
                        "acceptance": "Fixed",
                        "status": "OPEN",
                    }
                )

            mutate("p-blocking-finding", add_blocking_finding)

            data = projects_api.build_projects_list(make_config(root))
            by_id = {entry["project_id"]: entry for entry in data["projects"]}
            self.assertEqual(by_id["p-ok"]["readiness"]["health"], "OK")
            self.assertEqual(by_id["p-blocked-stage"]["readiness"]["open_blockers"], 0)
            self.assertEqual(by_id["p-blocked-stage"]["readiness"]["health"], "BLOCKED")
            self.assertEqual(by_id["p-attention-approval"]["readiness"]["health"], "ATTENTION")
            self.assertEqual(by_id["p-attention-approval"]["readiness"]["pending_approvals"], 1)
            self.assertEqual(by_id["p-plan-review"]["readiness"]["health"], "ATTENTION")
            open_blocker = by_id["p-open-blocker"]
            self.assertEqual(open_blocker["stage"], "EXECUTING")
            self.assertEqual(open_blocker["readiness"]["open_blockers"], 1)
            self.assertEqual(open_blocker["readiness"]["health"], "BLOCKED")
            self.assertEqual(by_id["p-final-review"]["readiness"]["health"], "ATTENTION")
            self.assertEqual(by_id["p-remediation"]["readiness"]["health"], "ATTENTION")
            for pid in (
                "p-lock-missing-key",
                "p-lock-model-mismatch",
                "p-lock-version-mismatch",
                "p-lock-bad-plugin-sha",
                "p-lock-delegations-not-list",
            ):
                entry = by_id[pid]
                with self.subTest(lock_integrity=pid):
                    self.assertFalse(entry["degraded"])
                    self.assertEqual(
                        entry["readiness"]["model_consistency_overall"],
                        "CONFIGURATION_INCONSISTENT",
                    )
                    # Documented §6.2 precedence maps only MISMATCH/open violations
                    # to BLOCKED; integrity-only inconsistency stays neutral.
                    self.assertEqual(entry["readiness"]["health"], "OK")
            unknown = by_id["p-unknown-lock"]
            self.assertFalse(unknown["degraded"])
            self.assertEqual(unknown["readiness"]["health"], "UNKNOWN")
            self.assertEqual(unknown["readiness"]["model_consistency_overall"], "UNKNOWN")
            self.assertEqual(
                unknown["model_lock"],
                {"model_id": None, "version": None, "runtime_enforcement": None},
            )
            violation = by_id["p-open-violation"]
            self.assertEqual(violation["readiness"]["open_model_violations"], 1)
            self.assertEqual(violation["readiness"]["model_consistency_overall"], "MISMATCH")
            self.assertEqual(violation["readiness"]["health"], "BLOCKED")
            finding = by_id["p-blocking-finding"]
            self.assertEqual(finding["readiness"]["open_blocking_findings"], 1)
            self.assertEqual(finding["readiness"]["health"], "ATTENTION")

    def test_listing_never_creates_adapter_or_spawns_orchctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root)
            cfg = make_config(root)
            with mock.patch.object(
                projects_api, "make_adapter", side_effect=AssertionError("listing created adapter")
            ), mock.patch.object(
                orchctl_adapter.OrchctlAdapter,
                "invoke",
                side_effect=AssertionError("listing invoked adapter"),
            ), mock.patch(
                "subprocess.Popen", side_effect=AssertionError("listing spawned process")
            ):
                data = projects_api.build_projects_list(cfg)
            self.assertEqual(data["count"], 1)
            self.assertTrue(data["projects"][0]["readiness"]["lightweight"])
            self.assertEqual(data["projects"][0]["readiness"]["source"], "state.json-only")
            self.assertIn("without spawning orchctl validate", data["lightweight_note"])

            source = Path(projects_api.__file__).read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(projects_api.__file__))
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [alias.name for alias in node.names]
                    if isinstance(node, ast.Import):
                        for name in names:
                            self.assertNotEqual(name, "subprocess")
                            self.assertNotIn("orchctl_adapter", name)
                if isinstance(node, ast.Call):
                    attr = getattr(node.func, "attr", "")
                    self.assertNotIn(attr, {"Popen", "run", "call", "check_output", "system"})

    def test_listing_redacts_and_bounds_title_and_idea_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = read_json(state_path)
            state["idea"] = (
                f"First line {CANARY_SES} session={CANARY_PLAIN} "
                f".opencode/plugins/.runtime-token {root}/state.json "
                + "x" * 300
                + "\nSecond line should only matter to summary " + "y" * 300
            )
            write_json(state_path, state)
            data = projects_api.build_projects_list(make_config(root))
            entry = data["projects"][0]
            self.assertIsNotNone(entry["title"])
            self.assertIsNotNone(entry["idea_summary"])
            self.assertLessEqual(len(entry["title"]), 120)
            self.assertLessEqual(len(entry["idea_summary"]), 200)
            serialized = json.dumps(entry)
            for forbidden in (CANARY_SES, CANARY_PLAIN, ".runtime-token", str(root), "Second line"):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("<token-path>", serialized)
            self.assertIn("<path>", serialized)
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)
            self.assertEqual(entry["title"].splitlines(), [entry["title"]])


class ProjectDetailTests(unittest.TestCase):
    def test_detail_healthy_exact_fields_rollups_and_adapter_parity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            adapter, runner = make_stub_adapter(root)
            status_result = adapter.status(info.project_id)
            self.assertTrue(status_result.ok, status_result.error_message)

            data = projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            self.assertEqual(tuple(data.keys()), PROJECT_DETAIL_FIELDS)
            self.assertEqual(list(data.keys()), list(PROJECT_DETAIL_FIELDS))
            state = info.state
            snapshot = store.load_snapshot(cfg, info.project_id)
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(data["idea"], state["idea"])
            self.assertEqual(data["stage"], state["stage"])
            self.assertEqual(data["profile"], state["profile"])
            self.assertEqual(data["plan_version"], state["plan_version"])
            self.assertEqual(data["approved_plan_version"], state["approved_plan_version"])
            self.assertEqual(data["current_wave"], state["current_wave"])
            self.assertEqual(data["created_at"], state["created_at"])
            self.assertEqual(data["updated_at"], state["updated_at"])
            self.assertIsNone(data["accepted_at"])

            self.assertEqual(set(data["tasks"]), {"total", "by_status", "freshness"})
            self.assertEqual(data["tasks"]["total"], 20)
            self.assertEqual(set(data["tasks"]["by_status"]), set(projects_api.TASK_STATUS_KEYS))
            self.assertEqual(sum(data["tasks"]["by_status"].values()), 20)
            self.assertEqual(
                data["tasks"]["freshness"],
                freshness.summarize_freshness(snapshot, now=lambda: FIXED_NOW)["counts"],
            )
            self.assertEqual(set(data["tasks"]["freshness"]), set(freshness.FRESHNESS_STATES))

            self.assertEqual(set(data["waves"]), {"total", "by_status", "current"})
            self.assertEqual(data["waves"]["total"], 4)
            self.assertEqual(set(data["waves"]["by_status"]), set(projects_api.WAVE_STATUS_KEYS))
            self.assertEqual(data["waves"]["current"], state["current_wave"])
            self.assertEqual(data["metrics"], state["metrics"])
            self.assertEqual(data["blockers"], [])
            self.assertEqual(data["approvals"], [])
            self.assertEqual(
                data["decisions"],
                [
                    {
                        "id": "ADR-001",
                        "title": "Fixture architecture baseline",
                        "status": "ACCEPTED",
                        "file": ".autonomous/projects/fixture-project/DECISIONS/ADR-001-fixture-architecture.md",
                    }
                ],
            )
            expected_failures = sorted(
                state["failures"],
                key=lambda item: (str(item["at"]), str(item["id"])),
                reverse=True,
            )
            self.assertEqual(data["failures"]["count"], len(state["failures"]))
            self.assertEqual(
                [item["id"] for item in data["failures"]["items"]],
                [item["id"] for item in expected_failures[:20]],
            )
            for item in data["failures"]["items"]:
                self.assertEqual(
                    set(item),
                    {"id", "task_id", "type", "reason", "attempt", "at"},
                )

            expected_findings = gates.effective_open_blocking_findings(
                snapshot.state, snapshot.config, scope=gates.SCOPE_PLANNING
            )
            self.assertEqual(data["open_blocking_findings"], len(expected_findings))

            lock_status = status_result.model_lock or {}
            consistency = status_result.model_consistency or {}
            self.assertEqual(set(data["model_lock"]), set(projects_api.MODEL_LOCK_SUMMARY_FIELDS))
            self.assertEqual(data["model_lock"]["model_id"], lock_status["model_id"])
            self.assertEqual(data["model_lock"]["provider_id"], lock_status["provider_id"])
            self.assertEqual(data["model_lock"]["model"], lock_status["model"])
            self.assertEqual(data["model_lock"]["variant"], lock_status["variant"])
            self.assertEqual(data["model_lock"]["version"], lock_status["version"])
            self.assertEqual(data["model_lock"]["source"], lock_status["source"])
            self.assertEqual(data["model_lock"]["created_at"], lock_status["created_at"])
            self.assertEqual(data["model_lock"]["plugin_sha256"], lock_status["plugin_sha256"])
            self.assertEqual(
                data["model_lock"]["runtime_enforcement"], lock_status["runtime_enforcement"]
            )
            self.assertEqual(data["model_lock"]["migration_count"], lock_status["migrations"])
            self.assertEqual(data["model_lock"]["consistency_overall"], consistency["overall"])
            self.assertEqual(data["model_lock"]["consistency_pass"], consistency["pass"])
            self.assertEqual(data["model_lock"]["runtime_coverage"], consistency["runtime_coverage"])
            self.assertEqual(data["model_lock"]["open_violations"], consistency["mismatches"])
            self.assertEqual(data["next_actions"], status_result.next_actions)
            self.assertEqual(len(runner.calls), 1)

            serialized = json.dumps(data)
            for forbidden in (
                "history",
                "source_session_id",
                "orchestrator_sessions",
                "session_id",
                "plugin_token_sha256",
                ".runtime-token",
                str(root),
                fixtures.ROOT_SESSION_ID,
                fixtures.CHILD_IN_PROGRESS_SESSION,
            ):
                self.assertNotIn(forbidden, serialized)

            response = projects_api.build_project_detail_response(
                cfg, info.project_id, adapter=adapter
            )
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], snapshot.revision)
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)

    def test_detail_model_lock_summary_and_next_actions_parity_with_copied_orchctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            with mock.patch.dict(os.environ, {"OPENCODE_SESSION_ID": ""}, clear=False):
                cfg = make_config(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)
                status_result = adapter.status(info.project_id)
                self.assertTrue(status_result.ok, status_result.error_message)
                data = projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
                self.assertEqual(adapter.spawn_count, 1)
            self.assertTrue(status_result.meta["cacheable"])
            self.assertTrue(status_result.meta["spawned"])
            lock_status = status_result.model_lock or {}
            consistency = status_result.model_consistency or {}
            self.assertEqual(data["model_lock"]["model_id"], fixtures.MODEL_ID)
            self.assertEqual(data["model_lock"]["plugin_sha256"], info.plugin_sha256)
            self.assertEqual(data["model_lock"]["migration_count"], 0)
            self.assertEqual(data["model_lock"]["consistency_overall"], consistency["overall"])
            self.assertEqual(data["model_lock"]["consistency_pass"], consistency["pass"])
            self.assertTrue(data["model_lock"]["consistency_pass"])
            self.assertEqual(data["model_lock"]["runtime_coverage"], consistency["runtime_coverage"])
            self.assertEqual(data["model_lock"]["open_violations"], consistency["mismatches"])
            self.assertEqual(data["next_actions"], status_result.next_actions)
            self.assertEqual(data["model_lock"]["runtime_enforcement"], "local_plugin")
            serialized = json.dumps(data)
            self.assertNotIn("plugin_token_sha256", serialized)
            self.assertNotIn(info.token, serialized)
            self.assertNotIn(fixtures.TOKEN_REL, serialized)
            self.assertNotIn(str(root), serialized)

    def test_detail_migrated_lock_reports_migration_count(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "migrations")
            cfg = make_config(root)
            adapter = orchctl_adapter.OrchctlAdapter(cfg)
            data = projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            self.assertEqual(data["model_lock"]["migration_count"], 1)
            self.assertEqual(data["model_lock"]["version"], 2)
            self.assertEqual(data["model_lock"]["model_id"], fixtures.MIGRATED_MODEL_ID)
            self.assertEqual(data["model_lock"]["consistency_overall"], "CONFIGURATION_VERIFIED")
            self.assertEqual(data["model_lock"]["open_violations"], 0)
            serialized = json.dumps(data)
            self.assertNotIn(fixtures.ROOT_SESSION_ID, serialized)
            self.assertNotIn(fixtures.DEFAULT_TOKEN, serialized)

    def test_detail_sorted_projections_capped_failures_gates_and_redaction_canaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "blockers-approvals-findings")
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = read_json(state_path)
            dirty = (
                f"dirty {CANARY_SES} session_id={CANARY_PLAIN} "
                f".opencode/plugins/.runtime-token plugin_token_sha256={CANARY_TOKEN_HASH} "
                f"{root}/.autonomous/projects/{info.project_id}/state.json "
                "Traceback (most recent call last):\n"
                f'  File "{root}/x.py", line 1, in <module>\n'
                f"ValueError: leak {CANARY_TOKEN_VALUE}"
            )
            state["idea"] = dirty + "\nsecond idea line"
            state["blockers"] = [
                {
                    "id": "B-002",
                    "type": "technical",
                    "description": dirty,
                    "status": "OPEN",
                    "created_at": "2026-12-30T12:03:00+00:00",
                    "resolution": None,
                    "resolved_at": None,
                },
                *state["blockers"],
                {
                    "id": "B-000",
                    "type": "human_approval",
                    "description": f"resolved {CANARY_SES}",
                    "status": "RESOLVED",
                    "created_at": "2026-12-30T12:00:00+00:00",
                    "resolution": f"ok session={CANARY_PLAIN}",
                    "resolved_at": "2026-12-30T12:01:00+00:00",
                },
            ]
            state["approvals"] = [
                *state["approvals"],
                {
                    "id": "AP-000",
                    "action": "git_push",
                    "details": f"granted session={CANARY_PLAIN}",
                    "status": "GRANTED",
                    "requested_at": "2026-12-30T12:00:00+00:00",
                    "granted_by": "human-owner",
                    "new_model": None,
                    "decided_at": "2026-12-30T12:00:30+00:00",
                },
                {
                    "id": "AP-002",
                    "action": "production_deploy",
                    "details": dirty,
                    "status": "REQUESTED",
                    "requested_at": "2026-12-30T12:04:00+00:00",
                    "granted_by": None,
                    "new_model": None,
                    "decided_at": None,
                },
            ]
            state["decisions"] = [
                *state["decisions"],
                {
                    "id": "ADR-000",
                    "title": f"Canary {CANARY_SES} session={CANARY_PLAIN}",
                    "status": "ACCEPTED",
                    "file": f".autonomous/projects/{info.project_id}/DECISIONS/ADR-000.md",
                },
            ]
            failures = []
            for index in range(25):
                failures.append(
                    {
                        "id": f"FAIL-{index:03d}",
                        "task_id": "T-001",
                        "type": "task_failed",
                        "reason": dirty if index == 24 else f"failure {index}",
                        "attempt": 1,
                        "at": f"2026-12-30T12:{index // 60:02d}:{index % 60:02d}+00:00",
                    }
                )
            state["failures"] = failures
            open_high = None
            for review in state["reviews"]:
                for finding in review.get("findings", []):
                    if finding.get("status") == "OPEN" and finding.get("severity") == "High":
                        finding["description"] = f"finding {CANARY_SES} {dirty}"
                        open_high = finding
                        break
                if open_high is not None:
                    break
            self.assertIsNotNone(open_high)
            write_json(state_path, state)

            cfg = make_config(root)
            adapter, _runner = make_stub_adapter(root)
            data = projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            snapshot = store.load_snapshot(cfg, info.project_id)

            self.assertEqual([b["id"] for b in data["blockers"]], ["B-000", "B-001", "B-002"])
            for item in data["blockers"]:
                self.assertEqual(set(item), set(projects_api.BLOCKER_FIELDS))
                self.assertEqual(item["description"], item["description"].strip())
            self.assertIn("<token-path>", data["blockers"][-1]["description"])
            self.assertIn("<path>", data["blockers"][-1]["description"])
            self.assertIn("ses_<redacted>", data["blockers"][-1]["description"])

            self.assertEqual([a["id"] for a in data["approvals"]], ["AP-000", "AP-001", "AP-002"])
            for item in data["approvals"]:
                self.assertEqual(set(item), set(projects_api.APPROVAL_FIELDS))
            self.assertIn("<redacted-session>", data["approvals"][0]["details"])
            self.assertIn("<token-path>", data["approvals"][-1]["details"])

            self.assertEqual([d["id"] for d in data["decisions"]], ["ADR-000", "ADR-001"])
            for item in data["decisions"]:
                self.assertEqual(set(item), {"id", "title", "status", "file"})

            failures_out = data["failures"]
            self.assertEqual(failures_out["count"], 25)
            self.assertEqual(len(failures_out["items"]), 20)
            sorted_ids = [
                item["id"]
                for item in sorted(
                    failures,
                    key=lambda item: (str(item["at"]), str(item["id"])),
                    reverse=True,
                )[:20]
            ]
            self.assertEqual([item["id"] for item in failures_out["items"]], sorted_ids)
            for item in failures_out["items"]:
                self.assertEqual(set(item), set(projects_api.FAILURE_FIELDS))

            expected_open = gates.effective_open_blocking_findings(
                snapshot.state, snapshot.config, scope=gates.SCOPE_PLANNING
            )
            self.assertEqual(data["open_blocking_findings"], len(expected_open))
            self.assertGreaterEqual(data["open_blocking_findings"], 2)
            serialized = json.dumps(data)
            for forbidden in (
                CANARY_SES,
                CANARY_PLAIN,
                CANARY_TOKEN_HASH,
                CANARY_TOKEN_VALUE,
                ".runtime-token",
                "plugin_token_sha256",
                "Traceback",
                "ValueError",
                str(root),
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)
            self.assertIn("<path>", serialized)
            self.assertIn("<token-path>", serialized)

    def test_unknown_path_like_and_symlinked_ids_return_404_without_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root, "healthy-project")
            fixtures.add_project(root, "symlink-state", task_count=3, wave_count=1, event_count=5)
            state_path = root / ".autonomous/projects/symlink-state/state.json"
            outside = root / "outside-state.json"
            outside.write_bytes(state_path.read_bytes())
            state_path.unlink()
            state_path.symlink_to(outside)
            outside_project = root / "outside-linked"
            outside_project.mkdir()
            write_json(outside_project / "state.json", {"schema_version": 1, "project_id": "linked-project"})
            (root / ".autonomous/projects/linked-project").symlink_to(
                outside_project, target_is_directory=True
            )
            cfg = make_config(root)
            adapter, runner = make_stub_adapter(root)

            not_found_ids = [
                "missing-project",
                "../escape",
                "a/b",
                "a\\b",
                "%2e%2e%2fetc",
                "/etc/passwd",
                "..",
                ".",
                "C:/Windows/System32",
                "linked-project",
                "symlink-state",
            ]
            for project_id in not_found_ids:
                with self.subTest(project_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        projects_api.build_project_detail(cfg, project_id, adapter=adapter)
                    exc = caught.exception
                    self.assertEqual(exc.code, "project_not_found")
                    self.assertEqual(exc.status, 404)
                    self.assertNotIn(str(root), exc.message)
                    envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                    self.assertFalse(envelope["ok"])
                    self.assertIsNone(envelope["data"])
                    self.assertEqual(envelope["error"]["code"], "project_not_found")
                    self.assertNotIn(str(root), json.dumps(envelope))

            for project_id in ("secrets.yaml", ".env"):
                with self.subTest(secret_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        projects_api.build_project_detail(cfg, project_id, adapter=adapter)
                    self.assertEqual(caught.exception.code, "secret_path_rejected")
                    self.assertEqual(caught.exception.status, 400)

            for project_id in ("bad id", "a" * 129, "-bad", ""):
                with self.subTest(invalid_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        projects_api.build_project_detail(cfg, project_id, adapter=adapter)
                    self.assertEqual(caught.exception.code, "invalid_project_id")
                    self.assertEqual(caught.exception.status, 400)
                    self.assertNotIn(str(root), caught.exception.message)
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])

    def test_corrupt_unreadable_and_missing_state_errors_are_structured(self) -> None:
        cases = {
            "corrupt-state": ("corrupt_state", 503),
            "corrupt-config": ("corrupt_config", 503),
            "missing-state-fields": ("corrupt_state", 503),
            "missing-state": ("project_not_found", 404),
        }
        for variant, (code, status) in cases.items():
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                adapter, runner = make_stub_adapter(root)
                with self.assertRaises(DashboardError) as caught:
                    projects_api.build_project_detail(
                        make_config(root), info.project_id, adapter=adapter
                    )
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.status, status)
                self.assertNotIn(str(root), caught.exception.message)
                self.assertNotIn("Traceback", caught.exception.message)
                self.assertEqual(adapter.spawn_count, 0)
                self.assertEqual(runner.calls, [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root)
            for code in ("state_unreadable", "config_unreadable"):
                with self.subTest(code=code):
                    with mock.patch.object(
                        store,
                        "load_snapshot",
                        side_effect=store.StoreError(code, f"project {code}"),
                    ):
                        with self.assertRaises(DashboardError) as caught:
                            projects_api.build_project_detail(
                                make_config(root), "fixture-project"
                            )
                    self.assertEqual(caught.exception.code, code)
                    self.assertEqual(caught.exception.status, 503)
                    self.assertNotIn(str(root), caught.exception.message)

    def test_adapter_lock_timeout_and_degraded_failures_are_sanitized_503(self) -> None:
        for variant, reason in (("lock-absent", "lock_missing"), ("lock-readonly", "lock_not_writable")):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                lock_path = root / ".autonomous/.lock"
                cfg = make_config(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)
                before = fingerprint_tree(root)
                with self.assertRaises(DashboardError) as caught:
                    projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
                after = fingerprint_tree(root)
                exc = caught.exception
                self.assertEqual(exc.code, "lock_unavailable")
                self.assertEqual(exc.status, 503)
                self.assertEqual(exc.details["reason"], reason)
                self.assertEqual(adapter.spawn_count, 0)
                self.assertEqual(before, after)
                if variant == "lock-absent":
                    self.assertFalse(lock_path.exists())
                envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                serialized = json.dumps(envelope)
                for forbidden in (str(root), "Traceback", ".runtime-token", fixtures.DEFAULT_TOKEN):
                    self.assertNotIn(forbidden, serialized)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            handler = {"timeout": True}

            class Runner:
                def __init__(self) -> None:
                    self.calls: list[dict[str, Any]] = []

                def __call__(
                    self,
                    argv: list[str],
                    *,
                    cwd: Any,
                    env: Any,
                    deadline_seconds: float,
                    max_output_bytes: int,
                ) -> orchctl_adapter.SpawnOutcome:
                    call = {
                        "argv": list(argv),
                        "cwd": cwd,
                        "env": dict(env),
                        "deadline_seconds": deadline_seconds,
                        "max_output_bytes": max_output_bytes,
                    }
                    self.calls.append(call)
                    if handler["timeout"]:
                        return orchctl_adapter.SpawnOutcome(timed_out=True)
                    return payload_runner(call)

            runner = Runner()
            cfg = make_config(root, clock=clock)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
            with self.assertRaises(DashboardError) as caught:
                projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            exc = caught.exception
            self.assertEqual(exc.code, "engine_timeout")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.message, "engine invocation timed out")
            self.assertEqual(exc.details["reason"], "timeout")
            self.assertEqual(adapter.spawn_count, 1)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertNotIn(str(root), json.dumps(envelope))
            self.assertNotIn("Traceback", json.dumps(envelope))

            handler["timeout"] = False
            clock.advance(6.0)
            data = projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(adapter.spawn_count, 2)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            dirty_error = {
                "ok": False,
                "error": (
                    f"engine failure {root}/state.json .opencode/plugins/.runtime-token "
                    f"plugin_token_sha256={CANARY_TOKEN_HASH} session {CANARY_SES} "
                    f"session_id={CANARY_PLAIN}\nTraceback (most recent call last):\n"
                    f'  File "{root}/orchctl.py", line 1, in <module>'
                ),
            }
            runner = StubRunner(
                lambda call: orchctl_adapter.SpawnOutcome(
                    exit_code=2,
                    stdout=b"",
                    stderr=json.dumps(dirty_error).encode("utf-8"),
                )
            )
            cfg = make_config(root)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
            with self.assertRaises(DashboardError) as caught:
                projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            exc = caught.exception
            self.assertEqual(exc.code, "engine_degraded")
            self.assertEqual(exc.status, 503)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            serialized = json.dumps(envelope)
            for forbidden in (
                CANARY_TOKEN_HASH,
                CANARY_SES,
                CANARY_PLAIN,
                ".runtime-token",
                "plugin_token_sha256",
                str(root),
                "Traceback",
                "orchctl.py",
            ):
                self.assertNotIn(forbidden, serialized)
            self.assertIn("<path>", serialized)
            self.assertIn("<token-path>", serialized)
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)

            raw_runner = StubRunner(
                lambda call: orchctl_adapter.SpawnOutcome(
                    exit_code=2,
                    stdout=b"",
                    stderr=(
                        f"Traceback (most recent call last):\n"
                        f'  File "{root}/orchctl.py", line 9, in main\n'
                        f"RuntimeError: boom {CANARY_SES} {CANARY_TOKEN_HASH}\n"
                    ).encode("utf-8"),
                )
            )
            adapter2 = orchctl_adapter.OrchctlAdapter(cfg, runner=raw_runner)
            with self.assertRaises(DashboardError) as caught2:
                projects_api.build_project_detail(cfg, info.project_id, adapter=adapter2)
            exc2 = caught2.exception
            self.assertEqual(exc2.code, "engine_degraded")
            self.assertEqual(exc2.message, "engine command failed with exit code 2")
            envelope2 = exc2.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            serialized2 = json.dumps(envelope2)
            for forbidden in ("Traceback", "RuntimeError", CANARY_SES, CANARY_TOKEN_HASH, str(root)):
                self.assertNotIn(forbidden, serialized2)

    def test_detail_reloads_snapshot_when_state_changes_between_load_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            marker = {"value": "A"}

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                return outcome_for_payload(
                    status_payload(pid, next_actions=[f"action-{marker['value']}"])
                )

            adapter, runner = make_stub_adapter(root, handler=handler)
            real_load = projects_api.load_project_snapshot
            loads: list[str] = []

            def racing_load(
                config_or_root: Any,
                project_id: str,
                *,
                data_root: Any = None,
            ) -> Any:
                snapshot = real_load(
                    config_or_root, project_id, data_root=data_root
                )
                loads.append(snapshot.revision)
                if len(loads) == 1:
                    state = read_json(state_path)
                    state["stage"] = "FINAL_REVIEW"
                    state["current_wave"] = "W9"
                    state["blockers"] = [
                        {
                            "id": "B-RACE",
                            "type": "technical",
                            "description": "State changed between load and adapter",
                            "status": "OPEN",
                            "created_at": "2026-12-30T12:00:00+00:00",
                            "resolution": None,
                            "resolved_at": None,
                        }
                    ]
                    write_json(state_path, state)
                    marker["value"] = "B"
                return snapshot

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=racing_load
            ):
                response = projects_api.build_project_detail_response(
                    cfg, info.project_id, adapter=adapter
                )
            rev_b = store.load_snapshot(cfg, info.project_id).revision
            self.assertNotEqual(rev_b, rev_a)
            self.assertEqual(loads, [rev_a, rev_b])
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(len(runner.calls), 1)
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], rev_b)
            data = response["data"]
            self.assertEqual(data["stage"], "FINAL_REVIEW")
            self.assertEqual(data["current_wave"], "W9")
            self.assertEqual([item["id"] for item in data["blockers"]], ["B-RACE"])
            self.assertEqual(data["next_actions"], ["action-B"])
            self.assertEqual(
                data["model_lock"]["consistency_overall"], "CONFIGURATION_VERIFIED"
            )
            serialized = json.dumps(response)
            self.assertNotIn(rev_a, serialized)
            self.assertNotIn("action-A", serialized)

    def test_detail_persistent_revision_mismatch_returns_structured_transient_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path
            adapter, runner = make_stub_adapter(root)
            real_make_adapter = projects_api.make_adapter
            mutation_count = {"value": 0}

            def racing_make_adapter(
                config_or_root: Any,
                clock: Any = None,
                *,
                adapter: Any = None,
            ) -> Any:
                mutation_count["value"] += 1
                state = read_json(state_path)
                state["updated_at"] = (
                    f"2026-12-30T12:0{mutation_count['value']}:30+00:00"
                )
                write_json(state_path, state)
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                with self.assertRaises(DashboardError) as caught:
                    projects_api.build_project_detail(
                        cfg, info.project_id, adapter=adapter
                    )
            exc = caught.exception
            self.assertEqual(exc.code, "engine_degraded")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.message, "state changed during read composition")
            self.assertEqual(
                exc.details, {"reason": projects_api.COMPOSITION_TRANSIENT_REASON}
            )
            self.assertIsNone(exc.revision)
            self.assertEqual(mutation_count["value"], 2)
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(len(runner.calls), 2)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertFalse(envelope["ok"])
            self.assertIsNone(envelope["data"])
            self.assertIsNone(envelope["revision"])
            self.assertEqual(envelope["error"]["code"], "engine_degraded")
            serialized = json.dumps(envelope)
            for forbidden in (
                str(root),
                "Traceback",
                "blockers",
                "next_actions",
                "stage",
            ):
                self.assertNotIn(forbidden, serialized)

    def test_detail_retries_when_input_fingerprint_changes_between_snapshot_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            adapter, runner = make_stub_adapter(root)
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            real_make_adapter = projects_api.make_adapter
            adapter_calls = {"value": 0}
            mutated = {"done": False}
            agent_file = root / ".opencode" / "agents" / "backend-engineer.md"

            def racing_make_adapter(
                config_or_root: Any,
                clock: Any = None,
                *,
                adapter: Any = None,
            ) -> Any:
                adapter_calls["value"] += 1
                if not mutated["done"]:
                    mutated["done"] = True
                    agent_file.write_text(
                        agent_file.read_text(encoding="utf-8")
                        + "\n<!-- fingerprint race -->\n",
                        encoding="utf-8",
                    )
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                response = projects_api.build_project_detail_response(
                    cfg, info.project_id, adapter=adapter
                )
            self.assertEqual(adapter_calls["value"], 2)
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(len(runner.calls), 1)
            self.assertTrue(response["ok"])
            self.assertEqual(response["revision"], rev_a)
            self.assertEqual(response["data"]["stage"], info.state["stage"])

    def test_detail_persistent_input_fingerprint_mismatch_returns_structured_transient_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            adapter, runner = make_stub_adapter(root)
            real_make_adapter = projects_api.make_adapter
            adapter_calls = {"value": 0}
            agent_file = root / ".opencode" / "agents" / "backend-engineer.md"

            def racing_make_adapter(
                config_or_root: Any,
                clock: Any = None,
                *,
                adapter: Any = None,
            ) -> Any:
                adapter_calls["value"] += 1
                agent_file.write_text(
                    agent_file.read_text(encoding="utf-8")
                    + "\n" * adapter_calls["value"],
                    encoding="utf-8",
                )
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                with self.assertRaises(DashboardError) as caught:
                    projects_api.build_project_detail(
                        cfg, info.project_id, adapter=adapter
                    )
            exc = caught.exception
            self.assertEqual(exc.code, "engine_degraded")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.message, "state changed during read composition")
            self.assertEqual(
                exc.details, {"reason": projects_api.COMPOSITION_TRANSIENT_REASON}
            )
            self.assertIsNone(exc.revision)
            self.assertEqual(adapter_calls["value"], 2)
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(len(runner.calls), 2)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertIsNone(envelope["data"])
            self.assertIsNone(envelope["revision"])
            self.assertNotIn(str(root), json.dumps(envelope))

    def test_no_writes_and_no_direct_secret_or_file_access_in_modules(self) -> None:
        dashboard_dir = Path(__file__).resolve().parents[1]
        forbidden_calls = {
            "open",
            "io.open",
            "os.open",
            "os.stat",
            "os.lstat",
            "os.system",
            "Popen",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
        }

        def call_name(node: ast.AST) -> str:
            if isinstance(node, ast.Name):
                return node.id
            if isinstance(node, ast.Attribute):
                if isinstance(node.value, ast.Name):
                    return f"{node.value.id}.{node.attr}"
                return node.attr
            return ""

        for module_name in ("projects_api.py", "health_api.py"):
            module_path = dashboard_dir / module_name
            source = module_path.read_text(encoding="utf-8")
            self.assertNotIn(".runtime-token", source)
            self.assertNotIn("plugin_token_sha256", source)
            tree = ast.parse(source, filename=str(module_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    name = call_name(node.func)
                    self.assertNotIn(name, forbidden_calls, f"{module_name}:{node.lineno} {name}")
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotEqual(alias.name, "subprocess")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            adapter, _runner = make_stub_adapter(root)
            before = fingerprint_tree(root)
            projects_api.build_projects_list(cfg)
            projects_api.build_project_detail(cfg, info.project_id, adapter=adapter)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
