# 13 — Global Model Lock: Implementation Report (Phase D)

Date: 2026-12-30
Status: Implemented; see `audit/14_model_lock_verification.md` for executed evidence.

## Changes

- `orchestration/orchctl.py`
  - Canonical model helpers: strict `provider/model[#variant]` parsing/canonicalization (missing
    variant → `#default`), OpenCode session API resolution only (`OPENCODE_SESSION_ID` +
    `opencode api GET /api/session/<id>`; no env/config/role fallback), OpenCode version/models checks.
  - `init`: resolves actual session model, validates static policy (config/catalog/agents/plugin/opencode.json),
    refuses to switch `ACTIVE_PROJECT` while any project has IN_PROGRESS tasks, persists immutable
    `project.model_lock` with plugin SHA-256, source session, context and `model_lock_created` audit.
  - Removed role-based selection functions/options (`default_model_for_task`, `validate_model_ref`,
    `agent_pinned_model`, `task-assign --model`, `suggested_model` persistence/render, role-model
    insights heuristic).
  - Static/configuration inspection: rejects role/fallback model keys, catalog model fields, agent
    `model:` pins, opencode.json model mismatches, plugin marker/SHA mismatch; counts configured/
    consistent agents (29).
  - Lock integrity validation: canonical components, version = 1 + migrations, creation/migration
    history/approval/ADR chain, plugin SHA, session ID binding validation.
  - Level 2 delegation: `task-assign` checks parent resolved model and records pre-delegation check;
    `task-session` checks child resolved model, records post-delegation check, reconciles pre-existing
    runtime observations; resolved-model checks remain `CONFIGURATION_VERIFIED` only.
  - Level 3 runtime: internal `model-runtime-record` ingests plugin observations/violations; dedups
    exact matches, upgrades matching task/delegation checks to `VERIFIED` only on real runtime
    observation, sets MISMATCH/OPEN violation on mismatch; `model-violation-resolve` human-only
    resolution; `task-result` fails closed when `session_id` has no matching runtime observation and
    records `model_verification` (`VERIFIED`/`CONFIGURATION_VERIFIED`/`MISMATCH`).
  - Gates (`plan-approve`, `wave-start`, `review-add`, `task-assign`, `task-result`, `wave-accept`,
    `final-review-start`, `project-accept`) enforce model consistency; `status`/`validate`/`recover`
    expose `model_lock` and `model_consistency` (agents consistent, delegation checks, runtime
    observations/coverage, mismatches, exact coverage predicate, limitations).
  - Immutable migration: structured `approval-request --action model_migration --new-model` (validated
    available canonical model, rejects ambiguous free-text), human `approval-grant`, human
    `model-migrate` with GRANTED structured approval, no IN_PROGRESS tasks, available model, static
    consistency/plugin hash; creates ADR, migration entry/history, supersedes open violations, resets
    runtime coverage to new lock version.
  - State-integrity safe events extended (`model_runtime_recorded`, `model_runtime_violation`,
    `model_delegation_checked`, plus `project/tasks/counters` allowlist) so mid-task plugin recording
    passes `task-result`; normal `save_state` rendering retained; session IDs redacted in Markdown.
- `.opencode/plugins/model-lock.ts` (new, SHA-256 pinned)
  - Imports only `@opencode/plugin` + Node built-ins; human-maintained (all agents edit-denied
    `.opencode/**`). Uses `ctx.location.directory` as repo root; resolves project via parent session
    chain/recorded session IDs (`source_session_id`, `orchestrator_sessions`, task/review/observation/
    delegation sessions), fail-closed on missing/ambiguous lock. Forces `title` to lock; rejects
    `primary`/`compaction`/`generate` mismatch and unknown kind before output/tool work; records via
    `spawnSync` argument array into canonical state; first-per-key in-memory dedup; audit-record
    failure blocks matched dispatch; missing root/active lock fails closed.
- `orchestration/config.json`: removed `models`/allowlists; added `model_policy`
  (`project_lock`, `local_plugin`, plugin path/version, `any_fallback=false`); added `model_migration`
  human-approval action.
- `orchestration/agent-catalog.json`: removed all `model_role` fields; capabilities/delegation unchanged.
- `.opencode/agents/*.md`: removed all 29 `model:` pins; updated orchestrator/planner prompt text;
  orchestrator shell denies `model-migrate`, `model-runtime-record`, `model-violation-resolve`,
  `--model`, `--declared-model`, `ORCHESTRATION_SESSION_MODEL`/`OPENCODE_SESSION_ID=` injection
  (plus existing grant/deny/root/idea/config/verifier denies). Roles, dimensions, delegation and other
  permissions unchanged.
- Tests/smoke: deterministic stub `opencode` session API harness (no env model fallback), plugin copy,
  updated pre-lock assertions, 17 new `ModelLockTests`, and non-skipped real runtime check
  `orchestration/tests/runtime_model_lock_check.py`.
- ADR: `decisions/ADR-0005-model-lock.md`; Phase C reviews `audit/12_model_lock_phase_c_reviews.md`.

## Requirement mapping

All mandatory regression categories from the user request are covered by `ModelLockTests`/runtime
check and the ML-T/ML-N matrix in `audit/11` §9.


## Phase F remediation addendum

Implemented after round-1 Phase F findings (see `audit/15_model_lock_phase_f_remediation.md`):
- Human-only commands reject `OPENCODE_SESSION_ID` and require an interactive TTY; `model-runtime-record`
  requires plugin invocation marker plus per-project 0600 `.opencode/plugins/.runtime-token` passed by the
  plugin and hash-pinned in lock; agents read/edit-deny token; token file mode 0600.
- Model IDs allow nested slashes (e.g. `nvidia/minimaxai/minimax-m3.1-flash#default`) in Python + TS.
- Quoted/JSON-style YAML model keys, recursive agent scan/symlink dirs/files and symlinked/missing
  `opencode.json` rejected; exact 29-agent catalog/file parity enforced.
- `review-add --session-id` required; session API failure fails closed unless matching plugin runtime
  observation exists; reviewer observations reconciled/upgraded and included in runtime coverage.
- Parent/child session API failures fail closed; gates verify current session model against project lock.
- Migrations one-time approval consumption, rejected on ACCEPTED projects; accepted summary validated;
  coverage only current lock-version tasks + reviewer sessions; observations schema/matched-model validated.
- State-integrity checks enforce event/record correspondence and append-only runtime lists; session
  binding and runtime-list deltas allowed for safe events.
- Plugin unbound multi-project sessions with distinct locks fail closed (`MODEL_LOCK_AMBIGUOUS`); explicit
  human-only `session-bind` binds a session id to a project; all mutating project commands enforce the
  current session API model; missing/empty projects directory with ACTIVE_PROJECT fails closed; runtime
  check covers multi-project unbound/missing-lock/redaction. Reviewer entries carry model_lock_version.
- CHANGELOG/failure Markdown redact session IDs; runtime check JSON/evidence artifacts sanitized;
  expanded secret patterns (SSH/ed25519, netrc/npmrc, secrets.yaml, credentials.json, p8/jks, token).
