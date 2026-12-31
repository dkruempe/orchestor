# 03 — Agent Responsibility and Delegation Model

Date: 2026-12-29

## 1. Hierarchy

```text
User
  └─ autonomous-orchestrator (primary, owns lifecycle and state via orchctl)
       ├─ idea-discovery (grill-me specification)
       ├─ implementation-planner / alternative-planner
       │    └─ plan-*-reviewer (8 dimensions, can be delegated or launched by orchestrator)
       ├─ execution agents (backend, frontend, database, infrastructure, devops, security,
       │    performance, test, ux-ui, documentation, integration)
       │    └─ bounded specialists (depth 2 only; e.g. test-engineer, code-reviewer, security-reviewer)
       └─ execution reviewers (code, testing, security, performance, ux) + acceptance-reviewer
```

OpenCode `experimental.subagent_depth` is set to `2` in `opencode.json` (default is 2). The orchestrator
delegates at depth 1; execution agents may delegate at depth 2; depth-2 agents cannot spawn more.
Catalog `can_delegate` lists are also encoded in each agent's `subagent` permissions.

## 2. Agent inventory

| Agent ID | Mode | Role | Writes | May delegate |
| --- | --- | --- | --- | --- |
| `autonomous-orchestrator` | primary | Owns lifecycle, approvals, waves, gates, final acceptance; never edits production files | no edits (state via orchctl shell) | all named specialists/reviewers |
| `idea-discovery` | subagent | Grill-Me discovery, produces `PLANNING/discovery.json` (20 areas) | project planning JSON/MD only | none |
| `implementation-planner` | subagent | Architecture, atomic tasks, waves, DAG, quality/risk plan → `PLANNING/plan-vN.json` | project planning JSON/MD only | none |
| `alternative-planner` | subagent | Alternative approach under feasibility recovery → alternative JSON | `PLANNING/alternative-*` / own proposal | none |
| `plan-architecture-reviewer` | subagent | Architecture review (`architecture`) | REVIEWS JSON only | none |
| `plan-feasibility-reviewer` | subagent | Feasibility/technical risk review (`feasibility`) | REVIEWS JSON only | none |
| `plan-security-reviewer` | subagent | Threat/security review (`security`) | REVIEWS JSON only | none |
| `plan-performance-reviewer` | subagent | Performance/scalability review (`performance`) | REVIEWS JSON only | none |
| `plan-maintainability-reviewer` | subagent | Maintainability/complexity review (`maintainability`) | REVIEWS JSON only | none |
| `plan-testing-reviewer` | subagent | Test strategy review (`testing`) | REVIEWS JSON only | none |
| `plan-execution-reviewer` | subagent | Task ordering/parallelism/isolation review (`execution-parallelism`) | REVIEWS JSON only | none |
| `plan-ux-reviewer` | subagent | UX/UI requirements review (`ux-ui`) | REVIEWS JSON only | none |
| `backend-engineer` | subagent | Backend/API/business logic tasks | owned code + RESULTS JSON | test-engineer, database-engineer |
| `frontend-engineer` | subagent | Frontend/UI tasks | owned code + RESULTS JSON | test-engineer, ux-ui-engineer |
| `database-engineer` | subagent | Schema/migration/query tasks | owned files + RESULTS JSON | test-engineer |
| `infrastructure-engineer` | subagent | Infra/IaC tasks | owned files + RESULTS JSON | test-engineer |
| `devops-engineer` | subagent | CI/CD/build/release tooling | owned files + RESULTS JSON | test-engineer |
| `security-engineer` | subagent | Security implementation/hardening tasks | owned files + RESULTS JSON | test-engineer |
| `performance-engineer` | subagent | Performance measurement/optimization | owned files + RESULTS JSON | test-engineer |
| `test-engineer` | subagent | Test implementation/verification | owned test files + RESULTS JSON | none |
| `ux-ui-engineer` | subagent | UX/accessibility implementation | owned UI files + RESULTS JSON | test-engineer |
| `documentation-engineer` | subagent | User/operator documentation | owned docs + RESULTS JSON | none |
| `integration-engineer` | subagent | Cross-module/service integration | owned files + RESULTS JSON | test-engineer |
| `code-reviewer` | subagent | Correctness/maintainability review (`code`) | REVIEWS JSON only | none |
| `testing-reviewer` | subagent | Testing/reliability review (`testing`) | REVIEWS JSON only | none |
| `security-reviewer` | subagent | Security audit (`security`) | REVIEWS JSON only | none |
| `performance-reviewer` | subagent | Performance review (`performance`) | REVIEWS JSON only | none |
| `ux-reviewer` | subagent | UX/accessibility/usability review (`ux-ui`) | REVIEWS JSON only | none |
| `acceptance-reviewer` | subagent | Final user-centric acceptance (`user_acceptance`) | REVIEWS JSON only | none |

