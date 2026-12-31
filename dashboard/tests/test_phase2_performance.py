"""Tests for the Phase 2 performance benchmark (T-022A).

Runs ``dashboard/tests/phase2_perf_bench.py --json --quick`` in a subprocess,
validates report completeness/schema, payload ceilings, threshold evaluation
fields, required metric coverage and that the benchmark leaves stable
non-secret repository files and isolated temp roots unchanged.  The quick mode
exercises the same fixtures, endpoints, Node harness and SSE path as default
mode with fewer samples; full acceptance evidence is produced by default mode
(``DefaultModeBenchmarkTests``) and recorded in
``dashboard/evidence/phase2-performance.md``.
"""
from __future__ import annotations

import atexit
import hashlib
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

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

from dashboard import config as dashboard_config  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
BENCH_PATH = Path(__file__).resolve().parent / "phase2_perf_bench.py"

REQUIRED_METRIC_IDS = (
    "projects_list",
    "project_detail",
    "activity_limit_100",
    "activity_limit_500",
    "health_endpoint_20_projects",
    "health_endpoint_large_fixture",
    "project_health_cold_20_projects",
    "project_health_warm_20_projects",
    "project_health_debounce_probe_20_projects",
    "health_semaphore_probe_20_projects",
    "project_health_cold_large_fixture",
    "project_health_warm_large_fixture",
    "project_health_debounce_probe_large_fixture",
    "static_asset_200",
    "static_asset_304",
    "json_etag_304",
    "sse_state_change_propagation",
    "sse_shared_poller_reads",
    "markdown_adversarial_64k",
    "markdown_adversarial_near_1m",
    "activity_view_initial_render",
    "activity_view_refresh",
    "activity_view_load_more",
    "activity_view_caps",
    "agents_view_render_300_tasks",
    "documents_view_render_300_tasks",
    "sse_polling_fallback_refresh",
)

EXPECTED_NUMERIC_THRESHOLDS = {
    "projects_list": dashboard_config.PROJECTS_P95_BUDGET_MS,
    "project_detail": dashboard_config.PROJECT_DETAIL_P95_BUDGET_MS,
    "activity_limit_100": dashboard_config.ACTIVITY_P95_BUDGET_MS[100],
    "activity_limit_500": dashboard_config.ACTIVITY_P95_BUDGET_MS[500],
    "health_endpoint_20_projects": 50,
    "health_endpoint_large_fixture": 50,
    "static_asset_200": 250,
    "static_asset_304": 250,
    "json_etag_304": 250,
    "sse_state_change_propagation": dashboard_config.SSE_CHANGE_PROPAGATION_BUDGET_MS,
    "markdown_adversarial_64k": 50,
    "markdown_adversarial_near_1m": 500,
    "activity_view_initial_render": 250,
    "activity_view_refresh": 100,
    "activity_view_load_more": 100,
    "agents_view_render_300_tasks": 200,
    "documents_view_render_300_tasks": 200,
    "sse_polling_fallback_refresh": 250,
}


# Only stable, non-secret dashboard source/config/fixture/evidence paths are
# snapshotted.  The real repository `.opencode/**` (including plugin token
# material), `.autonomous/**` state/evidence trees and any secret/env path are
# never walked, stat'ed or opened by this module.
STABLE_REPOSITORY_PATHS = (
    "dashboard/static",
    "dashboard/config.py",
    "dashboard/tests/phase2_perf_bench.py",
    "dashboard/tests/test_phase2_performance.py",
    "dashboard/tests/fixtures.py",
    "dashboard/tests/preflight.py",
    "dashboard/tests/fixtures/scale-300.json",
    "dashboard/evidence/phase2-performance.md",
)
FORBIDDEN_SNAPSHOT_PARTS = frozenset({".opencode", ".autonomous", ".git"})
FORBIDDEN_SNAPSHOT_PREFIXES = (".runtime-token", ".env")


def _assert_snapshot_rel_allowed(rel: str) -> PurePosixPath:
    path = PurePosixPath(rel)
    parts = path.parts
    if not parts or path.is_absolute() or ".." in parts or parts[0] != "dashboard":
        raise AssertionError(f"snapshot path outside stable dashboard allowlist: {rel!r}")
    for part in parts:
        if part in FORBIDDEN_SNAPSHOT_PARTS or part.startswith(FORBIDDEN_SNAPSHOT_PREFIXES):
            raise AssertionError(f"snapshot path targets forbidden secret/mutable root: {rel!r}")
    return path


