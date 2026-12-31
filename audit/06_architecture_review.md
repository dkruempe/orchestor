# 06 — Independent Architecture Review and Remediation

Date: 2026-12-29
Reviewer: independent `general` subagent (session `ses_<redacted>`), read-only
Scope: `audit/00`–`05`, `orchestration/config.json`, `agent-catalog.json`, `orchctl.py`, OpenCode V2 docs

## 1. Initial review result

Verdict: **FAIL** (1 Blocker, 7 High, 8 Mid findings). Repository was an early implementation state
(missing governance/README docs were also flagged).

## 2. Findings and remediation

| # | Severity | Finding | Resolution | Evidence |
| --- | --- | --- | --- | --- |
| 1 | Blocker | Task/wave IDs not validated; planner could path-traverse TASKS/ writes | Strict `ID_RE` validation for task/wave IDs; tests for traversal/invalid IDs | orchctl.validate_identifier; HardeningTests.test_plan_rejects_traversal_and_invalid_ids |
| 2 | High | Orchestrator could run `orchctl approval-grant` through broad shell allow | Ordered shell rules explicitly deny `*approval-grant*`/`*approval-deny*`; human-only CLI path documented/tested | autonomous-orchestrator.md; test_orchestrator_permissions |
| 3 | High | `opencode run *` allowed arbitrary agents/`--auto` bypassing subagent allowlist/depth | Removed `opencode run` permission; catalog-only native subagent delegation; worktree automation disabled | autonomous-orchestrator.md; permission tests; ADR-0002 |
| 4 | High | Implementer shell/edit bypass and protected paths writable | Explicit deny-all + implementer edit denies (`.opencode/**`, `orchestration/**`, `scripts/**`, `.git/**`, `opencode.json`, env/secrets; RESULTS exception); implementer shell allowlist of canonical test/build commands; protected owned-path rejection; baseline protected-change detection | ADR-0003; permission tests; test_protected_owned_paths_rejected |
| 5 | High | task-result trusted declared files/tests; no actual change comparison | Workspace hash baseline at task-assign; task-result requires actual owned changes == declared files, rejects unchanged-declared/unowned/protected/secret changes, deliverables must exist, tests require captured output + self_reported marker; testing-reviewer may re-run allowlisted canonical tests | ADR-0004; verify_workspace_changes; test_workspace_integrity_detects_unowned_and_undeclared_changes; test_test_evidence_requires_output_and_is_marked_self_reported |
| 6 | High | Crashed IN_PROGRESS task unrecoverable (no result file) | Added `orchctl task-abort --task-id --reason`; records observed owned/out-of-scope changes and failure; retry/replan; recovery docs updated | cmd_task_abort; test_task_abort_recovers_crashed_in_progress_task |
| 7 | High | Review identity/dimension self-asserted; premature/duplicate reviews; stale retry evidence | Catalog reviewer identity/dimension validation; execution reviews only after all wave tasks COMPLETED; duplicate PASS rejection; generation/plan/final round scope; review round limits | validate_reviewer_identity; cmd_review_add; HardeningTests.test_review_identity_premature_duplicate; test_independence_check_defense_in_depth |
| 8 | High | Permission configs missing deny-all, env/external/execute/MCP/skill denies | All 29 agents rewritten with explicit deny-all, deny `external_directory`, `execute`, MCP/web, `question`, unknown skills; `*.env*` denied with `.env.example` allow; credential extensions denied; permission tests expanded | agent frontmatter; test_all_agents_have_explicit_deny_default; test_planners_and_reviewers_cannot_read_secrets_or_escape |
| 9 | Mid | validate did not recheck deliverables; `evidence:` bypass | Completed results require existing repository-relative deliverables; validate checks them and result/state consistency; evidence prefix rejected by existence check | cmd_task_result; collect_validation; test_validate_detects_missing_deliverable_and_rejects_evidence_prefix |
| 10 | Mid | Dead limits (`max_plan_rounds`, wave/final rounds, replan, tests, isolation, delegation depth) | Enforced plan rounds, wave review rounds, final rounds, max_replans, test policy, isolation mode; depth mirrored with OpenCode and tested; LimitTests | orchctl; LimitTests.test_limits_enforced; test_default_agent_is_orchestrator |
| 11 | Mid | Task profile ignored; arbitrary model string | Assignment requires task agent_profile or recorded `--override-reason`; recorded model must equal selected agent's catalog role/config/frontmatter model (no unapplied override); model-role consistency tested | cmd_task_assign; test_assignment_override_model_allowlist_and_worktree_mode; test_model_roles_align_config_catalog_and_frontmatter |
| 12 | Mid | No requirement traceability; 20-area coverage not validated | Discovery requires all twenty `discovery_areas`; plan tasks require `covers`; union must cover every FR/NFR/US; coverage rendered in PLAN.md and FINAL_ACCEPTANCE.md | validate_discovery; validate_plan; test_discovery_areas_and_requirement_coverage_enforced |
| 13 | Mid | Blocking during DISCOVERY failed validation | Validation uses `blocked_from` as effective stage; block/unblock tested at DISCOVERY and PLAN_REVIEW | collect_validation; test_block_in_discovery_and_plan_review_validates |
| 14 | Mid | render did not regenerate PLAN/ARCHITECTURE/DAG/TASKS/REQUIREMENTS | render_all regenerates all derived views; restoration test | render_all; test_render_restores_all_derived_views |
| 15 | Mid | Documentation inaccuracies, shorthand `orchctl`, hardcoded path, missing agent tests | CLI reference/commands/skill/audit docs updated to exact `python3 orchestration/orchctl.py` invocation and current behavior; removed hardcoded path; agent-definition test suite added | docs; commands; test_agent_definitions.py |
| 16 | Mid | Missing governance docs/README | Created README, PROJECT_*, QUALITY_GATES, HANDOFF, ADRs, docs, logs, dev memory; strict verifier run | root docs; `audit/verification/latest-verification.json` |

