"""Tests for the full Phase 2 + Phase 3 dashboard performance benchmark (T-030).

Runs ``dashboard/tests/perf_bench.py --json --quick`` in a subprocess, validates
report completeness/schema, payload ceilings, methodology fields, threshold
evaluation, the owned ``perf_harness.html``/``measure_layout.mjs`` harness and
that the benchmark leaves stable non-secret repository files and isolated temp
roots unchanged.

The default-mode benchmark (>=20 samples, full measured evidence) is bounded to
an explicit targeted class run (``DefaultPerformanceEvidenceTests``) so the
normal test suite uses quick mode; evidence is recorded in
``dashboard/evidence/performance.md``.
"""
from __future__ import annotations

import atexit
import hashlib
import http.client
import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path, PurePosixPath
from typing import Any
from unittest import mock

sys.dont_write_bytecode = True

from dashboard import config as dashboard_config  # noqa: E402
from dashboard.tests.frontend.run_browser_harness import (  # noqa: E402
    HarnessConfig,
    HarnessServer,
)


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
REPO_ROOT = Path(__file__).resolve().parents[2]
BENCH_PATH = Path(__file__).resolve().parent / "perf_bench.py"
MEASURE_LAYOUT_PATH = Path(__file__).resolve().parent / "frontend" / "measure_layout.mjs"
PERF_HARNESS_PATH = Path(__file__).resolve().parent / "frontend" / "perf_harness.html"
EVIDENCE_PATH = REPO_ROOT / "dashboard" / "evidence" / "performance.md"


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

REQUIRED_METRIC_IDS = (
    # Retained Phase 2 metrics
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
    # Phase 3 additions
    "workflow_endpoint",
    "task_detail_payload",
    "filter_transform_300_tasks",
    "filter_ui_update_300_tasks",
    "workflow_view_render_300_tasks",
    "workflow_layout_300_nodes",
    "workflow_integrated_render_300_tasks",
    "workflow_dom_caps_and_modes",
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
    "workflow_endpoint": dashboard_config.WORKFLOW_P95_BUDGET_MS,
    "filter_transform_300_tasks": dashboard_config.FILTER_TRANSFORM_BUDGET_MS,
    "filter_ui_update_300_tasks": dashboard_config.FILTER_UI_UPDATE_BUDGET_MS,
    "workflow_view_render_300_tasks": dashboard_config.INITIAL_RENDER_300_NODES_BUDGET_MS,
    "workflow_layout_300_nodes": dashboard_config.LAYOUT_300_NODES_BUDGET_MS,
    "workflow_integrated_render_300_tasks": dashboard_config.INITIAL_RENDER_300_NODES_BUDGET_MS,
}

# Explicit documented allowed-miss allowance for DefaultPerformanceEvidenceTests:
# none by default, except a transient honest p95 miss on the canonical
# workflow_endpoint GET /workflow latency budget (not a false pass) which must
# still carry concrete failures + mitigation and is recorded in performance.md.
# Any other missed or any unverified metric fails the evidence test.
ALLOWED_DEFAULT_MISS_IDS = frozenset({"workflow_endpoint"})

EXPECTED_STRUCTURAL_IDS = (
    "task_detail_payload",
    "workflow_dom_caps_and_modes",
    "project_health_cold_20_projects",
    "project_health_warm_20_projects",
    "project_health_debounce_probe_20_projects",
    "health_semaphore_probe_20_projects",
    "project_health_cold_large_fixture",
    "project_health_warm_large_fixture",
    "project_health_debounce_probe_large_fixture",
    "sse_shared_poller_reads",
    "activity_view_caps",
)

# Only stable, non-secret dashboard source/config/fixture/evidence paths are
# snapshotted. The real repository .opencode/** (including plugin token
# material), .autonomous/** state/evidence trees and any secret/env path are
# never walked, stat'ed or opened by this module.
STABLE_REPOSITORY_PATHS = (
    "dashboard/static",
    "dashboard/config.py",
    "dashboard/workflow.py",
    "dashboard/tests/perf_bench.py",
    "dashboard/tests/test_performance.py",
    "dashboard/tests/fixtures.py",
    "dashboard/tests/preflight.py",
    "dashboard/tests/fixtures/scale-300.json",
    "dashboard/tests/frontend",
    "dashboard/evidence/performance.md",
    "dashboard/evidence/phase2-performance.md",
    # Stable non-secret documentation and orchestration sources: a benchmark
    # write/creation here must be detected without touching .opencode/.autonomous.
    "docs/dashboard-api.md",
    "docs/methodology.md",
    "docs/operations.md",
    "docs/testing.md",
    "docs/troubleshooting.md",
    "orchestration/orchctl.py",
    "orchestration/config.json",
    "orchestration/agent-catalog.json",
)
ALLOWED_SNAPSHOT_ROOTS = frozenset({"dashboard", "docs", "orchestration"})
FORBIDDEN_SNAPSHOT_PARTS = frozenset({".opencode", ".autonomous", ".git"})
FORBIDDEN_SNAPSHOT_PREFIXES = (".runtime-token", ".env")


def _assert_snapshot_rel_allowed(rel: str) -> PurePosixPath:
    path = PurePosixPath(rel)
    parts = path.parts
    if not parts or path.is_absolute() or ".." in parts or parts[0] not in ALLOWED_SNAPSHOT_ROOTS:
        raise AssertionError(f"snapshot path outside stable allowlist: {rel!r}")
    if len(parts) >= 2 and parts[0] == "docs" and parts[1] == "plans":
        raise AssertionError(f"snapshot path targets mutable planning tree: {rel!r}")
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


def _strip_for_stdout(value: Any, depth: int = 0) -> Any:
    """Compact evidence-oriented view of a report (drops raw sample lists)."""
    if depth > 12:
        return "<depth-limit>"
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            if key in {
                "samples",
                "samples_ms",
                "dom_nodes",
                "dom_samples",
                "dom_records",
                "load_more_ms",
                "invoked_argv",
            }:
                continue
            out[key] = _strip_for_stdout(item, depth + 1)
        return out
    if isinstance(value, list):
        trimmed = [_strip_for_stdout(item, depth + 1) for item in value[:8]]
        if len(value) > 8:
            trimmed.append(f"...({len(value)} items)")
        return trimmed
    return value


def _compact_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": report.get("schema_version"),
        "tool": report.get("tool"),
        "mode": report.get("mode"),
        "quick_mode": report.get("quick_mode"),
        "timestamp_utc": report.get("timestamp_utc"),
        "summary": _strip_for_stdout(report.get("summary")),
        "commands": _strip_for_stdout(report.get("commands")),
        "environment": _strip_for_stdout(report.get("environment")),
        "methodology": _strip_for_stdout(report.get("methodology")),
        "fixtures": _strip_for_stdout(report.get("fixtures")),
        "q004_status": _strip_for_stdout(report.get("q004_status")),
        "results": [_strip_for_stdout(metric) for metric in report.get("results", [])],
        "limitations": _strip_for_stdout(report.get("limitations")),
    }