def _snapshot_tree(root: Path) -> dict[str, tuple[Any, ...]]:
    """Content+mode snapshot of an isolated temporary root (no repo secrets)."""
    root = Path(root)
    result: dict[str, tuple[Any, ...]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not (current / name).is_symlink()
        )
        for name in sorted(filenames):
            path = current / name
            rel = path.relative_to(root).as_posix()
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                result[rel] = ("symlink", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                result[rel] = (
                    "file",
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                    str(stat.S_IMODE(st.st_mode)),
                )
    return result


def _snapshot_stable_repository(root: Path) -> dict[str, tuple[Any, ...]]:
    """Snapshot only stable non-secret dashboard paths (race-safe allowlist)."""
    root = Path(root)
    result: dict[str, tuple[Any, ...]] = {}
    for rel_entry in STABLE_REPOSITORY_PATHS:
        rel_checked = _assert_snapshot_rel_allowed(rel_entry)
        path = root / Path(*rel_checked.parts)
        if path.is_symlink():
            result[rel_entry] = ("symlink", os.readlink(path))
            continue
        if path.is_dir():
            for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
                current = Path(dirpath)
                dirnames[:] = sorted(
                    name for name in dirnames if not (current / name).is_symlink()
                )
                for name in sorted(filenames):
                    file_path = current / name
                    file_rel = file_path.relative_to(root).as_posix()
                    _assert_snapshot_rel_allowed(file_rel)
                    st = os.lstat(file_path)
                    if stat.S_ISLNK(st.st_mode):
                        result[file_rel] = ("symlink", os.readlink(file_path))
                    elif stat.S_ISREG(st.st_mode):
                        result[file_rel] = (
                            "file",
                            hashlib.sha256(file_path.read_bytes()).hexdigest(),
                            str(stat.S_IMODE(st.st_mode)),
                        )
        elif path.is_file():
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode):
                result[rel_entry] = (
                    "file",
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                    str(stat.S_IMODE(st.st_mode)),
                )
    return result


def _list_dashboard_bytecode(root: Path) -> list[str]:
    """List dashboard bytecode cache files using only the safe dashboard tree."""
    found: list[str] = []
    dashboard = Path(root) / "dashboard"
    for dirpath, dirnames, filenames in os.walk(dashboard, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = sorted(
            name for name in dirnames if not (current / name).is_symlink()
        )
        if current.name != "__pycache__":
            continue
        for name in sorted(filenames):
            if name.endswith((".pyc", ".pyo")):
                found.append((current / name).relative_to(root).as_posix())
    return sorted(found)


def _compact_report(report: dict[str, Any]) -> dict[str, Any]:
    """Compact evidence-oriented view of a default report (drops raw sample lists)."""

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                key: strip(item)
                for key, item in value.items()
                if key not in {"samples", "samples_ms", "dom_nodes"}
            }
        if isinstance(value, list):
            trimmed = [strip(item) for item in value[:8]]
            if len(value) > 8:
                trimmed.append(f"...({len(value)} items)")
            return trimmed
        return value

    return {
        "schema_version": report.get("schema_version"),
        "tool": report.get("tool"),
        "mode": report.get("mode"),
        "quick_mode": report.get("quick_mode"),
        "timestamp_utc": report.get("timestamp_utc"),
        "summary": strip(report.get("summary")),
        "commands": strip(report.get("commands")),
        "environment": strip(report.get("environment")),
        "methodology": strip(report.get("methodology")),
        "fixtures": strip(report.get("fixtures")),
        "results": [strip(metric) for metric in report.get("results", [])],
        "limitations": strip(report.get("limitations")),
    }


def _run_benchmark(extra_args: list[str], *, timeout: float = 180.0) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [sys.executable, "-B", str(BENCH_PATH), "--json", *extra_args]
    proc = subprocess.run(
        command,
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )
    return {
        "command": command,
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }


class Phase2PerformanceBenchmarkTests(unittest.TestCase):
    _benchmark_run: dict[str, Any]
    _report: dict[str, Any]
    _repo_before: dict[str, tuple[Any, ...]]
    _repo_after: dict[str, tuple[Any, ...]]
    _temp_before: dict[str, tuple[Any, ...]]
    _temp_after: dict[str, tuple[Any, ...]]
    _pycache_before: list[str]
    _pycache_after: list[str]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._temp_dir_obj = tempfile.TemporaryDirectory(prefix="phase2-perf-test-")
        cls.addClassCleanup(cls._temp_dir_obj.cleanup)
        cls._temp_root = Path(cls._temp_dir_obj.name)
        (cls._temp_root / "sentinel.txt").write_text("stable temp sentinel\n", encoding="utf-8")
        (cls._temp_root / "nested").mkdir()
        (cls._temp_root / "nested" / "state.json").write_text('{"sentinel": true}\n', encoding="utf-8")
        cls._temp_before = _snapshot_tree(cls._temp_root)
        cls._repo_before = _snapshot_stable_repository(REPO_ROOT)
        cls._pycache_before = _list_dashboard_bytecode(REPO_ROOT)
        cls._benchmark_run = _run_benchmark(
            ["--quick", "--temp-base", str(cls._temp_root)],
            timeout=180.0,
        )
        cls._temp_after = _snapshot_tree(cls._temp_root)
        cls._repo_after = _snapshot_stable_repository(REPO_ROOT)
        cls._pycache_after = _list_dashboard_bytecode(REPO_ROOT)
        if cls._benchmark_run["returncode"] != 0:
            raise AssertionError(
                "phase2_perf_bench --quick failed: "
                f"exit={cls._benchmark_run['returncode']} "
                f"stderr={cls._benchmark_run['stderr'][-2000:]} "
                f"stdout={cls._benchmark_run['stdout'][-2000:]}"
            )
        try:
            cls._report = json.loads(cls._benchmark_run["stdout"])
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"benchmark stdout was not JSON: {exc}: {cls._benchmark_run['stdout'][:500]}"
            ) from None

    def test_benchmark_cli_emits_complete_schema_and_fixture_summary(self) -> None:
        report = self._report
        self.assertIsInstance(report, dict)
        self.assertEqual(report.get("schema_version"), 1)
        self.assertEqual(report.get("tool"), "phase2-perf-bench")
        self.assertEqual(report.get("mode"), "quick")
        self.assertIs(report.get("quick_mode"), True)
        for key in (
            "schema_version",
            "tool",
            "mode",
            "timestamp_utc",
            "summary",
            "commands",
            "environment",
            "methodology",
            "fixtures",
            "results",
            "limitations",
        ):
            self.assertIn(key, report, key)
        self.assertIn("PYTHONDONTWRITEBYTECODE=1 python3 -B", report["commands"]["canonical"])
        self.assertIn("--json", report["commands"]["canonical"])
        self.assertIsInstance(report["environment"].get("python"), dict)
        self.assertIsInstance(report["environment"].get("node"), dict)
        self.assertIn("platform", report["environment"])
        methodology = report["methodology"]
        self.assertGreaterEqual(methodology.get("warmup_requests_per_http_metric", 0), 1)
        self.assertGreaterEqual(methodology.get("measured_requests_per_http_metric", 0), 1)
        self.assertGreaterEqual(methodology.get("http_concurrency_clients", 0), 1)
        self.assertIn("nearest-rank", methodology.get("percentile_method", ""))

        fixtures = report["fixtures"]
        twenty = fixtures["twenty_projects"]
        large = fixtures["large"]
        self.assertEqual(twenty["project_count"], 20)
        self.assertEqual(twenty["total_tasks"], 395)
        self.assertGreaterEqual(twenty["total_events"], 2475)
        self.assertEqual(sum(twenty["task_status_distribution"].values()), 395)
        self.assertEqual(twenty["orchctl_validate"]["exit_code"], 0)
        self.assertIs(twenty["orchctl_validate"]["ok"], True)
        self.assertGreater(twenty["total_state_bytes"], 0)
        self.assertEqual(twenty["large_project"]["project_id"], "scale-300-project")
        self.assertEqual(twenty["large_project"]["task_count"], 300)
        self.assertEqual(twenty["large_project"]["wave_count"], 20)
        self.assertEqual(twenty["large_project"]["event_count"], 2000)
        self.assertEqual(large["project_count"], 1)
        self.assertEqual(large["total_tasks"], 300)
        self.assertEqual(large["large_project"]["task_count"], 300)
        self.assertEqual(large["large_project"]["wave_count"], 20)
        self.assertEqual(large["large_project"]["event_count"], 2000)
        self.assertEqual(sum(large["task_status_distribution"].values()), 300)
        self.assertEqual(sum(large["wave_status_distribution"].values()), 20)
        self.assertEqual(large["orchctl_validate"]["exit_code"], 0)
        self.assertIs(large["orchctl_validate"]["ok"], True)
        payloads = fixtures["node_payloads"]
        self.assertGreater(payloads.get("agents_payload_bytes", 0), 0)
        self.assertGreater(payloads.get("documents_payload_bytes", 0), 0)
        self.assertEqual(payloads.get("fetch_errors"), [])

        summary = report["summary"]
        results = report["results"]
        self.assertIsInstance(results, list)
        self.assertGreaterEqual(len(results), len(REQUIRED_METRIC_IDS))
        by_id = {metric["id"]: metric for metric in results}
        self.assertEqual(set(by_id), set(REQUIRED_METRIC_IDS))
        self.assertEqual(summary["metrics_total"], len(results))
        self.assertEqual(summary["metrics_passed"], sum(1 for m in results if m["status"] == "pass"))
        self.assertEqual(summary["metrics_missed"], sum(1 for m in results if m["status"] == "miss"))
        self.assertEqual(
            summary["metrics_unverified"],
            sum(1 for m in results if m["status"] == "unverified"),
        )
        self.assertGreater(summary.get("total_runtime_ms", 0), 0)

    def test_metric_schema_and_threshold_evaluation_fields(self) -> None:
        results = self._report["results"]
        by_id = {metric["id"]: metric for metric in results}
        for metric_id in REQUIRED_METRIC_IDS:
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                for field in (
                    "id",
                    "category",
                    "description",
                    "status",
                    "passed",
                    "threshold_ms",
                    "threshold_description",
                    "evaluation_basis",
                    "n",
                    "mean_ms",
                    "p95_ms",
                    "max_ms",
                    "methodology",
                    "details",
                    "failures",
                    "mitigation",
                ):
                    self.assertIn(field, metric, field)
                self.assertIn(metric["status"], {"pass", "miss", "unverified"})
                self.assertEqual(metric["passed"], metric["status"] == "pass")
                self.assertIsInstance(metric["methodology"], str)
                self.assertTrue(metric["methodology"])
                self.assertIsInstance(metric["failures"], list)
                self.assertIsInstance(metric["details"], dict)
                self.assertIsInstance(metric["n"], int)
                self.assertGreaterEqual(metric["n"], 0)
                if metric["n"] > 0:
                    self.assertIsInstance(metric["mean_ms"], (int, float))
                    self.assertIsInstance(metric["p95_ms"], (int, float))
                    self.assertIsInstance(metric["max_ms"], (int, float))
                    self.assertLessEqual(metric["mean_ms"], metric["max_ms"])
                    self.assertLessEqual(metric["p95_ms"], metric["max_ms"])
                    if metric["threshold_ms"] is not None:
                        self.assertIsInstance(metric["evaluated_value_ms"], (int, float))
                if metric["status"] == "pass":
                    self.assertEqual(metric["failures"], [])
                    if metric["threshold_ms"] is not None:
                        self.assertIsNotNone(metric["evaluated_value_ms"])
                        self.assertLess(
                            metric["evaluated_value_ms"],
                            metric["threshold_ms"],
                            f"{metric_id} passed without meeting threshold",
                        )
                elif metric["status"] == "miss":
                    self.assertTrue(metric["failures"])
                    self.assertTrue(metric.get("mitigation"))
                else:
                    self.assertIsNone(metric["passed"])
                    self.assertTrue(metric.get("limitation"))
        for metric_id, expected in EXPECTED_NUMERIC_THRESHOLDS.items():
            self.assertEqual(
                by_id[metric_id]["threshold_ms"],
                expected,
                f"{metric_id} threshold must match config/task budget",
            )

    def test_payload_ceilings_and_lightweight_health_no_state_reads(self) -> None:
        by_id = {metric["id"]: metric for metric in self._report["results"]}
        for metric_id, limit, budget in (
            ("activity_limit_100", 100, dashboard_config.ACTIVITY_BODY_BUDGET_BYTES[100]),
            ("activity_limit_500", 500, dashboard_config.ACTIVITY_BODY_BUDGET_BYTES[500]),
        ):
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                self.assertEqual(metric["threshold_ms"], dashboard_config.ACTIVITY_P95_BUDGET_MS[limit])
                self.assertEqual(metric["threshold_ms"], dashboard_config.ACTIVITY_P95_BUDGET_MS[limit])
                self.assertIn(200, metric["statuses"])
                bytes_info = metric["bytes"]
                self.assertIsInstance(bytes_info, dict)
                self.assertEqual(bytes_info["body_budget_bytes"], budget)
                self.assertLessEqual(bytes_info["max_bytes"], budget)
                self.assertIs(bytes_info["payload_ok"], True)
                self.assertEqual(metric["details"]["limit"], limit)
                self.assertEqual(metric["details"]["returned_count"], limit)
                self.assertGreaterEqual(metric["details"]["total_history"], 2000)
                self.assertEqual(metric["details"]["spawn_count_delta_measured"], 0)

        for metric_id, expected_count in (
            ("health_endpoint_20_projects", 20),
            ("health_endpoint_large_fixture", 1),
        ):
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                details = metric["details"]
                instrumentation = details["no_eager_state_read_verification"]
                self.assertEqual(instrumentation["status"], 200)
                self.assertEqual(instrumentation["project_count"], expected_count)
                self.assertEqual(instrumentation["expected_project_count"], expected_count)
                self.assertIs(instrumentation["counts_ok"], True)
                self.assertIs(instrumentation["no_eager_state_reads"], True)
                self.assertEqual(
                    instrumentation["state_content_reads"],
                    {
                        "safe_read_bytes": 0,
                        "load_snapshot": 0,
                        "build_index": 0,
                        "list_projects": 0,
                    },
                )
                self.assertIn(200, metric["statuses"])

        detail = by_id["project_detail"]
        self.assertEqual(detail["details"]["project_id"], "scale-300-project")
        self.assertIn(200, detail["statuses"])
        self.assertIsInstance(detail["bytes"]["max_bytes"], int)
        projects = by_id["projects_list"]
        self.assertEqual(projects["details"]["fixture_project_count"], 20)
        self.assertEqual(projects["details"]["projects_count"], 20)

        for metric_id in (
            "project_health_cold_20_projects",
            "project_health_warm_20_projects",
            "project_health_debounce_probe_20_projects",
            "project_health_cold_large_fixture",
            "project_health_warm_large_fixture",
            "project_health_debounce_probe_large_fixture",
            "health_semaphore_probe_20_projects",
        ):
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                self.assertEqual(metric["status"], "pass", metric["failures"])
                self.assertIn(200, metric["statuses"])
        self.assertEqual(by_id["project_health_cold_20_projects"]["details"]["spawn_count_delta"], 3)
        self.assertEqual(by_id["project_health_cold_large_fixture"]["details"]["spawn_count_delta"], 3)
        self.assertEqual(by_id["project_health_warm_20_projects"]["details"]["spawn_count_delta"], 0)
        self.assertEqual(
            by_id["project_health_warm_large_fixture"]["details"]["spawn_count_delta"], 0
        )
        self.assertEqual(
            by_id["project_health_debounce_probe_20_projects"]["details"]["cache_status"],
            "debounced",
        )
        self.assertEqual(
            by_id["project_health_debounce_probe_20_projects"]["details"]["spawn_count_delta"], 0
        )
        self.assertEqual(
            by_id["project_health_debounce_probe_large_fixture"]["details"]["cache_status"],
            "debounced",
        )
        self.assertEqual(
            by_id["project_health_debounce_probe_large_fixture"]["details"]["spawn_count_delta"], 0
        )
        self.assertLessEqual(
            by_id["health_semaphore_probe_20_projects"]["details"]["max_active_subprocesses"],
            dashboard_config.ORCHCTL_SEMAPHORE_MAX,
        )
        self.assertEqual(
            by_id["health_semaphore_probe_20_projects"]["details"]["spawn_count_delta"], 6
        )

    def test_static_etag_sse_and_frontend_metrics_contract(self) -> None:
        by_id = {metric["id"]: metric for metric in self._report["results"]}
        self.assertEqual(by_id["static_asset_200"]["bytes"]["max_bytes"] > 0, True)
        self.assertEqual(by_id["static_asset_200"]["statuses"], [200])
        self.assertEqual(by_id["static_asset_304"]["statuses"], [304])
        self.assertEqual(by_id["static_asset_304"]["bytes"]["max_bytes"], 0)
        self.assertEqual(by_id["json_etag_304"]["statuses"], [304])
        self.assertEqual(by_id["json_etag_304"]["bytes"]["max_bytes"], 0)

        sse_poll = by_id["sse_shared_poller_reads"]["details"]
        self.assertEqual(sse_poll["subscribers"], 4)
        self.assertEqual(sse_poll["initial_shared_reads"], 1)
        self.assertEqual(sse_poll["shared_poller_threads"], 1)
        self.assertLessEqual(
            sse_poll["reads_during_window"], sse_poll["expected_max_shared_reads"]
        )
        self.assertIs(sse_poll["cleanup_ok"], True)
        propagation = by_id["sse_state_change_propagation"]
        self.assertIn(2000, [propagation["threshold_ms"]])
        self.assertIsInstance(propagation["details"]["mutations"], list)
        self.assertGreaterEqual(len(propagation["details"]["mutations"]), 1)
        for mutation in propagation["details"]["mutations"]:
            self.assertEqual(mutation["orchctl_exit_code"], 0)
            self.assertEqual(len(mutation["subscriber_delivery_ms"]), 4)
            self.assertIn("history", mutation["changed_domains"])

        activity_caps = by_id["activity_view_caps"]
        self.assertLessEqual(activity_caps["details"]["max_retained_observed"], 1000)
        self.assertLessEqual(activity_caps["details"]["max_rendered_observed"], 200)
        self.assertLessEqual(activity_caps["details"]["max_dom_event_nodes_observed"], 200)
        self.assertEqual(activity_caps["status"], "pass", activity_caps["failures"])

        node_available = self._report["environment"]["node"].get("available") is True
        node_ids = (
            "markdown_adversarial_64k",
            "markdown_adversarial_near_1m",
            "activity_view_initial_render",
            "activity_view_refresh",
            "activity_view_load_more",
            "agents_view_render_300_tasks",
            "documents_view_render_300_tasks",
            "sse_polling_fallback_refresh",
        )
        for metric_id in node_ids:
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                if node_available:
                    self.assertIn(metric["status"], {"pass", "miss"})
                    self.assertNotEqual(metric["status"], "unverified", metric["failures"])
                    self.assertGreater(metric["n"], 0)
                    self.assertTrue(metric["details"].get("node_version"))
                else:
                    self.assertEqual(metric["status"], "unverified")
                    self.assertIsNone(metric["passed"])
                    self.assertTrue(metric["limitation"])
        if node_available:
            poll_metric = by_id["sse_polling_fallback_refresh"]
            self.assertTrue(poll_metric["details"]["revision_found"])
            self.assertEqual(poll_metric["details"]["poll_path"], "/api/projects")
            sse_client_source = (
                REPO_ROOT / "dashboard" / "static" / "js" / "sse-client.mjs"
            ).read_text(encoding="utf-8")
            match = re.search(r"DEFAULT_POLL_INTERVAL_MS\s*=\s*(\d+)", sse_client_source)
            self.assertIsNotNone(match, "sse-client.mjs must define DEFAULT_POLL_INTERVAL_MS")
            default_interval = int(match.group(1))
            self.assertEqual(poll_metric["details"]["default_poll_interval_ms"], default_interval)
            self.assertEqual(poll_metric["details"]["configured_poll_interval_ms"], default_interval)
            self.assertEqual(poll_metric["details"]["harness_poll_interval_ms"], default_interval)
            self.assertEqual(poll_metric["details"]["poll_interval_option"], "pollIntervalMs")
            self.assertEqual(poll_metric["status"], "pass", poll_metric["failures"])

            agents_details = by_id["agents_view_render_300_tasks"]["details"]
            self.assertEqual(agents_details["agent_count"], 29)
            self.assertGreater(agents_details["dom_node_cap"], 0)
            self.assertIs(agents_details["lazy_collapsed"], True)
            self.assertEqual(agents_details["task_usage_initial_limit"], 0)
            self.assertEqual(agents_details["initial_usage_cards"], 0)
            self.assertEqual(agents_details["disclosure_count"], 29)
            self.assertEqual(agents_details["collapsed_disclosures"], 29)
            self.assertLessEqual(
                agents_details["max_dom_nodes"], agents_details["dom_node_cap"]
            )
            self.assertLess(agents_details["max_dom_nodes"], 24918)
            self.assertGreaterEqual(
                agents_details["profile_task_surfaces"]
                + agents_details["assigned_task_surfaces"],
                300,
            )
            self.assertGreaterEqual(
                by_id["documents_view_render_300_tasks"]["details"]["document_count"], 300
            )
            self.assertEqual(by_id["markdown_adversarial_64k"]["details"]["size_bytes"], 65536)
            self.assertEqual(
                by_id["markdown_adversarial_near_1m"]["details"]["size_chars"], 1048000
            )

        for metric in self._report["results"]:
            if metric["status"] == "miss":
                self.assertTrue(metric["failures"])
                self.assertTrue(metric["mitigation"])

    def test_default_mode_sample_plan_uses_at_least_20_samples(self) -> None:
        from dashboard.tests import phase2_perf_bench as bench

        default_plan = bench.sample_configuration(False)
        quick_plan = bench.sample_configuration(True)
        for key in (
            "http_samples",
            "node_samples",
            "markdown_64k_samples_per_pattern",
            "markdown_near_samples_per_pattern",
            "activity_iterations",
            "view_iterations",
            "poll_samples",
        ):
            with self.subTest(key=key):
                self.assertGreaterEqual(default_plan[key], 20)
                self.assertLess(quick_plan[key], 20)
        self.assertGreaterEqual(default_plan["http_warmup"], 1)
        self.assertGreaterEqual(default_plan["view_warmups"], 1)
        self.assertEqual(default_plan["sse_subscribers"], 4)
        self.assertGreaterEqual(
            default_plan["sse_mutations"] * default_plan["sse_subscribers"], 20
        )

    def test_snapshot_never_reads_secret_or_mutable_roots(self) -> None:
        opened: list[str] = []
        original_read_bytes = Path.read_bytes
        original_lstat = os.lstat

        def spy_read_bytes(path_self: Path) -> bytes:
            try:
                rel = path_self.relative_to(REPO_ROOT).as_posix()
            except ValueError:
                rel = str(path_self)
            opened.append(rel)
            return original_read_bytes(path_self)

        lstat_paths: list[str] = []

        def spy_lstat(path: Any, *args: Any, **kwargs: Any) -> Any:
            try:
                candidate = Path(os.fspath(path))
            except TypeError:
                candidate = None
            if candidate is not None:
                try:
                    rel = candidate.relative_to(REPO_ROOT).as_posix()
                except ValueError:
                    rel = str(candidate)
                lstat_paths.append(rel)
            return original_lstat(path, *args, **kwargs)

        with mock.patch.object(Path, "read_bytes", spy_read_bytes), mock.patch.object(
            os, "lstat", spy_lstat
        ):
            snapshot = _snapshot_stable_repository(REPO_ROOT)
        self.assertTrue(snapshot)
        self.assertTrue(opened, "snapshot should hash stable dashboard files")
        for rel in opened:
            parts = PurePosixPath(rel).parts
            self.assertEqual(parts[0], "dashboard", rel)
            self.assertNotIn(".opencode", parts, rel)
            self.assertNotIn(".autonomous", parts, rel)
            self.assertFalse(any(part.startswith(".runtime-token") for part in parts), rel)
            self.assertFalse(any(part.startswith(".env") for part in parts), rel)
        for rel in lstat_paths:
            parts = PurePosixPath(rel).parts
            self.assertNotIn(".opencode", parts, rel)
            self.assertNotIn(".autonomous", parts, rel)
        self.assertTrue(all(key.startswith("dashboard/") for key in snapshot))

    def test_benchmark_leaves_repository_file_hashes_unchanged(self) -> None:
        self.assertEqual(
            self._repo_before,
            self._repo_after,
            "phase2_perf_bench changed stable repository files or created artifacts",
        )
        self.assertEqual(
            self._temp_before,
            self._temp_after,
            "phase2_perf_bench modified the isolated temp base or left temp roots behind",
        )
        self.assertEqual(
            self._pycache_before,
            self._pycache_after,
            "phase2_perf_bench created dashboard bytecode caches",
        )
        self.assertNotIn("__pycache__", self._benchmark_run["stderr"])
        stdout = self._benchmark_run["stdout"].strip()
        self.assertTrue(stdout.startswith("{") and stdout.endswith("}"))
        self.assertEqual(self._benchmark_run["returncode"], 0)