## 3. Additional hardening after the first final acceptance review (see audit/09)

The independent final acceptance review (audit/09) raised further High/Mid findings. All were
addressed in code, permissions, docs and tests:

- **CLI/repository boundary:** removed `orchctl --root` and root env override; `init --idea-file` and
  `--config` must resolve inside the repository and reject secret/env paths; project-local verifier
  only writes JSON under `audit/verification/`; orchestrator shell denies `--root`, `--idea-file`,
  `--config`, verifier `--project`/`--write-report`, `git worktree` and session export.
- **Review provenance:** removed reviewer delegation from all non-orchestrator agents/catalog; only
  the orchestrator can commission phase reviewers; `review-add --session-id` records provenance.
- **Wildcard ownership overlap:** conservative character-prefix overlap (e.g. `src/a*.py` vs
  `src/ab*.py`); unit tests added.
- **Model selection honesty:** task model follows catalog `model_role` -> config -> pinned
  frontmatter; `--model` only accepted if equal; docs/tests aligned.
- **Real end-to-end evidence:** isolated real OpenCode lifecycle run and recovery after interruption
  recorded under `audit/verification/opencode-e2e-*`.
- **Docs/recovery/performance:** operations recovery uses `task-abort`; cli.md matches wave-start
  behavior; state-operation timings recorded in `audit/verification/performance-measurements.md`.
- **Governance consistency:** `scripts/check_governance_consistency.py` rejects PASS claims while
  cited audits still reported unfinished reviews; governance files reconciled after final verdicts.

## 4. Re-review outcome

Multiple independent `general` re-review rounds were run against the evolving hardened tree. Findings
raised in intermediate re-reviews (CLI abbreviation bypass, grep/glob secret-search, cross-reviewer
edit scope, completed-task coverage rewrite on replan, symlink snapshot bypass, git shell option
escapes, missing credential edit denies, source/result/review hash gaps, snapshot deletion/forged
approval history, model/config frontmatter mismatch, stale docs) were all remediated with regression
tests.

Final focused architecture verification (independent `general` subagent, session
`ses_<redacted>`) returned **Verdict: PASS** with no Blocker/High/Mid findings, after
verifying: all 29 agents deny root/nested/absolute `*id_rsa*` read/edit, `.env.example` and normal
reads remain allowed, 65/65 tests pass, `opencode debug agents/config` and `py_compile` succeed. Its
single Low consistency note (only 11/29 frontmatters had an explicit edit deny) was addressed by adding
the explicit edit `*id_rsa*` deny to all remaining agents (now 29/29), covered by
`test_all_agents_deny_routine_question_tool`.

Earlier re-review verdicts (historical): FAIL rounds informed hardening; final verdict PASS.
Architecture is accepted with the documented residual limitations in `audit/05` and `PROJECT_RISKS.md`.
