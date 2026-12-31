# OpenCode V2 Runtime Validation

Date: 2026-12-29
OpenCode: `opencode v2.7.0`
Status: VERIFIED for the observed runs below

## 1. Configuration and agent loading

```bash
opencode debug config >/dev/null        # exit 0
opencode debug agents                    # exit 0
```

Parsed result: 50 agents loaded total; 29 catalog agents present, 0 missing:
`autonomous-orchestrator` (primary) + 28 subagents (`idea-discovery`, `implementation-planner`,
`alternative-planner`, 8 plan reviewers, 11 execution engineers, code/testing/security/performance/ux
execution reviewers, `acceptance-reviewer`). Each catalog agent has expected mode and **no explicit model pin** (`model=null`); all inherit the
active session/project model lock. Asserted by `orchestration/tests/test_agent_definitions.py`.

## 2. Real orchestrator run (skill loading + permission boundary)

Command (timeout 120s, exit 0):

```bash
opencode run --agent autonomous-orchestrator --model opencode-go/deepseek-v4.1-flash \
  "Load the skill autonomous-orchestration. Then run python3 orchestration/orchctl.py --project opencode-smoke validate ..."
```

Observed (full output in `audit/verification/opencode-orchestrator-run.txt`):

- The orchestrator loaded the skill `Autonomous Orchestration`.
- A compound command using `; echo "EXIT:$?"` was **denied** by permissions (`Permission denied: shell`),
  demonstrating shell allowlist enforcement.
- The allowed command
  `python3 orchestration/orchctl.py --project opencode-smoke validate && python3 orchestration/orchctl.py --project opencode-smoke status`
  succeeded and returned `stage=DISCOVERY`, `errors=[]`, next action to delegate `idea-discovery`.

## 3. Real nested subagent run (delegation + scoped write)

Command (timeout 280s, exit 0) asked the orchestrator to delegate discovery for a temporary project
`opencode-smoke`; full output in `audit/verification/opencode-subagent-run.txt`.

Observed:

- Orchestrator invoked `idea-discovery` (child session `ses_<redacted>`).
- Child created `.autonomous/projects/opencode-smoke/PLANNING/discovery.json` (226 lines, 13,679 bytes)
  with no shell access and no state mutation.
- Orchestrator read the file to verify and reported child session ID, deliverable path, and stage.
- `python3 orchestration/orchctl.py --project opencode-smoke discovery-import --file ...` exited 0:
  `stage=PLANNING`, functional=5, non_functional=6, user_stories=4, assumptions=6, open_questions=3.
- Copy of generated artifact: `audit/verification/opencode-smoke-discovery.json`.

The temporary project directory and active-project pointer were removed after evidence copying;
`orchctl list` now returns `{"projects": []}`.

## 4. Limits of this validation

- This does not prove every agent works on arbitrary repositories or that all permission edge cases
  are enforced by OpenCode's shell scanner; the scanner denied one compound command and allowed
  another whose subcommands were both allowlisted.
- No real full multi-wave delivery was run with model-driven implementers/reviewers; state-engine
  scripted lifecycle and unit tests cover those gates.
- No Code Mode/MCP path is used by custom agents (all denied); the repository-local model-lock plugin
is active and enforced (see `audit/14_model_lock_verification.md`).

## 5. Hardening after the first final review

The permissions and CLI described in sections 2-3 were further hardened: the orchestrator shell now
explicitly denies `--root`, `--idea-file`, `--config`, verifier `--project`/`--write-report`,
`git worktree`, session export, approval grant/deny and `opencode run`; `orchctl --root` and root
environment override were removed; init file inputs are confined to non-secret repository paths;
verifier report writes are restricted to `audit/verification/*.json`; only the orchestrator can
delegate phase reviewers. These effective rules are asserted by `test_agent_definitions.py` and
exercised by CLI boundary tests. A real compact E2E run in an isolated repository is recorded
separately (`opencode-e2e-run.txt` / `opencode-e2e-summary.json`).
