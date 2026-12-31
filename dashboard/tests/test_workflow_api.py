"""Tests for Phase 3 workflow, task-detail and review-gate read models (T-023).

Coverage:
* Workflow canonical parity against fixture state/config/gates/freshness:
  nodes/edges/wave edges/waves/wave_order/current wave/agent assignments/
  freshness summary/revision; missing dependencies never fabricate edges;
  no-plan documented empty state; deterministic output; query rejection.
* Task detail full FR-013 field coverage, computed dependencies/dependents,
  freshness state/reason/evidence timestamp with injected clock, scoped related
  reviews/findings matching the shared index, payload budget, redaction
  canaries, malformed/traversal/unknown task ids 400/404 without file access.
* Reviews list filters/400/404, exact ReviewRecord/FindingRecord fields,
  gate scopes across plan versions/wave generations/final rounds, effective
  open blocking finding parity with ``dashboard.gates``/orchctl semantics,
  no-plan empty reviews, redaction canaries.
* Indexed O(T+H+R) scale behavior on the 300-task/20-wave/2000-event fixture:
  exact parity with the checked-in canonical scale fixture, copied real
  orchctl validation, payload budget, no per-node full-history scan proven by
  operation-count instrumentation.
"""
from __future__ import annotations

import ast
import atexit
import hashlib
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

# Restricted test shells may reject `PYTHONDONTWRITEBYTECODE=1 python3 -B`;
# prevent this process from writing bytecode for remaining dashboard imports
# and remove only dashboard bytecode caches created during this process.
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

from dashboard import (  # noqa: E402
    freshness,
    gates,
    paths,
    redaction,
    store,
    workflow,
)
from dashboard.config import (  # noqa: E402
    FINDING_FIELDS,
    REVIEW_FIELDS,
    REVIEW_QUERY_PARAMS,
    TASK_DETAIL_FIELDS,
    TASK_DETAIL_MAX_PAYLOAD_BYTES,
    WORKFLOW_MAX_PAYLOAD_BYTES,
    DashboardConfig,
)
from dashboard.errors import DashboardError  # noqa: E402
from dashboard.tests import fixtures  # noqa: E402

FIXED_NOW = datetime(2026, 12, 30, 12, 5, 0, tzinfo=timezone.utc)
FIXED_NOW_ISO = "2026-12-30T12:05:00+00:00"
CANARY_SES = "ses_CANARY_workflow_123"
CANARY_PLAIN = "plain-canary-workflow-session-456"
CANARY_SOURCE = "plain-canary-workflow-source-789"
CANARY_TOKEN = "d" * 64
CANARY_TOKEN_HASH = "e" * 64
RAW_RESULT_MARKER = "RAW-RESULT-ONLY-CANARY-DO-NOT-READ"


def make_config(root: Path, clock: Any = None) -> DashboardConfig:
    return DashboardConfig(
        data_root=root,
        static_root=root / "dashboard" / "static",
        clock=clock or (lambda: FIXED_NOW),
        port=0,
    )


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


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
                result[rel] = (
                    "file",
                    digest,
                    st.st_mode & 0o777,
                    st.st_mtime_ns,
                    st.st_size,
                )
    return result


def expected_dependents(tasks: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    dependents: dict[str, list[str]] = {tid: [] for tid in tasks}
    for tid, task in tasks.items():
        for dep in task.get("depends_on") or []:
            if dep in dependents:
                dependents[dep].append(tid)
    for values in dependents.values():
        values.sort()
    return dependents


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value)


class WorkflowCanonicalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="workflow-healthy-")
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.pid = cls.info.project_id
        cls.state = cls.info.state
        cls.config = fixtures.read_json(cls.info.config_path)
        cls.snapshot = store.load_snapshot(cls.cfg, cls.pid)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_workflow_matches_canonical_state_config_gates_freshness_and_revision(self) -> None:
        data = workflow.build_workflow_data(self.cfg, self.pid)
        self.assertEqual(set(data), set(workflow.WORKFLOW_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.pid)
        self.assertEqual(data["stage"], self.state["stage"])
        self.assertEqual(data["plan_version"], self.state["plan_version"])
        self.assertEqual(data["approved_plan_version"], self.state["approved_plan_version"])
        self.assertEqual(data["current_wave"], self.state["current_wave"])
        self.assertIs(data["has_plan"], True)
        self.assertEqual(data["plan_status"], "LOADED")
        self.assertIsNone(data["empty_message"])
        self.assertEqual(data["wave_order"], self.state["wave_order"])
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.WORKFLOW_AUTHORITY_NOTE)

        tasks = self.state["tasks"]
        waves = self.state["waves"]
        dependents = expected_dependents(tasks)
        plan_objectives = {
            item["id"]: item.get("objective")
            for item in self.state["plan"]["tasks"]
        }
        gate_summaries = gates.summarize_gates(self.state, self.config)
        required_dims = gates.required_dimensions(self.config, gates.SCOPE_EXECUTION)

        nodes = data["nodes"]
        self.assertEqual([node["id"] for node in nodes], sorted(tasks))
        self.assertEqual(len(nodes), len(tasks))
        self.assertIn("objective", workflow.WORKFLOW_NODE_FIELDS)
        for node in nodes:
            self.assertEqual(set(node), set(workflow.WORKFLOW_NODE_FIELDS))
            tid = node["id"]
            task = tasks[tid]
            self.assertEqual(node["title"], task["title"])
            self.assertEqual(node["objective"], task["objective"])
            self.assertEqual(node["objective"], plan_objectives[tid])
            self.assertEqual(node["wave"], task["wave"])
            self.assertEqual(node["status"], task["status"])
            self.assertEqual(node["agent_profile"], task["agent_profile"])
            self.assertEqual(node["agent"], task["agent"])
            self.assertEqual(node["assignment_override"], task["assignment_override"])
            self.assertEqual(node["model"], task["model"])
            self.assertEqual(node["model_lock_version"], task["model_lock_version"])
            self.assertEqual(node["model_verification"], task["model_verification"])
            self.assertEqual(node["complexity"], task["complexity"])
            self.assertEqual(node["risk"], task["risk"])
            self.assertEqual(node["owned_paths"], task["owned_paths"])
            self.assertEqual(node["depends_on"], sorted(task["depends_on"]))
            self.assertEqual(node["dependents"], dependents[tid])
            self.assertEqual(node["testing_required"], task["testing_required"])
            self.assertEqual(node["review_required"], task["review_required"])
            self.assertEqual(node["attempts"], task["attempts"])
            self.assertEqual(node["started_at"], task["started_at"])
            self.assertEqual(node["completed_at"], task["completed_at"])
            expected_freshness = freshness.classify_freshness(
                self.snapshot,
                task,
                self.snapshot.index,
                now=FIXED_NOW,
                gate_summary=gate_summaries,
            )
            self.assertEqual(node["freshness"], expected_freshness)
            expected_gate = gates.execution_gate_summary(
                self.state, task["wave"], self.config
            )
            self.assertEqual(
                node["review_gate_summary"],
                {
                    "wave_id": task["wave"],
                    "gate_status": expected_gate["gate_status"],
                    "required_dimensions": expected_gate["required_dimensions"],
                    "missing_dimensions": expected_gate["missing_dimensions"],
                    "failed_dimensions": expected_gate["failed_dimensions"],
                    "effective_open_blocking_findings_count": expected_gate[
                        "effective_open_blocking_findings_count"
                    ],
                },
            )

        expected_edges = sorted(
            (
                {
                    "id": f"task_dependency:{dep}->{tid}",
                    "source": dep,
                    "target": tid,
                    "kind": "task_dependency",
                }
                for tid, task in tasks.items()
                for dep in task["depends_on"]
                if dep in tasks
            ),
            key=lambda item: (item["source"], item["target"]),
        )
        self.assertEqual(data["edges"], expected_edges)

        expected_wave_edges = sorted(
            (
                {"source": dep, "target": wid, "kind": "wave_dependency"}
                for wid, wave in waves.items()
                for dep in wave["depends_on"]
                if dep in waves
            ),
            key=lambda item: (item["source"], item["target"]),
        )
        self.assertEqual(data["wave_edges"], expected_wave_edges)

        plan_waves = {item["id"]: item for item in self.state["plan"]["waves"]}
        self.assertEqual([wave["id"] for wave in data["waves"]], self.state["wave_order"])
        for wave_obj in data["waves"]:
            self.assertEqual(set(wave_obj), set(workflow.WAVE_OBJECT_FIELDS))
            wid = wave_obj["id"]
            wave = waves[wid]
            self.assertEqual(wave_obj["objective"], wave["objective"])
            self.assertEqual(wave_obj["status"], wave["status"])
            self.assertEqual(wave_obj["depends_on"], wave["depends_on"])
            self.assertEqual(wave_obj["task_ids"], wave["tasks"])
            self.assertEqual(wave_obj["generation"], wave["generation"])
            self.assertEqual(wave_obj["plan_review_gates"], plan_waves[wid]["review_gates"])
            self.assertEqual(wave_obj["required_dimensions"], required_dims)
            self.assertEqual(wave_obj["is_current"], wid == self.state["current_wave"])
            self.assertEqual(wave_obj["started_at"], wave["started_at"])
            self.assertEqual(wave_obj["accepted_at"], wave["accepted_at"])
            expected_wave_gate = redaction.redact(
                gates.execution_gate_summary(self.state, wid, self.config),
                data_root=self.root,
            )
            self.assertEqual(wave_obj["gate_summary"], expected_wave_gate)
            self.assertEqual(
                wave_obj["agent_assignment_summary"],
                self._expected_wave_agent_summary(wid),
            )

        expected_assignments = [
            {
                "task_id": tid,
                "wave": tasks[tid]["wave"],
                "agent_profile": tasks[tid]["agent_profile"],
                "agent": tasks[tid]["agent"],
                "assignment_override": tasks[tid]["assignment_override"],
                "model": tasks[tid]["model"],
                "model_lock_version": tasks[tid]["model_lock_version"],
                "model_verification": tasks[tid]["model_verification"],
                "status": tasks[tid]["status"],
            }
            for tid in sorted(tasks)
        ]
        self.assertEqual(data["agent_assignments"], expected_assignments)
        for item in data["agent_assignments"]:
            self.assertEqual(set(item), set(workflow.AGENT_ASSIGNMENT_FIELDS))

        expected_summary = freshness.summarize_freshness(
            self.snapshot, now=FIXED_NOW
        )
        self.assertEqual(data["freshness_summary"], expected_summary)

        response = workflow.build_workflow_response(self.cfg, self.pid)
        self.assertEqual(
            set(response), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(response["ok"], True)
        self.assertIsNone(response["error"])
        self.assertEqual(response["revision"], self.snapshot.revision)
        self.assertEqual(response["revision"], store.compute_revision(self.info.state_path.read_bytes()))
        self.assertEqual(response["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(response["data"], data)
        self.assertEqual(json.dumps(data, sort_keys=True), json.dumps(
            workflow.build_workflow_data(self.cfg, self.pid), sort_keys=True
        ))

    def _expected_wave_agent_summary(self, wave_id: str) -> dict[str, Any]:
        by_agent: dict[str, int] = {}
        by_profile: dict[str, int] = {}
        overrides = 0
        for task in self.state["tasks"].values():
            if task["wave"] != wave_id:
                continue
            profile = task["agent_profile"]
            agent = task["agent"]
            by_profile[profile] = by_profile.get(profile, 0) + 1
            if agent is not None:
                by_agent[agent] = by_agent.get(agent, 0) + 1
            if agent is not None and agent != profile:
                overrides += 1
        return {
            "by_agent": {key: by_agent[key] for key in sorted(by_agent)},
            "by_profile": {key: by_profile[key] for key in sorted(by_profile)},
            "overrides": overrides,
        }

    def test_workflow_missing_dependencies_and_wave_dependencies_not_fabricated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = fixtures.read_json(state_path)
            state["tasks"]["T-001"]["depends_on"] = ["T-999"]
            state["waves"]["W1"]["depends_on"] = ["W99"]
            fixtures.write_json(state_path, state)
            data = workflow.build_workflow_data(cfg, info.project_id)
            self.assertEqual(len(data["nodes"]), len(state["tasks"]))
            self.assertNotIn("T-999", [node["id"] for node in data["nodes"]])
            t001 = next(node for node in data["nodes"] if node["id"] == "T-001")
            # Canonical dependency declaration is preserved on the node, but the
            # graph edge is only created for existing task dependencies.
            self.assertEqual(t001["depends_on"], ["T-999"])
            self.assertEqual(
                t001["dependents"], expected_dependents(state["tasks"])["T-001"]
            )
            for edge in data["edges"]:
                self.assertNotEqual(edge["source"], "T-999")
                self.assertNotEqual(edge["target"], "T-999")
            self.assertEqual(
                len(data["edges"]),
                sum(
                    1
                    for task in state["tasks"].values()
                    for dep in task.get("depends_on", [])
                    if dep in state["tasks"]
                ),
            )
            w1 = next(wave for wave in data["waves"] if wave["id"] == "W1")
            self.assertEqual(w1["depends_on"], ["W99"])
            for edge in data["wave_edges"]:
                self.assertNotEqual(edge["source"], "W99")
                self.assertNotEqual(edge["target"], "W99")

    def test_workflow_open_model_violation_marks_task_blocked_freshness(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "open-model-violation")
            cfg = make_config(root)
            data = workflow.build_workflow_data(cfg, info.project_id)
            first_id = sorted(info.state["tasks"])[0]
            node = next(node for node in data["nodes"] if node["id"] == first_id)
            self.assertEqual(node["freshness"]["state"], freshness.BLOCKED)
            self.assertEqual(node["freshness"]["reason"], freshness.REASON_OPEN_VIOLATION)
            self.assertNotIn("MV-002", json.dumps(data))

    def test_workflow_no_plan_empty_state_is_documented_200_payload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "no-plan")
            cfg = make_config(root)
            data = workflow.build_workflow_data(cfg, info.project_id)
            self.assertEqual(
                data,
                {
                    "project_id": info.project_id,
                    "stage": "DISCOVERY",
                    "plan_version": 0,
                    "approved_plan_version": None,
                    "current_wave": None,
                    "has_plan": False,
                    "plan_status": "NO_PLAN",
                    "empty_message": "No plan is loaded for this project.",
                    "wave_order": [],
                    "nodes": [],
                    "edges": [],
                    "wave_edges": [],
                    "waves": [],
                    "agent_assignments": [],
                    "freshness_summary": {
                        "evaluated_at": FIXED_NOW_ISO,
                        "thresholds": {
                            "active_ttl_seconds": 120,
                            "stale_ttl_seconds": 600,
                        },
                        "total_tasks": 0,
                        "counts": {
                            "ACTIVE": 0,
                            "WAITING": 0,
                            "IDLE": 0,
                            "COMPLETED": 0,
                            "FAILED": 0,
                            "BLOCKED": 0,
                            "REVIEWING": 0,
                            "STALE": 0,
                            "UNKNOWN": 0,
                        },
                    },
                    "derived": True,
                    "authority_note": workflow.WORKFLOW_AUTHORITY_NOTE,
                },
            )
            response = workflow.build_workflow_response(cfg, info.project_id)
            self.assertIs(response["ok"], True)
            self.assertIsNone(response["error"])
            self.assertEqual(response["data"], data)
            self.assertEqual(
                response["revision"], store.load_snapshot(cfg, info.project_id).revision
            )
            self.assertEqual(response["generated_at"], FIXED_NOW_ISO)
            self.assertEqual(
                workflow.build_workflow_data(cfg, info.project_id), data
            )

    def test_workflow_unknown_empty_and_corrupt_projects_are_structured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_variant_root(root, "empty-projects")
            cfg = make_config(root)
            with self.assertRaises(DashboardError) as caught:
                workflow.build_workflow_data(cfg, "missing-project")
            self.assertEqual(caught.exception.code, "project_not_found")
            self.assertEqual(caught.exception.status, 404)
            self.assertNotIn(str(root), json.dumps(caught.exception.to_envelope(clock=lambda: FIXED_NOW)))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-state")
            cfg = make_config(root)
            with self.assertRaises(DashboardError) as caught:
                workflow.build_workflow_data(cfg, info.project_id)
            self.assertEqual(caught.exception.code, "corrupt_state")
            self.assertEqual(caught.exception.status, 503)
            envelope = caught.exception.to_envelope(
                data_root=root, clock=lambda: FIXED_NOW
            )
            self.assertIs(envelope["ok"], False)
            self.assertNotIn(str(root), json.dumps(envelope))

    def test_workflow_query_params_rejected_before_loading_project(self) -> None:
        with mock.patch(
            "dashboard.projects_api.load_project_snapshot",
            side_effect=AssertionError("project load must not run"),
        ) as loader:
            cases = (
                {"query": "phase=planning"},
                {"query": {"x": "1"}},
                {"params": {"x": "1"}},
                {"query_params": [("x", "1")]},
            )
            for kwargs in cases:
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(DashboardError) as caught:
                        workflow.build_workflow_data(self.cfg, self.pid, **kwargs)
                    self.assertEqual(caught.exception.code, "invalid_request")
                    self.assertEqual(caught.exception.status, 400)
            loader.assert_not_called()

    def test_workflow_revision_stable_and_changes_with_state_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            before_tree = fingerprint_tree(root)
            first = workflow.build_workflow_response(cfg, info.project_id)
            second = workflow.build_workflow_response(cfg, info.project_id)
            self.assertEqual(first["revision"], second["revision"])
            self.assertEqual(first["data"], second["data"])
            self.assertEqual(fingerprint_tree(root), before_tree)
            state_path = root / ".autonomous/projects" / info.project_id / "state.json"
            state = fixtures.read_json(state_path)
            state["tasks"]["T-001"]["title"] = "Mutated fixture title"
            fixtures.write_json(state_path, state)
            changed = workflow.build_workflow_response(cfg, info.project_id)
            self.assertNotEqual(changed["revision"], first["revision"])
            self.assertEqual(changed["revision"], store.compute_revision(state_path.read_bytes()))
            changed_node = next(node for node in changed["data"]["nodes"] if node["id"] == "T-001")
            self.assertEqual(changed_node["title"], "Mutated fixture title")
            self.assertIn("objective", changed_node)

    def test_workflow_node_objective_missing_nonstring_empty_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            cfg = make_config(root)
            pid = info.project_id
            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = fixtures.read_json(state_path)
            tasks = state["tasks"]
            plan_objectives = {
                item["id"]: item.get("objective")
                for item in state["plan"]["tasks"]
            }
            valid_id = "T-001"
            missing_id = "T-002"
            nonstring_ids = ("T-003", "T-004", "T-005")
            empty_id = "T-006"
            spaced_id = "T-007"
            expected_valid = tasks[valid_id]["objective"]
            self.assertIsInstance(expected_valid, str)
            self.assertTrue(expected_valid)
            self.assertEqual(expected_valid, plan_objectives[valid_id])
            tasks[missing_id].pop("objective", None)
            tasks["T-003"]["objective"] = None
            tasks["T-004"]["objective"] = 17
            tasks["T-005"]["objective"] = ["not", "a", "string"]
            tasks[empty_id]["objective"] = ""
            tasks[spaced_id]["objective"] = "  exact spacing preserved  "
            fixtures.write_json(state_path, state)
            mutated = {missing_id, empty_id, spaced_id, *nonstring_ids}

            data = workflow.build_workflow_data(cfg, pid)
            self.assertEqual(set(data), set(workflow.WORKFLOW_DATA_FIELDS))
            nodes = {node["id"]: node for node in data["nodes"]}
            for node in data["nodes"]:
                self.assertEqual(set(node), set(workflow.WORKFLOW_NODE_FIELDS))
                self.assertIsInstance(node["objective"], str)
            self.assertEqual(nodes[valid_id]["objective"], expected_valid)
            self.assertEqual(nodes[valid_id]["objective"], plan_objectives[valid_id])
            self.assertEqual(nodes[missing_id]["objective"], "")
            for tid in nonstring_ids:
                self.assertEqual(nodes[tid]["objective"], "")
            self.assertEqual(nodes[empty_id]["objective"], "")
            self.assertEqual(nodes[spaced_id]["objective"], "  exact spacing preserved  ")
            for tid, objective in plan_objectives.items():
                if tid in mutated:
                    continue
                self.assertEqual(nodes[tid]["objective"], objective, tid)

            first = workflow.build_workflow_response(
                cfg, pid, clock=lambda: FIXED_NOW
            )
            later = workflow.build_workflow_response(
                cfg, pid, clock=lambda: FIXED_NOW + timedelta(hours=3)
            )
            self.assertEqual(first["revision"], later["revision"])
            self.assertEqual(
                first["revision"], store.compute_revision(state_path.read_bytes())
            )
            self.assertEqual(
                [(node["id"], node["objective"]) for node in first["data"]["nodes"]],
                [(node["id"], node["objective"]) for node in later["data"]["nodes"]],
            )
            self.assertEqual(first["data"]["nodes"], data["nodes"])

    def test_workflow_node_objective_canary_redaction_no_leak(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            cfg = make_config(root)
            pid = info.project_id
            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = fixtures.read_json(state_path)
            state["tasks"]["T-001"]["objective"] = (
                f"session_id={CANARY_PLAIN} source_session_id={CANARY_SOURCE} "
                f"ses {CANARY_SES} abs {root}/.autonomous/projects/{pid}/state.json "
                f"token_path {root}/.opencode/plugins/.runtime-token "
                f"token_sha256={CANARY_TOKEN_HASH} token={CANARY_TOKEN}"
            )
            fixtures.write_json(state_path, state)

            data = workflow.build_workflow_data(cfg, pid)
            node = next(item for item in data["nodes"] if item["id"] == "T-001")
            self.assertIsInstance(node["objective"], str)
            serialized = json.dumps(data, ensure_ascii=False)
            for forbidden in (
                CANARY_SES,
                CANARY_PLAIN,
                CANARY_SOURCE,
                CANARY_TOKEN,
                CANARY_TOKEN_HASH,
                ".runtime-token",
                str(root),
            ):
                self.assertNotIn(forbidden, serialized)
                self.assertNotIn(forbidden, node["objective"])
            for placeholder in (
                "ses_<redacted>",
                "<redacted-session>",
                "<token-path>",
                "<redacted-token>",
                "<path>",
            ):
                self.assertIn(placeholder, serialized)
                self.assertIn(placeholder, node["objective"])


class TaskDetailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="workflow-task-detail-")
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.pid = cls.info.project_id
        cls.state = cls.info.state
        cls.config = fixtures.read_json(cls.info.config_path)
        cls.snapshot = store.load_snapshot(cls.cfg, cls.pid)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_task_detail_all_fr013_fields_deps_freshness_reviews_and_budget(self) -> None:
        task_id = "T-002"
        task = self.state["tasks"][task_id]
        data = workflow.build_task_detail_data(self.cfg, self.pid, task_id)
        self.assertEqual(
            set(data),
            set(TASK_DETAIL_FIELDS) | set(workflow.TASK_DETAIL_EXTRA_FIELDS),
        )
        self.assertEqual(data["id"], task_id)
        self.assertEqual(data["title"], task["title"])
        self.assertEqual(data["objective"], task["objective"])
        self.assertEqual(data["description"], task["description"])
        self.assertEqual(data["expected_output"], task["expected_output"])
        self.assertEqual(data["inputs"], task["inputs"])
        self.assertEqual(data["acceptance_criteria"], task["acceptance_criteria"])
        self.assertEqual(data["covers"], task["covers"])
        self.assertEqual(data["owned_paths"], task["owned_paths"])
        dependents = expected_dependents(self.state["tasks"])[task_id]
        self.assertEqual(data["depends_on"], sorted(task["depends_on"]))
        self.assertEqual(data["dependents"], dependents)
        self.assertEqual(data["wave"], task["wave"])
        self.assertEqual(data["agent_profile"], task["agent_profile"])
        self.assertEqual(data["agent"], task["agent"])
        self.assertEqual(data["assignment_override"], task["assignment_override"])
        self.assertIsNotNone(data["assignment_override"])
        self.assertEqual(
            set(data["assignment_override"]), {"from", "to", "reason"}
        )
        self.assertEqual(data["model"], task["model"])
        self.assertEqual(data["model_lock_version"], task["model_lock_version"])
        self.assertEqual(data["model_verification"], task["model_verification"])
        self.assertEqual(data["complexity"], task["complexity"])
        self.assertEqual(data["risk"], task["risk"])
        self.assertEqual(data["testing_required"], task["testing_required"])
        self.assertEqual(data["review_required"], task["review_required"])
        self.assertEqual(data["status"], task["status"])
        gate_summaries = gates.summarize_gates(self.state, self.config)
        self.assertEqual(
            data["freshness"],
            freshness.classify_freshness(
                self.snapshot,
                task,
                self.snapshot.index,
                now=FIXED_NOW,
                gate_summary=gate_summaries,
            ),
        )
        self.assertEqual(data["attempts"], task["attempts"])
        self.assertEqual(data["started_at"], task["started_at"])
        self.assertEqual(data["completed_at"], task["completed_at"])
        self.assertEqual(data["files_changed"], task["files_changed"])
        self.assertEqual(data["deliverables"], task["deliverables"])
        self.assertEqual(len(data["tests"]), len(task["tests"]))
        for actual, source in zip(data["tests"], task["tests"]):
            self.assertEqual(set(actual), {"command", "exit_code", "summary", "output"})
            self.assertEqual(actual["command"], source["command"])
            self.assertEqual(actual["exit_code"], source["exit_code"])
            self.assertEqual(actual["summary"], source["summary"])
            self.assertEqual(actual["output"], source["output"])
        self.assertIsNone(data["failure"])
        self.assertEqual(data["summary"], task["summary"])
        self.assertEqual(
            set(data["notes"]),
            {
                "findings",
                "risks",
                "assumptions",
                "dependencies",
                "recommended_next_actions",
            },
        )
        for key in data["notes"]:
            self.assertEqual(data["notes"][key], task["notes"].get(key, []))

        expected_review_ids = self._expected_related_review_ids(task_id, task)
        self.assertEqual(
            [review["id"] for review in data["related_reviews"]], expected_review_ids
        )
        for review in data["related_reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            self.assertEqual(
                [finding["id"] for finding in review["findings"]],
                sorted(finding["id"] for finding in review["findings"]),
            )
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))
        expected_finding_ids = self._expected_related_finding_ids(data["related_reviews"], task_id)
        self.assertEqual(
            [finding["id"] for finding in data["related_findings"]],
            expected_finding_ids,
        )
        for finding in data["related_findings"]:
            self.assertEqual(set(finding), set(FINDING_FIELDS))
        self.assertIs(data["derived"], True)
        self.assertEqual(data["authority_note"], workflow.TASK_DETAIL_AUTHORITY_NOTE)

        serialized = json.dumps(data, ensure_ascii=False)
        for forbidden in (
            "session_id",
            "source_session_id",
            "orchestrator_sessions",
            "result_file",
            "baseline_file",
            "plugin_token_sha256",
            ".runtime-token",
            str(self.root),
        ):
            self.assertNotIn(forbidden, serialized)
        self.assertLessEqual(len(canonical_json_bytes(data)), TASK_DETAIL_MAX_PAYLOAD_BYTES)

        response = workflow.build_task_detail_response(self.cfg, self.pid, task_id)
        self.assertEqual(
            set(response), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(response["ok"], True)
        self.assertEqual(response["revision"], self.snapshot.revision)
        self.assertEqual(response["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(response["data"], data)
        self.assertEqual(
            workflow.build_task_detail_data(self.cfg, self.pid, task_id), data
        )

    def _expected_related_review_ids(
        self, task_id: str, task: dict[str, Any]
    ) -> list[str]:
        index = self.snapshot.index
        candidates = list(index.reviews_by_task.get(task_id, []))
        candidates.extend(index.reviews_by_wave.get(task.get("wave"), []))
        seen: dict[str, dict[str, Any]] = {}
        for review in candidates:
            seen.setdefault(review["id"], review)
        ordered = sorted(
            seen.values(),
            key=lambda review: (str(review.get("created_at") or ""), str(review.get("id") or "")),
        )
        return [review["id"] for review in ordered]

    def _expected_related_finding_ids(
        self, related_reviews: list[dict[str, Any]], task_id: str
    ) -> list[str]:
        ids = {
            finding["id"]
            for review in related_reviews
            for finding in review.get("findings", [])
        }
        ids.update(
            finding["id"]
            for finding in self.snapshot.index.findings_by_task.get(task_id, [])
            if isinstance(finding, dict) and isinstance(finding.get("id"), str)
        )
        return sorted(ids)

    def test_task_detail_freshness_states_and_injected_clock(self) -> None:
        tasks = self.state["tasks"]
        by_condition = {
            "pending": next(
                tid for tid, task in tasks.items() if task["status"] == "PENDING"
            ),
            "in_progress": next(
                tid for tid, task in tasks.items() if task["status"] == "IN_PROGRESS"
            ),
            "failed": next(
                tid for tid, task in tasks.items() if task["status"] == "FAILED"
            ),
            "blocked": next(
                tid for tid, task in tasks.items() if task["status"] == "BLOCKED"
            ),
            "completed_current_wave": next(
                tid
                for tid, task in tasks.items()
                if task["status"] == "COMPLETED" and task["wave"] == self.state["current_wave"]
            ),
            "completed_earlier_wave": next(
                tid
                for tid, task in tasks.items()
                if task["status"] == "COMPLETED" and task["wave"] != self.state["current_wave"]
            ),
        }
        expected = {
            "pending": ("WAITING", "pending_task"),
            "in_progress": ("ACTIVE", "fresh_evidence_within_active_ttl"),
            "failed": ("FAILED", "task_failed"),
            "blocked": ("BLOCKED", "task_blocked"),
            "completed_current_wave": (
                "REVIEWING",
                "completed_task_pending_required_review_gates",
            ),
            "completed_earlier_wave": ("COMPLETED", "task_completed_no_pending_gate"),
        }
        for name, tid in by_condition.items():
            with self.subTest(name=name):
                detail = workflow.build_task_detail_data(self.cfg, self.pid, tid)
                self.assertEqual(detail["freshness"]["state"], expected[name][0])
                self.assertEqual(detail["freshness"]["reason"], expected[name][1])
                if name == "pending":
                    self.assertIsNone(detail["freshness"]["evidence_at"])
                else:
                    self.assertIsNotNone(detail["freshness"]["evidence_at"])

        in_progress = workflow.build_task_detail_data(
            self.cfg, self.pid, by_condition["in_progress"]
        )
        evidence_at = parse_iso(in_progress["freshness"]["evidence_at"])
        idle_clock = lambda: evidence_at + timedelta(seconds=121)  # noqa: E731
        idle_cfg = make_config(self.root, clock=idle_clock)
        idle = workflow.build_task_detail_data(
            idle_cfg, self.pid, by_condition["in_progress"]
        )
        self.assertEqual(idle["freshness"]["state"], "IDLE")
        self.assertEqual(idle["freshness"]["reason"], "evidence_older_than_active_ttl")
        stale_clock = lambda: evidence_at + timedelta(seconds=601)  # noqa: E731
        stale_cfg = make_config(self.root, clock=stale_clock)
        stale = workflow.build_task_detail_data(
            stale_cfg, self.pid, by_condition["in_progress"]
        )
        self.assertEqual(stale["freshness"]["state"], "STALE")
        self.assertEqual(stale["freshness"]["reason"], "evidence_older_than_stale_ttl")

    def test_task_detail_related_scopes_exclude_unrelated_wave(self) -> None:
        # W4 has no execution reviews and no task-specific planning finding for
        # T-016 in the healthy fixture; scoping must not include unrelated data.
        task_id = next(
            tid
            for tid, task in self.state["tasks"].items()
            if task["wave"] == "W4" and not any(
                finding.get("component") == f"task {tid}"
                for review in self.state["reviews"]
                for finding in review.get("findings", [])
            )
        )
        detail = workflow.build_task_detail_data(self.cfg, self.pid, task_id)
        self.assertEqual(detail["related_reviews"], [])
        self.assertEqual(detail["related_findings"], [])

    def test_task_detail_unknown_and_malformed_ids_400_404_without_file_access(self) -> None:
        with self.assertRaises(DashboardError) as caught:
            workflow.build_task_detail_data(self.cfg, self.pid, "T-999")
        self.assertEqual(caught.exception.code, "not_found")
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(caught.exception.message, "task not found")
        self.assertEqual(caught.exception.revision, self.snapshot.revision)
        envelope = caught.exception.to_envelope(
            data_root=self.root, clock=lambda: FIXED_NOW
        )
        self.assertNotIn(str(self.root), json.dumps(envelope))

        malformed = (
            "",
            "../state",
            "T-001/../x",
            "/etc/passwd",
            "T.001",
            "T-001\x00",
            "T-001%2f..",
            "a" * 65,
            "-T001",
            "T 001",
        )
        with mock.patch.object(
            store, "load_snapshot", side_effect=AssertionError("filesystem access")
        ) as loader, mock.patch.object(
            paths, "safe_read_bytes", side_effect=AssertionError("filesystem access")
        ):
            for task_id in malformed:
                with self.subTest(task_id=task_id):
                    with self.assertRaises(DashboardError) as caught:
                        workflow.build_task_detail_data(self.cfg, self.pid, task_id)
                    self.assertEqual(caught.exception.status, 400)
                    self.assertIn(
                        caught.exception.code, {"invalid_task_id", "path_traversal"}
                    )
            loader.assert_not_called()

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_variant_root(root, "empty-projects")
            cfg = make_config(root)
            with self.assertRaises(DashboardError) as caught:
                workflow.build_task_detail_data(cfg, "missing-project", "T-001")
            self.assertEqual(caught.exception.code, "project_not_found")
            self.assertEqual(caught.exception.status, 404)

    def test_task_detail_query_params_rejected_before_file_access(self) -> None:
        with mock.patch.object(
            store, "load_snapshot", side_effect=AssertionError("filesystem access")
        ) as loader, mock.patch.object(
            paths, "safe_read_bytes", side_effect=AssertionError("filesystem access")
        ):
            for kwargs in (
                {"query": "x=1"},
                {"query": {"x": "1"}},
                {"params": {"x": "1"}},
                {"query_params": [("x", "1")]},
            ):
                with self.subTest(kwargs=kwargs):
                    with self.assertRaises(DashboardError) as caught:
                        workflow.build_task_detail_data(
                            self.cfg, self.pid, "T-001", **kwargs
                        )
                    self.assertEqual(caught.exception.code, "invalid_request")
                    self.assertEqual(caught.exception.status, 400)
            loader.assert_not_called()

    def test_task_detail_redaction_canaries_and_raw_result_file_not_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            cfg = make_config(root)
            pid = info.project_id
            task_id = "T-001"
            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = fixtures.read_json(state_path)
            task = state["tasks"][task_id]
            task["title"] = f"Canary title {CANARY_SES} session={CANARY_PLAIN}"
            task["objective"] = (
                f"session_id={CANARY_PLAIN} source_session_id={CANARY_SOURCE} "
                f"path {root}/.autonomous/projects/{pid}/state.json"
            )
            task["description"] = (
                f"token_path {root}/.opencode/plugins/.runtime-token "
                f"token_sha256={CANARY_TOKEN_HASH} token={CANARY_TOKEN}"
            )
            task["expected_output"] = f"ses value {CANARY_SES}"
            task["summary"] = (
                f"summary {CANARY_SES} session={CANARY_PLAIN} abs {root}/secret.txt"
            )
            task["failure"] = {
                "id": "FAIL-900",
                "task_id": task_id,
                "type": "task_failed",
                "reason": (
                    f"failed {CANARY_SES} session_id={CANARY_PLAIN} "
                    f"token={CANARY_TOKEN}"
                ),
                "attempt": 1,
                "at": "2026-12-30T12:04:00+00:00",
            }
            task["tests"] = [
                {
                    "command": "python3 -m unittest",
                    "exit_code": 0,
                    "summary": "ok",
                    "output": (
                        f"out {CANARY_SES} session_id={CANARY_PLAIN} "
                        f"{root}/.opencode/plugins/.runtime-token token={CANARY_TOKEN}"
                    ),
                }
            ]
            task["notes"] = {
                "findings": [f"note {CANARY_SES}"],
                "risks": [f"risk session_id={CANARY_PLAIN}"],
                "assumptions": [],
                "dependencies": [],
                "recommended_next_actions": [f"next {root}/x"],
            }
            # Place canary-only content in the raw result file; task detail
            # must never read or expose raw result file contents.
            result_rel = task.get("result_file")
            if isinstance(result_rel, str) and result_rel:
                result_path = root / result_rel
                if result_path.is_file():
                    raw_result = fixtures.read_json(result_path)
                    raw_result["raw_only_marker"] = RAW_RESULT_MARKER
                    fixtures.write_json(result_path, raw_result)
            fixtures.write_json(state_path, state)

            detail = workflow.build_task_detail_data(cfg, pid, task_id)
            serialized = json.dumps(detail, ensure_ascii=False)
            for forbidden in (
                CANARY_SES,
                CANARY_PLAIN,
                CANARY_SOURCE,
                CANARY_TOKEN,
                CANARY_TOKEN_HASH,
                ".runtime-token",
                str(root),
                RAW_RESULT_MARKER,
                "RAW_RESULT_MARKER",
            ):
                self.assertNotIn(forbidden, serialized)
            for placeholder in (
                "ses_<redacted>",
                "<redacted-session>",
                "<token-path>",
                "<redacted-token>",
                "<path>",
            ):
                self.assertIn(placeholder, serialized)
            self.assertEqual(detail["tests"][0]["exit_code"], 0)
            self.assertNotIn("result_file", json.dumps(detail))
            self.assertNotIn("baseline_file", serialized)


class ReviewsApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="workflow-reviews-")
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_healthy_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.pid = cls.info.project_id
        cls.state = cls.info.state
        cls.config = fixtures.read_json(cls.info.config_path)
        cls.snapshot = store.load_snapshot(cls.cfg, cls.pid)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_reviews_list_projection_gate_summary_ordering_envelope_and_filters(self) -> None:
        data = workflow.build_reviews_data(self.cfg, self.pid)
        self.assertEqual(set(data), set(workflow.REVIEWS_DATA_FIELDS))
        self.assertEqual(data["project_id"], self.pid)
        self.assertEqual(
            data["filters"], {field: None for field in REVIEW_QUERY_PARAMS}
        )
        self.assertEqual(data["review_count"], len(data["reviews"]))
        expected_reviews = sorted(
            self.state["reviews"],
            key=lambda review: (
                str(review.get("created_at") or ""),
                str(review.get("id") or ""),
            ),
        )
        self.assertEqual(
            [review["id"] for review in data["reviews"]],
            [review["id"] for review in expected_reviews],
        )
        for review in data["reviews"]:
            self.assertEqual(set(review), set(REVIEW_FIELDS))
            self.assertNotIn("session_id", review)
            self.assertNotIn("sha256", review)
            self.assertNotIn("model_lock_version", review)
            self.assertEqual(
                [finding["id"] for finding in review["findings"]],
                sorted(finding["id"] for finding in review["findings"]),
            )
            for finding in review["findings"]:
                self.assertEqual(set(finding), set(FINDING_FIELDS))
        expected_gate = redaction.redact(
            gates.summarize_gates(self.state, self.config),
            data_root=self.root,
        )
        self.assertEqual(data["gate_summary"], expected_gate)
        self.assertIs(data["derived"], True)
        self.assertIs(data["authoritative"], False)
        self.assertEqual(data["authority_note"], gates.AUTHORITY_NOTE)
        self.assertEqual(
            data["blocking_severities"],
            self.config["quality"]["blocking_severities"],
        )

        response = workflow.build_reviews_response(self.cfg, self.pid)
        self.assertEqual(
            set(response), {"ok", "data", "error", "generated_at", "revision"}
        )
        self.assertIs(response["ok"], True)
        self.assertIsNone(response["error"])
        self.assertEqual(response["revision"], self.snapshot.revision)
        self.assertEqual(response["generated_at"], FIXED_NOW_ISO)
        self.assertEqual(response["data"], data)
        self.assertEqual(workflow.build_reviews_data(self.cfg, self.pid), data)

        # Filtering subsets (AND semantics) never changes gate summaries.
        filtered = workflow.build_reviews_data(
            self.cfg,
            self.pid,
            query="phase=execution&wave=W1&verdict=PASS",
        )
        expected_filtered = [
            review
            for review in expected_reviews
            if review.get("phase") == "execution"
            and review.get("wave") == "W1"
            and review.get("verdict") == "PASS"
        ]
        self.assertEqual(
            [review["id"] for review in filtered["reviews"]],
            [review["id"] for review in expected_filtered],
        )
        self.assertEqual(filtered["review_count"], len(expected_filtered))
        self.assertEqual(
            filtered["filters"],
            {
                "phase": "execution",
                "wave": "W1",
                "dimension": None,
                "reviewer": None,
                "verdict": "PASS",
            },
        )
        self.assertEqual(filtered["gate_summary"], data["gate_summary"])

        by_dimension = workflow.build_reviews_data(
            self.cfg, self.pid, query={"dimension": "code"}
        )
        self.assertTrue(by_dimension["reviews"])
        self.assertTrue(
            all(review["dimension"] == "code" for review in by_dimension["reviews"])
        )
        self.assertEqual(by_dimension["gate_summary"], data["gate_summary"])

        by_reviewer = workflow.build_reviews_data(
            self.cfg, self.pid, reviewer="plan-architecture-reviewer"
        )
        self.assertEqual(len(by_reviewer["reviews"]), 1)
        self.assertEqual(
            by_reviewer["reviews"][0]["reviewer"], "plan-architecture-reviewer"
        )

        combined = workflow.build_reviews_data(
            self.cfg, self.pid, phase="planning", verdict="PASS"
        )
        self.assertTrue(
            all(
                review["phase"] == "planning" and review["verdict"] == "PASS"
                for review in combined["reviews"]
            )
        )
        self.assertEqual(combined["gate_summary"], data["gate_summary"])

        empty = workflow.build_reviews_data(self.cfg, self.pid, wave="W99")
        self.assertEqual(empty["reviews"], [])
        self.assertEqual(empty["review_count"], 0)
        self.assertEqual(empty["gate_summary"], data["gate_summary"])

    def test_reviews_invalid_filters_and_unknown_duplicate_params_400(self) -> None:
        revision = self.snapshot.revision
        invalid_values = {
            "phase": ["", "PLAN", "planning2", "review", 1],
            "wave": ["", "W.1", "../W1", "W1/x", "-W1", "a" * 65, "W1\x00", "W1%2f"],
            "dimension": ["", "Code", "code.x", "-code", "a" * 65, "code space"],
            "reviewer": ["", "-rev", "rev.1", "rev space", "a" * 65],
            "verdict": ["", "pass", "OK", "PASSED"],
        }
        for field, values in invalid_values.items():
            for value in values:
                with self.subTest(field=field, value=value):
                    with self.assertRaises(DashboardError) as caught:
                        workflow.build_reviews_data(
                            self.cfg, self.pid, query={field: value}
                        )
                    exc = caught.exception
                    self.assertEqual(exc.code, "invalid_filter")
                    self.assertEqual(exc.status, 400)
                    self.assertEqual(exc.revision, revision)
                    self.assertEqual(exc.details, {"field": field})
                    envelope = exc.to_envelope(
                        data_root=self.root, clock=lambda: FIXED_NOW
                    )
                    self.assertEqual(envelope["error"]["code"], "invalid_filter")
                    self.assertEqual(envelope["revision"], revision)
                    self.assertNotIn(str(self.root), json.dumps(envelope))

        unknown_cases = (
            {"query": {"bogus": "1"}},
            {"params": {"bogus": "1"}},
            {"query_params": [("bogus", "1")]},
        )
        for kwargs in unknown_cases:
            with self.subTest(unknown=kwargs):
                with self.assertRaises(DashboardError) as caught:
                    workflow.build_reviews_data(self.cfg, self.pid, **kwargs)
                self.assertEqual(caught.exception.code, "invalid_request")
                self.assertEqual(caught.exception.status, 400)

        duplicate_cases = (
            {"query": "phase=planning&phase=execution"},
            {"query_params": [("phase", "planning"), ("phase", "execution")]},
            {"query": {"phase": ["planning", "execution"]}},
            {"query": {"verdict": ["PASS", "FAIL"]}},
        )
        for kwargs in duplicate_cases:
            with self.subTest(duplicate=kwargs):
                with self.assertRaises(DashboardError) as caught:
                    workflow.build_reviews_data(self.cfg, self.pid, **kwargs)
                self.assertEqual(caught.exception.code, "invalid_request")
                self.assertEqual(caught.exception.status, 400)

    def test_reviews_gate_scope_plan_versions_generations_and_final_rounds(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "review-scopes")
            cfg = make_config(root)
            pid = info.project_id
            state = info.state
            config = fixtures.read_json(info.config_path)
            data = workflow.build_reviews_data(cfg, pid)
            snapshot = store.load_snapshot(cfg, pid)
            self.assertEqual(data["review_count"], len(state["reviews"]))
            expected_summary = redaction.redact(
                gates.summarize_gates(state, config), data_root=root
            )
            self.assertEqual(data["gate_summary"], expected_summary)

            old_plan_high = next(
                finding["id"]
                for review in state["reviews"]
                if review["phase"] == "planning" and review.get("plan_version") == 0
                for finding in review["findings"]
                if finding["severity"] == "High" and finding["status"] == "OPEN"
            )
            old_gen_resolved = next(
                finding["id"]
                for review in state["reviews"]
                if review["phase"] == "execution"
                and review.get("wave") == "W1"
                and review.get("wave_generation") == 0
                for finding in review["findings"]
            )
            current_final_mid = next(
                finding["id"]
                for review in state["reviews"]
                if review["phase"] == "final"
                and review.get("round") == state["final_round"]
                for finding in review["findings"]
                if finding["severity"] == "Mid" and finding["status"] == "OPEN"
            )
            planning = data["gate_summary"]["planning"]
            self.assertEqual(planning["plan_version"], 1)
            self.assertEqual(planning["gate_status"], "FAIL")
            self.assertEqual(planning["missing_dimensions"], [])
            self.assertEqual(planning["failed_dimensions"], [])
            self.assertEqual(
                planning["effective_open_blocking_findings_count"], 2
            )
            self.assertEqual(
                sorted(
                    finding["id"]
                    for finding in planning["effective_open_blocking_findings"]
                ),
                sorted([old_plan_high, current_final_mid]),
            )
            old_plan_review_ids = {
                review["id"]
                for review in state["reviews"]
                if review["phase"] == "planning" and review.get("plan_version") == 0
            }
            self.assertFalse(old_plan_review_ids & set(planning["scoped_review_ids"]))

            execution_by_wave = {
                item["wave"]: item for item in data["gate_summary"]["execution"]
            }
            self.assertEqual(
                [item["wave"] for item in data["gate_summary"]["execution"]],
                state["wave_order"],
            )
            w1 = execution_by_wave["W1"]
            self.assertEqual(w1["wave_generation"], 1)
            self.assertEqual(w1["present_dimensions"], ["code", "security", "testing"])
            self.assertEqual(w1["missing_dimensions"], [])
            self.assertEqual(w1["failed_dimensions"], [])
            self.assertEqual(w1["scoped_open_findings_count"], 1)
            self.assertEqual(w1["effective_open_blocking_findings"], [])
            self.assertEqual(w1["effective_open_blocking_findings_count"], 0)
            self.assertEqual(w1["gate_status"], "PASS")
            self.assertNotIn(
                old_gen_resolved,
                [finding["id"] for finding in w1["effective_open_blocking_findings"]],
            )
            self.assertEqual(execution_by_wave["W4"]["gate_status"], "PENDING")

            final = data["gate_summary"]["final"]
            self.assertEqual(final["round"], 1)
            self.assertEqual(final["failed_dimensions"], ["user_acceptance"])
            self.assertEqual(final["missing_dimensions"], [])
            self.assertEqual(final["scoped_open_findings_count"], 1)
            self.assertEqual(
                [finding["id"] for finding in final["scoped_open_findings"]],
                [current_final_mid],
            )
            self.assertEqual(
                sorted(
                    finding["id"]
                    for finding in final["effective_open_blocking_findings"]
                ),
                sorted([old_plan_high, current_final_mid]),
            )
            self.assertEqual(final["gate_status"], "FAIL")

            filtered = workflow.build_reviews_data(
                cfg, pid, query="phase=execution&wave=W1"
            )
            self.assertEqual(filtered["gate_summary"], data["gate_summary"])
            self.assertTrue(filtered["reviews"])
            self.assertTrue(
                all(
                    review["phase"] == "execution" and review["wave"] == "W1"
                    for review in filtered["reviews"]
                )
            )
            self.assertEqual(
                filtered["review_count"],
                sum(
                    1
                    for review in state["reviews"]
                    if review["phase"] == "execution" and review["wave"] == "W1"
                ),
            )
            self.assertEqual(data["review_count"], len(state["reviews"]))
            self.assertEqual(snapshot.revision, store.load_snapshot(cfg, pid).revision)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "blockers-approvals-findings")
            cfg = make_config(root)
            state = info.state
            config = fixtures.read_json(info.config_path)
            data = workflow.build_reviews_data(cfg, info.project_id)
            expected = redaction.redact(
                gates.summarize_gates(state, config), data_root=root
            )
            self.assertEqual(data["gate_summary"], expected)
            planning = data["gate_summary"]["planning"]
            self.assertEqual(planning["gate_status"], "FAIL")
            self.assertEqual(planning["effective_open_blocking_findings_count"], 2)
            self.assertEqual(
                sorted(
                    finding["severity"]
                    for finding in planning["effective_open_blocking_findings"]
                ),
                ["High", "Mid"],
            )
            final = data["gate_summary"]["final"]
            self.assertEqual(final["gate_status"], "FAIL")
            self.assertEqual(final["missing_dimensions"], ["user_acceptance"])
            self.assertEqual(final["effective_open_blocking_findings_count"], 2)
            w1 = next(
                item for item in data["gate_summary"]["execution"] if item["wave"] == "W1"
            )
            self.assertEqual(w1["gate_status"], "PASS")
            self.assertEqual(w1["effective_open_blocking_findings_count"], 0)

    def test_reviews_no_plan_and_unknown_project(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "no-plan")
            cfg = make_config(root)
            data = workflow.build_reviews_data(cfg, info.project_id)
            self.assertEqual(data["reviews"], [])
            self.assertEqual(data["review_count"], 0)
            self.assertEqual(data["filters"], {field: None for field in REVIEW_QUERY_PARAMS})
            expected = redaction.redact(
                gates.summarize_gates(info.state, fixtures.read_json(info.config_path)),
                data_root=root,
            )
            self.assertEqual(data["gate_summary"], expected)
            self.assertEqual(data["gate_summary"]["execution"], [])
            self.assertIs(data["derived"], True)
            self.assertIs(data["authoritative"], False)
            response = workflow.build_reviews_response(cfg, info.project_id)
            self.assertIs(response["ok"], True)
            self.assertEqual(response["revision"], store.load_snapshot(cfg, info.project_id).revision)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixtures.build_variant_root(root, "empty-projects")
            cfg = make_config(root)
            with self.assertRaises(DashboardError) as caught:
                workflow.build_reviews_data(cfg, "missing-project")
            self.assertEqual(caught.exception.code, "project_not_found")
            self.assertEqual(caught.exception.status, 404)

    def test_reviews_canary_redaction_and_record_field_projection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            cfg = make_config(root)
            pid = info.project_id
            state_path = root / ".autonomous/projects" / pid / "state.json"
            state = fixtures.read_json(state_path)
            review = state["reviews"][0]
            review["summary"] = (
                f"Canary review summary {CANARY_SES} session={CANARY_PLAIN} "
                f"{root}/.autonomous/projects/{pid}/state.json"
            )
            review["file"] = f"{root}/REVIEWS/planning/canary.json"
            review["findings"][0]["description"] = (
                f"Finding canary {CANARY_SES} session_id={CANARY_PLAIN} "
                f"token_sha256={CANARY_TOKEN_HASH} "
                f"{root}/.opencode/plugins/.runtime-token"
            )
            fixtures.write_json(state_path, state)
            data = workflow.build_reviews_data(cfg, pid)
            serialized = json.dumps(data, ensure_ascii=False)
            for forbidden in (
                CANARY_SES,
                CANARY_PLAIN,
                CANARY_SOURCE,
                CANARY_TOKEN,
                CANARY_TOKEN_HASH,
                ".runtime-token",
                str(root),
            ):
                self.assertNotIn(forbidden, serialized)
            for placeholder in (
                "ses_<redacted>",
                "<redacted-session>",
                "<token-path>",
                "ses_<redacted>",
                "<path>",
            ):
                self.assertIn(placeholder, serialized)
            for record in data["reviews"]:
                self.assertEqual(set(record), set(REVIEW_FIELDS))
                for finding in record["findings"]:
                    self.assertEqual(set(finding), set(FINDING_FIELDS))
            self.assertNotIn("session_id", json.dumps(data["reviews"]).replace(
                "session_id=<redacted-session>", ""
            ))


class WorkflowStaticSafetyTests(unittest.TestCase):
    def test_workflow_module_has_no_direct_io_write_process_or_secret_access(self) -> None:
        module_path = Path(workflow.__file__)
        source = module_path.read_text(encoding="utf-8")
        tree = ast.parse(source, filename=str(module_path))
        forbidden_imports = {
            "subprocess",
            "sqlite3",
            "shelve",
            "pickle",
            "tempfile",
            "shutil",
            "socket",
            "urllib.request",
            "requests",
        }
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        self.assertEqual(imported & forbidden_imports, set())
        forbidden_calls = {
            "open",
            "read_text",
            "read_bytes",
            "write_text",
            "write_bytes",
            "stat",
            "lstat",
            "mkdir",
            "makedirs",
            "unlink",
            "remove",
            "rename",
            "rmtree",
            "Popen",
            "system",
            "popen",
            "check_output",
            "run",
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            if isinstance(func, ast.Name):
                self.assertNotIn(func.id, forbidden_calls)
            elif isinstance(func, ast.Attribute):
                self.assertNotIn(func.attr, forbidden_calls)
                if isinstance(func.value, ast.Name) and func.value.id == "os":
                    self.assertIn(func.attr, {"PathLike"}, "unexpected os access")
        forbidden_literals = (
            ".runtime-token",
            ".opencode",
            "plugin_token_sha256",
            "token_sha256",
            "runtime_token_sha256",
            ".env",
            ".netrc",
            ".npmrc",
            "secrets.yaml",
            "secrets.yml",
            "credentials.json",
            ".aws/credentials",
            "OPENCODE_SESSION_ID",
            "ORCHESTRATION_PLUGIN_TOKEN",
            "os.environ",
        )
        docstring_constants: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(
                node,
                (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
            ):
                body = getattr(node, "body", [])
                if (
                    body
                    and isinstance(body[0], ast.Expr)
                    and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)
                ):
                    docstring_constants.add(id(body[0].value))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstring_constants
            ):
                for literal in forbidden_literals:
                    self.assertNotIn(literal, node.value)


class LargeScaleWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="workflow-scale-")
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_large_root(cls.root)
        cls.cfg = make_config(cls.root)
        cls.pid = cls.info.project_id
        cls.state = cls.info.state
        cls.config = fixtures.read_json(cls.info.config_path)
        cls.doc = fixtures.load_scale_fixture()
        env = os.environ.copy()
        for key in (
            "OPENCODE_SESSION_ID",
            "ORCHESTRATION_PROJECT",
            "ORCHESTRATION_PLUGIN_INVOCATION",
            "ORCHESTRATION_PLUGIN_TOKEN",
        ):
            env.pop(key, None)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        cls.validate = subprocess.run(
            [
                sys.executable,
                "-B",
                str(cls.root / "orchestration/orchctl.py"),
                "--project",
                cls.pid,
                "validate",
            ],
            cwd=cls.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=120.0,
            shell=False,
            check=False,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_large_fixture_validates_with_copied_real_orchctl(self) -> None:
        self.assertEqual(
            self.validate.returncode,
            0,
            self.validate.stdout[-2000:] + self.validate.stderr[-2000:],
        )
        payload = json.loads(self.validate.stdout)
        self.assertIs(payload["ok"], True)
        self.assertEqual(payload["errors"], [])
        self.assertIs(payload["model_consistency"]["pass"], True)
        self.assertEqual(payload["model_consistency"]["configured_agents"], 29)

    def test_workflow_scale_matches_canonical_scale_json_and_budget(self) -> None:
        data = workflow.build_workflow_data(self.cfg, self.pid)
        for key in (
            "project_id",
            "stage",
            "plan_version",
            "approved_plan_version",
            "current_wave",
            "has_plan",
            "plan_status",
            "empty_message",
            "wave_order",
            "edges",
            "wave_edges",
            "agent_assignments",
            "freshness_summary",
            "derived",
            "authority_note",
        ):
            self.assertEqual(data[key], self.doc[key], key)

        plan_objectives = {
            item["id"]: item.get("objective")
            for item in self.state["plan"]["tasks"]
        }
        self.assertEqual(len(plan_objectives), 300)
        self.assertEqual(len(data["nodes"]), len(self.doc["nodes"]))
        self.assertEqual(
            [node["id"] for node in data["nodes"]],
            [node["id"] for node in self.doc["nodes"]],
        )
        for actual, expected in zip(data["nodes"], self.doc["nodes"]):
            self.assertEqual(set(actual), set(expected) | {"objective"})
            for key in expected:
                self.assertEqual(actual[key], expected[key], (actual["id"], key))
            self.assertEqual(
                actual["objective"],
                plan_objectives[actual["id"]],
                actual["id"],
            )

        self.assertEqual(len(data["nodes"]), 300)
        self.assertEqual(len(data["edges"]), 299)
        self.assertEqual(len(data["wave_edges"]), 19)
        self.assertEqual(len(data["waves"]), 20)
        self.assertEqual(len(data["agent_assignments"]), 300)
        self.assertEqual(len(data["freshness_summary"]["counts"]), 9)
        self.assertEqual(
            sum(data["freshness_summary"]["counts"].values()),
            len(self.state["tasks"]),
        )

        for actual, expected in zip(data["waves"], self.doc["waves"]):
            for key in (
                "id",
                "objective",
                "status",
                "depends_on",
                "task_ids",
                "generation",
                "plan_review_gates",
                "required_dimensions",
                "is_current",
                "started_at",
                "accepted_at",
                "agent_assignment_summary",
            ):
                self.assertEqual(actual[key], expected[key], (actual["id"], key))
            self.assertEqual(
                actual["gate_summary"],
                redaction.redact(
                    gates.execution_gate_summary(
                        self.state, actual["id"], self.config
                    ),
                    data_root=self.root,
                ),
                actual["id"],
            )
            for key in (
                "scope",
                "plan_version",
                "wave",
                "wave_generation",
                "round",
                "required_dimensions",
                "dimensions",
                "missing_dimensions",
                "failed_dimensions",
                "gate_status",
                "scoped_review_ids",
                "effective_open_blocking_findings",
                "effective_open_blocking_findings_count",
                "effective_scope",
                "derived",
            ):
                self.assertEqual(
                    actual["gate_summary"][key],
                    expected["gate_summary"][key],
                    (actual["id"], key),
                )
            self.assertEqual(
                set(actual["gate_summary"]["present_dimensions"]),
                set(expected["gate_summary"]["present_dimensions"]),
                actual["id"],
            )
            self.assertEqual(
                actual["gate_summary"]["present_dimensions"],
                sorted(expected["gate_summary"]["present_dimensions"]),
                actual["id"],
            )

        body = canonical_json_bytes(data)
        self.assertLessEqual(len(body), WORKFLOW_MAX_PAYLOAD_BYTES)
        self.assertEqual(
            json.dumps(data, sort_keys=True),
            json.dumps(workflow.build_workflow_data(self.cfg, self.pid), sort_keys=True),
        )
        response = workflow.build_workflow_response(self.cfg, self.pid)
        self.assertEqual(
            response["revision"],
            store.compute_revision(self.info.state_path.read_bytes()),
        )

    def test_workflow_scale_indexed_context_no_full_history_scan(self) -> None:
        snapshot = store.load_snapshot(self.cfg, self.pid)
        self.assertEqual(len(snapshot.history), 2000)
        history_iterations = [0]
        bucket_iterations = [0]

        class CountingList(list):
            def __init__(self, items: Any, counter: list[int]) -> None:
                super().__init__(items)
                self._counter = counter

            def __iter__(self):
                self._counter[0] += len(self)
                return super().__iter__()

        wrapped_state = dict(snapshot.state)
        wrapped_state["history"] = CountingList(
            snapshot.state["history"], history_iterations
        )
        wrapped_history = CountingList(snapshot.history, history_iterations)
        wrapped_buckets = {
            tid: CountingList(items, bucket_iterations)
            for tid, items in snapshot.index.history_by_task.items()
        }
        new_index = type(snapshot.index)(
            **{
                **{
                    field_name: getattr(snapshot.index, field_name)
                    for field_name in snapshot.index.__dataclass_fields__
                },
                "history_by_task": wrapped_buckets,
            }
        )
        from dataclasses import replace

        instrumented = replace(
            snapshot,
            state=wrapped_state,
            history=wrapped_history,
            index=new_index,
        )
        data = workflow.workflow_data_for_snapshot(
            instrumented, data_root=self.root, clock=lambda: FIXED_NOW
        )
        self.assertEqual(len(data["nodes"]), 300)
        self.assertEqual(len(data["edges"]), 299)
        # The full canonical history is never scanned per node or per request
        # when the shared snapshot index is present.
        self.assertEqual(history_iterations[0], 0)
        # Only per-task indexed history buckets are visited, bounded by the
        # number of canonical history entries (+O(1) lookup per task).
        self.assertLessEqual(bucket_iterations[0], len(snapshot.history))
        self.assertLessEqual(
            bucket_iterations[0] + len(data["nodes"]),
            len(snapshot.history) + len(snapshot.tasks),
        )

    def test_task_detail_scale_payload_budget(self) -> None:
        detail = workflow.build_task_detail_data(self.cfg, self.pid, "T-001")
        self.assertEqual(detail["id"], "T-001")
        self.assertLessEqual(len(canonical_json_bytes(detail)), TASK_DETAIL_MAX_PAYLOAD_BYTES)
        self.assertEqual(
            detail,
            workflow.build_task_detail_data(self.cfg, self.pid, "T-001"),
        )
        serialized = json.dumps(detail, ensure_ascii=False)
        self.assertNotIn(str(self.root), serialized)
        self.assertNotIn("session_id", serialized)


if __name__ == "__main__":
    unittest.main()
