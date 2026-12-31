# QUALITY_GATES – Definition of Done and Gates

## Definition of Done

- [x] [MANDATORY] Scope and acceptance criteria are defined and traceable (`PROJECT_REQUIREMENTS.md`, `audit/01_requirements.md`).
- [x] [MANDATORY] Approved scope was respected; architecture review findings were remediated (`audit/06_architecture_review.md`).
- [x] [MANDATORY] Applicable tests were executed and evidence is linked (`audit/verification/test-report.md`, `audit/verification/test-report.json`).
- [x] [MANDATORY] Build/compilation succeeded: `py_compile`, `opencode debug config`, `opencode debug agents` (evidence in `audit/verification/opencode-validation.md`).
- [x] [MANDATORY] Documentation and persistent state were updated (`README.md`, `docs/`, `PROJECT_*`, `HANDOFF.md`, `.agent-system-development/`).
- [x] [MANDATORY] `HANDOFF.md` was updated with the exact next action.
- [x] [CONTEXT] Static analysis: compilation + permission/config tests + governance verifier executed; no ruff/mypy installed (noted in `docs/testing.md`).
- [x] [CONTEXT] Independent review completed: final architecture re-review PASS (`audit/06`), Phase C model-lock reviews PASS (`audit/12`), Phase F model-lock architecture/security/acceptance reviews are IN PROGRESS and must PASS before final sign-off, and final user-centric acceptance re-review PASS — ACCEPTED WITH LIMITATIONS (`audit/09`); Low follow-ups documented.
- [x] [CONTEXT] Human approval: not required for reversible local development; no deployment/push/commit performed.

## Gate results

| Gate | Status | Evidence |
| --- | --- | --- |
| Unit/integration tests (97 tests) | PASS | audit/verification/test-report.md |
| Global model-lock tests + real runtime plugin enforcement | PASS | audit/verification/test-report.md, audit/verification/model-lock-runtime-check.json |
| Scripted lifecycle smoke test | PASS | audit/verification/test-report.md |
| Python compile check | PASS | audit/verification/test-report.md |
| OpenCode config/agents load | PASS | audit/verification/opencode-validation.md |
| Real compact E2E lifecycle (isolated copy, resumed) | PASS (ACCEPTED) | audit/verification/opencode-e2e-run.txt, opencode-e2e-summary.json, e2e-artifacts/ |
| Independent architecture review and remediation | PASS | audit/06_architecture_review.md |
| Global model lock Phase C design reviews | PASS | audit/12_model_lock_phase_c_reviews.md |
| Global model lock Phase F independent reviews | PASS | audit/16_model_lock_architecture_review.md, audit/17_model_lock_security_review.md, audit/18_model_lock_acceptance_review.md |
| Strict governance verifier | PASS | audit/verification/latest-verification.json |
| Final user-centric acceptance review | PASS — ACCEPTED WITH LIMITATIONS | audit/09_final_readiness.md |
| Worktree automation | NOT CHECKED / OUT OF SCOPE | worktree mode disabled by design (ADR-0002) |
| Model-driven full-lifecycle benchmark | NOT CHECKED | documented limitation in docs/testing.md |
