# ADR-0005: Mandatory Global Project Model Lock

Date: 2026-12-30
Status: ACCEPTED
Related requirements: FR-009, FR-011, SEC-001, SEC-002, SEC-007, OPS-001
Related tasks: TASK-007, TASK-008, TASK-009

## Context

The original orchestration framework selected models by agent role through
`orchestration/config.json` (`models`), `orchestration/agent-catalog.json` (`model_role`), and
explicit `model:` frontmatter pins in all 29 agents. The mandatory invariant requires one
authoritative model per project, captured from the initial runtime session, inherited by every
agent/subagent/reviewer/planner/recovery/nested delegation, with no role-based selection or
fallback and fail-closed verification at configuration, delegation, and runtime levels.

OpenCode V2.7.0 empirically inherits the parent session model for agents without a `model:` field
and exposes a local plugin hook `ctx.session.hook("experimental.model.resolve", ...)` that runs
before every model request and can fail closed by throwing (verified for primary and nested
subagent sessions; see `audit/10_model_lock_discovery.md`).

## Decision

1. `orchctl init` requires an active OpenCode session (`OPENCODE_SESSION_ID` + `opencode api GET
   /api/session/<id>`) and persists an immutable `project.model_lock` in canonical state with exact
   `provider/model#variant` (missing variant normalized to `#default`), source, timestamps, and
   plugin SHA-256. No environment-declared model fallback exists; raw shells without an OpenCode
   session fail closed.
2. All role-based model configuration is removed: `config.json` has only `model_policy`
   (`mode=project_lock`, `runtime_enforcement=local_plugin`, `any_fallback=false`), the catalog has
   no model fields, and all 29 agent definitions have no `model:` frontmatter. Specialist selection
   remains capability-based; model selection is independent of specialization.
3. `.opencode/plugins/model-lock.ts` is the single runtime enforcement point. It is human-maintained
   repository code (all agents are edit-denied under `.opencode/**`), imports only the OpenCode
   plugin SDK and Node built-ins, uses `spawnSync` with argument arrays (no shell), resolves the
   project by session ancestry/recorded session IDs, fails closed on missing/ambiguous lock or
   unknown request kind, forces title requests to the locked model, rejects mismatched
   primary/compaction/generate dispatches before output/tool work, and records runtime observations
   through the existing canonical `orchctl model-runtime-record` command.
4. `orchctl validate`/`status`/`recover` enforce Level 1 (configuration/lock/plugin hash), Level 2
   (delegation checks, resolved-model session API) and Level 3 (actual runtime observations from the
   plugin). `VERIFIED` is reserved for matching runtime observations; session-API matches are
   `CONFIGURATION_VERIFIED`; `MISMATCH` blocks gates/tasks. Tasks with a session id require a
   matching runtime observation at `task-result`; session-less scripted harnesses are explicitly
   `CONFIGURATION_VERIFIED`.
5. Migration requires a structured `model_migration` approval (`approval-request --new-model` +
   human `approval-grant`) and human-run `model-migrate`; it records previous/new model,
   authorization, ADR, history event, supersedes open violations, preserves audit history, and
   resets runtime coverage to the new lock version. Ordinary commands and agents cannot modify the
   lock; human-only `model-violation-resolve` resolves recorded violations with evidence.

## Consequences

- Exactly one authoritative model per project; no automatic/role-based/fallback model selection.
- Configuration inconsistency, plugin drift, delegation mismatch, and runtime mismatch fail closed.
- Session identifiers are treated as sensitive in rendered Markdown (redacted; full IDs only in
  canonical state); `.autonomous/**` must not be shared or committed.
- Residual limitations accepted and documented: provider-side model attestation is not observable
  (VERIFIED is dispatch/runtime-metadata level); `compaction`/`generate` hook routing is registered
  but not independently triggered in V2.7 discovery; `experimental.model.resolve` is experimental;
  `approval-grant --granted-by` is self-asserted identity (existing accepted risk); no kernel sandbox.
- Every existing project without a lock fails validation; no legacy projects exist in this repository.

## Verification

- Independent Phase C architecture, security, feasibility, and testing reviews: PASS after revision
  (`audit/12_model_lock_phase_c_reviews.md`).
- Automated suite including model-lock tests, smoke lifecycle, OpenCode config/agents load, strict
  governance verifier, governance consistency checker, and real isolated
  `runtime_model_lock_check.py` evidence (Phase E).
