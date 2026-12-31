"""Static and OpenCode-loaded checks for agent definitions, commands, skills, and config."""
from __future__ import annotations

import fnmatch
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CATALOG = json.loads((REPO / "orchestration" / "agent-catalog.json").read_text(encoding="utf-8"))
CONFIG = json.loads((REPO / "orchestration" / "config.json").read_text(encoding="utf-8"))
V1_FIELDS = ("permission", "tools", "prompt", "maxSteps", "temperature", "top_p", "disable")


def effect_for(agent: dict, action: str, resource: str) -> str:
    """Evaluate ordered allow/deny/ask rules with OpenCode's 'last match wins' semantics."""
    effect = "allow"  # base policy allows unless a rule says otherwise
    for rule in agent.get("permissions", []):
        if not fnmatch.fnmatchcase(action, rule["action"]):
            continue
        pattern = rule["resource"]
        matched = fnmatch.fnmatchcase(resource, pattern)
        if not matched and pattern.endswith(" *"):
            matched = resource == pattern[:-2]  # OpenCode: "x *" also matches bare "x"
        if matched:
            effect = rule["effect"]
    return effect


@unittest.skipUnless(shutil.which("opencode"), "opencode binary is required for loaded-agent checks")
class LoadedAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        proc = subprocess.run(["opencode", "debug", "agents"], cwd=REPO, text=True, capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError(f"opencode debug agents failed: {proc.stderr}")
        cls.agents = {a["id"]: a for a in json.loads(proc.stdout)}

    def test_catalog_agents_exist_with_expected_modes_and_models(self):
        for aid, meta in CATALOG["agents"].items():
            self.assertIn(aid, self.agents, f"missing agent {aid}")
            agent = self.agents[aid]
            expected_mode = "primary" if aid == "autonomous-orchestrator" else "subagent"
            self.assertEqual(agent["mode"], expected_mode, aid)
            # No explicit model pin: every agent inherits the immutable project model lock.
            self.assertIsNone(agent.get("model"), aid)
            self.assertNotIn("model_role", meta, aid)

    def test_default_agent_is_orchestrator(self):
        cfg = json.loads((REPO / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["default_agent"], "autonomous-orchestrator")
        self.assertEqual(cfg["experimental"]["subagent_depth"], 2)
        # OpenCode enforces delegation depth; the orchestration config mirrors the same value.
        self.assertEqual(CONFIG["limits"]["max_delegation_depth"], cfg["experimental"]["subagent_depth"])

    def test_orchestrator_permissions(self):
        agent = self.agents["autonomous-orchestrator"]
        self.assertEqual(effect_for(agent, "edit", "src/app.py"), "deny")
        self.assertEqual(effect_for(agent, "edit", ".autonomous/projects/p/state.json"), "deny")
        self.assertEqual(effect_for(agent, "shell", "rm -rf /"), "deny")
        self.assertEqual(effect_for(agent, "shell", "git push origin main"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py status"), "allow")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py --project p validate"), "allow")
        self.assertEqual(effect_for(agent, "shell", "git status --short"), "deny")
        self.assertEqual(effect_for(agent, "shell", "git diff --no-index -- .env /dev/null"), "deny")
        self.assertEqual(effect_for(agent, "shell", "git diff --output=orchestration/orchctl.py a b"), "deny")
        self.assertEqual(effect_for(agent, "shell", "git show HEAD:.env"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py --root /tmp status"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py init --idea-file .env"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py init --config /etc/passwd"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 scripts/verify_project_state.py --project /etc"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 scripts/verify_project_state.py --write-report .opencode/agents/x.md"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 scripts/verify_project_state.py --profile strict"), "allow")
        self.assertEqual(effect_for(agent, "shell", "git worktree add /tmp/x"), "deny")
        self.assertEqual(effect_for(agent, "shell", "opencode session export ses_x"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py approval-grant --approval-id AP-001 --granted-by me"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py --project p approval-deny --approval-id AP-001 --reason x"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py model-migrate --model x/y --approval-id AP-001 --reason x"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py model-runtime-record --session-id s --agent a --kind primary --model x/y"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py model-violation-resolve --violation-id MV-001 --resolution x --evidence y"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py task-assign --task-id T-001 --agent backend-engineer --model x/y"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 orchestration/orchctl.py init --idea x --declared-model x/y"), "deny")
        self.assertEqual(effect_for(agent, "shell", "ORCHESTRATION_SESSION_MODEL=x/y python3 orchestration/orchctl.py init --idea x"), "deny")
        self.assertEqual(effect_for(agent, "shell", "OPENCODE_SESSION_ID=ses_x python3 orchestration/orchctl.py status"), "deny")
        self.assertEqual(effect_for(agent, "shell", "opencode run --agent build hi"), "deny")
        self.assertEqual(effect_for(agent, "shell", "opencode run --auto hi"), "deny")
        self.assertEqual(effect_for(agent, "shell", "python3 -c 'open(\"x\",\"w\")'"), "deny")
        self.assertEqual(effect_for(agent, "shell", "cat .env"), "deny")
        self.assertEqual(effect_for(agent, "subagent", "backend-engineer"), "allow")
        self.assertEqual(effect_for(agent, "subagent", "general"), "deny")
        self.assertEqual(effect_for(agent, "question", "*"), "deny")
        self.assertEqual(effect_for(agent, "execute", "*"), "deny")
        self.assertEqual(effect_for(agent, "read", ".env"), "deny")
        self.assertEqual(effect_for(agent, "read", ".env.local"), "deny")
        self.assertEqual(effect_for(agent, "read", ".env.example"), "allow")
        self.assertEqual(effect_for(agent, "read", "tests/.env.production"), "deny")
        self.assertEqual(effect_for(agent, "read", "config/private.key"), "deny")
        self.assertEqual(effect_for(agent, "external_directory", "*"), "deny")
        self.assertEqual(effect_for(agent, "skill", "autonomous-orchestration"), "allow")
        self.assertEqual(effect_for(agent, "skill", "random-unapproved"), "deny")

    def test_all_agents_have_explicit_deny_default(self):
        for aid in CATALOG["agents"]:
            perms = self.agents[aid]["permissions"]
            # base policy adds allow/ask; the agent's own rules start with deny-all
            own = perms[5:] if len(perms) >= 5 else perms
            self.assertTrue(any(r["action"] == "*" and r["resource"] == "*" and r["effect"] == "deny"
                                for r in own), f"{aid} lacks explicit deny-all rule")

    def test_planners_and_reviewers_cannot_read_secrets_or_escape(self):
        for aid, meta in CATALOG["agents"].items():
            if meta.get("dimension") is None and aid not in ("idea-discovery", "implementation-planner", "alternative-planner"):
                continue
            agent = self.agents[aid]
            self.assertEqual(effect_for(agent, "read", ".env"), "deny", aid)
            self.assertEqual(effect_for(agent, "read", ".env.local"), "deny", aid)
            self.assertEqual(effect_for(agent, "read", ".env.example"), "allow", aid)
            self.assertEqual(effect_for(agent, "read", "sub/secrets/.env.production"), "deny", aid)
            self.assertEqual(effect_for(agent, "external_directory", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "execute", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "skill", "autonomous-orchestration"), "allow", aid)
            self.assertEqual(effect_for(agent, "skill", "unknown-skill"), "deny", aid)

    def test_catalog_delegation_matches_permissions(self):
        for aid, meta in CATALOG["agents"].items():
            if "can_delegate" not in meta:
                continue
            agent = self.agents[aid]
            allowed = meta["can_delegate"]
            for child in allowed:
                self.assertEqual(effect_for(agent, "subagent", child), "allow", f"{aid} -> {child}")
            # Unknown/extra subagents must not be allowed.
            self.assertEqual(effect_for(agent, "subagent", "general"), "deny", aid)
            self.assertEqual(effect_for(agent, "subagent", "not-a-real-agent"), "deny", aid)

    def test_only_orchestrator_can_delegate_phase_reviewers(self):
        reviewer_ids = {aid for aid, meta in CATALOG["agents"].items() if meta.get("dimension") is not None}
        for aid, meta in CATALOG["agents"].items():
            if aid == "autonomous-orchestrator":
                for reviewer in reviewer_ids:
                    self.assertEqual(effect_for(self.agents[aid], "subagent", reviewer), "allow", reviewer)
                continue
            for reviewer in reviewer_ids:
                self.assertEqual(effect_for(self.agents[aid], "subagent", reviewer), "deny", f"{aid} -> {reviewer}")
                self.assertNotIn(reviewer, meta.get("can_delegate", []), f"{aid} catalog delegates reviewer {reviewer}")
        # Approved non-reviewer nested specialists remain available.
        self.assertEqual(effect_for(self.agents["backend-engineer"], "subagent", "test-engineer"), "allow")
        self.assertEqual(effect_for(self.agents["backend-engineer"], "subagent", "database-engineer"), "allow")
        self.assertEqual(effect_for(self.agents["frontend-engineer"], "subagent", "ux-ui-engineer"), "allow")

    def test_global_model_lock_policy_has_no_role_models(self):
        self.assertNotIn("models", CONFIG)
        self.assertNotIn("allowed_models", CONFIG)
        policy = CONFIG["model_policy"]
        self.assertEqual(policy["mode"], "project_lock")
        self.assertEqual(policy["runtime_enforcement"], "local_plugin")
        self.assertIs(policy["any_fallback"], False)
        self.assertIn("model_migration", CONFIG["autonomy"]["human_approval_required"])
        for aid, meta in CATALOG["agents"].items():
            for key in ("model_role", "model", "models", "model_overrides", "fallback_model"):
                self.assertNotIn(key, meta, aid)
        for path in sorted((REPO / ".opencode" / "agents").glob("*.md")):
            frontmatter = path.read_text(encoding="utf-8").split("---", 2)[1]
            self.assertNotRegex(frontmatter, r"(?m)^\s*model\s*:", path.name)
        plugin = (REPO / ".opencode" / "plugins" / "model-lock.ts").read_text(encoding="utf-8")
        self.assertIn("MODEL_LOCK_PLUGIN_V1", plugin)
        self.assertIn("experimental.model.resolve", plugin)
        self.assertIn("MODEL_LOCK_VIOLATION", plugin)
        for forbidden in ("npm:", "axios", "node-fetch"):
            self.assertNotIn(forbidden, plugin)

    def test_reviewers_are_restricted(self):
        for aid, meta in CATALOG["agents"].items():
            if meta.get("dimension") is None:
                continue
            agent = self.agents[aid]
            if aid == "testing-reviewer":
                self.assertEqual(effect_for(agent, "shell", "python3 -m unittest -v"), "allow", aid)
                self.assertEqual(effect_for(agent, "shell", "cat .env"), "deny", aid)
                self.assertEqual(effect_for(agent, "shell", "git diff"), "deny", aid)
                self.assertEqual(effect_for(agent, "shell", "rm -rf /"), "deny", aid)
            else:
                self.assertEqual(effect_for(agent, "shell", "git diff"), "deny", aid)
                self.assertEqual(effect_for(agent, "shell", "python3 -m unittest -v"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", "src/app.py"), "deny", aid)
            self.assertEqual(effect_for(agent, "subagent", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "execute", "*"), "deny", aid)
            if aid.startswith("plan-"):
                folder = "planning"
            elif aid == "acceptance-reviewer":
                folder = "final"
            else:
                folder = "execution"
            prefix = {
                "plan-architecture-reviewer": "architecture-review", "plan-feasibility-reviewer": "feasibility-review",
                "plan-security-reviewer": "security-review", "plan-performance-reviewer": "performance-review",
                "plan-maintainability-reviewer": "maintainability-review", "plan-testing-reviewer": "testing-review",
                "plan-execution-reviewer": "execution-parallelism-review", "plan-ux-reviewer": "ux-ui-review",
                "code-reviewer": "code-review", "testing-reviewer": "testing-review", "security-reviewer": "security-review",
                "performance-reviewer": "performance-review", "ux-reviewer": "ux-ui-review",
                "acceptance-reviewer": "user-acceptance-review",
            }[aid]
            self.assertEqual(effect_for(agent, "edit", f".autonomous/projects/p/REVIEWS/{folder}/{prefix}.json"), "allow", aid)
            self.assertEqual(effect_for(agent, "edit", f".autonomous/projects/p/REVIEWS/{folder}/{prefix}-v3.json"), "allow", aid)
            self.assertEqual(effect_for(agent, "edit", f".autonomous/projects/p/REVIEWS/{folder}/other-reviewer-review.json"), "deny", aid)
            other_folder = "execution" if folder != "execution" else "planning"
            self.assertEqual(effect_for(agent, "edit", f".autonomous/projects/p/REVIEWS/{other_folder}/{prefix}.json"), "deny", aid)
            self.assertEqual(effect_for(agent, "grep", ".env"), "deny", aid)
            self.assertEqual(effect_for(agent, "glob", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", ".autonomous/projects/p/state.json"), "deny", aid)

    def test_execution_engineers_are_scoped(self):
        for aid in ("backend-engineer", "frontend-engineer", "database-engineer", "test-engineer", "security-engineer"):
            agent = self.agents[aid]
            self.assertEqual(effect_for(agent, "edit", "src/module.py"), "allow", aid)
            self.assertEqual(effect_for(agent, "edit", ".autonomous/projects/p/state.json"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", ".autonomous/projects/p/PLANNING/plan-v1.json"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", f".autonomous/projects/p/RESULTS/T-001-attempt-1-{aid}.json"), "allow", aid)
            self.assertEqual(effect_for(agent, "edit", ".autonomous/projects/p/RESULTS/T-001-attempt-1-other-agent.json"), "deny", aid)
            self.assertEqual(effect_for(agent, "grep", ".env"), "deny", aid)
            self.assertEqual(effect_for(agent, "glob", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", ".opencode/agents/evil.md"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", "docs/plans/plan.md"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", "opencode.json"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", "orchestration/config.json"), "deny", aid)
            for cred in ("id_rsa", "config/server.p12", "certs/a.pfx"):
                self.assertEqual(effect_for(agent, "edit", cred), "deny", f"{aid} edit {cred}")
            for git_cmd in ("git diff --no-index -- .env /dev/null", "git diff --output=orchestration/orchctl.py a b",
                            "git show HEAD:.env", "git status --short"):
                self.assertEqual(effect_for(agent, "shell", git_cmd), "deny", f"{aid}: {git_cmd}")
            self.assertEqual(effect_for(agent, "shell", "git push origin main"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "git commit -m x"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "rm -rf build"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "cat .env"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "python3 -c 'import os; os.remove(\"x\")'"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "cp evil.py orchestration/orchctl.py"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "python3 -m unittest discover -s tests"), "allow", aid)
            self.assertEqual(effect_for(agent, "question", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "execute", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "read", ".env.local"), "deny", aid)
            self.assertEqual(effect_for(agent, "read", "tests/.env.production"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", ".env.local"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", ".env.example"), "allow", aid)
            self.assertEqual(effect_for(agent, "external_directory", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "skill", "autonomous-orchestration"), "allow", aid)
            self.assertEqual(effect_for(agent, "skill", "unknown-skill"), "deny", aid)

    def test_planners_cannot_write_production(self):
        expected_own = {
            "idea-discovery": ".autonomous/projects/p/PLANNING/discovery.json",
            "implementation-planner": ".autonomous/projects/p/PLANNING/plan-v2.json",
            "alternative-planner": ".autonomous/projects/p/PLANNING/alternative-proposal-1.json",
        }
        for aid in ("idea-discovery", "implementation-planner", "alternative-planner"):
            agent = self.agents[aid]
            self.assertEqual(effect_for(agent, "edit", "src/app.py"), "deny", aid)
            self.assertEqual(effect_for(agent, "edit", expected_own[aid]), "allow", aid)
            for other in set(expected_own.values()) - {expected_own[aid]}:
                self.assertEqual(effect_for(agent, "edit", other), "deny", f"{aid} -> {other}")
            self.assertEqual(effect_for(agent, "shell", "python3 -m unittest"), "deny", aid)
            self.assertEqual(effect_for(agent, "question", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "grep", ".env"), "deny", aid)
            self.assertEqual(effect_for(agent, "glob", "*"), "deny", aid)

    def test_all_agents_deny_routine_question_tool(self):
        for aid in CATALOG["agents"]:
            agent = self.agents[aid]
            self.assertEqual(effect_for(agent, "question", "*"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "ORCHESTRATION_SESSION_MODEL=x/y python3 orchestration/orchctl.py init --idea x"), "deny", aid)
            self.assertEqual(effect_for(agent, "shell", "OPENCODE_SESSION_ID=ses_x python3 orchestration/orchctl.py status"), "deny", aid)
            self.assertEqual(effect_for(agent, "grep", ".env"), "deny", aid)
            self.assertEqual(effect_for(agent, "glob", "*"), "deny", aid)
            for secret in ("id_rsa", "config/id_rsa", "keys/id_rsa_ed25519", "/repo/config/id_rsa",
                           ".env", "config/.env.production", "certs/server.p12", "certs/a.pfx",
                           "id_ed25519", ".netrc", ".npmrc", "config/secrets.yaml",
                           "credentials.json", ".aws/credentials", "certs/a.p8", "store.jks",
                           ".opencode/plugins/.runtime-token"):
                self.assertEqual(effect_for(agent, "read", secret), "deny", f"{aid} read {secret}")
                self.assertEqual(effect_for(agent, "edit", secret), "deny", f"{aid} edit {secret}")
            self.assertEqual(effect_for(agent, "read", ".env.example"), "allow", aid)
            self.assertEqual(effect_for(agent, "read", "src/app.py"), "allow", aid)


class DefinitionFileTests(unittest.TestCase):
    def test_all_agent_files_use_v2_fields_only(self):
        for path in sorted((REPO / ".opencode" / "agents").glob("*.md")):
            text = path.read_text(encoding="utf-8")
            self.assertTrue(text.startswith("---\n"), path)
            fm = text.split("---", 2)[1]
            for field in V1_FIELDS:
                self.assertIsNone(re.search(rf"(?m)^{re.escape(field)}:", fm), f"{path.name} uses V1 field {field}")
            self.assertRegex(fm, r"(?m)^description:", path.name)
            self.assertRegex(fm, r"(?m)^mode:", path.name)
            self.assertNotRegex(fm, r"(?m)^\s*model\s*:", path.name)
            self.assertRegex(fm, r"(?m)^permissions:", path.name)

    def test_commands_and_skill_exist(self):
        command = (REPO / ".opencode" / "commands" / "autonomous.md").read_text(encoding="utf-8")
        self.assertIn("agent: autonomous-orchestrator", command)
        self.assertIn("$ARGUMENTS", command)
        for ref in ("SKILL.md", "references/cli.md", "references/schemas.md",
                    "references/lifecycle.md", "references/security.md"):
            path = REPO / ".opencode" / "skills" / "autonomous-orchestration" / ref
            self.assertTrue(path.exists(), f"missing skill resource {ref}")
            self.assertGreater(len(path.read_text(encoding="utf-8")), 200)

    def test_project_local_definitions_have_no_hardcoded_repository_path(self):
        for path in sorted((REPO / ".opencode").rglob("*.md")):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("/home/dominik/orchestor", text, str(path))

    def test_config_contract(self):
        for key in ("max_delegation_depth", "max_concurrent_writers", "max_task_attempts",
                    "max_plan_rounds", "max_recovery_attempts", "max_final_review_rounds"):
            self.assertIn(key, CONFIG["limits"])
        self.assertEqual(CONFIG["limits"]["max_delegation_depth"], 2)
        self.assertEqual(len(CONFIG["quality"]["plan_required_review_dimensions"]), 8)
        for action in ("production_deploy", "destructive_database_operation", "git_push", "change_access_controls"):
            self.assertIn(action, CONFIG["autonomy"]["human_approval_required"])


if __name__ == "__main__":
    unittest.main()
