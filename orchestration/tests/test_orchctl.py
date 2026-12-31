"""Integration tests for orchestration/orchctl.py (stdlib unittest only)."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ORCHCTL = REPO / "orchestration" / "orchctl.py"
TEST_MODEL = "opencode-go/deepseek-v4.1-flash#default"
FAKE_OPENCODE = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
model = os.environ.get("FAKE_OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash#default")
base = model.split("#", 1)[0]
if args[:1] == ["--version"]:
    print("2.7.0")
    raise SystemExit(0)
if args[:1] == ["models"]:
    models = os.environ.get("FAKE_OPENCODE_MODELS", "opencode-go/deepseek-v4.1-flash\\nopencode-go/deepseek-v4-pro")
    print(models)
    raise SystemExit(0)
if len(args) >= 3 and args[0] == "api" and args[1] == "GET" and args[2].startswith("/api/session/"):
    sid = args[2].rsplit("/", 1)[-1]
    if os.environ.get("FAKE_OPENCODE_FAIL_SESSION_PREFIX") and sid.startswith(os.environ["FAKE_OPENCODE_FAIL_SESSION_PREFIX"]):
        print("simulated session API failure", file=sys.stderr)
        raise SystemExit(1)
    if sid.startswith("ses_child_bad") and os.environ.get("FAKE_OPENCODE_CHILD_MISMATCH_MODEL"):
        base = os.environ["FAKE_OPENCODE_CHILD_MISMATCH_MODEL"].split("#", 1)[0]
    provider, _, rest = base.partition("/")
    if "#" in model:
        mid, _, variant = rest.partition("#")
    else:
        mid, variant = rest, "default"
    print(json.dumps({"data": {"id": sid, "model": {"providerID": provider, "id": mid, "variant": variant or "default"}}}))
    raise SystemExit(0)
print(json.dumps({"error": "unsupported fake opencode command", "args": args}), file=sys.stderr)
raise SystemExit(1)
'''


def install_fake_opencode(root: Path) -> Path:
    bin_dir = root / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    path = bin_dir / "opencode"
    path.write_text(FAKE_OPENCODE, encoding="utf-8")
    path.chmod(0o755)
    return bin_dir


def sample_discovery() -> dict:
    return {
        "original_idea": "Build a tiny notes CLI",
        "interpreted_objective": "A local notes CLI with create/list/delete and durable storage",
        "functional_requirements": [
            {"id": "FR-001", "description": "Create a note", "priority": "must",
             "acceptance_criteria": ["Created note is persisted"]},
            {"id": "FR-002", "description": "List and delete notes", "priority": "must",
             "acceptance_criteria": ["Notes can be listed and deleted"]},
        ],
        "non_functional_requirements": [
            {"id": "NFR-001", "category": "reliability", "description": "Notes survive restart",
             "acceptance_criteria": ["A note written before restart is readable after restart"]},
        ],
        "user_stories": [
            {"id": "US-001", "role": "user", "goal": "store a note", "benefit": "remember things",
             "acceptance_criteria": ["Note appears in list"]},
        ],
        "assumptions": ["Single local user"],
        "open_questions": [{"id": "Q-001", "question": "Cloud sync?", "resolution": "Out of scope for v1"}],
        "resolved_questions": ["Storage is a local JSON file"],
        "constraints": ["No third-party dependencies"],
        "risks": ["Concurrent writes could corrupt storage"],
        "success_criteria": ["All functional acceptance criteria pass"],
        "out_of_scope": ["Cloud sync"],
        "discovery_areas": {area: f"Covered: {area}" for area in [
            "functional_requirements", "non_functional_requirements", "intended_users",
            "user_journeys", "business_objectives", "expected_behavior", "edge_cases",
            "error_handling", "security_requirements", "performance_expectations", "scalability",
            "integration_requirements", "data_requirements", "infrastructure_requirements",
            "operational_requirements", "ux_ui_expectations", "accessibility", "maintainability",
            "testing_requirements", "deployment_lifecycle"]},
    }


def sample_task(task_id: str = "T-001", wave: str = "W1", owned=None, **overrides) -> dict:
    task = {
        "id": task_id, "wave": wave, "title": "Implement notes feature",
        "objective": "Provide durable notes operations",
        "description": "Implement the feature and tests.",
        "expected_output": "notes.py and passing tests",
        "inputs": ["REQUIREMENTS.md"],
        "depends_on": [],
        "owned_paths": owned or ["notes.py", "tests/test_notes.py"],
        "agent_profile": "backend-engineer",
        "complexity": "low", "risk": "low",
        "covers": ["FR-001", "FR-002", "NFR-001", "US-001"],
        "acceptance_criteria": ["create/list/delete work"],
        "testing_required": True, "review_required": True,
    }
    task.update(overrides)
    return task


def sample_plan(tasks=None, waves=None) -> dict:
    tasks = tasks or [sample_task()]
    waves = waves or [{
        "id": "W1", "objective": "Deliver core notes feature", "tasks": [t["id"] for t in tasks],
        "depends_on": [], "expected_outputs": ["notes.py", "passing tests"],
        "integration_requirements": ["Run full unit test suite"],
        "review_gates": ["code", "testing", "security"],
        "completion_criteria": ["All tasks completed", "Required reviews PASS"],
    }]
    return {
        "planner": "implementation-planner",
        "summary": "Implement a small notes CLI with tests.",
        "architecture": {
            "overview": "Python CLI with JSON storage.",
            "components": [{"name": "notes", "responsibility": "storage and CLI"}],
            "interfaces": ["notes.py CLI"], "data_flows": ["CLI -> JSON file"],
            "integration_points": [], "dependency_changes": [],
            "decisions": [{"title": "Storage", "decision": "JSON", "rationale": "simple", "alternatives": ["SQLite"]}],
            "alternatives_considered": ["SQLite"],
        },
        "tasks": tasks, "waves": waves,
        "quality_strategy": {
            "unit_tests": "python3 -m unittest discover -s tests -v",
            "integration_tests": "CLI smoke test", "e2e_tests": "N/A",
            "regression_tests": "Re-run unit tests", "static_analysis": "py_compile",
            "security": "security review", "performance": "N/A", "ux_ui": "CLI errors",
            "documentation": "README", "verification_commands": ["python3 -m unittest discover -s tests -v"],
        },
        "risks": [{"id": "R-001", "category": "technical", "description": "corruption", "probability": "low",
                   "impact": "high", "mitigation": "atomic writes"}],
    }


class OrchTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp/opencode", prefix="orchctl-test-")
        self.root = Path(self.tmp.name)
        (self.root / "orchestration").mkdir(parents=True)
        for name in ("orchctl.py", "config.json", "agent-catalog.json"):
            shutil.copy2(REPO / "orchestration" / name, self.root / "orchestration" / name)
        shutil.copytree(REPO / ".opencode" / "agents", self.root / ".opencode" / "agents")
        shutil.copytree(REPO / ".opencode" / "plugins", self.root / ".opencode" / "plugins")
        shutil.copy2(REPO / "opencode.json", self.root / "opencode.json")
        self.fake_bin = install_fake_opencode(self.root)
        # Project files that tasks may legitimately create/own.
        (self.root / "tests").mkdir()
        self.project = "p1"
        self.pdir = self.root / ".autonomous" / "projects" / self.project
        self._cli("init", "--idea", "Build a tiny notes CLI", "--project-id", self.project)

    def tearDown(self):
        self.tmp.cleanup()

    def _cli_env(self, env: dict[str, str | None] | None = None) -> dict[str, str]:
        child_env = dict(os.environ)
        child_env.pop("ORCHESTRATION_SESSION_MODEL", None)
        child_env["OPENCODE_SESSION_ID"] = "ses_test_0001"
        child_env["FAKE_OPENCODE_MODEL"] = TEST_MODEL
        child_env["PATH"] = str(self.fake_bin) + os.pathsep + child_env.get("PATH", "")
        for key, value in (env or {}).items():
            if value is None:
                child_env.pop(key, None)
            else:
                child_env[key] = value
        return child_env

    def _cli(self, *args: str, expect: int | None = 0, project: bool = True,
             env: dict[str, str | None] | None = None) -> tuple[int, dict]:
        cmd = [sys.executable, str(self.root / "orchestration" / "orchctl.py")]
        if project:
            cmd += ["--project", self.project]
        args = list(args)
        command = args[0] if args else ""
        if command == "review-add" and "--session-id" not in args:
            self._direct_review_counter = getattr(self, "_direct_review_counter", 0) + 1
            args += ["--session-id", f"ses_direct_review_{self._direct_review_counter}"]
        cmd += list(args)
        human_commands = {"approval-grant", "approval-deny", "model-migrate", "model-violation-resolve", "session-bind"}
        overrides = dict(env or {})
        if command in human_commands and "OPENCODE_SESSION_ID" not in overrides:
            overrides["OPENCODE_SESSION_ID"] = None
        child_env = self._cli_env(overrides)
        if command == "model-runtime-record":
            token_path = self.root / ".opencode" / "plugins" / ".runtime-token"
            child_env["ORCHESTRATION_PLUGIN_INVOCATION"] = "1"
            if token_path.exists():
                child_env["ORCHESTRATION_PLUGIN_TOKEN"] = token_path.read_text(encoding="utf-8").strip()
        if command in human_commands:
            master_fd, slave_fd = os.openpty()
            try:
                proc = subprocess.run(cmd, cwd=self.root, stdin=slave_fd, text=True,
                                      capture_output=True, env=child_env)
            finally:
                os.close(slave_fd)
                os.close(master_fd)
        else:
            proc = subprocess.run(cmd, cwd=self.root, text=True, capture_output=True, env=child_env)
        payload = None
        text = proc.stdout.strip()
        if text:
            try:
                payload = json.loads(text)
            except json.JSONDecodeError:
                payload = {"raw": text}
        if payload is None and proc.stderr.strip():
            try:
                payload = json.loads(proc.stderr.strip().splitlines()[-1])
            except json.JSONDecodeError:
                payload = {"stderr": proc.stderr}
        if expect is not None and proc.returncode != expect:
            self.fail(f"command {args} exited {proc.returncode}, expected {expect}\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}")
        return proc.returncode, payload or {}

    def write_json(self, rel: str, data: dict) -> str:
        path = self.pdir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return str(path.relative_to(self.root))

    def write_text(self, rel: str, text: str) -> str:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return rel

    def import_discovery(self, data=None):
        return self._cli("discovery-import", "--file", self.write_json("PLANNING/discovery.json", data or sample_discovery()))

    def import_plan(self, plan=None, name="plan-input.json"):
        return self._cli("plan-import", "--file", self.write_json(f"PLANNING/{name}", plan or sample_plan()))

    def add_review(self, phase: str, dimension: str, reviewer: str, verdict="PASS", findings=None, wave=None, name=None, session_id=None):
        data = {"reviewer": reviewer, "dimension": dimension, "verdict": verdict, "summary": f"{dimension} review",
                "findings": findings or []}
        fname = name or f"{phase}-{dimension}-{reviewer}.json"
        expected_prefix = f"{dimension.replace('_', '-')}-review"
        if not fname.startswith(expected_prefix):
            fname = f"{expected_prefix}-{fname}"
        path = self.write_json(f"REVIEWS/{phase}/{fname}", data)
        if session_id is None:
            self._review_session_counter = getattr(self, "_review_session_counter", 0) + 1
            session_id = f"ses_review_{phase}_{self._review_session_counter}"
        # Simulate the plugin runtime observation for the reviewer session so model consistency
        # is VERIFIED when tests exercise coverage (smoke mode records no observations separately).
        self._cli("model-runtime-record", "--session-id", session_id, "--agent", reviewer,
                  "--kind", "primary", "--model", TEST_MODEL)
        args = ["review-add", "--phase", phase, "--file", path, "--session-id", session_id]
        if wave:
            args += ["--wave", wave]
        return self._cli(*args)

    def pass_plan_reviews(self, prefix=""):
        dims = [
            ("architecture", "plan-architecture-reviewer"),
            ("feasibility", "plan-feasibility-reviewer"),
            ("security", "plan-security-reviewer"),
            ("performance", "plan-performance-reviewer"),
            ("maintainability", "plan-maintainability-reviewer"),
            ("testing", "plan-testing-reviewer"),
            ("execution-parallelism", "plan-execution-reviewer"),
            ("ux-ui", "plan-ux-reviewer"),
        ]
        for dim, reviewer in dims:
            self.add_review("planning", dim, reviewer, name=f"{prefix}{dim}.json")

    def approve_plan(self):
        self.pass_plan_reviews()
        return self._cli("plan-approve", "--version", "1")

    def complete_task(self, task="T-001", attempt=1, files=None, tests=None, status="completed", summary="done", deliverables=None):
        files = ["notes.py", "tests/test_notes.py"] if files is None else files
        for f in files:
            self.write_text(f, f"# implemented {task} attempt {attempt}\n")
        result = {
            "agent": "backend-engineer", "status": status, "summary": summary,
            "deliverables": deliverables if deliverables is not None else files,
            "files_changed": files,
            "tests": tests if tests is not None else [{"command": "python3 -m unittest", "exit_code": 0, "summary": "2 passed", "output": "2 passed"}],
            "findings": [], "risks": [], "assumptions": [], "dependencies": [],
            "recommended_next_actions": [], "blockers": [],
        }
        path = self.write_json(f"RESULTS/{task}-attempt-{attempt}-backend-engineer.json", result)
        return self._cli("task-result", "--task-id", task, "--file", path)

    def pass_wave_reviews(self, wave="W1", prefix=""):
        for dim, reviewer in (("code", "code-reviewer"), ("testing", "testing-reviewer"), ("security", "security-reviewer")):
            self.add_review("execution", dim, reviewer, wave=wave, name=f"{prefix}W1-{dim}.json")

    def reach_final_review(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        self.pass_wave_reviews()
        self._cli("wave-accept", "W1")
        self._cli("final-review-start")


class LifecycleTests(OrchTestCase):
    def test_init_persists_idea_and_views(self):
        self.assertTrue((self.pdir / "IDEA.md").read_text().startswith("# Original Idea"))
        self.assertIn("Build a tiny notes CLI", (self.pdir / "IDEA.md").read_text())
        status = self._cli("status")[1]
        self.assertEqual(status["stage"], "DISCOVERY")
        self.assertEqual(status["model_lock"]["model_id"], TEST_MODEL)
        self.assertEqual(status["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        self.assertTrue((self.pdir / "STATE.md").exists())
        self.assertTrue((self.pdir / "RECOVERY.md").exists())
        self._cli("validate")
        # duplicate project id rejected
        code, payload = self._cli("init", "--idea", "x", "--project-id", self.project, expect=None, project=False)
        self.assertEqual(code, 2)
        self.assertFalse(payload["ok"])

    def test_discovery_validation_and_import(self):
        bad = sample_discovery()
        bad["functional_requirements"] = []
        import io, contextlib
        path = self.write_json("PLANNING/bad.json", bad)
        rc, payload = self._cli("discovery-import", "--file", path, expect=2)
        self.assertFalse(payload["ok"])
        self.assertEqual(self._cli("status")[1]["stage"], "DISCOVERY")
        out = self.import_discovery()[1]
        self.assertEqual(out["stage"], "PLANNING")
        self.assertTrue((self.pdir / "REQUIREMENTS.md").exists())
        self.assertIn("FR-001", (self.pdir / "REQUIREMENTS.md").read_text())
        self.assertTrue((self.pdir / "ASSUMPTIONS.md").exists())
        self._cli("validate")

    def test_discovery_rejects_duplicate_ids(self):
        bad = sample_discovery()
        bad["functional_requirements"].append(copy.deepcopy(bad["functional_requirements"][0]))
        rc, payload = self._cli("discovery-import", "--file", self.write_json("PLANNING/bad.json", bad), expect=2)
        self.assertIn("duplicate id", payload["error"])

    def test_plan_validation_rejects_cycle_and_bad_gates(self):
        self.import_discovery()
        plan = sample_plan(tasks=[
            sample_task("T-001", depends_on=["T-002"], owned=["a.py"]),
            sample_task("T-002", depends_on=["T-001"], owned=["b.py"]),
        ])
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/bad-cycle.json", plan), expect=2)
        self.assertIn("cycle", payload["error"])
        plan = sample_plan()
        plan["waves"][0]["review_gates"] = ["code"]
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/bad-gate.json", plan), expect=2)
        self.assertIn("mandatory dimensions", payload["error"])
        plan = sample_plan()
        plan["tasks"][0]["agent_profile"] = "autonomous-orchestrator"
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/bad-agent.json", plan), expect=2)
        self.assertIn("agent_profile", payload["error"])
        self.assertEqual(self._cli("status")[1]["stage"], "PLANNING")

    def test_plan_import_preserves_previous_version_on_replan(self):
        self.import_discovery()
        self.import_plan()
        self.add_review("planning", "architecture", "plan-architecture-reviewer",
                        verdict="FAIL", findings=[{
                            "severity": "High", "category": "design", "description": "Missing module",
                            "evidence": "PLAN.md", "component": "architecture", "fix": "Add module",
                            "acceptance": "Module present"}], name="arch-fail.json")
        self._cli("plan-reject", "--reason", "missing module")
        new_plan = sample_plan()
        new_plan["summary"] = "revised plan"
        self.import_plan(new_plan, name="plan-v2-input.json")
        self.assertEqual(self._cli("status")[1]["plan_version"], 2)
        self.assertTrue((self.pdir / "PLANNING" / "plan-v1.json").exists())
        self.assertTrue((self.pdir / "PLANNING" / "versions" / "v1" / "PLAN.md").exists())
        self.assertIn("revised plan", (self.pdir / "PLAN.md").read_text())

    def test_plan_approval_requires_all_dimensions_and_no_open_blocking(self):
        self.import_discovery()
        self.import_plan()
        reviewers = {
            "architecture": "plan-architecture-reviewer", "feasibility": "plan-feasibility-reviewer",
            "security": "plan-security-reviewer", "performance": "plan-performance-reviewer",
            "maintainability": "plan-maintainability-reviewer", "testing": "plan-testing-reviewer",
            "execution-parallelism": "plan-execution-reviewer",
        }
        for dim, reviewer in reviewers.items():
            self.add_review("planning", dim, reviewer, name=f"{dim}.json")
        rc, payload = self._cli("plan-approve", "--version", "1", expect=2)
        self.assertIn("ux-ui", payload["error"])
        self.add_review("planning", "ux-ui", "plan-ux-reviewer", name="ux.json")
        self._cli("plan-approve", "--version", "1")
        self.assertEqual(self._cli("status")[1]["stage"], "PLAN_APPROVED")

    def test_plan_approval_blocks_open_finding_even_after_pass(self):
        self.import_discovery()
        self.import_plan()
        self.pass_plan_reviews()
        self.add_review("planning", "security", "plan-security-reviewer", verdict="FAIL", findings=[{
            "severity": "High", "category": "security", "description": "Inject risk", "evidence": "PLAN.md",
            "component": "T-001", "fix": "Validate", "acceptance": "Test"}], name="sec-fail.json")
        rc, payload = self._cli("plan-approve", "--version", "1", expect=2)
        self.assertIn("open blocking findings", payload["error"])
        # find ID and resolve with evidence -> still blocked? FINDING ID from show
        state = self._cli("show")[1]
        fid = [f["id"] for r in state["reviews"] for f in r["findings"]][0]
        self._cli("finding-resolve", "--finding-id", fid, "--resolution", "added validation", "--evidence", "PLAN.md:1")
        self._cli("plan-approve", "--version", "1")

    def test_review_independence_and_verdict_consistency(self):
        self.import_discovery()
        self.import_plan()
        rc, payload = self._cli("review-add", "--phase", "planning", "--file", self.write_json(
            "REVIEWS/planning/architecture-review-bad.json", {"reviewer": "implementation-planner", "dimension": "architecture",
                                           "verdict": "PASS", "summary": "x", "findings": []}), expect=2)
        self.assertIn("not a designated reviewer", payload["error"])
        rc, payload = self._cli("review-add", "--phase", "planning", "--file", self.write_json(
            "REVIEWS/planning/architecture-review-bad2.json", {"reviewer": "plan-architecture-reviewer", "dimension": "architecture",
                                            "verdict": "PASS", "summary": "x", "findings": [{
                                                "severity": "High", "category": "x", "description": "x", "evidence": "x",
                                                "component": "x", "fix": "x", "acceptance": "x"}]}), expect=2)
        self.assertIn("PASS verdict", payload["error"])
        rc, payload = self._cli("review-add", "--phase", "planning", "--file", self.write_json(
            "REVIEWS/planning/architecture-review-bad3.json", {"reviewer": "plan-architecture-reviewer", "dimension": "architecture",
                                            "verdict": "FAIL", "summary": "x", "findings": []}), expect=2)
        self.assertIn("FAIL verdict", payload["error"])

    def test_feasibility_recovery_flow_and_limit(self):
        self.import_discovery()
        self._cli("recovery-start", "--problem", "external service unavailable")
        alt = {"approach": "Use local SQLite", "summary": "Replace service", "tradeoffs": ["Migration"],
               "risks": ["Locking"], "feasibility": "Feasible with stdlib"}
        self._cli("alternative-add", "--file", self.write_json("PLANNING/alt1.json", alt),
                  "--planner", "alternative-planner", "--strategy", "sqlite")
        out = self._cli("alternative-add", "--file", self.write_json("PLANNING/alt2.json", alt),
                        "--planner", "alternative-planner", "--strategy", "incremental")[1]
        self.assertEqual(out["alternative_id"], "ALT-02")
        self._cli("recovery-conclude", "--choice", "ALT-01", "--rationale", "simplest feasible")
        self.assertTrue((self.pdir / "PLANNING" / "ALTERNATIVES.md").exists())
        # exhaust attempts
        self._cli("recovery-start", "--problem", "p2")
        self._cli("recovery-start", "--problem", "p3")
        rc, payload = self._cli("recovery-start", "--problem", "p4", expect=2)
        self.assertIn("limit", payload["error"])


class ExecutionTests(OrchTestCase):
    def prepare_approved_plan(self, plan=None):
        self.import_discovery()
        self.import_plan(plan or sample_plan())
        self.approve_plan()
        self._cli("wave-start", "W1")

    def test_ownership_conflict_and_concurrency_limit(self):
        plan = sample_plan(tasks=[
            sample_task("T-001", owned=["src/shared/**"]),
            sample_task("T-002", owned=["src/shared/api.py"]),
        ])
        self.prepare_approved_plan(plan)
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        rc, payload = self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer", expect=2)
        self.assertIn("ownership conflict", payload["error"])
        # finish first, then second can run
        self.complete_task("T-001", files=["src/shared/api.py"], deliverables=["src/shared/api.py"])
        self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer")

    def test_dependency_not_ready(self):
        plan = sample_plan(tasks=[
            sample_task("T-001", owned=["a.py"]),
            sample_task("T-002", owned=["b.py"], depends_on=["T-001"]),
        ])
        self.prepare_approved_plan(plan)
        rc, payload = self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer", expect=2)
        self.assertIn("dependency", payload["error"])

    def test_task_result_rejects_unowned_failure_and_missing_deliverable(self):
        self.prepare_approved_plan()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        # unowned file
        self.write_text("unowned.py", "x")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "x",
                  "deliverables": ["unowned.py"], "files_changed": ["unowned.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}], "findings": [], "risks": [],
                  "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/bad-unowned.json", result), expect=2)
        self.assertIn("outside owned paths", payload["error"])
        (self.root / "unowned.py").unlink()
        # failing test
        result["files_changed"] = ["notes.py"]
        result["deliverables"] = ["notes.py"]
        result["tests"] = [{"command": "t", "exit_code": 1, "summary": "failed", "output": "failed"}]
        self.write_text("notes.py", "x")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/bad-test.json", result), expect=2)
        self.assertIn("failing test", payload["error"])
        # missing deliverable
        result["tests"] = [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}]
        result["deliverables"] = ["tests/test_notes.py"]  # owned path, but not changed in this attempt
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/bad-deliv.json", result), expect=2)
        self.assertIn("was not changed/created", payload["error"])
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "IN_PROGRESS")

    def test_task_failure_retry_and_limit(self):
        self.prepare_approved_plan()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        fail = {"agent": "backend-engineer", "status": "failed", "summary": "tests fail",
                "deliverables": [], "files_changed": [], "tests": [{"command": "t", "exit_code": 1, "summary": "fail", "output": "fail"}],
                "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/fail1.json", fail))
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "FAILED")
        self._cli("task-retry", "--task-id", "T-001", "--reason", "retry with context")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        fail2_path = self.write_json("RESULTS/fail2.json", fail)
        self._cli("task-result", "--task-id", "T-001", "--file", fail2_path)
        rc, payload = self._cli("task-retry", "--task-id", "T-001", "--reason", "third", expect=2)
        self.assertIn("max attempts", payload["error"])

    def test_wave_gate_requires_reviews_and_no_blocking_findings(self):
        self.prepare_approved_plan()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        rc, payload = self._cli("wave-accept", "W1", expect=2)
        self.assertIn("missing PASS reviews", payload["error"])
        self.pass_wave_reviews()
        self.add_review("execution", "security", "security-reviewer", wave="W1", verdict="FAIL", name="sec-fail.json", findings=[{
            "severity": "High", "category": "security", "description": "Path traversal", "evidence": "notes.py:1",
            "component": "notes.py", "fix": "Validate path", "acceptance": "Test"}])
        rc, payload = self._cli("wave-accept", "W1", expect=2)
        self.assertIn("open blocking findings", payload["error"])
        # reviewer independence: backend-engineer cannot review own wave
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file", self.write_json(
            "REVIEWS/execution/self.json", {"reviewer": "backend-engineer", "dimension": "code", "verdict": "PASS",
                                             "summary": "x", "findings": []}), expect=2)
        self.assertIn("not a designated reviewer", payload["error"])

    def test_replan_after_blocking_review_finding_preserves_completed_task(self):
        self.prepare_approved_plan()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        self.pass_wave_reviews()
        self.add_review("execution", "security", "security-reviewer", wave="W1", verdict="FAIL", name="sec-fail.json", findings=[{
            "severity": "High", "category": "security", "description": "Path traversal", "evidence": "notes.py:1",
            "component": "notes.py", "fix": "Validate path", "acceptance": "Test added"}])
        # replan while wave active but no in-progress task
        out = self._cli("replan", "--reason", "fix security finding")[1]
        self.assertEqual(out["stage"], "PLANNING")
        self.assertEqual(self._cli("status")[1]["waves"]["W1"], "PENDING")
        # add remediation task in same wave
        plan = sample_plan(tasks=[
            sample_task("T-001", owned=["notes.py", "tests/test_notes.py"]),
            sample_task("T-002", title="Fix path validation", owned=["notes.py", "tests/test_notes.py"],
                        depends_on=["T-001"]),
        ])
        self.import_plan(plan, name="plan-v2.json")
        # old plan reviews are for v1; must run v2 reviews
        rc, payload = self._cli("plan-approve", "--version", "2", expect=2)
        self.assertIn("missing PASS reviews", payload["error"])
        # run plan reviews for v2 with distinct file names
        dims = [("architecture", "plan-architecture-reviewer"), ("feasibility", "plan-feasibility-reviewer"),
                ("security", "plan-security-reviewer"), ("performance", "plan-performance-reviewer"),
                ("maintainability", "plan-maintainability-reviewer"), ("testing", "plan-testing-reviewer"),
                ("execution-parallelism", "plan-execution-reviewer"), ("ux-ui", "plan-ux-reviewer")]
        for dim, reviewer in dims:
            self.add_review("planning", dim, reviewer, name=f"v2-{dim}.json")
        # old wave blocking finding must be resolved before approval (it is a security execution review finding)
        state = self._cli("show")[1]
        old_fid = [f["id"] for r in state["reviews"] for f in r["findings"]][0]
        self._cli("finding-resolve", "--finding-id", old_fid, "--resolution", "remediation task T-002 added",
                  "--evidence", "PLAN.md:T-002")
        self._cli("plan-approve", "--version", "2")
        self._cli("wave-start", "W1")
        # T-001 preserved completed, T-002 pending
        st = self._cli("status")[1]
        self.assertEqual(st["tasks"]["T-001"], "COMPLETED")
        self.assertEqual(st["tasks"]["T-002"], "PENDING")
        # old generation reviews no longer satisfy gate: assign/complete T-002 then need fresh reviews
        self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer")
        self.complete_task("T-002", files=["notes.py"], deliverables=["notes.py"])
        rc, payload = self._cli("wave-accept", "W1", expect=2)
        self.assertIn("missing PASS reviews", payload["error"])
        self.pass_wave_reviews(prefix="gen2-")
        self._cli("wave-accept", "W1")
        self._cli("final-review-start")

    def test_shared_tree_writers_serialized_atomically(self):
        plan = sample_plan(tasks=[
            sample_task("T-001", owned=["a.py"]),
            sample_task("T-002", owned=["b.py"]),
        ])
        self.prepare_approved_plan(plan)
        cmd1 = [sys.executable, str(self.root / "orchestration" / "orchctl.py"), "--project", self.project,
                "task-assign", "--task-id", "T-001", "--agent", "backend-engineer"]
        cmd2 = [sys.executable, str(self.root / "orchestration" / "orchctl.py"), "--project", self.project,
                "task-assign", "--task-id", "T-002", "--agent", "backend-engineer"]
        proc_env = self._cli_env()
        p1 = subprocess.Popen(cmd1, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=proc_env)
        p2 = subprocess.Popen(cmd2, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=proc_env)
        out1, err1 = p1.communicate(timeout=30)
        out2, err2 = p2.communicate(timeout=30)
        # Locking serializes the processes; shared-tree writers are then serialized by ownership mode.
        self.assertEqual(sorted([p1.returncode, p2.returncode]), [0, 2], msg=f"{out1}{err1}\n{out2}{err2}")
        failed = err1 if p1.returncode == 2 else err2
        self.assertIn("shared-tree writers are serialized", failed)
        status = self._cli("status")[1]
        self.assertEqual(sorted(status["tasks"].values()), ["IN_PROGRESS", "PENDING"])
        active = "T-001" if status["tasks"]["T-001"] == "IN_PROGRESS" else "T-002"
        pending = "T-002" if active == "T-001" else "T-001"
        owned_file = "a.py" if active == "T-001" else "b.py"
        self.complete_task(active, files=[owned_file], deliverables=[owned_file])
        self._cli("task-assign", "--task-id", pending, "--agent", "backend-engineer")
        self._cli("validate")


class FinalAcceptanceTests(OrchTestCase):
    def test_final_acceptance_and_remediation_round(self):
        self.reach_final_review()
        # final review fail
        self.add_review("final", "user_acceptance", "acceptance-reviewer", verdict="FAIL", name="final-fail.json",
                        findings=[{"severity": "High", "category": "requirements", "description": "Missing delete test",
                                   "evidence": "RESULTS/T-001-attempt-1.json", "component": "tests",
                                   "fix": "Add test", "acceptance": "Test passes"}])
        rc, payload = self._cli("project-accept", "--summary", "x", expect=2)
        self.assertIn("missing final PASS reviews", payload["error"])
        self._cli("final-reject", "--reason", "missing acceptance evidence")
        self.assertEqual(self._cli("status")[1]["stage"], "REMEDIATION")
        self._cli("replan", "--reason", "remediate delete test")
        plan = sample_plan(tasks=[sample_task("T-001", owned=["notes.py", "tests/test_notes.py"])])
        plan["summary"] = "remediation plan"
        self.import_plan(plan, name="plan-v2.json")
        # resolve old final finding before approval
        state = self._cli("show")[1]
        fid = [f["id"] for r in state["reviews"] for f in r["findings"]][0]
        self._cli("finding-resolve", "--finding-id", fid, "--resolution", "added test in T-002", "--evidence", "PLAN.md")
        dims = [("architecture", "plan-architecture-reviewer"), ("feasibility", "plan-feasibility-reviewer"),
                ("security", "plan-security-reviewer"), ("performance", "plan-performance-reviewer"),
                ("maintainability", "plan-maintainability-reviewer"), ("testing", "plan-testing-reviewer"),
                ("execution-parallelism", "plan-execution-reviewer"), ("ux-ui", "plan-ux-reviewer")]
        for dim, reviewer in dims:
            self.add_review("planning", dim, reviewer, name=f"remediation-{dim}.json")
        self._cli("plan-approve", "--version", "2")
        # all waves already accepted; final review can start again
        out = self._cli("final-review-start")[1]
        self.assertEqual(out["round"], 2)
        # old final FAIL doesn't satisfy round 2; need fresh PASS
        rc, payload = self._cli("project-accept", "--summary", "x", expect=2)
        self.assertIn("missing final PASS reviews", payload["error"])
        self.add_review("final", "user_acceptance", "acceptance-reviewer", name="final-pass.json")
        out = self._cli("project-accept", "--summary", "All acceptance criteria verified with evidence.")[1]
        self.assertEqual(out["stage"], "ACCEPTED")
        self.assertTrue((self.pdir / "FINAL_ACCEPTANCE.md").exists())
        self._cli("validate")

    def test_acceptance_requires_no_open_blockers_and_clean_validation(self):
        self.reach_final_review()
        self.add_review("final", "user_acceptance", "acceptance-reviewer", name="final-pass.json")
        # tamper STATE.md -> validation must fail and acceptance must refuse
        state_md = self.pdir / "STATE.md"
        state_md.write_text(state_md.read_text() + "\nTAMPERED\n")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("out of sync", " ".join(payload["errors"]))
        rc, payload = self._cli("project-accept", "--summary", "x", expect=2)
        self.assertIn("validation errors", payload["error"])
        # render repairs view (from immutable state) then block prevents acceptance
        self._cli("render")
        self._cli("block", "--reason", "manual review needed", "--type", "human_approval")
        rc, payload = self._cli("project-accept", "--summary", "x", expect=2)
        # stage is BLOCKED so project-accept guard reports stage first
        self.assertIn("FINAL_REVIEW", payload["error"])
        self._cli("unblock", "--blocker-id", "B-001", "--resolution", "resolved")
        self._cli("validate")

    def test_block_approval_and_decision_records(self):
        out = self._cli("approval-request", "--action", "production_deploy", "--details", "need prod")[1]
        self.assertEqual(out["status"], "REQUESTED")
        rc, payload = self._cli("approval-request", "--action", "read_repository", expect=2)
        self.assertIn("not in the human-approval list", payload["error"])
        out = self._cli("approval-grant", "--approval-id", "AP-001", "--granted-by", "human:test")[1]
        self.assertEqual(out["status"], "GRANTED")
        out = self._cli("decision-add", "--title", "Use JSON", "--context", "c", "--decision", "d",
                        "--rationale", "r", "--consequences", "q")[1]
        self.assertTrue((self.root / out["file"]).exists())
        out = self._cli("failure-add", "--reason", "planner failed", "--type", "planner")[1]
        self.assertTrue((self.pdir / "FAILURES" / f"{out['failure_id']}.md").exists())
        out = self._cli("block", "--reason", "stuck", "--type", "technical")[1]
        self.assertEqual(out["stage"], "BLOCKED")
        self._cli("unblock", "--blocker-id", out["blocker_id"], "--resolution", "unstick")
        self.assertEqual(self._cli("status")[1]["stage"], "DISCOVERY")
        rec = self._cli("recover")[1]
        self.assertIn("stage", rec)
        self.assertTrue(rec["next_actions"])

    def test_path_traversal_rejected(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "x",
                  "deliverables": ["../etc/passwd"], "files_changed": ["../escape.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}], "findings": [], "risks": [],
                  "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/trav.json", result), expect=2)
        self.assertIn("escapes the repository", payload["error"])

    def test_metrics_and_insights(self):
        self._cli("metrics")
        out = self._cli("insights")[1]
        self.assertTrue(out["ok"])
        self.assertTrue((self.root / ".autonomous" / "INSIGHTS.md").exists())


class HardeningTests(OrchTestCase):
    def test_plan_rejects_traversal_and_invalid_ids(self):
        self.import_discovery()
        plan = sample_plan(tasks=[sample_task("../escaped", owned=["a.py"])])
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/bad-id.json", plan), expect=2)
        self.assertIn("must match", payload["error"])
        self.assertFalse((self.pdir / "TASKS" / "../escaped.md").resolve().exists())
        plan = sample_plan()
        plan["waves"][0]["id"] = "W/../../escaped"
        plan["tasks"][0]["wave"] = "W/../../escaped"
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/bad-wave.json", plan), expect=2)
        self.assertIn("must match", payload["error"])

    def test_cli_root_and_init_file_boundaries(self):
        # Outside-repository and secret idea/config inputs are rejected; no project is created.
        for args in [
            ("init", "--idea-file", "/etc/hostname", "--project-id", "bad1"),
            ("init", "--config", "/etc/passwd", "--idea", "x", "--project-id", "bad2"),
        ]:
            code, payload = self._cli(*args, expect=2, project=False)
            self.assertIn("inside the repository", payload["error"])
        (self.root / ".env").write_text("TOKEN=secret\n", encoding="utf-8")
        code, payload = self._cli("init", "--idea-file", ".env", "--project-id", "bad3", expect=2, project=False)
        self.assertIn("secret/env path", payload["error"])
        for pid in ("bad1", "bad2", "bad3"):
            self.assertFalse((self.root / ".autonomous" / "projects" / pid).exists())
        # --root has been removed entirely as a CLI option.
        proc = subprocess.run([sys.executable, str(self.root / "orchestration" / "orchctl.py"),
                               "--root", "/tmp", "list"], cwd=self.root, text=True, capture_output=True)
        self.assertNotEqual(proc.returncode, 0)

    def test_protected_owned_paths_rejected(self):
        self.import_discovery()
        for index, path in enumerate([".opencode/agents/evil.md", "orchestration/orchctl.py", "scripts/x.py",
                                       ".git/hooks/pre-commit", "opencode.json", ".autonomous/projects/p/state.json"]):
            plan = sample_plan(tasks=[sample_task(owned=[path])])
            rc, payload = self._cli("plan-import", "--file", self.write_json(f"PLANNING/prot-{index}.json", plan), expect=2)
            self.assertIn("protected path", payload["error"], path)
        self.assertEqual(self._cli("status")[1]["stage"], "PLANNING")

    def test_discovery_areas_and_requirement_coverage_enforced(self):
        bad = sample_discovery()
        del bad["discovery_areas"]["accessibility"]
        rc, payload = self._cli("discovery-import", "--file", self.write_json("PLANNING/d-bad.json", bad), expect=2)
        self.assertIn("missing areas", payload["error"])
        disc = sample_discovery()
        disc["functional_requirements"].append({
            "id": "FR-003", "description": "Export notes", "priority": "must",
            "acceptance_criteria": ["notes export to JSON"]})
        self.import_discovery(disc)
        plan = sample_plan()  # covers only FR-001, FR-002, NFR-001, US-001
        rc, payload = self._cli("plan-import", "--file", self.write_json("PLANNING/uncovered.json", plan), expect=2)
        self.assertIn("FR-003", payload["error"])
        task = sample_task(covers=["FR-001", "FR-002", "FR-003", "NFR-001", "US-001"])
        self.import_plan(sample_plan(tasks=[task]), name="covered.json")

    def test_workspace_integrity_detects_unowned_and_undeclared_changes(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("unowned.txt", "oops")
        self.write_text("notes.py", "# notes 1\n")
        self.write_text("tests/test_notes.py", "# tests 1\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["notes.py", "tests/test_notes.py"],
                  "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/r1.json", result), expect=2)
        self.assertIn("unowned or undeclared workspace changes", payload["error"])
        self.assertIn("unowned.txt", payload["error"])
        (self.root / "unowned.txt").unlink()
        result["files_changed"] = ["notes.py"]
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/r2.json", result), expect=2)
        self.assertIn("omits actual workspace changes", payload["error"])
        # declared unchanged extra file is rejected once all actual changes are declared
        self.write_text("tests/test_notes.py", "# tests 2\n")
        result["files_changed"] = ["notes.py", "tests/test_notes.py", "unused.py"]
        self.write_text("unused.py", "x")  # now actually changed, but unowned -> ownership error
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/r3.json", result), expect=2)
        self.assertIn("outside owned paths", payload["error"])
        (self.root / "unused.py").unlink()
        result["files_changed"] = ["notes.py", "tests/test_notes.py"]
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/r4.json", result))

    def test_validate_detects_missing_deliverable_and_rejects_evidence_prefix(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# notes\n")
        self.write_text("tests/test_notes.py", "# tests\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["evidence:all done"], "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/e1.json", result), expect=2)
        self.assertIn("outside owned paths", payload["error"])
        result["deliverables"] = ["notes.py", "tests/test_notes.py"]
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/e2.json", result))
        (self.root / "notes.py").unlink()
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("deliverable missing or not a regular repo file: notes.py", " ".join(payload["errors"]))

    def test_task_abort_recovers_crashed_in_progress_task(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# partial 1\n")
        self.write_text("unowned.txt", "oops")
        out = self._cli("task-abort", "--task-id", "T-001", "--reason", "session lost")[1]
        self.assertEqual(out["status"], "FAILED")
        self.assertIn("unowned.txt", out["out_of_scope_changes"])
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "FAILED")
        self._cli("validate")
        (self.root / "unowned.txt").unlink()
        self._cli("task-retry", "--task-id", "T-001", "--reason", "retry after abort")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task(attempt=2)
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "COMPLETED")

    def test_review_identity_premature_duplicate(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        # premature execution review before task completion
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/code-review-premature.json", {
                                    "reviewer": "code-reviewer", "dimension": "code", "verdict": "PASS",
                                    "summary": "x", "findings": []}), expect=2)
        self.assertIn("after all wave tasks are COMPLETED", payload["error"])
        (self.pdir / "REVIEWS" / "execution" / "code-review-premature.json").unlink()
        self.complete_task()
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/forged.json", {
                                    "reviewer": "not-a-real-agent", "dimension": "code", "verdict": "PASS",
                                    "summary": "x", "findings": []}), expect=2)
        self.assertIn("unknown reviewer", payload["error"])
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/security-review-wrongdim.json", {
                                    "reviewer": "code-reviewer", "dimension": "security", "verdict": "PASS",
                                    "summary": "x", "findings": []}), expect=2)
        self.assertIn("must review dimension code", payload["error"])
        # Correct reviewer/dimension but another reviewer's filename prefix is rejected.
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/code-review-crosstest.json", {
                                    "reviewer": "security-reviewer", "dimension": "security", "verdict": "FAIL",
                                    "summary": "x", "findings": [{"severity": "High", "category": "x",
                                        "description": "x", "evidence": "x", "component": "x",
                                        "fix": "x", "acceptance": "x"}]}), expect=2)
        self.assertIn("must match security-review*.json", payload["error"])
        out = self.add_review("execution", "code", "code-reviewer", wave="W1", name="pass1.json",
                              session_id="ses_reviewer_test")[1]
        state = self._cli("show")[1]
        stored = [r for r in state["reviews"] if r["id"] == out["review_id"]][0]
        self.assertEqual(stored["session_id"], "ses_reviewer_test")
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/code-review-dup.json", {
                                    "reviewer": "code-reviewer", "dimension": "code", "verdict": "PASS",
                                    "summary": "again", "findings": []}), expect=2)
        self.assertIn("duplicate PASS", payload["error"])

    def test_independence_check_defense_in_depth(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "code-reviewer",
                  "--override-reason", "defense-in-depth test")
        self.write_text("notes.py", "# notes by code-reviewer\n")
        self.write_text("tests/test_notes.py", "# tests\n")
        result = {"agent": "code-reviewer", "status": "completed", "summary": "done",
                  "deliverables": ["notes.py", "tests/test_notes.py"],
                  "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/r.json", result))
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/code-review-self.json", {
                                    "reviewer": "code-reviewer", "dimension": "code", "verdict": "PASS",
                                    "summary": "x", "findings": []}), expect=2)
        self.assertIn("not independent", payload["error"])

    def test_assignment_override_model_allowlist_and_worktree_mode(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "documentation-engineer", expect=2)
        self.assertIn("differs from task profile", payload["error"])
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer",
                                "--model", "evil/unknown", expect=2)
        self.assertIn("--model", str(payload))
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer",
                                "--model", "opencode-go/deepseek-v4-pro", expect=2)
        self.assertIn("--model", str(payload))
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer",
                                "--worktree", "wt1", expect=2)
        self.assertIn("worktree assignment is disabled", payload["error"])
        out = self._cli("task-assign", "--task-id", "T-001", "--agent", "documentation-engineer",
                        "--override-reason", "docs-only fallback")[1]
        self.assertEqual(out["model"], TEST_MODEL)
        self.assertEqual(out["model_verification"], "CONFIGURATION_VERIFIED")
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["assignment_override"]["to"], "documentation-engineer")
        self.assertEqual(state["project"]["model_lock"]["model_id"], TEST_MODEL)
        self._cli("validate")

    def test_block_in_discovery_and_plan_review_validates(self):
        out = self._cli("block", "--reason", "needs decision", "--type", "technical")[1]
        self._cli("validate")
        self._cli("unblock", "--blocker-id", out["blocker_id"], "--resolution", "decided")
        self.assertEqual(self._cli("status")[1]["stage"], "DISCOVERY")
        self._cli("validate")
        self.import_discovery()
        self.import_plan()
        out = self._cli("block", "--reason", "pause", "--type", "technical")[1]
        self._cli("validate")
        self._cli("unblock", "--blocker-id", out["blocker_id"], "--resolution", "resume")
        self.assertEqual(self._cli("status")[1]["stage"], "PLAN_REVIEW")
        self._cli("validate")

    def test_render_restores_all_derived_views(self):
        self.import_discovery()
        self.import_plan()
        for name in ("REQUIREMENTS.md", "ASSUMPTIONS.md", "ARCHITECTURE.md", "PLAN.md",
                     "WAVES.md", "EXECUTION_DAG.md", "STATE.md", "TASKS/T-001.md"):
            (self.pdir / name).unlink()
        self._cli("validate", expect=1)
        self._cli("render")
        for name in ("REQUIREMENTS.md", "ASSUMPTIONS.md", "ARCHITECTURE.md", "PLAN.md",
                     "WAVES.md", "EXECUTION_DAG.md", "STATE.md", "TASKS/T-001.md"):
            self.assertTrue((self.pdir / name).exists(), name)
        self._cli("validate")

    def test_test_evidence_requires_output_and_is_marked_self_reported(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# notes\n")
        self.write_text("tests/test_notes.py", "# tests\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["notes.py", "tests/test_notes.py"],
                  "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/no-output.json", result), expect=2)
        self.assertIn("output", payload["error"])
        result["tests"][0]["output"] = "ok"
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/with-output.json", result))
        state = self._cli("show")[1]
        self.assertTrue(state["tasks"]["T-001"]["tests"][0]["self_reported"])

    def test_argparse_abbreviations_rejected(self):
        for args in (["--proj", "p1", "status"], ["init", "--conf", "orchestration/config.json", "--idea", "x"]):
            proc = subprocess.run([sys.executable, str(self.root / "orchestration" / "orchctl.py"), *args],
                                  cwd=self.root, text=True, capture_output=True)
            self.assertEqual(proc.returncode, 2, args)
        proc = subprocess.run([sys.executable, str(REPO / "scripts" / "verify_project_state.py"),
                               "--proj", str(self.root), "--profile", "basic"], cwd=self.root,
                              text=True, capture_output=True)
        self.assertEqual(proc.returncode, 2)

    def test_direct_state_and_evidence_tampering_rejected(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# notes\n")
        self.write_text("tests/test_notes.py", "# tests\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["notes.py", "tests/test_notes.py"],
                  "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        # A fake evidence file written directly during task execution is detected.
        fake_review = self.pdir / "REVIEWS" / "execution" / "forged.json"
        fake_review.write_text("{}", encoding="utf-8")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/t1.json", result), expect=2)
        self.assertIn("protected orchestration evidence changed", payload["error"])
        fake_review.unlink()
        # Direct edit of state.json without a matching orchctl history event is detected.
        state_path = self.pdir / "state.json"
        original = state_path.read_text(encoding="utf-8")
        data = json.loads(original)
        data["approvals"].append({"id": "AP-999", "action": "production_deploy", "details": "forged",
                                   "status": "GRANTED", "requested_at": "x", "granted_by": "agent"})
        state_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/t2.json", result), expect=2)
        self.assertIn("state.json", payload["error"])
        state_path.write_text(original, encoding="utf-8")
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/t3.json", result))
        # Tampering with the registered result file or plan source is detected by validate.
        result_path = self.root / "RESULTS_TMP"
        stored = self._cli("show")[1]["tasks"]["T-001"]["result_file"]
        rp = self.root / stored
        rp.write_text(rp.read_text() + " ", encoding="utf-8")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("result file changed after registration", " ".join(payload["errors"]))
        # Restore result via new project in a separate test for source tampering below.
        rp.write_text(rp.read_text()[:-1], encoding="utf-8")
        plan_path = self.pdir / "PLANNING" / "plan-v1.json"
        plan_path.write_text(plan_path.read_text() + " ", encoding="utf-8")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("plan source hash mismatch", " ".join(payload["errors"]))

    def test_replan_cannot_rewrite_completed_task_coverage(self):
        disc = sample_discovery()
        self.import_discovery(disc)
        task1 = sample_task("T-001", owned=["a.py"], covers=["FR-001"])
        task2 = sample_task("T-002", owned=["b.py"], covers=["FR-002", "NFR-001", "US-001"], depends_on=["T-001"])
        self.import_plan(sample_plan(tasks=[task1, task2]))
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task("T-001", files=["a.py"], deliverables=["a.py"])
        self._cli("replan", "--reason", "tamper coverage")
        # Try to move all coverage onto completed T-001 and delete pending T-002.
        tampered = sample_task("T-001", owned=["a.py"], covers=["FR-001", "FR-002", "NFR-001", "US-001"])
        rc, payload = self._cli("plan-import", "--file",
                                self.write_json("PLANNING/plan-v2.json", sample_plan(tasks=[tampered])), expect=2)
        self.assertIn("cannot change metadata of completed task T-001", payload["error"])
        self.assertIn("covers", payload["error"])

    def test_symlink_creation_and_deliverable_rejected(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        (self.root / "notes.py").symlink_to("/etc/hostname")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["tests/test_notes.py"], "files_changed": ["notes.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/sym.json", result), expect=2)
        self.assertIn("symlink", payload["error"])

    def test_unchanged_and_protected_deliverables_rejected(self):
        self.import_discovery()
        self.import_plan()
        self.approve_plan()
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# notes\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["tests/test_notes.py"], "files_changed": ["notes.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/d1.json", result), expect=2)
        self.assertIn("was not changed/created", payload["error"])
        result["deliverables"] = [".opencode/agents/evil.md"]
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file",
                                self.write_json("RESULTS/d2.json", result), expect=2)
        self.assertIn("protected control-plane or secret path", payload["error"])
        result["deliverables"] = ["notes.py"]
        self.write_text("tests/test_notes.py", "# tests\n")
        result["files_changed"] = ["notes.py", "tests/test_notes.py"]
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/d3.json", result))

    def test_snapshot_deletion_and_forged_approval_rejected(self):
        self.import_discovery(); self.import_plan(); self.approve_plan(); self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.write_text("notes.py", "# notes\n"); self.write_text("tests/test_notes.py", "# tests\n")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "done",
                  "deliverables": ["notes.py", "tests/test_notes.py"], "files_changed": ["notes.py", "tests/test_notes.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        snap = self.pdir / "BASELINES" / "T-001-attempt-1-state.json"
        original_snap = snap.read_text()
        snap.unlink()
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/s1.json", result), expect=2)
        self.assertIn("baseline state snapshot missing", payload["error"])
        snap.write_text(original_snap)
        # Forged approval + history event is rejected.
        state_path = self.pdir / "state.json"
        original_state = state_path.read_text()
        data = json.loads(original_state)
        data["approvals"].append({"id": "AP-999", "action": "production_deploy", "details": "forged",
                                   "status": "GRANTED", "requested_at": "x", "granted_by": "agent"})
        data["history"].append({"at": "2026-12-30T00:00:00+00:00", "event": "approval_granted", "details": {"approval": "AP-999"}})
        state_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/s2.json", result), expect=2)
        self.assertIn("unexpected state transition", payload["error"])
        state_path.write_text(original_state)
        # Forged approval_requested carrying status GRANTED is also rejected.
        data = json.loads(original_state)
        data["approvals"].append({"id": "AP-998", "action": "production_deploy", "details": "forged",
                                   "status": "GRANTED", "requested_at": "x", "granted_by": "agent"})
        data["history"].append({"at": "2026-12-30T00:00:00+00:00", "event": "approval_requested", "details": {"approval": "AP-998"}})
        state_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/s3.json", result), expect=2)
        self.assertIn("approval status may not be granted/denied", payload["error"])
        state_path.write_text(original_state)
        self._cli("task-result", "--task-id", "T-001", "--file", self.write_json("RESULTS/s4.json", result))

    def test_source_and_review_hashes_detect_tampering(self):
        self.import_discovery()
        disc = self.pdir / "PLANNING" / "discovery.json"
        original_disc = disc.read_text()
        disc.unlink()
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("discovery source missing", " ".join(payload["errors"]))
        disc.write_text(original_disc + " ")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("discovery source hash mismatch", " ".join(payload["errors"]))
        disc.write_text(original_disc)
        self.import_plan(); self.approve_plan(); self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        self.add_review("execution", "code", "code-reviewer", wave="W1", name="hash1.json")
        state = self._cli("show")[1]
        review = [r for r in state["reviews"] if r["phase"] == "execution"][0]
        rpath = self.root / review["file"]
        original_review = rpath.read_text()
        rpath.write_text(original_review + " ")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("evidence file changed after registration", " ".join(payload["errors"]))
        rpath.write_text(original_review)
        self._cli("validate")
        # Replanning to PLANNING still validates the previous plan source hash.
        self._cli("replan", "--reason", "source hash check")
        plan1 = self.pdir / "PLANNING" / "plan-v1.json"
        original_plan = plan1.read_text()
        plan1.write_text(original_plan + " ")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("plan source hash mismatch", " ".join(payload["errors"]))
        plan1.write_text(original_plan)

    def test_overridden_project_config_model_conflicts_with_frontmatter(self):
        cfg = json.loads((self.root / "orchestration" / "config.json").read_text())
        cfg["models"] = {"implementation": "opencode-go/deepseek-v4-pro"}
        (self.root / "orchestration" / "config-bad.json").write_text(json.dumps(cfg))
        rc, payload = self._cli("init", "--idea", "Config mismatch", "--project-id", "cfg",
                                "--config", "orchestration/config-bad.json", project=False, expect=2)
        self.assertIn("forbidden", payload["error"])
        self.assertIn("models", payload["error"])
        self.assertFalse((self.root / ".autonomous" / "projects" / "cfg").exists())

    def test_replan_accepts_unchanged_omitted_optional_booleans(self):
        task = sample_task()
        task.pop("testing_required"); task.pop("review_required")
        plan = sample_plan(tasks=[task])
        self.import_discovery(); self.import_plan(plan); self.approve_plan(); self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        self._cli("replan", "--reason", "unchanged optional booleans")
        self.import_plan(plan, name="plan-v2.json")
        self.assertEqual(self._cli("status")[1]["plan_version"], 2)

    def test_dot_slash_owned_patterns_validate(self):
        task = sample_task(owned=["./notes.py", "./tests/test_notes.py"])
        self.import_discovery(); self.import_plan(sample_plan(tasks=[task])); self.approve_plan(); self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        self._cli("validate")


class LimitTests(OrchTestCase):
    def setUp(self):
        super().setUp()
        cfg = json.loads((self.root / "orchestration" / "config.json").read_text())
        cfg["limits"].update({"max_plan_rounds": 1, "max_replans": 2, "max_wave_review_rounds": 1,
                              "max_final_review_rounds": 1, "max_concurrent_writers": 1})
        (self.root / "orchestration" / "config.json").write_text(json.dumps(cfg))
        self.project = "lim"
        self.pdir = self.root / ".autonomous" / "projects" / self.project
        self._cli("init", "--idea", "Limit test", "--project-id", self.project, project=False)

    def test_limits_enforced(self):
        self.import_discovery()
        # two disjoint tasks to test concurrency limit
        plan = sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])])
        self.import_plan(plan)
        self._cli("plan-reject", "--reason", "first revision")
        self.import_plan(sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])]),
                         name="plan-rev.json")
        rc, payload = self._cli("plan-reject", "--reason", "second revision", expect=2)
        self.assertIn("plan review round limit", payload["error"])
        self.pass_plan_reviews(prefix="v2-")
        self._cli("plan-approve", "--version", "2")
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        rc, payload = self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer", expect=2)
        self.assertIn("max_concurrent_writers", payload["error"])
        self.complete_task("T-001", files=["a.py"], deliverables=["a.py"])
        # T-002 still pending; assign/complete
        self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer")
        result = {"agent": "backend-engineer", "status": "completed", "summary": "b done",
                  "deliverables": ["b.py"], "files_changed": ["b.py"],
                  "tests": [{"command": "t", "exit_code": 0, "summary": "ok", "output": "ok"}],
                  "findings": [], "risks": [], "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": []}
        self.write_text("b.py", "# b unique\n")
        self._cli("task-result", "--task-id", "T-002", "--file", self.write_json("RESULTS/b.json", result))
        # wave review round limit: one FAIL allowed, further execution review rejected
        self.add_review("execution", "security", "security-reviewer", wave="W1", verdict="FAIL",
                        name="sec-fail.json", findings=[{
                            "severity": "High", "category": "security", "description": "issue",
                            "evidence": "a.py", "component": "a.py", "fix": "fix", "acceptance": "test"}])
        rc, payload = self._cli("review-add", "--phase", "execution", "--wave", "W1", "--file",
                                self.write_json("REVIEWS/execution/code-pass.json", {
                                    "reviewer": "code-reviewer", "dimension": "code", "verdict": "PASS",
                                    "summary": "x", "findings": []}), expect=2)
        self.assertIn("wave review round limit", payload["error"])
        # replan once (allowed), second replan after re-approval hits the limit
        self._cli("replan", "--reason", "remediate security issue")
        self.import_plan(sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])]),
                         name="plan-v3.json")
        state = self._cli("show")[1]
        fid = [f["id"] for r in state["reviews"] for f in r["findings"]][0]
        self._cli("finding-resolve", "--finding-id", fid, "--resolution", "remediation planned", "--evidence", "plan-v3")
        self.pass_plan_reviews(prefix="v3-")
        self._cli("plan-approve", "--version", "3")
        # wave restart, fresh reviews, resolve old finding already resolved; accept wave
        self._cli("wave-start", "W1")
        self.pass_wave_reviews(prefix="v3-")
        self._cli("wave-accept", "W1")
        self._cli("final-review-start")
        self.add_review("final", "user_acceptance", "acceptance-reviewer", verdict="FAIL", name="final-fail.json",
                        findings=[{"severity": "High", "category": "requirements", "description": "bad",
                                   "evidence": "x", "component": "x", "fix": "x", "acceptance": "x"}])
        self._cli("final-reject", "--reason", "needs remediation")
        # direct plan-import from REMEDIATION keeps final_round=1; approval then final-review-start hits limit
        self.import_plan(sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])]),
                         name="plan-v4.json")
        state = self._cli("show")[1]
        fid2 = [f["id"] for r in state["reviews"] for f in r["findings"] if f["status"] == "OPEN"][0]
        self._cli("finding-resolve", "--finding-id", fid2, "--resolution", "remediated", "--evidence", "plan-v4")
        self.pass_plan_reviews(prefix="v4-")
        self._cli("plan-approve", "--version", "4")
        # Direct remediation plan-import consumed the second replan; explicit replan is now rejected.
        self.assertEqual(self._cli("status")[1]["plan_version"], 4)
        rc, payload = self._cli("replan", "--reason", "third replan", expect=2)
        self.assertIn("replan limit", payload["error"])
        rc, payload = self._cli("final-review-start", expect=2)
        self.assertIn("final review round limit", payload["error"])


class ModelLockTests(OrchTestCase):
    def prepare_wave(self, plan=None):
        self.import_discovery()
        self.import_plan(plan or sample_plan())
        self.approve_plan()
        self._cli("wave-start", "W1")

    def task_result_payload(self, task="T-001", attempt=1, files=None, status="completed", tests=None):
        files = ["notes.py", "tests/test_notes.py"] if files is None else files
        for path in files:
            self.write_text(path, f"# implemented {task} attempt {attempt}\n")
        payload = {
            "agent": "backend-engineer", "status": status, "summary": "done",
            "deliverables": files if status == "completed" else [],
            "files_changed": files,
            "tests": tests if tests is not None else [
                {"command": "python3 -m unittest", "exit_code": 0, "summary": "2 passed", "output": "2 passed"}],
            "findings": [], "risks": [], "assumptions": [], "dependencies": [],
            "recommended_next_actions": [], "blockers": [],
        }
        path = self.write_json(f"RESULTS/{task}-attempt-{attempt}-backend-engineer.json", payload)
        return path

    def record_runtime(self, session="ses_child_0001", agent="backend-engineer", kind="primary",
                       model=TEST_MODEL, depth=0, expect=0, env=None):
        return self._cli("model-runtime-record", "--session-id", session, "--agent", agent,
                         "--kind", kind, "--model", model, "--delegation-depth", str(depth),
                         expect=expect, env=env)

    def resolve_open_violation(self, violation_id="MV-001"):
        return self._cli("model-violation-resolve", "--violation-id", violation_id,
                         "--resolution", "configuration corrected", "--evidence", "unit test")

    def test_init_captures_model_from_session_api(self):
        state = self._cli("show")[1]
        lock = state["project"]["model_lock"]
        self.assertEqual(lock["model_id"], TEST_MODEL)
        self.assertEqual(lock["provider_id"], "opencode-go")
        self.assertEqual(lock["model"], "deepseek-v4.1-flash")
        self.assertEqual(lock["variant"], "default")
        self.assertEqual(lock["version"], 1)
        self.assertEqual(lock["source"], "opencode-session-api")
        self.assertEqual(lock["source_session_id"], "ses_test_0001")
        self.assertEqual(lock["plugin_sha256"],
                         __import__("hashlib").sha256((self.root / ".opencode" / "plugins" / "model-lock.ts").read_bytes()).hexdigest())
        events = [e for e in state["history"] if e["event"] == "model_lock_created"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["details"]["model_id"], TEST_MODEL)
        self.assertEqual(events[0]["details"]["source"], "opencode-session-api")
        # No OPENCODE_SESSION_ID blocks init even if legacy env name is present; no fallback exists.
        rc, payload = self._cli("init", "--idea", "blocked", "--project-id", "noctx", project=False,
                                env={"OPENCODE_SESSION_ID": None,
                                     "ORCHESTRATION_SESSION_MODEL": "opencode-go/deepseek-v4.1-flash#default"},
                                expect=2)
        self.assertIn("OPENCODE_SESSION_ID", payload["error"])
        self.assertFalse((self.root / ".autonomous" / "projects" / "noctx").exists())
        # Another session model is resolved exactly via the API.
        out = self._cli("init", "--idea", "second", "--project-id", "p2", project=False,
                        env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"})[1]
        self.assertEqual(out["model_lock"], "opencode-go/deepseek-v4-pro#default")
        # Valid OpenCode model IDs may contain nested slashes.
        out = self._cli("init", "--idea", "slash", "--project-id", "p3", project=False,
                        env={"FAKE_OPENCODE_MODEL": "nvidia/minimaxai/minimax-m3.1-flash#default"})[1]
        self.assertEqual(out["model_lock"], "nvidia/minimaxai/minimax-m3.1-flash#default")
        state3 = self._cli("--project", "p3", "show", project=False)[1]
        self.assertEqual(state3["project"]["model_lock"]["model"], "minimaxai/minimax-m3.1-flash")
        self.assertEqual(state3["project"]["model_lock"]["provider_id"], "nvidia")

    def test_lock_immutable_and_tamper_detected(self):
        before = self._cli("show")[1]["project"]["model_lock"]
        self._cli("render")
        after = self._cli("show")[1]["project"]["model_lock"]
        self.assertEqual(before["model_id"], after["model_id"])
        self.assertEqual(before["version"], after["version"])
        rc, payload = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                                "--approval-id", "AP-999", "--reason", "unauthorized", expect=2)
        self.assertIn("approval not found", payload["error"])
        state_path = self.pdir / "state.json"
        original = state_path.read_text()
        tampered = json.loads(original)
        tampered["project"]["model_lock"]["model_id"] = "opencode-go/deepseek-v4-pro#default"
        state_path.write_text(json.dumps(tampered, indent=2, ensure_ascii=False) + "\n")
        rc, payload = self._cli("validate", expect=1)
        joined = " ".join(payload["errors"])
        self.assertIn("model consistency", joined)
        self.assertIn("components disagree", joined)
        state_path.write_text(original)
        self._cli("validate")

    def test_configuration_consistency_and_no_role_models(self):
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["configured_agents"], 29)
        self.assertEqual(status["model_consistency"]["consistent_agents"], 29)
        self.assertEqual(status["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        cfg_path = self.root / "orchestration" / "config.json"
        cfg_original = cfg_path.read_text()
        cfg = json.loads(cfg_original)
        self.assertNotIn("models", cfg)
        cfg["models"] = {"review": "opencode-go/deepseek-v4-pro"}
        cfg_path.write_text(json.dumps(cfg))
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("forbidden role/fallback model key", " ".join(payload["errors"]))
        cfg_path.write_text(cfg_original)
        cat_path = self.root / "orchestration" / "agent-catalog.json"
        cat_original = cat_path.read_text()
        cat = json.loads(cat_original)
        cat["agents"]["backend-engineer"]["model_role"] = "implementation"
        cat_path.write_text(json.dumps(cat))
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("model_role", " ".join(payload["errors"]))
        cat_path.write_text(cat_original)
        self._cli("validate")

    def test_frontmatter_divergence_blocks_validation_and_assign(self):
        self.prepare_wave()
        agent_path = self.root / ".opencode" / "agents" / "backend-engineer.md"
        original = agent_path.read_text()
        agent_path.write_text(original.replace("mode: subagent\n", "mode: subagent\nmodel: opencode-go/deepseek-v4-pro\n", 1))
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("frontmatter declares a model override", " ".join(payload["errors"]))
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer", expect=2)
        self.assertIn("model consistency", payload["error"])
        agent_path.write_text(original)
        self._cli("validate")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")

    def test_nested_subagent_inheritance_and_runtime_record(self):
        cfg = json.loads((self.root / "opencode.json").read_text())
        self.assertEqual(cfg["experimental"]["subagent_depth"], 2)
        plugin = (self.root / ".opencode" / "plugins" / "model-lock.ts").read_text()
        self.assertIn('ctx.session.hook("experimental.model.resolve"', plugin)
        self.assertIn("parentID", plugin)
        out = self.record_runtime(session="ses_grandchild_1", agent="test-engineer", model=TEST_MODEL)[1]
        self.assertEqual(out["result"], "MATCH")
        self.assertEqual(out["verification_level"], "VERIFIED")
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["runtime_observations"], 1)
        self.assertEqual(status["model_consistency"]["tasks_with_sessions"], 0)
        self.assertEqual(status["model_consistency"]["runtime_coverage"], "UNAVAILABLE")
        self._cli("validate")

    def test_delegation_model_mismatch_blocks_task_assign_and_session(self):
        self.prepare_wave()
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer", expect=2,
                                env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"})
        self.assertIn("delegation blocked", payload["error"])
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["status"], "PENDING")
        violations = state["project"]["model_lock"]["violations"]
        self.assertEqual(violations[0]["expected_model_id"], TEST_MODEL)
        self.assertEqual(violations[0]["actual_model_id"], "opencode-go/deepseek-v4-pro#default")
        self.assertEqual(violations[0]["delegation_depth"], 0)
        self.assertEqual(self._cli("status")[1]["model_consistency"]["overall"], "MISMATCH")
        self._cli("validate", expect=1)
        self.resolve_open_violation("MV-001")
        self._cli("validate")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        # Child session resolved-model mismatch blocks task-session and records a violation.
        rc, payload = self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_bad",
                                env={"FAKE_OPENCODE_CHILD_MISMATCH_MODEL": "opencode-go/deepseek-v4-pro#default"}, expect=2)
        self.assertIn("task-session blocked", payload["error"])
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "MISMATCH")
        open_v = [v for v in state["project"]["model_lock"]["violations"] if v["status"] == "OPEN"]
        self.assertEqual(open_v[0]["delegation_depth"], 1)
        self._cli("validate", expect=1)

    def test_runtime_mismatch_blocks_result_and_gates(self):
        self.import_discovery()
        self.import_plan()
        self.pass_plan_reviews()
        self.record_runtime(session="ses_bad_early", agent="backend-engineer",
                            model="opencode-go/deepseek-v4-pro#default")
        rc, payload = self._cli("plan-approve", "--version", "1", expect=2)
        self.assertIn("model consistency blocks plan approval", payload["error"])
        self.resolve_open_violation("MV-001")
        self._cli("plan-approve", "--version", "1")
        self._cli("wave-start", "W1")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_0001")
        self.record_runtime(session="ses_child_0001", agent="backend-engineer",
                            model="opencode-go/deepseek-v4-pro#default")
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "MISMATCH")
        result_path = self.task_result_payload()
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", result_path, expect=2)
        self.assertIn("model consistency blocks task result", payload["error"])
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("model consistency violation", " ".join(payload["errors"]))
        self.resolve_open_violation("MV-002")
        self._cli("task-abort", "--task-id", "T-001", "--reason", "model mismatch blocked")
        self._cli("task-retry", "--task-id", "T-001", "--reason", "retry locked model")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_0002")
        self.record_runtime(session="ses_child_0002", agent="backend-engineer", model=TEST_MODEL)
        result_path2 = self.task_result_payload(attempt=2)
        self._cli("task-result", "--task-id", "T-001", "--file", result_path2)
        self.pass_wave_reviews()
        self.record_runtime(session="ses_wave_bad", agent="code-reviewer",
                            model="opencode-go/deepseek-v4-pro#default")
        rc, payload = self._cli("wave-accept", "W1", expect=2)
        self.assertIn("model consistency blocks wave acceptance", payload["error"])
        self.resolve_open_violation("MV-003")
        self._cli("wave-accept", "W1")
        self._cli("final-review-start")
        self.add_review("final", "user_acceptance", "acceptance-reviewer", name="final.json")
        self.record_runtime(session="ses_final_bad", agent="acceptance-reviewer",
                            model="opencode-go/deepseek-v4-pro#default")
        rc, payload = self._cli("project-accept", "--summary", "all verified", expect=2)
        self.assertIn("model consistency blocks project acceptance", payload["error"])
        self.resolve_open_violation("MV-004")
        self._cli("project-accept", "--summary", "all verified")
        state = self._cli("show")[1]
        self.assertEqual(state["accepted_model_consistency"]["overall"], "VERIFIED")

    def test_missing_runtime_evidence_is_configuration_verified(self):
        status = self._cli("status")[1]
        mc = status["model_consistency"]
        self.assertEqual(mc["overall"], "CONFIGURATION_VERIFIED")
        self.assertEqual(mc["runtime_status"], "UNAVAILABLE")
        self.assertEqual(mc["runtime_coverage"], "UNAVAILABLE")
        self.assertEqual(mc["mismatches"], 0)
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.complete_task()
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "CONFIGURATION_VERIFIED")
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        self.assertNotEqual(status["model_consistency"]["overall"], "VERIFIED")
        self._cli("validate")

    def test_task_with_session_requires_runtime_observation(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_0001")
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["tasks_with_sessions"], 1)
        self.assertEqual(status["model_consistency"]["runtime_coverage"], "PARTIAL")
        result_path = self.task_result_payload()
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", result_path, expect=2)
        self.assertIn("runtime model observation missing", payload["error"])
        self.assertIn("never forge", payload["error"])
        recover = self._cli("recover")[1]
        self.assertIn("missing_observation", recover["model_remediation"])
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "IN_PROGRESS")
        self._cli("validate")

    def test_runtime_match_upgrades_to_verified(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_0001")
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "CONFIGURATION_VERIFIED")
        first = self.record_runtime(session="ses_child_0001", agent="backend-engineer")[1]
        second = self.record_runtime(session="ses_child_0001", agent="backend-engineer")[1]
        self.assertEqual(first["result"], "MATCH")
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "VERIFIED")
        task_obs = [o for o in state["project"]["model_lock"]["runtime_observations"]
                    if o["session_id"] == "ses_child_0001"]
        self.assertEqual(len(task_obs), 1)
        # Mid-task runtime observation must not trip state-integrity or STATE.md sync.
        self._cli("validate")
        self.complete_task()
        status = self._cli("status")[1]
        mc = status["model_consistency"]
        self.assertEqual(mc["runtime_coverage"], "COMPLETE")
        self.assertEqual(mc["runtime_status"], "VERIFIED")
        self.assertEqual(mc["overall"], "VERIFIED")
        self.assertGreaterEqual(mc["verified_delegations"], 1)
        self._cli("validate")

    def test_no_fallback_policy_and_mismatch_no_alternate(self):
        cfg = json.loads((self.root / "orchestration" / "config.json").read_text())
        self.assertIs(cfg["model_policy"]["any_fallback"], False)
        self.assertNotIn("models", cfg)
        plugin = (self.root / ".opencode" / "plugins" / "model-lock.ts").read_text()
        self.assertNotIn("fallbackModel", plugin)
        self.assertIn("MODEL_LOCK_VIOLATION", plugin)
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer", expect=2,
                  env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"})
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["status"], "PENDING")
        self.assertIsNone(state["tasks"]["T-001"]["model"])
        self.assertEqual(state["project"]["model_lock"]["model_id"], TEST_MODEL)
        self.assertEqual(state["project"]["model_lock"]["version"], 1)

    def test_recovery_preserves_lock(self):
        before = self._cli("show")[1]["project"]["model_lock"]
        self._cli("block", "--reason", "pause")
        self._cli("unblock", "--blocker-id", "B-001", "--resolution", "resume")
        self._cli("render")
        after = self._cli("show")[1]["project"]["model_lock"]
        self.assertEqual(before["model_id"], after["model_id"])
        self.assertEqual(before["version"], after["version"])
        self.assertEqual(before["plugin_sha256"], after["plugin_sha256"])
        recover = self._cli("recover")[1]
        self.assertEqual(recover["model_lock"]["model_id"], TEST_MODEL)
        self.assertIn("provider_unavailable", recover["model_remediation"])
        self._cli("validate")

    def test_resumed_session_mismatch_and_match_checked(self):
        self._cli("render", env={"OPENCODE_SESSION_ID": "ses_resumed_0001"})
        state = self._cli("show")[1]
        self.assertIn("ses_resumed_0001", state["project"]["model_lock"]["orchestrator_sessions"])
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        # Plugin runtime observation may be recorded before task-session; task-session reconciles it.
        self.record_runtime(session="ses_resumed_child", agent="backend-engineer", model=TEST_MODEL)
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_resumed_child")
        state = self._cli("show")[1]
        self.assertEqual(state["tasks"]["T-001"]["model_verification"], "VERIFIED")
        self.complete_task()
        self._cli("validate")

    def test_plugin_hash_tamper_blocks_gates(self):
        self.prepare_wave()
        plugin_path = self.root / ".opencode" / "plugins" / "model-lock.ts"
        original = plugin_path.read_text()
        plugin_path.write_text(original + "\n// tampered while preserving MODEL_LOCK_PLUGIN_V1\n")
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("plugin content hash mismatch", " ".join(payload["errors"]))
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer", expect=2)
        self.assertIn("model consistency", payload["error"])
        plugin_path.write_text(original)
        self._cli("validate")

    def test_model_migrate_fail_closed_preconditions(self):
        # Missing/malformed structured new_model rejected at approval request.
        rc, payload = self._cli("approval-request", "--action", "model_migration",
                                "--details", "new_model=opencode-go/deepseek-v4-pro", expect=2)
        self.assertIn("--new-model", payload["error"])
        rc, payload = self._cli("approval-request", "--action", "model_migration",
                                "--new-model", "opencode-go/deepseek-v4-pro",
                                "--details", "new_model=opencode-go/deepseek-v4-pro; new_model=opencode-go/other", expect=2)
        self.assertIn("ambiguous", payload["error"])
        rc, payload = self._cli("approval-request", "--action", "model_migration",
                                "--new-model", "opencode-go/unknown-model#default", expect=2)
        self.assertIn("not available", payload["error"])
        # Requested but denied approval cannot migrate.
        out = self._cli("approval-request", "--action", "model_migration",
                        "--new-model", "opencode-go/deepseek-v4-pro#default", "--details", "capacity")[1]
        self._cli("approval-deny", "--approval-id", out["approval_id"], "--reason", "denied")
        rc, payload = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                                "--approval-id", out["approval_id"], "--reason", "test", expect=2)
        self.assertIn("GRANTED", payload["error"])
        # In-progress task blocks migration.
        out2 = self._cli("approval-request", "--action", "model_migration",
                         "--new-model", "opencode-go/deepseek-v4-pro#default", "--details", "capacity")[1]
        self._cli("approval-grant", "--approval-id", out2["approval_id"], "--granted-by", "human:tester")
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        rc, payload = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                                "--approval-id", out2["approval_id"], "--reason", "test", expect=2)
        self.assertIn("IN_PROGRESS", payload["error"])
        self.assertEqual(self._cli("show")[1]["project"]["model_lock"]["version"], 1)

    def test_authorized_model_migration_audited(self):
        self.record_runtime(session="ses_pre_migration", agent="backend-engineer",
                            model="opencode-go/deepseek-v4-pro#default")
        out = self._cli("approval-request", "--action", "model_migration",
                        "--new-model", "opencode-go/deepseek-v4-pro#default",
                        "--details", "provider capacity change")[1]
        self.assertEqual(out["new_model"], "opencode-go/deepseek-v4-pro#default")
        self._cli("approval-grant", "--approval-id", out["approval_id"], "--granted-by", "human:tester")
        migrated = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                             "--approval-id", out["approval_id"], "--reason", "capacity")[1]
        self.assertEqual(migrated["lock_version"], 2)
        self.assertEqual(migrated["previous_model_id"], TEST_MODEL)
        self.assertEqual(migrated["model_lock"], "opencode-go/deepseek-v4-pro#default")
        state = self._cli("show")[1]
        lock = state["project"]["model_lock"]
        self.assertEqual(lock["version"], 2)
        self.assertEqual(lock["model_id"], "opencode-go/deepseek-v4-pro#default")
        self.assertEqual(len(lock["migrations"]), 1)
        mig = lock["migrations"][0]
        self.assertEqual(mig["approval_id"], out["approval_id"])
        self.assertEqual(mig["authorized_by"], "human:tester")
        self.assertEqual(mig["from_model_id"], TEST_MODEL)
        self.assertTrue((self.root / mig["adr_file"]).exists())
        self.assertTrue(any(d["id"] == mig["adr_id"] for d in state["decisions"]))
        self.assertEqual(len([e for e in state["history"] if e["event"] == "model_migrated"]), 1)
        self.assertTrue(all(v["status"] == "SUPERSEDED" for v in lock["violations"]))
        status = self._cli("status")[1]
        self.assertEqual(status["model_lock"]["model_id"], "opencode-go/deepseek-v4-pro#default")
        self.assertEqual(status["model_lock"]["version"], 2)
        self.assertEqual(status["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        self._cli("validate")
        # Old observations are not counted against the new lock version.
        self.assertEqual(status["model_consistency"]["runtime_observations"], 0)
        # Previously consumed approval cannot be replayed for another migration.
        out3 = self._cli("approval-request", "--action", "model_migration",
                         "--new-model", "opencode-go/deepseek-v4.1-flash#default", "--details", "rollback",
                         env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"})[1]
        self._cli("approval-grant", "--approval-id", out3["approval_id"], "--granted-by", "human:tester")
        self._cli("model-migrate", "--model", "opencode-go/deepseek-v4.1-flash",
                  "--approval-id", out3["approval_id"], "--reason", "rollback")
        rc, payload = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                                "--approval-id", out["approval_id"], "--reason", "replay", expect=2)
        self.assertIn("already consumed", payload["error"])
        self._cli("validate")

    def test_review_lock_version_filtered_after_migration(self):
        self.import_discovery()
        self.import_plan()
        self.pass_plan_reviews()
        self.assertEqual(self._cli("status")[1]["model_consistency"]["reviews_with_sessions"], 8)
        out = self._cli("approval-request", "--action", "model_migration",
                        "--new-model", "opencode-go/deepseek-v4-pro#default", "--details", "review migration")[1]
        self._cli("approval-grant", "--approval-id", out["approval_id"], "--granted-by", "human:tester")
        self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                  "--approval-id", out["approval_id"], "--reason", "review coverage reset")
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["reviews_with_sessions"], 0)
        self.assertEqual(status["model_consistency"]["runtime_observations"], 0)
        self.assertEqual(status["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        self._cli("validate")

    def test_status_validate_recover_model_consistency(self):
        status = self._cli("status")[1]
        self.assertIn("model_lock", status)
        mc = status["model_consistency"]
        for key in ("overall", "pass", "configured_agents", "consistent_agents",
                    "delegation_checks", "verified_delegations", "runtime_observations",
                    "runtime_verified_tasks", "tasks_with_sessions", "runtime_coverage",
                    "mismatches", "runtime_status"):
            self.assertIn(key, mc)
        validation = self._cli("validate")[1]
        self.assertEqual(validation["model_consistency"]["overall"], "CONFIGURATION_VERIFIED")
        recover = self._cli("recover")[1]
        self.assertIn("model_lock", recover)
        self.assertIn("model_consistency", recover)
        self.assertIn("missing_observation", recover["model_remediation"])
        # Coverage edge: PENDING task without session is not counted; assigned task with session is.
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_cov_0001")
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["tasks_with_sessions"], 1)
        self.assertEqual(status["model_consistency"]["runtime_verified_tasks"], 0)
        self.assertEqual(status["model_consistency"]["runtime_coverage"], "PARTIAL")
        self.record_runtime(session="ses_cov_0001", agent="backend-engineer", model=TEST_MODEL)
        status = self._cli("status")[1]
        self.assertEqual(status["model_consistency"]["runtime_verified_tasks"], 1)
        self.assertEqual(status["model_consistency"]["runtime_coverage"], "COMPLETE")
        self.assertEqual(status["model_consistency"]["overall"], "VERIFIED")

    def test_quoted_frontmatter_and_exact_agent_inventory(self):
        self.prepare_wave()
        agent_path = self.root / ".opencode" / "agents" / "backend-engineer.md"
        original = agent_path.read_text()
        agent_path.write_text(original.replace(
            "mode: subagent\n", 'mode: subagent\n"model": "opencode-go/deepseek-v4-pro"\n', 1))
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("frontmatter declares a model override", " ".join(payload["errors"]))
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer", expect=2)
        self.assertIn("model consistency", payload["error"])
        agent_path.write_text(original)
        self._cli("validate")
        cat_path = self.root / "orchestration" / "agent-catalog.json"
        cat_original = cat_path.read_text()
        cat = json.loads(cat_original)
        del cat["agents"]["backend-engineer"]
        cat_path.write_text(json.dumps(cat))
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("exactly 29 agents", " ".join(payload["errors"]))
        cat_path.write_text(cat_original)
        self._cli("validate")

    def test_session_api_failure_fails_closed(self):
        self.prepare_wave()
        rc, payload = self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer",
                                env={"FAKE_OPENCODE_FAIL_SESSION_PREFIX": "ses_test"},
                                expect=2)
        self.assertIn("cannot verify parent session model", payload["error"])
        self.assertEqual(self._cli("show")[1]["tasks"]["T-001"]["status"], "PENDING")
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        rc, payload = self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_child_fail",
                                env={"FAKE_OPENCODE_FAIL_SESSION_PREFIX": "ses_child_fail"}, expect=2)
        self.assertIn("task-session blocked", payload["error"])

    def test_reviewer_session_api_failure_fails_closed(self):
        self.import_discovery()
        self.import_plan()
        review = {"reviewer": "plan-architecture-reviewer", "dimension": "architecture",
                  "verdict": "PASS", "summary": "x", "findings": []}
        rel = self.write_json("REVIEWS/planning/architecture-review-apifail.json", review)
        rc, payload = self._cli("review-add", "--phase", "planning", "--file", rel,
                                "--session-id", "ses_fail_reviewer",
                                env={"FAKE_OPENCODE_FAIL_SESSION_PREFIX": "ses_fail"}, expect=2)
        self.assertIn("review-add blocked", payload["error"])
        self.assertEqual(self._cli("show")[1]["reviews"], [])

    def test_rendered_markdown_redacts_session_ids(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_redaction_probe_001")
        self.record_runtime(session="ses_redaction_probe_001", agent="backend-engineer")
        self.complete_task()
        for path in self.pdir.rglob("*.md"):
            self.assertNotIn("ses_redaction_probe_001", path.read_text(encoding="utf-8"), str(path))
            self.assertNotIn("ses_test_0001", path.read_text(encoding="utf-8"), str(path))

    def test_failure_markdown_redacts_session_ids(self):
        plan = sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])])
        self.prepare_wave(plan)
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        path = self.task_result_payload(files=["a.py"], status="failed")
        result_file = self.root / path
        payload = json.loads(result_file.read_text(encoding="utf-8"))
        payload["summary"] = "failed ses_taskfail_secret_003"
        result_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        self._cli("task-result", "--task-id", "T-001", "--file", path)
        self._cli("task-assign", "--task-id", "T-002", "--agent", "backend-engineer")
        self._cli("task-abort", "--task-id", "T-002", "--reason", "timeout ses_abort_secret_002")
        self._cli("failure-add", "--reason", "probe ses_failure_secret_001")
        self._cli("render")
        for markdown in self.pdir.rglob("*.md"):
            text = markdown.read_text(encoding="utf-8")
            for secret in ("ses_failure_secret_001", "ses_abort_secret_002", "ses_taskfail_secret_003"):
                self.assertNotIn(secret, text, str(markdown))
        self._cli("validate")

    def test_forged_runtime_observation_rejected_during_task(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_forge_0001")
        state_path = self.pdir / "state.json"
        state = json.loads(state_path.read_text())
        lock = state["project"]["model_lock"]
        lock["runtime_observations"].append({
            "id": "MO-999", "lock_version": lock["version"], "session_id": "ses_forge_0001",
            "agent": "backend-engineer", "kind": "primary", "model_id": lock["model_id"],
            "observed_at": "2026-12-30T00:00:00+00:00", "task_id": "T-001",
            "parent_session_id": None, "delegation_depth": 0, "matched": True,
            "source": "plugin-model-resolve",
        })
        state_path.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n")
        result_path = self.task_result_payload()
        rc, payload = self._cli("task-result", "--task-id", "T-001", "--file", result_path, expect=2)
        self.assertIn("without matching", payload["error"])

    def test_human_only_commands_reject_agent_session_context(self):
        out = self._cli("approval-request", "--action", "model_migration",
                        "--new-model", "opencode-go/deepseek-v4-pro#default", "--details", "guard test")[1]
        rc, payload = self._cli("approval-grant", "--approval-id", out["approval_id"],
                                "--granted-by", "agent:self",
                                env={"OPENCODE_SESSION_ID": "ses_agent_context"}, expect=2)
        self.assertIn("human outside an OpenCode", payload["error"])
        rc, payload = self._cli("model-violation-resolve", "--violation-id", "MV-001",
                                "--resolution", "x", "--evidence", "y",
                                env={"OPENCODE_SESSION_ID": "ses_agent_context"}, expect=2)
        self.assertIn("human outside an OpenCode", payload["error"])
        rc, payload = self._cli("session-bind", "--session-id", "ses_bound_guard",
                                env={"OPENCODE_SESSION_ID": "ses_agent_context"}, expect=2)
        self.assertIn("human outside an OpenCode", payload["error"])
        out_bind = self._cli("session-bind", "--session-id", "ses_bound_human_0001")[1]
        self.assertTrue(out_bind["ok"])
        self.assertIn("ses_bound_human_0001",
                      self._cli("show")[1]["project"]["model_lock"]["orchestrator_sessions"])
        proc = subprocess.run(
            [sys.executable, str(self.root / "orchestration" / "orchctl.py"), "--project", self.project,
             "model-runtime-record", "--session-id", "ses_x", "--agent", "a", "--kind", "primary",
             "--model", TEST_MODEL],
            cwd=self.root, text=True, capture_output=True, env=self._cli_env(),
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("authenticated plugin channel", proc.stderr)

    def test_failed_task_with_session_coverage(self):
        plan = sample_plan(tasks=[sample_task("T-001", owned=["a.py"]), sample_task("T-002", owned=["b.py"])])
        self.prepare_wave(plan)
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self._cli("task-session", "--task-id", "T-001", "--session-id", "ses_failed_0001")
        self.record_runtime(session="ses_failed_0001", agent="backend-engineer", model=TEST_MODEL)
        result = {
            "agent": "backend-engineer", "status": "failed", "summary": "failed intentionally",
            "deliverables": [], "files_changed": [], "tests": [], "findings": [], "risks": [],
            "assumptions": [], "dependencies": [], "recommended_next_actions": [], "blockers": [],
        }
        path = self.write_json("RESULTS/T-001-attempt-1-failed.json", result)
        self._cli("task-result", "--task-id", "T-001", "--file", path)
        status = self._cli("status")[1]
        self.assertEqual(status["tasks"]["T-001"], "FAILED")
        self.assertEqual(status["model_consistency"]["tasks_with_sessions"], 1)
        self.assertEqual(status["model_consistency"]["runtime_verified_tasks"], 1)
        self._cli("validate")

    def test_wrong_session_model_cannot_mutate_project(self):
        # Create a second project with a different lock; active project becomes p2.
        self._cli("init", "--idea", "second project", "--project-id", "p2", project=False,
                  env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"})
        # Current session resolves to p2's model; mutating p1 (lock flash) must fail closed.
        path = self.write_json("PLANNING/discovery.json", sample_discovery())
        rc, payload = self._cli("discovery-import", "--file", path,
                                env={"FAKE_OPENCODE_MODEL": "opencode-go/deepseek-v4-pro#default"}, expect=2)
        self.assertIn("model consistency blocks", payload["error"])
        self.assertEqual(self._cli("status")[1]["stage"], "DISCOVERY")
        # Matching p1 session succeeds.
        self._cli("discovery-import", "--file", path, env={"FAKE_OPENCODE_MODEL": TEST_MODEL})
        self.assertEqual(self._cli("status")[1]["stage"], "PLANNING")

    def test_session_bind_and_violation_resolve_during_task_preserve_integrity(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        # Human binds a session while a task is in progress; task-result must remain valid.
        self._cli("session-bind", "--session-id", "ses_bind_during_task")
        self.complete_task()
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "COMPLETED")
        self._cli("validate")

    def test_unrelated_violation_resolution_during_task_preserves_integrity(self):
        self.prepare_wave()
        self._cli("task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        self.record_runtime(session="ses_unrelated_open", agent="other-agent",
                            model="opencode-go/deepseek-v4-pro#default")
        self.assertEqual(self._cli("status")[1]["model_consistency"]["mismatches"], 1)
        self.resolve_open_violation("MV-001")
        self.assertEqual(self._cli("status")[1]["model_consistency"]["mismatches"], 0)
        self.complete_task()
        self.assertEqual(self._cli("status")[1]["tasks"]["T-001"], "COMPLETED")
        self._cli("validate")

    def test_plugin_token_mode_and_drift(self):
        token_path = self.root / ".opencode" / "plugins" / ".runtime-token"
        original = token_path.read_text()
        os.chmod(token_path, 0o644)
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("permissions must be 0600", " ".join(payload["errors"]))
        os.chmod(token_path, 0o600)
        self._cli("validate")
        token_path.write_text("a" * 64 + "\n")
        os.chmod(token_path, 0o600)
        rc, payload = self._cli("validate", expect=1)
        self.assertIn("hash drifted", " ".join(payload["errors"]))
        token_path.write_text(original)
        os.chmod(token_path, 0o600)
        self._cli("validate")

    def test_accepted_project_migration_rejected(self):
        self.reach_final_review()
        self.add_review("final", "user_acceptance", "acceptance-reviewer", name="final.json")
        self._cli("project-accept", "--summary", "accepted for migration test")
        out = self._cli("approval-request", "--action", "model_migration",
                        "--new-model", "opencode-go/deepseek-v4-pro#default", "--details", "post acceptance")[1]
        self._cli("approval-grant", "--approval-id", out["approval_id"], "--granted-by", "human:tester")
        rc, payload = self._cli("model-migrate", "--model", "opencode-go/deepseek-v4-pro",
                                "--approval-id", out["approval_id"], "--reason", "not allowed", expect=2)
        self.assertIn("ACCEPTED", payload["error"])
        self.assertEqual(self._cli("show")[1]["project"]["model_lock"]["version"], 1)


if __name__ == "__main__":
    unittest.main()
