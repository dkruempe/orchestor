# Methodology

## Discovery ("Grill Me" without asking the user)

`idea-discovery` receives only the short user idea and repository context. It internally generates
the questions a rigorous product/architecture review would ask across twenty areas (functional,
non-functional, users, journeys, business objectives, behavior, edge cases, errors, security,
performance, scalability, integrations, data, infrastructure, operations, UX/UI, accessibility,
maintainability, testing, deployment/lifecycle), answers them from repository evidence, reasoning or
specialist input, and persists unresolved items with a resolution/deferral plan. No routine user
questions are asked; the `question` tool is denied for all custom agents. Output is
`PLANNING/discovery.json`, including a non-empty `discovery_areas` entry for all twenty areas;
validated and rendered into REQUIREMENTS.md and ASSUMPTIONS.md before planning starts.

## Planning and review

`implementation-planner` turns the specification into architecture, atomic tasks, waves, DAG,
quality strategy and risks. Every task has a `covers` list of FR/NFR/US IDs and the union must cover
every discovered requirement. `orchctl plan-import` validates the schema, strict IDs, acyclicity,
task/wave membership, valid subagent profiles, protected paths, coverage and mandatory wave review
gates, then freezes a versioned plan snapshot.

Planning is never accepted from one planner. Eight independent reviewers assess architecture,
feasibility, security, performance, maintainability, testing, execution/parallelism and UX/UI. The
orchestrator consolidates findings. Blocking findings require plan rejection/revision and a new plan
version, or documented remediation evidence and fresh PASS review(s). Approval requires PASS for all
eight dimensions on the current plan version with zero open blocking findings. Findings and review
records stay in history; chosen approaches and significant design decisions are recorded as ADRs.

## Feasibility recovery and alternative planning

If the planner reports infeasibility, the orchestrator requests precise constraints, starts a bounded
recovery (`recovery-start`), commissions at least two genuinely different alternatives where feasible
(different architecture/technology/scope/incremental strategy), registers each proposal, obtains
independent feasibility input, selects via `recovery-conclude` with rationale, and asks for a revised
main plan. Attempts are capped (`max_recovery_attempts`); exhaustion blocks with the closest feasible
alternative and exact blocker rather than looping.

## Execution waves and parallelism

Waves are topologically ordered. Within the active wave, tasks become ready when task dependencies
are COMPLETED. In default ownership mode shared-tree implementation writers are serialized: only one
task may be `IN_PROGRESS` at a time, so a concurrent task cannot modify another task's files and have
the change misattributed. Parallel subagent execution is used for independent read-only
planning/review work (eight plan reviewers, execution reviewers). Worktree isolation for parallel
writers is disabled until a reviewed wrapper exists. `task-assign` enforces dependency readiness,
serialization, attempts, profile/override, immutable project model lock (no role/fallback selection;
parent/child resolved-model checks and runtime plugin observation), catalog membership and
conservative glob overlap. Each task has an owned file set, acceptance criteria and test requirements. Results are
validated before registration: deliverables are regular owned files actually changed by the attempt,
changed files are owned and exactly declared, symlinks/protected paths/unowned changes are rejected,
orchestration evidence/state tampering is detected, and required tests passed with captured output.

Single active wave is a safety choice: shared build/test resources cannot race across waves, and
integration is deliberate. Wave-level verification and reviews run after all tasks complete.

## Execution reviews and remediation

Before `wave-accept`, independent code, testing and security reviews are mandatory (performance and
UX reviews when relevant). Findings are tracked with IDs, evidence, fix and acceptance condition.
Blocking findings (Blocker/High/Mid) prevent acceptance. If code changes are needed after all tasks
are completed, `replan` is allowed while no task is IN_PROGRESS: the active wave returns to PENDING,
completed tasks and accepted waves are preserved, and the next plan version adds remediation tasks.
Re-starting the wave increments its generation, so stale reviews cannot pass the gate. Findings are
resolved only with evidence, followed by a fresh PASS review for the changed scope.

## Final user-centric acceptance and remediation

After all waves are ACCEPTED, `final-review-start` opens a new final round. The independent
`acceptance-reviewer` compares original idea, specification and implementation, answers twelve
user-centric questions, and writes a user_acceptance review. Acceptance requires a current-round PASS,
no open blocking findings in any phase, no open blockers, and clean validation. Scope drift, unmet
requirements, missing evidence, critical untested workflows or unresolved material risks must be
findings. `final-reject` enters REMEDIATION; replanning adds remediation work and the full relevant
planning/wave/final gates repeat with fresh rounds.

## Recovery, state and self-improvement

State is persisted before progress continues. On resume the orchestrator reads STATE.md and
RECOVERY.md, runs `validate` and `recover`, checks actual sessions/deliverables and resumes from the
last verified checkpoint without repeating completed work. Every mutation is serialized by a file
lock and written atomically; history is append-only.

**Global model invariant:** `orchctl init` captures the actual OpenCode session model as an immutable
project lock; all 29 agents omit `model:` and inherit it; the SHA-256-pinned local plugin enforces it
at `experimental.model.resolve` for primary/nested/auxiliary dispatch and records runtime
observations/violations in canonical state. Verification levels are explicit: Level 1 configuration
(`validate`/gates), Level 2 delegation session-API checks (`CONFIGURATION_VERIFIED` only), Level 3
actual plugin runtime observation (`VERIFIED`, dispatch-level). Mismatches fail closed; no fallback;
migration requires structured human approval. See `audit/11_model_lock_design.md`.

`orchctl metrics` aggregates completed/failed tasks and attempts by agent profile and model across
projects; `orchctl insights` writes advisory `.autonomous/INSIGHTS.md` with selection heuristics.
Metrics never alter permissions, governance or safety constraints automatically.