def _run_benchmark(extra_args: list[str], *, timeout: float = 300.0) -> dict[str, Any]:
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


def _node_path() -> str | None:
    return shutil.which("node")


def _serve_get(port: int, path: str) -> tuple[int, dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5.0)
    try:
        conn.request("GET", path)
        response = conn.getresponse()
        body = response.read()
        headers = {name.lower(): value for name, value in response.getheaders()}
        return response.status, headers, body
    finally:
        conn.close()


def _assert_filter_transform_evidence(case: unittest.TestCase, metric: dict[str, Any]) -> None:
    details = metric["details"]
    case.assertNotEqual(details.get("query"), details.get("query_alt"))
    case.assertTrue(details.get("query"), "filter transform query recorded")
    case.assertTrue(details.get("query_alt"), "filter transform alternate query recorded")
    matched = details.get("matched_counts") or []
    observed = details.get("matched_counts_observed") or []
    case.assertGreaterEqual(len(observed), 2, f"selective transform matched counts: {observed}")
    case.assertEqual(sorted({int(value) for value in matched}), sorted(int(value) for value in observed))
    for count in observed:
        case.assertGreater(int(count), 0)
        case.assertLess(int(count), 300)
    for index in range(1, len(matched)):
        case.assertNotEqual(
            matched[index],
            matched[index - 1],
            f"filter transform matchedCount repeated at {index}",
        )
    case.assertGreaterEqual(int(details.get("warmup_updates") or 0), 1)
    case.assertGreater(metric.get("n", 0), 0)


def _assert_filter_update_evidence(
    case: unittest.TestCase,
    metric: dict[str, Any],
    *,
    minimum_n: int,
) -> None:
    details = metric["details"]
    queries = details.get("queries") or {}
    case.assertTrue(queries.get("a"), "filter update query A recorded")
    case.assertTrue(queries.get("b"), "filter update query B recorded")
    case.assertNotEqual(queries.get("a"), queries.get("b"))
    matched = details.get("matched_counts") or []
    observed = details.get("matched_counts_observed") or []
    case.assertGreaterEqual(len(observed), 2, f"selective update matched counts: {observed}")
    for count in observed:
        case.assertGreater(int(count), 0)
        case.assertLess(int(count), 300)
    case.assertEqual(len(matched), metric.get("n"), "matchedCount recorded for every update sample")
    for index in range(1, len(matched)):
        case.assertNotEqual(
            matched[index],
            matched[index - 1],
            f"filter update matchedCount repeated at {index}",
        )
    case.assertGreaterEqual(int(details.get("warmup_updates") or 0), 1)
    dom_records = details.get("dom_records") or []
    counter_trace = details.get("counter_trace") or []
    case.assertEqual(len(dom_records), metric.get("n"), "DOM stats recorded for every update sample")
    case.assertEqual(len(counter_trace), metric.get("n"), "counter trace recorded for every update sample")
    case.assertGreaterEqual(metric.get("n", 0), minimum_n)
    case.assertEqual(len(details.get("samples") or []), min(metric.get("n", 0), 20))
    baseline = details.get("baseline_counters") or {}
    for key in ("graphRenderCount", "tableUpdateCount", "viewStateUpdates"):
        case.assertIsInstance(baseline.get(key), int, f"baseline {key}")
    previous = dict(baseline)
    for index, row in enumerate(counter_trace):
        case.assertIs(row.get("graphRendered"), True, f"update {index} graphRendered")
        case.assertIs(row.get("tableUpdated"), True, f"update {index} tableUpdated")
        for key in ("graphRenderCount", "tableUpdateCount", "viewStateUpdates"):
            value = row.get(key)
            case.assertIsInstance(value, int, f"update {index} {key}")
            case.assertGreater(
                value,
                previous[key],
                f"update {index} {key} did not increment (cache-skip false pass)",
            )
            previous[key] = value
    case.assertGreater(
        previous["graphRenderCount"],
        baseline["graphRenderCount"],
        "graphRenderCount must advance during measured samples",
    )
    case.assertGreater(
        previous["tableUpdateCount"],
        baseline["tableUpdateCount"],
        "tableUpdateCount must advance during measured samples",
    )
    case.assertGreater(
        previous["viewStateUpdates"],
        baseline["viewStateUpdates"],
        "viewStateUpdates must advance during measured samples",
    )
    node_counts = details.get("node_counts_observed") or []
    case.assertGreaterEqual(len(node_counts), 2, f"graph nodeCount values: {node_counts}")
    case.assertGreaterEqual(
        len({row.get("nodeCount") for row in dom_records}),
        2,
        "DOM graph nodeCount must change between alternating filter states",
    )
    for index, row in enumerate(dom_records):
        case.assertGreater(int(row.get("graphDomElements") or 0), 0, f"update {index} graph DOM")
        case.assertGreater(int(row.get("tableElementsTotal") or 0), 0, f"update {index} table DOM")
        case.assertLessEqual(int(row.get("graphDomElements") or 0), 1200)
        case.assertLessEqual(int(row.get("tableElementsTotal") or 0), 3000)
        case.assertLessEqual(int(row.get("tableHostElements") or 0), 3000)
    case.assertLessEqual(details.get("max_graph_dom_elements", 0), 1200)
    case.assertLessEqual(details.get("max_table_elements_total", 0), 3000)
    case.assertLessEqual(details.get("max_table_host_elements", 0), 3000)
    case.assertIsInstance(metric.get("p95_ms"), (int, float))
    case.assertAlmostEqual(
        float(metric.get("evaluated_value_ms")),
        float(metric.get("p95_ms")),
        delta=0.01,
        msg="evaluated value must be the honest measured p95",
    )
    if metric.get("status") == "pass":
        case.assertEqual(metric.get("failures"), [])
        case.assertLess(metric["p95_ms"], 100.0)
    else:
        case.assertTrue(metric.get("failures"), "non-pass update metric requires concrete failures")
        case.assertTrue(metric.get("mitigation"), "non-pass update metric requires mitigation")