The canonical machine-readable inventory is `orchestration/agent-catalog.json`; tests in
`orchestration/tests/test_agent_definitions.py` assert every catalog agent loads in OpenCode with the
expected mode/no-model-pin, delegation permissions match the catalog, and restrictive permission invariants
hold.

## 3. Input/output contracts

All agents use the task contract in the master specification. Persisted JSON contracts:

### Discovery input (`PLANNING/discovery.json`)
Required keys: `original_idea`, `interpreted_objective`, `functional_requirements[]` (`FR-NNN`,
description, priority, acceptance_criteria), `non_functional_requirements[]` (`NFR-NNN`, category,
description, acceptance_criteria), `user_stories[]` (`US-NNN`, role, goal, benefit,
acceptance_criteria), `assumptions`, `open_questions`, `resolved_questions`, `constraints`, `risks`,
`success_criteria`, `out_of_scope`, and `discovery_areas` (non-empty strings for all twenty
discovery areas). Validated by `discovery-import`.

### Plan input (`PLANNING/plan-vN.json`)
Required keys: `planner`, `summary`, `architecture` (overview, components, interfaces, data_flows,
integration_points, dependency_changes, decisions, alternatives_considered), `tasks[]` (id, wave,
title, objective, description, expected_output, inputs, depends_on, owned_paths, agent_profile,
complexity, risk, covers, acceptance_criteria, testing_required, review_required), `waves[]` (id,
objective, tasks, depends_on, expected_outputs, integration_requirements, review_gates,
completion_criteria), `quality_strategy`, `risks`. Validated by `plan-import` including strict IDs,
DAG, protected paths, requirement coverage (all FR/NFR/US covered), agent profiles, test policy and
mandatory review gates.

### Review JSON (`REVIEWS/<phase>/<name>.json`)
`{reviewer, dimension, verdict: PASS|FAIL, summary, findings:[{severity: Blocker|High|Mid|Low,
category, description, evidence, component, fix, acceptance}]}`. CLI assigns IDs, validates reviewer
identity/dimension against the catalog, enforces independence, verdict/severity consistency,
non-premature execution reviews, duplicate-PASS rejection and review-round limits.

### Task result (`RESULTS/<task>-attempt-N-<agent-id>.json`)
`{agent, status: completed|failed|blocked, summary, deliverables, files_changed, tests:[{command,
exit_code, summary, output}], findings, risks, assumptions, dependencies, recommended_next_actions,
blockers}`. CLI validates assigned agent, workspace diff against the assignment baseline (actual
changes must equal declared files within owned paths, no protected/unowned changes), existing
deliverables, and passing tests. Tests are marked self-reported and independently checked by
`testing-reviewer`. For a crashed/timed-out task with no result, the orchestrator uses `task-abort`.

### Report to parent/orchestrator
Every agent ends with a fenced YAML block containing: `task_id`, `agent_id`, `status`, `summary`,
`deliverables`, `files_changed`, `tests_executed`, `tests_passed`, `tests_failed`, `findings`, `risks`,
`assumptions`, `dependencies`, `recommended_next_actions`. The orchestrator verifies deliverables
before recording completion.

### Review commissioning and provenance

