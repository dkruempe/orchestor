# 14 — Global Model Lock: Verification Report (Phase E)

Date: 2026-12-30
Status: VERIFIED for executed commands below (with documented limitations)

## Executed evidence

| Command | Exit | Result |
| --- | ---: | --- |
| `python3 -m unittest discover -s orchestration/tests -v` | 0 | `Ran 97 tests in 228.951s` — `OK` (`audit/verification/test-output.log`) |
| `python3 orchestration/tests/smoke_lifecycle.py` | 0 | `stage=ACCEPTED`, model lock `opencode-go/deepseek-v4.1-flash#default`, `model_consistency=CONFIGURATION_VERIFIED`, validation 0/0 (`audit/verification/smoke-output.json`) |
| `python3 -m py_compile orchestration/orchctl.py` | 0 | compile success |
| `opencode debug config` | 0 | configuration resolves |
| `opencode debug agents` | 0 | 50 agents loaded; 29/29 custom catalog agents present; custom agents `model=null` (inherit lock) |
| `python3 orchestration/tests/runtime_model_lock_check.py` | 0 | real isolated OpenCode v2.7 plugin enforcement PASS (`audit/verification/model-lock-runtime-check.json`) |
| `python3 scripts/verify_project_state.py --profile strict --check-freshness --json --write-report audit/verification/latest-verification.json` | 0 | see report |
| `python3 scripts/check_governance_consistency.py` | 0 | PASS (97 tests consistent) |

## Runtime model-lock evidence (`audit/verification/model-lock-runtime-check.json`)

- Lock captured from actual active OpenCode session API: `opencode-go/deepseek-v4.1-flash#default`.
- Matching primary request (`lock-parent`) allowed; plugin recorded `MO-001` with
  `verification_level=VERIFIED`.
- Mismatched primary request (`opencode-go/beam-contributor#default`) exited 1 with
  `MODEL_LOCK_VIOLATION`, recorded `MV-001` expected/actual; `status.model_consistency.overall=MISMATCH`;
  human `model-violation-resolve` cleared it.
- Nested child without model pin (`lock-child`) inherited lock
  (`child_model=opencode-go/deepseek-v4.1-flash#default`), replied `CHILD_LOCK_OK`, emitted matched
  `primary` observation `MO-004`.
- Nested child deliberately pinned to alternate model was blocked with `MODEL_LOCK_VIOLATION` and
  recorded `MV-001` (`agent=lock-child`, actual alternate).
- Temporary root state received 4 observations while OpenCode server cwd was `/home/dominik/orchestor`,
  proving root resolution via `ctx.location.directory` (not process cwd).

## Level separation (honest)

- **Configuration level (Level 1):** VERIFIED by tests/validate: lock exists/canonical/history chain,
  all 29 agents consistent/no pins, no role/fallback config/catalog, plugin hash pinned, opencode.json
  consistent.
- **Delegation level (Level 2):** VERIFIED fail-closed mechanisms: parent/child session-API resolved
  model checks and mismatch blocks (unit tests with stub session API); such checks are explicitly
  `CONFIGURATION_VERIFIED`, never `VERIFIED`.
- **Actual runtime level (Level 3):** VERIFIED for primary and nested sessions by the real plugin
  runtime check; `task-result` requires a matching runtime observation for any task with a session id.
  `VERIFIED` is dispatch/runtime-metadata level, not provider-side attestation.
- **Scripted/session-less harness:** `CONFIGURATION_VERIFIED` only (explicitly not runtime verified).

## Limitations

- No kernel sandbox; allowed build/test code can alter host files (existing residual risk).
- `VERIFIED` is not provider-side attestation; an in-provider substitution is undetectable.
- `compaction`/`generate` hook kinds are registered under the same experimental hook but were not
  independently triggered in V2.7 discovery; primary/nested/title paths were empirically verified.
- Provider outage/rate limits: no fallback/switch code exists; structural assertions verify no
  fallback model/config and the plugin blocks alternate dispatch; actual provider-outage retry behavior
  is documented as a runtime limitation, not simulated against a failing provider.
- `experimental.model.resolve` is an experimental OpenCode API; plugin is hash-pinned.
- Session IDs in canonical `.autonomous/**` must not be shared/committed; Markdown views redact them.
- Real multi-wave/large-application model-driven E2E after model-lock hardening was not rerun; prior
  compact E2E evidence remains historical.


## Phase F remediation re-verification (2026-12-30)

- 97 unittest tests OK (`Ran 97 tests in 228.951s`; includes 31 `ModelLockTests` + updated harness).
- Smoke ACCEPTED with model lock and `CONFIGURATION_VERIFIED`.
- Real runtime check `audit/verification/model-lock-runtime-check.json` PASS (session IDs redacted):
  init session API, matching primary, primary mismatch block, nested inheritance, wrong-child pin
  block, multi-project unbound fail-closed (`MODEL_LOCK_AMBIGUOUS`, no observations written),
  missing projects directory fail-closed, root resolution with differing server cwd.
- Copies of historical evidence/logs scrubbed of full `ses_*` identifiers; rendered Markdown redaction
  tested.
