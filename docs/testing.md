# Testing and Verification

## Strategy

Three layers:

1. **Deterministic state-engine tests** (`orchestration/tests/test_orchctl.py`, 73 cases incl. 28 `ModelLockTests`):
   subprocess-level integration tests of guarded transitions, baseline integrity, limits and negative
   cases in isolated temporary roots.
2. **Definition and permission tests** (`orchestration/tests/test_agent_definitions.py`, 16 cases):
   catalog/agent consistency, V2 frontmatter, no model pins, depth mirror, explicit deny-all and
   last-match-wins permission semantics using `opencode debug agents`.
3. **Scripted lifecycle smoke test** (`orchestration/tests/smoke_lifecycle.py`): traverses
   DISCOVERY → ACCEPTED with review/result artifacts in a temporary root, then runs `validate`.
4. **Real OpenCode runtime model-lock check** (`orchestration/tests/runtime_model_lock_check.py`, not a skipping unittest): real isolated sessions prove matching primary/child observation, primary mismatch block, wrong-model-pinned child block, violation recording, and non-default server cwd root resolution (`audit/verification/model-lock-runtime-check.json`).
5. **Real OpenCode runtime checks** (evidence in `audit/verification/opencode-validation.md`):
   orchestrator loads the skill and executes allowed/denied shell commands; a real `idea-discovery`
   child writes discovery JSON accepted by `discovery-import`; and a real compact end-to-end
   lifecycle run in an isolated repository reached `ACCEPTED` (plan v3, 3 planning rounds/28 reviews,
   2 plan rejections, one implementation task with 29 unit tests independently re-run, wave and final
   acceptance PASS; artifacts under `audit/verification/e2e-artifacts/`).
6. **Independent reviews**: architecture re-review (`audit/06`), Phase C model-lock design reviews (`audit/12`), Phase F model-lock reviews PASS (`audit/16`–`audit/18`), and final acceptance (`audit/09`).

## Commands

```bash
python3 -m unittest discover -s orchestration/tests -v
python3 orchestration/tests/smoke_lifecycle.py
python3 orchestration/tests/runtime_model_lock_check.py
python3 -m py_compile orchestration/orchctl.py
opencode debug agents >/dev/null
opencode debug config >/dev/null
python3 scripts/verify_project_state.py --profile strict \
  --json --write-report audit/verification/latest-verification.json
python3 scripts/check_governance_consistency.py
```

No pytest/ruff/mypy are installed; the suite intentionally uses the Python standard library. Shell
scripts are limited to documented commands.

## Coverage map

The suite contains **97 tests** (76 state-engine/unit cases incl. 31 model-lock cases, 16 definition/permission cases, 5 pure-helper/redaction cases) and passed on
2026-12-30 (`Ran 97 tests in 228.951s`, `OK`).

| Requirement area | Tests |
| --- | --- |
| Idea persistence, state/views | `LifecycleTests.test_init_persists_idea_and_views` |
| Discovery schema/IDs/import | `test_discovery_validation_and_import`, `test_discovery_rejects_duplicate_ids` |
| Plan schema/cycle/gates/profile | `test_plan_validation_rejects_cycle_and_bad_gates` |
| Plan versioning/archive | `test_plan_import_preserves_previous_version_on_replan` |
| Planning reviews, independence, findings | `test_plan_approval_requires_all_dimensions_and_no_open_blocking`, `test_plan_approval_blocks_open_finding_even_after_pass`, `test_review_independence_and_verdict_consistency` |
| Feasibility recovery/limits | `test_feasibility_recovery_flow_and_limit` |
| Dependencies, ownership, concurrency | `test_dependency_not_ready`, `test_ownership_conflict_and_concurrency_limit`, `test_shared_tree_writers_serialized_atomically` |
| Result validation, unowned files, tests | `test_task_result_rejects_unowned_failure_and_missing_deliverable`, `test_path_traversal_rejected` |
| Failure/retry bounds | `test_task_failure_retry_and_limit` |
| Wave gates, review generation | `test_wave_gate_requires_reviews_and_no_blocking_findings`, `test_replan_after_blocking_review_finding_preserves_completed_task` |
| Final acceptance/remediation | `test_final_acceptance_and_remediation_round`, `test_acceptance_requires_no_open_blockers_and_clean_validation` |
| Blockers, approvals, ADRs, failures | `test_block_approval_and_decision_records` |
| Metrics/insights | `test_metrics_and_insights` |
| Workspace baseline integrity, task-abort crash recovery | `test_workspace_integrity_detects_unowned_and_undeclared_changes`, `test_task_abort_recovers_crashed_in_progress_task` |
| Reviewer identity/dimension/premature/duplicate, independent defense | `test_review_identity_premature_duplicate`, `test_independence_check_defense_in_depth` |
| Limits, override/worktree, protected paths, coverage, render, block-at-DISCOVERY | `HardeningTests`, `LimitTests` |
| Global model lock: init session API, immutability/tamper, all 29 agents, frontmatter/role-config rejection, delegation/task/runtime mismatch blocks, config vs runtime classification, no fallback, recovery/resume, structured migration, status/validate/recover, plugin hash | `ModelLockTests` |
| Agent catalog, V2 fields, deny-all/env/external/execute/skill/approval/run permissions | `orchestration/tests/test_agent_definitions.py` |
| End-to-end scripted lifecycle | `orchestration/tests/smoke_lifecycle.py` |

