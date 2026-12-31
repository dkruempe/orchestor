# Test Results

See `../audit/verification/test-report.md` and `../audit/verification/test-report.json`.
- unittest: 90 tests, exit 0, OK (206.138s; incl. 25 ModelLockTests)
- smoke lifecycle: exit 0, stage ACCEPTED, validation 0 errors/0 warnings
- py_compile: exit 0
- opencode debug config/agents: exit 0; 29/29 catalog agents loaded; custom agents model=null (inherit lock)
- real isolated runtime model-lock check: exit 0; matching primary/nested observed VERIFIED, mismatch primary/wrong-child blocked + MV, multi-project unique association/MODEL_LOCK_AMBIGUOUS, missing projects dir fail-closed
- real orchestrator run: exit 0; skill loaded; denied compound command; allowed validate/status
- real idea-discovery child: wrote discovery.json; `discovery-import` exit 0
- real compact E2E run: ACCEPTED (plan v3, 3 planning rounds/24 planning reviews, 2 rejections,
  T-001 with 29 unit tests independently re-run, execution/final PASS)
- performance: median 77-85 ms per state CLI op on small project
- governance verifier/consistency: see `../audit/verification/latest-verification.json`
