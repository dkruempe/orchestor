# Development Recovery

Read order for a new development session: `../HANDOFF.md`, `../PROJECT_STATUS.md`,
`../PROJECT_PLAN.md`, this state (`STATE.md`), `../audit/06_architecture_review.md`,
`../audit/09_final_readiness.md`, then canonical docs in `../docs/`.
Tests: `python3 -m unittest discover -s orchestration/tests -v`,
`python3 orchestration/tests/smoke_lifecycle.py`, and (active OpenCode session required)
`python3 orchestration/tests/runtime_model_lock_check.py`.
State verifier: `python3 scripts/verify_project_state.py --profile strict`.
Consistency: `python3 scripts/check_governance_consistency.py`.
Resume by reading the latest re-review verdicts and reconciling status.
