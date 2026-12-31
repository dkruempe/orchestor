"""Phase 2 health-cache, fingerprint, transient-error and concurrency tests (T-021).

Exercises the ``/api/projects/{projectId}/health`` read model with its injected
read-only ``OrchctlAdapter`` against isolated temporary roots:

* Cold/warm cache behavior, short TTL expiry and required engine metadata
  (``cached_at``/``fingerprint``/``revision``/``refreshing``/limits).
* Metadata-only validation-input fingerprint invalidation for project config,
  root config, catalog, agent definitions, model-lock plugin and
  ``opencode.json`` without any ``state.json`` revision change.
* Transient STATE.md-sync validation errors (real copied ``orchctl``),
  degraded status output and engine timeouts are never TTL-cached or
  debounce-reused, and converge after repair/render without extra state
  mutation.
* Concurrent multi-project cold misses obey the process-global engine
  semaphore of 2 with structured 503 saturation, and a spy around the real
  subprocess runner proves every spawned process is reaped.
* Per-project debounce is keyed per project/input and does not suppress a
  changed state revision or another project.

No real repository state is read beyond fixture copies; every mutation happens
inside a temporary root.
"""
from __future__ import annotations

import atexit
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# stop this process from writing bytecode for the remaining dashboard imports
# and remove only caches created for dashboard modules loaded in this process.
sys.dont_write_bytecode = True


def _process_start_ns() -> int:
    try:
        proc_stat = Path("/proc/self/stat").read_text(encoding="ascii")
        fields_after_comm = proc_stat.rsplit(")", 1)[1].split()
        start_ticks = int(fields_after_comm[19])
        clk_tck = os.sysconf("SC_CLK_TCK")
        btime = None
        for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
            if line.startswith("btime "):
                btime = int(line.split()[1])
                break
        if btime is not None and clk_tck > 0:
            return int((btime + start_ticks / clk_tck) * 1_000_000_000)
    except (OSError, ValueError, IndexError):
        pass
    try:
        return os.stat("/proc/self").st_ctime_ns
    except OSError:
        return 0


_PROCESS_START_NS = _process_start_ns()
_DASHBOARD_PACKAGE_DIR = Path(__file__).resolve().parents[1]


def _remove_generated_bytecode() -> None:
    """Remove only bytecode caches for dashboard modules loaded by this process."""
    cache_dirs: set[Path] = set()
    for module in list(sys.modules.values()):
        module_file = getattr(module, "__file__", None)
        if not isinstance(module_file, str) or not module_file:
            continue
        source = Path(module_file)
        try:
            resolved = source.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(_DASHBOARD_PACKAGE_DIR):
            continue
        if resolved.suffix == ".pyc":
            candidates = [resolved]
        elif resolved.suffix == ".py":
            try:
                candidates = [Path(importlib.util.cache_from_source(str(resolved)))]
            except (NotImplementedError, ValueError):
                continue
        else:
            continue
        for candidate in candidates:
            try:
                if candidate.is_symlink() or not candidate.is_file():
                    continue
                if candidate.stat().st_mtime_ns < _PROCESS_START_NS:
                    continue
                candidate.unlink()
            except OSError:
                continue
            cache_dirs.add(candidate.parent)
    for cache_dir in sorted(cache_dirs, key=lambda path: len(path.parts), reverse=True):
        try:
            if (
                cache_dir.name != "__pycache__"
                or cache_dir.is_symlink()
                or not cache_dir.is_dir()
            ):
                continue
            os.rmdir(cache_dir)
        except OSError:
            pass


atexit.register(_remove_generated_bytecode)

from dashboard import health_api, orchctl_adapter, store  # noqa: E402
from dashboard.config import DashboardConfig  # noqa: E402
from dashboard.errors import DashboardError  # noqa: E402
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
REVISION_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ISO_UTC_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")


class MutableClock:
    def __init__(self, start: datetime = FIXED_NOW) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