class DefaultModeBenchmarkTests(unittest.TestCase):
    """Default-mode benchmark validation (>=20 samples; committed rerun path)."""

    _benchmark_run: dict[str, Any]
    _report: dict[str, Any]
    _repo_before: dict[str, tuple[Any, ...]]
    _repo_after: dict[str, tuple[Any, ...]]
    _temp_before: dict[str, tuple[Any, ...]]
    _temp_after: dict[str, tuple[Any, ...]]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._temp_dir_obj = tempfile.TemporaryDirectory(prefix="phase2-perf-default-")
        cls.addClassCleanup(cls._temp_dir_obj.cleanup)
        cls._temp_root = Path(cls._temp_dir_obj.name)
        (cls._temp_root / "sentinel.txt").write_text("default temp sentinel\n", encoding="utf-8")
        cls._temp_before = _snapshot_tree(cls._temp_root)
        cls._repo_before = _snapshot_stable_repository(REPO_ROOT)
        cls._benchmark_run = _run_benchmark(
            ["--temp-base", str(cls._temp_root)],
            timeout=300.0,
        )
        cls._temp_after = _snapshot_tree(cls._temp_root)
        cls._repo_after = _snapshot_stable_repository(REPO_ROOT)
        if cls._benchmark_run["returncode"] != 0:
            raise AssertionError(
                "phase2_perf_bench default failed: "
                f"exit={cls._benchmark_run['returncode']} "
                f"stderr={cls._benchmark_run['stderr'][-2000:]} "
                f"stdout={cls._benchmark_run['stdout'][-2000:]}"
            )
        try:
            cls._report = json.loads(cls._benchmark_run["stdout"])
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"default benchmark stdout was not JSON: {exc}: {cls._benchmark_run['stdout'][:500]}"
            ) from None
        if any("DefaultModeBenchmarkTests" in arg for arg in sys.argv):
            print(
                "PERF_DEFAULT_REPORT_COMPACT="
                + json.dumps(_compact_report(cls._report), sort_keys=True, ensure_ascii=False)
            )

    def test_default_report_mode_samples_and_metric_completeness(self) -> None:
        report = self._report
        self.assertEqual(report.get("mode"), "default")
        self.assertIs(report.get("quick_mode"), False)
        results = report["results"]
        by_id = {metric["id"]: metric for metric in results}
        self.assertEqual(set(by_id), set(REQUIRED_METRIC_IDS))
        for metric_id in REQUIRED_METRIC_IDS:
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                for field in (
                    "id",
                    "category",
                    "description",
                    "status",
                    "passed",
                    "threshold_ms",
                    "threshold_description",
                    "evaluation_basis",
                    "n",
                    "mean_ms",
                    "p95_ms",
                    "max_ms",
                    "methodology",
                    "details",
                    "failures",
                    "mitigation",
                ):
                    self.assertIn(field, metric, f"{metric_id} missing {field}")
                self.assertIn(metric["status"], {"pass", "miss", "unverified"})
                if metric["status"] == "miss":
                    self.assertTrue(metric["failures"])
                    self.assertTrue(metric["mitigation"])

        methodology = report["methodology"]
        frontend = methodology["frontend"]
        for key in (
            "node_samples",
            "markdown_near_samples",
            "activity_iterations",
            "view_iterations",
            "poll_samples",
        ):
            with self.subTest(methodology=key):
                self.assertGreaterEqual(frontend[key], 20)
        self.assertGreaterEqual(methodology["measured_requests_per_http_metric"], 20)
        self.assertGreaterEqual(methodology["warmup_requests_per_http_metric"], 1)

        n_requirements = {
            "markdown_adversarial_64k": 60,
            "markdown_adversarial_near_1m": 60,
            "activity_view_initial_render": 20,
            "activity_view_refresh": 20,
            "activity_view_load_more": 20,
            "agents_view_render_300_tasks": 20,
            "documents_view_render_300_tasks": 20,
            "sse_polling_fallback_refresh": 20,
            "sse_state_change_propagation": 20,
        }
        for metric_id, minimum_n in n_requirements.items():
            with self.subTest(metric=metric_id):
                metric = by_id[metric_id]
                self.assertGreaterEqual(metric["n"], minimum_n, metric["failures"])
                if metric_id.startswith("markdown_adversarial"):
                    pattern_key = "patterns_64k" if metric_id.endswith("64k") else "patterns_near_1m"
                    for label, pattern in metric["details"]["patterns"].items():
                        self.assertGreaterEqual(pattern["n"], 20, f"{metric_id}:{label}")

        agents_details = by_id["agents_view_render_300_tasks"]["details"]
        self.assertEqual(agents_details["agent_count"], 29)
        self.assertIs(agents_details["lazy_collapsed"], True)
        self.assertEqual(agents_details["initial_usage_cards"], 0)
        self.assertEqual(agents_details["disclosure_count"], 29)
        self.assertEqual(agents_details["collapsed_disclosures"], 29)
        self.assertGreater(agents_details["dom_node_cap"], 0)
        self.assertLessEqual(agents_details["max_dom_nodes"], agents_details["dom_node_cap"])
        self.assertLess(agents_details["max_dom_nodes"], 24918)
        self.assertGreaterEqual(
            agents_details["profile_task_surfaces"] + agents_details["assigned_task_surfaces"],
            300,
        )

        poll_details = by_id["sse_polling_fallback_refresh"]["details"]
        sse_client_source = (
            REPO_ROOT / "dashboard" / "static" / "js" / "sse-client.mjs"
        ).read_text(encoding="utf-8")
        match = re.search(r"DEFAULT_POLL_INTERVAL_MS\s*=\s*(\d+)", sse_client_source)
        self.assertIsNotNone(match)
        default_interval = int(match.group(1))
        self.assertEqual(poll_details["default_poll_interval_ms"], default_interval)
        self.assertEqual(poll_details["configured_poll_interval_ms"], default_interval)
        self.assertEqual(poll_details["harness_poll_interval_ms"], default_interval)
        self.assertEqual(poll_details["poll_interval_option"], "pollIntervalMs")
        self.assertTrue(poll_details["revision_found"])
        self.assertEqual(poll_details["poll_path"], "/api/projects")

    def test_default_report_leaves_repository_and_temp_root_unchanged(self) -> None:
        self.assertEqual(
            self._repo_before,
            self._repo_after,
            "default benchmark changed stable repository files",
        )
        self.assertEqual(
            self._temp_before,
            self._temp_after,
            "default benchmark modified the isolated temp base or left temp roots behind",
        )

    def test_evidence_report_lists_required_metrics_and_interval(self) -> None:
        evidence = (
            REPO_ROOT / "dashboard" / "evidence" / "phase2-performance.md"
        ).read_text(encoding="utf-8")
        for metric_id in REQUIRED_METRIC_IDS:
            self.assertIn(metric_id, evidence, f"evidence missing metric id {metric_id}")
        self.assertIn("2,000 ms", evidence)
        self.assertIn("DEFAULT_POLL_INTERVAL_MS", evidence)
        self.assertIn("Mode:** default", evidence)
        self.assertIn("AGENTS_INITIAL_DOM_NODE_CAP", evidence)


if __name__ == "__main__":
    unittest.main()
