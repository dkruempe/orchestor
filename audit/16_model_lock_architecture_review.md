# 16 — Global Model Lock: Phase F Independent Architecture Review

Date: 2026-12-30
Reviewer: independent read-only architecture reviewer (Phase F sessions; no repository edits)
Scope: implemented mandatory Global Model Lock, plugin, orchestration engine, tests, docs/evidence.

## Final verdict: PASS

No unresolved Blocker, High, or Mid findings. Low documentation advisories were fixed in the final
evidence reconciliation.

## Review rounds

- **Round 1: FAIL** — H1 migration approval replay; H2 unbound multi-project session could use another
  project's lock via ACTIVE_PROJECT/model heuristic; H3 governance docs falsely claimed Phase F PASS
  before artifacts existed; M1 incomplete CHANGELOG/session-ID redaction; M2 migration allowed on
  ACCEPTED projects with stale acceptance summary; M3 coverage included historical tasks after
  migration; M4 observation schema/matched-model validation gaps and dead branch; M5 state-integrity
  false rejection from session binding during task; M6 runtime test coverage/traceability gaps;
  L1 reviewer observation reconciliation; L2 exact 29-agent inventory; L3 README plugin wording.
- **Remediation** (`audit/15_model_lock_phase_f_remediation.md`): approvals consumed once/unique;
  unbound sessions always fail closed with `MODEL_LOCK_AMBIGUOUS` when multiple distinct locks exist,
  explicit human-only `session-bind`, and current-session Model-API enforcement on every mutating
  project command; redaction in all generated Markdown/evidence; ACCEPTED migration rejected and
  accepted summary validated; coverage filtered by `model_lock_version` for tasks and reviews; full
  observation/check/violation schema and event-correspondence validation; state-integrity allowlists
  for runtime records/session binding and OPEN->RESOLVED transitions; reviewer evidence mandatory and
  reconciled; exact 29-agent parity; runtime check expanded; docs/evidence reconciled.
- **Round 2: FAIL** — only re-review findings: unbound multi-project sessions still associated by
  model equality (H2 partial); reviewer coverage not version-filtered (M3 partial); stale test-count
  evidence; documented lows.
- **Final round: PASS** — H2 fixed (always fail closed unbound + session-bind + all mutating command
  session-model checks), M3 fixed (reviews stamped/filtered), evidence/docs reconciled, and the final
  remaining Mid (`session_bound`/`model_violation_resolved` state-integrity allowlist/transition) fixed
  with two regression tests. Lows corrected.

## Evidence inspected/verified

- `orchestration/orchctl.py`, `.opencode/plugins/model-lock.ts`, `config.json`,
  `agent-catalog.json`, all 29 agent definitions, skill/references/tests.
- Fresh runs: 97 tests OK (`228.951s`), smoke ACCEPTED, strict verifier PASS (16 pass/0 fail/1
  not-checked non-Git), governance consistency PASS (97 tests).
- Runtime check `audit/verification/model-lock-runtime-check.json` (session IDs redacted): init
  session API, matching primary `VERIFIED`, mismatch `MODEL_LOCK_VIOLATION`+MV, nested inheritance,
  wrong-child block, unbound multi-project `MODEL_LOCK_AMBIGUOUS` with no observations, missing
  projects directory fail-closed, root resolution with differing server cwd.

## Residual limitations accepted

Provider-side attestation unavailable (`VERIFIED` = dispatch/runtime-metadata level); experimental
`experimental.model.resolve`; `compaction`/`generate` routing registered but not independently
triggered; provider-outage retry structurally guarded but not simulated; same-OS-user arbitrary code
outside repo permission boundary (`RISK-017`, no kernel/UID sandbox); worktrees disabled; one active
wave; session liveness/parentage protocol/orchestrator checks; historical E2E predates model lock.
