#!/usr/bin/env python3
"""End-to-end lifecycle smoke test in an isolated temporary root.

Simulates the orchestrator + agents' persisted artifacts through the deterministic CLI:
init -> discovery -> plan -> 8 reviews -> approval -> wave -> task -> result -> 3 reviews ->
wave acceptance -> final review -> acceptance -> validate. No model calls, no repo changes.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SMOKE_MODEL = "opencode-go/deepseek-v4.1-flash#default"
FAKE_OPENCODE = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
model = os.environ.get("FAKE_OPENCODE_MODEL", "opencode-go/deepseek-v4.1-flash#default")
base = model.split("#", 1)[0]
if args[:1] == ["--version"]:
    print("2.7.0"); raise SystemExit(0)
if args[:1] == ["models"]:
    print("opencode-go/deepseek-v4.1-flash\\nopencode-go/deepseek-v4-pro"); raise SystemExit(0)
if len(args) >= 3 and args[0] == "api" and args[1] == "GET" and args[2].startswith("/api/session/"):
    sid = args[2].rsplit("/", 1)[-1]
    provider, _, rest = base.partition("/")
    mid, _, variant = rest.partition("#")
    print(json.dumps({"data": {"id": sid, "model": {"providerID": provider, "id": mid, "variant": variant or "default"}}}))
    raise SystemExit(0)
raise SystemExit(1)
'''


def run(root: Path, *args: str, ok: bool = True) -> dict:
    env = dict(os.environ)
    env.pop("ORCHESTRATION_SESSION_MODEL", None)
    env["OPENCODE_SESSION_ID"] = "ses_smoke_0001"
    env["FAKE_OPENCODE_MODEL"] = SMOKE_MODEL
    env["PATH"] = str(root / "bin") + os.pathsep + env.get("PATH", "")
    proc = subprocess.run(
        [sys.executable, str(root / "orchestration" / "orchctl.py"), "--project", "smoke", *args],
        cwd=root, text=True, capture_output=True, env=env,
    )
    if ok and proc.returncode != 0:
        raise SystemExit(f"command failed ({proc.returncode}): {' '.join(args)}\n{proc.stdout}\n{proc.stderr}")
    return json.loads(proc.stdout) if proc.stdout.strip() else {}


def write(path: Path, data) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=2), encoding="utf-8")
    return path.as_posix()


def main() -> int:
    with tempfile.TemporaryDirectory(dir="/tmp/opencode", prefix="orch-smoke-") as tmp:
        root = Path(tmp)
        (root / "orchestration").mkdir(parents=True)
        for name in ("orchctl.py", "config.json", "agent-catalog.json"):
            shutil.copy2(REPO / "orchestration" / name, root / "orchestration" / name)
        shutil.copytree(REPO / ".opencode" / "agents", root / ".opencode" / "agents")
        shutil.copytree(REPO / ".opencode" / "plugins", root / ".opencode" / "plugins")
        shutil.copy2(REPO / "opencode.json", root / "opencode.json")
        (root / "bin").mkdir(parents=True)
        fake = root / "bin" / "opencode"
        fake.write_text(FAKE_OPENCODE, encoding="utf-8")
        fake.chmod(0o755)
        pdir = root / ".autonomous" / "projects" / "smoke"

        init_out = run(root, "init", "--idea", "Build a tiny notes CLI", "--project-id", "smoke")
        assert init_out.get("model_lock") == SMOKE_MODEL, init_out

        discovery = {
            "original_idea": "Build a tiny notes CLI",
            "interpreted_objective": "Local notes CLI with durable create/list/delete",
            "functional_requirements": [
                {"id": "FR-001", "description": "Manage notes", "priority": "must",
                 "acceptance_criteria": ["create/list/delete work"]}],
            "non_functional_requirements": [
                {"id": "NFR-001", "category": "reliability", "description": "Notes survive restart",
                 "acceptance_criteria": ["restart preserves notes"]}],
            "user_stories": [
                {"id": "US-001", "role": "user", "goal": "store a note", "benefit": "remember things",
                 "acceptance_criteria": ["note listed"]}],
            "assumptions": ["Single local user"], "open_questions": [], "resolved_questions": ["JSON storage"],
            "constraints": ["Python stdlib only"], "risks": ["Corrupt JSON file"],
            "success_criteria": ["All tests pass, no data loss"], "out_of_scope": ["Cloud sync"],
            "discovery_areas": {area: f"Covered for smoke test: {area}" for area in [
                "functional_requirements", "non_functional_requirements", "intended_users",
                "user_journeys", "business_objectives", "expected_behavior", "edge_cases",
                "error_handling", "security_requirements", "performance_expectations", "scalability",
                "integration_requirements", "data_requirements", "infrastructure_requirements",
                "operational_requirements", "ux_ui_expectations", "accessibility", "maintainability",
                "testing_requirements", "deployment_lifecycle"]},
        }
        run(root, "discovery-import", "--file", write(pdir / "PLANNING" / "discovery.json", discovery))

        plan = {
            "planner": "implementation-planner", "summary": "Small notes CLI with JSON storage.",
            "architecture": {
                "overview": "Python CLI + JSON store.",
                "components": [{"name": "notes", "responsibility": "storage and CLI"}],
                "interfaces": ["notes.py"], "data_flows": ["CLI -> notes.json"], "integration_points": [],
                "dependency_changes": [], "decisions": [{"title": "Storage", "decision": "JSON file",
                                                           "rationale": "simple", "alternatives": ["SQLite"]}],
                "alternatives_considered": ["SQLite"],
            },
            "tasks": [{
                "id": "T-001", "wave": "W1", "title": "Implement notes CLI", "objective": "CRUD storage",
                "description": "Implement and test notes.py.", "expected_output": "notes.py, tests",
                "inputs": ["REQUIREMENTS.md"], "depends_on": [], "owned_paths": ["notes.py", "tests/**"],
                "agent_profile": "backend-engineer", "complexity": "low", "risk": "low",
                "covers": ["FR-001", "NFR-001", "US-001"],
                "acceptance_criteria": ["create/list/delete with tests"], "testing_required": True,
                "review_required": True,
            }],
            "waves": [{
                "id": "W1", "objective": "Deliver notes CLI", "tasks": ["T-001"], "depends_on": [],
                "expected_outputs": ["notes.py", "passing tests"], "integration_requirements": ["unit tests"],
                "review_gates": ["code", "testing", "security"],
                "completion_criteria": ["all tasks completed", "reviews PASS"],
            }],
            "quality_strategy": {"unit_tests": "python3 -m unittest discover -s tests -v",
                                 "integration_tests": "CLI smoke", "e2e_tests": "N/A",
                                 "regression_tests": "rerun unit tests", "static_analysis": "py_compile",
                                 "security": "security review", "performance": "N/A", "ux_ui": "CLI errors",
                                 "documentation": "README", "verification_commands": ["python3 -m unittest"]},
            "risks": [{"id": "R-001", "category": "technical", "description": "file corruption",
                       "probability": "low", "impact": "high", "mitigation": "atomic replace"}],
        }
        run(root, "plan-import", "--file", write(pdir / "PLANNING" / "plan-v1.json", plan))

        def review(phase: str, dimension: str, reviewer: str, wave: str | None = None, name: str | None = None):
            data = {"reviewer": reviewer, "dimension": dimension, "verdict": "PASS",
                    "summary": f"{dimension} evidence checked", "findings": []}
            rel = f"REVIEWS/{phase}/{name or dimension + '-review.json'}"
            review_session = f"ses_smoke_{phase}_{dimension}_{reviewer}".replace("-", "_")
            args = ["review-add", "--phase", phase, "--file", write(pdir / rel, data),
                    "--session-id", review_session]
            if wave:
                args += ["--wave", wave]
            run(root, *args)

        plan_dims = [("architecture", "plan-architecture-reviewer"), ("feasibility", "plan-feasibility-reviewer"),
                     ("security", "plan-security-reviewer"), ("performance", "plan-performance-reviewer"),
                     ("maintainability", "plan-maintainability-reviewer"), ("testing", "plan-testing-reviewer"),
                     ("execution-parallelism", "plan-execution-reviewer"), ("ux-ui", "plan-ux-reviewer")]
        for dim, reviewer in plan_dims:
            review("planning", dim, reviewer, name=f"{dim}-review.json")
        run(root, "plan-approve", "--version", "1")

        run(root, "wave-start", "W1")
        out = run(root, "task-assign", "--task-id", "T-001", "--agent", "backend-engineer")
        write(root / "notes.py", "# smoke implementation\n")
        write(root / "tests" / "test_notes.py", "# smoke test\n")
        result = {
            "agent": "backend-engineer", "status": "completed", "summary": "Implemented and tested notes CLI",
            "deliverables": ["notes.py", "tests/test_notes.py"],
            "files_changed": ["notes.py", "tests/test_notes.py"],
            "tests": [{"command": "python3 -m unittest", "exit_code": 0, "summary": "2 passed", "output": "2 passed"}],
            "findings": [], "risks": [], "assumptions": [], "dependencies": [],
            "recommended_next_actions": ["Run independent reviews"],
        }
        run(root, "task-result", "--task-id", "T-001", "--file",
            write(pdir / "RESULTS" / "T-001-attempt-1-backend-engineer.json", result))
        for dim, reviewer in (("code", "code-reviewer"), ("testing", "testing-reviewer"),
                              ("security", "security-reviewer")):
            review("execution", dim, reviewer, wave="W1", name=f"{dim}-review.json")
        run(root, "wave-accept", "W1")
        run(root, "final-review-start")
        review("final", "user_acceptance", "acceptance-reviewer", name="user-acceptance-review.json")
        run(root, "project-accept", "--summary", "All requirements verified with evidence; see FINAL_ACCEPTANCE.md.")
        validation = run(root, "validate")
        status = run(root, "status")
        assert status["stage"] == "ACCEPTED", status
        assert validation["ok"] is True, validation
        assert status["model_lock"]["model_id"] == SMOKE_MODEL, status
        assert status["model_consistency"]["overall"] == "CONFIGURATION_VERIFIED", status
        assert status["model_consistency"]["runtime_coverage"] == "UNAVAILABLE", status
        print(json.dumps({
            "ok": True, "stage": status["stage"], "plan_version": status["plan_version"],
            "waves": status["waves"], "tasks": status["tasks"], "assigned_model": out.get("model"),
            "model_lock": status["model_lock"]["model_id"],
            "model_consistency": status["model_consistency"]["overall"],
            "validation": validation["counts"],
        }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
