"""Tests for Phase 2 model-lock, agents and delegations read models (T-010).

Covers canonical adapter parity for model-lock consistency/coverage on healthy
and drift fixtures, missing-lock degraded UNKNOWN behavior, adapter failure
propagation without spawn/write, catalog mapping of all 29 agents including
zero-usage entries, profile-vs-override and usage joins, missing/corrupt catalog
structured errors, delegation flat chronology/tree/redaction/review-id
derivation, canary absence, revision metadata and static no-secret-IO /
no-duplicated-consistency checks.
"""
from __future__ import annotations

import ast
import atexit
import hashlib
import json
import os
import shutil
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

from dashboard import (
    agents_api,
    delegations_api,
    freshness,
    model_lock_api,
    orchctl_adapter,
    projects_api,
    store,
)
from dashboard.config import DashboardConfig
from dashboard.errors import DashboardError
from dashboard.tests import fixtures

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
BASE_DT = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)
CANARY_SES = "ses_CANARY_model_lock_agents_123"
CANARY_PLAIN = "plain-canary-model-lock-agents-456"
CANARY_TOKEN_HASH = "e" * 64


def _remove_generated_bytecode() -> None:
    """Remove generated ``__pycache__`` directories under dashboard after the run.

    Test runs must leave no bytecode artifacts in the repository; only generated
    bytecode cache directories are deleted, never source or fixture files.
    """
    dashboard_dir = Path(__file__).resolve().parents[1]
    for cache_dir in sorted(dashboard_dir.rglob("__pycache__")):
        if cache_dir.is_dir() and not cache_dir.is_symlink():
            shutil.rmtree(cache_dir, ignore_errors=True)


atexit.register(_remove_generated_bytecode)


def ts(offset: int) -> str:
    return (BASE_DT + timedelta(seconds=offset)).isoformat(timespec="seconds")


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


def canonical_catalog() -> dict[str, Any]:
    return read_json(fixtures.REPO_ROOT / "orchestration" / "agent-catalog.json")


def assert_no_forbidden(
    test: unittest.TestCase,
    payload: Any,
    *,
    root: Path,
    extra: tuple[str, ...] = (),
) -> str:
    serialized = json.dumps(payload)
    forbidden = (
        str(root),
        "plugin_token_sha256",
        ".runtime-token",
        "Traceback",
        "ValueError",
        fixtures.ROOT_SESSION_ID,
        fixtures.CHILD_COMPLETED_SESSION,
        fixtures.CHILD_CURRENT_COMPLETED_SESSION,
        fixtures.CHILD_IN_PROGRESS_SESSION,
        fixtures.HISTORICAL_SESSION,
        *extra,
    )
    for item in forbidden:
        test.assertNotIn(item, serialized)
    return serialized


def set_state(root: Path, project_id: str, state: dict[str, Any]) -> None:
    write_json(root / ".autonomous" / "projects" / project_id / "state.json", state)


