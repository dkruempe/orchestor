# ADR-0001: Native OpenCode agents plus deterministic CLI state engine

Status: ACCEPTED
Date: 2026-12-29
Decision owner: autonomous-orchestrator (principal architect)
Related requirements: FR-001, FR-004, FR-017, NFR-001, NFR-002, OPS-001
Related tasks: TASK-002, TASK-004

## Context

OpenCode V2 provides agents, subagents, commands, skills and permissions, but no durable workflow
engine, task DAG or global project memory. The system must survive context compaction, restarts and
model changes while enforcing safety and quality gates deterministically. Options included an
OpenCode plugin with server hooks/tools, an external orchestration service, a SQLite task store, or
project-local Markdown/JSON state with a stdlib CLI.

## Decision

Implement orchestration as native project-local OpenCode agents/skill/command plus a single Python
standard-library CLI (`orchestration/orchctl.py`) that owns canonical JSON state, validates guards,
enforces limits/ownership/review gates and renders Markdown views. Agent definitions remain thin and
load the shared `autonomous-orchestration` skill.

## Rationale

- No third-party dependency or server-side plugin runtime; small testable surface.
- Deterministic semantics are testable without model calls and survive compaction/restart.
- JSON + Markdown preserves auditability, diffability and human readability.
- OpenCode remains the agent execution substrate, satisfying the native-capability preference.

## Consequences

- Positive: reproducible tests, clear evidence, no plugin build/dependency.
- Negative: dynamic owned-path enforcement occurs at assignment/result/validation rather than
  filesystem interception; a plugin hook remains a future option.
- Configuration/catalog are separate from prompts and snapshotted per project for reproducibility.

## Risks

Prompt compliance is not a security boundary; deterministic guards cover persisted state and
evidence, while shell/test execution remains host-authoritative (see `PROJECT_RISKS.md` RISK-001).

## Verification

`orchestration/tests/test_orchctl.py` (47 tests including negatives), `orchestration/tests/smoke_lifecycle.py`,
`opencode debug config`, `opencode debug agents`; evidence in `audit/verification/test-report.md`.
