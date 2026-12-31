# 12 — Global Model Lock: Phase C Independent Design Reviews

Date: 2026-12-30
Status: PASS after revision round; implementation may proceed (Phase D)
Reviewed design: `audit/11_model_lock_design.md` (with `audit/10_model_lock_discovery.md` addenda)
Reviewers: independent `plan-architecture-reviewer`, `plan-security-reviewer`,
`plan-feasibility-reviewer`, `plan-testing-reviewer` sessions (read-only; no file edits).

## Round 1 (FAIL on all four dimensions)

| Dimension | Verdict | Blocking findings (summary) |
| --- | --- | --- |
| Architecture | FAIL | H1 runtime observation writes trip `state_integrity_problem`; H2 unverified/heavy plugin→CLI path; M1 lock keyed only to ACTIVE_PROJECT; M2 Level-2 resolved metadata counted as runtime VERIFIED; M3 compaction/generate hook routing asserted without experiment; M4 permission surface unspecified; 4 Low |
| Security | FAIL | H1 fail-open runtime enforcement when plugin absent; H2 forgeable marker instead of plugin content hash; M3 unverified env-declared init fallback; M4 free-text/self-asserted migration approval; 4 Low |
| Feasibility | FAIL | H state-integrity allowlist; M unspecified plugin repo-root/silent no-op; M test/smoke harness cannot satisfy fail-closed init; 4 Low |
| Testing | FAIL | H fail-closed init breaks all existing tests/smoke bootstrap; H four contradictory pre-lock tests unenumerated; M runtime-evidence tests non-deterministic; M missing negative cases; 2 Low |

## Design revisions addressing all findings

1. Fail-closed init resolves only from the real OpenCode session API (`OPENCODE_SESSION_ID` +
   `opencode api GET /api/session/<id>`); environment-declared model fallback removed entirely.
2. Runtime plugin pinned by SHA-256 in the canonical lock at init; validated by `validate` and all
   gates; plugin is human-maintained and `.opencode/**` is edit-denied to agents (ADR-0005).
3. Plugin resolves the project lock by parent-session chain and recorded session IDs (including
   `orchestrator_sessions` binding); ambiguous/missing locks fail closed; `init` refuses to switch
   active project while tasks are IN_PROGRESS.
4. Plugin root pinned to `ctx.location.directory`; spawnSync argument array and non-default-cwd
   behaviour empirically verified (audit/10 §8).
5. State-integrity allowlist extended for `model_runtime_recorded`, `model_runtime_violation`,
   `model_violation_resolved`, `model_delegation_checked` with `project`, `tasks`, `history`,
   `updated_at`, `counters`; normal `save_state` rendering retained; plugin first-per-key dedup.
6. `task-result` requires matching runtime observation for tasks with a session id (fail-closed when
   plugin/hook not observed); no-session scripted harness is explicitly `CONFIGURATION_VERIFIED`.
7. Taxonomy fixed: session-API/resolved metadata never upgrades to `VERIFIED`; only plugin runtime
   observations do. Provider-side attestation is an accepted residual limitation.
8. Structured `approval.new_model` for `model_migration`; no free-text parsing; human-only
   `model-violation-resolve`; plugin SHA prevents silent tampering.
9. Exact coverage predicate, `model_lock_version` stamping, session-ID redaction in Markdown,
   `suggested_model`/insights role-language removal, orchestrator shell denies, ADR-0005, test
   harness stub-open-code + full ML-T/ML-N matrix and executable runtime check.

## Round 2 (re-review)

| Dimension | Verdict | Remaining findings |
| --- | --- | --- |
| Architecture | PASS | 4 Low advisories (test inversions, ADR, normalization contract, coverage predicate) — adopted |
| Security | PASS | 5 Low advisories (STATE sync, coverage predicate, compaction/generate gap, plugin dependencies, self-asserted grant identity) — adopted/documented |
| Feasibility | PASS (after re-check of current text) | 2 Low (stale source enum, model_lock_version stamping) — both fixed in design |
| Testing | PASS | 2 Low (observed `debug agents` pin-less shape documented; provider-failure no-fallback structural-only limitation documented) — adopted |

All Blocker/High/Mid findings are resolved. Low dispositions are recorded in `audit/11`,
`decisions/ADR-0005-model-lock.md`, `PROJECT_RISKS.md`, and the final report.