class StubRunner:
    def __init__(self, outcome: Any) -> None:
        self.outcome = outcome
        self.calls: list[dict[str, Any]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        self.calls.append({"argv": list(argv), **kwargs})
        return self.outcome


class HandlerRunner:
    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def __call__(self, argv: list[str], **kwargs: Any) -> Any:
        call = {"argv": list(argv), **kwargs}
        self.calls.append(call)
        return self.handler(call)


def status_outcome_for_marker(
    project_id: str, marker: str
) -> orchctl_adapter.SpawnOutcome:
    payload = {
        "project_id": project_id,
        "stage": "EXECUTING",
        "plan_version": 1,
        "approved_plan_version": 1,
        "current_wave": "W4",
        "updated_at": "2026-12-30T12:05:00+00:00",
        "tasks": {"T-001": "IN_PROGRESS"},
        "waves": {"W4": "IN_PROGRESS"},
        "model_lock": {
            "model_id": fixtures.MODEL_ID,
            "provider_id": fixtures.PROVIDER_ID,
            "model": fixtures.MODEL_NAME,
            "variant": fixtures.MODEL_VARIANT,
            "version": 1,
            "source": "opencode-session-api",
            "created_at": "2026-12-30T12:00:01+00:00",
            "plugin_sha256": "c" * 64,
            "runtime_enforcement": "local_plugin",
            "migrations": 0,
        },
        "model_consistency": {
            "overall": "CONFIGURATION_VERIFIED",
            "pass": True,
            "configured_agents": 41 if marker == "B" else 29,
            "consistent_agents": 41 if marker == "B" else 29,
            "runtime_coverage": "UNAVAILABLE",
            "mismatches": 0,
            "runtime_status": "UNAVAILABLE",
        },
        "next_actions": [],
    }
    return orchctl_adapter.SpawnOutcome(
        exit_code=0,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
    )


# =========================================================================== model-lock


class ModelLockApiTests(unittest.TestCase):
    def tearDown(self) -> None:
        projects_api.clear_default_adapters()

    def test_healthy_contract_fields_parity_redaction_and_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            adapter = orchctl_adapter.OrchctlAdapter(cfg)

            data = model_lock_api.build_project_model_lock(
                cfg, info.project_id, adapter=adapter
            )
            status_result = adapter.status(info.project_id)
            validate_result = adapter.validate(info.project_id)
            after = fingerprint_tree(root)

            self.assertEqual(before, after)
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(tuple(data.keys()), model_lock_api.MODEL_LOCK_TOP_FIELDS)
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(data["status"], "OK")
            self.assertFalse(data["degraded"])
            self.assertIsNone(data["degraded_reason"])

            lock_view = status_result.model_lock or {}
            for field in (
                "model_id",
                "provider_id",
                "model",
                "variant",
                "version",
                "source",
                "plugin_sha256",
            ):
                self.assertEqual(data[field], lock_view[field])
            self.assertEqual(data["created_at"], "2026-12-30T12:00:01+00:00")
            self.assertEqual(data["plugin_sha256"], info.plugin_sha256)
            self.assertEqual(data["runtime_enforcement"], "local_plugin")
            self.assertEqual(data["model_id"], fixtures.MODEL_ID)
            self.assertEqual(data["version"], 1)
            self.assertEqual(data["migrations"], [])

            self.assertEqual(data["consistency"], status_result.model_consistency)
            self.assertEqual(
                data["consistency"], validate_result.model_consistency
            )
            self.assertEqual(data["consistency"]["overall"], "CONFIGURATION_VERIFIED")
            self.assertTrue(data["consistency"]["pass"])

            violations = data["violations"]
            self.assertEqual(tuple(violations.keys()), model_lock_api.VIOLATIONS_TOP_FIELDS)
            self.assertEqual(violations["open"], [])
            self.assertEqual(violations["open_count"], 0)
            self.assertEqual(violations["historical_count"], 1)
            historical = violations["historical"]
            self.assertEqual(len(historical), 1)
            self.assertEqual(tuple(historical[0].keys()), model_lock_api.VIOLATION_FIELDS)
            self.assertEqual(historical[0]["id"], "MV-001")
            self.assertEqual(historical[0]["status"], "RESOLVED")
            self.assertEqual(historical[0]["session"], "ses_<redacted>")
            self.assertIn("Stop; do not switch models", historical[0]["remediation"])
            self.assertEqual(historical[0]["evidence"], "EVIDENCE/MV-001-resolution.md")
            self.assertEqual(historical[0]["resolved_at"], "2026-12-30T12:01:35+00:00")

            expected_checks = delegations_api.project_delegation_checks(snapshot, root)
            self.assertEqual(data["delegation_checks"], expected_checks)
            self.assertEqual(len(data["delegation_checks"]), len(snapshot.delegation_checks))
            for check in data["delegation_checks"]:
                self.assertEqual(tuple(check.keys()), delegations_api.DELEGATION_FIELDS)

            self.assertEqual(data["limitations"], model_lock_api.MODEL_LOCK_LIMITATIONS)
            self.assertEqual(len(data["limitations"]), 3)

            response = model_lock_api.build_project_model_lock_response(
                cfg, info.project_id, adapter=adapter
            )
            self.assertEqual(
                set(response), {"ok", "data", "error", "generated_at", "revision"}
            )
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], snapshot.revision)
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)

            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(fixtures.DEFAULT_TOKEN, info.token, info.token_sha256),
            )
            self.assertIn("plugin_sha256", serialized)
            self.assertIn("ses_<redacted>", serialized)

    def test_drift_fixtures_parity_migrations_and_open_violation(self) -> None:
        for variant in ("migrations", "open-model-violation", "config-missing-policy"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                cfg = make_config(root)
                snapshot = store.load_snapshot(cfg, info.project_id)
                before = fingerprint_tree(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)

                data = model_lock_api.build_project_model_lock(
                    cfg, info.project_id, adapter=adapter
                )
                status_result = adapter.status(info.project_id)
                validate_result = adapter.validate(info.project_id)
                after = fingerprint_tree(root)
                self.assertEqual(before, after)

                self.assertEqual(data["consistency"], status_result.model_consistency)
                self.assertEqual(
                    data["consistency"], validate_result.model_consistency
                )
                lock_view = status_result.model_lock or {}
                for field in (
                    "model_id",
                    "provider_id",
                    "model",
                    "variant",
                    "version",
                    "source",
                    "plugin_sha256",
                ):
                    self.assertEqual(data[field], lock_view[field])
                self.assertEqual(
                    data["created_at"], lock_view.get("created_at")
                )
                self.assertEqual(
                    data["delegation_checks"],
                    delegations_api.project_delegation_checks(snapshot, root),
                )

                migrations = snapshot.state["project"]["model_lock"].get("migrations", [])
                if variant == "migrations":
                    self.assertEqual(len(data["migrations"]), len(migrations))
                    self.assertEqual(len(data["migrations"]), 1)
                    self.assertEqual(
                        tuple(data["migrations"][0].keys()),
                        model_lock_api.MIGRATION_FIELDS,
                    )
                    migration = data["migrations"][0]
                    expected_migration = migrations[0]
                    for field in model_lock_api.MIGRATION_FIELDS:
                        self.assertEqual(migration[field], expected_migration[field])
                    self.assertEqual(migration["version"], 2)
                    self.assertEqual(migration["approval_id"], "AP-001")
                    self.assertEqual(migration["authorized_by"], "human-owner")
                    self.assertEqual(migration["adr_id"], "ADR-002")
                    self.assertEqual(
                        migration["adr_file"], expected_migration["adr_file"]
                    )
                    self.assertEqual(data["model_id"], fixtures.MIGRATED_MODEL_ID)
                    self.assertEqual(data["version"], 2)
                else:
                    self.assertEqual(data["migrations"], [])

                violations = data["violations"]
                if variant == "open-model-violation":
                    self.assertEqual(data["consistency"]["overall"], "MISMATCH")
                    self.assertFalse(data["consistency"]["pass"])
                    self.assertEqual(violations["open_count"], 1)
                    self.assertEqual(violations["historical_count"], 1)
                    self.assertEqual(
                        [item["id"] for item in violations["open"]], ["MV-002"]
                    )
                    self.assertEqual(
                        [item["id"] for item in violations["historical"]], ["MV-001"]
                    )
                    open_item = violations["open"][0]
                    self.assertEqual(
                        tuple(open_item.keys()), model_lock_api.VIOLATION_FIELDS
                    )
                    self.assertEqual(open_item["status"], "OPEN")
                    self.assertEqual(open_item["session"], "ses_<redacted>")
                    self.assertEqual(open_item["task_id"], "T-001")
                    self.assertEqual(
                        open_item["actual_model_id"], fixtures.OTHER_MODEL_ID
                    )
                    self.assertIsNone(open_item["resolution"])
                    self.assertIsNone(open_item["resolved_at"])
                    self.assertEqual(
                        open_item["evidence"], None
                    )
                else:
                    self.assertEqual(violations["open"], [])
                    self.assertEqual(violations["open_count"], 0)
                    self.assertEqual(violations["historical_count"], 1)

                serialized = assert_no_forbidden(
                    self,
                    data,
                    root=root,
                    extra=(info.token, info.token_sha256, fixtures.CANARY_SES_SESSION),
                )
                self.assertNotIn("plugin_token_sha256", serialized)

    def test_missing_lock_returns_degraded_unknown_structured_state(self) -> None:
        mutations = ("remove_project", "lock_none", "missing_model_id")
        for mutation in mutations:
            with self.subTest(mutation=mutation), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_healthy_root(root)
                state = read_json(info.state_path)
                if mutation == "remove_project":
                    state.pop("project", None)
                elif mutation == "lock_none":
                    state["project"]["model_lock"] = None
                else:
                    state["project"]["model_lock"].pop("model_id", None)
                set_state(root, info.project_id, state)
                cfg = make_config(root)
                snapshot = store.load_snapshot(cfg, info.project_id)
                before = fingerprint_tree(root)
                adapter = orchctl_adapter.OrchctlAdapter(cfg)

                data = model_lock_api.build_project_model_lock(
                    cfg, info.project_id, adapter=adapter
                )
                after = fingerprint_tree(root)
                self.assertEqual(before, after)
                self.assertEqual(tuple(data.keys()), model_lock_api.MODEL_LOCK_TOP_FIELDS)
                self.assertEqual(data["project_id"], info.project_id)
                self.assertEqual(data["status"], "UNKNOWN")
                self.assertTrue(data["degraded"])
                self.assertEqual(data["degraded_reason"], "model_lock_missing")
                for field in (
                    "model_id",
                    "provider_id",
                    "model",
                    "variant",
                    "version",
                    "source",
                    "created_at",
                    "plugin_sha256",
                    "runtime_enforcement",
                ):
                    self.assertIsNone(data[field])
                self.assertEqual(data["migrations"], [])
                self.assertIsNone(data["consistency"])
                self.assertEqual(
                    data["violations"],
                    {
                        "open": [],
                        "historical": [],
                        "open_count": 0,
                        "historical_count": 0,
                    },
                )
                self.assertEqual(data["delegation_checks"], [])
                self.assertEqual(
                    data["limitations"], model_lock_api.MODEL_LOCK_MISSING_LIMITATIONS
                )
                self.assertTrue(data["limitations"])
                self.assertIn("missing", data["limitations"][0].lower())

                response = model_lock_api.build_project_model_lock_response(
                    cfg, info.project_id, adapter=adapter
                )
                self.assertTrue(response["ok"])
                self.assertIsNone(response["error"])
                self.assertEqual(response["revision"], snapshot.revision)
                self.assertEqual(response["data"], data)
                assert_no_forbidden(
                    self,
                    response,
                    root=root,
                    extra=(fixtures.DEFAULT_TOKEN, info.token, info.token_sha256),
                )

    def test_adapter_lock_unavailable_and_timeout_fail_structured_no_writes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "lock-absent")
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            adapter = orchctl_adapter.OrchctlAdapter(cfg)
            with mock.patch("subprocess.Popen", side_effect=AssertionError("spawned")):
                with self.assertRaises(DashboardError) as caught:
                    model_lock_api.build_project_model_lock(
                        cfg, info.project_id, adapter=adapter
                    )
            after = fingerprint_tree(root)
            exc = caught.exception
            self.assertEqual(exc.code, "lock_unavailable")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.details["reason"], "lock_missing")
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(before, after)
            self.assertFalse((root / ".autonomous" / ".lock").exists())
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertEqual(envelope["revision"], snapshot.revision)
            self.assertEqual(envelope["error"]["code"], "lock_unavailable")
            self.assertNotIn(str(root), json.dumps(envelope))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            runner = StubRunner(orchctl_adapter.SpawnOutcome(timed_out=True))
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
            with self.assertRaises(DashboardError) as caught:
                model_lock_api.build_project_model_lock(
                    cfg, info.project_id, adapter=adapter
                )
            exc = caught.exception
            self.assertEqual(exc.code, "engine_timeout")
            self.assertEqual(exc.status, 503)
            self.assertEqual(exc.message, "engine invocation timed out")
            self.assertEqual(adapter.spawn_count, 1)
            self.assertNotIn(str(root), json.dumps(exc.to_envelope(data_root=root)))

    def test_canary_redaction_omits_token_hash_path_and_session_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            state = read_json(info.state_path)
            dirty = (
                f"dirty {fixtures.CANARY_SES_SESSION} "
                f"session_id={fixtures.CANARY_NON_SES_SESSION} "
                f".opencode/plugins/.runtime-token plugin_token_sha256={info.token_sha256} "
                f"{root}/.autonomous/projects/{info.project_id}/state.json "
                "Traceback (most recent call last):\n"
                f'  File "{root}/x.py", line 1, in <module>\n'
                f"ValueError: boom {info.token}"
            )
            violations = state["project"]["model_lock"]["violations"]
            self.assertTrue(violations)
            violations[0]["reason"] = dirty
            set_state(root, info.project_id, state)
            cfg = make_config(root)
            before = fingerprint_tree(root)
            adapter = orchctl_adapter.OrchctlAdapter(cfg)

            data = model_lock_api.build_project_model_lock(
                cfg, info.project_id, adapter=adapter
            )
            after = fingerprint_tree(root)
            self.assertEqual(before, after)

            violations_out = data["violations"]
            self.assertEqual(violations_out["open"], [])
            self.assertEqual(violations_out["historical_count"], 1)
            reason = violations_out["historical"][0]["reason"]
            self.assertIn("<token-path>", reason)
            self.assertIn("<path>", reason)
            self.assertIn("ses_<redacted>", reason)
            self.assertIn("<redacted-session>", reason)
            self.assertNotIn("\n", reason)

            serialized = assert_no_forbidden(
                self,
                data,
                root=root,
                extra=(
                    fixtures.CANARY_TOKEN,
                    info.token_sha256,
                    fixtures.CANARY_SES_SESSION,
                    fixtures.CANARY_NON_SES_SESSION,
                    fixtures.CANARY_NON_SES_SOURCE,
                ),
            )
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)
            self.assertIn("<token-path>", serialized)
            self.assertIn("<path>", serialized)


    def test_reloads_snapshot_when_state_changes_between_load_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            marker = {"value": "A"}

            def handler(call: dict[str, Any]) -> Any:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                return status_outcome_for_marker(pid, marker["value"])

            runner = HandlerRunner(handler)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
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
                    lock = state["project"]["model_lock"]
                    lock["version"] = 2
                    lock["migrations"] = [
                        {
                            "version": 2,
                            "from_model_id": fixtures.MODEL_ID,
                            "to_model_id": fixtures.MIGRATED_MODEL_ID,
                            "approval_id": "AP-RACE",
                            "authorized_by": "human-owner",
                            "reason": "Race mutation migration",
                            "at": "2026-12-30T12:06:00+00:00",
                            "adr_id": "ADR-009",
                            "adr_file": (
                                f".autonomous/projects/{info.project_id}/"
                                "DECISIONS/ADR-009-race.md"
                            ),
                        }
                    ]
                    write_json(state_path, state)
                    marker["value"] = "B"
                return snapshot

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=racing_load
            ):
                response = model_lock_api.build_project_model_lock_response(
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
            self.assertEqual(data["version"], 2)
            self.assertEqual(len(data["migrations"]), 1)
            self.assertEqual(data["migrations"][0]["version"], 2)
            self.assertEqual(data["migrations"][0]["approval_id"], "AP-RACE")
            self.assertEqual(data["consistency"]["configured_agents"], 41)
            self.assertEqual(data["runtime_enforcement"], "local_plugin")
            self.assertNotIn(rev_a, json.dumps(response))

    def test_persistent_revision_mismatch_returns_structured_transient_503(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = info.state_path

            def handler(call: dict[str, Any]) -> Any:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                return status_outcome_for_marker(pid, "A")

            runner = HandlerRunner(handler)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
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
                    f"2026-12-30T12:0{mutation_count['value']}:50+00:00"
                )
                write_json(state_path, state)
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "load_project_snapshot", side_effect=counting_load
            ), mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                with self.assertRaises(DashboardError) as caught:
                    model_lock_api.build_project_model_lock(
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
            self.assertEqual(adapter.spawn_count, 2)
            self.assertEqual(len(runner.calls), 2)
            envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
            self.assertFalse(envelope["ok"])
            self.assertIsNone(envelope["data"])
            self.assertIsNone(envelope["revision"])
            serialized = json.dumps(envelope)
            for forbidden in (
                str(root),
                "Traceback",
                "migrations",
                "consistency",
                "delegation_checks",
            ):
                self.assertNotIn(forbidden, serialized)

    def test_retries_when_input_fingerprint_changes_between_snapshot_and_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            rev_a = store.load_snapshot(cfg, info.project_id).revision
            marker = {"value": "A"}

            def handler(call: dict[str, Any]) -> Any:
                argv = call["argv"]
                pid = argv[argv.index("--project") + 1]
                return status_outcome_for_marker(pid, marker["value"])

            runner = HandlerRunner(handler)
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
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
                    marker["value"] = "B"
                return real_make_adapter(config_or_root, clock, adapter=adapter)

            with mock.patch.object(
                projects_api, "make_adapter", side_effect=racing_make_adapter
            ):
                response = model_lock_api.build_project_model_lock_response(
                    cfg, info.project_id, adapter=adapter
                )
            self.assertEqual(adapter_calls["value"], 2)
            self.assertEqual(adapter.spawn_count, 1)
            self.assertEqual(len(runner.calls), 1)
            self.assertTrue(response["ok"])
            self.assertEqual(response["revision"], rev_a)
            self.assertEqual(
                response["data"]["consistency"]["configured_agents"], 41
            )


# =========================================================================== agents


class AgentsApiTests(unittest.TestCase):
    def tearDown(self) -> None:
        projects_api.clear_default_adapters()

    def test_catalog_mapping_all_29_agents_zero_usage_and_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            catalog = canonical_catalog()

            data = agents_api.build_project_agents(cfg, info.project_id)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)

            self.assertEqual(tuple(data.keys()), agents_api.AGENTS_TOP_FIELDS)
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(
                data["catalog"],
                {
                    "schema_version": catalog["schema_version"],
                    "primary": catalog["primary"],
                    "agent_count": len(catalog["agents"]),
                },
            )
            self.assertEqual(data["agent_count"], 29)
            self.assertEqual(len(data["agents"]), 29)
            ids = [agent["id"] for agent in data["agents"]]
            self.assertEqual(ids, sorted(catalog["agents"].keys()))
            self.assertEqual(ids, sorted(ids))

            by_id = {agent["id"]: agent for agent in data["agents"]}
            for agent_id, expected in catalog["agents"].items():
                agent = by_id[agent_id]
                self.assertEqual(tuple(agent.keys()), agents_api.AGENT_FIELDS)
                self.assertEqual(agent["kind"], expected.get("kind"))
                self.assertEqual(agent["role"], expected.get("role"))
                self.assertEqual(agent["specialty"], expected.get("specialty"))
                self.assertEqual(agent["dimension"], expected.get("dimension"))
                self.assertEqual(
                    agent["allowed_delegates"], expected.get("can_delegate", [])
                )
                self.assertNotIn("can_delegate", agent)
                self.assertEqual(
                    tuple(agent["usage"].keys()), agents_api.USAGE_FIELDS
                )
                self.assertEqual(
                    list(agent["usage"]["verification_levels"].keys()),
                    list(agents_api.VERIFICATION_LEVEL_KEYS),
                )

            orchestrator = by_id["autonomous-orchestrator"]
            self.assertEqual(orchestrator["kind"], "primary")
            self.assertIsNotNone(orchestrator["role"])
            self.assertIsNone(orchestrator["specialty"])
            self.assertIsNone(orchestrator["dimension"])
            self.assertEqual(
                orchestrator["allowed_delegates"],
                catalog["agents"]["autonomous-orchestrator"]["can_delegate"],
            )
            backend = by_id["backend-engineer"]
            self.assertEqual(backend["kind"], "subagent")
            self.assertIsNone(backend["role"])
            self.assertEqual(backend["specialty"], "backend")
            self.assertIsNone(backend["dimension"])
            self.assertEqual(
                backend["allowed_delegates"], ["test-engineer", "database-engineer"]
            )
            plan_reviewer = by_id["plan-architecture-reviewer"]
            self.assertIsNone(plan_reviewer["role"])
            self.assertIsNone(plan_reviewer["specialty"])
            self.assertEqual(plan_reviewer["dimension"], "architecture")

            for zero_id in (
                "idea-discovery",
                "alternative-planner",
                "acceptance-reviewer",
                "autonomous-orchestrator",
            ):
                usage = by_id[zero_id]["usage"]
                for key in (
                    "profile_tasks",
                    "assigned_tasks",
                    "assignment_overrides",
                    "reviews",
                    "planner_roles",
                    "delegation_checks",
                    "runtime_observations",
                ):
                    self.assertEqual(usage[key], [], f"{zero_id}.{key}")
                self.assertEqual(
                    usage["verification_levels"],
                    {key: 0 for key in agents_api.VERIFICATION_LEVEL_KEYS},
                )
                self.assertEqual(usage["activity_count"], 0)

            response = agents_api.build_project_agents_response(cfg, info.project_id)
            self.assertEqual(
                set(response), {"ok", "data", "error", "generated_at", "revision"}
            )
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], snapshot.revision)
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)

            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(fixtures.DEFAULT_TOKEN, info.token, info.token_sha256),
            )
            self.assertNotIn("can_delegate", serialized)
            self.assertIn("allowed_delegates", serialized)

    def test_usage_joins_tasks_overrides_reviews_delegations_observations_activity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            data = agents_api.build_project_agents(cfg, info.project_id)
            by_id = {agent["id"]: agent for agent in data["agents"]}

            classified = freshness.classify_tasks(snapshot, now=lambda: FIXED_NOW)
            tasks = snapshot.tasks
            expected_profile = {
                agent_id: sorted(
                    tid
                    for tid, task in tasks.items()
                    if task.get("agent_profile") == agent_id
                )
                for agent_id in by_id
            }
            expected_assigned = {
                agent_id: sorted(
                    tid for tid, task in tasks.items() if task.get("agent") == agent_id
                )
                for agent_id in by_id
            }
            for agent_id in by_id:
                usage = by_id[agent_id]["usage"]
                self.assertEqual(
                    [t["task_id"] for t in usage["profile_tasks"]],
                    expected_profile[agent_id],
                )
                self.assertEqual(
                    [t["task_id"] for t in usage["assigned_tasks"]],
                    expected_assigned[agent_id],
                )
                for task_usage in usage["profile_tasks"] + usage["assigned_tasks"]:
                    self.assertEqual(
                        tuple(task_usage.keys()), agents_api.TASK_USAGE_FIELDS
                    )
                    self.assertEqual(
                        task_usage["freshness"], classified[task_usage["task_id"]]
                    )
                    task = tasks[task_usage["task_id"]]
                    self.assertEqual(
                        task_usage["assigned_agent"], task.get("agent")
                    )
                    self.assertEqual(
                        task_usage["agent_profile"], task.get("agent_profile")
                    )

            override_tasks = [
                task
                for task in tasks.values()
                if task.get("agent") is not None
                and task.get("agent") != task.get("agent_profile")
            ]
            self.assertTrue(override_tasks)
            override = sorted(
                override_tasks, key=lambda item: str(item.get("id"))
            )[0]
            tid = override["id"]
            profile = override["agent_profile"]
            assigned = override["agent"]
            reason = override["assignment_override"]["reason"]
            profile_usage = by_id[profile]["usage"]
            profile_task = next(
                item for item in profile_usage["profile_tasks"] if item["task_id"] == tid
            )
            self.assertEqual(profile_task["assigned_agent"], assigned)
            self.assertEqual(
                profile_task["assignment_override"],
                {
                    "from": override["assignment_override"]["from"],
                    "to": override["assignment_override"]["to"],
                    "reason": reason,
                },
            )
            self.assertIn(
                {
                    "task_id": tid,
                    "agent_profile": profile,
                    "assigned_agent": assigned,
                    "reason": reason,
                },
                profile_usage["assignment_overrides"],
            )
            assigned_task = next(
                item
                for item in by_id[assigned]["usage"]["assigned_tasks"]
                if item["task_id"] == tid
            )
            self.assertEqual(assigned_task["agent_profile"], profile)
            self.assertIn(
                {
                    "task_id": tid,
                    "agent_profile": profile,
                    "assigned_agent": assigned,
                    "reason": reason,
                },
                by_id[assigned]["usage"]["assignment_overrides"],
            )
            for agent_id, usage in ((profile, profile_usage), (assigned, by_id[assigned]["usage"])):
                override_items = usage["assignment_overrides"]
                self.assertEqual(
                    [item["task_id"] for item in override_items],
                    sorted(item["task_id"] for item in override_items),
                )
                for item in override_items:
                    self.assertEqual(
                        tuple(item.keys()), agents_api.ASSIGNMENT_OVERRIDE_FIELDS
                    )

            # Reviews usage mirrors canonical reviews sorted by (created_at, id).
            for agent_id, agent in by_id.items():
                expected_reviews = []
                for review in snapshot.reviews:
                    if review.get("reviewer") != agent_id:
                        continue
                    expected_reviews.append(
                        {
                            "review_id": review.get("id"),
                            "phase": review.get("phase"),
                            "wave": review.get("wave"),
                            "dimension": review.get("dimension"),
                            "verdict": review.get("verdict"),
                            "plan_version": review.get("plan_version"),
                            "round": review.get("round"),
                            "wave_generation": review.get("wave_generation"),
                        }
                    )
                expected_reviews.sort(
                    key=lambda item: (
                        str(
                            next(
                                review.get("created_at")
                                for review in snapshot.reviews
                                if review.get("id") == item["review_id"]
                            )
                            or ""
                        ),
                        str(item["review_id"] or ""),
                    )
                )
                self.assertEqual(
                    agent["usage"]["reviews"], expected_reviews
                )
                for item in agent["usage"]["reviews"]:
                    self.assertEqual(
                        tuple(item.keys()), agents_api.REVIEW_USAGE_FIELDS
                    )
            self.assertTrue(by_id["plan-architecture-reviewer"]["usage"]["reviews"])
            self.assertEqual(by_id["acceptance-reviewer"]["usage"]["reviews"], [])

            # Planner roles: current plan planner only.
            self.assertEqual(
                by_id["implementation-planner"]["usage"]["planner_roles"],
                [{"role": "planner", "plan_version": 1}],
            )
            for agent_id, agent in by_id.items():
                if agent_id != "implementation-planner":
                    self.assertEqual(agent["usage"]["planner_roles"], [])

            # Delegation checks, verification levels, observations and activity counts.
            expected_checks = delegations_api.project_delegation_checks(snapshot, root)
            for agent_id, agent in by_id.items():
                usage = agent["usage"]
                self.assertEqual(
                    usage["delegation_checks"],
                    [check for check in expected_checks if check["agent"] == agent_id],
                )
                expected_levels = {
                    key: 0 for key in agents_api.VERIFICATION_LEVEL_KEYS
                }
                for check in snapshot.delegation_checks:
                    if check.get("agent") != agent_id:
                        continue
                    level = check.get("verification_level")
                    if level in expected_levels:
                        expected_levels[level] += 1
                self.assertEqual(usage["verification_levels"], expected_levels)

                expected_observations = []
                for observation in snapshot.observations:
                    if observation.get("agent") != agent_id:
                        continue
                    expected_observations.append(
                        {
                            "id": observation.get("id"),
                            "kind": observation.get("kind"),
                            "matched": observation.get("matched"),
                            "lock_version": observation.get("lock_version"),
                            "task_id": observation.get("task_id"),
                            "observed_at": observation.get("observed_at"),
                        }
                    )
                expected_observations.sort(
                    key=lambda item: (
                        str(item.get("observed_at") or ""),
                        str(item.get("id") or ""),
                    )
                )
                self.assertEqual(
                    usage["runtime_observations"], expected_observations
                )
                self.assertEqual(
                    [item["id"] for item in usage["runtime_observations"]],
                    sorted(
                        (item["id"] for item in usage["runtime_observations"]),
                        key=lambda _id: next(
                            str(item.get("observed_at") or "")
                            for item in usage["runtime_observations"]
                            if item["id"] == _id
                        ),
                    ),
                )
                for item in usage["runtime_observations"]:
                    self.assertEqual(
                        tuple(item.keys()),
                        agents_api.RUNTIME_OBSERVATION_FIELDS,
                    )

                expected_activity = 0
                for event in snapshot.history:
                    details = event.get("details") if isinstance(event.get("details"), dict) else {}
                    if (
                        details.get("agent") == agent_id
                        or details.get("reviewer") == agent_id
                    ):
                        expected_activity += 1
                self.assertEqual(usage["activity_count"], expected_activity)

            self.assertTrue(
                any(agent["usage"]["delegation_checks"] for agent in data["agents"])
            )
            self.assertTrue(
                any(agent["usage"]["runtime_observations"] for agent in data["agents"])
            )
            self.assertTrue(
                any(agent["usage"]["activity_count"] > 0 for agent in data["agents"])
            )

    def test_planner_roles_recovery_alternatives_and_canary_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            state = read_json(info.state_path)
            dirty = (
                f"dirty {CANARY_SES} session_id={CANARY_PLAIN} "
                f".opencode/plugins/.runtime-token plugin_token_sha256={CANARY_TOKEN_HASH} "
                f"{root}/.autonomous/projects/{info.project_id}/state.json "
                "Traceback (most recent call last): ValueError"
            )
            state["recovery"]["alternatives"] = [
                {
                    "id": "ALT-01",
                    "planner": "implementation-planner",
                    "strategy": dirty,
                    "summary": "Alternate fixture strategy.",
                    "file": ".autonomous/planning/alternative-ALT-01.json",
                    "sha256": "a" * 64,
                },
                {
                    "id": "ALT-02",
                    "planner": "alternative-planner",
                    "strategy": "benchmark alternate strategy",
                    "summary": "Alternate fixture strategy.",
                    "file": ".autonomous/planning/alternative-ALT-02.json",
                    "sha256": "b" * 64,
                },
            ]
            override_task = next(
                task
                for task in state["tasks"].values()
                if task.get("assignment_override")
            )
            override_task["title"] = f"Title {dirty}"
            override_task["assignment_override"]["reason"] = f"Override {dirty}"
            set_state(root, info.project_id, state)

            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            data = agents_api.build_project_agents(cfg, info.project_id)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)
            by_id = {agent["id"]: agent for agent in data["agents"]}

            impl_roles = by_id["implementation-planner"]["usage"]["planner_roles"]
            self.assertEqual(
                [entry["role"] for entry in impl_roles],
                ["alternative_planner", "planner"],
            )
            self.assertEqual(
                tuple(impl_roles[0].keys()), agents_api.ALTERNATIVE_ROLE_FIELDS
            )
            self.assertEqual(impl_roles[0]["alternative_id"], "ALT-01")
            self.assertIn("<token-path>", impl_roles[0]["strategy"])
            self.assertIn("<path>", impl_roles[0]["strategy"])
            self.assertIn("ses_<redacted>", impl_roles[0]["strategy"])
            self.assertIn("<redacted-session>", impl_roles[0]["strategy"])
            self.assertEqual(impl_roles[1], {"role": "planner", "plan_version": 1})
            alt_roles = by_id["alternative-planner"]["usage"]["planner_roles"]
            self.assertEqual(
                alt_roles,
                [
                    {
                        "role": "alternative_planner",
                        "alternative_id": "ALT-02",
                        "strategy": "benchmark alternate strategy",
                    }
                ],
            )

            profile = override_task["agent_profile"]
            task_usage = next(
                item
                for item in by_id[profile]["usage"]["profile_tasks"]
                if item["task_id"] == override_task["id"]
            )
            self.assertIn("<token-path>", task_usage["title"])
            self.assertIn("<path>", task_usage["title"])
            self.assertIn("ses_<redacted>", task_usage["title"])
            self.assertIn("<redacted-session>", task_usage["title"])
            self.assertIn("<token-path>", task_usage["assignment_override"]["reason"])
            self.assertIn("<path>", task_usage["assignment_override"]["reason"])

            response = agents_api.build_project_agents_response(cfg, info.project_id)
            self.assertEqual(response["revision"], snapshot.revision)
            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(CANARY_SES, CANARY_PLAIN, CANARY_TOKEN_HASH),
            )
            self.assertIn("<token-path>", serialized)
            self.assertIn("<path>", serialized)
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)

    def test_missing_corrupt_and_malformed_catalog_return_structured_degraded(self) -> None:
        for variant in ("missing-catalog", "corrupt-catalog"):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                cfg = make_config(root)
                snapshot = store.load_snapshot(cfg, info.project_id)
                before = fingerprint_tree(root)
                with self.assertRaises(DashboardError) as caught:
                    agents_api.build_project_agents(cfg, info.project_id)
                after = fingerprint_tree(root)
                exc = caught.exception
                self.assertEqual(exc.code, "degraded")
                self.assertEqual(exc.status, 503)
                self.assertEqual(exc.revision, snapshot.revision)
                self.assertNotIn(str(root), exc.message)
                self.assertNotIn("Traceback", exc.message)
                self.assertEqual(before, after)
                envelope = exc.to_envelope(data_root=root, clock=lambda: FIXED_NOW)
                self.assertFalse(envelope["ok"])
                self.assertIsNone(envelope["data"])
                self.assertEqual(envelope["error"]["code"], "degraded")
                self.assertNotIn(str(root), json.dumps(envelope))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            catalog_path = root / "orchestration" / "agent-catalog.json"
            for relpath in ("MISSING", "INVALID"):
                with self.subTest(catalog_case=relpath), self.assertRaises(DashboardError) as caught:
                    if relpath == "MISSING":
                        catalog_path.write_text("not json\n", encoding="utf-8")
                    else:
                        catalog_path.write_text(
                            json.dumps({"schema_version": "1.0", "primary": "x", "agents": {}}),
                            encoding="utf-8",
                        )
                    agents_api.build_project_agents(
                        make_config(root), info.project_id
                    )
                self.assertEqual(caught.exception.code, "degraded")
                self.assertEqual(caught.exception.status, 503)


