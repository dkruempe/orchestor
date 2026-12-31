# 02 — System Architecture

Date: 2026-12-29
Status: proposed for independent review (Phase 2)

## 1. Architectural drivers

- Native OpenCode V2 is the execution substrate: agents, subagents, permissions, commands, skills.
- No durable workflow engine exists in OpenCode; orchestration state must survive compaction/restart.
- Parallel writers cannot share a working tree safely; ownership conflicts must be prevented.
- Quality gates and final acceptance must be deterministic where possible and independent where required.
- The system must be reusable across technology stacks and projects.

## 2. Component overview

```text
User idea
   │
   ▼
.autonomous/projects/<id>/  ◄──── orchestration/orchctl.py (deterministic state engine)
   │  state.json (canonical)             │
   │  STATE.md / RECOVERY.md / ...       │ validates DAG, ownership, reviews, gates, paths
   ▼                                     ▼
OpenCode primary agent: autonomous-orchestrator
   │  loads .opencode/skills/autonomous-orchestration/SKILL.md
   │  reads STATE.md + RECOVERY.md, calls orchctl via shell
   │  delegates via native `subagent` tool (background child sessions)
   ├── idea-discovery ──────────► PLANNING/discovery.json
   ├── implementation-planner ──► PLANNING/plan-vN.json
   ├── plan-*-reviewer (8) ─────► REVIEWS/planning/*.json
   ├── alternative-planner ─────► PLANNING/alternative-ALT-NN.json
   ├── <specialist>-engineer ───► owned files + RESULTS/<task>-attempt-N.json
   ├── code/testing/security/performance/ux-reviewer ► REVIEWS/execution/*.json
   └── acceptance-reviewer ─────► REVIEWS/final/*.json
```

### 2.1 OpenCode-native definitions (`.opencode/`)

| Path | Purpose |
| --- | --- |
| `.opencode/agents/*.md` | Primary orchestrator and all specialist/ review subagents with V2 frontmatter and ordered permissions |
| `.opencode/commands/autonomous.md` | `/autonomous <idea>` entry point switches to orchestrator |
| `.opencode/skills/autonomous-orchestration/SKILL.md` + references | Operating protocol, CLI usage, schemas, recovery, security, model selection |
| `opencode.json` | Project config: default agent, subagent depth, worktree directory, todo flag |

### 2.2 Deterministic state engine (`orchestration/orchctl.py`)

Single Python stdlib CLI, authoritative writer of project state. Responsibilities:

1. Initialize project and snapshot config.
2. Validate and import discovery (including twenty-area coverage) and plan JSON (including strict
   IDs, requirements coverage, protected owned paths, DAG, profiles, gates and test policy).
3. Enforce all configured loop limits: plan rounds, wave review rounds, final rounds, replans,
   recovery attempts, task attempts and concurrent writers; delegation depth is enforced by OpenCode
   and mirrored in config.
4. Allow state transitions only through guarded commands.
5. Track reviews/findings, validate reviewer identity/dimension against the catalog, independence,
   duplicate PASS, premature execution reviews and severity gates.
6. Enforce ownership overlap and concurrent-writer limits at assignment time and in validation.
7. Capture a workspace hash/symlink baseline, orchestration evidence hashes and state snapshot at
   assignment; validate actual changes against declared `files_changed`, owned paths, protected
   paths, evidence/state integrity, deliverables and self-reported test evidence. Store input/result
   hashes and verify them in `validate`. `task-abort` handles crashed IN_PROGRESS tasks.
8. Record failures, retries, replans, blockers, approvals, decisions, history, ADRs and evidence.
9. Render every derived Markdown view after mutation and on `render`; validate STATE drift.
10. Provide recovery snapshots, project listing, metrics/insights.

### 2.3 Configuration and catalog

- `orchestration/config.json`: limits, immutable model policy (no role model map), required review dimensions, isolation mode,
  autonomy allowlist and human-approval actions.
- `orchestration/agent-catalog.json`: canonical agent inventory, specialty, dimension, capabilities,
  and allowed delegates. Agent prompts are thin role definitions that reference the shared skill.

## 3. Lifecycle state machine

```text
DISCOVERY ──discovery-import──► PLANNING
PLANNING ──plan-import──► PLAN_REVIEW
PLAN_REVIEW ──plan-approve──► PLAN_APPROVED
PLAN_REVIEW ──plan-reject──► PLANNING
PLAN_APPROVED ──wave-start──► EXECUTING
EXECUTING ──wave-accept (all waves accepted)──► (EXECUTING, no wave)
EXECUTING ──final-review-start──► FINAL_REVIEW
FINAL_REVIEW ──project-accept──► ACCEPTED
FINAL_REVIEW ──final-reject──► REMEDIATION
any active stage ──replan──► PLANNING (accepted waves/completed tasks preserved)
any non-accepted stage ──block──► BLOCKED
BLOCKED ──unblock──► previous stage
PLANNING/PLAN_REVIEW ──recovery-start──► PLANNING (alternatives bounded)
```

