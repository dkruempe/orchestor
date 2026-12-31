# 01 — Requirements Specification

Date: 2026-12-29
Risk classification: HIGH (agent permissions, autonomous file changes, security-sensitive reviews)
Quality profile: STRICT for governance controls, STANDARD for local implementation verification

## 1. Objective

Build a reusable autonomous multi-agent engineering system for OpenCode V2 that turns a short user
idea into a persisted specification, a reviewed implementation plan, dependency-aware execution waves,
independently reviewed code, and an evidence-based final acceptance decision — without asking the user
routine questions or manually coordinating agents.

## 2. Functional requirements

| ID | Requirement | Priority | Acceptance criteria | Verification |
| --- | --- | --- | --- | --- |
| FR-001 | Persist a short user idea before any other processing | must | `orchctl init` creates IDEA.md, STATE.md, state.json; stage DISCOVERY | unit test + CLI smoke |
| FR-002 | Automated requirements discovery ("Grill Me") | must | `idea-discovery` produces discovery JSON with an explicit `discovery_areas` entry for all 20 areas; `discovery-import` validates non-empty FR/NFR/user stories/assumptions/constraints/risks/success criteria/out-of-scope and all 20 areas; writes REQUIREMENTS.md and ASSUMPTIONS.md | validator tests + agent definition review |
| FR-003 | No routine user questions after initialization | must | Skill and agents forbid `question` tool; open questions are self-resolved or deferred in spec | permissions audit + prompt audit |
| FR-004 | Independent planning | must | `implementation-planner` writes architecture, atomic tasks (with `covers` mapping every FR/NFR/US), waves, DAG, quality strategy, risks; no production code; plan-import enforces strict IDs, protected paths DAG and coverage | permissions audit + plan-import tests |
| FR-005 | Multi-dimension planning review | must | `plan-approve` blocked until 8 required review dimensions PASS for current plan version and no open blocking findings | unit tests |
| FR-006 | Feasibility recovery and alternative planning | must | `recovery-start`, `alternative-add`, `recovery-conclude` persist bounded alternatives and chosen approach; attempts capped | unit tests |
| FR-007 | Versioned plan import and dynamic replanning | must | `plan-import` validates DAG/ownership/agent profiles; `replan` preserves accepted waves and completed tasks, increments version | unit tests |
| FR-008 | Dependency-aware wave execution | must | `wave-start` requires accepted dependencies; tasks execute only in active wave; `wave-accept` requires completed tasks, reviews, no blocking findings | unit tests |
| FR-009 | Capability-based agent selection under immutable model lock | must | Catalog maps task specialty/capabilities to subagent profiles (no model_role/model); init captures actual OpenCode session model into immutable project lock; task-assign validates profile/override reason and stamps locked model | catalog/config/model-lock tests |
| FR-010 | Safe parallel execution | must | `task-assign` rejects overlapping owned paths/protected paths, enforces max concurrent writers/attempts, profile/override and model allowlist; captures workspace baseline; `task-result` rejects undeclared/unowned/protected changes; independent disjoint tasks run concurrently | unit + parallel-process tests |
| FR-011 | Nested delegation | must | `experimental.subagent_depth: 2`; catalog and agent permissions allow bounded delegates for execution/review/planning agents | `opencode debug agents` + permission tests |
| FR-012 | Continuous quality gates | must | Execution wave requires catalog-designated, independent, complete-wave code/testing/security PASS reviews; duplicate/premature reviews rejected; blocking findings block wave and final acceptance; review rounds limited | unit tests |
| FR-013 | Final user-centric acceptance | must | `final-review-start` after all waves accepted; `project-accept` requires final PASS review for user_acceptance, no open blocking findings or blockers, validation clean; writes FINAL_ACCEPTANCE.md | unit tests |
| FR-014 | Failed task recovery | must | `task-result` records failure evidence; `task-abort` handles crashed IN_PROGRESS tasks with no result; `task-retry` bounded by max attempts; replan bounded/preserves completed work | unit tests |
| FR-015 | Self-improvement metrics | should | `metrics`/`insights` aggregate outcomes by agent profile and model; advisory only | unit tests |
| FR-016 | CLI entry command | must | `/autonomous <idea>` starts the primary orchestrator with persisted state | command config check |
| FR-017 | Recovery after restart/compaction | must | STATE.md, RECOVERY.md, `recover`, `validate` reconstruct next actions from files; validate detects state/view drift and missing deliverables | unit tests + prompt protocol |
| FR-018 | Persistent decisions and failures | must | ADR files, failure records, changelog, review register, quality summaries maintained by CLI | unit tests |

## 3. Non-functional requirements