Phase reviewers (`plan-*-reviewer`, execution reviewers, `acceptance-reviewer`) are in the
orchestrator's delegation list only. Planner, discovery, alternative-planner and execution
engineers have no permission to launch reviewer agents; execution agents may delegate only
non-reviewer specialists such as `test-engineer`, `database-engineer` and `ux-ui-engineer`.
`review-add` validates reviewer identity/dimension against the catalog and rejects non-designated
agents. Residual limitation: the CLI cannot inspect OpenCode child-session parentage, so this relies
on the orchestrator being the only agent permitted to launch reviewers (the trusted protocol); the
orchestrator records review session IDs where supplied.

## 4. Ownership and conflict prevention

- Every task has `owned_paths` (globs, repository-relative) that must not overlap protected paths
  (`.autonomous/**`, `.opencode/**`, `.git/**`, `orchestration/**`, `scripts/**`, `opencode.json`);
  actual secret/env changes are rejected.
- `task-assign` rejects a second in-progress task in the same tree whose patterns overlap, requires
  the task `agent_profile` or a recorded `--override-reason`, aligns the recorded model with the
  selected agent's catalog `model_role`/config/frontmatter model (no unapplied override), and captures
  a workspace hash baseline.
- `task-result` compares actual workspace changes with the baseline: undeclared, unchanged-declared,
  unowned and protected changes are rejected; deliverables must exist; `validate` repeats evidence,
  ownership and deliverable checks.
- In default ownership mode shared-tree writers are serialized (one active task); parallel subagents
  are read-only planning/review work. Execution reviews are rejected before all tasks are COMPLETED.
  Each implementer may edit only `RESULTS/*-<agent-id>.json`; each reviewer only its own
  `<dimension>-review*.json`/`user-acceptance-review*.json` prefix.
- Implementers edit project files but are denied `.autonomous/**` except their own
  `RESULTS/*-<agent-id>.json`, `.opencode/**`, `orchestration/**`, `scripts/**`, `.git/**`,
  `docs/plans/**`, `opencode.json`, and secret/env files including `.p12`/`.pfx`/`id_rsa*`; shell is
  an explicit canonical build/test allowlist with no git shell commands (git options can read/write
  files) and no Code Mode.

## 5. Global model lock (supersedes earlier role-based model selection)

There is no role-based model selection. `orchctl init` requires an active OpenCode session
(`OPENCODE_SESSION_ID` + `opencode api GET /api/session/<id>`) and persists an immutable
`project.model_lock.model_id = provider/model#variant` with source/timestamp/context and the SHA-256
of `.opencode/plugins/model-lock.ts`. All 29 agents omit `model:` frontmatter and inherit this
model; the catalog contains capabilities/delegates only, and `orchestration/config.json` contains
only `model_policy` (project_lock/local_plugin/no fallback), no role map. The local plugin enforces
the lock at `experimental.model.resolve` for primary/compaction/generate (title forced to lock) and
nested delegations; mismatches throw `MODEL_LOCK_VIOLATION` before output/tool work and record
`MV-*` violations. `task-assign`/`task-session` check resolved parent/child models
(`CONFIGURATION_VERIFIED`), `task-result` requires a matching runtime observation (`VERIFIED`) when
`session_id` exists. Migration requires structured human-approved `model_migration`; human
`model-violation-resolve` records remediation. Full design/evidence: `audit/11_model_lock_design.md`,
`audit/12_model_lock_phase_c_reviews.md`, `audit/13_model_lock_implementation.md`,
`decisions/ADR-0005-model-lock.md`.

## 6. Hard stops (all agents)

- Missing task input, scope, owned files, or acceptance criteria.
- A transition/gate required by the lifecycle is rejected and cannot be fixed with evidence.
- Retry/recovery/review-round limits reached.
- Destructive, irreversible, production, external-communication, or access-control action without
  recorded human approval.
- Conflict between user objective, requirements, and plan that cannot be resolved in scope.

On a hard stop, the agent reports the blocker and exact missing evidence; it does not loop, invent
results, or bypass permissions.