Invariants enforced by `validate` and guarded commands:

- Planning approval requires all 8 dimensions PASS for the current plan version and zero open
  blocking findings.
- Wave acceptance requires all wave tasks COMPLETED, generation-matched PASS reviews for code,
  testing and security, and zero open blocking findings for the wave.
- Final acceptance requires all waves ACCEPTED, current final-round PASS review for
  `user_acceptance`, zero open blocking findings anywhere, zero open blockers, and clean validation.
- In-progress tasks share a tree only if owned path patterns do not overlap.

## 4. Parallelism and isolation

- **Within a wave:** the orchestrator launches independent read-only planning/review subagents in
  parallel. In default ownership mode, shared-tree implementation writers are **serialized** (only one
  non-worktree task `IN_PROGRESS` at a time), removing cross-task change attribution ambiguity.
- **Ownership guard:** `task-assign` rejects overlapping patterns (conservative character-prefix
  overlap for wildcards, e.g. `src/a*.py` vs. `src/ab*.py`), rejects protected owned paths, enforces
  one shared-tree writer / `max_concurrent_writers`, requires the task profile or a recorded override
  reason, and records the model from the selected agent's catalog role (matching pinned
  frontmatter/config). A workspace hash/symlink baseline plus orchestration evidence/state snapshot
  is stored under `BASELINES/`. `task-result` rejects undeclared/unchanged/unowned/protected/symlink
  changes, detects direct `state.json`/review/plan/config tampering during the task, requires
  deliverables to be regular owned files actually changed, and validates captured test output.
  `validate` re-checks ownership conflicts, deliverables, result/source hashes, consistency and
  unowned changes.
- **Verification:** wave-level review happens only after all tasks complete. The `testing-reviewer`
  may re-run canonical test commands (only those in its allowlist) to independently check
  self-reported test evidence. Shared build artifacts do not race with other writers.
- **Optional worktrees:** disabled by default (`isolation.mode: "ownership"`). `--worktree` is rejected
  unless the project config changes mode; the orchestrator has no `opencode run` permission, so
  automated worktree launching is not enabled. Worktrees require a committed Git baseline and do not
  include uncommitted state; a future reviewed wrapper (catalog-only agents, no `--auto`) is required.

## 5. Failure handling and dynamic replanning

- Task failure is recorded with attempt, reason, tests, and files. A crashed/timed-out IN_PROGRESS
  task with no result file is closed via `task-abort` (recording observed owned/out-of-scope changes)
  and can then be retried or replanned. `task-retry` and `task-assign` are bounded by
  `max_task_attempts`; beyond limits the orchestrator replans or blocks.
- Planner failure / infeasible plan: `recovery-start` → up to `max_recovery_attempts` alternative
  planners write alternative proposals → `alternative-add` → feasibility review → `recovery-conclude`
  → revised plan.
- Execution deviation: `replan` is allowed from `PLAN_APPROVED`, `EXECUTING` (no IN_PROGRESS
  tasks), `FINAL_REVIEW` and `REMEDIATION`, bounded by `max_replans`. An active wave with only
  COMPLETED tasks returns to PENDING; accepted waves and completed tasks are preserved; the new plan
  version gets a fresh review cycle and the wave generation increments on restart. Plan reject cycles,
  wave FAIL review rounds and final review rounds are bounded by configured limits.
- Failed final acceptance: `final-reject` → `replan` remediation wave → re-review → new final round.
- Open review findings are tracked with IDs; remediation requires `finding-resolve` with evidence.

## 6. Recovery architecture

- Canonical state in `state.json`; Markdown views regenerated after mutations.
- `RECOVERY.md` and `orchctl recover` list stage, active sessions, validation errors, next actions.
- Orchestrator resume protocol: read STATE.md and RECOVERY.md, run `validate`/`recover`, verify each
  in-progress session and deliverable, never repeat completed/accepted work, never assume status is
  proof.
- `validate` compares STATE.md to canonical rendering, checks completed task result files and owned
  paths, checks reviews/files, DAG, gates, and conflicts.

## 7. Quality architecture

- Separate specialist agents for planning reviews (8), execution reviews (code/testing/security plus
  performance/UX on demand), and final acceptance. Only the orchestrator may delegate phase
  reviewers; planners and execution engineers cannot launch them. Review records may carry the
  reviewer child `session_id`; parentage is not verifiable by the CLI (trusted-protocol limitation).
