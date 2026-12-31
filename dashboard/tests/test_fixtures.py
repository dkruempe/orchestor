"""Tests for temp-root fixtures, copied real orchctl validation, variants and preflight."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from dashboard import gates, paths, store
from dashboard.config import DashboardConfig
from dashboard.tests import fixtures, preflight


def _hash_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _tree_fingerprint(root: Path) -> dict[str, tuple]:
    result: dict[str, tuple] = {}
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
                result[rel] = ("file", digest, st.st_mode & 0o777)
    return result


def _has_pycache(root: Path) -> bool:
    for path in root.rglob("*"):
        if path.name == "__pycache__" or path.suffix in (".pyc", ".pyo"):
            return True
    return False


def _sanitized_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in (
        "OPENCODE_SESSION_ID",
        "ORCHESTRATION_PROJECT",
        "ORCHESTRATION_PLUGIN_INVOCATION",
        "ORCHESTRATION_PLUGIN_TOKEN",
    ):
        env.pop(key, None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_orchctl(root: Path, project_id: str | None, *args: str, timeout: float = 90.0) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-B", str(root / "orchestration/orchctl.py")]
    if project_id:
        command += ["--project", project_id]
    command += list(args)
    return subprocess.run(
        command,
        cwd=root,
        env=_sanitized_env(),
        capture_output=True,
        text=True,
        timeout=timeout,
        shell=False,
        check=False,
    )


def temp_root() -> tempfile.TemporaryDirectory[str]:
    return tempfile.TemporaryDirectory(prefix="dashboard-fixture-test-")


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


def _old_execution_blocker_review(
    project_id: str,
    *,
    rid: str,
    finding_id: str,
    wave: str = "W1",
    generation: int = 0,
) -> dict[str, Any]:
    return {
        "id": rid,
        "phase": "execution",
        "reviewer": "security-reviewer",
        "dimension": "security",
        "verdict": "FAIL",
        "summary": "Historical generation failed security review.",
        "file": f".autonomous/projects/{project_id}/REVIEWS/execution/security-review-{wave}-gen{generation}.json",
        "created_at": "2026-12-30T11:00:00+00:00",
        "findings": [
            {
                "id": finding_id,
                "review_id": rid,
                "severity": "High",
                "category": "security",
                "description": "Historical wave-wide blocking finding.",
                "evidence": "REVIEWS/index.md",
                "component": f"wave {wave}",
                "fix": "Resolve with evidence.",
                "acceptance": "Reviewer confirms.",
                "status": "OPEN",
                "resolution": None,
                "resolved_at": None,
            }
        ],
        "wave": wave,
        "wave_generation": generation,
    }


class EngineAndHealthyFixtureTests(unittest.TestCase):
    def test_engine_prerequisites_copied_with_synthetic_0600_token(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            self.assertTrue((root / "orchestration/orchctl.py").is_file())
            self.assertTrue((root / "orchestration/config.json").is_file())
            self.assertTrue((root / "orchestration/agent-catalog.json").is_file())
            self.assertTrue((root / "opencode.json").is_file())
            self.assertTrue((root / ".opencode/plugins/model-lock.ts").is_file())
            agents = sorted((root / ".opencode/agents").glob("*.md"))
            self.assertEqual(len(agents), 29)
            self.assertTrue(all(not p.is_symlink() for p in agents))
            catalog = json.loads((root / "orchestration/agent-catalog.json").read_text(encoding="utf-8"))
            self.assertEqual(len(catalog["agents"]), 29)
            self.assertEqual({p.stem for p in agents}, set(catalog["agents"]))
            token_path = root / ".opencode/plugins/.runtime-token"
            self.assertTrue(token_path.is_file())
            self.assertFalse(token_path.is_symlink())
            self.assertEqual(stat.S_IMODE(os.stat(token_path).st_mode), 0o600)
            self.assertEqual(token_path.read_text(encoding="utf-8"), fixtures.DEFAULT_TOKEN + "\n")
            lock = info.state["project"]["model_lock"]
            self.assertEqual(lock["plugin_token_sha256"], _hash_file(token_path))
            self.assertEqual(info.token_sha256, _hash_file(token_path))
            self.assertEqual(lock["plugin_sha256"], _hash_file(root / ".opencode/plugins/model-lock.ts"))
            self.assertEqual(info.plugin_sha256, lock["plugin_sha256"])
            self.assertTrue(info.lock_path.is_file())
            self.assertFalse(info.lock_path.is_symlink())
            self.assertFalse(info.lock_path.is_dir())

    def test_healthy_fixture_real_orchctl_validate_and_recover(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            before = _tree_fingerprint(root)
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])
            self.assertEqual(payload["warnings"], [])
            self.assertEqual(payload["counts"], {"errors": 0, "warnings": 0})
            self.assertEqual(payload["model_consistency"]["configured_agents"], 29)
            self.assertEqual(payload["model_consistency"]["consistent_agents"], 29)
            self.assertIs(payload["model_consistency"]["pass"], True)
            self.assertNotIn(str(root), validate.stdout)
            self.assertNotIn(str(root), validate.stderr)
            self.assertEqual(_tree_fingerprint(root), before)
            self.assertFalse(_has_pycache(root))

            recover = run_orchctl(root, info.project_id, "recover")
            self.assertEqual(recover.returncode, 0, recover.stdout + recover.stderr)
            recover_payload = json.loads(recover.stdout)
            self.assertEqual(recover_payload["model_consistency"], payload["model_consistency"])
            self.assertEqual(recover_payload["validation_errors"], [])
            self.assertEqual(_tree_fingerprint(root), before)

            status = run_orchctl(root, info.project_id, "status")
            self.assertEqual(status.returncode, 0, status.stdout + status.stderr)
            status_payload = json.loads(status.stdout)
            self.assertEqual(status_payload["model_consistency"], payload["model_consistency"])
            self.assertEqual(status_payload["model_lock"], payload["model_lock"])
            self.assertEqual(status_payload["model_lock"]["model_id"], fixtures.MODEL_ID)
            self.assertEqual(_tree_fingerprint(root), before)

    def test_healthy_fixture_layout_evidence_and_store_integration(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            state = info.state
            self.assertEqual(len(state["tasks"]), 20)
            self.assertEqual(len(state["waves"]), 4)
            self.assertEqual(len(state["wave_order"]), 4)
            self.assertEqual(len(state["history"]), 120)
            statuses = {task["status"] for task in state["tasks"].values()}
            self.assertEqual(statuses, {"PENDING", "IN_PROGRESS", "COMPLETED", "FAILED", "BLOCKED"})
            self.assertEqual(state["stage"], "EXECUTING")
            self.assertEqual(state["current_wave"], "W4")
            self.assertEqual(state["project"]["model_lock"]["version"], 1)
            self.assertGreaterEqual(len(state["reviews"]), 8 + 3 * 3)
            self.assertTrue(any(r["findings"] for r in state["reviews"]))
            self.assertGreaterEqual(len(state["project"]["model_lock"]["runtime_observations"]), 2)
            self.assertGreaterEqual(len(state["project"]["model_lock"]["delegation_checks"]), 2)

            project_dir = info.project_dir
            for name in (
                "IDEA.md",
                "REQUIREMENTS.md",
                "ASSUMPTIONS.md",
                "ARCHITECTURE.md",
                "PLAN.md",
                "WAVES.md",
                "EXECUTION_DAG.md",
                "STATE.md",
                "RECOVERY.md",
                "DECISIONS.md",
                "REVIEWS/index.md",
                "QUALITY/testing.md",
            ):
                self.assertTrue((project_dir / name).is_file(), name)
            discovery = project_dir / "PLANNING/discovery.json"
            plan = project_dir / "PLANNING/plan-v1.json"
            self.assertEqual(_hash_file(discovery), state["requirements"]["sha256"])
            self.assertEqual(_hash_file(plan), state["plan"]["sha256"])
            self.assertEqual(info.state_path.read_bytes(), (project_dir / "state.json").read_bytes())
            self.assertEqual(info.config_path.read_bytes(), (root / "orchestration/config.json").read_bytes())

            completed = [t for t in state["tasks"].values() if t["status"] == "COMPLETED"]
            self.assertGreaterEqual(len(completed), 16)
            for task in completed:
                result_path = root / task["result_file"]
                self.assertTrue(result_path.is_file(), task["result_file"])
                self.assertEqual(_hash_file(result_path), task["result_sha256"])
                result = json.loads(result_path.read_text(encoding="utf-8"))
                self.assertEqual(result["status"], "completed")
                self.assertEqual(result["agent"], task["agent"])
                self.assertEqual(result["summary"], task["summary"])
                self.assertEqual(set(result["files_changed"]), set(task["files_changed"]))
                self.assertTrue(result["tests"])
                self.assertTrue(all(t["exit_code"] == 0 for t in result["tests"]))
                for deliverable in task["deliverables"]:
                    path = root / deliverable
                    self.assertTrue(path.is_file())
                    self.assertFalse(path.is_symlink())
                self.assertTrue((project_dir / "TASKS" / f"{task['id']}.md").is_file())

            for review in state["reviews"]:
                evidence = root / review["file"]
                self.assertTrue(evidence.is_file(), review["file"])
                self.assertEqual(_hash_file(evidence), review["sha256"])
                raw = json.loads(evidence.read_text(encoding="utf-8"))
                self.assertEqual(raw["verdict"], review["verdict"])
                self.assertEqual(raw["dimension"], review["dimension"])

            before = _tree_fingerprint(root)
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.project_id, info.project_id)
            self.assertEqual(len(snapshot.tasks), 20)
            self.assertEqual(snapshot.revision, store.compute_revision(info.state_path.read_bytes()))
            self.assertTrue(snapshot.lock_acquired)
            entries = store.list_projects(DashboardConfig(data_root=root))
            self.assertEqual([e.project_id for e in entries], [info.project_id])
            self.assertFalse(entries[0].degraded)
            self.assertEqual(_tree_fingerprint(root), before)

    def test_fixture_build_and_real_validate_do_not_modify_repository_files(self) -> None:
        protected = [
            fixtures.REPO_ROOT / "orchestration/orchctl.py",
            fixtures.REPO_ROOT / "orchestration/config.json",
            fixtures.REPO_ROOT / "orchestration/agent-catalog.json",
            fixtures.REPO_ROOT / ".opencode/plugins/model-lock.ts",
            fixtures.REPO_ROOT / "opencode.json",
            fixtures.REPO_ROOT / fixtures.SCALE_FIXTURE_REL,
        ]
        before = {str(p): _hash_file(p) for p in protected if p.is_file()}
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            proc = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        after = {str(p): _hash_file(p) for p in protected if p.is_file()}
        self.assertEqual(before, after)


class LargeFixtureAndScaleJsonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = temp_root()
        cls.root = Path(cls._tmp.name)
        cls.info = fixtures.build_large_root(cls.root)
        cls.before = _tree_fingerprint(cls.root)
        cls.validate = run_orchctl(cls.root, cls.info.project_id, "validate", timeout=120.0)
        cls.after_validate = _tree_fingerprint(cls.root)
        cls.recover = run_orchctl(cls.root, cls.info.project_id, "recover", timeout=120.0)
        cls.after_recover = _tree_fingerprint(cls.root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_large_fixture_real_orchctl_validate_and_recover(self) -> None:
        self.assertEqual(self.validate.returncode, 0, self.validate.stdout[-2000:] + self.validate.stderr[-2000:])
        payload = json.loads(self.validate.stdout)
        self.assertIs(payload["ok"], True)
        self.assertEqual(payload["errors"], [])
        self.assertEqual(payload["warnings"], [])
        self.assertEqual(payload["model_consistency"]["configured_agents"], 29)
        self.assertEqual(payload["model_consistency"]["consistent_agents"], 29)
        self.assertIs(payload["model_consistency"]["pass"], True)
        self.assertNotIn(str(self.root), self.validate.stdout)
        self.assertEqual(self.after_validate, self.before)
        self.assertFalse(_has_pycache(self.root))

        self.assertEqual(self.recover.returncode, 0, self.recover.stdout[-2000:] + self.recover.stderr[-2000:])
        recover_payload = json.loads(self.recover.stdout)
        self.assertEqual(recover_payload["model_consistency"], payload["model_consistency"])
        self.assertEqual(recover_payload["validation_errors"], [])
        self.assertEqual(self.after_recover, self.before)

    def test_large_fixture_counts_statuses_and_evidence(self) -> None:
        state = self.info.state
        self.assertEqual(len(state["tasks"]), 300)
        self.assertEqual(len(state["waves"]), 20)
        self.assertEqual(len(state["wave_order"]), 20)
        self.assertEqual(len(state["history"]), 2000)
        self.assertEqual(state["current_wave"], "W20")
        accepted = [w for w in state["waves"].values() if w["status"] == "ACCEPTED"]
        self.assertEqual(len(accepted), 19)
        self.assertEqual(state["waves"]["W20"]["status"], "IN_PROGRESS")
        status_counts: dict[str, int] = {}
        for task in state["tasks"].values():
            status_counts[task["status"]] = status_counts.get(task["status"], 0) + 1
        self.assertEqual(
            status_counts,
            {"COMPLETED": 286, "PENDING": 11, "IN_PROGRESS": 1, "FAILED": 1, "BLOCKED": 1},
        )
        completed = [t for t in state["tasks"].values() if t["status"] == "COMPLETED"]
        self.assertTrue(all(t.get("result_file") for t in completed))
        self.assertTrue(all(t.get("deliverables") for t in completed))
        sample_result = self.root / completed[0]["result_file"]
        self.assertTrue(sample_result.is_file())
        self.assertEqual(_hash_file(sample_result), completed[0]["result_sha256"])
        for deliverable in completed[0]["deliverables"]:
            self.assertTrue((self.root / deliverable).is_file())
        self.assertTrue(any(r["findings"] for r in state["reviews"]))
        self.assertGreaterEqual(len(state["project"]["model_lock"]["runtime_observations"]), 2)
        self.assertGreaterEqual(len(state["project"]["model_lock"]["delegation_checks"]), 2)
        self.assertTrue(any(r["phase"] == "execution" and r["wave"] == "W20" for r in state["reviews"]) is False)
        for review in state["reviews"]:
            self.assertTrue((self.root / review["file"]).is_file(), review["file"])

    def test_scale_json_is_deterministic_and_matches_python_fixture(self) -> None:
        path = fixtures.REPO_ROOT / fixtures.SCALE_FIXTURE_REL
        self.assertTrue(path.is_file())
        text = path.read_text(encoding="utf-8")
        self.assertEqual(text, fixtures.generate_scale_fixture_json())
        self.assertEqual(fixtures.generate_scale_fixture_json(), fixtures.generate_scale_fixture_json())
        doc = fixtures.load_scale_fixture()
        self.assertEqual(doc, fixtures.build_scale_fixture_document())
        self.assertEqual(doc["fixture"], "scale-300")
        self.assertTrue(doc["canonical"])
        counts = doc["counts"]
        self.assertEqual(counts["tasks"], 300)
        self.assertEqual(counts["waves"], 20)
        self.assertEqual(counts["events"], 2000)
        self.assertEqual(counts["task_edges"], 299)
        self.assertEqual(counts["wave_edges"], 19)
        self.assertEqual(counts["accepted_waves"], 19)
        self.assertEqual(
            counts["status"],
            {"PENDING": 11, "IN_PROGRESS": 1, "COMPLETED": 286, "FAILED": 1, "BLOCKED": 1},
        )
        self.assertEqual(
            counts["freshness"],
            {
                "ACTIVE": 1,
                "WAITING": 11,
                "IDLE": 0,
                "COMPLETED": 285,
                "FAILED": 1,
                "BLOCKED": 1,
                "REVIEWING": 1,
                "STALE": 0,
                "UNKNOWN": 0,
            },
        )
        state = self.info.state
        self.assertEqual(len(state["history"]), doc["counts"]["events"])
        self.assertEqual(doc["wave_order"], state["wave_order"])
        self.assertEqual(len(doc["nodes"]), len(state["tasks"]))
        self.assertEqual(len(doc["edges"]), counts["task_edges"])
        self.assertEqual(len(doc["wave_edges"]), counts["wave_edges"])
        self.assertEqual(len(doc["waves"]), len(state["waves"]))
        self.assertEqual(len(doc["agent_assignments"]), 300)

        dependents: dict[str, list[str]] = {tid: [] for tid in state["tasks"]}
        for tid, task in state["tasks"].items():
            for dep in task["depends_on"]:
                dependents[dep].append(tid)
        for values in dependents.values():
            values.sort()
        for node in doc["nodes"]:
            task = state["tasks"][node["id"]]
            self.assertEqual(node["id"], task["id"])
            self.assertEqual(node["title"], task["title"])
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
            self.assertEqual(node["dependents"], dependents[task["id"]])
            self.assertEqual(node["attempts"], task["attempts"])
            self.assertEqual(node["started_at"], task["started_at"])
            self.assertEqual(node["completed_at"], task["completed_at"])
        expected_edges = sorted(
            (
                {"id": f"task_dependency:{dep}->{tid}", "source": dep, "target": tid, "kind": "task_dependency"}
                for tid, task in state["tasks"].items()
                for dep in task["depends_on"]
            ),
            key=lambda item: (item["source"], item["target"]),
        )
        self.assertEqual(doc["edges"], expected_edges)
        expected_wave_edges = sorted(
            (
                {"source": dep, "target": wid, "kind": "wave_dependency"}
                for wid, wave in state["waves"].items()
                for dep in wave["depends_on"]
            ),
            key=lambda item: (item["source"], item["target"]),
        )
        self.assertEqual(doc["wave_edges"], expected_wave_edges)
        for wave_doc in doc["waves"]:
            wave = state["waves"][wave_doc["id"]]
            self.assertEqual(wave_doc["status"], wave["status"])
            self.assertEqual(wave_doc["depends_on"], wave["depends_on"])
            self.assertEqual(wave_doc["task_ids"], wave["tasks"])
            self.assertEqual(wave_doc["generation"], wave["generation"])
            self.assertEqual(wave_doc["is_current"], wave_doc["id"] == state["current_wave"])
            expected_gate = "PENDING" if wave_doc["is_current"] else "PASS"
            self.assertEqual(wave_doc["gate_summary"]["gate_status"], expected_gate)


class TwentyProjectsTests(unittest.TestCase):
    def test_twenty_projects_root_is_valid_and_listable(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_twenty_projects_root(root)
            self.assertEqual(info.extra["count"], 20)
            project_ids = sorted(info.extra["project_ids"])
            self.assertEqual(len(project_ids), 20)
            self.assertIn(fixtures.LARGE_PROJECT_ID, project_ids)
            project_dirs = sorted(p.name for p in (root / ".autonomous/projects").iterdir() if p.is_dir())
            self.assertEqual(project_dirs, project_ids)
            large_state = json.loads((root / ".autonomous/projects" / fixtures.LARGE_PROJECT_ID / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(len(large_state["tasks"]), 300)
            self.assertEqual(len(large_state["waves"]), 20)
            self.assertEqual(len(large_state["history"]), 2000)
            before = _tree_fingerprint(root)
            entries = store.list_projects(DashboardConfig(data_root=root))
            self.assertEqual([e.project_id for e in entries], project_ids)
            self.assertTrue(all(not e.degraded for e in entries))
            self.assertEqual(_tree_fingerprint(root), before)
            small = run_orchctl(root, "project-01", "validate")
            self.assertEqual(small.returncode, 0, small.stdout + small.stderr)
            small_payload = json.loads(small.stdout)
            self.assertIs(small_payload["ok"], True)
            self.assertEqual(small_payload["errors"], [])


class LockVariantTests(unittest.TestCase):
    def test_lock_variants_are_structured_and_safe_for_store(self) -> None:
        variants = {
            "lock-absent": lambda lock: self.assertFalse(lock.exists()),
            "lock-readonly": lambda lock: (
                self.assertTrue(lock.is_file()),
                self.assertFalse(lock.is_symlink()),
                self.assertEqual(stat.S_IMODE(os.stat(lock).st_mode), 0o444),
            ),
            "lock-symlink": lambda lock: (
                self.assertTrue(lock.is_symlink()),
                self.assertTrue(lock.resolve().is_file()),
            ),
            "lock-unreadable": lambda lock: (
                self.assertTrue(lock.is_file()),
                self.assertEqual(stat.S_IMODE(os.stat(lock).st_mode), 0o000),
            ),
            "lock-nonregular": lambda lock: self.assertTrue(lock.is_dir()),
        }
        for variant, checker in variants.items():
            with self.subTest(variant=variant):
                with temp_root() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    lock = root / ".autonomous/.lock"
                    checker(lock)
                    info_payload = json.loads(info.state_path.read_text(encoding="utf-8"))
                    self.assertEqual(info_payload["project_id"], info.project_id)
                    before = _tree_fingerprint(root)
                    snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
                    self.assertEqual(len(snapshot.tasks), 20)
                    self.assertEqual(_tree_fingerprint(root), before)
                    if variant == "lock-symlink":
                        self.assertFalse(snapshot.lock_acquired)
                    if variant == "lock-readonly":
                        self.assertTrue(snapshot.lock_acquired)


class DegradedVariantTests(unittest.TestCase):
    def _assert_store_error(self, root: Path, project_id: str, expected_code: str) -> None:
        with self.assertRaises(store.StoreError) as caught:
            store.load_snapshot(DashboardConfig(data_root=root), project_id)
        self.assertEqual(caught.exception.code, expected_code)

    def test_corrupt_and_missing_variants(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-state")
            with self.assertRaises(json.JSONDecodeError):
                json.loads((root / ".autonomous/projects" / info.project_id / "state.json").read_text(encoding="utf-8"))
            self._assert_store_error(root, info.project_id, "corrupt_state")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-config")
            self._assert_store_error(root, info.project_id, "corrupt_config")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "corrupt-catalog")
            with self.assertRaises(json.JSONDecodeError):
                json.loads((root / "orchestration/agent-catalog.json").read_text(encoding="utf-8"))
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.project_id, info.project_id)

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "missing-state-fields")
            self.assertNotIn("stage", info.state)
            self.assertNotIn("tasks", info.state)
            self._assert_store_error(root, info.project_id, "corrupt_state")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "config-missing-policy")
            cfg = json.loads((info.project_dir / "config.json").read_text(encoding="utf-8"))
            self.assertNotIn("model_policy", cfg)
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertNotIn("model_policy", snapshot.config)
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertNotEqual(validate.returncode, 0)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], False)
            self.assertTrue(any("model_policy" in err for err in payload["errors"]))

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "missing-config")
            self.assertFalse(info.config_path.exists())
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.project_id, info.project_id)
            self.assertIn("model_policy", snapshot.config)

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "missing-state")
            self.assertFalse(info.state_path.exists())
            self._assert_store_error(root, info.project_id, "project_not_found")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "missing-catalog")
            self.assertFalse((root / "orchestration/agent-catalog.json").exists())
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.project_id, info.project_id)

    def test_unreadable_variants_record_mode_and_degrade_when_non_root(self) -> None:
        non_root = hasattr(os, "geteuid") and os.geteuid() != 0
        for variant in ("unreadable-state", "unreadable-config", "unreadable-document"):
            with self.subTest(variant=variant):
                with temp_root() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    target = info.extra["unreadable_path"]
                    self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0)
                    try:
                        if non_root:
                            with self.assertRaises(PermissionError):
                                target.read_text(encoding="utf-8")
                            if variant == "unreadable-state":
                                self._assert_store_error(root, info.project_id, "state_unreadable")
                            elif variant == "unreadable-config":
                                self._assert_store_error(root, info.project_id, "config_unreadable")
                            else:
                                snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
                                self.assertEqual(snapshot.project_id, info.project_id)
                                with self.assertRaises(paths.PathValidationError) as caught:
                                    paths.read_project_document(root, info.project_id, "IDEA.md")
                                self.assertEqual(caught.exception.code, "unreadable")
                    finally:
                        os.chmod(target, 0o600)

    def test_symlink_variants_are_detected_and_rejected(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "symlink-project")
            self.assertTrue(info.extra["symlink"].is_symlink())
            entries = store.list_projects(DashboardConfig(data_root=root))
            self.assertEqual([e.project_id for e in entries], [info.project_id])
            self.assertNotIn("linked-project", [e.project_id for e in entries])

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "symlink-state")
            self.assertTrue(info.state_path.is_symlink())
            self._assert_store_error(root, info.project_id, "symlink_rejected")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "symlink-document")
            self.assertTrue(info.extra["symlink"].is_symlink())
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.project_id, info.project_id)
            with self.assertRaises(paths.PathValidationError) as caught:
                paths.read_project_document(root, info.project_id, "IDEA.md")
            self.assertEqual(caught.exception.code, "symlink_rejected")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "symlink-static")
            static_root = info.extra["static_root"]
            self.assertTrue((static_root / "index.html").is_file())
            self.assertFalse((static_root / "index.html").is_symlink())
            self.assertTrue(info.extra["symlink"].is_symlink())
            self.assertTrue((static_root / "app.css").is_file())

        for variant, rel in (
            ("symlink-agent", ".opencode/agents/backend-engineer.md"),
            ("symlink-plugin", ".opencode/plugins/model-lock.ts"),
            ("symlink-opencode-json", "opencode.json"),
        ):
            with self.subTest(variant=variant):
                with temp_root() as tmp:
                    root = Path(tmp)
                    info = fixtures.build_variant_root(root, variant)
                    link = root / rel
                    self.assertTrue(link.is_symlink())
                    self.assertTrue(link.resolve().is_file())
                    self.assertTrue(link.resolve().is_relative_to(root))
                    snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
                    self.assertEqual(snapshot.project_id, info.project_id)
                    validate = run_orchctl(root, info.project_id, "validate")
                    self.assertNotEqual(validate.returncode, 0)
                    payload = json.loads(validate.stdout)
                    self.assertIs(payload["ok"], False)
                    self.assertTrue(payload["errors"])


class CanaryAndRichVariantTests(unittest.TestCase):
    def test_canary_fixture_exposes_canaries_in_state_and_safe_token(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "canary")
            self.assertEqual(info.token, fixtures.CANARY_TOKEN)
            token_path = root / ".opencode/plugins/.runtime-token"
            self.assertEqual(stat.S_IMODE(os.stat(token_path).st_mode), 0o600)
            self.assertTrue(token_path.read_text(encoding="utf-8").startswith(fixtures.CANARY_TOKEN))
            state = info.state
            raw = info.state_path.read_text(encoding="utf-8")
            self.assertIn(fixtures.CANARY_SES_SESSION, raw)
            self.assertIn(fixtures.CANARY_NON_SES_SESSION, raw)
            self.assertIn(fixtures.CANARY_NON_SES_SOURCE, raw)
            self.assertNotIn(fixtures.CANARY_TOKEN, raw)
            lock = state["project"]["model_lock"]
            self.assertEqual(lock["plugin_token_sha256"], info.token_sha256)
            self.assertEqual(lock["source_session_id"], fixtures.CANARY_SES_SESSION)
            self.assertIn(fixtures.CANARY_SES_SESSION, lock["orchestrator_sessions"])
            self.assertIn(fixtures.CANARY_NON_SES_SESSION, lock["orchestrator_sessions"])
            canary_event = [
                e
                for e in state["history"]
                if e["event"] == "task_progress" and e.get("details", {}).get("session") == fixtures.CANARY_SES_SESSION
            ]
            self.assertTrue(canary_event)
            self.assertEqual(canary_event[0]["details"]["session_id"], fixtures.CANARY_NON_SES_SESSION)
            self.assertTrue(
                any(task.get("session_id") == fixtures.CANARY_NON_SES_SESSION for task in state["tasks"].values())
            )
            self.assertTrue(
                any(review.get("session_id") in (fixtures.CANARY_SES_SESSION, fixtures.CANARY_NON_SES_SESSION, fixtures.CANARY_NON_SES_SOURCE) for review in state["reviews"])
            )
            self.assertTrue(
                any(obs.get("session_id") in (fixtures.CANARY_SES_SESSION, fixtures.CANARY_NON_SES_SESSION) for obs in lock["runtime_observations"])
            )
            self.assertTrue(
                any(
                    check.get("child_session_id") in (fixtures.CANARY_SES_SESSION, fixtures.CANARY_NON_SES_SESSION)
                    or check.get("parent_session_id") in (fixtures.CANARY_SES_SESSION, fixtures.CANARY_NON_SES_SOURCE)
                    for check in lock["delegation_checks"]
                )
            )
            self.assertTrue(any(v.get("session_id") == fixtures.CANARY_NON_SES_SESSION for v in lock["violations"]))
            self.assertTrue(
                any(
                    fixtures.CANARY_SES_SESSION in finding.get("description", "")
                    for review in state["reviews"]
                    for finding in review["findings"]
                )
            )
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])

    def test_blockers_approvals_findings_variant_is_structured_and_valid(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "blockers-approvals-findings")
            state = info.state
            self.assertEqual(state["stage"], "BLOCKED")
            self.assertEqual(state["blocked_from"], "EXECUTING")
            self.assertEqual(state["blockers"][0]["status"], "OPEN")
            self.assertEqual(state["approvals"][0]["status"], "REQUESTED")
            fail_reviews = [r for r in state["reviews"] if r["verdict"] == "FAIL"]
            self.assertTrue(fail_reviews)
            severities = {f["severity"] for r in fail_reviews for f in r["findings"] if f["status"] == "OPEN"}
            self.assertIn("High", severities)
            self.assertIn("Mid", severities)
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])

    def test_review_scopes_variant_covers_versions_generations_rounds(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "review-scopes")
            state = info.state
            plan_versions = {r.get("plan_version") for r in state["reviews"] if r["phase"] == "planning"}
            self.assertEqual(plan_versions, {0, 1})
            exec_scopes = {
                r.get("wave_generation")
                for r in state["reviews"]
                if r["phase"] == "execution" and r.get("wave") == "W1"
            }
            self.assertEqual(exec_scopes, {0, 1})
            final_rounds = {r.get("round") for r in state["reviews"] if r["phase"] == "final"}
            self.assertEqual(final_rounds, {0, 1})
            self.assertEqual(state["final_round"], 1)
            for review in state["reviews"]:
                self.assertTrue((root / review["file"]).is_file(), review["file"])
                self.assertEqual(_hash_file(root / review["file"]), review["sha256"])
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])

    def test_migrations_variant_validates_and_reports_version_two(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "migrations")
            state = info.state
            lock = state["project"]["model_lock"]
            self.assertEqual(lock["version"], 2)
            self.assertEqual(lock["model_id"], fixtures.MIGRATED_MODEL_ID)
            self.assertEqual(len(lock["migrations"]), 1)
            self.assertEqual(lock["migrations"][0]["version"], 2)
            self.assertEqual(lock["migrations"][0]["to_model_id"], fixtures.MIGRATED_MODEL_ID)
            approval = state["approvals"][0]
            self.assertEqual(approval["status"], "GRANTED")
            self.assertEqual(approval["consumed_by_migration"], 2)
            self.assertTrue(
                any(d["id"] == "ADR-002" and (root / d["file"]).is_file() for d in state["decisions"])
            )
            self.assertEqual(sum(1 for e in state["history"] if e["event"] == "model_lock_created"), 1)
            self.assertEqual(sum(1 for e in state["history"] if e["event"] == "model_migrated"), 1)
            obs_versions = {o["lock_version"] for o in lock["runtime_observations"]}
            self.assertEqual(obs_versions, {1, 2})
            check_versions = {c["lock_version"] for c in lock["delegation_checks"]}
            self.assertEqual(check_versions, {1, 2})
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])
            self.assertIs(payload["model_consistency"]["pass"], True)
            self.assertEqual(payload["model_lock"]["version"], 2)
            self.assertEqual(payload["model_lock"]["model_id"], fixtures.MIGRATED_MODEL_ID)
            recover = run_orchctl(root, info.project_id, "recover")
            self.assertEqual(recover.returncode, 0, recover.stdout + recover.stderr)
            self.assertEqual(json.loads(recover.stdout)["model_consistency"], payload["model_consistency"])

    def test_open_model_violation_variant_is_detected_by_real_orchctl(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "open-model-violation")
            lock = info.state["project"]["model_lock"]
            self.assertTrue(any(v["id"] == "MV-002" and v["status"] == "OPEN" for v in lock["violations"]))
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertNotEqual(validate.returncode, 0)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], False)
            self.assertTrue(any("MV-002" in err for err in payload["errors"]))
            self.assertEqual(payload["model_consistency"]["overall"], "MISMATCH")
            self.assertIs(payload["model_consistency"]["pass"], False)
            recover = run_orchctl(root, info.project_id, "recover")
            self.assertEqual(recover.returncode, 0, recover.stdout + recover.stderr)
            recover_payload = json.loads(recover.stdout)
            self.assertEqual(recover_payload["model_consistency"], payload["model_consistency"])

    def test_no_plan_empty_history_and_empty_delegations_variants(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-projects")
            self.assertEqual(info.project_id, "")
            self.assertEqual(list((root / ".autonomous/projects").iterdir()), [])
            self.assertEqual(store.list_projects(DashboardConfig(data_root=root)), [])
            with self.assertRaises(ValueError):
                fixtures.build_variant_root(root, "no-such-variant")

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "no-plan")
            self.assertIsNone(info.state["plan"])
            self.assertEqual(info.state["tasks"], {})
            self.assertEqual(info.state["waves"], {})
            self.assertEqual(info.state["stage"], "DISCOVERY")
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-history")
            self.assertEqual(info.state["history"], [])
            snapshot = store.load_snapshot(DashboardConfig(data_root=root), info.project_id)
            self.assertEqual(snapshot.history, [])
            self.assertTrue((info.project_dir / "STATE.md").is_file())

        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "empty-delegations")
            lock = info.state["project"]["model_lock"]
            self.assertEqual(lock["runtime_observations"], [])
            self.assertEqual(lock["delegation_checks"], [])
            self.assertEqual(lock["violations"], [])
            self.assertTrue(all(not task.get("session_id") for task in info.state["tasks"].values()))
            validate = run_orchctl(root, info.project_id, "validate")
            self.assertEqual(validate.returncode, 0, validate.stdout + validate.stderr)
            payload = json.loads(validate.stdout)
            self.assertIs(payload["ok"], True)
            self.assertEqual(payload["errors"], [])


class PreflightTests(unittest.TestCase):
    def test_collect_preflight_structure_and_q_evidence(self) -> None:
        report = preflight.collect_preflight()
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["tool"], "dashboard-preflight")
        self.assertIs(report["read_only"], True)
        self.assertIs(report["installs_performed"], False)
        self.assertIs(report["network_used"], False)
        self.assertIs(report["writes_performed"], False)
        self.assertIs(report["python"]["available"], True)
        self.assertTrue(report["python"]["version"])
        self.assertIs(report["python"]["stdlib_only_runtime"], True)
        node = report["node"]
        for key in ("available", "version", "major", "test_runner_available"):
            self.assertIn(key, node)
        self.assertIsInstance(node["available"], bool)
        self.assertIsInstance(node["test_runner_available"], bool)
        browser = report["browser"]
        self.assertIsInstance(browser["available_any"], bool)
        self.assertIn("chromium", browser["candidates"])
        self.assertIsInstance(browser["found"], list)
        a11y = report["a11y"]
        self.assertIsInstance(a11y["available_any"], bool)
        self.assertIn("axe", a11y["binaries"])
        self.assertIn("playwright", a11y["python_modules"])
        questions = report["questions"]
        self.assertEqual(sorted(questions), ["Q-001", "Q-002", "Q-003", "Q-004", "Q-005", "Q-006"])
        for qid, item in questions.items():
            self.assertTrue(item["question"], qid)
            self.assertTrue(item["status"], qid)
            self.assertIsInstance(item["evidence"], dict, qid)
            self.assertTrue(item["resolution"], qid)
        self.assertEqual(questions["Q-001"]["evidence"]["node_test_runner_available"], node["test_runner_available"])
        self.assertEqual(questions["Q-002"]["evidence"]["headless_browser_available"], browser["available_any"])
        self.assertEqual(questions["Q-002"]["evidence"]["a11y_tool_available"], a11y["available_any"])
        fixture_ev = questions["Q-004"]["evidence"]["fixture"]
        self.assertIs(fixture_ev["exists"], True)
        self.assertIs(fixture_ev["readable"], True)
        self.assertEqual(fixture_ev["fixture"], "scale-300")
        self.assertEqual(fixture_ev["tasks"], 300)
        self.assertEqual(fixture_ev["waves"], 20)
        self.assertEqual(fixture_ev["events"], 2000)
        round_trip = json.loads(json.dumps(report, sort_keys=True))
        self.assertEqual(round_trip["questions"]["Q-003"]["status"], "DEFERRED_OUT_OF_SCOPE")
        self.assertEqual(round_trip["questions"]["Q-005"]["evidence"]["overview_spawns_orchctl"], False)
        self.assertEqual(round_trip["questions"]["Q-006"]["evidence"]["derived_docs_authoritative"], False)

    def test_preflight_cli_exits_zero_and_writes_nothing(self) -> None:
        preflight_path = fixtures.REPO_ROOT / "dashboard/tests/preflight.py"
        before_protected = {
            str(p): _hash_file(p)
            for p in (
                fixtures.REPO_ROOT / "orchestration/orchctl.py",
                fixtures.REPO_ROOT / ".opencode/plugins/model-lock.ts",
                fixtures.REPO_ROOT / fixtures.SCALE_FIXTURE_REL,
            )
        }
        with temp_root() as tmp:
            cwd = Path(tmp)
            before = sorted(p.relative_to(cwd).as_posix() for p in cwd.rglob("*"))
            proc = subprocess.run(
                [sys.executable, "-B", str(preflight_path), "--json"],
                cwd=cwd,
                env=_sanitized_env(),
                capture_output=True,
                text=True,
                timeout=30.0,
                shell=False,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload["tool"], "dashboard-preflight")
            self.assertEqual(payload["questions"]["Q-001"]["status"], "ANSWERED")
            after = sorted(p.relative_to(cwd).as_posix() for p in cwd.rglob("*"))
            self.assertEqual(after, before)
            self.assertEqual(proc.stderr, "")
        after_protected = {str(p): _hash_file(p) for p in map(Path, before_protected)}
        self.assertEqual(before_protected, after_protected)

    def test_preflight_source_has_no_write_or_network_operations(self) -> None:
        source = (fixtures.REPO_ROOT / "dashboard/tests/preflight.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_imports = {
            "urllib",
            "urllib.request",
            "socket",
            "http",
            "http.client",
            "requests",
            "ftplib",
            "smtplib",
            "telnetlib",
            "xmlrpc",
        }
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
        self.assertFalse(imported & forbidden_imports, imported & forbidden_imports)
        forbidden_calls = {
            "open",
            "write_text",
            "write_bytes",
            "mkdir",
            "makedirs",
            "unlink",
            "remove",
            "rmtree",
            "copy",
            "copyfile",
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name):
                self.assertNotIn(node.func.id, forbidden_calls)
            elif isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, forbidden_calls)
                if node.func.attr == "run":
                    for keyword in node.keywords:
                        if keyword.arg == "shell":
                            self.assertIsInstance(keyword.value, ast.Constant)
                            self.assertIs(keyword.value.value, False)
        self.assertNotIn("os", imported)
        self.assertNotIn("os.system", source)
        self.assertNotIn("os.popen", source)
        for token in ("pip install", "npm install", "urllib.request", "requests.get"):
            self.assertNotIn(token, source)


class FixtureGateIntegrationTests(unittest.TestCase):
    """Gate-summary parity against the healthy and variant fixtures.

    These fixture-backed assertions were moved out of T-003's
    ``test_gates.py`` so that module imports only T-001/T-002/T-003 outputs.
    """

    def test_healthy_fixture_scope_summaries_and_completed_task_pending_gate(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            config = fixtures.read_json(info.config_path)
            state = info.state

            summary = gates.summarize_gates(state, config)
            planning = summary["planning"]
            self.assertEqual(planning["plan_version"], state["plan_version"])
            self.assertEqual(planning["required_dimensions"], list(gates.DEFAULT_PLAN_REQUIRED_DIMENSIONS))
            self.assertEqual(planning["gate_status"], "PASS")
            self.assertEqual(planning["present_dimensions"], sorted(gates.DEFAULT_PLAN_REQUIRED_DIMENSIONS))
            self.assertEqual(planning["missing_dimensions"], [])
            self.assertEqual(planning["failed_dimensions"], [])
            self.assertEqual(planning["scoped_open_findings_count"], 1)
            self.assertEqual(
                [f["severity"] for f in planning["scoped_open_findings"]], ["Low"]
            )
            self.assertEqual(planning["effective_open_blocking_findings_count"], 0)
            self.assertEqual(planning["effective_scope"], "global")

            execution_by_wave = {item["wave"]: item for item in summary["execution"]}
            self.assertEqual(
                [item["wave"] for item in summary["execution"]], state["wave_order"]
            )
            self.assertEqual(
                execution_by_wave["W1"]["scoped_open_findings_count"], 1
            )
            self.assertEqual(
                execution_by_wave["W1"]["effective_open_blocking_findings_count"], 0
            )
            self.assertEqual(execution_by_wave["W1"]["gate_status"], "PASS")
            self.assertEqual(execution_by_wave["W2"]["gate_status"], "PASS")
            self.assertEqual(execution_by_wave["W3"]["gate_status"], "PASS")
            self.assertEqual(execution_by_wave["W4"]["gate_status"], "PENDING")
            self.assertEqual(
                execution_by_wave["W4"]["missing_dimensions"],
                ["code", "testing", "security"],
            )
            self.assertEqual(
                execution_by_wave["W4"]["scoped_review_ids"], []
            )

            final = summary["final"]
            self.assertEqual(final["round"], state["final_round"])
            self.assertEqual(final["gate_status"], "PENDING")
            self.assertEqual(final["missing_dimensions"], ["user_acceptance"])
            self.assertEqual(final["present_dimensions"], [])
            self.assertEqual(final["effective_open_blocking_findings_count"], 0)

            completed_in_w4 = [
                task
                for task in state["tasks"].values()
                if task["wave"] == "W4" and task["status"] == "COMPLETED"
            ]
            self.assertTrue(completed_in_w4)
            self.assertTrue(
                gates.wave_has_pending_required_gates(
                    state, "W4", config, summary
                )
            )
            self.assertTrue(
                gates.wave_has_pending_required_gates(state, "W4", config)
            )
            self.assertFalse(
                gates.wave_has_pending_required_gates(state, "W1", config, summary)
            )
            completed_in_w1 = [
                task
                for task in state["tasks"].values()
                if task["wave"] == "W1" and task["status"] == "COMPLETED"
            ]
            self.assertTrue(completed_in_w1)

    def test_review_scopes_variant_dimensions_and_effective_blockers(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "review-scopes")
            config = fixtures.read_json(info.config_path)
            state = info.state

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
                if review["phase"] == "final" and review.get("round") == state["final_round"]
                for finding in review["findings"]
                if finding["severity"] == "Mid" and finding["status"] == "OPEN"
            )

            summary = gates.summarize_gates(state, config)
            planning = summary["planning"]
            self.assertEqual(planning["plan_version"], 1)
            self.assertEqual(planning["present_dimensions"], sorted(gates.DEFAULT_PLAN_REQUIRED_DIMENSIONS))
            self.assertEqual(planning["missing_dimensions"], [])
            self.assertEqual(planning["failed_dimensions"], [])
            self.assertEqual(planning["gate_status"], "FAIL")
            self.assertTrue(
                all(
                    rid
                    not in {
                        r["id"]
                        for r in state["reviews"]
                        if r.get("plan_version") == 0
                    }
                    for rid in planning["scoped_review_ids"]
                )
            )
            self.assertEqual(planning["scoped_open_findings_count"], 1)
            self.assertEqual(
                sorted(f["id"] for f in planning["effective_open_blocking_findings"]),
                sorted([old_plan_high, current_final_mid]),
            )
            self.assertEqual(planning["effective_open_blocking_findings_count"], 2)

            execution_by_wave = {item["wave"]: item for item in summary["execution"]}
            self.assertEqual(execution_by_wave["W4"]["gate_status"], "PENDING")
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
                [f["id"] for f in w1["effective_open_blocking_findings"]],
            )

            final = summary["final"]
            self.assertEqual(final["round"], 1)
            self.assertEqual(
                final["dimensions"]["user_acceptance"]["verdict"], "FAIL"
            )
            self.assertEqual(final["failed_dimensions"], ["user_acceptance"])
            self.assertEqual(final["missing_dimensions"], [])
            self.assertEqual(final["scoped_open_findings_count"], 1)
            self.assertEqual(
                [f["id"] for f in final["scoped_open_findings"]], [current_final_mid]
            )
            self.assertEqual(
                sorted(f["id"] for f in final["effective_open_blocking_findings"]),
                sorted([old_plan_high, current_final_mid]),
            )
            self.assertEqual(final["effective_open_blocking_findings_count"], 2)
            self.assertEqual(final["gate_status"], "FAIL")

    def test_blockers_approvals_findings_variant_cross_phase_global_blockers(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "blockers-approvals-findings")
            config = fixtures.read_json(info.config_path)
            state = info.state
            summary = gates.summarize_gates(state, config)

            planning = summary["planning"]
            self.assertEqual(planning["present_dimensions"], sorted(gates.DEFAULT_PLAN_REQUIRED_DIMENSIONS))
            self.assertEqual(planning["missing_dimensions"], [])
            self.assertEqual(planning["failed_dimensions"], [])
            self.assertEqual(planning["gate_status"], "FAIL")
            self.assertEqual(planning["effective_open_blocking_findings_count"], 2)
            self.assertEqual(
                sorted(f["severity"] for f in planning["effective_open_blocking_findings"]),
                ["High", "Mid"],
            )

            final = summary["final"]
            self.assertEqual(final["missing_dimensions"], ["user_acceptance"])
            self.assertEqual(final["effective_open_blocking_findings_count"], 2)
            # Effective blocking findings make the gate FAIL even with missing dims.
            self.assertEqual(final["gate_status"], "FAIL")

            w1 = next(item for item in summary["execution"] if item["wave"] == "W1")
            self.assertEqual(w1["gate_status"], "PASS")
            self.assertEqual(w1["effective_open_blocking_findings_count"], 0)


class OrchctlGateParityTests(unittest.TestCase):
    """Gate summaries match copied real orchctl accept/block decisions."""

    def test_plan_approve_parity_global_old_plan_blocker_then_clean_pass(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            config = fixtures.read_json(info.config_path)
            state = fixtures.read_json(info.state_path)
            state["stage"] = "PLAN_REVIEW"
            state["approved_plan_version"] = None
            old_finding = _finding(
                "F-990", severity="High", status="OPEN", description="Old plan blocker"
            )
            old_review = _review(
                "RV-990",
                phase="planning",
                dimension="testing",
                verdict="FAIL",
                findings=[old_finding],
                plan_version=0,
                reviewer="plan-testing-reviewer",
            )
            state["reviews"].append(old_review)

            blocked_summary = gates.planning_gate_summary(state, config)
            self.assertEqual(blocked_summary["gate_status"], "FAIL")
            self.assertEqual(
                [f["id"] for f in blocked_summary["effective_open_blocking_findings"]],
                ["F-990"],
            )

            fixtures.write_json(info.state_path, state)
            blocked = run_orchctl(root, info.project_id, "plan-approve", "--version", "1")
            self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
            blocked_payload = json.loads(blocked.stderr)
            self.assertIs(blocked_payload["ok"], False)
            self.assertIn("open blocking findings", blocked_payload["error"])
            self.assertIn("F-990", blocked_payload["error"])

            # Remove the old open blocker; dashboard gate and orchctl both pass.
            state["reviews"] = [r for r in state["reviews"] if r["id"] != "RV-990"]
            clean_summary = gates.planning_gate_summary(state, config)
            self.assertEqual(clean_summary["gate_status"], "PASS")
            self.assertEqual(clean_summary["effective_open_blocking_findings_count"], 0)

            fixtures.write_json(info.state_path, state)
            allowed = run_orchctl(root, info.project_id, "plan-approve", "--version", "1")
            self.assertEqual(allowed.returncode, 0, allowed.stdout + allowed.stderr)
            allowed_payload = json.loads(allowed.stdout)
            self.assertIs(allowed_payload["ok"], True)
            self.assertEqual(allowed_payload["stage"], "PLAN_APPROVED")

    def test_wave_accept_parity_old_generation_blocker_then_pass(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_healthy_root(root)
            config = fixtures.read_json(info.config_path)
            state = fixtures.read_json(info.state_path)
            state["stage"] = "EXECUTING"
            state["current_wave"] = "W1"
            state["waves"]["W1"]["status"] = "IN_PROGRESS"
            self.assertTrue(
                all(
                    state["tasks"][tid]["status"] == "COMPLETED"
                    for tid in state["waves"]["W1"]["tasks"]
                )
            )
            state["reviews"].append(
                _old_execution_blocker_review(
                    info.project_id, rid="RV-991", finding_id="F-991", wave="W1", generation=0
                )
            )

            blocked_summary = gates.execution_gate_summary(state, "W1", config)
            self.assertEqual(blocked_summary["present_dimensions"], ["code", "security", "testing"])
            self.assertEqual(blocked_summary["gate_status"], "FAIL")
            self.assertEqual(
                [f["id"] for f in blocked_summary["effective_open_blocking_findings"]],
                ["F-991"],
            )
            self.assertTrue(gates.wave_has_pending_required_gates(state, "W1", config))

            fixtures.write_json(info.state_path, state)
            blocked = run_orchctl(root, info.project_id, "wave-accept", "W1")
            self.assertNotEqual(blocked.returncode, 0, blocked.stdout + blocked.stderr)
            blocked_payload = json.loads(blocked.stderr)
            self.assertIs(blocked_payload["ok"], False)
            self.assertIn("open blocking findings", blocked_payload["error"])
            self.assertIn("F-991", blocked_payload["error"])

            # Remove old-generation blocker; both dashboard and orchctl accept the wave.
            state["reviews"] = [r for r in state["reviews"] if r["id"] != "RV-991"]
            clean_summary = gates.execution_gate_summary(state, "W1", config)
            self.assertEqual(clean_summary["gate_status"], "PASS")
            self.assertEqual(clean_summary["effective_open_blocking_findings_count"], 0)
            self.assertFalse(gates.wave_has_pending_required_gates(state, "W1", config))

            fixtures.write_json(info.state_path, state)
            accepted = run_orchctl(root, info.project_id, "wave-accept", "W1")
            self.assertEqual(accepted.returncode, 0, accepted.stdout + accepted.stderr)
            accepted_payload = json.loads(accepted.stdout)
            self.assertIs(accepted_payload["ok"], True)
            self.assertEqual(accepted_payload["wave"], "W1")

    def test_project_accept_parity_global_blocker_overrides_scoped_final_pass(self) -> None:
        with temp_root() as tmp:
            root = Path(tmp)
            info = fixtures.build_variant_root(root, "review-scopes")
            config = fixtures.read_json(info.config_path)
            state = fixtures.read_json(info.state_path)
            state["stage"] = "FINAL_REVIEW"
            current_round = state["final_round"]
            self.assertEqual(current_round, 1)
            # Add a current-round PASS review so only the global open blockers
            # remain as the acceptance gate failure.
            state["reviews"].append(
                _review(
                    "RV-992",
                    phase="final",
                    dimension="user_acceptance",
                    verdict="PASS",
                    findings=[],
                    round_number=current_round,
                    reviewer="acceptance-reviewer",
                    created_at="2026-12-30T12:30:00+00:00",
                )
            )
            expected_blockers = sorted(
                finding["id"]
                for review in state["reviews"]
                for finding in review["findings"]
                if finding["status"] == "OPEN"
                and finding["severity"] in config["quality"]["blocking_severities"]
            )
            self.assertEqual(len(expected_blockers), 2)

            final_summary = gates.final_gate_summary(state, config)
            self.assertEqual(final_summary["scope"], "final")
            self.assertEqual(final_summary["round"], current_round)
            self.assertEqual(
                final_summary["dimensions"]["user_acceptance"]["verdict"], "PASS"
            )
            self.assertEqual(final_summary["present_dimensions"], ["user_acceptance"])
            self.assertEqual(final_summary["missing_dimensions"], [])
            self.assertEqual(final_summary["failed_dimensions"], [])
            self.assertEqual(
                sorted(
                    f["id"]
                    for f in final_summary["effective_open_blocking_findings"]
                ),
                expected_blockers,
            )
            self.assertEqual(final_summary["gate_status"], "FAIL")
            self.assertTrue(gates.wave_has_pending_required_gates(state, "W4", config))

            fixtures.write_json(info.state_path, state)
            rejected = run_orchctl(
                root,
                info.project_id,
                "project-accept",
                "--summary",
                "Parity test acceptance attempt.",
            )
            self.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
            rejected_payload = json.loads(rejected.stderr)
            self.assertIs(rejected_payload["ok"], False)
            self.assertIn("open blocking findings", rejected_payload["error"])
            for finding_id in expected_blockers:
                self.assertIn(finding_id, rejected_payload["error"])


class DecoupledGatesStandaloneTests(unittest.TestCase):
    """T-003 tests run without any T-006 fixture modules or files."""

    def test_test_gates_runs_in_isolated_t001_t002_t003_workspace(self) -> None:
        t001_t002_t003_paths = (
            "dashboard/__init__.py",
            "dashboard/config.py",
            "dashboard/errors.py",
            "dashboard/paths.py",
            "dashboard/store.py",
            "dashboard/redaction.py",
            "dashboard/gates.py",
            "dashboard/tests/__init__.py",
            "dashboard/tests/test_gates.py",
        )
        with temp_root() as tmp:
            workspace = Path(tmp)
            for rel in t001_t002_t003_paths:
                source = fixtures.REPO_ROOT / rel
                self.assertTrue(source.is_file(), rel)
                destination = workspace / rel
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(source.read_bytes())
            self.assertFalse((workspace / "dashboard/tests/fixtures.py").exists())
            self.assertFalse((workspace / "dashboard/tests/fixtures").exists())
            before = _tree_fingerprint(workspace)
            proc = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "unittest",
                    "dashboard.tests.test_gates",
                    "-v",
                ],
                cwd=workspace,
                env=_sanitized_env(),
                capture_output=True,
                text=True,
                timeout=60.0,
                shell=False,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("OK", proc.stderr)
            self.assertNotIn("FAILED", proc.stderr)
            self.assertEqual(_tree_fingerprint(workspace), before)
            self.assertFalse(_has_pycache(workspace))


class ScaleFixtureWriterGuardTests(unittest.TestCase):
    """write_scale_fixture never defaults to or mutates the repository fixture."""

    def _repo_scale_path(self) -> Path:
        return fixtures.REPO_ROOT / fixtures.SCALE_FIXTURE_REL

    def test_no_default_and_repository_targets_are_rejected_without_writes(self) -> None:
        repo_path = self._repo_scale_path()
        self.assertTrue(repo_path.is_file())
        before_hash = _hash_file(repo_path)
        fixture_dir = repo_path.parent
        before_entries = sorted(p.name for p in fixture_dir.iterdir())
        repo_candidate = fixture_dir / "guard-should-not-exist.json"

        with self.assertRaises(TypeError):
            fixtures.write_scale_fixture()  # type: ignore[call-arg]
        with self.assertRaises(ValueError):
            fixtures.write_scale_fixture(None)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            fixtures.write_scale_fixture(repo_path)
        with self.assertRaises(ValueError):
            fixtures.write_scale_fixture(repo_candidate)

        self.assertFalse(repo_candidate.exists())
        self.assertFalse(repo_path.is_symlink())
        self.assertEqual(_hash_file(repo_path), before_hash)
        self.assertEqual(sorted(p.name for p in fixture_dir.iterdir()), before_entries)

    def test_symlink_to_repository_fixture_is_rejected(self) -> None:
        repo_path = self._repo_scale_path()
        before_hash = _hash_file(repo_path)
        with temp_root() as tmp:
            link = Path(tmp) / "scale-link.json"
            link.symlink_to(repo_path)
            with self.assertRaises(ValueError):
                fixtures.write_scale_fixture(link)
            self.assertTrue(link.is_symlink())
        self.assertEqual(_hash_file(repo_path), before_hash)

    def test_temp_path_export_writes_only_inside_temp_root(self) -> None:
        repo_path = self._repo_scale_path()
        before_hash = _hash_file(repo_path)
        expected_text = fixtures.generate_scale_fixture_json()
        with temp_root() as tmp:
            root = Path(tmp)
            target = root / "export" / "scale-300.json"
            written = fixtures.write_scale_fixture(target)
            self.assertEqual(written, target)
            self.assertTrue(target.is_file())
            self.assertFalse(target.is_symlink())
            self.assertEqual(target.read_text(encoding="utf-8"), expected_text)
            self.assertEqual(target.read_bytes(), expected_text.encode("utf-8"))
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), fixtures.load_scale_fixture())
            self.assertEqual(
                sorted(p.relative_to(root).as_posix() for p in root.rglob("*")),
                ["export", "export/scale-300.json"],
            )
            str_target = root / "export-str.json"
            written_str = fixtures.write_scale_fixture(str(str_target))
            self.assertEqual(written_str, str_target)
            self.assertEqual(str_target.read_text(encoding="utf-8"), expected_text)
        self.assertEqual(_hash_file(repo_path), before_hash)
        self.assertEqual(repo_path.read_text(encoding="utf-8"), expected_text)


if __name__ == "__main__":
    unittest.main()
