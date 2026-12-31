# 15 — Global Model Lock: Phase F Review Remediation (Round 1 -> Re-review)

Date: 2026-12-30
Status: Remediated; Phase F re-reviews pending.

Round-1 independent architecture, security and acceptance reviews returned FAIL. All findings were
addressed in code/tests/docs as follows; remaining same-OS-user arbitrary-code risk is explicitly
tracked as `RISK-017` (no kernel/UID sandbox available in this repository environment).

## Security findings

- **B-1 privileged state bypass via subagent test code**: human-only commands (`approval-grant`,
  `approval-deny`, `model-migrate`, `model-violation-resolve`) now reject invocation when
  `OPENCODE_SESSION_ID` is set and require an interactive human TTY; `model-runtime-record` requires
  both the plugin invocation marker and a repository-global 0600 channel token (`.runtime-token`,
  hash pinned per project in lock; mode 0600 enforced) passed only by the plugin; agents read/edit-deny the token; all control-plane edits
  remain denied; baseline/event correspondence validation added. Residual same-user arbitrary code
  remains `RISK-017` (cannot be eliminated without OS isolation).
- **H-1 shell quoting/deny-list bypass**: quoting/escaping that reaches `orchctl` now hits the CLI
  invocation guard (session env + TTY + token), so privileged subcommands remain refused even if raw
  shell glob deny is bypassed; privileged command tests added.
- **H-2 plugin fail-open on missing/empty projects dir**: plugin now fails closed when
  `ACTIVE_PROJECT` exists without projects/state, or unreadable/legacy project state; runtime check
  proves `MODEL_LOCK_UNAVAILABLE`.
- **H-3 session-API failures fail open / reviewer evidence optional**: parent session resolution
  failure blocks `task-assign`; child resolution failure blocks `task-session` unless a matching
  plugin observation exists; `review-add --session-id` is required, resolves via API or matching
  plugin observation, and rejects unresolved sessions; reviewer sessions are included in runtime
  coverage; reviewer observation reconciliation added.
- **M-1 approval reuse**: approvals are one-time consumable (`consumed_by_migration`), replay rejected,
  uniqueness enforced in lock integrity validation; regression test.
- **M-2 session-ID leakage**: `render_changelog` and failure Markdown redact `ses_*`; runtime check JSON
  redacts IDs; copied evidence/log artifacts scrubbed; Markdown redaction test covers all views.
- **M-3 hidden model overrides**: frontmatter regex handles quoted/JSON-style model keys, scans
  recursively, rejects symlinked agent dirs/files, requires regular non-symlink `opencode.json`;
  exact 29-agent inventory parity enforced; tests for quoted YAML/inventory.
- **M-4 forged runtime observations**: observations/checks/violations schema/consistency validated;
  state-integrity checks require exact history-event correspondence and append-only prefixes, allow
  only runtime-list/session-binding deltas, and reject forged observation without event; test added.
- **Low**: expanded secret path patterns (SSH keys, netrc/npmrc, secrets yaml, credentials, p8/jks,
  runtime token) with agent read/edit denies and tests; adversarial CLI guard tests; docs corrected.

## Architecture findings

- **H1 approval replay** fixed as above.
- **H2 unbound multi-project wrong-lock fallback**: plugin fails closed (`MODEL_LOCK_AMBIGUOUS`) for
  unbound sessions whenever multiple distinct project locks exist; explicit human-only `session-bind`
  binds a session id to a project; every mutating project command verifies the current session API model
  against the project lock; runtime test proves no observations written for unbound multi-project sessions.
- **H3 false Phase F PASS claims**: governance docs now mark Phase F IN PROGRESS until real review
  artifacts exist.
- **M1 changelog redaction**; **M2 migration rejected on ACCEPTED projects + accepted summary
  validation**; **M3 coverage only current lock-version tasks and verified reviewer sessions**;
  **M4 observation schema/model validation**; **M5 state-integrity project delta allows only
  runtime-list/session-binding changes for safe events**; **M6 runtime check expanded**
  (multi-project association, missing projects fail-closed, redaction) and traceability claims
  narrowed to actually exercised paths.
- **L1 reviewer observation reconciliation**, **L2 exact 29-agent inventory**, **L3 README no-plugin
  contradiction fixed**.

## Acceptance findings

- **H1 quoted YAML pins** fixed/tested.
- **H2 Phase F artifacts/gates** pending until reviews are persisted; strict verifier will be rerun
  after writing the Phase-F review artifacts.
- **H3 final report** to be fully refreshed after re-review PASS (role-model/plugin contradictions
  removed; counts/verdicts updated).
- **M1 nested-slash model IDs** (`provider/org/model#variant`) supported and tested.
- **M2 CHANGELOG/evidence redaction** fixed/scrubbed.
- **M3 runtime observation authentication** token/plugin channel + event correspondence implemented;
  same-user OS residual documented in `RISK-017`.
- **Low**: multi-project/missing-lock runtime tests added; migration coverage filter fixed; API
  failure fail-closed implemented; plugin mismatch dedup resets/records after resolution? (plugin
  cache is per process; new request after resolve still blocked; documented); unreadable legacy
  project fails closed (documented); stale memory/docs to be updated in final governance pass.

## Verification after remediation

- 97 unittest tests OK (`Ran 97 tests in 228.951s`), smoke ACCEPTED, real runtime check PASS incl.
  multi-project unbound fail-closed (`MODEL_LOCK_AMBIGUOUS`, no observations written)/missing projects fail-closed/redacted IDs.
- Full strict verifier/consistency run after Phase F artifacts and final docs.