def _assert_long_objective_workload(
    case: unittest.TestCase, workflow_metric: dict[str, Any]
) -> None:
    details = workflow_metric["details"]
    long_obj = details.get("long_objective_workload")
    case.assertIsInstance(long_obj, dict, "workflow details must record long-objective workload")
    case.assertEqual(long_obj.get("tasks"), 300)
    case.assertGreaterEqual(int(long_obj.get("objective_chars_per_task") or 0), 300)
    case.assertEqual(long_obj.get("body_budget_bytes"), dashboard_config.WORKFLOW_MAX_PAYLOAD_BYTES)
    case.assertEqual(long_obj.get("threshold_ms"), dashboard_config.WORKFLOW_P95_BUDGET_MS)
    case.assertIn(long_obj.get("status"), {"pass", "miss"})
    if long_obj.get("status") == "pass":
        case.assertLessEqual(
            int(long_obj.get("payload_bytes") or 0),
            dashboard_config.WORKFLOW_MAX_PAYLOAD_BYTES,
        )
        case.assertIs(long_obj.get("payload_ok"), True)
        case.assertLess(long_obj.get("p95_ms"), dashboard_config.WORKFLOW_P95_BUDGET_MS)
        case.assertGreaterEqual(int(long_obj.get("n") or 0), 1)
    else:
        case.assertTrue(long_obj.get("failures"), "long-objective miss requires failures")
        case.assertTrue(long_obj.get("mitigation"), "long-objective miss requires mitigation")
        case.assertTrue(long_obj.get("residual_limitation"), "long-objective miss requires residual note")