def model_lock_payload() -> dict[str, Any]:
    return {
        "model_id": fixtures.MODEL_ID,
        "version": 1,
        "runtime_enforcement": "local_plugin",
        "migrations": 0,
    }


def consistency_payload(
    overall: str = "CONFIGURATION_VERIFIED",
    passed: bool = True,
    mismatches: int = 0,
) -> dict[str, Any]:
    return {
        "overall": overall,
        "pass": passed,
        "configured_agents": 29,
        "consistent_agents": 29,
        "delegation_checks": 0,
        "verified_delegations": 0,
        "runtime_observations": 0,
        "runtime_coverage": "UNAVAILABLE",
        "mismatches": mismatches,
        "runtime_status": "UNAVAILABLE",
        "latest_mismatch": None,
        "verification_levels": {},
        "limitations": [],
    }


def validate_payload(project_id: str, **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "project_id": project_id,
        "stage": "EXECUTING",
        "errors": [],
        "warnings": [],
        "counts": {"errors": 0, "warnings": 0},
        "model_lock": model_lock_payload(),
        "model_consistency": consistency_payload(),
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
        "model_lock": model_lock_payload(),
        "model_consistency": consistency_payload(),
        "model_remediation": {},
        "in_progress": [],
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-001."],
        "resume_from": "latest verified checkpoint",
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
        "updated_at": "2026-12-30T12:00:00+00:00",
        "tasks": {"T-001": "IN_PROGRESS"},
        "waves": {"W4": "IN_PROGRESS"},
        "model_lock": model_lock_payload(),
        "model_consistency": consistency_payload(),
        "next_actions": ["Monitor in-progress tasks and verify deliverables: T-001."],
    }
    payload.update(overrides)
    return payload


def outcome_for_payload(
    payload: dict[str, Any], exit_code: int = 0
) -> orchctl_adapter.SpawnOutcome:
    return orchctl_adapter.SpawnOutcome(
        exit_code=exit_code,
        stdout=json.dumps(payload).encode("utf-8"),
        stderr=b"",
    )


class StubRunner:
    """Spy runner recording every invocation for spawn-count assertions."""

    def __init__(self, handler: Any) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []
        self._lock = threading.Lock()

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
        with self._lock:
            self.calls.append(call)
        return self.handler(call)


def healthy_handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
    argv = call["argv"]
    pid = argv[argv.index("--project") + 1]
    subcommand = argv[-1]
    if subcommand == "validate":
        return outcome_for_payload(validate_payload(pid))
    if subcommand == "recover":
        return outcome_for_payload(recover_payload(pid))
    return outcome_for_payload(status_payload(pid))


def make_config(root: Path, clock: Any) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock,
        port=0,
    )


def make_adapter(
    config: DashboardConfig,
    *,
    runner: Any = None,
    clock: Any = None,
    **kwargs: Any,
) -> orchctl_adapter.OrchctlAdapter:
    return orchctl_adapter.OrchctlAdapter(
        config,
        runner=runner,
        clock=clock or config.clock,
        **kwargs,
    )


def state_revision(state_path: Path) -> str:
    return store.compute_revision(state_path.read_bytes())


class HealthCacheBase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="dash-health-cache-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def build_healthy(self, project_id: str = fixtures.DEFAULT_PROJECT_ID, **kwargs: Any) -> fixtures.FixtureInfo:
        return fixtures.build_healthy_root(self.root, project_id, **kwargs)


