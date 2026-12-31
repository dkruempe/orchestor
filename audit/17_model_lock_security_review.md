# 17 — Global Model Lock: Phase F Independent Security Review

Date: 2026-12-30
Reviewer: independent read-only security reviewer (Phase F sessions; no repository edits)
Scope: model-lock security boundaries, bypasses, fail-closed behavior, authorization, tamper/audit,
secrets/session exposure, tests and residual risk disposition.

## Final verdict: PASS

No unresolved Blocker, High, or Mid findings. Remaining findings are Low documentation/defense-in-depth
items (fixed or explicitly documented); same-OS-user arbitrary code is explicitly accepted as
`RISK-017` for local single-user deployment with no kernel/UID sandbox.

## Review rounds and dispositions

- **Round 1: FAIL** — B-1 privileged state mutation reachable by same-OS-user test code; H-1 shell
  quoting bypass of raw-glob denylist; H-2 plugin fail-open when projects dir missing/empty with
  ACTIVE_PROJECT; H-3 session-API failure fail-open and optional reviewer evidence; M-1 reusable
  approval; M-2 session-ID leakage into CHANGELOG/evidence; M-3 quoted YAML/symlink/global-config
  static gaps; M-4 forged runtime observations; Low secret-pattern width/adversarial tests.
- **Remediation** (`audit/15`): human-only commands reject `OPENCODE_SESSION_ID` and require
  interactive TTY; `model-runtime-record` requires plugin marker + repository-global 0600
  `.runtime-token` hash-pinned per project (mode enforced at guard/init/validate/migration; agents
  read/edit-deny token); plugin fails closed for missing/empty projects/readable-lock issues; parent/
  child/reviewer API failure fail-closed with matching-observation exception; reviewer session required
  and coverage counted/version-filtered; approvals one-time consumed; Markdown/evidence session-ID
  redaction plus historical artifact scrubbing and scan test; quoted-YAML/recursive/symlink/exact-29
  config validation; observation/event schema+correspondence+forged-observation tests; expanded secret
  patterns and tests; risk registers `RISK-015`–`RISK-017`.
- **Round 2: FAIL** — only remaining Mid: leftover full session IDs in copied audit/log evidence
  (uppercase/partial); Lows: stale test evidence/docs and token mode/hash not checked in all paths.
- **Final round: PASS** — historical audit/log evidence fully scrubbed and regression unit scan test
  added; token mode 0600 enforced for existing token/guard/consistency/migration with hash check before
  migration and docs clarified as repository-global; 97-test evidence/report/strict verifier/
  consistency regenerated; `RISK-017` marked ACCEPTED and referenced in status/risks/final report.

## Verified controls

- One SHA-256-pinned plugin is the runtime enforcement point (primary/compaction/generate/title,
  nested depth, unknown kinds/missing root/missing lock fail closed).
- No role/fallback/env model configuration; all 29 agents no model pins; exact inventory; quoted YAML
  and symlink config rejected; `opencode.json` consistent; no `--model`.
- Human-only privileged commands enforced by CLI invocation guard + agent shell/edit denies;
  plugin-only recorder authenticated and state-integrity checks require event/record correspondence
  and permit only legitimate runtime-list/session-binding/OPEN->RESOLVED deltas.
- Migration requires structured GRANTED one-time approval, no IN_PROGRESS tasks, not ACCEPTED,
  available model, static/plugin/token integrity, ADR/history; violations resolved only with evidence.
- Runtime observations/checks/violations schema-validated; task-result requires matching runtime
  observation for session-id tasks; reviewer coverage version-filtered; unbound multi-project sessions
  fail closed (`MODEL_LOCK_AMBIGUOUS`) with explicit human `session-bind`.
- Session IDs redacted in generated Markdown and copied audit/log evidence (unit scan test enforces).

## Accepted residual risks

`RISK-017`: allowed test/build code runs as the same OS user and can theoretically read the local token,
simulate TTY/clear env, or edit/restore state; repository controls are defense-in-depth/detection, not
kernel isolation. Stronger isolation requires OS sandbox/container/separate UID or external human-held
approval service. `VERIFIED` is dispatch/runtime-metadata level, not provider-side attestation;
`experimental.model.resolve` experimental and compaction/generate routing not independently triggered;
provider-outage retry not simulated; global OpenCode config not statically inspected (runtime hook is
binding control); session-less harness tasks remain `CONFIGURATION_VERIFIED`.