- Mandatory dimensions configurable per project snapshot; reviewer identity and dimension are checked
  against the catalog, independence is enforced, duplicate PASS reviews are rejected, and execution
  reviews are allowed only after all wave tasks are COMPLETED. Old reviews are scoped by plan
  version/wave generation/final round so stale evidence cannot pass a gate.
- Review JSON schema captures finding ID (assigned by CLI), severity, category, evidence, component,
  fix, acceptance condition, status; findings require evidence-backed resolution.
- QA files (`QUALITY/security.md`, `performance.md`, `ux-ui.md`, `testing.md`, ...) generated from
  review records for traceability.

## 8. Security architecture

- Every custom agent starts with an explicit deny-all rule, then allows only required actions; MCP
  tools, web access, `external_directory`, `question`, Code Mode (`execute`) and unapproved skills are
  denied.
- Orchestrator: read-only (glob/grep denied) + narrow shell (`python3 orchestration/orchctl.py` with
  explicit approval-grant/deny and `--root`/`--idea-file`/`--config` denials, governance verifier
  without `--project`/`--write-report`, `opencode session list`) + subagent allowlist;
  edit denied; no `opencode run`, no `git worktree`, no session export. `orchctl` is fixed to its
  repository root (no abbreviations) and init file inputs must resolve inside the repository and not
  be secret/env paths; verifier reports only under `audit/verification/*.json`.
- Planner/discovery: read + edit only their own planning artifacts (`discovery.json`, `plan-*.json`
  or `alternative-proposal-*.json`) + allowlisted skills; no shell.
- Reviewers: read only + edit only their own review filename prefix (`<dimension>-review*.json` or
  `user-acceptance-review*.json`); no shell/subagents except `testing-reviewer` canonical test
  commands for independent verification.
- Implementers: edit project files excluding protected control-plane/state/secret paths, with an
  explicit shell allowlist of canonical test/build/lint commands; write only their own
  `RESULTS/*-<agent-id>.json`; bounded subagent delegation; baseline evidence/state/hash checks catch
  undeclared/protected/symlink changes and tampering.
- Environment/secret files, external directories, Code Mode, and grep/glob are denied (search tools
  check patterns, not file paths); tests assert effective permission semantics.

## 9. Self-improvement

`orchctl metrics` aggregates completion/failure/attempts by agent profile and model; `orchctl insights`
writes advisory `.autonomous/INSIGHTS.md`. Metrics never modify governance, permissions, or approvals.

## 10. Alternatives considered

1. **OpenCode plugin with server hooks/tools** — rejected for initial version: adds package/runtime
   dependency, smaller test surface with CLI, no need for custom tools. Hooks remain an option for
   hard enforcement of dynamic ownership.
2. **SQLite task store** — rejected: JSON + Markdown keeps auditability and portability, sufficient
   for per-project serialized writes under file locks.
3. **One generic implementer/reviewer** — rejected: explicit specialist profiles and independent
   dimensions are required; profiles are still thin to avoid duplicated prompts.
4. **Parallel waves in separate worktrees** — deferred: requires committed baseline and integration
   logic; current single active wave with parallel disjoint tasks is safer and still parallel.
5. **External orchestration service** — rejected: violates "use native OpenCode capabilities" and
   doubles operational surface.

## 11. Known limitations

- Prompt compliance is not mechanically guaranteed; deterministic gates cover persisted state and
  evidence. Shell is host-authoritative: implementers run test/build commands and tests are code, so
  a malicious test could in principle write files, tamper state, and restore them. Permissions use
  explicit allowlists, edit denials, secret/external denies, protected owned-path rejection, and
  baseline diff detection; kernel-level sandboxing/worktrees are future hardening.
- Dynamic file ownership is enforced at CLI assignment, result validation and `validate`, with
  baseline hashing detecting undeclared/unowned/protected workspace changes; it is not interception
  at the filesystem syscall level.
- Session liveness cannot be verified by the CLI alone; the orchestrator records session ids and must
  inspect live status during recovery, using `task-abort` when a session is lost.
- Only one wave may be active at a time; automated worktree launching is disabled until a reviewed
  wrapper exists.


## Global model lock addendum

Model selection is no longer role-based; one immutable per-project model lock is captured from the
OpenCode session API at init, inherited by all agents, enforced by the SHA-256-pinned local plugin and
validated at configuration, delegation and runtime levels. See `audit/11_model_lock_design.md`,
`audit/12_model_lock_phase_c_reviews.md`, `decisions/ADR-0005-model-lock.md`.