class HealthCacheMetadataTests(HealthCacheBase):
    def test_cold_warm_ttl_expiry_and_engine_metadata(self) -> None:
        info = self.build_healthy()
        clock = MutableClock()
        config = make_config(self.root, clock)
        runner = StubRunner(healthy_handler)
        adapter = make_adapter(config, runner=runner, clock=clock)
        pid = info.project_id
        canonical_revision = store.load_snapshot(config, pid).revision
        self.assertRegex(canonical_revision, REVISION_RE)

        first = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertIs(first["ok"], True)
        self.assertIsNone(first["error"])
        self.assertEqual(first["revision"], canonical_revision)
        data = first["data"]
        self.assertEqual(data["project_id"], pid)
        self.assertEqual(data["status"], "OK")
        self.assertIs(data["degraded"], False)
        self.assertIs(data["validation"]["ok"], True)

        engine = data["engine"]
        self.assertEqual(set(engine.keys()), set(health_api.ENGINE_FIELDS))
        self.assertRegex(engine["cached_at"], ISO_UTC_RE)
        self.assertRegex(engine["fingerprint"], FINGERPRINT_RE)
        self.assertEqual(
            engine["fingerprint"],
            orchctl_adapter.compute_input_fingerprint(self.root, pid),
        )
        self.assertEqual(engine["revision"], canonical_revision)
        self.assertIs(engine["refreshing"], False)
        self.assertEqual(engine["cache_status"], "miss")
        self.assertEqual(engine["cache_ttl_seconds"], 10.0)
        self.assertEqual(engine["debounce_seconds"], 5.0)
        self.assertEqual(engine["combined_deadline_seconds"], 3.0)
        self.assertEqual(engine["semaphore_max"], 2)
        self.assertEqual(adapter.spawn_count, 3)
        self.assertEqual(len(runner.calls), 3)
        first_cached_at = engine["cached_at"]
        first_fingerprint = engine["fingerprint"]

        # Warm cache hit inside the TTL: no subprocess spawn, same metadata.
        warm = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(warm["revision"], canonical_revision)
        warm_engine = warm["data"]["engine"]
        self.assertEqual(warm_engine["cache_status"], "hit")
        self.assertEqual(warm_engine["cached_at"], first_cached_at)
        self.assertEqual(warm_engine["fingerprint"], first_fingerprint)
        self.assertEqual(warm_engine["revision"], canonical_revision)
        self.assertEqual(adapter.spawn_count, 3)
        self.assertEqual(len(runner.calls), 3)

        # Still warm at 9.5s; expired just past the 10s TTL.
        clock.advance(9.5)
        still_warm = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(still_warm["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(adapter.spawn_count, 3)

        clock.advance(0.6)
        expired = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(expired["revision"], canonical_revision)
        expired_engine = expired["data"]["engine"]
        self.assertEqual(expired_engine["cache_status"], "miss")
        self.assertEqual(expired_engine["revision"], canonical_revision)
        self.assertEqual(expired_engine["fingerprint"], first_fingerprint)
        self.assertNotEqual(expired_engine["cached_at"], first_cached_at)
        self.assertEqual(adapter.spawn_count, 6)
        self.assertEqual(len(runner.calls), 6)

    def test_fingerprint_invalidation_on_metadata_changes_without_state_revision_change(self) -> None:
        info = self.build_healthy()
        assert info.state_path is not None
        assert info.config_path is not None
        clock = MutableClock()
        config = make_config(self.root, clock)
        runner = StubRunner(healthy_handler)
        adapter = make_adapter(config, runner=runner, clock=clock)
        pid = info.project_id
        initial = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(initial["data"]["status"], "OK")
        self.assertEqual(adapter.spawn_count, 3)
        revision = initial["revision"]
        state_bytes = info.state_path.read_bytes()
        previous_fingerprint = initial["data"]["engine"]["fingerprint"]
        previous_cached_at = initial["data"]["engine"]["cached_at"]

        inputs: list[tuple[str, Path]] = [
            ("project-config", info.config_path),
            ("root-config", self.root / "orchestration" / "config.json"),
            ("catalog", self.root / "orchestration" / "agent-catalog.json"),
            ("agent-definition", self.root / ".opencode" / "agents" / "backend-engineer.md"),
            ("plugin", self.root / ".opencode" / "plugins" / "model-lock.ts"),
            ("opencode-json", self.root / "opencode.json"),
        ]
        expected_spawns = 3
        for label, path in inputs:
            with self.subTest(input=label):
                self.assertTrue(path.is_file(), label)
                metadata = os.lstat(path)
                os.utime(
                    path,
                    ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000_000),
                )
                new_fingerprint = orchctl_adapter.compute_input_fingerprint(
                    self.root, pid
                )
                self.assertNotEqual(new_fingerprint, previous_fingerprint)
                self.assertEqual(info.state_path.read_bytes(), state_bytes)
                self.assertEqual(state_revision(info.state_path), revision)

                clock.advance(1.0)
                response = health_api.build_project_health_response(
                    config, pid, adapter=adapter, clock=clock
                )
                expected_spawns += 3
                self.assertEqual(response["revision"], revision)
                self.assertEqual(response["data"]["status"], "OK")
                engine = response["data"]["engine"]
                self.assertEqual(adapter.spawn_count, expected_spawns)
                self.assertEqual(len(runner.calls), expected_spawns)
                self.assertEqual(engine["cache_status"], "miss")
                self.assertEqual(engine["revision"], revision)
                self.assertEqual(engine["fingerprint"], new_fingerprint)
                self.assertNotEqual(engine["fingerprint"], previous_fingerprint)
                self.assertNotEqual(engine["cached_at"], previous_cached_at)
                previous_fingerprint = engine["fingerprint"]
                previous_cached_at = engine["cached_at"]
                # State bytes/revision remained unchanged throughout.
                self.assertEqual(info.state_path.read_bytes(), state_bytes)

    def test_real_orchctl_state_sync_transient_not_cached_and_converges_after_render(self) -> None:
        info = self.build_healthy()
        assert info.state_path is not None
        clock = MutableClock()
        config = make_config(self.root, clock)
        adapter = make_adapter(config, clock=clock)
        pid = info.project_id

        baseline = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(baseline["data"]["status"], "OK")
        self.assertIs(baseline["data"]["validation"]["ok"], True)
        self.assertIs(baseline["data"]["degraded"], False)
        self.assertEqual(adapter.spawn_count, 3)
        revision_before = baseline["revision"]

        # Directly change state without re-rendering STATE.md: real copied
        # orchctl validate must report the transient STATE.md sync error.
        state = json.loads(info.state_path.read_text(encoding="utf-8"))
        state["updated_at"] = "2026-12-30T12:59:59+00:00"
        fixtures.write_json(info.state_path, state)
        revision_after = state_revision(info.state_path)
        self.assertNotEqual(revision_after, revision_before)
        fingerprint = orchctl_adapter.compute_input_fingerprint(self.root, pid)

        degraded = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(degraded["revision"], revision_after)
        self.assertEqual(degraded["data"]["status"], "DEGRADED")
        self.assertIs(degraded["data"]["degraded"], True)
        self.assertIs(degraded["data"]["validation"]["ok"], False)
        self.assertTrue(
            any(
                "STATE.md is out of sync" in error
                for error in degraded["data"]["validation"]["errors"]
            ),
            degraded["data"]["validation"]["errors"],
        )
        self.assertEqual(degraded["data"]["engine"]["revision"], revision_after)
        self.assertEqual(degraded["data"]["engine"]["cache_status"], "miss")
        spawns_after_degraded = adapter.spawn_count
        self.assertEqual(spawns_after_degraded, 6)

        # Degraded/transient validation results are neither TTL-cached nor
        # debounce-reused: the immediate repeat must spawn validate/recover again.
        repeat = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(repeat["data"]["status"], "DEGRADED")
        self.assertIs(repeat["data"]["validation"]["ok"], False)
        spawns_after_repeat = adapter.spawn_count
        self.assertGreaterEqual(spawns_after_repeat - spawns_after_degraded, 2)
        self.assertNotIn((pid, "validate", revision_after, fingerprint), adapter._cache)
        self.assertNotIn((pid, "recover", revision_after, fingerprint), adapter._cache)

        # Repair only the derived Markdown via the copied real engine renderer;
        # state.json bytes/revision/fingerprint must not change.
        state_bytes_before_render = info.state_path.read_bytes()
        module = fixtures.load_engine_module(self.root)
        module.render_all(self.root, state)
        self.assertEqual(info.state_path.read_bytes(), state_bytes_before_render)
        self.assertEqual(state_revision(info.state_path), revision_after)
        self.assertEqual(
            orchctl_adapter.compute_input_fingerprint(self.root, pid), fingerprint
        )

        repaired = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(repaired["revision"], revision_after)
        self.assertEqual(repaired["data"]["status"], "OK")
        self.assertIs(repaired["data"]["degraded"], False)
        self.assertIs(repaired["data"]["validation"]["ok"], True)
        self.assertEqual(repaired["data"]["validation"]["errors"], [])
        self.assertEqual(repaired["data"]["engine"]["revision"], revision_after)
        self.assertGreaterEqual(adapter.spawn_count - spawns_after_repeat, 2)
        spawns_after_repaired = adapter.spawn_count

        cached = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(cached["data"]["status"], "OK")
        self.assertEqual(cached["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(adapter.spawn_count, spawns_after_repaired)

    def test_degraded_status_not_cached_and_converges_without_state_mutation(self) -> None:
        info = self.build_healthy()
        assert info.state_path is not None
        state_bytes = info.state_path.read_bytes()
        clock = MutableClock()
        config = make_config(self.root, clock)
        counts = {"validate": 0, "recover": 0, "status": 0}

        def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
            argv = call["argv"]
            pid = argv[argv.index("--project") + 1]
            subcommand = argv[-1]
            counts[subcommand] += 1
            if subcommand == "validate":
                return outcome_for_payload(validate_payload(pid))
            if subcommand == "recover":
                return outcome_for_payload(recover_payload(pid))
            if counts["status"] == 1:
                return outcome_for_payload(
                    status_payload(
                        pid,
                        model_consistency=consistency_payload(
                            "CONFIGURATION_INCONSISTENT", False, 1
                        ),
                    )
                )
            return outcome_for_payload(status_payload(pid))

        runner = StubRunner(handler)
        adapter = make_adapter(config, runner=runner, clock=clock)
        pid = info.project_id
        revision = state_revision(info.state_path)

        first = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(first["data"]["status"], "DEGRADED")
        self.assertIs(first["data"]["degraded"], True)
        self.assertEqual(
            first["data"]["model_consistency"]["overall"],
            "CONFIGURATION_INCONSISTENT",
        )
        self.assertEqual(first["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(first["revision"], revision)
        self.assertEqual(adapter.spawn_count, 3)
        self.assertEqual(counts, {"validate": 1, "recover": 1, "status": 1})

        # Same revision/fingerprint within TTL and debounce: the degraded status
        # result must not be reused; the repaired result is observed next request.
        second = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(second["data"]["status"], "OK")
        self.assertIs(second["data"]["degraded"], False)
        self.assertEqual(second["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(second["data"]["engine"]["revision"], revision)
        self.assertEqual(adapter.spawn_count, 4)
        self.assertEqual(counts, {"validate": 1, "recover": 1, "status": 2})
        self.assertEqual(len(runner.calls), 4)
        self.assertEqual(info.state_path.read_bytes(), state_bytes)

        third = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(third["data"]["status"], "OK")
        self.assertEqual(third["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(adapter.spawn_count, 4)

    def test_timeout_not_cached_and_converges_next_request(self) -> None:
        info = self.build_healthy()
        assert info.state_path is not None
        state_bytes = info.state_path.read_bytes()
        clock = MutableClock()
        config = make_config(self.root, clock)
        counts = {"validate": 0, "recover": 0, "status": 0}

        def handler(call: dict[str, Any]) -> orchctl_adapter.SpawnOutcome:
            argv = call["argv"]
            pid = argv[argv.index("--project") + 1]
            subcommand = argv[-1]
            counts[subcommand] += 1
            if subcommand == "validate":
                if counts["validate"] == 1:
                    return orchctl_adapter.SpawnOutcome(timed_out=True)
                return outcome_for_payload(validate_payload(pid))
            if subcommand == "recover":
                return outcome_for_payload(recover_payload(pid))
            return outcome_for_payload(status_payload(pid))

        runner = StubRunner(handler)
        adapter = make_adapter(config, runner=runner, clock=clock)
        pid = info.project_id

        with self.assertRaises(DashboardError) as caught:
            health_api.build_project_health_response(
                config, pid, adapter=adapter, clock=clock
            )
        error = caught.exception
        self.assertEqual(error.code, "engine_timeout")
        self.assertEqual(error.status, 503)
        self.assertEqual(adapter.spawn_count, 1)
        self.assertEqual(counts, {"validate": 1, "recover": 0, "status": 0})
        self.assertTrue(adapter._cache == {})
        self.assertNotIn(str(self.root), json.dumps({"message": error.message, "details": error.details}))

        # Timeouts are never cached/debounced: the very next request within TTL
        # and debounce spawns again and converges to a healthy response.
        repaired = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(repaired["data"]["status"], "OK")
        self.assertEqual(repaired["data"]["validation"]["ok"], True)
        self.assertEqual(repaired["revision"], state_revision(info.state_path))
        self.assertEqual(adapter.spawn_count, 4)
        self.assertEqual(counts, {"validate": 2, "recover": 1, "status": 1})
        self.assertEqual(info.state_path.read_bytes(), state_bytes)
        self.assertEqual(len(runner.calls), 4)

        cached = health_api.build_project_health_response(
            config, pid, adapter=adapter, clock=clock
        )
        self.assertEqual(cached["data"]["status"], "OK")
        self.assertEqual(cached["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(adapter.spawn_count, 4)


class HealthCacheConcurrencyTests(HealthCacheBase):
    def test_concurrent_multi_project_misses_obey_global_semaphore_and_reap_processes(self) -> None:
        build = fixtures.build_healthy_root(
            self.root,
            "proj-a",
            task_count=20,
            wave_count=4,
            event_count=120,
        )
        self.assertIsNotNone(build.state_path)
        for project_id in ("proj-b", "proj-c", "proj-d"):
            fixtures.add_project(
                self.root,
                project_id,
                task_count=20,
                wave_count=4,
                event_count=120,
            )
        clock = MutableClock()
        config = make_config(self.root, clock)

        lock = threading.Lock()
        state = {"active": 0, "max_active": 0, "calls": 0}
        both_entered = threading.Event()
        release = threading.Event()
        real_runner = orchctl_adapter.default_process_runner
        real_popen = orchctl_adapter.subprocess.Popen
        captured_procs: list[Any] = []

        def recording_popen(*args: Any, **kwargs: Any) -> Any:
            proc = real_popen(*args, **kwargs)
            with lock:
                captured_procs.append(proc)
            return proc

        def blocking_runner(
            argv: list[str],
            *,
            cwd: Any,
            env: Any,
            deadline_seconds: float,
            max_output_bytes: int,
        ) -> orchctl_adapter.SpawnOutcome:
            with lock:
                state["active"] += 1
                state["calls"] += 1
                state["max_active"] = max(state["max_active"], state["active"])
                if state["active"] >= 2:
                    both_entered.set()
            try:
                release.wait(timeout=10.0)
                return real_runner(
                    argv,
                    cwd=cwd,
                    env=env,
                    deadline_seconds=deadline_seconds,
                    max_output_bytes=max_output_bytes,
                )
            finally:
                with lock:
                    state["active"] -= 1

        adapter_a = make_adapter(config, runner=blocking_runner, clock=clock)
        adapter_b = make_adapter(config, runner=blocking_runner, clock=clock)
        submissions = [
            ("proj-a", adapter_a),
            ("proj-b", adapter_a),
            ("proj-c", adapter_b),
            ("proj-d", adapter_b),
        ]
        executor = ThreadPoolExecutor(max_workers=len(submissions))
        successes: list[dict[str, Any]] = []
        failures: list[DashboardError] = []
        try:
            with mock.patch.object(
                orchctl_adapter.subprocess, "Popen", side_effect=recording_popen
            ):
                futures = [
                    executor.submit(
                        health_api.build_project_health_response,
                        config,
                        project_id,
                        adapter=adapter,
                        clock=clock,
                    )
                    for project_id, adapter in submissions
                ]
                self.assertTrue(
                    both_entered.wait(timeout=8.0),
                    "expected two engine invocations to enter the semaphore",
                )
                deadline = time.monotonic() + 6.0
                while time.monotonic() < deadline:
                    if sum(1 for future in futures if future.done()) >= 2:
                        break
                    time.sleep(0.01)
                self.assertGreaterEqual(
                    sum(1 for future in futures if future.done()), 2
                )
                self.assertEqual(state["active"], 2)
                self.assertEqual(state["max_active"], 2)
                release.set()
                for future in futures:
                    try:
                        successes.append(future.result(timeout=15.0))
                    except DashboardError as exc:
                        failures.append(exc)
        finally:
            release.set()
            executor.shutdown(wait=True, cancel_futures=True)

        self.assertEqual(state["max_active"], 2)
        self.assertEqual(state["active"], 0)
        self.assertEqual(state["calls"], 6)
        self.assertEqual(adapter_a.spawn_count + adapter_b.spawn_count, 6)
        self.assertEqual(adapter_a._inflight, {})
        self.assertEqual(adapter_b._inflight, {})
        self.assertEqual(len(successes), 2)
        self.assertEqual(len(failures), 2)
        for response in successes:
            self.assertIs(response["ok"], True)
            self.assertEqual(response["data"]["status"], "OK")
            self.assertIn(
                response["data"]["project_id"], {"proj-a", "proj-b", "proj-c", "proj-d"}
            )
            expected = store.load_snapshot(config, response["data"]["project_id"]).revision
            self.assertEqual(response["revision"], expected)
        for error in failures:
            self.assertEqual(error.code, "service_unavailable")
            self.assertEqual(error.status, 503)
            self.assertEqual(error.details.get("reason"), "semaphore_saturated")
            self.assertNotIn(str(self.root), json.dumps(error.details))

        # Every real subprocess started through the spy was reaped (no leaks).
        self.assertEqual(len(captured_procs), 6)
        for proc in captured_procs:
            self.assertIsNotNone(proc.poll(), "engine subprocess was not reaped")
        self.assertTrue(all(proc.returncode == 0 for proc in captured_procs))

    def test_per_project_debounce_isolated_and_revision_change_not_debounced(self) -> None:
        info_a = fixtures.build_healthy_root(
            self.root,
            "debounce-a",
            task_count=20,
            wave_count=4,
            event_count=120,
        )
        info_b = fixtures.add_project(
            self.root,
            "debounce-b",
            task_count=20,
            wave_count=4,
            event_count=120,
        )
        assert info_a.state_path is not None
        assert info_b.state_path is not None
        clock = MutableClock()
        config = make_config(self.root, clock)
        runner = StubRunner(healthy_handler)
        adapter = make_adapter(
            config,
            runner=runner,
            clock=clock,
            cache_ttl_seconds=10.0,
            debounce_seconds=20.0,
        )
        pid_a = info_a.project_id
        pid_b = info_b.project_id
        rev_a0 = state_revision(info_a.state_path)
        rev_b0 = state_revision(info_b.state_path)
        state_b_bytes = info_b.state_path.read_bytes()

        def call(pid: str) -> dict[str, Any]:
            return health_api.build_project_health_response(
                config, pid, adapter=adapter, clock=clock
            )

        a1 = call(pid_a)
        self.assertEqual(a1["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(a1["revision"], rev_a0)
        self.assertEqual(adapter.spawn_count, 3)
        a2 = call(pid_a)
        self.assertEqual(a2["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(a2["revision"], rev_a0)
        self.assertEqual(adapter.spawn_count, 3)

        b1 = call(pid_b)
        self.assertEqual(b1["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(b1["revision"], rev_b0)
        self.assertEqual(adapter.spawn_count, 6)
        b2 = call(pid_b)
        self.assertEqual(b2["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(adapter.spawn_count, 6)

        # Past the 10s TTL but inside the 20s debounce: both projects are
        # debounced without spawning.
        clock.advance(10.5)
        a3 = call(pid_a)
        self.assertEqual(a3["data"]["engine"]["cache_status"], "debounced")
        self.assertEqual(a3["revision"], rev_a0)
        b3 = call(pid_b)
        self.assertEqual(b3["data"]["engine"]["cache_status"], "debounced")
        self.assertEqual(b3["revision"], rev_b0)
        self.assertEqual(adapter.spawn_count, 6)

        # A state revision change invalidates project A's key immediately even
        # inside its debounce window; project B stays debounced.
        state_a = json.loads(info_a.state_path.read_text(encoding="utf-8"))
        state_a["updated_at"] = "2026-12-30T13:00:00+00:00"
        fixtures.write_json(info_a.state_path, state_a)
        rev_a1 = state_revision(info_a.state_path)
        self.assertNotEqual(rev_a1, rev_a0)
        a4 = call(pid_a)
        self.assertEqual(a4["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(a4["revision"], rev_a1)
        self.assertEqual(adapter.spawn_count, 9)
        b4 = call(pid_b)
        self.assertEqual(b4["data"]["engine"]["cache_status"], "debounced")
        self.assertEqual(b4["revision"], rev_b0)
        self.assertEqual(adapter.spawn_count, 9)

        # At t=19.5s since t0, B is still within debounce; A (last spawned at
        # t=10.5s) is still inside its own 10s TTL cache window.
        clock.advance(9.0)
        a5 = call(pid_a)
        self.assertEqual(a5["data"]["engine"]["cache_status"], "hit")
        self.assertEqual(a5["revision"], rev_a1)
        b5 = call(pid_b)
        self.assertEqual(b5["data"]["engine"]["cache_status"], "debounced")
        self.assertEqual(adapter.spawn_count, 9)

        # At t=20.5s B's own debounce expires and re-spawns; A (last spawned at
        # t=10.5s) just passed its TTL and remains independently debounced.
        clock.advance(1.0)
        b6 = call(pid_b)
        self.assertEqual(b6["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(b6["revision"], rev_b0)
        self.assertEqual(adapter.spawn_count, 12)
        a6 = call(pid_a)
        self.assertEqual(a6["data"]["engine"]["cache_status"], "debounced")
        self.assertEqual(adapter.spawn_count, 12)

        # At t=30.5s A's debounce expires too and re-spawns.
        clock.advance(10.0)
        a7 = call(pid_a)
        self.assertEqual(a7["data"]["engine"]["cache_status"], "miss")
        self.assertEqual(a7["revision"], rev_a1)
        self.assertEqual(adapter.spawn_count, 15)
        self.assertEqual(len(runner.calls), 15)
        self.assertEqual(adapter._inflight, {})
        self.assertEqual(info_b.state_path.read_bytes(), state_b_bytes)


if __name__ == "__main__":
    unittest.main()