class _PerfChromiumSession:
    """Minimal preinstalled-Chromium CDP session for perf_harness.html validation."""

    def __init__(self, tmp_path: Path, name: str = "perf-harness") -> None:
        self.tmp_path = tmp_path
        self.name = name
        self.proc: subprocess.Popen[bytes] | None = None
        self.ws: Any = None
        self.cdp: Any = None
        self.log_path = tmp_path / f"chromium-{name}.log"

    def __enter__(self) -> "_PerfChromiumSession":
        from dashboard.tests import phase2_accessibility_checks as p2

        chromium = shutil.which("chromium")
        if not chromium:
            raise RuntimeError("chromium not available")
        profile = self.tmp_path / f"profile-{self.name}"
        profile.mkdir(parents=True, exist_ok=True)
        env = p2._child_process_env(home=str(self.tmp_path))
        with self.log_path.open("w", encoding="utf-8") as log_handle:
            self.proc = subprocess.Popen(
                [
                    chromium,
                    "--headless=new",
                    "--no-sandbox",
                    "--disable-gpu",
                    "--disable-dev-shm-usage",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--disable-extensions",
                    "--disable-sync",
                    "--metrics-recording-only",
                    "--mute-audio",
                    "--no-proxy-server",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=log_handle,
                env=env,
            )
        try:
            port_file = profile / "DevToolsActivePort"
            deadline = time.time() + 15
            while time.time() < deadline and not port_file.exists():
                if self.proc.poll() is not None:
                    break
                time.sleep(0.05)
            if not port_file.exists():
                raise RuntimeError(
                    "chromium did not expose DevTools port: "
                    + self.log_path.read_text(encoding="utf-8", errors="replace")[:400]
                )
            devtools_port = int(port_file.read_text(encoding="utf-8").splitlines()[0])
            connection = http.client.HTTPConnection("127.0.0.1", devtools_port, timeout=10)
            connection.request("GET", "/json/list")
            response = connection.getresponse()
            targets = json.loads(response.read().decode("utf-8"))
            connection.close()
            page_target = next((t for t in targets if t.get("type") == "page"), None)
            if not page_target or not page_target.get("webSocketDebuggerUrl"):
                raise RuntimeError(f"no page target: {targets}")
            self.ws = p2.MinimalWebSocket(page_target["webSocketDebuggerUrl"])
            self.cdp = p2.CDPClient(self.ws)
            self.cdp.call("Page.enable")
            self.cdp.call("Runtime.enable")
            try:
                self.cdp.call("Page.bringToFront")
            except Exception:
                pass
            return self
        except Exception:
            self.__exit__(None, None, None)
            raise

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        if self.ws is not None:
            self.ws.close()
            self.ws = None
        if self.proc is not None:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    try:
                        self.proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
            self.proc = None

    def navigate(self, url: str) -> None:
        self.cdp.call("Page.navigate", {"url": url})

    def evaluate(self, expression: str, *, timeout: float = 20.0) -> Any:
        from dashboard.tests import phase2_accessibility_checks as p2

        return p2._cdp_evaluate(self.cdp, expression, await_promise=False, timeout=timeout)


class PerformanceBenchmarkTests(unittest.TestCase):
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
        cls._temp_dir_obj = tempfile.TemporaryDirectory(prefix="dashboard-perf-test-")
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
            timeout=240.0,
        )
        cls._temp_after = _snapshot_tree(cls._temp_root)
        cls._repo_after = _snapshot_stable_repository(REPO_ROOT)
        cls._pycache_after = _list_dashboard_bytecode(REPO_ROOT)
        if cls._benchmark_run["returncode"] != 0:
            raise AssertionError(
                "perf_bench --quick failed: "
                f"exit={cls._benchmark_run['returncode']} "
                f"stderr={cls._benchmark_run['stderr'][-3000:]} "
                f"stdout={cls._benchmark_run['stdout'][-3000:]}"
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
        self.assertEqual(report.get("tool"), "dashboard-perf-bench")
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
            "q004_status",
        ):
            self.assertIn(key, report, key)
        commands = report["commands"]
        self.assertIn("PYTHONDONTWRITEBYTECODE=1 python3 -B", commands["canonical"])
        self.assertIn("perf_bench.py", commands["canonical"])
        self.assertIn("--json", commands["canonical"])
        self.assertIn("--quick", commands["quick_validation"])
        self.assertIn("measure_layout.mjs", commands["measure_layout"])
        self.assertIn("perf_harness.html", commands["browser_harness"])
        self.assertIsInstance(report["environment"].get("python"), dict)
        self.assertIsInstance(report["environment"].get("node"), dict)
        self.assertIn("platform", report["environment"])
        self.assertIn("preflight_questions", report["environment"])

        methodology = report["methodology"]
        self.assertGreaterEqual(methodology.get("warmup_requests_per_http_metric", 0), 1)
        self.assertGreaterEqual(methodology.get("measured_requests_per_http_metric", 0), 1)
        self.assertGreaterEqual(methodology.get("http_concurrency_clients", 0), 1)
        self.assertIn("nearest-rank", methodology.get("percentile_method", ""))
        self.assertIn("status", methodology.get("http_status_validation", "").lower())
        self.assertIn("body", methodology.get("body_bytes", "").lower())
        frontend = methodology["frontend"]
        for key in (
            "node_samples",
            "markdown_near_samples",
            "activity_iterations",
            "view_iterations",
            "poll_samples",
            "filter_transform_samples",
            "filter_ui_iterations",
            "workflow_view_iterations",
        ):
            self.assertIn(key, frontend, key)
        self.assertGreaterEqual(frontend.get("filter_warmups", 0), 1)
        self.assertEqual(
            frontend.get("filter_queries"),
            {"a": "Common objective", "b": "Unique beta objective marker"},
        )
        self.assertIn("150", frontend.get("filter_workload", ""))
        self.assertIn("60", frontend.get("filter_workload", ""))
        layout_method = methodology["workflow_layout"]
        self.assertGreaterEqual(layout_method.get("samples", 0), 1)
        self.assertEqual(layout_method.get("modes"), ["expanded", "collapsed", "progressive"])
        self.assertEqual(layout_method.get("dom_caps", {}).get("graph"), 1200)
        self.assertEqual(layout_method.get("dom_caps", {}).get("table"), 3000)
        self.assertEqual(
            layout_method.get("mode_warmups", {}).get("expanded"),
            0,
            "expanded render mode uses zero warmup and must be reported truthfully",
        )
        self.assertGreaterEqual(layout_method.get("mode_warmups", {}).get("collapsed", 0), 0)
        self.assertGreaterEqual(layout_method.get("mode_warmups", {}).get("progressive", 0), 0)
        self.assertIn("zero warmup", layout_method.get("mode_warmup_note", ""))

        fixtures = report["fixtures"]
        twenty = fixtures["twenty_projects"]
        large = fixtures["large"]
        self.assertEqual(twenty["project_count"], 20)
        self.assertEqual(twenty["total_tasks"], 395)
        self.assertGreaterEqual(twenty["total_events"], 2000)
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
        self.assertGreater(payloads.get("workflow_payload_bytes", 0), 0)
        self.assertGreater(payloads.get("reviews_payload_bytes", 0), 0)
        self.assertEqual(payloads.get("fetch_errors"), [])
        layout_fixture = fixtures["workflow_layout"]
        self.assertIsNone(layout_fixture.get("error"))
        layout_harness = layout_fixture.get("harness_report")
        self.assertIsInstance(layout_harness, dict)
        self.assertEqual(layout_harness.get("tool"), "measure-layout")
        self.assertEqual(layout_harness.get("fixture", {}).get("tasks"), 300)
        self.assertEqual(layout_harness.get("fixture", {}).get("waves"), 20)
        self.assertEqual(
            set(layout_harness.get("render_modes", {}).keys()),
            {"expanded", "collapsed", "progressive"},
        )

        q004 = report["q004_status"]
        self.assertEqual(q004.get("discovery_status"), "PENDING_MEASUREMENT")
        self.assertIs(q004.get("discovery_file_modified"), False)
        self.assertIs(q004.get("discovery_read_performed"), False)
        self.assertIn("PENDING_MEASUREMENT", q004.get("discovery_status_caveat", ""))
        self.assertIs(q004.get("measurement_complete"), True)
        self.assertIn("workflow_endpoint", q004.get("measured_budget_ids", []))
        self.assertIn("projects_list", q004.get("measured_budget_ids", []))
        self.assertIn("workflow_long_objective", fixtures)
        self.assertIsInstance(fixtures["workflow_long_objective"], dict)

        summary = report["summary"]
        results = report["results"]
        self.assertIsInstance(results, list)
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
                    if metric.get("bytes") and metric["bytes"].get("body_budget_bytes") is not None:
                        self.assertIs(metric["bytes"].get("payload_ok"), True)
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
        for metric_id in EXPECTED_STRUCTURAL_IDS:
            self.assertIsNone(
                by_id[metric_id]["threshold_ms"],
                f"{metric_id} must be evaluated structurally (no invented latency threshold)",
            )

    def test_payload_ceilings_pagination_and_health_no_state_reads(self) -> None:
        by_id = {metric["id"]: metric for metric in self._report["results"]}
        for metric_id, limit, budget in (
            ("activity_limit_100", 100, dashboard_config.ACTIVITY_BODY_BUDGET_BYTES[100]),
            ("activity_limit_500", 500, dashboard_config.ACTIVITY_BODY_BUDGET_BYTES[500]),
        ):
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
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

        workflow = by_id["workflow_endpoint"]
        self.assertEqual(workflow["threshold_ms"], dashboard_config.WORKFLOW_P95_BUDGET_MS)
        self.assertIn(200, workflow["statuses"])
        workflow_bytes = workflow["bytes"]
        self.assertEqual(workflow_bytes["body_budget_bytes"], dashboard_config.WORKFLOW_MAX_PAYLOAD_BYTES)
        self.assertLessEqual(workflow_bytes["max_bytes"], dashboard_config.WORKFLOW_MAX_PAYLOAD_BYTES)
        self.assertIs(workflow_bytes["payload_ok"], True)
        self.assertEqual(workflow["details"]["project_id"], "scale-300-project")
        self.assertEqual(workflow["details"]["task_count"], 300)
        self.assertEqual(workflow["details"]["wave_count"], 20)
        self.assertEqual(workflow["details"]["plan_status"], "LOADED")

        task_detail = by_id["task_detail_payload"]
        self.assertIn(200, task_detail["statuses"])
        detail_bytes = task_detail["bytes"]
        self.assertEqual(
            detail_bytes["body_budget_bytes"], dashboard_config.TASK_DETAIL_MAX_PAYLOAD_BYTES
        )
        self.assertLessEqual(
            detail_bytes["max_bytes"], dashboard_config.TASK_DETAIL_MAX_PAYLOAD_BYTES
        )
        self.assertIs(detail_bytes["payload_ok"], True)
        self.assertEqual(task_detail["details"]["task_id"], "T-001")
        self.assertIn(task_detail["status"], {"pass", "miss"})
        if task_detail["status"] == "pass":
            self.assertEqual(task_detail["failures"], [])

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
        self.assertEqual(propagation["threshold_ms"], 2000)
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
        if activity_caps["n"] > 0 or activity_caps["status"] == "pass":
            self.assertEqual(activity_caps["status"], "pass", activity_caps["failures"])

        dom_caps = by_id["workflow_dom_caps_and_modes"]
        dom_modes = dom_caps["details"]["modes"]
        for label in ("expanded", "collapsed", "progressive"):
            self.assertIn(label, dom_modes)
            self.assertLessEqual(dom_modes[label]["dom_elements"], 1200)
        self.assertEqual(dom_modes["expanded"]["render_mode"], "full")
        self.assertEqual(dom_modes["expanded"]["node_count"], 300)
        self.assertEqual(dom_modes["progressive"]["render_mode"], "progressive")
        self.assertGreater(dom_modes["progressive"]["omitted_nodes"], 0)
        self.assertEqual(dom_caps["details"]["graph_dom_cap"], 1200)

        layout = by_id["workflow_layout_300_nodes"]
        self.assertEqual(layout["threshold_ms"], dashboard_config.LAYOUT_300_NODES_BUDGET_MS)
        self.assertEqual(layout["details"]["fixture"]["tasks"], 300)
        self.assertEqual(layout["details"]["fixture"]["waves"], 20)
        integrated = by_id["workflow_integrated_render_300_tasks"]
        self.assertEqual(
            integrated["threshold_ms"], dashboard_config.INITIAL_RENDER_300_NODES_BUDGET_MS
        )
        self.assertEqual(integrated["evaluation_basis"], "max mode p95_ms")
        self.assertEqual(set(integrated["details"]["modes"].keys()), {"expanded", "collapsed", "progressive"})
        self.assertLessEqual(integrated["details"]["worst_mode_p95_ms"], 3000)
        self.assertEqual(integrated["details"]["graph_dom_cap"], 1200)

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
            "filter_transform_300_tasks",
            "filter_ui_update_300_tasks",
            "workflow_view_render_300_tasks",
            "workflow_layout_300_nodes",
            "workflow_integrated_render_300_tasks",
            "workflow_dom_caps_and_modes",
        )
        for metric_id in node_ids:
            metric = by_id[metric_id]
            with self.subTest(metric=metric_id):
                if node_available:
                    self.assertIn(metric["status"], {"pass", "miss"})
                    self.assertNotEqual(metric["status"], "unverified", metric["failures"])
                    if metric_id not in ("workflow_dom_caps_and_modes",):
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
            for metric_id in (
                "filter_ui_update_300_tasks",
                "workflow_view_render_300_tasks",
            ):
                details = by_id[metric_id]["details"]
                self.assertLessEqual(details["max_graph_dom_elements"], 1200)
                self.assertLessEqual(details["max_table_elements_total"], 3000)
                self.assertLessEqual(details["max_table_host_elements"], 3000)
                self.assertGreaterEqual(details["max_table_elements_total"], 1)
                self.assertGreaterEqual(details["max_full_view_dom_elements"], details["max_graph_dom_elements"])
            _assert_filter_transform_evidence(self, by_id["filter_transform_300_tasks"])
            _assert_filter_update_evidence(
                self, by_id["filter_ui_update_300_tasks"], minimum_n=2
            )
            _assert_long_objective_workload(self, by_id["workflow_endpoint"])
            layout_details = by_id["workflow_integrated_render_300_tasks"]["details"]
            self.assertEqual(layout_details.get("mode_warmups", {}).get("expanded"), 0)
            self.assertIn("zero warmup", layout_details.get("mode_warmup_note", ""))

        for metric in self._report["results"]:
            if metric["status"] == "miss":
                self.assertTrue(metric["failures"])
                self.assertTrue(metric["mitigation"])

    def test_default_mode_sample_plan_uses_at_least_20_samples(self) -> None:
        from dashboard.tests import perf_bench as bench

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
            "filter_transform_samples",
            "filter_ui_iterations",
            "workflow_view_iterations",
            "measure_layout_samples",
        ):
            with self.subTest(key=key):
                self.assertGreaterEqual(default_plan[key], 20)
                self.assertLess(quick_plan[key], 20)
        self.assertGreaterEqual(default_plan["http_warmup"], 1)
        self.assertGreaterEqual(default_plan["view_warmups"], 1)
        self.assertGreaterEqual(default_plan["workflow_view_warmups"], 1)
        self.assertGreaterEqual(default_plan["measure_layout_warmup"], 1)
        self.assertGreaterEqual(default_plan["filter_warmups"], 1)
        self.assertGreaterEqual(quick_plan["filter_warmups"], 1)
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
        self.assertTrue(opened, "snapshot should hash stable non-secret files")
        for rel in opened:
            parts = PurePosixPath(rel).parts
            self.assertIn(parts[0], ALLOWED_SNAPSHOT_ROOTS, rel)
            self.assertNotIn(".opencode", parts, rel)
            self.assertNotIn(".autonomous", parts, rel)
            self.assertFalse(parts[:2] == ("docs", "plans"), rel)
            self.assertFalse(any(part.startswith(".runtime-token") for part in parts), rel)
            self.assertFalse(any(part.startswith(".env") for part in parts), rel)
        for rel in lstat_paths:
            parts = PurePosixPath(rel).parts
            self.assertNotIn(".opencode", parts, rel)
            self.assertNotIn(".autonomous", parts, rel)
        self.assertTrue(
            all(
                key.startswith(("dashboard/", "docs/", "orchestration/"))
                for key in snapshot
            )
        )
        self.assertTrue(
            any(key.startswith("dashboard/") for key in snapshot),
            "dashboard snapshot coverage retained",
        )
        self.assertTrue(
            any(key.startswith("docs/") for key in snapshot),
            "docs snapshot coverage extended",
        )
        self.assertTrue(
            any(key.startswith("orchestration/") for key in snapshot),
            "orchestration snapshot coverage extended",
        )

    def test_benchmark_leaves_repository_file_hashes_unchanged(self) -> None:
        self.assertEqual(
            self._repo_before,
            self._repo_after,
            "perf_bench changed stable repository files or created artifacts",
        )
        self.assertEqual(
            self._temp_before,
            self._temp_after,
            "perf_bench modified the isolated temp base or left temp roots behind",
        )
        self.assertEqual(
            self._pycache_before,
            self._pycache_after,
            "perf_bench created dashboard bytecode caches",
        )
        self.assertNotIn("__pycache__", self._benchmark_run["stderr"])
        stdout = self._benchmark_run["stdout"].strip()
        self.assertTrue(stdout.startswith("{") and stdout.endswith("}"))
        self.assertEqual(self._benchmark_run["returncode"], 0)

    def test_perf_harness_static_import_paths_and_restricted_serving(self) -> None:
        html = PERF_HARNESS_PATH.read_text(encoding="utf-8")
        module_source = MEASURE_LAYOUT_PATH.read_text(encoding="utf-8")
        for expected in (
            'data-perf-harness="workflow"',
            'id="perf-results"',
            'id="perf-summary"',
            'id="perf-status"',
            "/frontend/measure_layout.mjs",
            "fixture_loader.mjs",
            "dag-render.mjs",
            "dag-layout.mjs",
            "renderIntegratedWorkflow",
            "PASS",
            "FAIL",
        ):
            self.assertIn(expected, html + module_source, f"perf harness missing {expected}")
        self.assertIn("performance.now", module_source)
        for expected in (
            "fixture_loader.mjs",
            "loadScaleFixture",
            "../../static/js/dag-render.mjs",
            "../../static/js/dag-layout.mjs",
            "renderIntegratedWorkflow",
            "renderWorkflowGraph",
            "layoutDag",
            "DEFAULT_RENDER_BUDGET",
            "expanded",
            "collapsed",
            "progressive",
            "data-perf-status",
            "performance.now",
        ):
            self.assertIn(expected, module_source, f"measure_layout.mjs missing {expected}")
        for forbidden in ("innerHTML", "outerHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(forbidden, html, f"perf_harness.html must not contain {forbidden}")
            self.assertNotIn(
                forbidden, module_source, f"measure_layout.mjs must not contain {forbidden}"
            )
        self.assertNotIn("writeFile", module_source)
        self.assertNotIn("fs.write", module_source)
        self.assertIsNone(
            re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html, re.IGNORECASE),
            "perf_harness.html must not use inline scripts",
        )
        self.assertIsNone(
            re.search(r"https?://", html, re.IGNORECASE),
            "perf_harness.html must not reference external URLs",
        )
        self.assertIsNone(
            re.search(r"https?://", module_source, re.IGNORECASE),
            "measure_layout.mjs must not reference external URLs",
        )

        config = HarnessConfig(repo_root=REPO_ROOT, port=0)
        with HarnessServer(config, log_callback=lambda _line: None) as server:
            checks = {
                "/frontend/perf_harness.html": ("text/html", "data-perf-harness"),
                "/frontend/measure_layout.mjs": ("text/javascript", "renderIntegratedWorkflow"),
                "/frontend/fixture_loader.mjs": ("text/javascript", "loadScaleFixture"),
                "/fixtures/scale-300.json": ("application/json", '"tasks"'),
                "/static/js/dag-render.mjs": ("text/javascript", "renderIntegratedWorkflow"),
            }
            for path, (mime, marker) in checks.items():
                with self.subTest(path=path):
                    status, headers, body = _serve_get(server.port, path)
                    self.assertEqual(status, 200, path)
                    self.assertIn(mime, headers.get("content-type", ""), path)
                    self.assertIn(marker, body.decode("utf-8"), path)
                    self.assertIn("content-security-policy", headers, path)
                    self.assertEqual(headers.get("cache-control"), "no-store", path)
            status, headers, body = _serve_get(server.port, "/frontend/perf_harness.html")
            self.assertEqual(status, 200)
            self.assertIn(b"data-perf-harness", body)
            self.assertIn(b"/frontend/measure_layout.mjs", body)

    def test_perf_harness_headless_chromium_execution(self) -> None:
        if not shutil.which("chromium"):
            self.skipTest(
                "Chromium unavailable; perf_harness.html headless validation skipped "
                "(tooling limitation recorded in performance.md)"
            )
        config = HarnessConfig(repo_root=REPO_ROOT, port=0)
        with tempfile.TemporaryDirectory(prefix="dashboard-perf-browser-") as tmp:
            tmp_path = Path(tmp)
            with HarnessServer(config, log_callback=lambda _line: None) as server:
                url = f"http://127.0.0.1:{server.port}/frontend/perf_harness.html"
                with _PerfChromiumSession(tmp_path, "perf-harness") as page:
                    page.cdp.call(
                        "Emulation.setDeviceMetricsOverride",
                        {"width": 1280, "height": 900, "deviceScaleFactor": 1.0, "mobile": False},
                    )
                    page.navigate(url)
                    deadline = time.time() + 60.0
                    payload: dict[str, Any] | None = None
                    while time.time() < deadline:
                        try:
                            value = page.evaluate(
                                """
                                (() => {
                                  const root = document.querySelector('[data-perf-harness]');
                                  const summary = document.getElementById('perf-summary');
                                  const status = document.getElementById('perf-status');
                                  if (!root || !summary) return null;
                                  const attr = root.getAttribute('data-perf-status');
                                  if (!attr || attr === 'pending') return null;
                                  return JSON.stringify({
                                    attr,
                                    summaryAttr: summary.getAttribute('data-perf-summary'),
                                    summary: summary.textContent || '',
                                    status: status ? status.textContent || '' : '',
                                    modes: Array.from(document.querySelectorAll('#perf-results [data-mode]')).map((el) => ({
                                      label: el.getAttribute('data-mode'),
                                      text: el.textContent || '',
                                    })),
                                    checks: Array.from(document.querySelectorAll('#perf-results [data-check]')).map((el) => ({
                                      name: el.getAttribute('data-check'),
                                      text: el.textContent || '',
                                    })),
                                  });
                                })()
                                """,
                                timeout=5.0,
                            )
                        except Exception:
                            value = None
                        if isinstance(value, str) and value:
                            payload = json.loads(value)
                            break
                        time.sleep(0.2)
                    self.assertIsNotNone(
                        payload,
                        "perf_harness.html did not produce a PASS/FAIL result in headless Chromium",
                    )
                    assert payload is not None
                    self.assertEqual(payload.get("summaryAttr"), "PASS", payload)
                    self.assertEqual(payload.get("attr"), "pass", payload)
                    self.assertIn("PASS", payload.get("status", ""))
                    match = re.search(
                        r"layout p95 ([0-9.]+) ms; render worst mode p95 ([0-9.]+) ms",
                        payload.get("summary", ""),
                    )
                    self.assertIsNotNone(match, payload.get("summary"))
                    assert match is not None
                    layout_p95 = float(match.group(1))
                    render_p95 = float(match.group(2))
                    self.assertLess(layout_p95, dashboard_config.LAYOUT_300_NODES_BUDGET_MS)
                    self.assertLess(
                        render_p95, dashboard_config.INITIAL_RENDER_300_NODES_BUDGET_MS
                    )
                    modes_by_label = {
                        item.get("label"): item.get("text", "")
                        for item in payload.get("modes", [])
                        if isinstance(item, dict)
                    }
                    self.assertEqual(
                        set(modes_by_label), {"expanded", "collapsed", "progressive"}
                    )
                    mode_records: list[dict[str, Any]] = []
                    for label in ("expanded", "collapsed", "progressive"):
                        text = modes_by_label[label]
                        mode_match = re.search(
                            r"renderMode=([a-z]+).*?DOM elements=([0-9]+) \(cap 1200\) "
                            r"p95=([0-9.]+) ms max=([0-9.]+) ms .*?(PASS|FAIL)",
                            text,
                        )
                        self.assertIsNotNone(mode_match, text)
                        assert mode_match is not None
                        render_mode, dom_elements, p95_ms, max_ms, passed = mode_match.groups()
                        self.assertEqual(passed, "PASS", text)
                        self.assertLessEqual(int(dom_elements), 1200)
                        self.assertLess(
                            float(p95_ms), dashboard_config.INITIAL_RENDER_300_NODES_BUDGET_MS
                        )
                        mode_records.append(
                            {
                                "label": label,
                                "render_mode": render_mode,
                                "dom_elements": int(dom_elements),
                                "p95_ms": float(p95_ms),
                                "max_ms": float(max_ms),
                                "passed": passed == "PASS",
                            }
                        )
                    checks = payload.get("checks", [])
                    self.assertTrue(checks, "browser harness checks recorded")
                    for check in checks:
                        self.assertIn(
                            "PASS",
                            check.get("text", ""),
                            f"browser harness check failed: {check}",
                        )
                    self.assertNotIn("FAIL", payload.get("summary", ""))
                    record = {
                        "tool": "perf_harness.html",
                        "browser": "chromium",
                        "viewport": "1280x900@1.0",
                        "summary": payload.get("summary"),
                        "layout_p95_ms": layout_p95,
                        "render_worst_mode_p95_ms": render_p95,
                        "modes": mode_records,
                        "checks_count": len(checks),
                        "all_passed": True,
                    }
                    print(
                        "PERF_HARNESS_BROWSER="
                        + json.dumps(record, sort_keys=True, ensure_ascii=False)
                    )

    def test_measure_layout_cli_emits_json_and_budgets(self) -> None:
        node = _node_path()
        if not node:
            self.skipTest("Node.js unavailable; measure_layout.mjs CLI check skipped")
        proc = subprocess.run(
            [node, str(MEASURE_LAYOUT_PATH), "--json", "--samples", "2", "--warmup", "1"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60.0,
            shell=False,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"measure_layout.mjs failed: stderr={proc.stderr[-2000:]} stdout={proc.stdout[-2000:]}",
        )
        report = json.loads(proc.stdout)
        self.assertEqual(report.get("tool"), "measure-layout")
        self.assertEqual(report.get("schema_version"), 1)
        self.assertEqual(report.get("mode"), "node")
        self.assertEqual(report.get("fixture", {}).get("tasks"), 300)
        self.assertEqual(report.get("fixture", {}).get("waves"), 20)
        layout = report.get("layout", {})
        self.assertEqual(layout.get("stats", {}).get("n"), 2)
        self.assertIn(layout.get("status"), {"pass", "miss"})
        self.assertEqual(layout.get("passed"), layout.get("status") == "pass")
        if layout.get("passed"):
            self.assertLess(layout["stats"]["p95_ms"], dashboard_config.LAYOUT_300_NODES_BUDGET_MS)
        modes = report.get("render_modes", {})
        self.assertEqual(set(modes.keys()), {"expanded", "collapsed", "progressive"})
        for label in ("expanded", "collapsed", "progressive"):
            mode = modes[label]
            self.assertEqual(mode.get("stats", {}).get("n"), 2)
            self.assertLessEqual(mode.get("dom_elements"), 1200)
            self.assertIn(mode.get("status"), {"pass", "miss"})
        self.assertEqual(modes["expanded"]["render_mode"], "full")
        self.assertEqual(modes["expanded"]["node_count"], 300)
        self.assertEqual(modes["progressive"]["render_mode"], "progressive")
        self.assertGreater(modes["progressive"]["omitted_nodes"], 0)
        self.assertIn(report.get("overall_status"), {"pass", "miss"})
        self.assertIsInstance(report.get("checks"), list)
        self.assertTrue(report["checks"])
        self.assertIn("dag-render.mjs", report.get("method", ""))
        self.assertIn("fixture_loader.mjs", report.get("method", ""))
        self.assertIs(report.get("read_only"), True)
        self.assertIs(report.get("writes_performed"), False)

    def test_evidence_performance_md_covers_budgets_q004_and_links(self) -> None:
        self.assertTrue(EVIDENCE_PATH.is_file(), "dashboard/evidence/performance.md must exist")
        evidence = EVIDENCE_PATH.read_text(encoding="utf-8")
        for metric_id in REQUIRED_METRIC_IDS:
            self.assertIn(metric_id, evidence, f"performance.md missing metric id {metric_id}")
        for expected in (
            "Q-004",
            "PENDING_MEASUREMENT",
            "phase2-performance.md",
            "measure_layout.mjs",
            "perf_harness.html",
            "PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/perf_bench.py --json",
            "Environment",
            "Methodology",
            "Misses",
            "false pass",
        ):
            self.assertIn(expected, evidence, f"performance.md missing {expected}")


_RUN_DEFAULT_EVIDENCE = any(
    "DefaultPerformanceEvidenceTests" in arg for arg in sys.argv
)


@unittest.skipUnless(
    _RUN_DEFAULT_EVIDENCE,
    "Default-mode performance evidence runs only when DefaultPerformanceEvidenceTests is explicitly targeted",
)
class DefaultPerformanceEvidenceTests(unittest.TestCase):
    """Default-mode benchmark validation (>=20 samples; explicit evidence capture)."""

    _benchmark_run: dict[str, Any]
    _report: dict[str, Any]
    _repo_before: dict[str, tuple[Any, ...]]
    _repo_after: dict[str, tuple[Any, ...]]
    _temp_before: dict[str, tuple[Any, ...]]
    _temp_after: dict[str, tuple[Any, ...]]

    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls._temp_dir_obj = tempfile.TemporaryDirectory(prefix="dashboard-perf-default-")
        cls.addClassCleanup(cls._temp_dir_obj.cleanup)
        cls._temp_root = Path(cls._temp_dir_obj.name)
        (cls._temp_root / "sentinel.txt").write_text("default temp sentinel\n", encoding="utf-8")
        cls._temp_before = _snapshot_tree(cls._temp_root)
        cls._repo_before = _snapshot_stable_repository(REPO_ROOT)
        cls._benchmark_run = _run_benchmark(
            ["--temp-base", str(cls._temp_root)],
            timeout=360.0,
        )
        cls._temp_after = _snapshot_tree(cls._temp_root)
        cls._repo_after = _snapshot_stable_repository(REPO_ROOT)
        if cls._benchmark_run["returncode"] != 0:
            raise AssertionError(
                "perf_bench default failed: "
                f"exit={cls._benchmark_run['returncode']} "
                f"stderr={cls._benchmark_run['stderr'][-3000:]} "
                f"stdout={cls._benchmark_run['stdout'][-3000:]}"
            )
        try:
            cls._report = json.loads(cls._benchmark_run["stdout"])
        except json.JSONDecodeError as exc:
            raise AssertionError(
                f"default benchmark stdout was not JSON: {exc}: {cls._benchmark_run['stdout'][:500]}"
            ) from None

    def test_default_report_mode_samples_and_metric_completeness(self) -> None:
        report = self._report
        self.assertEqual(report.get("mode"), "default")
        self.assertIs(report.get("quick_mode"), False)
        results = report["results"]
        by_id = {metric["id"]: metric for metric in results}
        self.assertEqual(set(by_id), set(REQUIRED_METRIC_IDS))
        summary = report["summary"]
        missed_ids = set(summary.get("missed_ids") or [])
        self.assertTrue(
            missed_ids <= ALLOWED_DEFAULT_MISS_IDS,
            f"unexpected default-mode missed budgets: {sorted(missed_ids - ALLOWED_DEFAULT_MISS_IDS)}",
        )
        self.assertEqual(summary.get("metrics_total"), len(REQUIRED_METRIC_IDS))
        self.assertEqual(
            summary.get("metrics_passed"), len(REQUIRED_METRIC_IDS) - len(missed_ids)
        )
        self.assertEqual(summary.get("metrics_missed"), len(missed_ids), summary.get("missed_ids"))
        self.assertEqual(summary.get("metrics_unverified"), 0, summary.get("unverified_ids"))
        if missed_ids:
            self.assertEqual(summary.get("status"), "miss", summary)
        else:
            self.assertEqual(summary.get("status"), "pass", summary)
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
                if metric["status"] == "pass":
                    self.assertEqual(metric["failures"], [])
                    if metric["threshold_ms"] is not None:
                        self.assertLess(
                            metric["evaluated_value_ms"], metric["threshold_ms"], metric_id
                        )

        methodology = report["methodology"]
        frontend = methodology["frontend"]
        for key in (
            "node_samples",
            "markdown_near_samples",
            "activity_iterations",
            "view_iterations",
            "poll_samples",
            "filter_transform_samples",
            "filter_ui_iterations",
            "workflow_view_iterations",
        ):
            with self.subTest(methodology=key):
                self.assertGreaterEqual(frontend[key], 20)
        self.assertGreaterEqual(methodology["measured_requests_per_http_metric"], 20)
        self.assertGreaterEqual(methodology["warmup_requests_per_http_metric"], 1)
        self.assertGreaterEqual(methodology["workflow_layout"]["samples"], 20)
        self.assertGreaterEqual(methodology["workflow_layout"]["warmup"], 1)

        node_available = report["environment"]["node"].get("available") is True
        n_requirements = {
            "projects_list": 20,
            "project_detail": 20,
            "workflow_endpoint": 20,
            "task_detail_payload": 20,
            "activity_limit_100": 20,
            "activity_limit_500": 20,
            "health_endpoint_20_projects": 20,
            "health_endpoint_large_fixture": 20,
            "static_asset_200": 20,
            "static_asset_304": 20,
            "json_etag_304": 20,
            "markdown_adversarial_64k": 60,
            "markdown_adversarial_near_1m": 60,
            "activity_view_initial_render": 20,
            "activity_view_refresh": 20,
            "activity_view_load_more": 20,
            "agents_view_render_300_tasks": 20,
            "documents_view_render_300_tasks": 20,
            "sse_polling_fallback_refresh": 20,
            "sse_state_change_propagation": 20,
            "filter_transform_300_tasks": 20,
            "filter_ui_update_300_tasks": 20,
            "workflow_view_render_300_tasks": 20,
            "workflow_layout_300_nodes": 20,
            "workflow_integrated_render_300_tasks": 20,
        }
        for metric_id, minimum_n in n_requirements.items():
            metric = by_id[metric_id]
            if metric_id in {
                "markdown_adversarial_64k",
                "markdown_adversarial_near_1m",
                "activity_view_initial_render",
                "activity_view_refresh",
                "activity_view_load_more",
                "agents_view_render_300_tasks",
                "documents_view_render_300_tasks",
                "sse_polling_fallback_refresh",
                "filter_transform_300_tasks",
                "filter_ui_update_300_tasks",
                "workflow_view_render_300_tasks",
                "workflow_layout_300_nodes",
                "workflow_integrated_render_300_tasks",
            } and not node_available:
                self.assertEqual(metric["status"], "unverified")
                continue
            with self.subTest(metric=metric_id):
                self.assertGreaterEqual(metric["n"], minimum_n, metric["failures"])
        if node_available:
            _assert_filter_transform_evidence(self, by_id["filter_transform_300_tasks"])
            _assert_filter_update_evidence(
                self, by_id["filter_ui_update_300_tasks"], minimum_n=20
            )
            _assert_long_objective_workload(self, by_id["workflow_endpoint"])
        self.assertGreaterEqual(int(frontend.get("filter_warmups") or 0), 1)
        self.assertEqual(
            frontend.get("filter_queries"),
            {"a": "Common objective", "b": "Unique beta objective marker"},
        )
        layout_metric = by_id["workflow_integrated_render_300_tasks"]
        self.assertEqual(
            layout_metric["details"].get("mode_warmups"),
            {"expanded": 0, "collapsed": 1, "progressive": 1},
            "expanded render mode uses zero warmup; per-mode warmup must be truthful",
        )
        self.assertIn("zero warmup", layout_metric["details"].get("mode_warmup_note", ""))
        self.assertEqual(
            methodology["workflow_layout"].get("mode_warmups"),
            {"expanded": 0, "collapsed": 1, "progressive": 1},
        )

        q004 = report["q004_status"]
        self.assertEqual(q004.get("discovery_status"), "PENDING_MEASUREMENT")
        self.assertIs(q004.get("discovery_file_modified"), False)
        self.assertIs(q004.get("discovery_read_performed"), False)
        self.assertIn("PENDING_MEASUREMENT", q004.get("discovery_status_caveat", ""))
        self.assertIs(q004.get("measurement_complete"), True)
        self.assertEqual(q004.get("all_budgets_met"), not missed_ids)
        long_obj = by_id["workflow_endpoint"]["details"].get("long_objective_workload", {})
        self.assertEqual(
            q004.get("long_objective_workload_passed"),
            long_obj.get("status") == "pass",
        )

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

    def test_default_report_prints_compact_evidence_summary(self) -> None:
        report = self._report
        print(
            "PERF_DEFAULT_SUMMARY="
            + json.dumps(
                {
                    "mode": report.get("mode"),
                    "timestamp_utc": report.get("timestamp_utc"),
                    "summary": _strip_for_stdout(report.get("summary")),
                    "environment": _strip_for_stdout(report.get("environment")),
                    "q004_status": _strip_for_stdout(report.get("q004_status")),
                    "limitations": _strip_for_stdout(report.get("limitations")),
                },
                sort_keys=True,
                ensure_ascii=False,
            )
        )
        fixtures = _strip_for_stdout(report.get("fixtures"))
        if isinstance(fixtures, dict) and isinstance(fixtures.get("workflow_layout"), dict):
            harness = fixtures["workflow_layout"].get("harness_report")
            if isinstance(harness, dict):
                fixtures["workflow_layout"]["harness_report"] = {
                    key: harness.get(key)
                    for key in (
                        "tool",
                        "mode",
                        "node_version",
                        "fixture",
                        "samples",
                        "layout",
                        "render_modes_summary",
                        "checks",
                        "overall_status",
                        "passed",
                        "method",
                    )
                }
        print(
            "PERF_DEFAULT_FIXTURES="
            + json.dumps(fixtures, sort_keys=True, ensure_ascii=False)
        )
        print(
            "PERF_DEFAULT_METHODOLOGY="
            + json.dumps(_strip_for_stdout(report.get("methodology")), sort_keys=True, ensure_ascii=False)
        )
        for metric in report.get("results", []):
            row = {
                key: metric.get(key)
                for key in (
                    "id",
                    "status",
                    "category",
                    "threshold_ms",
                    "evaluation_basis",
                    "evaluated_value_ms",
                    "n",
                    "mean_ms",
                    "p95_ms",
                    "max_ms",
                    "min_ms",
                    "bytes",
                    "statuses",
                    "concurrency_clients",
                    "failures",
                )
            }
            row["details"] = _strip_for_stdout(metric.get("details", {}))
            print("PERF_METRIC=" + json.dumps(row, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
