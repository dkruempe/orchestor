# ADR-0004: Workspace baseline evidence, traceability, and catalog-validated bounded reviews

Status: ACCEPTED
Date: 2026-12-29
Decision owner: autonomous-orchestrator (principal architect)
Related requirements: FR-002, FR-004, FR-005, FR-010, FR-012, FR-013, FR-014, NFR-003, SEC-003, SEC-005, UX-004
Related tasks: TASK-003, TASK-004, TASK-005

## Context

The initial architecture review found that task results trusted self-reported files/tests, review
identities were self-asserted, requirements had no task coverage traceability, limits were not all
enforced, crashed IN_PROGRESS tasks were unrecoverable, blocked DISCOVERY projects failed
validation, render did not restore all derived views, and deliverables were not rechecked.

## Decision

1. **Discovery/plan traceability:** require `discovery_areas` for all twenty areas; each plan task
   requires `covers` referencing discovered FR/NFR/US IDs and the union must cover every requirement;
   render coverage in PLAN.md and FINAL_ACCEPTANCE.md.
2. **Task evidence:** capture a workspace hash baseline at `task-assign` (excluding state/heavy dirs);
   `task-result` requires actual owned changes to equal declared `files_changed`, rejects unchanged
   declarations, unowned/undeclared/protected changes, missing deliverables (no `evidence:` bypass),
   and missing/failing tests. Tests require captured `output` and are marked `self_reported`; mandatory
   `testing-reviewer` independently checks and may re-run allowlisted canonical tests.
3. **Crash recovery:** add `task-abort` for IN_PROGRESS tasks with no result; records observed
   owned/out-of-scope changes and failure, enabling retry/replan without forging results.
4. **Review integrity:** validate catalog reviewer identity/dimension; reject unknown/mismatched
   reviewers, premature execution reviews (before all tasks COMPLETED), duplicate PASS; scope reviews
   to plan version/wave generation/final round; enforce review-round limits.
5. **Bounds and state:** enforce max plan rounds, wave FAIL review rounds, final rounds, replans,
   attempts, writers, recovery attempts; enforce test policy/isolation config; blocked validation
   uses `blocked_from`; render regenerates every derived view; strict ID/path validation and protected
   owned paths close traversal/bypass gaps.

## Rationale

- Deterministic comparisons and completeness gates turn agent reports into verifiable evidence as far
  as the local environment permits, without a kernel sandbox.
- Designated reviewers plus independence checks prevent self-review and spoofed identity.
- Bounded loops and crash recovery make the lifecycle resilient rather than hanging or accepting
  defective work.

## Consequences

- Positive: stronger evidence integrity, traceability, bounded recovery/replanning, full render repair,
  discoverable negative-case test coverage.
- Negative: implementers must report exact actual changes and captured test output; testing-reviewer
  may spend time running tests; stricter plan schema and limits require better planning.
- Residual risk: self-reported test output can be fabricated and malicious allowed test code can
  modify/restore files; reviewers and final acceptance must detect it.

## Risks

RISK-001, RISK-002, RISK-003, RISK-007 in `PROJECT_RISKS.md`.

## Verification

47-test suite (`orchestration/tests/test_orchctl.py`, `test_agent_definitions.py`) includes workspace
integrity, task-abort, forged/premature/duplicate review, limits, coverage, protected paths, render
restoration, block-at-DISCOVERY, and full acceptance/remediation tests; smoke lifecycle reaches
ACCEPTED with zero validation errors. Evidence: `audit/verification/test-report.md`.
