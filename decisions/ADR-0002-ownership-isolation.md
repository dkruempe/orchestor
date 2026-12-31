# ADR-0002: Ownership isolation with serialized shared-tree writers, one active wave, worktree mode disabled by default

Status: ACCEPTED
Date: 2026-12-29
Decision owner: autonomous-orchestrator (principal architect)
Related requirements: FR-010, FR-011, FR-014, NFR-006
Related tasks: TASK-002, TASK-004, TASK-005

## Context

OpenCode subagents run in child sessions that inherit the parent location; `opencode run --worktree`
requires a committed Git baseline and excludes uncommitted state/plan files. Parallel writers on
overlapping files or shared build state can corrupt work. The system must maximize safe parallelism
without enabling an unsafe automatic worktree path.

## Decision

Default isolation mode is `ownership`: one active wave at a time and **only one shared-tree
implementation writer `IN_PROGRESS` at a time**. Parallelism is used for independent read-only
planning/review subagents (e.g. eight parallel plan reviewers) and for isolated worktree tasks if a
reviewed project config explicitly enables `isolation.mode: "worktree"`. `task-assign` enforces
ownership overlap, serialization, concurrency limits, attempts, profile/override and protected-path
checks. Execution reviews run only after all wave tasks complete. The orchestrator is denied
`opencode run`, so no unchecked agent launch or `--auto` path exists.

## Rationale

- Serializing shared-tree writers removes cross-task change attribution ambiguity; a concurrent task
  cannot modify another task's owned files and have the change silently attributed to the owner.
- Read-only planning/review subagents remain safely parallel without file-write conflicts.
- Rejecting automatic worktree assignment prevents the misleading appearance of isolation without
  baseline integration; a reviewed wrapper (catalog-only agents, no `--auto`) can be added by ADR.
- One active wave avoids cross-wave build/test races and keeps integration explicit.

## Consequences

- Positive: safe parallel tasks, deterministic ownership/result checks, no hidden worktree state.
- Negative: implementation tasks in a wave run sequentially; worktree isolation for parallel writers is deferred.
- Baseline hashing detects undeclared/unowned changes at result time rather than kernel-enforced
  isolation.

## Risks

Residual medium risk from allowed build/test code writing files (tracked as RISK-001). Kernel-level
sandboxing or a reviewed worktree wrapper is a future improvement.

## Verification

`orchestration/tests/test_orchctl.py`: ownership conflict, dependency readiness, parallel process
serialization, baseline integrity, task-abort, worktree rejection; `orchestration/tests/test_agent_definitions.py`:
`opencode run` denied, delegation catalog matches. Evidence: `audit/verification/test-report.md`.