## Dashboard tests (Phase 2 + Phase 3, read-only local UI/API)

The dashboard has its own Python stdlib backend/integration suite plus environment-neutral frontend
cases. It never requires a live OpenCode session, external network, npm/pip installs or real
`.autonomous` state (temporary roots/fixtures only). Run from the repository root.

### Backend (Python unittest, no bytecode)

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B -m unittest discover -s dashboard/tests -t . -v
```

Read-only environment probe (Python/Node/browser/accessibility-tool availability; no installs/network/
writes): `PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/preflight.py --json`.

- **Restricted-shell fallback:** if a shell rejects the `PYTHONDONTWRITEBYTECODE=1 python3 -B` prefixed
  form, record the rejection exactly and never claim the prefixed command ran. Run the plain allowed
  `python3 -m unittest discover -s dashboard/tests -t . -v` only after confirming no `__pycache__`,
  `.pyc` or `.pyo` bytecode remains under `dashboard/`/`dashboard/tests/` (the test modules set
  `sys.dont_write_bytecode = True` and perform process-scoped cleanup); re-verify bytecode absence after
  the run and clean up any owned artifacts. The same fallback rule applies to every Python command below.
- A read-only AST syntax check (replacing compileall/py_compile writes) is documented in
  `docs/dashboard.md` §11.2. No dashboard run may write repository/state/evidence files or leave bytecode.

### Frontend (Node >= 20 wrappers, or restricted browser harness fallback)

Check Node availability first (`node --version` major >= 20, or the read-only preflight command above).
When Node.js >= 20 is available, run the built-in test runner wrappers and layout harness:

```bash
node --test dashboard/tests/frontend/node/*.test.mjs
node dashboard/tests/frontend/run_node_tests.mjs
node dashboard/tests/frontend/measure_layout.mjs --json
```

When Node.js is absent or older than 20, install nothing; use the zero-dependency restricted browser
harness server (loopback-only, allowlisted test assets only; it never serves the repository root):

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py
# optional loopback options:
PYTHONDONTWRITEBYTECODE=1 python3 -B dashboard/tests/frontend/run_browser_harness.py --host 127.0.0.1 --port 0
```

Open the printed loopback URL (`browser_harness.html`) in a modern browser; it loads `testkit.mjs` and
the shared cases and displays explicit PASS/FAIL totals. `a11y_harness.html`, `perf_harness.html` and
`browser_harness.html` are served under `/frontend/`. The harness is a reduced-automation fallback:
record its PASS/FAIL counts as evidence and note the limitation rather than claiming Node wrapper coverage.

### Performance and accessibility evidence

Executed dashboard evidence and exact counts/timings live under `dashboard/evidence/` (linked rather than
duplicated here so this file keeps its existing orchestration-suite wording and numeric-count
compatibility):

- [`dashboard/evidence/performance.md`](../dashboard/evidence/performance.md) — Phase 2 + Phase 3
  measured budgets, methodology, environment, commands and honest miss policy.
- [`dashboard/evidence/phase2-performance.md`](../dashboard/evidence/phase2-performance.md) — Phase 2
  performance evidence.
- [`dashboard/evidence/accessibility.md`](../dashboard/evidence/accessibility.md) — full Phase 2 +
  Phase 3 accessibility/WCAG 2.2 AA-oriented evidence, keyboard/reflow checks, tooling limits and
  residual Low advisories.
- [`dashboard/evidence/phase2-accessibility.md`](../dashboard/evidence/phase2-accessibility.md) — Phase 2
  accessibility evidence.
- [`dashboard/evidence/phase2-acceptance.md`](../dashboard/evidence/phase2-acceptance.md),
  [`dashboard/evidence/phase3-acceptance.md`](../dashboard/evidence/phase3-acceptance.md) and
  [`dashboard/evidence/w4-remediation-verification.md`](../dashboard/evidence/w4-remediation-verification.md)
  — acceptance aggregates and fresh verification outputs.

No dashboard test count is written in this file: `scripts/check_governance_consistency.py` treats any
`<number> tests` phrase in `docs/testing.md` as the orchestration suite count, so numeric dashboard counts
are recorded only in `dashboard/evidence/*.md`. Existing orchestration-suite wording and commands above
are preserved unchanged.

## Evidence and limitations

- Executed command outputs are recorded in `audit/verification/` and `logs/2026-12-29.md`; rerun
  commands above for fresh evidence.
- The tests prove the **state engine guards and scripted workflow**. They do not prove that an LLM
  will reliably follow every prompt instruction in arbitrary repositories; the real model-driven
  E2E is a compact single-task/temporary-repository run, executed on an isolated copy created before
  the final hardening pass, and needed several resumptions (provider limit/timeouts) that validated
  persistent recovery. Multi-wave/large-application model runs remain unbenchmarked.
- `opencode debug agents` proves definitions load and permissions resolve; it does not execute every
  agent's tool behavior.
- Worktree integration is documented but not exercised by automated tests (it requires a committed
  Git baseline and is not the default isolation mode).
- No external penetration test or benchmark suite is included.