| ID | Requirement | Acceptance criteria | Verification |
| --- | --- | --- | --- |
| NFR-001 | Reproducibility | CLI uses Python stdlib only; state/config snapshots persisted per project | code review + run tests in fresh temp root |
| NFR-002 | State integrity | Locked read-modify-write and atomic replace for state.json; only CLI mutates global state | concurrency/lock tests |
| NFR-003 | Auditability | Every mutation appends history; reviews/tests link to files and evidence | tests + generated docs |
| NFR-004 | Maintainability | Small deterministic functions; config/catalog separate from prompts; single source of truth | review |
| NFR-005 | Portability | Project-local `.opencode` definitions; no dependency on global custom agents or third-party packages | config check |
| NFR-006 | Autonomy | Orchestrator completes ordinary development without user confirmation; safety-boundary actions stop only the affected operation | prompt audit + approval tests |
| NFR-007 | Performance | State operations complete in well under 1 s on typical project state | timing check |
| NFR-008 | Safe failure | Invalid transitions/JSON produce non-zero exit and diagnostic; state unchanged | negative tests |

## 4. Security requirements

| ID | Requirement | Acceptance criteria |
| --- | --- | --- |
| SEC-001 | Explicit least-privilege permissions per agent | Every agent has permissions; orchestrator cannot edit production files; reviewers read-only except review JSON; implementers cannot edit state/plans/secrets |
| SEC-002 | No self-granted human approval | Orchestrator permissions explicitly deny shell commands containing approval-grant/approval-deny; human runs CLI directly; guarded actions listed in config; permission test proves denial |
| SEC-003 | Input validation and evidence integrity | CLI rejects path traversal/invalid task/wave IDs, protected owned paths, unowned/undeclared/unchanged-declared changes, missing deliverables, missing test output/failing tests; validates coverage, reviewer identity and limits |
| SEC-004 | No secrets in logs | Agent prompts forbid echoing secrets; CLI does not inspect `.env`; reports do not copy secrets |
| SEC-005 | Independent reviews | Reviewer cannot be planner/orchestrator/implementer of reviewed scope |
| SEC-006 | Destructive operations blocked/asked | Agents deny/ask for destructive shell commands and pushes; orchestrator has no production deploy authority |

## 5. Operational requirements

| ID | Requirement | Acceptance criteria |
| --- | --- | --- |
| OPS-001 | Configuration | Config controls limits, models, required review dimensions, isolation, autonomy boundaries |
| OPS-002 | Installation | Repo-local files; README explains setup, validation, invocation |
| OPS-003 | Troubleshooting | Documentation covers validation failures, recovery, session loss, permission issues |
| OPS-004 | Governance | PROJECT_STATUS/PLAN/REQUIREMENTS/RISKS/QUALITY_GATES/HANDOFF, ADRs, audits, logs maintained |
| OPS-005 | Verification | `scripts/verify_project_state.py`, orchestration unit tests, `opencode debug agents`, scripted lifecycle tests |

## 6. UX requirements (operator experience)

| ID | Requirement | Acceptance criteria |
| --- | --- | --- |
| UX-001 | One entry point | User types a short idea via `/autonomous` or `opencode run --agent autonomous-orchestrator` |
| UX-002 | Clear state | `orchctl status` and STATE.md show stage, active wave, running tasks, blockers, next actions |
| UX-003 | Actionable failures | Guard errors state the failed condition and required remediation |
| UX-004 | No hidden state | Human-readable Markdown is rendered from canonical state and checked for drift |

## 7. Assumptions

- The installed OpenCode V2.7.0 supports project-local `.opencode/agents`, `.opencode/commands`,
  `.opencode/skills`, and `opencode run`.
- Users grant normal local file and test execution permissions via agent configuration; safety-boundary
  actions still require explicit human approval.
- A single active wave per project is a deliberate safety choice; parallelism happens across
  dependency-ready tasks with disjoint ownership inside a wave. Parallel waves can be added later without
  changing the state schema.
- Worktree execution is optional and requires a committed Git baseline; default isolation is explicit
  ownership with deterministic overlap prevention.

## 8. Constraints and out of scope

- No external orchestration framework, database server, or network service.
- No automatic git commits, pushes, deployments, or destructive data operations.
- No guarantee that an LLM agent will always follow its prompt; deterministic guards cover state,
  ownership, evidence, approval boundaries, and review gates where possible.
- Parallel wave execution and automatic worktree spawning for subagents are not enabled in the initial
  implementation because child sessions inherit the parent location and worktrees require a committed
  baseline. Documented as future improvement.

## 9. Success criteria

1. An idea can traverse DISCOVERY → PLANNING → PLAN_REVIEW → PLAN_APPROVED → EXECUTING → FINAL_REVIEW
   → ACCEPTED using the CLI and the documented protocol.
2. Every gate is enforced by tests, including negative cases (missing review, overlapping ownership,
   failed tests, open blocking finding, state drift, path traversal).
3. Agent definitions load in OpenCode V2 and permissions are restrictive and intentional.
4. Independent review of the architecture and final implementation identifies no unresolved
   Blocker/High/Mid findings.
