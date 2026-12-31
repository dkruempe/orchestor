"""Tests for the Phase 2 project health read model (T-009).

Covers canonical validate/recover/status integration through the adapter,
validation errors/warnings semantics, model-consistency pass-through without
duplication, blocker/approval/finding/freshness summaries, next actions,
engine cache/fingerprint/revision/refresh metadata, lock-absent and 0444 lock
degradation with zero spawn/writes, timeout/degraded sanitization, transient
errors not cached, redaction canaries, unknown/path-like/symlink/corrupt
errors and read-only/no-direct-secret-access guarantees.
"""
from __future__ import annotations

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

from dashboard import freshness, gates, health_api, orchctl_adapter, projects_api, store
from dashboard.config import DashboardConfig
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
PLUGIN_SHA = "c" * 64
CANARY_SES = "ses_CANARY_health_123"
CANARY_PLAIN = "plain-canary-health-456"
CANARY_TOKEN_HASH = "e" * 64
CANARY_TOKEN_VALUE = "f" * 64


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def make_config(root: Path, clock: Any = None) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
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


class HealthHealthyTests(unittest.TestCase):
    def test_healthy_exact_fields_warnings_next_actions_freshness_cache_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            next_actions = ["Do the next fixture action: T-002."]

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                subcommand = argv[-1]
                if subcommand == "validate":
                    return outcome_for_payload(
                        validate_payload(
                            pid,
                            warnings=["informational warning only"],
                            counts={"errors": 0, "warnings": 1},
                        )
                    )
                if subcommand == "recover":
                    return outcome_for_payload(recover_payload(pid, next_actions=next_actions))
                return outcome_for_payload(status_payload(pid))

            adapter, runner = make_stub_adapter(root, handler=handler)
            before = fingerprint_tree(root)
            with mock.patch.dict(
                os.environ, {"OPENCODE_SESSION_ID": CANARY_SES}, clear=False
            ):
                data = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)

            self.assertEqual(tuple(data.keys()), health_api.HEALTH_TOP_FIELDS)
            self.assertEqual(list(data.keys()), list(health_api.HEALTH_TOP_FIELDS))
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(data["status"], "OK")
            self.assertFalse(data["degraded"])
            self.assertEqual(
                data["validation"],
                {
                    "ok": True,
                    "errors": [],
                    "warnings": ["informational warning only"],
                    "counts": {"errors": 0, "warnings": 1},
                },
            )
            self.assertEqual(
                data["model_lock"],
                {
                    "model_id": fixtures.MODEL_ID,
                    "version": 1,
                    "runtime_enforcement": "local_plugin",
                    "migrations": 0,
                },
            )
            self.assertEqual(data["model_consistency"], canonical_consistency())
            self.assertEqual(
                set(data["model_consistency"]),
                set(canonical_consistency()),
            )
            self.assertEqual(data["open_blockers"], {"count": 0, "items": []})
            self.assertEqual(data["pending_approvals"], {"count": 0, "items": []})
            self.assertEqual(data["open_blocking_findings"], {"count": 0, "items": []})
            snapshot = store.load_snapshot(cfg, info.project_id)
            expected_freshness = freshness.summarize_freshness(snapshot, now=lambda: FIXED_NOW)
            self.assertEqual(
                data["freshness"],
                {
                    "evaluated_at": "2026-12-30T12:05:00+00:00",
                    "thresholds": expected_freshness["thresholds"],
                    "total_tasks": expected_freshness["total_tasks"],
                    "counts": expected_freshness["counts"],
                },
            )
            self.assertEqual(set(data["freshness"]["counts"]), set(freshness.FRESHNESS_STATES))
            self.assertEqual(data["next_actions"], next_actions)
            self.assertEqual(tuple(data["engine"].keys()), health_api.ENGINE_FIELDS)
            engine = data["engine"]
            self.assertEqual(engine["cached_at"], "2026-12-30T12:05:00+00:00")
            self.assertRegex(engine["fingerprint"], r"^[0-9a-f]{64}$")
            self.assertEqual(engine["revision"], snapshot.revision)
            self.assertFalse(engine["refreshing"])
            self.assertEqual(engine["cache_status"], "miss")
            self.assertEqual(engine["cache_ttl_seconds"], 10.0)
            self.assertEqual(engine["debounce_seconds"], 5.0)
            self.assertEqual(engine["combined_deadline_seconds"], 3.0)
            self.assertEqual(engine["semaphore_max"], 2)
            self.assertEqual(data["limitations"], health_api.HEALTH_LIMITATIONS)
            self.assertEqual(len(data["limitations"]), 3)

            self.assertEqual(
                [call["argv"][-1] for call in runner.calls],
                ["validate", "recover", "status"],
            )
            self.assertEqual(adapter.spawn_count, 3)
            for call in runner.calls:
                self.assertNotIn("OPENCODE_SESSION_ID", call["env"])
                self.assertEqual(Path(call["cwd"]), root)

            serialized = json.dumps(data)
            for forbidden in (
                str(root),
                CANARY_SES,
                "plugin_token_sha256",
                ".runtime-token",
                fixtures.ROOT_SESSION_ID,
                fixtures.CHILD_IN_PROGRESS_SESSION,
            ):
                self.assertNotIn(forbidden, serialized)

            adapter2, _runner2 = make_stub_adapter(root, handler=handler)
            response = health_api.build_project_health_response(
                cfg, info.project_id, adapter=adapter2
            )
            self.assertEqual(set(response), {"ok", "data", "error", "generated_at", "revision"})
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], snapshot.revision)
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)

    def test_healthy_parity_with_real_copied_orchctl_no_session_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            before = fingerprint_tree(root)
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("OPENCODE_SESSION_ID", None)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)
                data = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
                validate_result = adapter.validate(info.project_id)
                recover_result = adapter.recover(info.project_id)
                status_result = adapter.status(info.project_id)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)
            self.assertEqual(data["status"], "OK")
            self.assertFalse(data["degraded"])
            self.assertTrue(data["validation"]["ok"])
            self.assertEqual(data["validation"]["errors"], [])
            self.assertEqual(data["validation"]["counts"], {"errors": 0, "warnings": len(data["validation"]["warnings"])})
            self.assertEqual(data["validation"]["errors"], validate_result.validation["errors"])
            lock = status_result.model_lock or {}
            consistency = status_result.model_consistency or {}
            self.assertEqual(
                data["model_lock"],
                {
                    "model_id": lock["model_id"],
                    "version": lock["version"],
                    "runtime_enforcement": lock["runtime_enforcement"],
                    "migrations": lock["migrations"],
                },
            )
            self.assertEqual(data["model_lock"]["model_id"], fixtures.MODEL_ID)
            self.assertEqual(data["model_lock"]["version"], 1)
            self.assertEqual(data["model_lock"]["runtime_enforcement"], "local_plugin")
            self.assertEqual(data["model_lock"]["migrations"], 0)
            self.assertEqual(data["model_consistency"], consistency)
            self.assertEqual(data["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
            self.assertTrue(data["model_consistency"]["pass"])
            self.assertEqual(data["next_actions"], recover_result.next_actions)
            self.assertEqual(data["next_actions"], status_result.next_actions)
            snapshot = store.load_snapshot(cfg, info.project_id)
            self.assertEqual(data["engine"]["revision"], snapshot.revision)
            self.assertEqual(data["engine"]["cache_status"], "miss")
            self.assertFalse(data["engine"]["refreshing"])
            serialized = json.dumps(data)
            for forbidden in (
                str(root),
                info.token,
                info.token_sha256,
                "plugin_token_sha256",
                ".runtime-token",
                fixtures.ROOT_SESSION_ID,
                fixtures.CHILD_IN_PROGRESS_SESSION,
            ):
                self.assertNotIn(forbidden, serialized)

    def test_health_cache_warm_reuse_and_revision_change_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            adapter, runner = make_stub_adapter(root)
            first = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            snapshot1 = store.load_snapshot(cfg, info.project_id)
            self.assertEqual(first["engine"]["cache_status"], "miss")
            self.assertEqual(first["engine"]["revision"], snapshot1.revision)
            self.assertEqual(adapter.spawn_count, 3)
            cached_at = first["engine"]["cached_at"]

            warm = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            self.assertEqual(warm["engine"]["cache_status"], "hit")
            self.assertEqual(warm["engine"]["cached_at"], cached_at)
            self.assertEqual(warm["engine"]["fingerprint"], first["engine"]["fingerprint"])
            self.assertEqual(warm["engine"]["revision"], snapshot1.revision)
            self.assertEqual(adapter.spawn_count, 3)
            self.assertEqual(len(runner.calls), 3)

            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = read_json(state_path)
            state["failures"].append(
                {
                    "id": "FAIL-999",
                    "task_id": "T-001",
                    "type": "task_failed",
                    "reason": "new failure",
                    "attempt": 1,
                    "at": "2026-12-30T12:04:59+00:00",
                }
            )
            write_json(state_path, state)
            changed = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            snapshot2 = store.load_snapshot(cfg, info.project_id)
            self.assertNotEqual(snapshot2.revision, snapshot1.revision)
            self.assertEqual(changed["engine"]["revision"], snapshot2.revision)
            self.assertEqual(changed["engine"]["cache_status"], "miss")
            self.assertEqual(adapter.spawn_count, 6)


class HealthDegradedAndErrorTests(unittest.TestCase):
    def test_validation_errors_and_model_consistency_mismatch_return_200_degraded(self) -> None:
        for variant, expected_overall in (
            ("config-missing-policy", "CONFIGURATION_INCONSISTENT"),
            ("open-model-violation", "MISMATCH"),
        ):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                cfg = make_config(root)
                before = fingerprint_tree(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)
                data = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
                after = fingerprint_tree(root)
                self.assertEqual(before, after)
                self.assertEqual(data["status"], "DEGRADED")
                self.assertTrue(data["degraded"])
                self.assertFalse(data["validation"]["ok"])
                self.assertTrue(data["validation"]["errors"])
                self.assertEqual(
                    data["validation"]["counts"]["errors"],
                    len(data["validation"]["errors"]),
                )
                self.assertEqual(data["model_consistency"]["overall"], expected_overall)
                self.assertFalse(data["model_consistency"]["pass"])
                self.assertIn("engine", data)
                self.assertEqual(data["engine"]["revision"], store.load_snapshot(cfg, info.project_id).revision)
                serialized = json.dumps(data)
                for forbidden in (str(root), "Traceback", "plugin_token_sha256", ".runtime-token"):
                    self.assertNotIn(forbidden, serialized)
                for error_text in data["validation"]["errors"]:
                    self.assertNotIn("\n", error_text)
                    self.assertNotIn(str(root), error_text)

    def test_blockers_approvals_findings_freshness_next_actions_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "blockers-approvals-findings")
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = read_json(state_path)
            dirty = (
                f"dirty {CANARY_SES} session_id={CANARY_PLAIN} "
                f".opencode/plugins/.runtime-token plugin_token_sha256={CANARY_TOKEN_HASH} "
                f"{root}/state.json Traceback (most recent call last): ValueError"
            )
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
                    "description": "resolved blocker",
                    "status": "RESOLVED",
                    "created_at": "2026-12-30T12:00:00+00:00",
                    "resolution": "done",
                    "resolved_at": "2026-12-30T12:01:00+00:00",
                },
            ]
            state["approvals"] = [
                *state["approvals"],
                {
                    "id": "AP-000",
                    "action": "git_push",
                    "details": "granted approval",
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
            mutated_finding = False
            for review in state["reviews"]:
                for finding in review.get("findings", []):
                    if finding.get("status") == "OPEN" and finding.get("severity") == "High":
                        finding["description"] = f"finding {dirty}"
                        mutated_finding = True
                        break
                if mutated_finding:
                    break
            self.assertTrue(mutated_finding)
            write_json(state_path, state)

            cfg = make_config(root)
            next_actions = ["Resolve open blocker B-001 then continue."]

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                subcommand = argv[-1]
                if subcommand == "validate":
                    return outcome_for_payload(
                        validate_payload(
                            pid,
                            warnings=["health warning"],
                            counts={"errors": 0, "warnings": 1},
                        )
                    )
                if subcommand == "recover":
                    return outcome_for_payload(recover_payload(pid, next_actions=next_actions))
                return outcome_for_payload(status_payload(pid))

            adapter, _runner = make_stub_adapter(root, handler=handler)
            data = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            snapshot = store.load_snapshot(cfg, info.project_id)

            self.assertEqual(data["status"], "OK")
            self.assertFalse(data["degraded"])
            self.assertEqual(data["open_blockers"]["count"], 2)
            self.assertEqual(
                [item["id"] for item in data["open_blockers"]["items"]],
                ["B-001", "B-002"],
            )
            for item in data["open_blockers"]["items"]:
                self.assertEqual(set(item), set(projects_api.BLOCKER_FIELDS))
            self.assertIn("<token-path>", data["open_blockers"]["items"][-1]["description"])
            self.assertIn("<path>", data["open_blockers"]["items"][-1]["description"])

            self.assertEqual(data["pending_approvals"]["count"], 2)
            self.assertEqual(
                [item["id"] for item in data["pending_approvals"]["items"]],
                ["AP-001", "AP-002"],
            )
            for item in data["pending_approvals"]["items"]:
                self.assertEqual(set(item), set(projects_api.APPROVAL_FIELDS))
            self.assertIn("<token-path>", data["pending_approvals"]["items"][-1]["details"])

            expected_findings = gates.effective_open_blocking_findings(
                snapshot.state, snapshot.config, scope=gates.SCOPE_PLANNING
            )
            self.assertEqual(data["open_blocking_findings"]["count"], len(expected_findings))
            self.assertEqual(
                [item["id"] for item in data["open_blocking_findings"]["items"]],
                sorted(item["id"] for item in expected_findings),
            )
            for item in data["open_blocking_findings"]["items"]:
                self.assertEqual(set(item), set(projects_api.FINDING_FIELDS))

            expected_freshness = freshness.summarize_freshness(snapshot, now=lambda: FIXED_NOW)
            self.assertEqual(data["freshness"]["counts"], expected_freshness["counts"])
            self.assertEqual(data["freshness"]["total_tasks"], expected_freshness["total_tasks"])
            self.assertEqual(data["freshness"]["thresholds"], expected_freshness["thresholds"])
            self.assertEqual(data["next_actions"], next_actions)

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

    def test_lock_missing_absent_0444_symlink_and_nonregular_no_spawn_or_write(self) -> None:
        cases = (
            ("lock-absent", "lock_missing"),
            ("lock-readonly", "lock_not_writable"),
            ("lock-symlink", "lock_symlink"),
            ("lock-nonregular", "lock_not_regular"),
        )
        for variant, reason in cases:
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                cfg = make_config(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)
                lock_path = root / ".autonomous/.lock"
                lock_stat_before = os.lstat(lock_path) if lock_path.exists() else None
                before = fingerprint_tree(root)
                with mock.patch("subprocess.Popen", side_effect=AssertionError("spawned process")):
                    with self.assertRaises(DashboardError) as caught:
                        health_api.build_project_health(cfg, info.project_id, adapter=adapter)
                after = fingerprint_tree(root)
                exc = caught.exception
                self.assertEqual(exc.code, "lock_unavailable")
                self.assertEqual(exc.status, 503)
                self.assertEqual(exc.details["reason"], reason)
                self.assertEqual(adapter.spawn_count, 0)
                self.assertEqual(before, after)
                if variant == "lock-absent":
                    self.assertFalse(lock_path.exists())
                elif variant == "lock-readonly":
                    self.assertEqual(stat.S_IMODE(os.lstat(lock_path).st_mode), 0o444)
                    self.assertEqual(os.lstat(lock_path).st_mtime_ns, lock_stat_before.st_mtime_ns)
                envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                serialized = json.dumps(envelope)
                for forbidden in (
                    str(root),
                    "Traceback",
                    ".runtime-token",
                    fixtures.DEFAULT_TOKEN,
                    CANARY_SES,
                    CANARY_PLAIN,
                ):
                    self.assertNotIn(forbidden, serialized)
                self.assertFalse(envelope["ok"])
                self.assertEqual(envelope["error"]["code"], "lock_unavailable")

    def test_timeout_errors_are_sanitized_and_never_cached_while_success_is_cached(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            cfg = make_config(root, clock=clock)
            mode = {"timeout": True}

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                if mode["timeout"]:
                    return orchctl_adapter.SpawnOutcome(timed_out=True)
                return payload_runner(call)

            runner = StubRunner(handler)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
            with self.assertRaises(DashboardError) as caught:
                health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            exc = caught.exception
            self.assertEqual(exc.code, "engine_timeout")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.message, "engine invocation timed out")
            self.assertEqual(exc.details["reason"], "timeout")
            self.assertEqual(adapter.spawn_count, 1)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            serialized = json.dumps(envelope)
            for forbidden in (str(root), "Traceback", CANARY_SES, CANARY_PLAIN):
                self.assertNotIn(forbidden, serialized)

            mode["timeout"] = False
            clock.advance(6.0)
            healthy = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            self.assertEqual(healthy["status"], "OK")
            self.assertFalse(healthy["degraded"])
            self.assertEqual(adapter.spawn_count, 4)
            self.assertEqual(
                [call["argv"][-1] for call in runner.calls[:4]],
                ["validate", "validate", "recover", "status"],
            )
            warm = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            self.assertEqual(warm["engine"]["cache_status"], "hit")
            self.assertEqual(adapter.spawn_count, 4)
            self.assertEqual(warm["engine"]["cached_at"], healthy["engine"]["cached_at"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            clock = MutableClock()
            cfg = make_config(root, clock=clock)
            mode = {"status_timeout": True}

            def handler2(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                argv = call["argv"]
                subcommand = argv[-1]
                if subcommand == "status" and mode["status_timeout"]:
                    return orchctl_adapter.SpawnOutcome(timed_out=True)
                return payload_runner(call)

            adapter2, _runner2 = make_stub_adapter(root, handler=handler2, clock=clock)
            with self.assertRaises(DashboardError) as caught2:
                health_api.build_project_health(cfg, info.project_id, adapter=adapter2)
            self.assertEqual(caught2.exception.code, "engine_timeout")
            self.assertEqual(caught2.exception.status, 503)
            self.assertEqual(adapter2.spawn_count, 3)
            mode["status_timeout"] = False
            clock.advance(6.0)
            data = health_api.build_project_health(cfg, info.project_id, adapter=adapter2)
            self.assertEqual(data["status"], "OK")
            self.assertEqual(adapter2.spawn_count, 4)

    def test_engine_degraded_and_malformed_output_are_sanitized_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            dirty_error = {
                "ok": False,
                "error": (
                    f"engine failure {root}/state.json .opencode/plugins/.runtime-token "
                    f"plugin_token_sha256={CANARY_TOKEN_HASH} session {CANARY_SES} "
                    f"session_id={CANARY_PLAIN}\nTraceback (most recent call last):\n"
                    f'  File "{root}/orchctl.py", line 1, in <module>'
                ),
            }
            dirty_runner = StubRunner(
                lambda call: orchctl_adapter.SpawnOutcome(
                    exit_code=2,
                    stdout=b"",
                    stderr=json.dumps(dirty_error).encode("utf-8"),
                )
            )
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=dirty_runner)
            with self.assertRaises(DashboardError) as caught:
                health_api.build_project_health(cfg, info.project_id, adapter=adapter)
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
                health_api.build_project_health(cfg, info.project_id, adapter=adapter2)
            self.assertEqual(caught2.exception.code, "engine_degraded")
            self.assertEqual(caught2.exception.message, "engine command failed with exit code 2")
            serialized2 = json.dumps(
                caught2.exception.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            )
            for forbidden in ("Traceback", "RuntimeError", CANARY_SES, CANARY_TOKEN_HASH, str(root)):
                self.assertNotIn(forbidden, serialized2)

            malformed_runner = StubRunner(
                lambda call: outcome_for_payload({"ok": True, "project_id": info.project_id})
            )
            adapter3 = orchctl_adapter.OrchctlAdapter(cfg, runner=malformed_runner)
            with self.assertRaises(DashboardError) as caught3:
                health_api.build_project_health(cfg, info.project_id, adapter=adapter3)
            self.assertEqual(caught3.exception.code, "engine_degraded")
            self.assertEqual(caught3.exception.status, 503)
            self.assertEqual(caught3.exception.message, "engine returned malformed output")
            self.assertNotIn(str(root), json.dumps(caught3.exception.to_envelope(data_root=root)))

    def test_unknown_path_like_symlink_and_corrupt_errors_never_spawn(self) -> None:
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
            for project_id in (
                "missing-project",
                "../escape",
                "a/b",
                "%2e%2e%2fetc",
                "/etc/passwd",
                "linked-project",
                "symlink-state",
            ):
                with self.subTest(project_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        health_api.build_project_health(cfg, project_id, adapter=adapter)
                    self.assertEqual(caught.exception.code, "project_not_found")
                    self.assertEqual(caught.exception.status, 404)
                    self.assertNotIn(str(root), caught.exception.message)
            for project_id in ("secrets.yaml", ".env"):
                with self.subTest(secret_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        health_api.build_project_health(cfg, project_id, adapter=adapter)
                    self.assertEqual(caught.exception.code, "secret_path_rejected")
                    self.assertEqual(caught.exception.status, 400)
            for project_id in ("bad id", "a" * 129, "-bad"):
                with self.subTest(invalid_id=project_id):
                    with self.assertRaises(DashboardError) as caught:
                        health_api.build_project_health(cfg, project_id, adapter=adapter)
                    self.assertEqual(caught.exception.code, "invalid_project_id")
                    self.assertEqual(caught.exception.status, 400)
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])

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
                cfg = make_config(root)
                adapter, runner = make_stub_adapter(root)
                with self.assertRaises(DashboardError) as caught:
                    health_api.build_project_health(cfg, info.project_id, adapter=adapter)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(caught.exception.status, status)
                self.assertNotIn(str(root), caught.exception.message)
                self.assertEqual(adapter.spawn_count, 0)
                self.assertEqual(runner.calls, [])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root)
            adapter, runner = make_stub_adapter(root)
            with mock.patch.object(
                store,
                "load_snapshot",
                side_effect=store.StoreError("state_unreadable", "project state is unreadable"),
            ):
                with self.assertRaises(DashboardError) as caught:
                    health_api.build_project_health(
                        make_config(root), "fixture-project", adapter=adapter
                    )
            self.assertEqual(caught.exception.code, "state_unreadable")
            self.assertEqual(caught.exception.status, 503)
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])


class HealthCompositionRaceTests(unittest.TestCase):
    @staticmethod
    def _mutate_state_to_b(state_path: Path) -> None:
        state = read_json(state_path)
        state["stage"] = "FINAL_REVIEW"
        state["current_wave"] = "W9"
        state["blockers"] = [
            {
                "id": "B-RACE",
                "type": "technical",
                "description": "State changed during health composition",
                "status": "OPEN",
                "created_at": "2026-12-30T12:00:00+00:00",
                "resolution": None,
                "resolved_at": None,
            }
        ]
        write_json(state_path, state)

    @staticmethod
    def _marker_handler(marker: dict[str, str]) -> Any:
        def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
            argv = call["argv"]
            pid = argv[argv.index("--project") + 1]
            subcommand = argv[-1]
            value = marker["value"]
            if subcommand == "validate":
                return outcome_for_payload(
                    validate_payload(
                        pid,
                        warnings=[f"validate-{value}"],
                        counts={"errors": 0, "warnings": 1},
                    )
                )
            if subcommand == "recover":
                return outcome_for_payload(
                    recover_payload(pid, next_actions=[f"recover-{value}"])
                )
            return outcome_for_payload(
                status_payload(
                    pid,
                    model_consistency=canonical_consistency(
                        configured_agents=41 if value == "B" else 29
                    ),
                )
            )

        return handler

    def _assert_revision_b(
        self,
        response: dict[str, Any],
        rev_a: str,
        rev_b: str,
    ) -> None:
        self.assertTrue(response["ok"])
        self.assertIsNone(response["error"])
        self.assertEqual(response["revision"], rev_b)
        data = response["data"]
        self.assertEqual(data["engine"]["revision"], rev_b)
        self.assertEqual(data["open_blockers"]["count"], 1)
        self.assertEqual(
            [item["id"] for item in data["open_blockers"]["items"]], ["B-RACE"]
        )
        self.assertEqual(data["validation"]["warnings"], ["validate-B"])
        self.assertEqual(data["next_actions"], ["recover-B"])
        self.assertEqual(data["model_consistency"]["configured_agents"], 41)
        serialized = json.dumps(response)
        self.assertNotIn(rev_a, serialized)
        self.assertNotIn("validate-A", serialized)
        self.assertNotIn("recover-A", serialized)

    def test_health_reloads_snapshot_when_state_changes_between_load_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            marker = {"value": "A"}
            adapter, runner = make_stub_adapter(
                root, handler=self._marker_handler(marker)
            )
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
                    self._mutate_state_to_b(state_path)
                    marker["value"] = "B"
                return snapshot

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=racing_load
            ):
                response = health_api.build_project_health_response(
                    cfg, info.project_id, adapter=adapter
                )
            rev_b = store.load_snapshot(cfg, info.project_id).revision
            self.assertNotEqual(rev_b, rev_a)
            self.assertEqual(loads, [rev_a, rev_b])
            self.assertEqual(adapter.spawn_count, 3)
            self.assertEqual(len(runner.calls), 3)
            self._assert_revision_b(response, rev_a, rev_b)

    def test_health_mutation_between_engine_calls_retries_one_consistent_revision(self) -> None:
        for trigger in ("recover", "status"):
            with self.subTest(trigger=trigger), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_healthy_root(root)
                cfg = make_config(root)
                state_path = info.state_path
                rev_a = store.load_snapshot(cfg, info.project_id).revision
                marker = {"value": "A"}
                mutated = {"done": False}
                base_handler = self._marker_handler(marker)

                def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                    if call["argv"][-1] == trigger and not mutated["done"]:
                        mutated["done"] = True
                        self._mutate_state_to_b(state_path)
                        marker["value"] = "B"
                    return base_handler(call)

                adapter, _runner = make_stub_adapter(root, handler=handler)
                real_load = projects_api.load_project_snapshot
                loads: list[str] = []

                def counting_load(
                    config_or_root: Any,
                    project_id: str,
                    *,
                    data_root: Any = None,
                ) -> Any:
                    snapshot = real_load(
                        config_or_root, project_id, data_root=data_root
                    )
                    loads.append(snapshot.revision)
                    return snapshot

                with mock.patch.object(
                    projects_api, "load_project_snapshot", side_effect=counting_load
                ):
                    response = health_api.build_project_health_response(
                        cfg, info.project_id, adapter=adapter
                    )
                rev_b = store.load_snapshot(cfg, info.project_id).revision
                self.assertNotEqual(rev_b, rev_a)
                self.assertEqual(loads, [rev_a, rev_b])
                self.assertTrue(mutated["done"])
                self._assert_revision_b(response, rev_a, rev_b)

    def test_health_retries_when_input_fingerprint_changes_between_engine_calls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            marker = {"value": "A"}
            mutated = {"done": False}
            agent_file = root / ".opencode" / "agents" / "backend-engineer.md"
            base_handler = self._marker_handler(marker)

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                if call["argv"][-1] == "recover" and not mutated["done"]:
                    mutated["done"] = True
                    agent_file.write_text(
                        agent_file.read_text(encoding="utf-8")
                        + "\n<!-- fingerprint race -->\n",
                        encoding="utf-8",
                    )
                    marker["value"] = "B"
                return base_handler(call)

            adapter, _runner = make_stub_adapter(root, handler=handler)
            real_load = projects_api.load_project_snapshot
            loads: list[str] = []

            def counting_load(
                config_or_root: Any,
                project_id: str,
                *,
                data_root: Any = None,
            ) -> Any:
                snapshot = real_load(
                    config_or_root, project_id, data_root=data_root
                )
                loads.append(snapshot.revision)
                return snapshot

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=counting_load
            ):
                response = health_api.build_project_health_response(
                    cfg, info.project_id, adapter=adapter
                )
            self.assertTrue(mutated["done"])
            self.assertEqual(loads, [rev_a, rev_a])
            self.assertTrue(response["ok"])
            self.assertEqual(response["revision"], rev_a)
            data = response["data"]
            self.assertEqual(data["engine"]["revision"], rev_a)
            self.assertEqual(data["validation"]["warnings"], ["validate-B"])
            self.assertEqual(data["next_actions"], ["recover-B"])
            self.assertEqual(data["model_consistency"]["configured_agents"], 41)
            serialized = json.dumps(response)
            self.assertNotIn("validate-A", serialized)
            self.assertNotIn("recover-A", serialized)

    def test_health_persistent_mismatch_returns_structured_transient_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path
            marker = {"value": "A"}
            adapter, _runner = make_stub_adapter(
                root, handler=self._marker_handler(marker)
            )
            real_make_adapter = projects_api.make_adapter
            real_load = projects_api.load_project_snapshot
            mutation_count = {"value": 0}
            loads: list[str] = []

            def counting_load(
                config_or_root: Any,
                project_id: str,
                *,
                data_root: Any = None,
            ) -> Any:
                snapshot = real_load(
                    config_or_root, project_id, data_root=data_root
                )
                loads.append(snapshot.revision)
                return snapshot

            def racing_make_adapter(
                config_or_root: Any,
                clock: Any = None,
                *,
                adapter: Any = None,
            ) -> Any:
                mutation_count["value"] += 1
                state = read_json(state_path)
                state["updated_at"] = (
                    f"2026-12-30T12:0{mutation_count['value']}:45+00:00"
                )
                write_json(state_path, state)
                marker["value"] = "B" if mutation_count["value"] % 2 else "A"
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=counting_load
            ), mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                with self.assertRaises(DashboardError) as caught:
                    health_api.build_project_health(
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
            self.assertEqual(
                mutation_count["value"], projects_api.MAX_COMPOSITION_ATTEMPTS
            )
            self.assertEqual(len(loads), projects_api.MAX_COMPOSITION_ATTEMPTS)
            self.assertLessEqual(adapter.spawn_count, 2 * 3)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertFalse(envelope["ok"])
            self.assertIsNone(envelope["data"])
            self.assertIsNone(envelope["revision"])
            serialized = json.dumps(envelope)
            for forbidden in (
                str(root),
                "Traceback",
                "open_blockers",
                "next_actions",
                "validation",
                "model_consistency",
                "freshness",
            ):
                self.assertNotIn(forbidden, serialized)


class HealthRedactionTests(unittest.TestCase):
    def test_health_output_redacts_canary_state_adapter_and_next_action_values(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = read_json(state_path)
            dirty = (
                f"dirty {fixtures.CANARY_SES_SESSION} session_id={fixtures.CANARY_NON_SES_SESSION} "
                f"source_session_id={fixtures.CANARY_NON_SES_SOURCE} "
                f".opencode/plugins/.runtime-token plugin_token_sha256={info.token_sha256} "
                f"{root}/.autonomous/projects/{info.project_id}/state.json "
                "Traceback (most recent call last):\n"
                f'  File "{root}/x.py", line 1, in <module>\n'
                f"ValueError: boom {info.token}"
            )
            state["blockers"] = [
                {
                    "id": "B-001",
                    "type": "human_approval",
                    "description": dirty,
                    "status": "OPEN",
                    "created_at": "2026-12-30T12:03:00+00:00",
                    "resolution": None,
                    "resolved_at": None,
                }
            ]
            state["approvals"] = [
                {
                    "id": "AP-001",
                    "action": "production_deploy",
                    "details": dirty,
                    "status": "REQUESTED",
                    "requested_at": "2026-12-30T12:04:00+00:00",
                    "granted_by": None,
                    "new_model": None,
                    "decided_at": None,
                }
            ]
            if state.get("reviews") and state["reviews"][0].get("findings"):
                state["reviews"][0]["findings"][0]["description"] = dirty
                state["reviews"][0]["findings"][0]["severity"] = "High"
                state["reviews"][0]["findings"][0]["status"] = "OPEN"
            write_json(state_path, state)

            dirty_next_actions = [dirty]
            dirty_consistency = canonical_consistency(
                latest_mismatch={
                    "id": "MV-001",
                    "session_id": fixtures.CANARY_SES_SESSION,
                    "reason": dirty,
                }
            )

            def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                subcommand = argv[-1]
                if subcommand == "validate":
                    return outcome_for_payload(
                        validate_payload(
                            pid,
                            ok=False,
                            errors=[dirty],
                            warnings=[f"warning {dirty}"],
                            counts={"errors": 1, "warnings": 1},
                            model_lock=canonical_model_lock(
                                pid,
                                plugin_token_sha256=info.token_sha256,
                            ),
                            model_consistency=dirty_consistency,
                        ),
                        exit_code=1,
                    )
                if subcommand == "recover":
                    return outcome_for_payload(
                        recover_payload(
                            pid,
                            next_actions=dirty_next_actions,
                            model_consistency=dirty_consistency,
                        )
                    )
                return outcome_for_payload(
                    status_payload(
                        pid,
                        model_lock=canonical_model_lock(
                            pid,
                            plugin_token_sha256=info.token_sha256,
                        ),
                        model_consistency=dirty_consistency,
                        next_actions=dirty_next_actions,
                    )
                )

            cfg = make_config(root)
            adapter, _runner = make_stub_adapter(root, handler=handler)
            data = health_api.build_project_health(cfg, info.project_id, adapter=adapter)
            response = health_api.build_project_health_response(
                cfg, info.project_id, adapter=adapter
            )
            self.assertEqual(data["status"], "DEGRADED")
            self.assertTrue(data["degraded"])
            self.assertFalse(data["validation"]["ok"])
            self.assertEqual(len(data["validation"]["errors"]), 1)
            self.assertNotIn("\n", data["validation"]["errors"][0])
            self.assertNotIn("\n", data["validation"]["warnings"][0])
            self.assertEqual(
                data["model_consistency"]["latest_mismatch"]["session_id"],
                "ses_<redacted>",
            )
            self.assertEqual(data["open_blockers"]["count"], 1)
            self.assertEqual(data["pending_approvals"]["count"], 1)
            self.assertGreaterEqual(data["open_blocking_findings"]["count"], 1)

            for payload in (data, response):
                serialized = json.dumps(payload)
                for forbidden in (
                    fixtures.CANARY_TOKEN,
                    info.token_sha256,
                    "plugin_token_sha256",
                    ".runtime-token",
                    fixtures.CANARY_SES_SESSION,
                    fixtures.CANARY_NON_SES_SESSION,
                    fixtures.CANARY_NON_SES_SOURCE,
                    "Traceback",
                    "ValueError",
                    str(root),
                ):
                    self.assertNotIn(forbidden, serialized)
                self.assertIn("<path>", serialized)
                self.assertIn("<token-path>", serialized)
                self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", json.dumps(data))
            self.assertEqual(data["model_lock"]["model_id"], fixtures.MODEL_ID)
            self.assertNotIn("plugin_sha256", data["model_lock"])

            # No direct token/secret file access in the health module.
            source = Path(health_api.__file__).read_text(encoding="utf-8")
            self.assertNotIn(".runtime-token", source)
            self.assertNotIn("plugin_token_sha256", source)


if __name__ == "__main__":
    unittest.main()