# =========================================================================== delegations


class DelegationsApiTests(unittest.TestCase):
    def tearDown(self) -> None:
        projects_api.clear_default_adapters()

    def test_healthy_flat_chronology_labels_tree_note_and_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            data = delegations_api.build_project_delegations(cfg, info.project_id)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)

            self.assertEqual(tuple(data.keys()), delegations_api.DELEGATIONS_TOP_FIELDS)
            self.assertEqual(data["project_id"], info.project_id)
            self.assertEqual(data["note"], delegations_api.DELEGATION_NOTE)
            self.assertEqual(
                data["authoritative_source"],
                delegations_api.DELEGATION_AUTHORITATIVE_SOURCE,
            )
            self.assertEqual(data["count"], len(snapshot.delegation_checks))
            self.assertEqual(len(data["delegations"]), data["count"])
            delegations = data["delegations"]
            self.assertEqual(
                [(item["at"], item["id"]) for item in delegations],
                sorted((item["at"], item["id"]) for item in delegations),
            )
            raw_by_id = {
                check["id"]: check for check in snapshot.delegation_checks
            }
            all_ids = []
            for item in delegations:
                self.assertEqual(tuple(item.keys()), delegations_api.DELEGATION_FIELDS)
                raw = raw_by_id[item["id"]]
                all_ids.append(item["id"])
                self.assertEqual(item["at"], raw["at"])
                self.assertEqual(item["stage"], raw["stage"])
                self.assertEqual(item["agent"], raw["agent"])
                self.assertEqual(item["task_id"], raw["task_id"])
                self.assertIsNone(item["review_id"])
                self.assertEqual(item["delegation_depth"], raw["delegation_depth"])
                self.assertEqual(item["parent_session"], "ses_<redacted>")
                self.assertEqual(item["child_session"], "ses_<redacted>")
                self.assertEqual(item["parent_model_id"], raw["parent_model_id"])
                self.assertEqual(
                    item["configured_model_id"], raw["configured_model_id"]
                )
                self.assertEqual(item["resolved_model_id"], raw["resolved_model_id"])
                self.assertEqual(item["runtime_model_id"], raw["runtime_model_id"])
                self.assertEqual(item["verification_level"], raw["verification_level"])
                self.assertEqual(item["result"], raw["result"])
                self.assertEqual(item["source"], raw["source"])
                self.assertEqual(item["lock_version"], raw["lock_version"])
                self.assertIsNone(item["verified_at"])

            # All fixture sessions are ses_* and collapse to one redacted label;
            # self-referential edges are broken, retaining one evidence node.
            tree = data["tree"]
            self.assertEqual(len(tree), 1)
            node = tree[0]
            self.assertEqual(tuple(node.keys()), delegations_api.TREE_NODE_FIELDS)
            self.assertEqual(node["session"], "ses_<redacted>")
            self.assertEqual(node["delegation_depth"], 1)
            self.assertEqual(node["children"], [])
            self.assertEqual(node["check_ids"], sorted(all_ids))
            self.assertIsNotNone(node["first_seen_at"])

            response = delegations_api.build_project_delegations_response(
                cfg, info.project_id
            )
            self.assertEqual(
                set(response), {"ok", "data", "error", "generated_at", "revision"}
            )
            self.assertTrue(response["ok"])
            self.assertIsNone(response["error"])
            self.assertEqual(response["revision"], snapshot.revision)
            self.assertEqual(response["generated_at"], "2026-12-30T12:05:00+00:00")
            self.assertEqual(response["data"], data)
            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(fixtures.DEFAULT_TOKEN, info.token, info.token_sha256),
            )
            self.assertIn("ses_<redacted>", serialized)

    def test_review_id_derivation_non_ses_labels_tree_cycles_and_ordering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            state = read_json(info.state_path)
            review_session = state["reviews"][0]["session_id"]
            review_id = state["reviews"][0]["id"]
            model_id = fixtures.MODEL_ID
            base_check = {
                "lock_version": 1,
                "stage": "pre-delegation",
                "agent": "backend-engineer",
                "delegation_depth": 1,
                "parent_model_id": model_id,
                "configured_model_id": model_id,
                "resolved_model_id": model_id,
                "runtime_model_id": None,
                "verification_level": "VERIFIED",
                "result": "MATCH",
                "source": "opencode-session-api",
                "verified_at": None,
            }
            checks = [
                {
                    **base_check,
                    "id": "MD-001",
                    "at": ts(300),
                    "task_id": "T-001",
                    "parent_session_id": "plain-parent-session",
                    "child_session_id": "ses_target_child",
                },
                {
                    **base_check,
                    "id": "MD-002",
                    "at": ts(301),
                    "task_id": "T-002",
                    "delegation_depth": 2,
                    "parent_session_id": "ses_cycle_parent",
                    "child_session_id": "plain-parent-session",
                },
                {
                    **base_check,
                    "id": "MD-003",
                    "at": ts(302),
                    "task_id": None,
                    "parent_session_id": "ses_review_parent",
                    "child_session_id": review_session,
                },
                {
                    **base_check,
                    "id": "MD-004",
                    "at": ts(303),
                    "task_id": "T-003",
                    "delegation_depth": 3,
                    "parent_session_id": "plain-parent-session",
                    "child_session_id": "plain-child-session",
                },
            ]
            state["project"]["model_lock"]["delegation_checks"] = checks
            set_state(root, info.project_id, state)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)

            data = delegations_api.build_project_delegations(cfg, info.project_id)
            self.assertEqual(data["count"], 4)
            self.assertEqual(
                [item["id"] for item in data["delegations"]],
                ["MD-001", "MD-002", "MD-003", "MD-004"],
            )
            by_id = {item["id"]: item for item in data["delegations"]}
            self.assertEqual(by_id["MD-001"]["parent_session"], "<redacted-session>")
            self.assertEqual(by_id["MD-001"]["child_session"], "ses_<redacted>")
            self.assertEqual(by_id["MD-002"]["parent_session"], "ses_<redacted>")
            self.assertEqual(by_id["MD-002"]["child_session"], "<redacted-session>")
            self.assertEqual(by_id["MD-003"]["parent_session"], "ses_<redacted>")
            self.assertEqual(by_id["MD-003"]["child_session"], "ses_<redacted>")
            self.assertEqual(by_id["MD-003"]["review_id"], review_id)
            self.assertEqual(by_id["MD-004"]["parent_session"], "<redacted-session>")
            self.assertEqual(by_id["MD-004"]["child_session"], "<redacted-session>")
            self.assertIsNone(by_id["MD-004"]["review_id"])
            self.assertIsNone(by_id["MD-001"]["review_id"])
            self.assertIsNone(by_id["MD-002"]["review_id"])

            tree = data["tree"]
            self.assertEqual(len(tree), 1)
            root_node = tree[0]
            self.assertEqual(root_node["session"], "<redacted-session>")
            self.assertEqual(root_node["delegation_depth"], 1)
            self.assertEqual(root_node["first_seen_at"], ts(300))
            self.assertEqual(
                root_node["check_ids"], ["MD-001", "MD-002", "MD-004"]
            )
            self.assertEqual(len(root_node["children"]), 1)
            child_node = root_node["children"][0]
            self.assertEqual(child_node["session"], "ses_<redacted>")
            self.assertEqual(child_node["delegation_depth"], 1)
            self.assertEqual(child_node["first_seen_at"], ts(300))
            self.assertEqual(child_node["children"], [])
            self.assertEqual(
                child_node["check_ids"], ["MD-001", "MD-002", "MD-003"]
            )
            self.assertEqual(
                tuple(root_node.keys()), delegations_api.TREE_NODE_FIELDS
            )
            self.assertEqual(
                tuple(child_node.keys()), delegations_api.TREE_NODE_FIELDS
            )

            response = delegations_api.build_project_delegations_response(
                cfg, info.project_id
            )
            self.assertEqual(response["revision"], snapshot.revision)
            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(
                    "plain-parent-session",
                    "plain-child-session",
                    "ses_target_child",
                    "ses_cycle_parent",
                    "ses_review_parent",
                    review_session,
                ),
            )
            self.assertIn("<redacted-session>", serialized)
            self.assertIn("ses_<redacted>", serialized)

    def test_empty_delegations_and_missing_lock_return_empty_ok(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-delegations")
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            data = delegations_api.build_project_delegations(cfg, info.project_id)
            self.assertEqual(data["delegations"], [])
            self.assertEqual(data["tree"], [])
            self.assertEqual(data["count"], 0)
            self.assertEqual(data["note"], delegations_api.DELEGATION_NOTE)
            self.assertEqual(
                data["authoritative_source"],
                delegations_api.DELEGATION_AUTHORITATIVE_SOURCE,
            )
            response = delegations_api.build_project_delegations_response(
                cfg, info.project_id
            )
            self.assertTrue(response["ok"])
            self.assertEqual(response["revision"], snapshot.revision)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            state = read_json(info.state_path)
            state["project"]["model_lock"] = None
            state["delegation_checks"] = [
                {
                    "id": "MD-IGNORED",
                    "at": ts(1),
                    "task_id": None,
                    "agent": "backend-engineer",
                    "parent_session_id": "ses_parent",
                    "child_session_id": "plain-child",
                }
            ]
            set_state(root, info.project_id, state)
            cfg = make_config(root)
            snapshot = store.load_snapshot(cfg, info.project_id)
            before = fingerprint_tree(root)
            data = delegations_api.build_project_delegations(cfg, info.project_id)
            after = fingerprint_tree(root)
            self.assertEqual(before, after)
            self.assertEqual(data["delegations"], [])
            self.assertEqual(data["tree"], [])
            self.assertEqual(data["count"], 0)
            self.assertEqual(
                data["note"], delegations_api.DELEGATION_NOTE
            )
            response = delegations_api.build_project_delegations_response(
                cfg, info.project_id
            )
            self.assertEqual(response["revision"], snapshot.revision)

    def test_delegations_canary_redaction_and_no_secret_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            cfg = make_config(root)
            before = fingerprint_tree(root)
            data = delegations_api.build_project_delegations(cfg, info.project_id)
            response = delegations_api.build_project_delegations_response(
                cfg, info.project_id
            )
            after = fingerprint_tree(root)
            self.assertEqual(before, after)
            self.assertGreater(data["count"], 0)
            serialized = assert_no_forbidden(
                self,
                response,
                root=root,
                extra=(
                    fixtures.CANARY_TOKEN,
                    info.token_sha256,
                    fixtures.CANARY_SES_SESSION,
                    fixtures.CANARY_NON_SES_SESSION,
                    fixtures.CANARY_NON_SES_SOURCE,
                ),
            )
            self.assertIn("ses_<redacted>", serialized)
            self.assertIn("<redacted-session>", serialized)
            for item in data["delegations"]:
                self.assertIn(
                    item["parent_session"],
                    ("ses_<redacted>", "<redacted-session>", None, ""),
                )
                self.assertIn(
                    item["child_session"],
                    ("ses_<redacted>", "<redacted-session>", None, ""),
                )


# =========================================================================== errors / static


class ErrorsAndStaticTests(unittest.TestCase):
    def tearDown(self) -> None:
        projects_api.clear_default_adapters()

    def test_unknown_invalid_secret_and_corrupt_project_errors_all_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_healthy_root(root)
            cfg = make_config(root)
            runner = StubRunner(orchctl_adapter.SpawnOutcome(exit_code=2))
            adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)

            calls = {
                "model_lock": lambda pid: model_lock_api.build_project_model_lock(
                    cfg, pid, adapter=adapter
                ),
                "agents": lambda pid: agents_api.build_project_agents(cfg, pid),
                "delegations": lambda pid: delegations_api.build_project_delegations(
                    cfg, pid
                ),
            }
            for name, call in calls.items():
                for project_id in ("missing-project", "../escape", "a/b", "link"):
                    with self.subTest(api=name, project_id=project_id):
                        with self.assertRaises(DashboardError) as caught:
                            call(project_id)
                        self.assertEqual(caught.exception.code, "project_not_found")
                        self.assertEqual(caught.exception.status, 404)
                        self.assertNotIn(str(root), caught.exception.message)
                for project_id in ("secrets.yaml", ".env"):
                    with self.subTest(api=name, secret=project_id):
                        with self.assertRaises(DashboardError) as caught:
                            call(project_id)
                        self.assertEqual(caught.exception.code, "secret_path_rejected")
                        self.assertEqual(caught.exception.status, 400)
                for project_id in ("bad id", "a" * 129, "-bad"):
                    with self.subTest(api=name, invalid=project_id):
                        with self.assertRaises(DashboardError) as caught:
                            call(project_id)
                        self.assertEqual(caught.exception.code, "invalid_project_id")
                        self.assertEqual(caught.exception.status, 400)
            self.assertEqual(adapter.spawn_count, 0)
            self.assertEqual(runner.calls, [])

        for variant, expected_code in (
            ("corrupt-state", "corrupt_state"),
            ("corrupt-config", "corrupt_config"),
            ("missing-state-fields", "corrupt_state"),
        ):
            with self.subTest(variant=variant), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                info = fixtures.build_variant_root(root, variant)
                cfg = make_config(root)
                runner = StubRunner(orchctl_adapter.SpawnOutcome(exit_code=2))
                adapter = orchctl_adapter.OrchctlAdapter(cfg, runner=runner)
                before = fingerprint_tree(root)
                for call in (
                    lambda: model_lock_api.build_project_model_lock(
                        cfg, info.project_id, adapter=adapter
                    ),
                    lambda: agents_api.build_project_agents(cfg, info.project_id),
                    lambda: delegations_api.build_project_delegations(
                        cfg, info.project_id
                    ),
                ):
                    with self.assertRaises(DashboardError) as caught:
                        call()
                    self.assertEqual(caught.exception.code, expected_code)
                    self.assertEqual(caught.exception.status, 503)
                    self.assertNotIn(str(root), caught.exception.message)
                after = fingerprint_tree(root)
                self.assertEqual(before, after)
                self.assertEqual(adapter.spawn_count, 0)
                self.assertEqual(runner.calls, [])

    def test_static_no_secret_io_and_no_duplicated_consistency_logic(self) -> None:
        module_paths = {
            "model_lock": Path(model_lock_api.__file__),
            "agents": Path(agents_api.__file__),
            "delegations": Path(delegations_api.__file__),
        }
        forbidden_calls = {
            "open",
            "eval",
            "exec",
            "compile",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "unlink",
            "mkdir",
            "stat",
            "lstat",
            "access",
            "system",
            "popen",
        }
        forbidden_literals = (
            ".runtime-token",
            "plugin_token_sha256",
            "OPENCODE_SESSION_ID",
            "ORCHESTRATION_PLUGIN_TOKEN",
            "subprocess",
            "os.environ",
        )
        for name, path in module_paths.items():
            with self.subTest(module=name):
                source = path.read_text(encoding="utf-8")
                tree = ast.parse(source, filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        if isinstance(node.func, ast.Name):
                            self.assertNotIn(node.func.id, forbidden_calls)
                        elif isinstance(node.func, ast.Attribute):
                            self.assertNotIn(node.func.attr, forbidden_calls)
                for literal in forbidden_literals:
                    self.assertNotIn(literal, source)

        model_source = module_paths["model_lock"].read_text(encoding="utf-8")
        self.assertIn(".model_consistency", model_source)
        self.assertIn(".status(", model_source)
        self.assertIn("project_delegation_checks", model_source)
        for duplicated_field in (
            "configured_agents",
            "consistent_agents",
            "runtime_coverage",
            "runtime_status",
            "verified_delegations",
            "configuration_verified_delegations",
            "runtime_verified_tasks",
            "tasks_with_sessions",
            "reviews_with_sessions",
            "tasks_without_sessions",
            "historical_violations",
            "historical_mismatch_observations",
            "runtime_evidence_source",
            "latest_mismatch",
            "verification_levels",
            "mismatches",
        ):
            self.assertNotIn(duplicated_field, model_source)

        agents_source = module_paths["agents"].read_text(encoding="utf-8")
        self.assertIn("can_delegate", agents_source)
        self.assertIn("allowed_delegates", agents_source)

        delegations_source = module_paths["delegations"].read_text(encoding="utf-8")
        self.assertIn("delegation_checks", delegations_source)


if __name__ == "__main__":
    unittest.main()
