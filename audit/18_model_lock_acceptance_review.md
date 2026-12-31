# 18 — Global Model Lock: Final Independent User-Acceptance Review

Date: 2026-12-30
Reviewer: independent read-only user-acceptance reviewer (Phase F; no repository edits)
Scope: user requirements and acceptance criteria for the mandatory Global Model Lock (sections 1–14).

## Final verdict: PASS — ACCEPTED WITH DOCUMENTED LIMITATIONS

No unresolved Blocker, High, or Mid findings. Remaining items are Low documentation nits (fixed after
the review) and explicitly accepted limitations; all user acceptance criteria are satisfied.

## Independent verification performed

- Fresh full suite: **97 tests OK** (76 `test_orchctl` incl. 31 `ModelLockTests`, 16 agent/permission,
  5 unit/redaction); recorded evidence `Ran 97 tests in 228.951s`, `OK`.
- Smoke lifecycle: `ACCEPTED`, lock `opencode-go/deepseek-v4.1-flash#default`,
  `model_consistency=CONFIGURATION_VERIFIED`, validation 0 errors/0 warnings.
- `py_compile`: exit 0.
- Strict governance verifier (`--profile strict --check-freshness`): PASS (16 pass, 0 fail,
  1 not-checked non-Git); `latest-verification.json` refreshed.
- Governance consistency checker: PASS (97 tests consistent).
- Runtime model-lock check (`audit/verification/model-lock-runtime-check.json`, session IDs redacted):
  PASS — session-API init; matching primary observed `VERIFIED`; mismatch primary blocked with
  `MODEL_LOCK_VIOLATION` + `MV`; nested child inherits; wrong-pinned child blocked; unbound
  multi-project distinct locks fail closed with `MODEL_LOCK_AMBIGUOUS` and no observations; missing
  projects directory fail-closed; root resolution with differing server cwd.
- Historical session-ID scan: zero full `ses_*` IDs remain in `audit/`/`logs/`; unit scan test passes;
  failure Markdown/STATE/CHANGELOG/approval/blocker/finding views redact session IDs.
- Token/guard checks: mode 0600 enforced at init/guard/consistency/migration; wrong token rejected;
  non-TTY/OpenCode-session human-only commands rejected; unbound multi-project sessions fail closed
  with human `session-bind`; all mutating project commands enforce current session API model.

## Acceptance criteria disposition

| Criterion | Result |
| --- | --- |
| Exactly one authoritative model per project from initial OpenCode session | PASS (session API only, no config/role/env fallback; nested-slash IDs supported) |
| All 29 agents configured consistently/no model pins | PASS (exact inventory, no role/fallback config, no frontmatter pins incl. quoted YAML) |
| All nested agents inherit same model | PASS (plugin hook + runtime check) |
| Role-based model selection disabled | PASS (config/catalog/agents/CLI/prompt cleanup) |
| Configuration consistency automatically validated | PASS (`validate`/gates/status + tests) |
| Delegation consistency checked | PASS (parent/child/reviewer session API fail-closed + checks) |
| Runtime verification implemented where reliable evidence exists | PASS (plugin observations; session-less harness explicitly `CONFIGURATION_VERIFIED`) |
| Verification levels distinct | PASS (`VERIFIED` runtime only; Level-2 `CONFIGURATION_VERIFIED`) |
| Mismatches block execution/gates | PASS (task/plan/wave/final/project gates + MV blocks) |
| No automatic fallback/provider switch | PASS structurally (plugin blocks alternates, no fallback logic); provider-outage retry not simulated (documented) |
| Lock survives restart/recovery/compaction | PASS (persisted canonical state; resume/recovery tests; physical compaction not separately simulated) |
| Model status visible in CLI | PASS (`status`/`validate`/`recover` expose lock/consistency/coverage/mismatches/remediation) |
| Audit history contains lock/verification/migration events | PASS (canonical history + ADR + migration + violations/observations) |
| Automated regression tests cover critical paths | PASS (97 tests, 31 ModelLockTests + real runtime check) |
| Independent architecture/security/final acceptance reviews pass | PASS — Phase C all four PASS; Phase F architecture (audit/16) PASS, security (audit/17) PASS, acceptance (this report) PASS |

## Accepted limitations and residual risks

- `VERIFIED` means OpenCode dispatch/runtime-metadata match, not provider-side attestation.
- `experimental.model.resolve` is experimental; `compaction`/`generate` routing registered but not
  independently triggered in V2.7 discovery.
- Provider-outage retry behavior structurally checked only; no failing-provider simulation.
- No kernel/UID sandbox: same-OS-user arbitrary test/build code can theoretically read local token,
  simulate TTY/clear env, or alter/restore state; repository controls are defense-in-depth/detection.
  Explicitly accepted as `RISK-017` for local single-user deployment; use OS/container/UID isolation
  or external approval service for stronger boundaries.
- Global OpenCode config is not statically inspected; the runtime plugin is the binding control.
- Worktree automation disabled; one active wave; session liveness and reviewer parentage remain
  orchestrator/protocol checks.
- Historical compact E2E predates model-lock hardening; no multi-wave/large-app model run benchmarked.
- `.autonomous/**` contains session IDs in canonical state and must not be shared/committed; rendered
  Markdown and copied audit/log evidence are redacted.
- No Git repository/commit/push/deploy (not authorized).

## Low follow-ups from this review (fixed by parent)

`PROJECT_STATUS.md` 96→97 total; `audit/14` 96→97 tests/30→31 ModelLockTests; `audit/15` 96→97 tests.
Plugin mismatch dedup remains per-process (documented accepted Low; blocked dispatch still enforced).
